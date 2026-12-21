"""The LLM pilot for an AI seat on the seat engine (docs/rearch.md §12).

The engine owns the rules; the model only picks among the options the engine
enumerated — the same `options_for(result)` list a person is shown. Routine
windows are passed without a call (cost discipline is not a retrofit:
AGENTS.md), an invalid answer is reprompted once with the legal list, then
the safe default is taken (pass / no blocks / the first required target).
The gameplan sits in the cached system prefix; each decision is one message
to the `pilot` tier of whichever `llm.Provider` is configured. Every seat
writes its own `<user>_llm.jsonl` next to the game's record — the log
`health.pilot_stats` rolls up (docs/app-health.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullpod_server.bridge_protocol import (
    action_args_for,
    answer_key,
    decision_kind,
    divide_prompt,
    has_special_action,
    is_empty_priority_window,
    is_game_over,
    options_for,
    should_auto_pass,
)
from fullpod_server.credits import credits
from fullpod_server.llm import Provider, Tool
from fullpod_server.oplog import log_event
from fullpod_server.usage import ledger

logger = logging.getLogger(__name__)

MAX_CONSECUTIVE_ERRORS = 5
MEMORY = 6  # recent decisions carried into the next prompt
SEARCHABLE_SHOWN = 12  # of a searchable list, the options listed one by one; the rest by name

PILOT_RULES = """You are a competitive Magic: The Gathering player in a game of Commander. Play to win: \
develop your mana, deploy threats on curve, attack when it's profitable, block to survive, \
hold up interaction only when your deck's plan calls for it.

Each message shows the game as it stands and one question with the legal answers. \
You never execute rules yourself: the engine has already worked out what is legal, and \
you pick from that list. Answer with the choose_action tool, giving the exact option id \
shown (for example `idx:2`, `no`, `atk:p3,p5`, `blk:p7:p2`, `amt:3`, `pile:1`).

- Priority windows: `idx:N` plays that card or ability; `no` passes. Play lands before spells. \
  Passing in your main phase with a castable spell means you chose not to cast it.
- Attackers: `atk:all` or `atk:p1,p2`; `no` for no attack. With several opponents the \
  question lists who can be attacked: name a defender per attacker, `atk:p1>P2,p3>P3` (or \
  `atk:all>P2`), by the defender's id. Attack into an empty board; don't attack into a \
  bigger untapped blocker without a reason.
- Blockers: `blk:blocker:attacker[,blocker:attacker]`; `no` for no blocks. Chump only when \
  the damage would matter.
- Yes/no questions: `yes` or `no` with the labels shown. A question that will keep coming \
back (a may-trigger on every creature) takes `always:yes` / `always:no`, which answers it now \
and every time it is asked again. Mulligans are decided for you.
- Targets, modes, colours, piles, amounts: pick the option that advances your plan.

