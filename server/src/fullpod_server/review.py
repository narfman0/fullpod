"""Game review: an LLM after-action report on one finished game, for one
seat (docs/game-review.md). One `review`-tier call over a transcript built
from the record — the log lines, the reviewed seat's questions and answers
(their hand is in those), every seat's answers, and one board line per turn
— never the boards themselves. The rubric is fixed: a summary always,
turn-by-turn entries only where a choice changed the game, patterns across
the game, deck notes only when the deck was the problem. Someone paid for
it, so it is kept in the document store (`reviews/<game_id>:<seat>:<model>`,
stamped with the account that asked) — not in the game directory, which
the player may delete — and listed on their account. Keyed by model so
switching the provider reviews again beside the first, never over it (the
bake-off in docs/game-review.md reads the pair). Scoped by REVIEW_VERSION.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from fullpod_server import llm
from fullpod_server.board_delta import Fold
from fullpod_server.history import TURN_RE
from fullpod_server.llm import Tool
from fullpod_server.storage import DocumentStore, default_store

REVIEW_VERSION = 1

MAX_TRANSCRIPT_CHARS = 120_000  # ~30 k tokens; a long pod game is trimmed from the options lists first
MAX_OPTIONS = 12
MAX_TURN_ENTRIES = 12
MAX_PATTERNS = 4

TOOL = Tool(
    name="review_game",
    description="The after-action report for the reviewed player, under the fixed rubric.",
    input_schema={
        "type": "object",
        "properties": {
            "summary": {
                "type": "string",
                "description": "Three or four sentences to the reviewed player: who won, the turning point, the one thing to take away.",
            },
            "turns": {
                "type": "array",
                "maxItems": MAX_TURN_ENTRIES,
                "description": "Only the moments where a choice changed the game's likely outcome; skip turns that were fine. Fewer, sharper entries.",
                "items": {
                    "type": "object",
                    "properties": {
                        "turn": {"type": "integer"},
                        "seq": {
                            "type": "integer",
                            "description": "The #seq tag of the decision this is about (from the transcript), so the player can jump to it.",
                        },
                        "did": {"type": "string", "description": "What the player did, one line."},
                        "better": {"type": "string", "description": "What was better, concretely — name the cards."},
                        "why": {
                            "type": "string",
                            "description": "Why it mattered for the outcome, one or two sentences.",
                        },
                    },
                    "required": ["turn", "seq", "did", "better", "why"],
                },
            },
            "patterns": {
                "type": "array",
                "maxItems": MAX_PATTERNS,
                "items": {"type": "string"},
                "description": "Two or three habits seen across the game, not single moments. Each one actionable next game.",
            },
            "deck_notes": {
                "type": "string",
                "description": "Only when the loss was the deck's fault more than the pilot's: what the deck lacked, in two sentences. Otherwise empty.",
            },
        },
        "required": ["summary", "turns", "patterns", "deck_notes"],
    },
)

SYSTEM_PROMPT = """You are an expert Commander (EDH) coach reviewing one finished game for ONE player, \
from the transcript of that game. Write to that player in the second person. The point of the review is \
that they play better next game: every sentence must be something they can act on. Cut praise padding, \
generalities and anything that isn't specific to this game's cards and turns. A well-played game gets a \
short review that says so.

The transcript: the players and decks; the reviewed player's gameplan when there is one (what the deck \
means to do); then the game turn by turn — one [board] line per turn (life, cards in hand, the battlefield), \
the log lines, and the decisions. The reviewed player's decisions show what they were asked and what they \
could choose from (that is their hand and their mana); every player's answers show what they did. Each \
decision carries a #seq tag — cite it in `seq` so the player can jump to that moment. Other players' hands \
are not shown; do not guess at them.

Rubric (fixed):
- summary: always. Three or four sentences: who won, the turning point, and the one thing to take away.
- turns: only where a choice changed the game's likely outcome — a missed lethal, a mistimed removal spell, \
a mulligan kept or shipped wrongly, a wrong attack or block, mana spent on the wrong thing, the commander \
cast into open mana, a land not played. Skip turns that were fine. Each entry: what they did, what was \
better (name the cards, from what they actually had), why it mattered.
- patterns: two or three habits across the game, not single moments ("you held removal for the wrong \
threat three times").
- deck_notes: only when the loss was the deck's fault more than the pilot's. Otherwise empty.

Accuracy rules: name only cards that appear in the transcript; never suggest a card the player did not have; \
use the rules text as the log shows it, and if you aren't sure what a card does, don't build advice on it. \
Prefer fewer, correct entries over many speculative ones."""


def model_slug(model: str) -> str:
    """A model id as a file-name part: `deepseek/deepseek-v4-flash` → `deepseek-deepseek-v4-flash`."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-")


REVIEW_COLLECTION = "reviews"


def review_id(game_id: str, seat: str, model: str) -> str:
    return f"{game_id}:{seat}:{model_slug(model)}"


