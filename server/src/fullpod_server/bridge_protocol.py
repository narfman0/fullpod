"""Pure translation between the engine's decision results and human-facing decisions.

The engine (docs/engine.md) returns a pending decision as a result (message,
response_type, choices, combat info, ...) — the shape mage-bench's bridge
once published, kept because pilots, replays and fixtures speak it. These functions turn that into
DecisionOptions for the browser, and a chosen option id back into
choose_action arguments. Pure functions — unit tested without any JVM.

Option id encoding (round-tripped through the client untouched):
  idx:N        -> {"choice": "N"}   pick choices[N]
  pay:3,5,9,9  -> {"pay": [3, 5, 9, 9]}  a mana prompt paid as a whole: the
                                             sources to tap, a pool colour once
                                             per pip (the seat taps them with no
                                             further question; #84)
  yes / no     -> {"choice": ...}   boolean answers, decline, pass
  atk:all      -> {"attackers": "all"}
  atk:p1,p2    -> {"attackers": "p1,p2"}      batch attack (client-composed)
  atk:p1>P2,p3>P3, atk:all>P2                  … each attacker's defender (a pod:
                                             the engine asks who each attacks;
                                             `defenders` lists them) — the seat
                                             answers the engine's questions
  blk:p5:p1,.. -> {"blockers": "p5:p1,.."}    batch block, blocker:attacker
  amt:N        -> {"amount": N}
  amts:a,b,c   -> {"amounts": [a, b, c]}   one per item of a multi_amount
  pile:N       -> {"pile": N}          which of two piles (Fact or Fiction)
  txt:Elf      -> {"text": "Elf"}      a list question by its text (a searchable list)
  always:yes   -> {"choice": "yes", "remember": "ability"}   answer, and let the
  always:no:text -> {"choice": "no", "remember": "text"}     engine answer it from
                                             now on — for this asking ability, or
                                             for any card asking this question
                                             (docs/board-ui.md "Remembered answers")
  auto:N       -> {"choice": "N", "remember": "rest"}  trigger order: this one
                                             first, the rest of the run in the
                                             engine's order with no further
                                             question ("Auto-order", one round trip)

Decision kinds (`decision_meta`): what interaction the client should offer.
  priority   choose a card to cast/play/activate, or pass  (tap the card)
             — routine windows are auto-passed per STOPS_* unless full control;
             a mana source (ref kind "mana") taps for floating mana first
  attackers  multi-select your creatures                    (tap, then Attack)
  blockers   pair your creatures with incoming attackers    (tap blocker, tap attacker)
  target     pick one permanent/player/card                 (tap it)
  mana       pick a mana source to tap                      (tap it)
  confirm    yes/no question                                (buttons)
  choice / amount / pile                                    (buttons)
  multi_amount  distribute a total across items             (steppers; amts:a,b,c)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from fullpod_server.decisions import DecisionOption


def summarize_decision(result: dict) -> str:
    """Human-readable prompt for a pending decision."""
    parts = []
    context = result.get("context")
    if context:
        parts.append(f"[{context}]")
    message = result.get("message")
    if message:
        parts.append(str(message))
    if result.get("combat_phase"):
        parts.append(f"Combat: {result['combat_phase'].replace('_', ' ')}.")
    incoming = result.get("incoming_attackers")
    if incoming:
        names = ", ".join(str(a.get("name", a)) for a in incoming)
        parts.append(f"Incoming attackers: {names}.")
    hand = result.get("your_hand")
    if hand:
        names = ", ".join(str(c.get("name", "?")) for c in hand)
        parts.append(f"Your hand: {names}.")
    return " ".join(parts) or "Your move."


# Ability rules can run long (Meren's end-step trigger is two sentences); the
# button needs enough to tell two triggers apart, not the whole card.
_ABILITY_TEXT_MAX = 140


def _choice_label(choice: dict) -> str:
    label = str(
        choice.get("name") or choice.get("description") or choice.get("text") or f"option {choice.get('index')}"
    )
    # "Pick triggered ability" offers one entry per trigger, all named after
    # their source. Two triggers off the same permanent are then indistinguishable,
    # so the rule text is what makes the choice answerable — for the LLM pilots as
    # much as for the board UI. (The engine orders identical triggers by itself
    # only when every trigger still waiting reads the same; one different text and
    # each is a question, the identical ones too — report b1e2a45dc3's fifty-three.
    # That is what `auto:N` is for.)
    if choice.get("target_type") == "ability":
        text = str(choice.get("text") or "").strip()
        if text and text != label:
            if len(text) > _ABILITY_TEXT_MAX:
                text = text[: _ABILITY_TEXT_MAX - 1].rstrip() + "…"
            label = f"{label} — {text}"
    action = choice.get("action")
    if action == "mana":
        # offer_mana_sources: tapping a permanent for mana ahead of a cast, so
        # the player decides what pays (Crystal Vein's sacrifice, not the Forest).
        return f"{label} (tap for mana)"
    if choice.get("choice_type") in ("tap_source", "mana_source") and choice.get("ability"):
        # A mana prompt lists one choice per ability, so a source with two
        # (Crystal Vein) is two choices of the same name: the ability is the label.
        ability = str(choice["ability"])
        produces = str(choice.get("produces") or "")
        # And when the board makes something else of it — a doubler, a count
        # the text leaves open ("for each Swamp") — the button says what it
        # makes, not only what it reads.
        made = f" · makes {produces}" if produces and produces not in ability else ""
        return f"{label} — {ability}{made}"
    # From the graveyard or exile the way it is cast rides in the cost's
    # place ("Flashback {2}{U}"; docs/board-ui.md "Closed zones").
    cost = (
        choice.get("ability")
        if choice.get("from") in ("graveyard", "exile") and choice.get("ability")
        else choice.get("mana_cost")
    )
    # Where a play comes from when it isn't the hand: the command zone, a
    # library whose top is public (Courser of Kruphix), the graveyard, exile.
    origin = f"from {choice['from']}" if choice.get("from") else None
    suffix = " · ".join(str(x) for x in (action, cost, origin) if x)
    label = f"{label} ({suffix})" if suffix else label
    if choice.get("chosen"):
        # A several-targets prompt re-offering a pick (a card search does):
        # the engine removes it when picked again.
        label = f"{label} (chosen — pick again to remove)"
    return label


def _choice_detail(choice: dict) -> str:
    abilities = choice.get("mana_abilities")
    if isinstance(abilities, list) and abilities:
        return "\n".join(str(a) for a in abilities)
    # A mana prompt's source: the one ability tapping it would use ("{T}: Add
    # {G}."), which is how the client keeps a running total of what the
    # selected sources make (docs/board-ui.md "Paying with several sources").
    if choice.get("choice_type") in ("tap_source", "mana_source") and choice.get("ability"):
        return str(choice["ability"])
    # The engine's "Special" answer (convoke, delve; Channel): the keyword's
    # reminder text is the button's title (docs/board-ui.md "Convoke and delve").
    if choice.get("choice_type") == "special" and choice.get("ability"):
        return str(choice["ability"])
    return ""


def has_special_action(result: dict) -> bool:
    """A mana prompt or priority window offering one of the engine's special
    actions (convoke, delve, improvise, assist; Channel's life for mana)."""
    return any(
        isinstance(c, dict) and c.get("choice_type") == "special" and c.get("id") == "special"
        for c in (result.get("choices") or [])
    )


# The zones a seat's board shows (`Views.playerInfo`), plus the command zone a
# commander carries its own `zone` for and the stack the same result lists. A
# card the board shows nowhere is `HIDDEN`: the seat can't see it, which for a
# card search means the library (its own, or another seat's — Bribery) or
# another seat's hand. The engine knows the exact zone
# (`game.getState().getZone`) and doesn't send it; this is what the result
# already on the wire can say, and it is enough to tell a library search from a
# graveyard search or a hand discard.
_BOARD_ZONES = ("hand", "battlefield", "graveyard", "exile")
HIDDEN = "hidden"


def _zone_index(result: dict) -> dict[str, str]:
    """Where the result can see each card it shows, by engine short id."""
    index: dict[str, str] = {}
    for player in result.get("board") or []:
        if not isinstance(player, dict):
            continue
        for zone in _BOARD_ZONES:
            for card in player.get(zone) or []:
                if isinstance(card, dict) and card.get("id"):
                    index.setdefault(str(card["id"]), zone)
        for card in player.get("commanders") or []:
            # A commander says where it is itself ("command" while it sits in
            # the zone, else the zone the card went to); older records are names.
            if isinstance(card, dict) and card.get("id"):
                index.setdefault(str(card["id"]), str(card.get("zone") or "command"))
    for item in result.get("stack") or []:
        # A spell is a card target too (`Views.targetInfo` types every
        # non-permanent `CardView` as a card), so countering one would read as
        # a search of a zone nobody can see. The stack is in the same result:
        # a spell target says `stack`, and only a card no zone claims is
        # `HIDDEN`. An ability on the stack carries its own id, not its
        # source's, so nothing on the battlefield is relabelled.
        if isinstance(item, dict) and item.get("id"):
            index.setdefault(str(item["id"]), "stack")
    return index


def search_zone(result: dict) -> str | None:
    """The one zone a card search picks from, when every choice is a card and
    they all sit in the same zone: "library" searches read as `HIDDEN`, a
    graveyard search as "graveyard", a hand discard as "hand", a counterspell's
    target as "stack". None when the
    decision isn't a card search, or its cards come from several zones (an
    "in a graveyard or in exile" target) — the client only draws the rest of a
    zone it can name (docs/board-ui.md "The rest of your deck, dimmed")."""
    if result.get("action_type") != "GAME_TARGET":
        return None
    choices = [c for c in (result.get("choices") or []) if isinstance(c, dict)]
    if not choices or any(c.get("target_type") != "card" or not c.get("id") for c in choices):
        return None
    zones = _zone_index(result)
    found = {zones.get(str(c["id"]), HIDDEN) for c in choices}
    return found.pop() if len(found) == 1 else None


def _choice_ref(choice: dict, zones: dict[str, str] | None = None) -> dict | None:
    """Board reference for a choice, if it points at a card/permanent/player."""
    kind = choice.get("action") or choice.get("choice_type") or choice.get("target_type")
    if choice.get("target_type") == "player":
        return {"player": str(choice.get("name")), "kind": "target"}
    if kind == "attacker" and isinstance(choice.get("defenders"), list):
        # An attacker that may attack only some of the defenders (goaded, "can't attack you").
        return {
            "card": str(choice.get("id")),
            "kind": "attacker",
            "name": str(choice.get("name")),
            "defenders": [str(x) for x in choice["defenders"]],
        }
    if kind == "blocker" and isinstance(choice.get("can_block"), list):
        # The attackers this creature may block (flying, "can't be blocked
        # except by…", attacking someone else at a pod); empty with the reason
        # when it can block none (docs/board-ui.md "Blocking").
        ref = {
            "card": str(choice.get("id")),
            "kind": "blocker",
            "name": str(choice.get("name")),
            "can_block": [str(x) for x in choice["can_block"]],
        }
        if choice.get("block_reason"):
            ref["block_reason"] = str(choice["block_reason"])
        return ref
    if "description" in choice and (choice.get("card") or choice.get("id")):
        # A list question's item with a card behind it (the engine's hintData:
        # a replacement effect's source, a dungeon room's card): open it like
        # any option's card (docs/board-ui.md "List questions").
        ref: dict = {"kind": "choice", "name": str(choice.get("card") or choice.get("description"))}
        if choice.get("id"):
            ref["card"] = str(choice["id"])
        return ref
    obj_id = choice.get("id")
    if not obj_id or kind in ("special", "pool_mana"):
        return None
    ref = {"card": str(obj_id), "kind": str(kind or "target")}
    # The card's exact name, so the client can open the card sheet for an
    # option whose card isn't on the board (library search, graveyard picks,
    # reveal-and-choose) instead of showing a bare label. Ability options are
    # named after their source card by the bridge, so this links those too.
    name = choice.get("name")
    if name:
        ref["name"] = str(name)
    if choice.get("target_type") == "card":
        # Which zone a card target is being picked from, so the client can tell
        # a library search (nothing visible: `HIDDEN`) from a graveyard search
        # or a hand discard, which are zones it already shows in full. A
        # permanent is on the battlefield by definition and carries none.
        ref["zone"] = (zones or {}).get(str(obj_id), HIDDEN)
    return ref


def decision_kind(result: dict) -> str:
    """Which interaction the client should offer for a pending ActionResult."""
    response_type = result.get("response_type")
    action_type = result.get("action_type")
    combat_phase = result.get("combat_phase")
    if combat_phase == "declare_attackers":
        return "attackers"
    if combat_phase == "declare_blockers":
        return "blockers"
    if action_type in ("GAME_PLAY_MANA", "GAME_PLAY_XMANA"):
        return "mana"
    if action_type == "GAME_TARGET":
        return "target"
    if action_type == "GAME_SELECT" and response_type == "select":
        return "priority"
    if response_type == "boolean":
        return "confirm"
    if response_type == "amount":
        return "amount"
    if response_type == "multi_amount":
        return "multi_amount"
    if response_type == "pile":
        return "pile"
    return "choice"


def decision_meta(result: dict, *, holding: str | None = None) -> dict:
    """Extra request fields the client uses to drive on-board interaction.
    `holding` is the label of a "Pass until…" hold that is still armed behind
    this question (docs/board-ui.md "Hold Pass"): the client says so and
    offers to stop, which it cannot work out from the stream on its own."""
    kind = decision_kind(result)
    meta: dict = {"kind": kind, "multi": kind in ("attackers", "blockers")}
    if holding:
        meta["holding"] = holding
    for key in ("context", "required", "can_cancel", "combat_phase", "note", "done_text", "can_take_back"):
        if result.get(key) is not None:
            meta[key] = result[key]
    if result.get("chosen"):
        # A several-targets prompt on its second round and after: the picks so
        # far, which the board marks selected (docs/board-ui.md "Several targets").
        meta["chosen"] = [str(x) for x in result["chosen"]]
    if kind == "confirm" and can_remember(result):
        # What this answer is remembered by (docs/board-ui.md "Remembered
        # answers"): the asking ability, and the question with the source's
        # name as {this}. Both go, because the panel offers both scopes.
        meta["auto_answer_text"] = str(result["auto_answer_text"])
        meta["original_id"] = str(result["original_id"])
    source = result.get("source")
    if isinstance(source, dict) and source.get("name"):
        # Which card is asking (docs/board-ui.md "Prompts name their source").
        meta["source"] = {"name": str(source["name"]), **({"id": str(source["id"])} if source.get("id") else {})}
    if kind == "amount":
        meta["min"] = int(result.get("min") or 0)
        meta["max"] = int(result.get("max") or 0)
    if kind == "mana":
        cost, paying_for = mana_prompt_parts(str(result.get("message") or ""))
        if cost:
            meta["cost"] = cost
        if paying_for:
            meta["paying_for"] = paying_for
        suggested = result.get("suggested")
        if isinstance(suggested, list) and suggested:
            # The seat's suggested payment (docs/board-ui.md "Paying with
            # several sources"): the options to pay with, a pool colour once
            # per pip. The board opens with them selected; Pay sends `pay:`.
            meta["suggested"] = [f"idx:{int(i)}" for i in suggested]
    if kind == "pile":
        for key in ("pile1", "pile2"):
            meta[key] = [str(c.get("name") or "?") for c in (result.get(key) or []) if isinstance(c, dict)]
    if kind == "choice":
        # A list question: the engine's sub-message, and a search box for a
        # long list (a creature type is ~300 items).
        for key in ("searchable", "sub_message"):
            if result.get(key):
                meta[key] = result[key]
    if kind == "multi_amount":
        # Selvala's "Distribute mana among colors": one stepper per item with
        # its own bounds, and a total the engine holds you to.
        meta["items"] = [
            {
                "description": str(it.get("description") or ""),
                "min": int(it.get("min") or 0),
                "max": int(it.get("max") or 0),
                "default": int(it.get("default") or 0),
            }
            for it in (result.get("items") or [])
            if isinstance(it, dict)
        ]
        meta["total_min"] = int(result.get("total_min") or 0)
        meta["total_max"] = int(result.get("total_max") or 0)
    if kind == "attackers":
        # A pod: who can be attacked — players, planeswalkers, battles — with
        # ids the client sends back as `atk:p1>P2` (docs/board-ui.md "Attacking
        # at a pod"); an attacker restricted to some of them (goaded) carries
        # its own subset on the option (`defenders` on the choice). The empty
        # re-ask once everything is attacking is the engine's confirm.
        defenders = [
            {k: str(d[k]) for k in ("id", "name", "kind", "controller") if d.get(k)}
            for d in (result.get("defenders") or [])
            if isinstance(d, dict) and d.get("id")
        ]
        if defenders:
            meta["defenders"] = defenders
        if result.get("confirm"):
            meta["confirm"] = True
    if result.get("incoming_attackers"):
        # `min_blockers`: menace and its kin ("can't be blocked except by two
        # or more"), a check the engine makes of the whole declaration.
        meta["incoming_attackers"] = [
            {
                "id": a.get("id"),
                "name": a.get("name"),
                **({"min_blockers": int(a["min_blockers"])} if a.get("min_blockers") else {}),
            }
            for a in result["incoming_attackers"]
            if isinstance(a, dict)
        ]
    if result.get("already_attacking"):
        meta["already_attacking"] = [a.get("id") for a in result["already_attacking"] if isinstance(a, dict)]
    if result.get("stack"):
        meta["stack"] = [_stack_item(item) for item in result["stack"] if isinstance(item, dict)]
    zone = search_zone(result)
    if zone:
        meta["search_zone"] = zone
    divide = divide_prompt(result)
    if divide:
        meta["divide"] = divide
    return meta


# XMage's divided-damage prompt (HumanPlayer.chooseTargetAmount): "Select
# targets (selected 1 of 3, min 1) to divide 3 damage" — how many are picked,
# the most there can be, and the total being divided.
_DIVIDE_PROMPT = re.compile(
    r"selected (\d+) of (\d+)(?:, min (\d+))?\).*?to (divide|distribute) (\d+) (damage|counters)", re.I
)
# A stack target's name as the seat writes it: "Gadrak (5/4) (Eshki's)".
_TARGET_SUFFIX = re.compile(r"^(.*?)(?: \(-?\d+/-?\d+\))?(?: \(.*'s\))?$")
_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def _word(n: int) -> str:
    return _WORDS[n] if 0 <= n < len(_WORDS) else str(n)


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def divide_prompt(result: dict) -> dict | None:
    """A divided-damage (or distributed-counters) target prompt, said the way
    the rules work (docs/board-ui.md "Dividing damage"): rule 601.2d wants
    each target different and each given at least 1, so "all 3 on one
    creature" is one target and Done — which the engine's own text
    ("selected 1 of 3, min 1") never says. None for any other prompt.

    `chosen` names the picks so far, from the stack item that holds them;
    `text` is the sentence the board and the pilots both read."""
    if decision_kind(result) != "target":
        return None
    m = _DIVIDE_PROMPT.search(str(result.get("message") or ""))
    if not m:
        return None
    max_targets, total = int(m.group(2)), int(m.group(5))
    counters = m.group(6).lower() == "counters"
    what = f"{total} {'counters' if counters else 'damage'}"
    names: dict[str, str] = {}
    for item in result.get("stack") or []:
        for t in (item.get("targets") or []) if isinstance(item, dict) else []:
            if isinstance(t, dict) and t.get("id") and t.get("name"):
                names.setdefault(str(t["id"]), _TARGET_SUFFIX.match(str(t["name"])).group(1))
    chosen = [{"id": str(c), "name": names.get(str(c), "that target")} for c in result.get("chosen") or []]
    picked = [c["name"] for c in chosen]
    # The engine stops asking by itself once the targets reach the total
    # (each then takes 1) or the most the spell allows.
    more = len(chosen) < min(max_targets, total)
    takes = "gets" if counters else "takes"
    if not chosen:
        verb = "Distribute" if counters else "Divide"
        text = (
            f"{verb} {what} among up to {_word(max_targets)} different targets: "
            f"pick one and it {takes} all {total}, or pick more to split it."
        )
    elif len(chosen) == 1:
        text = f"{picked[0]} {takes} all {total}" + (
            " — Done, or pick another target to split it." if more else " — Done."
        )
    elif len(chosen) == total:
        text = f"{_and(picked)} {'get' if counters else 'take'} 1 each — Done."
    else:
        text = f"{_and(picked)} split {what} — Done, then choose how much each {takes}" + (
            "; or pick another target." if more else "."
        )
    return {
        "total": total,
        "what": "counters" if counters else "damage",
        "max_targets": max_targets,
        "chosen": chosen,
        "text": text,
    }


_MANA_PROMPT = re.compile(r"^\s*Pay\s*((?:\{[^{}]+\})+)\s*(.*)$")


def mana_prompt_parts(message: str) -> tuple[str, str]:
    """The engine's mana prompt is "Pay {1}{G}Tribute to the Wild" (the
    unpaid cost, then the spell's name with its HTML wrapper stripped): the
    cost still owed and what it is for, or empty strings when the message
    has another shape."""
    m = _MANA_PROMPT.match(message)
    if not m:
        return "", ""
    return m.group(1), m.group(2).strip()


def _stack_item(item: dict) -> dict:
    """One stack entry for the client: enough to render and inspect it (name,
    whose it is, what it targets), nothing bulky. The bridge builds these in
    top-of-stack-first order (BridgeCardFormatter.buildStackItems)."""
    out: dict = {"name": str(item.get("name", "?"))}
    # `kind` (pin/2026-09-28b): what put it there — "spell", "activated" or
    # "triggered". A hold through the stack reads a new trigger as the stack
    # resolving and a new spell or activation as a seat responding.
    for key in ("id", "kind", "source_card", "ability_text", "owner"):
        if item.get(key):
            out[key] = str(item[key])
    if item.get("x") is not None:
        out["x"] = int(item["x"])  # the announced X (Blaze for 5)
    targets = item.get("targets")
    if isinstance(targets, list):
        refs = [
            {"id": str(t["id"]), "name": str(t.get("name", "?"))}
            for t in targets
            if isinstance(t, dict) and t.get("id")
        ]
        if refs:
            out["targets"] = refs
    return out


def parse_context(context: str | None) -> dict:
    """Parse the bridge's "T3 Precombat Main/Precombat Main (You-1a2b) YOUR_MAIN"."""
    out: dict = {"turn": None, "phase": "", "step": "", "active": ""}
    if not context:
        return out
    m = re.match(r"^T(\d+)\s*([^(]*)(?:\(([^)]*)\))?", context)
    if not m:
        return out
    out["turn"] = int(m.group(1))
    phase_step = m.group(2).strip()
    phase, _, step = phase_step.partition("/")
    out["phase"] = phase.strip()
    out["step"] = (step or phase).strip()
    out["active"] = (m.group(3) or "").strip()
    return out


# Arena-style default stops. Everything else is passed automatically, unless
# the stack is non-empty (something to respond to) or full control is on.
# Two more windows are stops on a condition (docs/game-runtime.md "Smart
# stops", 2026-09-18): Begin Combat on either turn — the window reaches
# here only with a non-mana play, which at that step is instant-speed by
# the engine's own timing, so this is the tapper's window (tap their
# attacker before attacks, their blocker before yours) — and Declare
# Blockers on an opponent's turn once this seat has a blocker in combat,
# the defender's window for a pump, a fog or a trick after blocks.
STOPS_YOUR_TURN = frozenset({"Precombat Main", "Postcombat Main", "Declare Blockers"})
STOPS_THEIR_TURN = frozenset({"Declare Attackers", "End Turn"})
BEGIN_COMBAT = "Begin Combat"
DECLARE_BLOCKERS = "Declare Blockers"


def has_own_blocker(result: dict) -> bool:
    """A creature of this seat's is blocking in the current combat: the
    `combat` groups' blockers against the seat's own battlefield (a pod's
    combat lists every attacker, so the other seats' blockers are there too)."""
    mine = {
        str(c.get("id"))
        for p in (result.get("board") or [])
        if isinstance(p, dict) and p.get("is_you")
        for c in (p.get("battlefield") or [])
        if isinstance(c, dict) and c.get("id")
    }
    for g in result.get("combat") or []:
        for b in (g.get("blockers") or []) if isinstance(g, dict) else []:
            if isinstance(b, dict) and str(b.get("id")) in mine:
                return True
    return False


# What an attack can be aimed at besides a player (CR 506.3): the
# permanents a combat group's defender can be.
DEFENDER_TYPES = frozenset({"Planeswalker", "Battle"})


def attackers_on_you(result: dict) -> frozenset[str]:
    """The attackers in the current combat whose defender is this seat or a
    planeswalker or battle it controls. The bridge's combat groups name the
    defender (`defending`: the player's or the permanent's name,
    CombatGroupView.getDefenderName) but carry no id, so the match is by
    name against the seat's own board entry: its engine username, and the
    names of its own planeswalkers and battles. An opponent's same-named
    planeswalker (a copy of yours) reads as yours — the safe direction for
    every caller, which only ever asks more because of it."""
    own = next((p for p in (result.get("board") or []) if isinstance(p, dict) and p.get("is_you")), None)
    if own is None:
        return frozenset()
    names = {str(own.get("name") or "")} - {""}
    names |= {
        str(c.get("name"))
        for c in (own.get("battlefield") or [])
        if isinstance(c, dict) and c.get("name") and DEFENDER_TYPES & set(c.get("types") or [])
    }
    return frozenset(
        str(a.get("id") or a.get("name"))
        for g in (result.get("combat") or [])
        if isinstance(g, dict) and str(g.get("defending") or "") in names
        for a in (g.get("attackers") or [])
        if isinstance(a, dict)
    )


def should_auto_pass(result: dict, human_user: str, full_control: bool = False, *, begin_combat: bool = True) -> bool:
    """Pass a castable-but-routine priority window without asking.

    Applies only to plain priority (kind "priority"): never to combat
    declarations, targets, mana, questions, or when the stack is non-empty.
    `begin_combat=False` keeps the Begin Combat stop off — the pilots' choice,
    a model call per combat with an instant in hand being the cost.
    """
    if full_control or decision_kind(result) != "priority" or result.get("stack"):
        return False
    ctx = parse_context(result.get("context"))
    if not ctx["step"]:
        return False
    if begin_combat and ctx["step"] == BEGIN_COMBAT:
        return False
    if ctx["active"] == human_user:
        return ctx["step"] not in STOPS_YOUR_TURN
    if ctx["step"] == DECLARE_BLOCKERS and has_own_blocker(result):
        return False
    return ctx["step"] not in STOPS_THEIR_TURN


def is_empty_priority_window(result: dict) -> bool:
    """A priority stop with nothing to do: the engine's "play instants and
    activated abilities?" with no playable choices and no combat. Passing is
    the only meaningful answer, so the driver answers it itself. Mana sources
    (offer_mana_sources) don't count — floating mana with nothing to spend it
    on is not a reason to stop."""
    if result.get("action_type") != "GAME_SELECT" or result.get("combat_phase"):
        return False
    choices = result.get("choices") or []
    if result.get("response_type") == "boolean":
        return not choices
    return (
        result.get("response_type") == "select"
        and bool(choices)
        and all(isinstance(c, dict) and c.get("action") == "mana" for c in choices)
    )


_MANA_LOSS_PROMPT = "mana in your mana pool and it will be lost"


def declined_mana_loss(result: dict, args: dict) -> bool:
    """The seat answered "No" to the engine's "You still have mana in your
    mana pool and it will be lost. Pass anyway?" — it wants to spend the
    mana. The engine asks that when it is about to pass a window for the
    seat, and a No opens the window; the driver must then ask it rather than
    pass it again, or the question comes straight back (#53: nine Nos in a
    row with Savage Ventmaw's mana floating at declare attackers)."""
    return str(args.get("choice")) == "no" and _MANA_LOSS_PROMPT in str(result.get("message") or "")


# The loop detector (docs/game-runtime.md "Decisions in play"): a seat taking
# the same action over and over with nothing between it. Four distinct repeats
# is the threshold — over the nine goldens' 1,691 recorded decisions this key
# fires nothing at K=3 and above; a synthetic combo trips it on its fourth
# iteration. The count is the banner's alone: a round is read off the answers
# at its second pass, whatever has been counted (`LoopWatch.iteration`).
LOOP_REPEATS = 4


def _menu_names(result: dict) -> tuple[str, ...]:
    """The names on the menu, sorted — what the question offered, without the
    engine object ids that make a loop's every iteration look different."""
    return tuple(
        sorted(
            str(c.get("name") or c.get("description") or c.get("text") or "")
            for c in (result.get("choices") or [])
            if isinstance(c, dict)
        )
    )


def picked_name(result: dict, args: dict) -> str | None:
    """The name of what an answer picked, or None when there is no name behind
    it. A loop mints a fresh permanent every pass (Kiki-Jiki and a Conscripts;
    any token loop), so the engine id in the answer is different every
    iteration and the raw answer never repeats: the card's name is what does.

    None for a pass (`{"choice": "no"}` — a loop iteration always contains a
    real action, and counting passes is what makes a full-control turn of ten
    passed windows look like a loop), and for the answers with no card behind
    them at all — a batch of attackers or blockers, an amount, a list answered
    by its text.

    A bare `yes` is one of those: nothing is named behind it, and the
    questions answered `yes` over and over in an ordinary turn are the taxes
    and the optional triggers (paying {1} for an opponent's Rhystic Study four
    times is not a loop). A real loop's iteration contains a named action —
    the activation or the cast — and that is what fires.

    So is an entry of a list question (`GAME_CHOOSE_CHOICE`: a colour of
    mana, a creature type) and a player: a loop asks for them every time
    round, and a banner that reads "Blue 4 times" or the person's own name
    says nothing about what is looping (report ffeb05e591)."""
    if "choice" not in args:
        return None
    choice = str(args["choice"])
    if choice in ("no", "yes") or result.get("action_type") == "GAME_CHOOSE_CHOICE":
        return None
    # `action_args_for` sends a choice's index (`idx:N`); the goldens' recorder
    # and pilots send its engine short id. Either names the same menu entry.
    for c in result.get("choices") or []:
        if isinstance(c, dict) and choice in (str(c.get("index")), str(c.get("id"))):
            if c.get("target_type") == "player":
                return None
            return str(c.get("name") or c.get("description") or c.get("text") or choice)
    return None


def loop_key(result: dict, args: dict) -> tuple | None:
    """A seat's action, normalised so a loop's iterations key alike: what was
    asked, what was on the menu, and the name of what was picked — no engine
    object ids anywhere. None for an answer that isn't counted (see
    `picked_name`). The turn is deliberately out of the key: a loop lives
    inside one turn, and `LoopWatch` resets at the boundary."""
    name = picked_name(result, args)
    if name is None:
        return None
    return (str(result.get("action_type") or ""), str(result.get("message") or ""), _menu_names(result), name)


@dataclass(frozen=True)
class LoopHit:
    """One firing: the seat looping, what it keeps picking, how many times."""

    seat: str
    label: str
    repeats: int


# "Repeat ×N" (docs/game-runtime.md "Decisions in play"): the half of the loop
# detector that acts. The watch keeps each seat's accepted answers in order,
# finds the iteration in them, and a `Repeat` gives the same answers again —
# by name, to the engine's own questions, for as long as the questions are the
# ones the person answered by hand.
REPEAT_MAX = 100  # iterations one Repeat may ask for
_STEPS_KEPT = 256  # a seat's answers the watch remembers
_PERIOD_MAX = 64  # the longest iteration it looks for


def _stack_names(result: dict) -> tuple[tuple[str, ...], ...]:
    """What is on the stack, without the engine ids: a loop's every activation
    is a fresh object, and an opponent's response is a different stack."""
    return tuple(
        tuple(str(item.get(k) or "") for k in ("name", "kind", "source_card", "ability_text", "owner"))
        for item in (result.get("stack") or [])
        if isinstance(item, dict)
    )


def question_key(result: dict) -> tuple:
    """A question as a `Repeat` has to recognise it: what `loop_key` keeps of
    it, and what the detector can leave out and a replay cannot — the menu by
    its labels (a card's two mana abilities are two entries of one name), the
    window it is asked in, and the stack it is asked over. A replay answers
    only the question the person answered: an opponent's spell on the stack,
    another step, a menu one entry longer are each a different one."""
    return (
        str(result.get("action_type") or ""),
        str(result.get("message") or ""),
        tuple(sorted(_choice_label(c) for c in (result.get("choices") or []) if isinstance(c, dict))),
        str(result.get("context") or ""),
        _stack_names(result),
    )


def _replayable_answer(result: dict, args: dict) -> tuple | None:
    """An accepted answer as something that can be given again: `yes`/`no`
    as they are, a pick or a payment by the labels of the entries picked
    (their indexes and engine ids are this window's alone), and "Auto-order"
    by the label of the trigger put first — a permanent that re-enters with
    two triggers asks their order every time round, and the label carries the
    trigger's rule text, which is what tells two triggers of one source apart
    (report ffeb05e591: Soulbond and an enters trigger, 24 Auto-orders in one
    turn). None for an answer with only ids behind it — attackers, blockers —
    or one nothing here reads back (an amount, a pile, an answer the engine
    was told to remember: it is not asked that again): an iteration with one
    in it is not offered."""
    by_index = {
        str(c.get(k)): c
        for c in (result.get("choices") or [])
        if isinstance(c, dict)
        for k in ("index", "id")
        if c.get(k) is not None
    }
    if set(args) == {"choice"}:
        choice = str(args["choice"])
        if choice in ("yes", "no"):
            return ("choice", choice)
        picked = by_index.get(choice)
        return ("pick", _choice_label(picked)) if picked is not None else None
    if set(args) == {"choice", "remember"} and args["remember"] == "rest":
        picked = by_index.get(str(args["choice"]))
        return ("auto", _choice_label(picked)) if picked is not None else None
    if set(args) == {"pay"} and isinstance(args["pay"], list):
        picked_all = [by_index.get(str(i)) for i in args["pay"]]
        if not picked_all or any(p is None for p in picked_all):
            return None
        return ("pay", tuple(_choice_label(p) for p in picked_all if p is not None))
    return None


@dataclass(frozen=True)
class LoopStep:
    """One answer of a seat's, as the watch keeps it: the question, the answer
    in a form that can be given again (None: it cannot), the detector's own
    key for it (None: not a counted action), its line for the banner, and
    whether it is the seat doing something (`acts`: a cast, an activation or
    a land picked at priority — never a mana source tapped, a target, a
    payment or a pass)."""

    question: tuple
    answer: tuple | None
    key: tuple | None
    label: str
    acts: bool = False


def _acts(result: dict, args: dict) -> bool:
    """The answer picked something to cast, play or activate. A mana source
    tapped ahead of a cast (`action: mana`) is not that: two Forests tapped in
    one window are a payment being put together, not a round of anything."""
    choice = str(args.get("choice"))
    return any(
        isinstance(c, dict)
        and choice in (str(c.get("index")), str(c.get("id")))
        and c.get("action") not in (None, "mana")
        for c in (result.get("choices") or [])
    )


def loop_step(result: dict, args: dict) -> LoopStep:
    answer = _replayable_answer(result, args)
    if answer is None:
        label = "?"
    elif answer[0] == "pay":
        label = pay_label("pay:" + ",".join(str(i) for i in args["pay"]), result)
    elif answer[0] == "pick":
        label = str(answer[1])
    elif answer[0] == "auto":
        label = f"{answer[1]} first, the rest auto-ordered"
    else:
        label = next((o.label for o in options_for(result) if o.id == answer[1]), str(answer[1]))
    return LoopStep(question_key(result), answer, loop_key(result, args), label, _acts(result, args))


def replay_choice(step: LoopStep, result: dict) -> str | None:
    """The option id that gives `step`'s answer to the question in `result`,
    or None when this is not the question the step answered, or the entry it
    picked is no longer on the menu. A payment takes a different source for
    each one it names twice (two Forests) and the same pool colour as often
    as it is named."""
    if step.answer is None or question_key(result) != step.question:
        return None
    kind, what = step.answer
    if kind == "choice":
        return str(what) if any(o.id == what for o in options_for(result)) else None
    choices = [c for c in (result.get("choices") or []) if isinstance(c, dict) and c.get("index") is not None]
    used: set[str] = set()

    def take(label: str) -> str | None:
        for c in choices:
            index = str(c["index"])
            if _choice_label(c) != label or index in used:
                continue
            if c.get("choice_type") != "pool_mana":
                used.add(index)
            return index
        return None

    if kind in ("pick", "auto"):
        index = take(str(what))
        if index is None:
            return None
        return f"auto:{index}" if kind == "auto" else f"idx:{index}"
    indexes = [take(label) for label in what]
    if any(i is None for i in indexes):
        return None
    return "pay:" + ",".join(str(i) for i in indexes)


@dataclass
class Repeat:
    """An armed "Repeat ×N": the iteration to give again, how many times, and
    what the table looked like when it was armed. It executes nothing — the
    seat's loop asks it for the answer to each question the engine asks
    (`choice`), sends that through `XMageGame.answer` like any other, and the
    repeat is over at the first question it has no answer for."""

    steps: tuple[LoopStep, ...]
    times: int
    label: str
    turn: int | None
    # `LoopWatch.interruptions` for the seat when armed: any other seat
    # answering since is the end of "with nothing between".
    interruptions: int
    done: int = 0  # answers given

    @property
    def iterations(self) -> int:
        return self.done // len(self.steps)

    @property
    def finished(self) -> bool:
        return self.done >= self.times * len(self.steps)

    def armed(self) -> dict:
        """The `engine.message` that says the repeat is on (`repeat`: the
        client's "Repeating… · Stop" hangs off it)."""
        return {
            "text": f"Repeating the {self.label} loop ×{self.times}",
            "repeat": {"times": self.times, "steps": [s.label for s in self.steps]},
        }

    def ended(self, why: str = "") -> dict:
        """The `engine.message` that says it is over (`repeat_ended`): how many
        rounds it gave, and why it stopped when that is short of the count."""
        times = "time" if self.times == 1 else "times"
        text = f"Repeated the {self.label} loop {self.times} {times}"
        if not self.finished:
            text = f"Repeated the {self.label} loop {self.iterations} of {self.times} {times} — {why or 'stopped'}"
        return {"text": text, "repeat_ended": True, "done": self.iterations, "times": self.times}

    def choice(self, result: dict, interruptions: int) -> tuple[str | None, str]:
        """The option id to answer `result` with, or None and why not."""
        if interruptions != self.interruptions:
            return None, "another seat acted"
        if parse_context(result.get("context"))["turn"] != self.turn:
            return None, "the turn moved on"
        choice = replay_choice(self.steps[self.done % len(self.steps)], result)
        if choice is None:
            return None, "the game asked something the loop doesn't answer"
        return choice, ""


@dataclass
class LoopWatch:
    """Counts each seat's repeated actions and says when one has gone round
    `repeats` times with nothing between. One per table, not per seat: an
    opponent answering anything ends the loop's premise, so the watch has to
    see every seat's answers to reset the others.

    Every answer the engine is given feeds `answered` (`XMageGame.answer`),
    the AI seats' included — a person at a table of pilots is the case the
    watch exists for, and there the pilots' answers are the only thing that
    would reset a person's run. Only a human seat's answers are *counted*
    (`seat_loop.say_loop`, after the engine accepted one): a banner nobody
    reads is not worth a false positive.

    The hit itself acts on nothing: it is the banner. What acts is the
    iteration (`iteration`): the watch also keeps each seat's answers in
    order (`_steps`, every accepted answer and not only the counted ones — a
    loop's payment and its passes are part of going round), and once a seat
    has gone round twice the same way, that round is what a "Repeat ×N" gives
    again (`Repeat`). The round does not wait for the count: a round of ten
    answers would be gone round four times by hand before one of its keys
    reached `repeats` (report ffeb05e591). The goldens read no round at all.

    One banner a loop, not one a key: a seat is told once a turn by the
    count (`saw`) and once for each round it is offered that the banner has
    not already named (`banner`)."""

    repeats: int = LOOP_REPEATS
    _turn: int | None = None
    _counts: dict[str, dict[tuple, int]] = field(default_factory=dict)
    _fired: dict[str, set[tuple]] = field(default_factory=dict)
    _steps: dict[str, list[LoopStep]] = field(default_factory=dict)
    _offered: dict[str, set[frozenset]] = field(default_factory=dict)
    _answers: dict[str, int] = field(default_factory=dict)
    # What each seat's banner last named this turn.
    _told: dict[str, str] = field(default_factory=dict)

    def answered(self, seat: str) -> None:
        """One seat answered something — anything, a pass included. Every other
        seat's run is broken: nothing they were repeating was "with nothing
        between" any more. Fed by `XMageGame.answer`, so an AI seat's answers
        reset a person's count exactly as another person's do."""
        self._answers[seat] = self._answers.get(seat, 0) + 1
        for other, counts in self._counts.items():
            if other != seat:
                counts.clear()
        for other, steps in self._steps.items():
            if other != seat:
                steps.clear()

    def interruptions(self, seat: str) -> int:
        """How many answers the other seats have given: a `Repeat` keeps the
        number it was armed at and ends when it moves."""
        return sum(n for other, n in self._answers.items() if other != seat)

    def forget(self, seat: str) -> None:
        """The seat did something that is not an answer to the engine's
        question — took its mana back, undid the turn, armed a hold over
        other seats' turns: the answers before it and the ones after are not
        one run, so no iteration is read across it. The counts stay; the
        banner is not about order. An undo that went through is not this
        but `rewound`."""
        self._steps.pop(seat, None)

    def rewound(self, seat: str) -> None:
        """The seat's undo went through: the game is back at the start of
        the turn (or an earlier one), so what the seat was counted doing
        since then did not happen. Its counts, its banners and its offered
        rounds go with the run, or replaying one land play across three
        undos reads as the fourth repeat of a loop (report 0480136cda: the
        turn number is the same after a rollback to its start, so `saw`
        never reset them). Other seats keep theirs: the seat's next answer
        clears them anyway (`answered`)."""
        for kept in (self._counts, self._fired, self._steps, self._offered, self._told):
            kept.pop(seat, None)

    def offer(self, seat: str) -> tuple[LoopStep, ...] | None:
        """The seat's round the first time it is there to be offered this
        turn (`iteration`), else None: one `loop.repeatable` a round, however
        many more times the person goes round it by hand. `banner` is the
        banner it still needs, if any."""
        steps = self.iteration(seat)
        if steps is None:
            return None
        offered = self._offered.setdefault(seat, set())
        if frozenset(steps) in offered:
            return None
        offered.add(frozenset(steps))
        return steps

    def saw(self, seat: str, result: dict, args: dict) -> LoopHit | None:
        """Count one seat's answer to one question; the hit on the repeat that
        crosses the threshold, else None. A key crosses it once a turn, and a
        seat is told by the count once a turn: every name a loop picks reaches
        the threshold within a round of the first, and eleven banners said
        one loop (report ffeb05e591)."""
        turn = parse_context(result.get("context"))["turn"]
        if turn is not None and turn != self._turn:
            # A new turn: whatever was repeating belongs to the turn it was in.
            self._turn = turn
            self._counts.clear()
            self._fired.clear()
            self._steps.clear()
            self._offered.clear()
            self._told.clear()
        self.answered(seat)
        steps = self._steps.setdefault(seat, [])
        steps.append(loop_step(result, args))
        del steps[:-_STEPS_KEPT]
        key = loop_key(result, args)
        if key is None:
            return None
        counts = self._counts.setdefault(seat, {})
        counts[key] = seen = counts.get(key, 0) + 1
        fired = self._fired.setdefault(seat, set())
        if seen < self.repeats or key in fired:
            return None
        fired.add(key)
        if seat in self._told:
            return None
        self._told[seat] = str(key[3])
        return LoopHit(seat, key[3], seen)

    def _named(self, seat: str, steps: tuple[LoopStep, ...]) -> LoopStep:
        """The step a round is called by: the cast or activation in it, else
        the action the count fired on. `iteration` returns no round without
        one or the other."""
        fired = self._fired.get(seat) or set()
        return next(
            (s for s in steps if s.acts and s.key is not None),
            next((s for s in steps if s.key in fired), steps[0]),
        )

    def banner(self, seat: str, steps: tuple[LoopStep, ...]) -> LoopHit | None:
        """The banner an offered round still needs, or None when the seat's
        banner already names it (the count got there first: Basalt Monolith's
        fourth pick is a step before its second round is whole). The number
        is how often the named action has been taken with nothing between."""
        step = self._named(seat, steps)
        if step.key is None:
            return None
        label = str(step.key[3])
        if self._told.get(seat) == label:
            return None
        self._told[seat] = label
        return LoopHit(seat, label, (self._counts.get(seat) or {}).get(step.key, 0))

    def iteration(self, seat: str) -> tuple[LoopStep, ...] | None:
        """The round the seat is going: its last answers, when they are the
        answers before them over again, in the order the next round starts —
        or None while there is no such thing. Only a round with nothing in
        it that cannot be given again, and only one that is somebody doing
        something: more than one answer with a cast or an activation among
        them, or — one answer over and over, a round with no such pick in it —
        the action the count has fired on this turn. Two lands tapped one
        after the other are neither, and nor is a pass repeated.

        The banner counts one action, which is not one round: Basalt Monolith
        is picked twice a round (tap it, untap it), so the fourth pick is the
        second round, half done (report bbfbda853c). The round is read off
        the answers instead. A period `p` is a candidate when the last `p`
        answers equal the `p` before them; the one that explains the longest
        run of answers wins, and the shorter of two that explain the same —
        so tap-tap-untap is three steps and not the "tap" its last two answers
        look like, and a round is never mistaken for two of itself."""
        steps = self._steps.get(seat) or []
        fired = self._fired.get(seat) or set()
        best: tuple[int, int] | None = None  # (answers explained, period)
        for p in range(1, min(len(steps) // 2, _PERIOD_MAX) + 1):
            run = 0
            while run + p < len(steps) and steps[-1 - run] == steps[-1 - run - p]:
                run += 1
            if run >= p and (best is None or run + p > best[0]):
                best = (run + p, p)
        if best is None:
            return None
        found = tuple(steps[-best[1] :])
        if any(s.answer is None for s in found):
            return None
        if any(s.key in fired for s in found) or (len(found) > 1 and any(s.acts for s in found)):
            return found
        return None

    def repeat(self, seat: str, times: int, result: dict) -> Repeat | None:
        """The `Repeat` for the seat's round, armed at the question in
        `result` — None when there is no round, or this is not the question
        its next step answers (the person went off and did something else)."""
        steps = self.iteration(seat)
        if steps is None or replay_choice(steps[0], result) is None:
            return None
        named = self._named(seat, steps).key
        return Repeat(
            steps,
            max(1, min(int(times), REPEAT_MAX)),
            str(named[3]) if named is not None else steps[0].label,
            parse_context(result.get("context"))["turn"],
            self.interruptions(seat),
        )


# "Pass until…" (docs/board-ui.md "Hold Pass"): a hold the player arms from
# the held Pass button, overriding the seat's fixed stops until a chosen
# window. Only ever plain priority — never a target, mana, blocks or a
# question, the "never eat a real decision" rule. Whether the opponents'
# new spells count is the hold's own business: a turn-shaped hold passes
# them (that is what it is for), a stack-shaped one stops when a seat
# responds to the stack it was armed against — and passes on through the
# triggers that resolving it adds (the client's "Pass all" is this hold).
PASS_UNTIL_REASON = {
    "my_turn": "holding for your turn",
    "prev_end_step": "holding for the previous seat's end step",
    "stack_resolves": "holding for the stack to resolve",
}
PASS_UNTIL_KINDS = frozenset(PASS_UNTIL_REASON)

# The pass the driver gives on the person's behalf with nobody asked — a
# hold's pass, a routine window it skips. `held` tells the engine so: the
# CPUs' window ceiling counts across a run of these instead of starting
# over at each, since the person is still waiting through it (docs/engine.md
# "The CPU's think"). A pass the person chose is a plain {"choice": "no"}.
HELD_PASS: dict = {"choice": "no", "held": True}


def _stack_key(item: dict) -> str:
    """An item's identity for the armed-stack check: the engine id, else
    source/name plus ability text for the rare item without one."""
    if item.get("id"):
        return str(item["id"])
    return f"{item.get('source_card') or item.get('name')}:{item.get('ability_text') or ''}"


def _stack_keys(result: dict) -> frozenset[str]:
    return frozenset(_stack_key(i) for i in (result.get("stack") or []) if isinstance(i, dict))


def _responses(result: dict, armed_stack: frozenset[str]) -> list[dict]:
    """The items on the stack that a seat put there since the hold was armed:
    a spell cast or an ability activated (`kind`, pin/2026-09-28b), or an
    item from an engine that does not say — never a triggered ability, which
    is the stack resolving, not anyone responding."""
    return [
        i
        for i in (result.get("stack") or [])
        if isinstance(i, dict) and _stack_key(i) not in armed_stack and i.get("kind") != "triggered"
    ]


@dataclass(frozen=True)
class PassUntil:
    """An armed hold: the windows seat_loop answers "no" through on the
    player's behalf, and the one it stops at. `stop_active` is the engine
    username the stop is keyed to (yours for my_turn, the previous seat's for
    prev_end_step); `armed_stack` is the stack seen when armed, which only
    stack_resolves holds itself to."""

    label: str
    kind: str  # one of PASS_UNTIL_KINDS
    stop_active: str | None = None
    armed_stack: frozenset[str] = frozenset()
    # The seat's own engine username: a turn-shaped hold is over the moment
    # its turn comes round, whatever window it was aimed at.
    human_user: str | None = None
    # The attackers already on this seat when the hold was armed (armed
    # mid-combat, after seeing the attack): only a new attack ends it.
    armed_attackers: frozenset[str] = frozenset()

    def reached(self, result: dict) -> bool:
        """The chosen window is here: hand it back, whatever it is. A hold
        aimed at the previous seat's end step is also over once the seat's
        own turn arrives — that end step went by empty (nothing castable, so
        the driver passed it before the hold saw it), and holding on would
        pass the seat's own main phase.

        A turn-shaped hold is also over when the seat, or a planeswalker or
        battle it controls, is attacked: their Declare Attackers window is
        the one chance to act before blocks with the attack known, and the
        attack is news the plan behind the hold did not have (the same
        premise that ends "until the stack resolves" at a new stack item)."""
        if self.kind == "stack_resolves":
            return not result.get("stack")
        if attackers_on_you(result) - self.armed_attackers:
            return True
        ctx = parse_context(result.get("context"))
        if self.kind == "prev_end_step" and self.human_user and ctx["active"] == self.human_user:
            return True
        if ctx["active"] != self.stop_active:
            return False
        return ctx["step"] == "End Turn" if self.kind == "prev_end_step" else True

    def covers(self, result: dict) -> bool:
        """Still safe to pass in the player's stead: plain priority. A hold
        until a turn or step passes whatever the opponents cast on the way
        — on their turn that is nearly every window there is, so stopping at
        each new spell made "Pass until my turn" one pass long. A hold until
        the stack resolves is about that stack: a seat responding to it — a
        spell or an activated ability that was not there when the hold was
        armed — is a different question, asked. The triggers that resolving
        it adds (a creature dies, Meren triggers; a token enters, the Wardens
        trigger) are the stack resolving, and the hold passes on through
        them (report 4e5cd87f03: the first cut ended at any new item, so a
        run was one pass long at every trigger)."""
        if decision_kind(result) != "priority":
            return False
        return self.kind != "stack_resolves" or not self.responded(result)

    def responded(self, result: dict) -> bool:
        """A seat has responded to the stack this hold was armed against: a
        spell or an activated ability is on it that was not there when the
        hold was armed. Only a stack_resolves hold has such a premise; the
        loop ends one at a question over a responded-to stack and keeps it
        through a question a trigger asks."""
        return self.kind == "stack_resolves" and bool(_responses(result, self.armed_stack))


def make_pass_until(kind: str, result: dict, human_user: str, prev_user: str | None) -> PassUntil | None:
    """The hold a menu choice arms, snapshotting the stack it is armed against.
    None for an unknown kind, or prev_end_step with no previous seat to name."""
    reason = PASS_UNTIL_REASON.get(kind)
    if reason is None or (kind == "prev_end_step" and not prev_user):
        return None
    stop_active = human_user if kind == "my_turn" else prev_user if kind == "prev_end_step" else None
    return PassUntil(
        reason,
        kind,
        stop_active=stop_active,
        armed_stack=_stack_keys(result),
        human_user=human_user,
        armed_attackers=attackers_on_you(result),
    )


def options_for(result: dict) -> list[DecisionOption]:
    """Enumerate the legal answers for a pending ActionResult."""
    response_type = result.get("response_type")
    options: list[DecisionOption] = []

    if response_type == "boolean":
        action_type = result.get("action_type")
        # A priority window with nothing to play ("Play instants and activated
        # abilities?") and a mana prompt with no source only take "no": the
        # bridge maps yes to "confirm", which re-asks, or rejects it outright.
        if action_type == "GAME_SELECT":
            return [DecisionOption("no", "Pass")]
        if action_type in ("GAME_PLAY_MANA", "GAME_PLAY_XMANA"):
            return [DecisionOption("no", "Cancel")]
        # A two-way chooseUse ships the engine's button labels (Tireless
        # Provisioner: Food / Treasure); the ids stay yes/no for pilots and replays.
        # Venture's fork carries each room's text as yes_detail / no_detail.
        yes_text = result.get("yes_text")
        no_text = result.get("no_text")
        if yes_text and no_text:
            return [
                DecisionOption("yes", str(yes_text), str(result.get("yes_detail") or "")),
                DecisionOption("no", str(no_text), str(result.get("no_detail") or "")),
            ]
        return [DecisionOption("yes", "Yes"), DecisionOption("no", "No")]

    if response_type == "pile":
        # Fact or Fiction: two piles, pick one. The bridge lists the cards of
        # each; the client's stepper-less button panel shows both by name.
        out = []
        for n, key in ((1, "pile1"), (2, "pile2")):
            names = [str(c.get("name") or "?") for c in (result.get(key) or []) if isinstance(c, dict)]
            label = f"Pile {n}: {', '.join(names)}" if names else f"Pile {n} (empty)"
            out.append(DecisionOption(f"pile:{n}", label))
        return out

    if response_type == "amount":
        low = int(result.get("min", 0))
        high = int(result.get("max", low))
        values = sorted({low, (low + high) // 2, high})
        return [DecisionOption(f"amt:{v}", str(v)) for v in values]

    if response_type == "multi_amount":
        # Quick answers a pilot or a tap can take: everything into one item
        # (the common case — all of Selvala's mana as green), or the defaults.
        # The client composes any other split itself (amts:a,b,c).
        items = [it for it in (result.get("items") or []) if isinstance(it, dict)]
        total = int(result.get("total_max") or 0)
        options = []
        for i, it in enumerate(items):
            if total and int(it.get("max") or 0) >= total:
                amounts = ["0"] * len(items)
                amounts[i] = str(total)
                options.append(DecisionOption(f"amts:{','.join(amounts)}", f"All {total} → {it.get('description')}"))
        if items:
            defaults = ",".join(str(int(it.get("default") or 0)) for it in items)
            options.append(DecisionOption(f"amts:{defaults}", "Use the defaults"))
        return options

    combat_phase = result.get("combat_phase")
    if combat_phase == "declare_attackers" and not result.get("confirm"):
        options.append(DecisionOption("atk:all", "Attack with everything"))

    choices = list(result.get("choices") or [])
    zones = _zone_index(result)
    if any(isinstance(c, dict) and c.get("sort") is not None for c in choices):
        # The engine's own order for a list question (sortData); ties keep the list order.
        choices.sort(key=lambda c: (c.get("sort") is None, c.get("sort") or 0))
    for choice in choices:
        if choice.get("choice_type") == "special" and choice.get("id") == "all":
            continue  # already offered as atk:all
        options.append(
            DecisionOption(
                f"idx:{choice['index']}",
                _choice_label(choice),
                detail=_choice_detail(choice),
                produces=str(choice.get("produces") or ""),
                ref=_choice_ref(choice, zones),
                pool={"count": int(choice.get("count") or 1)} if choice.get("choice_type") == "pool_mana" else None,
            )
        )

    # Decline/pass is legal for priority windows, optional targets, blocks,
    # and "no attacks" — the bridge maps choice:"no" appropriately. A
    # GAME_CHOOSE_CHOICE (modes, a colour, a creature type) never takes it:
    # the engine's own Cancel is one of the choices when backing out is
    # allowed, and "no" is rejected ("not yes/no").
    required = bool(result.get("required")) or result.get("action_type") == "GAME_CHOOSE_CHOICE"
    if not required or combat_phase or not options:
        pass_label = {
            "declare_attackers": "No attacks",
            "declare_blockers": "No blocks",
        }.get(str(combat_phase), "Pass / decline")
        if combat_phase == "declare_attackers" and result.get("confirm"):
            # Everything is attacking and the engine re-asks to confirm: "no"
            # keeps the declaration (HumanPlayer.selectAttackers's ok button).
            pass_label = "Done"
        # An ability picker's "no" backs out of the activation (fork: a null
        # ability) — say so, rather than "Pass" on a question that can't pass.
        if result.get("action_type") == "GAME_CHOOSE_ABILITY":
            pass_label = "Cancel"
        # A several-targets prompt once its minimum is met: the engine's own
        # right button ("Done") — the "no" keeps what is chosen, it doesn't
        # back out. The id stays "no" for pilots and replays.
        if result.get("done_text") and result.get("chosen"):
            pass_label = str(result["done_text"])
        options.append(DecisionOption("no", pass_label))
    return options


def can_remember(result: dict) -> bool:
    """Whether a Yes/No question is worth handing to the engine's memory: it
    wants the question's text *and* the ability that asked. The one ask
    nothing sources is the mulligan, whose only key would be its own text —
    a "remember this" on a question asked a handful of times a game, and
    answered differently each time, is a gesture with nothing behind it
    (docs/board-ui.md "Remembered answers")."""
    return bool(result.get("auto_answer_text") and result.get("original_id"))


def answer_key(result: dict) -> str | None:
    """What a yes/no answer is remembered by, keyed the way the engine keys it
    (`HumanPlayer.requestAutoAnswerId`/`Text`): the asking ability and the
    question with the source's name as `{this}`, or the question alone when
    nothing asked it. None when the question carries neither — nothing to
    remember. A pilot keeps its own map under this key; a person's seat hands
    the key back to the engine instead (`always:` option ids)."""
    text = result.get("auto_answer_text")
    if not text:
        return None
    original_id = result.get("original_id")
    return f"{original_id}#{text}" if original_id else str(text)


def remembered_label(option_id: str, result: dict) -> str:
    """Log label for a remembered answer: the button's own text — the engine's
    labels when it gave them (Food / Treasure) — and what was remembered, once,
    where the answer was given. Every answer the engine gives afterwards is its
    own non-question and nothing appears in the log, which is the point."""
    choice, _, scope = option_id.removeprefix("always:").partition(":")
    label = next((o.label for o in options_for(result) if o.id == choice), choice)
    return f"{label} (remembered{' for this question' if scope == 'text' else ''})"


def auto_order_label(option_id: str, result: dict) -> str:
    """Log label for "Auto-order" (`auto:N`): the trigger that went first, and
    that the rest of the run went up in the engine's order — said once, on the
    one answer given. The triggers the seat then orders itself are its own
    non-questions and reach no log (docs/board-ui.md "Trigger order: Auto-order")."""
    choice = f"idx:{option_id.removeprefix('auto:')}"
    label = next((o.label for o in options_for(result) if o.id == choice), choice)
    return f"{label} first, the rest auto-ordered"


def pay_label(option_id: str, result: dict) -> str:
    """Log label for a mana prompt paid as a whole (`pay:3,5,9,9`): the
    sources by name, floating mana by colour with a count — "Pay with Forest,
    Breeding Pool, Red ×2". The engine's own log says what each tap added."""
    by_id = {o.id: o for o in options_for(result)}
    counts: dict[str, int] = {}
    for part in option_id.removeprefix("pay:").split(","):
        if not part.strip():
            continue
        o = by_id.get(f"idx:{part.strip()}")
        name = ((o.ref or {}).get("name") or o.label.split(" — ")[0]) if o else part.strip()
        counts[name] = counts.get(name, 0) + 1
    parts = [f"{name} ×{n}" if n > 1 else name for name, n in counts.items()]
    return "Pay with " + ", ".join(parts) if parts else "Pay"


def label_for_choice(option_id: str, names: dict[str, str] | None = None) -> str | None:
    """Log label for client-composed combat answers; `names` (id -> name, the
    defenders) names who is attacked."""
    if option_id.startswith("atk:"):
        ids = option_id.removeprefix("atk:")
        if ">" not in ids:
            return "Attack with everything" if ids == "all" else f"Attack with {ids.replace(',', ', ')}"
        # atk:p1>P2,p3>P3 — grouped by defender: "Attack P2 with p1, P3 with p3".
        by_defender: dict[str, list[str]] = {}
        for entry in ids.split(","):
            attacker, _, defender = entry.partition(">")
            by_defender.setdefault((names or {}).get(defender, defender), []).append(
                "everything" if attacker == "all" else attacker
            )
        return "Attack " + ", ".join(f"{d} with {', '.join(a)}" for d, a in by_defender.items())
    if option_id.startswith("blk:"):
        pairs = option_id.removeprefix("blk:").split(",")
        return "Block: " + ", ".join(p.replace(":", " blocks ") for p in pairs)
    return None


# What a browser may compose beyond the option ids a question offers
# (`accepts_answer`). Ids are the engine's card and player ids ("p241").
_ID = r"[A-Za-z0-9_.\-]{1,64}"
_ATTACKER = rf"(?:all|{_ID})(?:>{_ID})?"
_ATTACK = re.compile(rf"atk:(?:{_ATTACKER}(?:,{_ATTACKER}){{0,99}})?")
_BLOCK = re.compile(rf"blk:(?:{_ID}:{_ID}(?:,{_ID}:{_ID}){{0,99}})?")
_AMOUNT = re.compile(r"amt:(-?[0-9]{1,9})")
_AMOUNTS = re.compile(r"amts:[0-9]{0,9}(?:,[0-9]{0,9}){0,99}")
_PAY = re.compile(r"pay:[0-9]{1,4}(?:,[0-9]{1,4}){0,99}")
_AUTO = re.compile(r"auto:([0-9]{1,4})")
_ALWAYS = re.compile(r"always:([^:]{1,64})(:text)?")


def accepts_answer(choice: str, result: dict) -> bool:
    """Whether a browser may answer this question with `choice` when it is not
    one of the offered option ids: an answer the client composes from the
    offered pieces, in the encodings above, for the kind of question that
    takes it — attackers (`atk:`), blockers (`blk:`), an amount inside the
    engine's bounds (`amt:`), one amount per item (`amts:`), a mana payment
    from offered sources (`pay:`), "Auto-order" on an offered trigger
    (`auto:`), and "always" on an offered yes/no (`always:`). Everything else
    is refused before the seat's loop parses it (`DecisionRouter.offers`),
    so a malformed answer never reaches `action_args_for`."""
    kind = decision_kind(result)
    offered = {o.id for o in options_for(result)}
    if choice.startswith("atk:"):
        return kind == "attackers" and _ATTACK.fullmatch(choice) is not None
    if choice.startswith("blk:"):
        return kind == "blockers" and _BLOCK.fullmatch(choice) is not None
    if m := _AMOUNT.fullmatch(choice):
        if kind != "amount":
            return False
        low = int(result.get("min") or 0)
        high = int(result.get("max") or low)
        return low <= int(m.group(1)) <= high
    if choice.startswith("amts:"):
        items = [it for it in (result.get("items") or []) if isinstance(it, dict)]
        return (
            kind == "multi_amount"
            and _AMOUNTS.fullmatch(choice) is not None
            and len(choice.removeprefix("amts:").split(",")) == len(items)
        )
    if choice.startswith("pay:"):
        return (
            kind == "mana"
            and _PAY.fullmatch(choice) is not None
            and all(f"idx:{n}" in offered for n in choice.removeprefix("pay:").split(",") if n)
        )
    if m := _AUTO.fullmatch(choice):
        return f"idx:{m.group(1)}" in offered
    if m := _ALWAYS.fullmatch(choice):
        return m.group(1) in offered
    return False


def action_args_for(option_id: str) -> dict:
    """Map a chosen option id back to choose_action arguments. Raises
    ValueError on a malformed number (`amt:x`); what reaches it from a
    browser has passed `accepts_answer`, and the seat's loop re-asks on
    anything that still does not parse."""
    if option_id.startswith("idx:"):
        return {"choice": option_id.removeprefix("idx:")}
    if option_id.startswith("pay:"):
        # A mana prompt answered as a whole: the choices to pay with, a pool
        # colour once per pip (docs/board-ui.md "Paying with several sources").
        return {"pay": [int(x) for x in option_id.removeprefix("pay:").split(",") if x.strip()]}
    if option_id.startswith("atk:"):
        return {"attackers": option_id.removeprefix("atk:")}
    if option_id.startswith("blk:"):
        return {"blockers": option_id.removeprefix("blk:")}
    if option_id.startswith("amt:"):
        return {"amount": int(option_id.removeprefix("amt:"))}
    if option_id.startswith("amts:"):
        return {"amounts": [int(x or 0) for x in option_id.removeprefix("amts:").split(",")]}
    if option_id.startswith("pile:"):
        return {"pile": int(option_id.removeprefix("pile:"))}
    if option_id.startswith("txt:"):
        # A list question answered by its text ("Elf"): the engine takes the
        # value itself, which is how a pilot names one of ~300 creature types.
        return {"text": option_id.removeprefix("txt:")}
    if option_id.startswith("always:"):
        # "Always answer this the same way": the answer, plus the key the
        # engine remembers it by — the asking ability, or the question itself
        # (`always:yes:text`), which covers every card that asks it.
        choice, _, scope = option_id.removeprefix("always:").partition(":")
        return {"choice": choice, "remember": "text" if scope == "text" else "ability"}
    if option_id.startswith("auto:"):
        # "Auto-order": this trigger first, and the seat puts the rest of the
        # run on the stack in the engine's order with no further question
        # (docs/engine.md "Remembered answers", `rest`).
        return {"choice": option_id.removeprefix("auto:"), "remember": "rest"}
    if option_id in ("yes", "no"):
        return {"choice": option_id}
    # Raw object id (e.g. "p3") — allowed by the bridge.
    return {"choice": option_id}


def unassigned_blocks(option_id: str, result: dict) -> list[tuple[str, str]]:
    """Requested (blocker, attacker) pairs the engine did not keep. XMage
    silently drops an illegal block (flying, menace, protection…); the next
    result's `combat` groups are what actually stuck, so diff against them."""
    if not option_id.startswith("blk:"):
        return []
    wanted: list[tuple[str, str]] = []
    for pair in option_id.removeprefix("blk:").split(","):
        if ":" in pair:
            b, a = pair.split(":", 1)
            wanted.append((b.strip(), a.strip()))
    groups = result.get("combat")
    if not isinstance(groups, list) or not wanted:
        return []
    kept: set[tuple[str, str]] = set()
    for g in groups:
        attackers = [str(x.get("id")) for x in (g.get("attackers") or []) if isinstance(x, dict)]
        blockers = [str(x.get("id")) for x in (g.get("blockers") or []) if isinstance(x, dict)]
        for b in blockers:
            for a in attackers:
                kept.add((b, a))
    return [pair for pair in wanted if pair not in kept]


def is_game_over(result: dict) -> bool:
    return bool(result.get("game_over") or result.get("player_dead"))


class EngineGameDied(RuntimeError):
    """The engine's game thread is gone while the game never ended (`engine_died`
    on a seat result, pin/2026-09-24a): a crash, not a result. The message is the
    engine's own sentence ("game thread died: java.lang.OutOfMemoryError: …")."""


def check_engine_alive(result: dict) -> None:
    """Raise `EngineGameDied` when a seat result says the game thread died.
    No more questions will come and the game has no winner, so the loop
    reading it stops here instead of spinning or announcing a result; the
    driver puts the engine's sentence on the stream and the game stays
    paused (`game._run_driver`)."""
    if result.get("engine_died"):
        raise EngineGameDied(str(result.get("error") or "the game thread stopped"))