Give one short sentence of reasoning in `reason`.
"""

TOOL = Tool(
    name="choose_action",
    description="Answer the current question with exactly one of the legal option ids.",
    input_schema={
        "type": "object",
        "properties": {
            "option": {"type": "string", "description": "one option id from the list, exactly as shown"},
            "reason": {"type": "string", "description": "one short sentence"},
        },
        "required": ["option"],
    },
)


class PilotLog:
    """One seat's decision log, `<game_dir>/<user>_llm.jsonl`, appended as the
    game is played and read back by `health.pilot_stats` (docs/app-health.md).

    A line per model call (`llm_response` / `llm_error`) and a line per
    answered question (`tool_call`), which carries both clocks: `llm_ms`, the
    model round trip, and `decision_ms` — the question from reaching the seat
    to the engine taking its answer, which is what the engine waited for, a
    routine answer with no model call included. Best effort: a log that can't
    be written must never stop a game.
    """

    def __init__(self, path: Path):
        self.path = path

    def write(self, **row: Any) -> None:
        with contextlib.suppress(OSError), self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": datetime.now(UTC).isoformat(), **row}) + "\n")


@dataclass
class PilotStats:
    llm_calls: int = 0
    llm_errors: int = 0
    invalid: int = 0
    gave_up: bool = False
    consecutive_errors: int = 0
    memory: list[str] = field(default_factory=list)


def _card_line(c: dict, with_rules: bool = False) -> str:
    bits = [str(c.get("name", "?"))]
    if c.get("mana_cost"):
        bits.append(str(c["mana_cost"]))
    if c.get("power") is not None:
        bits.append(f"{c.get('power')}/{c.get('toughness')}")
    flags = []
    if c.get("tapped"):
        flags.append("tapped")
    if c.get("summoning_sick"):
        flags.append("summoning sick")
    if c.get("playable"):
        flags.append("castable")
    if c.get("id"):
        flags.append(str(c["id"]))
    if c.get("damage"):
        flags.append(f"{c['damage']} damage marked")
    if c.get("phased_out"):
        flags.append("phased out")
    if c.get("x") is not None:
        flags.append(f"X={c['x']}")
    if c.get("controller"):
        flags.append(f"{c['controller']}'s")
    if c.get("attached_to_player"):
        flags.append(f"on {c['attached_to_player']}")
    counters = c.get("counters")
    if isinstance(counters, dict) and counters:
        flags.append(", ".join(f"{k} x{v}" for k, v in counters.items()))
    # The engine's own hints ("Cards in your graveyard: 3", "Can't attack
    # (Pacifism)"): the count the model would otherwise have to work out,
    # and the restriction it can't see from the printed text.
    hints = c.get("hints")
    if isinstance(hints, list) and hints:
        flags.extend(str(h.get("text")) for h in hints if isinstance(h, dict) and h.get("text"))
    # Why an unlit card is unlit (the seat's `Unlit`): never an option anyway,
    # but a model that keeps reaching for a card it can't play reads the reason
    # instead of guessing.
    unlit = c.get("not_playable")
    if isinstance(unlit, dict) and unlit.get("reason"):
        flags.append(f"can't activate now: {unlit['reason']}")
    line = " ".join(bits) + (f" [{', '.join(flags)}]" if flags else "")
    rules = c.get("rules")
    if with_rules and isinstance(rules, list) and rules and not c.get("is_land"):
        text = " ".join(str(r) for r in rules)
        line += f" — {text[:220]}"
    return line


def render_situation(result: dict, label_of: dict[str, str] | None = None) -> str:
    """The game as text: context, every player's life and board, your hand, the stack."""
    names = label_of or {}
    out = [str(result.get("context") or "")]
    for p in result.get("board") or []:
        who = "You" if p.get("is_you") else names.get(str(p.get("name")), str(p.get("name")))
        head = f"{who}: {p.get('life')} life, {p.get('hand_size')} cards in hand, {p.get('library_size')} in library"
        if p.get("commanders"):
            # A commander is a card (an old record carries only the name): its
            # cost, where it is now, and — while it waits in the zone — why it
            # can't be cast, tax included. Dumping the dict was noise.
            shown = []
            for c in p["commanders"]:
                if not isinstance(c, dict):
                    shown.append(str(c))
                    continue
                where = c.get("zone")
                shown.append(_card_line(c) + (f" in {where}" if where and where != "command" else ""))
            head += f"; commander {', '.join(shown)}"
        pool = p.get("mana_pool")
        if isinstance(pool, dict) and pool:
            head += "; floating " + " ".join(f"{v}{k}" for k, v in pool.items())
        # Table state (docs/board-ui.md "The seat tile"): the crown and the
        # initiative are worth attacking for; a seat that is out is no threat.
        if p.get("monarch"):
            head += "; the monarch"
        if p.get("initiative"):
            head += "; has the initiative"
        if p.get("designations"):
            head += "; " + ", ".join(str(d) for d in p["designations"])
        if p.get("out"):
            head += "; OUT of the game"
        for o in p.get("command_zone") or []:
            if isinstance(o, dict):
                rules = " ".join(str(r) for r in (o.get("rules") or []))
                head += f"; {o.get('kind')} {o.get('name')}" + (f" ({rules[:160]})" if rules else "")
        top = p.get("top_card")
        if isinstance(top, dict) and top.get("name"):
            head += f"; top of library revealed: {top['name']}" + (f" [{top['id']}]" if top.get("id") else "")
        drops = p.get("land_drops")
        if p.get("is_you") and isinstance(drops, dict) and p.get("is_active"):
            head += f"; land drops {drops.get('used')} of {drops.get('per_turn')}"
        out.append(head)
        if p.get("is_you") and p.get("hand"):
            out.append("  Hand: " + "; ".join(_card_line(c, with_rules=True) for c in p["hand"]))
        bf = p.get("battlefield") or []
        if bf:
            out.append("  Battlefield: " + "; ".join(_card_line(c) for c in bf))
        gy = p.get("graveyard") or []
        if gy:
            out.append(f"  Graveyard ({len(gy)}): " + ", ".join(str(c.get("name")) for c in gy[-6:]))
    stack = result.get("stack")
    if stack:
        out.append(
            "Stack (top first): "
            + "; ".join(
                str(s.get("name"))
                + (f" (X={s['x']})" if s.get("x") is not None else "")
                + (f" → {', '.join(t.get('name', '?') for t in s.get('targets', []))}" if s.get("targets") else "")
                for s in stack
            )
        )
    for key, label in (("revealed", "Revealed"), ("looked_at", "Looked at")):
        for pile in result.get(key) or []:
            if isinstance(pile, dict):
                names = ", ".join(str(c.get("name")) for c in pile.get("cards") or [] if isinstance(c, dict))
                out.append(f"{label} ({pile.get('name')}): {names}")
    if result.get("incoming_attackers"):
        out.append(
            "Attacking you: "
            + ", ".join(
                f"{a.get('name')} {a.get('power')}/{a.get('toughness')} [{a.get('id')}]"
                + (f" (needs {a['min_blockers']} or more blockers)" if a.get("min_blockers") else "")
                for a in result["incoming_attackers"]
            )
        )
    if result.get("already_attacking"):
        out.append("Already attacking: " + ", ".join(str(a.get("name")) for a in result["already_attacking"]))
    chat = result.get("recent_chat")
    if chat:
        out.append("Messages: " + " | ".join(str(c) for c in chat[-4:]))
    return "\n".join(o for o in out if o)


