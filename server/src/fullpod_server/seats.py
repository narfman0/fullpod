"""A seat at the table as the driver sees it: the stream seat id, the engine
username, the deck file, the label people see. Shared by the driver
(`xmage_game.py`), the human loop (`seat_loop.py`), the engine-record relay
(`engine_record.py`) and the pilot (`pilot.py`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

HUMAN_SEAT = "You"
AI_SEAT = "Haiku Rival"
# The answer a pending question gets when its seat concedes mid-question
# (`Game.concede`): not an engine choice — the loop drops the question and
# asks the engine what happened. Same idea as the "__undo__:N" marker.
CONCEDE = "__concede__"

# The table's CPU speed (docs/ai-opponents.md "CPU speed"): how long each
# XMage-AI think may run, in whole seconds — the engine's `max_think_secs`.
# Labelled as speed, not difficulty: play strength is not the goal
# (AGENTS.md). Quick is the default; the engine's window ceiling bounds all
# three.
CPU_SPEEDS: dict[str, int] = {"quick": 2, "normal": 4, "patient": 8}
DEFAULT_CPU_SPEED = "quick"


def cpu_speed_of(value) -> str:
    """A known speed, or the default for anything else (a record from before
    the setting, a value this server doesn't know)."""
    v = str(value or "").strip().lower()
    return v if v in CPU_SPEEDS else DEFAULT_CPU_SPEED


def cpu_think_secs(speed) -> int:
    """The think cap each CPU seat gets at this speed."""
    return CPU_SPEEDS[cpu_speed_of(speed)]


@dataclass
class AISeat:
    seat: str  # stream seat id, "AI-1"
    user: str  # engine username, "AI1-<gid>"
    deck: dict
    dck: Path
    label: str
    prompt_path: Path | None = None
    cpu: bool = False  # XMage's built-in AI: no LLM pilot, no gameplan, no spend
    llm_errors: int = 0  # from the pilot's log tail (health page)
    llm_calls: int = 0
    llm_invalid: int = 0  # answers the engine or the option list rejected (in-house pilot)
    gave_up: bool = False


@dataclass
class HumanSeat:
    seat: str  # stream seat id: "You" for the host, "P2".. for guests at a table
    user: str  # engine username (the seat's name in the engine)
    dck: Path
    label: str
    person: str | None = None  # who sits here (account or anon client id)
    # The newest game_seq this seat has been sent, so boards never go backwards.
    board_seq: int = -1
    # The looked-at piles on this seat's last result, by `seat_loop.look_key`:
    # what `say_looks` has already put in the log.
    looks_said: list[str] = field(default_factory=list)
