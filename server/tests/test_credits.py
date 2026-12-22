"""The credit balance (docs/credits.md): the ledger and its cached balance,
charging at the usage seam, reserve/settle around a game, the standing and
hand-posted grants, and where the 402 lands — before a spend, never during
one."""

from __future__ import annotations

import threading
import time

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server.auth import UserStore
from fullpod_server.credits import ESTIMATE_USD, CreditLedger, estimate_usd
from fullpod_server.storage import SqliteStore
from fullpod_server.usage import UsageLedger


@pytest.fixture
def led(tmp_path):
    store = SqliteStore(tmp_path / "c.sqlite3")
    users = UserStore(store)
    users.upsert_by_email("player@example.com")
    return CreditLedger(store, users)


def _uid(led: CreditLedger) -> str:
    return led.users.by_email("player@example.com")["user_id"]


def test_balance_is_the_sum_of_the_rows_and_is_cached(led):
    uid = _uid(led)
    assert led.balance_usd(uid) == 0.0
    led.grant(uid, 5.0, by="owner@example.com")
    led.charge(uid, 0.25)
    assert led.balance_usd(uid) == pytest.approx(4.75)
    assert led.recompute(uid) == pytest.approx(4.75)
    # the cache lives on the user record; the rows are the truth
    assert led.users.get(uid)["credits"] == pytest.approx(4.75)
    led.users.set_credits(uid, 99.0)
    assert led.balance_usd(uid) == 99.0 and led.recompute(uid) == pytest.approx(4.75)
    rows = led.rows(uid)
    assert [r["reason"] for r in rows] == ["grant", "charge"]
    assert rows[0]["by"] == "owner@example.com" and rows[1]["delta_usd"] == -0.25
    assert led.month_charged_usd(uid) == pytest.approx(0.25)


def test_liability_is_what_is_still_in_credit(led):
    a, b = _uid(led), led.users.upsert_by_email("b@example.com")["user_id"]
    led.grant(a, 5.0, by="owner")
    led.grant(b, 1.0, by="owner")
    led.charge(b, 3.0)  # overdrawn: an overrun is not something we owe back
    assert led.liability_usd() == pytest.approx(5.0)


def test_a_charge_moves_the_cached_balance_without_reading_every_row(led, monkeypatch):
    """#132: each pilot decision's charge recomputed the balance from every
    row the account ever posted. The cached balance moves by the new row;
    the rows are read only when there is no cache yet."""
    uid = _uid(led)
    led.grant(uid, 5.0, by="owner")
    for _ in range(20):
        led.charge(uid, 0.01)
    reads = {"n": 0}
    real = led.rows

    def rows(user_id=None):
        reads["n"] += 1
        return real(user_id)

    monkeypatch.setattr(led, "rows", rows)
    for _ in range(20):
        led.charge(uid, 0.01)
    assert reads["n"] == 0
    assert led.balance_usd(uid) == pytest.approx(4.6) and real(uid) and led.recompute(uid) == led.balance_usd(uid)


# Every way the user record is written after it is created, each from a read
# taken before a charge landed (#134).
STALE_WRITES = {
    "rename": lambda users, uid, stale: users.rename(uid, "tester"),
    "mats": lambda users, uid, stale: users.set_mats(uid, {"share": True}),
    "token_art": lambda users, uid, stale: users.set_token_art(uid, "Treasure", {"id": "t1"}),
    "report_emails": lambda users, uid, stale: users.set_report_emails(uid, False),
    "history_visibility": lambda users, uid, stale: users.set_history_visibility(uid, "private"),
    "hidden": lambda users, uid, stale: users.set_hidden(uid, "g1", True),
    "password": lambda users, uid, stale: users.set_password(uid, "a long password"),
    "plan": lambda users, uid, stale: users.set_plan(uid, "pro"),
    "role": lambda users, uid, stale: users.set_role(uid, "tester"),
    "patreon": lambda users, uid, stale: users.set_patreon(uid, None),
    "touch": lambda users, uid, stale: users.touch(stale),
    "sign_in": lambda users, uid, stale: users.upsert_by_email("player@example.com"),
}