def render_question(result: dict) -> tuple[str, list[str]]:
    """The question and its legal option ids, as the person would see them."""
    options = options_for(result)
    source = result.get("source")
    asks = f"{source['name']} asks: " if isinstance(source, dict) and source.get("name") else ""
    lines = [f"Question: {asks}{result.get('message') or 'Your move.'}"]
    kind = decision_kind(result)
    if kind == "amount":
        lines.append(f"(an amount between {result.get('min')} and {result.get('max')}: answer amt:N)")
    if kind == "attackers":
        defenders = [d for d in (result.get("defenders") or []) if isinstance(d, dict)]
        if len(defenders) > 1:
            who = ", ".join(f"{d.get('name')} [{d.get('id')}]" for d in defenders)
            lines.append(
                f"(declare attackers with a defender each: atk:id>defender,id>defender or atk:all>defender; defenders: {who}; or no)"
            )
        else:
            lines.append("(declare attackers: atk:all, atk:id,id, or no)")
    if kind == "blockers":
        lines.append("(declare blockers: blk:blocker:attacker,... using ids from the attackers above, or no)")
        # Which pairs the rules allow (the seat's `can_block`): a flyer is
        # blockable only by a flyer or reach, and so on.
        for c in result.get("choices") or []:
            if isinstance(c, dict) and c.get("choice_type") == "blocker" and isinstance(c.get("can_block"), list):
                can = ", ".join(str(x) for x in c["can_block"])
                why = f"nothing ({c['block_reason']})" if c.get("block_reason") else "nothing"
                lines.append(f"  {c.get('name')} [{c.get('id')}] can block: {can or why}")
    if kind == "confirm" and answer_key(result):
        # "Always answer this the same way" (docs/board-ui.md "Remembered
        # answers"): a Soul Warden's "gain 1 life?" is a model call per creature
        # otherwise. The memory is this pilot's own, so the option ids are its
        # own too — the engine keeps no answer for a seat nobody is sitting in.
        lines.append("(answer always:yes or always:no to give this answer to this question for the rest of the game)")
    if result.get("note") and kind == "target":
        # The engine refused the pick this seat just made and is asking again
        # (#94: Ground Seal, a graveyard card that cannot be targeted). Said
        # as that, or a pilot picks the refused target until its tries run out.
        lines.append(f"(your last pick was refused — {result['note']} Pick something else, or decline if you can.)")
    elif result.get("note"):
        # The engine's order on a mana prompt with a special payment: sources first.
        lines.append(f"({result['note']})")
    divide = divide_prompt(result)
    if divide:
        # Divided damage: the same sentence the board shows (one target takes
        # the whole amount; the engine never re-offers a chosen target).
        lines.append(f"({divide['text']})")
    if result.get("chosen"):
        # A several-targets prompt past its first pick: what is chosen already,
        # and that "no" here is the engine's Done, not a cancel.
        lines.append(
            f"(already chosen: {', '.join(str(x) for x in result['chosen'])}; no = {result.get('done_text') or 'done'})"
        )
    if result.get("searchable"):
        # A long list (a creature type): the first few as options, the rest by
        # name — txt:<exact text> is legal for any item on the list.
        shown = options[:SEARCHABLE_SHOWN]
        rest = [o for o in options[SEARCHABLE_SHOWN:] if o.id != "no"]
        for o in shown:
            lines.append(f"  {o.id}: {o.label}")
        if rest:
            names = ", ".join(o.label for o in rest[:40])
            more = f", … ({len(rest) - 40} more)" if len(rest) > 40 else ""
            lines.append(f"  … or txt:<exact name> for any of: {names}{more}")
        passes = [o for o in options[SEARCHABLE_SHOWN:] if o.id == "no"]
        for o in passes:
            lines.append(f"  {o.id}: {o.label}")
        return "\n".join(lines), [o.id for o in options]
    for o in options:
        extra = f" — {o.detail.splitlines()[0]}" if o.detail else ""
        lines.append(f"  {o.id}: {o.label}{extra}")
    ids = [o.id for o in options]
    if kind == "confirm" and answer_key(result):
        ids += [f"always:{o.id}" for o in options if o.id in ("yes", "no")]
    return "\n".join(lines), ids


