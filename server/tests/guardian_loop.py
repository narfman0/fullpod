"""The loop from report ffeb05e591 as the engine asks it: Great Oak Guardian
soulbonded to Deadeye Navigator, blinked for {1}{U}, untapping the dorks that
paid for it.

One round is eight questions (game 28f46c046f07, turn 14, cut to one dork):

0. priority — tap Birds of Paradise for mana
1. "Select a color of mana to add 1 of it" — Blue
2. priority — pick Great Oak Guardian (the Navigator's granted blink)
3. the mana prompt for its {1}{U} — Blue and Green from the pool
4. "Pick triggered ability (goes to the stack first)" — Soulbond and the
   Guardian's own enters trigger both trigger every time it comes back:
   Auto-order, Soulbond first
5. "Select a player" for the Guardian's trigger — yourself
6. priority over the two triggers — passed
7. priority over the one still there — passed

What the Basalt Monolith loop (`basalt_loop.py`) does not have: an answer the
engine is told to remember (`auto:N`), a stack of the loop's own to pass
through — by hand, or with the "until the stack resolves" hold — and no
action taken twice a round, so nothing is counted four times until the fourth
round.

`n` is how many answers the seat has given. Everything that names an engine
object moves with it, and from `shuffle_from` on the menus are in another
order too.
"""

CONTEXT = "T14 Precombat Main/Precombat Main (You-1) YOUR_MAIN"
PRIORITY = "Play spells and abilities"
RESPOND = "Play instants and activated abilities"
COLOR = "Select a color of mana to add 1 of it"
PAY = "Pay {1}{U}Great Oak Guardian"
ORDER = "Pick triggered ability (goes to the stack first)"
PLAYER = "Select a player"

SOULBOND = "Soulbond (You may pair this creature with another unpaired creature when either enters the battlefield.)"
ENTERS = "When {this} enters, creatures target player controls get +2/+2 until end of turn. Untap them."

ROUND = 8


def _base(n: int) -> dict:
    return {"ok": True, "action_pending": True, "context": CONTEXT, "game_seq": 500 + n}


def _indexed(choices: list[dict], shuffled: bool) -> list[dict]:
    if shuffled:
        choices = choices[::-1]
    return [{**c, "index": i} for i, c in enumerate(choices)]


def _triggers(n: int) -> list[dict]:
    """The stack after the order was given, top first; the ids are those of
    the round's own order question (step 4), whichever step asks."""
    at = n - (n % ROUND - 4)
    return [_trigger(at, "enters"), _trigger(at, "soulbond")]


def _trigger(n: int, which: str) -> dict:
    source, text = ("Deadeye Navigator", SOULBOND) if which == "soulbond" else ("Great Oak Guardian", ENTERS)
    return {
        "id": f"p{9000 + n}{which[0]}",
        "name": source,
        "kind": "triggered",
        "source_card": source,
        "ability_text": text.replace("{this}", source),
        "owner": "You-1",
    }


def priority(n: int, *, shuffled: bool = False) -> dict:
    """The seat's own main phase, the stack empty; the Birds are on the menu
    until they are tapped."""
    menu = [
        {"id": "p42", "name": "Great Oak Guardian", "action": "activate"},
        {"id": "p100", "name": "Kinnan, Bonder Prodigy", "action": "activate"},
    ]
    if n % ROUND == 0:
        menu.insert(0, {"id": "p6", "name": "Birds of Paradise", "action": "mana"})
    return {
        **_base(n),
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "message": PRIORITY,
        "choices": _indexed(menu, shuffled),
    }


def color(n: int, *, shuffled: bool = False) -> dict:
    return {
        **_base(n),
        "action_type": "GAME_CHOOSE_CHOICE",
        "response_type": "index",
        "required": True,
        "message": COLOR,
        "choices": _indexed([{"description": c} for c in ("White", "Blue", "Black", "Red", "Green")], shuffled),
    }