@pytest.fixture(params=["sqlite", "postgres"])
def any_led(request, tmp_path):
    """A ledger on sqlite, and on Postgres when the suite can reach one (CI's
    server job sets FULLPOD_TEST_PG_URL, test_storage.py)."""
    import os

    if request.param == "sqlite":
        store = SqliteStore(tmp_path / "c.sqlite3")
    else:
        url = os.environ.get("FULLPOD_TEST_PG_URL")
        if not url:
            pytest.skip("FULLPOD_TEST_PG_URL is not set")
        import psycopg

        from fullpod_server.storage import PostgresStore

        store = PostgresStore(url)
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("DELETE FROM documents; DELETE FROM logs;")
    yield CreditLedger(store, UserStore(store))
    store.close()


@pytest.mark.parametrize("write", sorted(STALE_WRITES))
def test_a_profile_write_from_a_stale_read_never_puts_a_charge_back(any_led, monkeypatch, write):
    """#134: since a charge moves the cached balance by its own row (#132), a
    setter that read the whole user record before a charge landed and wrote
    the whole record back put the old balance back, and the charge was lost
    for good. Each setter now writes only its own field: the read is made
    stale on purpose, and the balance still equals the rows' sum."""
    led = any_led
    uid = led.users.upsert_by_email("player@example.com")["user_id"]
    led.grant(uid, 5.0, by="owner")
    stale = {**led.users.get(uid), "last_seen": 0}  # read before the charge
    led.charge(uid, 0.25)
    with monkeypatch.context() as m:
        m.setattr(led.users, "get", lambda _id: dict(stale))
        m.setattr(led.users, "by_email", lambda _email: dict(stale))
        STALE_WRITES[write](led.users, uid, dict(stale))
    assert led.users.get(uid)["credits"] == pytest.approx(4.75) == led.recompute(uid)
    led.charge(uid, 0.25)
    assert led.balance_usd(uid) == pytest.approx(4.5) == led.recompute(uid)