def legal(option: str, ids: list[str], result: dict) -> bool:
    """An option is legal when it is listed, or a well-formed combat batch over listed creatures."""
    if option in ids:
        return True
    choices = result.get("choices") or []
    if option.startswith("atk:") and decision_kind(result) == "attackers":
        attackers = {str(c.get("id")) for c in choices if c.get("choice_type") == "attacker"}
        defenders = {str(d.get("id")) for d in result.get("defenders") or [] if isinstance(d, dict)}
        picked = [x for x in option[4:].split(",") if x]
        if not picked:
            return False
        for entry in picked:
            attacker, sep, defender = entry.partition(">")
            if attacker == "all":
                if len(picked) != 1 or not any(c.get("choice_type") == "special" for c in choices):
                    return False
            elif attacker not in attackers:
                return False
            if sep and defender not in defenders:
                return False
        return True
    if option.startswith("blk:") and decision_kind(result) == "blockers":
        # Blockers and attackers must be listed, and each pair among the
        # blocker's `can_block` when the engine says (flying, menace's
        # per-pair half, attacking someone else at a pod).
        blockers = {str(c.get("id")): c for c in choices if c.get("choice_type") == "blocker"}
        attackers = {str(a.get("id")) for a in result.get("incoming_attackers") or []}
        pairs = [x for x in option[4:].split(",") if x]
        if not pairs:
            return False
        for pair in pairs:
            b, _, a = pair.partition(":")
            if b not in blockers or a not in attackers:
                return False
            legal = blockers[b].get("can_block")
            if isinstance(legal, list) and a not in [str(x) for x in legal]:
                return False
        return True
    if option.startswith("txt:") and result.get("action_type") == "GAME_CHOOSE_CHOICE":
        text = option[4:]
        return any(isinstance(c, dict) and c.get("description") == text for c in choices)
    if option.startswith("amt:") and decision_kind(result) == "amount":
        try:
            n = int(option[4:])
        except ValueError:
            return False
        return int(result.get("min") or 0) <= n <= int(result.get("max") or 0)
    return False


def safe_default(ids: list[str], result: dict) -> str:
    """Pass / decline when allowed, else the first legal option."""
    if "no" in ids:
        return "no"
    return ids[0] if ids else "no"


