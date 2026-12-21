"""Plans (docs/plans.md): three of them, credit rather than the plan as what
unlocks LLM features, the monthly grant per plan, a game priced per LLM seat,
the ad-slot switch, and the sheet's data."""

from __future__ import annotations

import pytest
from helpers import sign_in
from test_credits import client, led  # noqa: F401 — the app and ledger fixtures

from fullpod_server.auth import UserStore, effective_plan
from fullpod_server.credits import credits, estimate_usd, monthly_credit_usd


def test_effective_plan_is_the_higher_of_hand_set_and_patreon():
    assert effective_plan({}) == "free"
    assert effective_plan({"plan": "supporter"}) == "supporter"
    assert effective_plan({"plan": "free", "patreon": {"plan": "pro"}}) == "pro"
    # a lapsed pledge never takes away what the owner gave
    assert effective_plan({"plan": "pro", "patreon": {"plan": "free"}}) == "pro"
    assert effective_plan({"role": "owner"}) == "pro"
    assert effective_plan({"plan": "gold"}) == "free"  # a value we do not know is no plan


def test_monthly_grant_follows_the_plan_and_tops_up_on_an_upgrade(led, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FULLPOD_MONTHLY_CREDIT_USD", raising=False)
    monkeypatch.delenv("FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD", raising=False)
    assert (monthly_credit_usd("free"), monthly_credit_usd("supporter"), monthly_credit_usd("pro")) == (0.0, 1.0, 5.0)
    uid = led.users.by_email("player@example.com")["user_id"]
    assert led.ensure_grants(led.users.get(uid)) == []  # free: nothing
    led.users.set_plan(uid, "supporter")
    assert [r["delta_usd"] for r in led.ensure_grants(led.users.get(uid))] == [1.0]
    # up to pro in the same month: the difference, once
    led.users.set_plan(uid, "pro")
    top_up = led.ensure_grants(led.users.get(uid))
    assert [r["delta_usd"] for r in top_up] == [4.0] and top_up[0]["ref"].endswith(":pro")
    assert led.ensure_grants(led.users.get(uid)) == []
    # down and up again grants nothing more: the month's total is the highest plan's
    led.users.set_plan(uid, "free")
    assert led.ensure_grants(led.users.get(uid)) == []
    led.users.set_plan(uid, "pro")
    assert led.ensure_grants(led.users.get(uid)) == []
    assert led.balance_usd(uid) == pytest.approx(5.0)


def test_the_pledges_part_of_the_monthly_grant_is_keyed_by_the_patreon_account(led, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FULLPOD_MONTHLY_CREDIT_USD", raising=False)
    monkeypatch.delenv("FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD", raising=False)
    pledge = {"id": "p1", "plan": "pro", "status": "active_patron", "cents": 1000}
    a = led.users.upsert_by_email("a@example.com")
    b = led.users.upsert_by_email("b@example.com")
    led.users.set_plan(b["user_id"], "supporter")  # the owner gave b supporter by hand
    paid = led.ensure_grants({**a, "patreon": pledge})
    assert [r["delta_usd"] for r in paid] == [5.0] and paid[0]["ref"].endswith(":patreon:p1")
    # the same pledge on b: b's own supporter credit, nothing from the pledge
    paid = led.ensure_grants({**led.users.get(b["user_id"]), "patreon": pledge})
    assert [r["delta_usd"] for r in paid] == [1.0] and ":patreon:" not in paid[0]["ref"]
    assert led.balance_usd(b["user_id"]) == pytest.approx(1.0)
    # a different pledge is its own month
    other = {**pledge, "id": "p2"}
    paid = led.ensure_grants({**led.users.get(b["user_id"]), "patreon": other})
    assert [r["delta_usd"] for r in paid] == [4.0] and paid[0]["ref"].endswith(":patreon:p2")


def test_a_grant_paid_before_the_pledge_key_is_neither_paid_again_nor_taken(led, monkeypatch):  # noqa: F811
    """A month's grant posted under the old per-account ref stands: the
    account is owed nothing more, and nothing is clawed back."""
    monkeypatch.delenv("FULLPOD_MONTHLY_CREDIT_USD", raising=False)
    from datetime import UTC, datetime

    a = led.users.upsert_by_email("early@example.com")
    month = datetime.now(UTC).strftime("%Y-%m")
    led.post(a["user_id"], 5.0, "grant", ref=f"monthly:{month}")
    assert led.ensure_grants({**a, "patreon": {"id": "p9", "plan": "pro"}}) == []
    assert led.balance_usd(a["user_id"]) == pytest.approx(5.0)


def test_a_game_is_priced_per_llm_seat(led):  # noqa: F811
    assert estimate_usd("game", 3) == pytest.approx(3 * estimate_usd("game"))
    assert estimate_usd("review", 0) == estimate_usd("review")
    uid = led.users.by_email("player@example.com")["user_id"]
    held = led.reserve(uid, "game", "pod", 3)
    assert held.estimate_usd == pytest.approx(0.18) and led.reserved_usd(uid) == pytest.approx(0.18)


def test_credit_unlocks_llm_on_the_free_plan(client):  # noqa: F811
    c = client
    friend = sign_in(c, "free@example.com")
    me = c.get("/api/me").json()
    assert me["plan"] == "free" and me["llm_allowed"] is False
    r = c.post("/api/games", json={"opponents": [{"cpu": False}]})
    assert r.status_code == 403 and "credit or a paid plan" in r.json()["detail"]

    credits().grant(friend, 0.10, by="owner")
    me = c.get("/api/me").json()
    assert me["plan"] == "free" and me["llm_allowed"] is True
    # one LLM seat fits in ten cents; three do not, and say what they would cost
    r = c.post("/api/games", json={"opponents": [{"cpu": False}, {"cpu": False}, {"cpu": False}]})
    assert r.status_code == 402 and "$0.18" in r.json()["detail"]
    gid = c.post("/api/games", json={"opponents": [{"cpu": False}]}).json()["game_id"]
    c.delete(f"/api/games/{gid}")


def test_supporter_is_a_plan_the_owner_can_set(client):  # noqa: F811
    c = client
    friend = sign_in(c, "sup@example.com")
    sign_in(c)
    assert c.post(f"/api/admin/users/{friend}/plan", json={"plan": "supporter"}).json()["plan"] == "supporter"
    sign_in(c, "sup@example.com")
    me = c.get("/api/me").json()
    assert me["plan"] == "supporter" and me["llm_allowed"] is True


def test_ads_follow_the_flag_and_the_free_plan(client):  # noqa: F811
    c = client
    friend = sign_in(c, "ads@example.com")
    assert c.get("/api/me").json()["ads"] is False  # the flag is off
    sign_in(c)
    assert c.post("/api/admin/flags/ads", json={"enabled": True}).json()["enabled"] is True
    assert c.get("/api/me").json()["ads"] is False  # never the owner
    sign_in(c, "ads@example.com")
    assert c.get("/api/me").json()["ads"] is True
    UserStore().set_plan(friend, "supporter")
    assert c.get("/api/me").json()["ads"] is False  # what a supporter pays for


def test_plans_sheet_is_public_and_says_what_the_gates_do(client, monkeypatch):  # noqa: F811
    c = client
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "5")
    c.cookies.clear()
    sheet = c.get("/api/plans").json()
    plans = {p["id"]: p for p in sheet["plans"]}
    assert list(plans) == ["free", "supporter", "pro"]
    assert (
        plans["free"]["ads"] is True and plans["free"]["price_usd"] is None and plans["free"]["monthly_credit_usd"] == 0
    )
    assert plans["supporter"]["ads"] is False and plans["supporter"]["price_usd"] == 4.0
    assert plans["pro"]["monthly_credit_usd"] == 5.0 and plans["pro"]["price_usd"] == 10.0
    assert sheet["patreon"] == {"enabled": False, "url": ""}
    assert sheet["estimates_usd"]["game"] == 0.06