def _trim(text: str, n: int) -> str:
    text = text.replace("\n", " ").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _board_line(board: list[dict], display: dict[str, str]) -> str:
    parts = []
    for p in board:
        name = display.get(p.get("name", ""), p.get("name", "?"))
        hand = len(p.get("hand") or []) or p.get("hand_size") or 0
        field = ", ".join(_card_short(c) for c in (p.get("battlefield") or [])) or "—"
        parts.append(f"{name} {p.get('life', '?')} life, {hand} in hand, battlefield: {field}")
    return "[board] " + " | ".join(parts)


def _card_short(c: dict) -> str:
    name = str(c.get("name", "?"))
    if c.get("tapped"):
        name += " (T)"
    if c.get("power") is not None and c.get("toughness") is not None:
        name += f" {c['power']}/{c['toughness']}"
    return name


def build_transcript(events: list[dict], seat: str, *, gameplan: str | None = None, with_options: bool = True) -> str:
    """The reviewed seat's view of the record, as text. `seat`'s own questions
    carry their options (their hand); other human seats' questions are left
    out entirely — only answers (what everyone did) are public. Boards
    reduce to one line per turn, from the reviewed seat's first board of
    the turn."""
    created = next((e.get("data") or {} for e in events if e.get("type") == "game.created"), {})
    labels: dict[str, str] = dict(created.get("seat_labels") or {})
    display: dict[str, str] = dict(created.get("display") or {})
    human_seats = list(created.get("human_seats") or ["You"])
    cpu_seats = set(created.get("cpu_seats") or [])
    decks: dict[str, str] = {}
    for e in events:
        if e.get("type") == "seat.joined":
            decks[e.get("seat") or ""] = str((e.get("data") or {}).get("deck") or "")
            if (e.get("data") or {}).get("cpu"):
                cpu_seats.add(e.get("seat") or "")

    def who(s: str | None) -> str:
        if not s:
            return ""
        return display.get(labels.get(s, s), labels.get(s, s))

    lines: list[str] = []
    players = created.get("players") or list(labels) or human_seats
    lines.append("# Players")
    for s in players:
        kind = "human" if s in human_seats else ("XMage AI" if s in cpu_seats else "AI pilot")
        tag = " — THE REVIEWED PLAYER" if s == seat else ""
        lines.append(f"- {who(s)} ({decks.get(s) or 'unknown deck'}, {kind}){tag}")
    finished = next((e.get("data") or {} for e in reversed(events) if e.get("type") == "game.finished"), None)
    if finished:
        lines.append(f"Result: {finished.get('result') or 'over'}")
    if gameplan:
        lines.append("\n# The reviewed player's gameplan (what their deck means to do)\n" + gameplan.strip())
    lines.append("\n# The game")

    turn = 0
    board_done_for_turn = -1
    # Boards are deltas (#76): every one is folded, so the turn's first can be read whole.
    fold = Fold()
    for e in events:
        t = e.get("type")
        d = e.get("data") or {}
        s = e.get("seat")
        seq = e.get("seq")
        board = fold.event(e)
        if t == "engine.message":
            text = str(d.get("text") or "")
            m = TURN_RE.match(text)
            if m:
                turn = int(m.group(1))
                lines.append(f"\n## {text.strip('— ').strip()}")
            elif d.get("loop"):
                continue  # the loop banner's prose; the loop.detected line below is the count
            elif d.get("private") and s != seat:
                continue  # another seat's look names cards in their library
            elif text:
                lines.append(f"- {_trim(text, 240)}")
        elif t == "loop.detected":
            if s != seat:
                continue  # another seat's loop names a card in their hand
            lines.append(f"- Loop detector: {d.get('key_label')} {d.get('repeats')} times with nothing between")
        elif t == "loop.repeatable":
            if s != seat:
                continue
            lines.append(f"- Loop detector: Repeat ×N offered for {' → '.join(str(x) for x in d.get('steps') or [])}")
        elif t == "board.state" and (s or "You") == seat and board_done_for_turn != turn and board:
            board_done_for_turn = turn
            lines.append(_board_line(board, display))
        elif t == "decision.requested":
            if s != seat:
                continue  # another seat's question would name their hand
            msg = re.sub(r"^\[[^\]]*\]\s*", "", str(d.get("message") or ""))
            opts = d.get("options") or []
            shown = ""
            if with_options and opts:
                shown = "; ".join(str(o.get("label") or o.get("id")) for o in opts[:MAX_OPTIONS])
                if len(opts) > MAX_OPTIONS:
                    shown += f"; … {len(opts) - MAX_OPTIONS} more"
            lines.append(f"> #{seq} {who(s)} asked: {_trim(msg, 300)}" + (f" [could: {shown}]" if shown else ""))
        elif t == "decision.taken":
            label = str(d.get("label") or d.get("choice") or "")
            lines.append(f"> #{seq} {who(s)} → {_trim(label, 120)}")
        elif t == "game.finished":
            lines.append(f"\n**{d.get('result') or 'Game over'}**")
    return "\n".join(lines)