def test_charges_racing_profile_writes_keep_the_balance_equal_to_the_rows(any_led):
    """#134, as the probe found it: charges land while the account renames
    itself and changes its mats from other threads. The cached balance ends
    equal to the rows' sum (it drifted by 19% of what was charged on sqlite,
    56% on Postgres)."""
    led = any_led
    uid = led.users.upsert_by_email("player@example.com")["user_id"]
    led.grant(uid, 5.0, by="owner")
    done = threading.Event()

    def flood(k: int) -> None:
        i = 0
        while not done.is_set():
            if (i + k) % 2:
                led.users.set_mats(uid, {"share": bool(i % 2)})
            else:
                led.users.rename(uid, f"tester{i % 7}")
            i += 1

    threads = [threading.Thread(target=flood, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    try:
        for _ in range(150):
            led.charge(uid, 0.01)
    finally:
        done.set()
        for t in threads:
            t.join()
    assert led.recompute(uid) == pytest.approx(3.5)
    assert led.balance_usd(uid) == pytest.approx(3.5)


def test_a_drifted_balance_is_put_back_from_the_rows_the_grants_read(led, caplog):
    """The backstop under #134: `ensure_grants` already reads the account's
    rows, so a cached balance that disagrees with them (a writer that put a
    stale one back) is set to their sum there, and logged as `credits.drift`."""
    from fullpod_server.auth import USERS

    uid = _uid(led)
    led.grant(uid, 5.0, by="owner")
    led.charge(uid, 1.0)
    led.store.put(USERS, uid, {**led.users.get(uid), "credits": 5.0})  # the charge, lost
    assert led.balance_usd(uid) == 5.0
    with caplog.at_level("WARNING"):
        led.ensure_grants(led.users.get(uid))
    assert led.balance_usd(uid) == pytest.approx(4.0) == led.recompute(uid)
    assert "credits.drift" in caplog.text


def test_usage_rows_charge_the_account_they_belong_to(tmp_path, monkeypatch):
    store = SqliteStore(tmp_path / "u.sqlite3")
    users = UserStore(store)
    uid = users.upsert_by_email("player@example.com")["user_id"]
    credits = CreditLedger(store, users)
    usage = UsageLedger(store, daily_budget_usd=None, credits=credits)
    credits.grant(uid, 1.0, by="owner")

    usage.record("pilot", "claude-haiku-4-5", input_tokens=10_000, user=uid, game_id="g1")  # $0.01
    assert credits.balance_usd(uid) == pytest.approx(0.99)
    # no account behind it, or nothing to charge: nothing posted
    usage.record("gameplan", "claude-sonnet-5", input_tokens=10_000)
    usage.record("pilot", "claude-haiku-4-5", input_tokens=10_000, user="ghost")
    usage.record("pilot", "mystery-model", input_tokens=10_000, user=uid)
    assert [r["reason"] for r in credits.rows(uid)] == ["grant", "charge"]
    # the markup is a config change, not a feature
    monkeypatch.setenv("FULLPOD_CREDIT_MARKUP", "2")
    usage.record("pilot", "claude-haiku-4-5", input_tokens=10_000, user=uid, game_id="g1")
    assert credits.balance_usd(uid) == pytest.approx(0.97)
    assert usage.summary()["credit_liability_usd"] == pytest.approx(0.97)


def test_reserve_settle_around_a_game(tmp_path):
    store = SqliteStore(tmp_path / "r.sqlite3")
    users = UserStore(store)
    uid = users.upsert_by_email("player@example.com")["user_id"]
    credits = CreditLedger(store, users)
    usage = UsageLedger(store, daily_budget_usd=None, credits=credits)
    credits.grant(uid, 1.0, by="owner")

    held = credits.reserve(uid, "game", "g1")
    assert held.estimate_usd == ESTIMATE_USD["game"]
    assert credits.reserved_usd(uid) == pytest.approx(0.06)
    assert credits.available_usd(uid) == pytest.approx(0.94)
    # reserving the same game again keeps the one hold (a resume is the same game)
    assert credits.reserve(uid, "game", "g1") is held and credits.reserved_usd(uid) == pytest.approx(0.06)

    # the game's own charges eat into its hold as they land
    usage.record("pilot", "claude-haiku-4-5", input_tokens=40_000, user=uid, game_id="g1")  # $0.04
    assert held.charged_usd == pytest.approx(0.04)
    assert credits.reserved_usd(uid) == pytest.approx(0.02)
    assert credits.available_usd(uid) == pytest.approx(0.94)  # balance fell by what the hold released
    assert credits.balance_usd(uid) == pytest.approx(0.96)

    # an overrun: charged past the estimate, the hold is empty, never negative
    usage.record("pilot", "claude-haiku-4-5", input_tokens=100_000, user=uid, game_id="g1")  # $0.10
    assert held.charged_usd == pytest.approx(0.14) and held.outstanding_usd == 0.0
    assert credits.balance_usd(uid) == pytest.approx(0.86)
    assert [r["reason"] for r in credits.rows(uid)] == ["grant", "charge", "charge"]

    # a finished game releases its reservation — once
    assert credits.settle("g1") is held
    assert credits.settle("g1") is None
    assert credits.reserved_usd(uid) == 0.0
    assert credits.available_usd(uid) == pytest.approx(0.86)


def test_a_running_game_is_never_stranded_until_the_hard_multiple(tmp_path):
    store = SqliteStore(tmp_path / "o.sqlite3")
    users = UserStore(store)
    uid = users.upsert_by_email("player@example.com")["user_id"]
    credits = CreditLedger(store, users)
    usage = UsageLedger(store, daily_budget_usd=None, credits=credits)

    credits.reserve(uid, "game", "g1")
    usage.record("pilot", "claude-haiku-4-5", input_tokens=100_000, user=uid, game_id="g1")  # $0.10, balance -$0.10
    assert credits.balance_usd(uid) < 0
    assert credits.on_autopilot(uid, "g1") is False  # over the estimate, nowhere near the multiple
    usage.record("pilot", "claude-haiku-4-5", input_tokens=200_000, user=uid, game_id="g1")  # $0.30 in all
    assert credits.on_autopilot(uid, "g1") is True
    assert credits.on_autopilot(uid, "another-game") is False  # nothing reserved there
    assert credits.on_autopilot("owner", "g1") is False  # the owner is uncapped
    credits.settle("g1")


def test_standing_grants_land_exactly_once(led, monkeypatch):
    uid = _uid(led)
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "1")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "20")
    user = led.users.get(uid)
    assert len(led.ensure_grants(user)) == 1  # free plan: the signup grant only
    assert led.ensure_grants(user) == []
    led.users.set_plan(uid, "pro")
    assert len(led.ensure_grants(led.users.get(uid))) == 1  # this month's pro grant
    assert led.ensure_grants(led.users.get(uid)) == []
    assert led.balance_usd(uid) == pytest.approx(21.0)
    assert sorted(r["ref"] for r in led.rows(uid))[0] == "monthly:" + time.strftime("%Y-%m", time.gmtime())