def pay(n: int, *, shuffled: bool = False) -> dict:
    """The pool is a mana deeper every round: the loop's point."""
    return {
        **_base(n),
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": PAY,
        "choices": _indexed(
            [
                {"name": "Blue", "choice_type": "pool_mana", "count": 16 + n // ROUND},
                {"name": "Green", "choice_type": "pool_mana", "count": 17 + n // ROUND},
            ],
            shuffled,
        ),
        "stack": [
            {
                "id": f"p{8000 + n}",
                "name": "Great Oak Guardian",
                "kind": "activated",
                "source_card": "Great Oak Guardian",
                "ability_text": "{1}{U}: Exile Great Oak Guardian. Return that card to the battlefield under your control.",
                "owner": "You-1",
            }
        ],
    }


def order(n: int, *, shuffled: bool = False) -> dict:
    return {
        **_base(n),
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "message": ORDER,
        "choices": _indexed(
            [
                {"id": f"p{9000 + n}s", "name": "Deadeye Navigator", "target_type": "ability", "text": SOULBOND},
                {"id": f"p{9000 + n}e", "name": "Great Oak Guardian", "target_type": "ability", "text": ENTERS},
            ],
            shuffled,
        ),
    }


def player(n: int, *, shuffled: bool = False) -> dict:
    return {
        **_base(n),
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "message": PLAYER,
        "choices": _indexed(
            [
                {"id": "p404", "name": "You-1", "target_type": "player"},
                {"id": "p405", "name": "Yuma, Proud Protector (CPU)", "target_type": "player"},
            ],
            shuffled,
        ),
        "stack": _triggers(n),
    }


def respond(n: int, *, shuffled: bool = False) -> dict:
    """The seat's priority over its own triggers: two of them, then one."""
    stack = _triggers(n) if n % ROUND == 6 else _triggers(n)[:1]
    return {
        **_base(n),
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "message": RESPOND,
        "choices": _indexed([{"id": "p100", "name": "Kinnan, Bonder Prodigy", "action": "activate"}], shuffled),
        "stack": stack,
    }


QUESTIONS = (priority, color, priority, pay, order, player, respond, respond)


def question(n: int, *, shuffle_from: int | None = None) -> dict:
    """The question the engine asks after `n` answers."""
    shuffled = shuffle_from is not None and n >= shuffle_from
    return QUESTIONS[n % ROUND](n, shuffled=shuffled)


def by_hand(result: dict, *, hold: bool = False) -> str:
    """The option id a person at the board answers `result` with. `hold`:
    they pass the triggers with "until the stack resolves", as the reporter
    did, rather than one pass at a time."""
    at = {str(c.get("name") or c.get("description")): c["index"] for c in result["choices"]}
    message = result["message"]
    if message == PRIORITY:
        return f"idx:{at['Birds of Paradise'] if 'Birds of Paradise' in at else at['Great Oak Guardian']}"
    if message == COLOR:
        return f"idx:{at['Blue']}"
    if message == PAY:
        return f"pay:{at['Blue']},{at['Green']}"
    if message == ORDER:
        return f"auto:{at['Deadeye Navigator']}"
    if message == PLAYER:
        return f"idx:{at['You-1']}"
    return "__pass_until__:stack_resolves" if hold else "no"


# What one round sends the engine, as the choose_action arguments, before and
# after the menus are shuffled.
ROUND_ARGS = [
    {"choice": "0"},
    {"choice": "1"},
    {"choice": "0"},
    {"pay": [0, 1]},
    {"choice": "0", "remember": "rest"},
    {"choice": "0"},
    {"choice": "no"},
    {"choice": "no"},
]
ROUND_ARGS_SHUFFLED = [
    {"choice": "2"},
    {"choice": "3"},
    {"choice": "1"},
    {"pay": [1, 0]},
    {"choice": "1", "remember": "rest"},
    {"choice": "1"},
    {"choice": "no"},
    {"choice": "no"},
]
_SOULBOND_LABEL = f"Deadeye Navigator — {SOULBOND}"
ROUND_LABELS = [
    "Birds of Paradise (tap for mana)",
    "Blue",
    "Great Oak Guardian (activate)",
    "Pay with Blue, Green",
    f"{_SOULBOND_LABEL} first, the rest auto-ordered",
    "You-1",
    "Pass / decline",
    "Pass / decline",
]