def transcript_for(events: list[dict], seat: str, gameplan: str | None = None) -> str:
    text = build_transcript(events, seat, gameplan=gameplan)
    if len(text) > MAX_TRANSCRIPT_CHARS:
        text = build_transcript(events, seat, gameplan=gameplan, with_options=False)
    if len(text) > MAX_TRANSCRIPT_CHARS:
        # Keep the end: the game's last third is where it was decided.
        text = "…(earlier turns trimmed)…\n" + text[-MAX_TRANSCRIPT_CHARS:]
    return text


def gameplan_for(events: list[dict], seat: str) -> str | None:
    """The reviewed seat's gameplan, if the stream carries one (`ai.gameplan`
    is emitted for AI seats; a human's deck has none unless the registry
    knows it — then the caller passes it)."""
    for e in events:
        if e.get("type") == "ai.gameplan" and e.get("seat") == seat:
            return str((e.get("data") or {}).get("plan") or "") or None
    return None


def cached_review(game_id: str, seat: str, model: str, store: DocumentStore | None = None) -> dict | None:
    """The stored review of this seat by this model, if it is this version's."""
    data = (store or default_store()).get(REVIEW_COLLECTION, review_id(game_id, seat, model))
    if data is None or data.get("version") != REVIEW_VERSION:
        return None
    return {**data, "cached": True}


def reviews_by(user_id: str, store: DocumentStore | None = None) -> list[dict]:
    """Every review this account paid for, newest first — what stays with
    the account whatever happens to the game's logs."""
    rows = (store or default_store()).list(REVIEW_COLLECTION, where={"by": user_id})
    rows.sort(key=lambda r: -float(r.get("created") or 0))
    return [{**r, "cached": True} for r in rows]


def import_legacy_reviews(data_dir: Path, store: DocumentStore | None = None) -> int:
    """One-time import of `review-<seat>[.<model>].json` files from the game
    dirs (where reviews lived for a day) into the store; files are kept.
    An imported review has no `by` (the ledger knows who paid) so it opens
    from its game, not from an account page."""
    store = store or default_store()
    if not data_dir.exists() or store.count(REVIEW_COLLECTION):
        return 0
    n = 0
    for path in sorted(data_dir.glob("*/review-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        seat, model = data.get("seat"), data.get("model")
        if not (data.get("version") and seat and model):
            continue
        store.put(REVIEW_COLLECTION, review_id(path.parent.name, seat, model), {**data, "game_id": path.parent.name})
        n += 1
    return n


def _turns_from(data: dict, events: list[dict]) -> list[dict]:
    seqs = {int(e["seq"]) for e in events if isinstance(e.get("seq"), int)}
    out = []
    for t in data.get("turns") or []:
        if not isinstance(t, dict):
            continue
        try:
            turn = int(t.get("turn") or 0)
            seq = int(t.get("seq") or -1)
        except (TypeError, ValueError):
            continue
        out.append(
            {
                "turn": turn,
                "seq": seq if seq in seqs else None,
                "did": str(t.get("did") or "").strip(),
                "better": str(t.get("better") or "").strip(),
                "why": str(t.get("why") or "").strip(),
            }
        )
    return out[:MAX_TURN_ENTRIES]


def review_game(
    game_id: str,
    events: list[dict],
    seat: str,
    *,
    gameplan: str | None = None,
    provider: llm.Provider | None = None,
    user: str | None = None,
    force: bool = False,
    store: DocumentStore | None = None,
) -> dict:
    """The stored review of `seat` by the provider's review model, or a fresh
    one: one `review`-tier call, recorded in the ledger as `kind: review`
    against the game and the account that asked (`by` on the document —
    it's theirs). Returns the review document (`cached` says which)."""
    store = store or default_store()
    p = provider or llm.require()
    model = p.model("review")
    if not force and (data := cached_review(game_id, seat, model, store)) is not None:
        return data
    transcript = transcript_for(events, seat, gameplan)
    t0 = time.monotonic()
    completion = p.complete("review", SYSTEM_PROMPT, transcript, tool=TOOL, max_tokens=3000, timeout=240)
    from fullpod_server.usage import ledger

    row = ledger().record_completion("review", completion, game_id=game_id, seat=seat, user=user)
    data = completion.tool_input or {}
    doc = {
        "version": REVIEW_VERSION,
        "game_id": game_id,
        "seat": seat,
        "by": user,
        "model": completion.model,
        "created": time.time(),
        "seconds": round(time.monotonic() - t0, 1),
        "usd": row.get("usd"),
        "transcript_chars": len(transcript),
        "summary": str(data.get("summary") or "").strip(),
        "turns": _turns_from(data, events),
        "patterns": [str(x).strip() for x in (data.get("patterns") or []) if str(x).strip()][:MAX_PATTERNS],
        "deck_notes": str(data.get("deck_notes") or "").strip(),
    }
    store.put(REVIEW_COLLECTION, review_id(game_id, seat, model), doc)
    return {**doc, "cached": False}