def test_standing_grants_land_once_under_two_callers(led, monkeypatch):
    """Two requests at the first touch of a month (/api/me and /api/me/credits
    fire independently) must grant it once, not twice."""
    uid = _uid(led)
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "1")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "20")
    led.users.set_plan(uid, "pro")
    user = led.users.get(uid)
    start = threading.Barrier(4)

    def call() -> None:
        start.wait()
        led.ensure_grants(user)

    threads = [threading.Thread(target=call) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(r["ref"] for r in led.rows(uid)) == ["monthly:" + time.strftime("%Y-%m", time.gmtime()), "signup"]
    assert led.balance_usd(uid) == pytest.approx(21.0)


def test_estimates_price_each_kind():
    assert estimate_usd("game") == 0.06 and estimate_usd("review") == 0.10
    assert estimate_usd("strengthen") == 0.30  # docs/deck-strengthen.md
    assert estimate_usd("something-new") == estimate_usd("game")


# ---- over HTTP ----

CARDS = [
    {
        "oracle_id": "o1",
        "name": "Sol Ring",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Artifact",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/sol"},
    },
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The app on the suite's own store (so `credits()` and `svc.users` are
    the one database), with a one-card index."""
    import importlib
    import json

    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_CARDS_BULK", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")  # no allowance: only what the owner grants
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    import fullpod_server.app as appmod
    import fullpod_server.card_data as cd

    importlib.reload(cd)
    importlib.reload(appmod)
    with TestClient(make_app()) as c:
        yield c


def test_402_lands_before_a_spend_and_the_owner_grants(client):
    c = client
    friend = sign_in(c, "skint@example.com")
    UserStore().set_plan(friend, "pro")
    assert c.get("/api/me").json()["credits"]["balance_usd"] == 0.0

    r = c.post("/api/games", json={"opponents": [{"cpu": False}]})
    assert r.status_code == 402 and "Not enough credit" in r.json()["detail"]
    assert "$0.06" in r.json()["detail"]  # what it would have cost
    # refused before anything was spent
    assert c.get("/api/me/credits").json()["entries"] == []

    sign_in(c)  # the owner
    before = c.get("/api/admin/credits").json()["accounts"]
    assert {a["user_id"] for a in before} >= {friend}
    view = c.post(f"/api/admin/credits/{friend}", json={"usd": 5, "reason": "grant", "note": "trying it"}).json()
    assert view["account"]["balance_usd"] == 5.0
    assert view["entries"][0]["reason"] == "grant" and view["entries"][0]["ref"] == "trying it"
    assert view["entries"][0]["by"] == UserStore().ensure_owner()["email"]  # who posted it
    assert c.post(f"/api/admin/credits/{friend}", json={"usd": 0}).status_code == 400
    # a reason we do not know is refused, not filed as a "grant"
    assert c.post(f"/api/admin/credits/{friend}", json={"usd": 1, "reason": "charge"}).status_code == 400
    assert c.post("/api/admin/credits/nobody", json={"usd": 1}).status_code == 404
    users = {u["user_id"]: u for u in c.get("/api/admin/users").json()["users"]}
    assert users[friend]["credits_usd"] == 5.0
    assert c.get("/api/usage").json()["credit_liability_usd"] >= 5.0

    sign_in(c, "skint@example.com")
    me = c.get("/api/me").json()
    assert me["credits"]["balance_usd"] == 5.0 and me["credits"]["estimates_usd"]["review"] == 0.10
    mine = c.get("/api/me/credits").json()
    assert [e["reason"] for e in mine["entries"]] == ["grant"]
    # with credit, the gate lets the game through (the scripted driver plays it)
    assert c.post("/api/games", json={"opponents": [{"cpu": False}]}).status_code == 200


def test_credit_only_gates_llm_work(client):
    friend = sign_in(client, "cheap@example.com")
    UserStore().set_plan(friend, "pro")
    assert client.post("/api/games", json={"opponents": [{"cpu": True}]}).status_code == 200  # XMage's AI is free


def test_a_hold_the_balance_cannot_cover_is_refused(led):
    """#109: a game's reservation is taken under the same rule `check_credit`
    gates on (`strict`), so parking and resuming a game on an empty account
    can't buy a fresh overrun allowance each time; the owner is uncapped and
    the non-strict hold is unchanged."""
    from fullpod_server.credits import NotEnoughCredit

    uid = _uid(led)
    with pytest.raises(NotEnoughCredit):
        led.reserve(uid, "game", "broke", 1, strict=True)
    assert led.reservation("broke") is None and led.reserved_usd(uid) == 0.0
    assert led.reserve("owner", "game", "owners", 3, strict=True).estimate_usd == pytest.approx(0.18)
    led.grant(uid, 0.10, by="owner")
    held = led.reserve(uid, "game", "one-seat", 1, strict=True)
    assert led.available_usd(uid) == pytest.approx(0.04)
    with pytest.raises(NotEnoughCredit):  # what is left after the first hold doesn't cover a second
        led.reserve(uid, "game", "another", 1, strict=True)
    assert led.reserve(uid, "game", "one-seat", 1, strict=True) is held  # the same game keeps its hold


async def test_an_llm_game_on_an_empty_balance_never_starts(led, tmp_path, monkeypatch):
    """#109: `XMageGame.run` reserves strictly — an LLM seat on an account
    whose balance can't cover it stops before the engine is asked for
    anything; a CPU-only game reserves nothing and is never refused."""
    from fullpod_server import xmage_game
    from fullpod_server.credits import NotEnoughCredit
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream

    monkeypatch.setattr(xmage_game, "credits", lambda: led)
    monkeypatch.setattr(xmage_game.llm, "require", lambda: None)
    started = []

    async def _run(self, rng):
        started.append(self.owner)

    async def _cleanup(self):
        pass

    monkeypatch.setattr(xmage_game.XMageGame, "_run", _run)
    monkeypatch.setattr(xmage_game.XMageGame, "_cleanup", _cleanup)
    uid = _uid(led)

    def game(name, cpu):
        stream = EventStream(jsonl_path=tmp_path / f"{name}.jsonl")
        (tmp_path / name).mkdir()
        return xmage_game.XMageGame(
            stream, DecisionRouter(stream=stream), tmp_path / name, ai_decks=[{"cpu": cpu}], owner=uid
        )

    with pytest.raises(NotEnoughCredit):
        await game("llm-broke", cpu=False).run()
    await game("cpu-broke", cpu=True).run()
    assert started == [uid] and led.reservation("cpu-broke") is None


async def test_a_game_that_writes_a_plan_holds_for_it(led, tmp_path, monkeypatch):
    """#125: an LLM seat on a player's own list with no plan written or cached
    makes the driver generate one, charged to the game's owner — so the strict
    hold covers the seat and that plan, and a seat whose plan came with it is
    held for the seat alone."""
    from fullpod_server import xmage_game
    from fullpod_server.credits import NotEnoughCredit
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream

    monkeypatch.setattr(xmage_game, "credits", lambda: led)
    monkeypatch.setattr(xmage_game.llm, "require", lambda: None)

    async def nothing(self, *a):
        pass

    monkeypatch.setattr(xmage_game.XMageGame, "_run", nothing)
    monkeypatch.setattr(xmage_game.XMageGame, "_cleanup", nothing)
    uid = _uid(led)
    deck = {"name": "Mine", "cards": ["1 [LEA:1] Sol Ring", "SB: 1 [MAR:63] Dauthi Voidwalker"]}

    def game(name, spec):
        stream = EventStream(jsonl_path=tmp_path / f"{name}.jsonl")
        (tmp_path / name).mkdir()
        return xmage_game.XMageGame(stream, DecisionRouter(stream=stream), tmp_path / name, ai_decks=[spec], owner=uid)

    led.grant(uid, 0.10, by="owner")
    with pytest.raises(NotEnoughCredit):
        await game("unplanned", deck).run()
    await game("planned", {**deck, "gameplan": "## Deck identity\nmine"}).run()
    assert led.reservation("planned").estimate_usd == pytest.approx(0.06)
    led.grant(uid, 0.10, by="owner")
    await game("unplanned-2", deck).run()
    assert led.reservation("unplanned-2").estimate_usd == pytest.approx(0.11)
