"""The plans as a player reads them (docs/plans.md): what each one is, what
it grants each month, and whether it sees the ad slots. The numbers come
from where they are enforced — the monthly grant from `credits`, the price
from the Patreon pledge that is worth the plan — so the sheet cannot
promise something the gates do not do.

Nothing here is a paywall on the game (AGENTS.md "Legal bright lines"):
every plan plays unlimited games against XMage's AI with every card. Plans
differ in ads and in the credit that LLM features draw down.
"""

from __future__ import annotations

from fullpod_server import patreon
from fullpod_server.credits import ESTIMATE_USD, monthly_credit_usd

PLAN_COPY = {
    "free": (
        "Free",
        "The whole game, against XMage's AI.",
        [
            "Unlimited games against the built-in AI, every card",
            "Deck import, the game log, undo and replays",
            "AI opponents and reviews whenever you hold credit",
        ],
    ),
    "supporter": (
        "Supporter",
        "No ads, and a little credit to play AI opponents.",
        ["Everything in Free", "No ads", "Monthly credit for AI opponents and reviews"],
    ),
    "pro": (
        "Pro",
        "AI opponents as your regular pod.",
        ["Everything in Supporter", "A larger monthly credit: AI opponents, game reviews, deck strengthening"],
    ),
}


def catalog() -> dict:
    """`GET /api/plans`: the plans lowest first, and how to get one."""
    linked = patreon.configured()
    plans = [
        {
            "id": plan,
            "name": name,
            "blurb": blurb,
            "perks": perks,
            "ads": plan == "free",
            "monthly_credit_usd": monthly_credit_usd(plan),
            "price_usd": None if plan == "free" else round(patreon.threshold_cents(plan) / 100, 2),
        }
        for plan, (name, blurb, perks) in PLAN_COPY.items()
    ]
    return {
        "plans": plans,
        "estimates_usd": dict(ESTIMATE_USD),
        "patreon": {"enabled": linked, "url": patreon.page_url() if linked else ""},
    }