def routine(result: dict, user: str, remembered: dict[str, str] | None = None) -> str | None:
    """Answers that need no model: empty windows, Arena-style routine passes,
    mulligans by land count, the starting player, mana prompts (auto-pay failed),
    and a yes/no this pilot has already said to answer the same way every time
    (`remembered`, keyed as the engine keys it)."""
    # No Begin Combat stop for a pilot: a model call per combat with an
    # instant in hand is the cost, and it has the after-blocks window.
    if is_empty_priority_window(result) or should_auto_pass(result, user, begin_combat=False):
        return "no"
    action = result.get("action_type")
    message = str(result.get("message") or "").lower()
    if action == "GAME_ASK" and remembered:
        # The answer the model already gave for this question: no call at all
        # (docs/board-ui.md "Remembered answers").
        key = answer_key(result)
        if key is not None and key in remembered:
            return remembered[key]
    if action == "GAME_ASK" and "mulligan" in message:
        hand = result.get("your_hand") or []
        lands = sum(1 for c in hand if c.get("is_land"))
        return "no" if 2 <= lands <= 5 or len(hand) <= 5 else "yes"
    if action == "GAME_TARGET" and "starting player" in message:
        for i, c in enumerate(result.get("choices") or []):
            if c.get("is_you"):
                return f"idx:{i}"
        return "idx:0"
    if action in ("GAME_PLAY_MANA", "GAME_PLAY_XMANA"):
        # The seat's own suggested payment (#84): the prompt reached a pilot
        # because the silent path stepped aside (floating mana, a spell that
        # cares about colour), not because nothing could pay — take it as a
        # whole, no model call. Otherwise cancel — unless the engine offers an
        # alternate payment (convoke, delve), which is the model's call.
        suggested = result.get("suggested")
        if isinstance(suggested, list) and suggested and not has_special_action(result):
            return "pay:" + ",".join(str(int(i)) for i in suggested)
        return None if has_special_action(result) else "no"
    if (
        action == "GAME_TARGET"
        and all(c.get("target_type") == "ability" for c in (result.get("choices") or []))
        and result.get("choices")
    ):
        # Trigger order: the engine's own order, and the rest of the run with
        # it (one answer, not one per trigger — the engine merges identical
        # triggers only when every one still waiting reads the same).
        return "auto:0"
    return None


