"""The loop from report bbfbda853c as the engine asks it: Kinnan, Bonder Prodigy
and a Basalt Monolith, one colourless ahead every time round.

One round is four questions the person answers (game dd05c1d3c729, turn 17):

1. priority — pick Basalt Monolith
2. "Choose spell or ability to play" — `{T}: Add {C}{C}{C}.` (Kinnan makes it four)
3. priority — pick Basalt Monolith again (tapped: only the untap is legal, no menu)
4. the mana prompt for the untap's {3} — three of the floating colourless

The same card is picked twice a round on a menu that reads the same both
times, which is the case the detector's own count gets wrong for a repeat:
its fourth pick is the second round, half done.

`n` is how many answers the seat has given. Everything that names an engine
object moves with it — ids every question, and from `shuffle_from` on the
menus are in another order too, so an answer replayed by index or by id picks
the wrong thing."""

CONTEXT = "T17 Precombat Main/Precombat Main (You-1) YOUR_MAIN"
PRIORITY = "Play spells and abilities"
ABILITY_MENU = "Choose spell or ability to play: Basalt Monolith"
PAY = "Pay {3}Basalt Monolith"

ROUND = 4


def _base(n: int, context: str) -> dict:
    return {"ok": True, "action_pending": True, "context": context, "game_seq": 100 + n}


def priority(n: int, *, context: str = CONTEXT, shuffled: bool = False, stack: list | None = None) -> dict:
    choices = [
        {"id": "p5", "name": "Basalt Monolith", "action": "activate"},
        {"id": "p21", "name": "Elvish Mystic", "action": "mana"},
        {"id": "p201", "name": "Thrasios, Triton Hero", "action": "activate"},
    ]
    if shuffled:
        choices.reverse()
    return {
        **_base(n, context),
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "message": PRIORITY,
        "choices": [{**c, "index": i} for i, c in enumerate(choices)],
        **({"stack": stack} if stack else {}),
    }


def ability_menu(n: int, *, context: str = CONTEXT, shuffled: bool = False) -> dict:
    choices = [{"name": "{T}: Add {C}{C}{C}."}, {"name": "{3}: Untap Basalt Monolith."}]
    if shuffled:
        choices.reverse()
    return {
        **_base(n, context),
        "action_type": "GAME_CHOOSE_ABILITY",
        "response_type": "select",
        "message": ABILITY_MENU,
        "choices": [{**c, "index": i} for i, c in enumerate(choices)],
    }


def pay(n: int, *, context: str = CONTEXT, shuffled: bool = False) -> dict:
    """The untap on the stack (a fresh id every activation) and the pool one
    colourless deeper each round."""
    choices = [
        {"id": "p21", "name": "Elvish Mystic", "choice_type": "tap_source", "ability": "{T}: Add {G}."},
        {"name": "Colorless", "choice_type": "pool_mana", "count": 4 + n // ROUND},
    ]
    if shuffled:
        choices.reverse()
    return {
        **_base(n, context),
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": PAY,
        "choices": [{**c, "index": i} for i, c in enumerate(choices)],
        "stack": [
            {
                "id": f"p4{n}",
                "name": "Basalt Monolith",
                "kind": "activated",
                "source_card": "Basalt Monolith",
                "ability_text": "{3}: Untap Basalt Monolith.",
                "owner": "You-1",
            }
        ],
    }


QUESTIONS = (priority, ability_menu, priority, pay)


def question(n: int, *, shuffle_from: int | None = None, **kw) -> dict:
    """The question the engine asks after `n` answers."""
    shuffled = shuffle_from is not None and n >= shuffle_from
    return QUESTIONS[n % ROUND](n, shuffled=shuffled, **kw)


def by_hand(result: dict) -> str:
    """The option id a person at the board answers `result` with."""
    labels = {c["name"]: c["index"] for c in result["choices"]}
    if result["message"] == PRIORITY:
        return f"idx:{labels['Basalt Monolith']}"
    if result["message"] == ABILITY_MENU:
        return f"idx:{labels['{T}: Add {C}{C}{C}.']}"
    return "pay:" + ",".join([str(labels["Colorless"])] * 3)


# What one round sends the engine, as the choose_action arguments, before and
# after the menus are shuffled.
ROUND_ARGS = [{"choice": "0"}, {"choice": "0"}, {"choice": "0"}, {"pay": [1, 1, 1]}]
ROUND_ARGS_SHUFFLED = [{"choice": "2"}, {"choice": "1"}, {"choice": "2"}, {"pay": [0, 0, 0]}]
ROUND_LABELS = [
    "Basalt Monolith (activate)",
    "{T}: Add {C}{C}{C}.",
    "Basalt Monolith (activate)",
    "Pay with Colorless ×3",
]
