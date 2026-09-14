"""Pure translation between bridge ActionResults and human-facing decisions.

The bridge returns a pending decision as an ActionResult (message,
response_type, choices, combat info, ...). These functions turn that into
DecisionOptions for the browser, and a chosen option id back into
choose_action arguments. Pure functions — unit tested without any JVM.

Option id encoding (round-tripped through the client untouched):
  idx:N     -> {"choice": "N"}   pick choices[N]
  yes / no  -> {"choice": ...}   boolean answers, decline, pass
  atk:all   -> {"attackers": "all"}
  amt:N     -> {"amount": N}
"""

from __future__ import annotations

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


def _choice_label(choice: dict) -> str:
    label = str(choice.get("name", f"option {choice.get('index')}"))
    action = choice.get("action")
    cost = choice.get("mana_cost")
    suffix = " · ".join(str(x) for x in (action, cost) if x)
    return f"{label} ({suffix})" if suffix else label


def options_for(result: dict) -> list[DecisionOption]:
    """Enumerate the legal answers for a pending ActionResult."""
    response_type = result.get("response_type")
    options: list[DecisionOption] = []

    if response_type == "boolean":
        return [DecisionOption("yes", "Yes"), DecisionOption("no", "No")]

    if response_type == "amount":
        low = int(result.get("min", 0))
        high = int(result.get("max", low))
        values = sorted({low, (low + high) // 2, high})
        return [DecisionOption(f"amt:{v}", str(v)) for v in values]

    combat_phase = result.get("combat_phase")
    if combat_phase == "declare_attackers":
        options.append(DecisionOption("atk:all", "Attack with everything"))

    for choice in result.get("choices") or []:
        options.append(DecisionOption(f"idx:{choice['index']}", _choice_label(choice)))

    # Decline/pass is legal for priority windows, optional targets, blocks,
    # and "no attacks" — the bridge maps choice:"no" appropriately.
    required = bool(result.get("required"))
    if not required or combat_phase or not options:
        pass_label = {
            "declare_attackers": "No attacks",
            "declare_blockers": "No blocks",
        }.get(str(combat_phase), "Pass / decline")
        options.append(DecisionOption("no", pass_label))
    return options


def action_args_for(option_id: str) -> dict:
    """Map a chosen option id back to choose_action arguments."""
    if option_id.startswith("idx:"):
        return {"choice": option_id.removeprefix("idx:")}
    if option_id.startswith("atk:"):
        return {"attackers": option_id.removeprefix("atk:")}
    if option_id.startswith("amt:"):
        return {"amount": int(option_id.removeprefix("amt:"))}
    if option_id in ("yes", "no"):
        return {"choice": option_id}
    # Raw object id (e.g. "p3") — allowed by the bridge.
    return {"choice": option_id}


def is_game_over(result: dict) -> bool:
    return bool(result.get("game_over") or result.get("player_dead"))