class LLMPilot:
    """Drives one AI seat through the seat host with an LLM choosing among the engine's options."""

    def __init__(self, game: Any, seat: Any, system_prompt: str, provider: Provider):
        self.game = game  # XMageGame: next_decision/answer/stream/display/owner/game_dir
        self.seat = seat  # AISeat: user, label, llm_calls, llm_errors, gave_up
        self.system_prompt = system_prompt
        self.provider = provider  # one instance per pilot: it keeps the connection pool
        self.stats = PilotStats()
        # "Always answer this the same way", as the model asked for it: the
        # question's key -> yes/no. The pilot's own map, not the engine's — a
        # seat nobody sits in keeps its policy where its other policy is.
        self.remembered: dict[str, str] = {}
        self.log = PilotLog(game.game_dir / f"{seat.user}_llm.jsonl")
        self._llm_ms: float | None = None  # model time inside the decision being answered; None = no call

    async def run(self) -> None:
        from fullpod_server.xmage_game import HumanSeat

        h = HumanSeat(seat=self.seat.seat, user=self.seat.user, dck=self.seat.dck, label=self.seat.label)
        self.log.write(
            type="game_start", seat=self.seat.seat, model=self.provider.model("pilot"), label=self.seat.label
        )
        result = await self.game.next_decision(h)
        while True:
            if is_game_over(result):
                return
            if not result.get("action_pending"):
                result = await self.game.next_decision(h)
                continue
            # The seat's own clock starts where the engine's question reaches
            # it and stops when the engine has the answer: what the engine
            # waited for, model call or not (docs/app-health.md).
            asked = time.monotonic()
            self._llm_ms = None
            option = routine(result, self.seat.user, self.remembered)
            question, ids = render_question(result)
            if option is None:
                option = await self.decide(result, question, ids)
            if option.startswith("always:"):
                choice = option.removeprefix("always:").partition(":")[0]
                key = answer_key(result)
                if key is not None:
                    self.remembered[key] = choice
                option = choice
            answered = await self.game.answer(h, action_args_for(option))
            if not answered.get("success"):
                self.stats.invalid += 1
                log_event(
                    logger,
                    "pilot.rejected",
                    logging.WARNING,
                    game_id=self.game.game_dir.name,
                    seat=self.seat.seat,
                    option=option,
                    error=answered.get("error"),
                )
                fallback = safe_default(ids, result)
                if fallback != option:
                    await self.game.answer(h, action_args_for(fallback))
            self.log.write(
                type="tool_call",
                tool="choose_action",
                option=option,
                kind=decision_kind(result),
                result={"error": answered.get("error")} if not answered.get("success") else {"ok": True},
                decision_ms=round((time.monotonic() - asked) * 1000),
                llm_ms=None if self._llm_ms is None else round(self._llm_ms),
            )
            self._remember(result, option)
            result = await self.game.next_decision(h)

    def _remember(self, result: dict, option: str) -> None:
        ctx = str(result.get("context") or "").split(" (")[0]
        self.stats.memory.append(f"{ctx}: {str(result.get('message') or '')[:60]} → {option}")
        del self.stats.memory[:-MEMORY]

    def _stopped_spending(self) -> tuple[bool, bool]:
        """(the box's daily budget is spent, this game is past its overrun on an empty balance)."""
        return ledger().over_budget(), credits().on_autopilot(self.game.owner, self.game.game_dir.name)

    async def decide(self, result: dict, question: str, ids: list[str]) -> str:
        """One model call, one reprompt on an illegal answer, then the safe default."""
        # A running game is never stranded: it plays to the end even past the
        # balance. Only the box's own cap, or an overrun far past this game's
        # reservation on an empty balance, stops the spending (docs/credits.md).
        # One rollup read and one account read, off the loop: never the whole
        # ledger, once per decision (#132).
        over, broke = await asyncio.to_thread(self._stopped_spending)
        if self.stats.gave_up or over or broke:
            if not self.stats.gave_up:
                self.stats.gave_up = self.seat.gave_up = True
                why = "out of credit" if broke else "budget reached"
                await self.game.stream.append(
                    "error", {"message": f"{self.seat.label}: {why} — on autopilot (safe defaults)"}
                )
            return safe_default(ids, result)
        prompt = render_situation(result, self.game.display) + "\n\n" + question
        if self.stats.memory:
            prompt = "Your recent decisions:\n" + "\n".join(self.stats.memory) + "\n\n" + prompt
        option = await self._call(prompt)
        if option is not None and legal(option, ids, result):
            return option
        if option is not None:
            self.stats.invalid += 1
            log_event(
                logger,
                "pilot.invalid",
                logging.INFO,
                game_id=self.game.game_dir.name,
                seat=self.seat.seat,
                option=option,
            )
            retry = await self._call(
                prompt
                + f"\n\nYour answer '{option}' is not a legal option. Answer with exactly one of: {', '.join(ids)}"
            )
            if retry is not None and legal(retry, ids, result):
                return retry
            self.stats.invalid += 1
        return safe_default(ids, result)

    async def _call(self, prompt: str) -> str | None:
        """The model's option id, or None on any failure (counted, reported, bounded)."""
        started = time.monotonic()
        try:
            option = await self._call_model(prompt)
            self.stats.consecutive_errors = 0
            ms = (time.monotonic() - started) * 1000
            self._llm_ms = (self._llm_ms or 0.0) + ms
            self.log.write(type="llm_response", llm_ms=round(ms), option=option)
            return option
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._llm_ms = (self._llm_ms or 0.0) + (time.monotonic() - started) * 1000
            self.stats.llm_errors += 1
            self.seat.llm_errors = self.stats.llm_errors
            self.stats.consecutive_errors += 1
            msg = f"{type(exc).__name__}: {str(exc)[:200]}"
            self.log.write(type="llm_error", message=msg)
            log_event(
                logger,
                "pilot.llm_error",
                logging.WARNING,
                game_id=self.game.game_dir.name,
                seat=self.seat.seat,
                n=self.stats.llm_errors,
                message=msg,
            )
            if self.stats.llm_errors == 1 or self.stats.llm_errors % 10 == 0:
                # The provider's words (`msg`) stay in the pilot log and the
                # server log: the stream is public, and an error body can name
                # the account, the key's limits or the request.
                await self.game.stream.append(
                    "error",
                    {"message": f"{self.seat.label}: LLM error #{self.stats.llm_errors} — the model call failed"},
                )
            if self.stats.consecutive_errors >= MAX_CONSECUTIVE_ERRORS and not self.stats.gave_up:
                self.stats.gave_up = self.seat.gave_up = True
                await self.game.stream.append(
                    "error",
                    {
                        "message": f"{self.seat.label} gave up: {MAX_CONSECUTIVE_ERRORS} LLM errors in a row — on autopilot"
                    },
                )
            return None

    async def _call_model(self, prompt: str) -> str | None:
        completion = await self.provider.acomplete(
            "pilot", self.system_prompt, prompt, max_tokens=200, timeout=60, tool=TOOL, cache_system=True
        )
        self.stats.llm_calls += 1
        self.seat.llm_calls = self.stats.llm_calls
        # The row, its rollups and the account's charge are store writes: off the loop.
        await asyncio.to_thread(
            ledger().record_completion,
            "pilot",
            completion,
            user=self.game.owner or self.game.player_name,
            game_id=self.game.game_dir.name,
            seat=self.seat.seat,
        )
        if completion.tool_input is None:
            return None
        option = str(completion.tool_input.get("option") or "").strip()
        reason = str(completion.tool_input.get("reason") or "").strip()
        if reason:
            await self.game.stream.append("ai.thought", {"text": reason[:300], "option": option}, seat=self.seat.seat)
        return option or None
