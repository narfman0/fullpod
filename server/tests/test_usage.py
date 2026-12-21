import time

from fullpod_server.storage import SqliteStore
from fullpod_server.usage import UsageLedger, estimate_usd


def _db(tmp_path, name="a"):
    return SqliteStore(tmp_path / f"{name}.sqlite3")


def test_estimate_prices_cache_buckets():
    # Haiku: $1 in, $5 out; cache read 0.1x, write 1.25x
    assert abs(estimate_usd("claude-haiku-4-5", 1_000_000, 0) - 1.0) < 1e-9
    assert abs(estimate_usd("claude-haiku-4-5", 0, 1_000_000) - 5.0) < 1e-9
    assert abs(estimate_usd("claude-haiku-4-5", 0, 0, cache_read=1_000_000) - 0.10) < 1e-9
    assert abs(estimate_usd("claude-haiku-4-5", 0, 0, cache_write=1_000_000) - 1.25) < 1e-9
    assert abs(estimate_usd("claude-opus-5", 1000, 1000) - (0.005 + 0.025)) < 1e-9
    assert estimate_usd("some-unknown-model", 1000, 1000) is None


def test_ledger_records_and_summarizes(tmp_path):
    led = UsageLedger(_db(tmp_path), daily_budget_usd=0.01)
    r = led.record(
        "pilot",
        "claude-haiku-4-5",
        input_tokens=200,
        cache_read=4000,
        output_tokens=50,
        user="bob",
        game_id="g1",
        seat="AI-1",
    )
    assert r["priced"] and r["usd"] > 0
    led.record("gameplan", "claude-sonnet-5", input_tokens=10_000, output_tokens=1_200)
    led.record("weird", "mystery-model", input_tokens=5)
    s = led.summary()
    assert s["calls"] == 3 and set(s["by_kind"]) == {"gameplan", "pilot", "weird"}
    assert s["by_user"]["bob"] > 0 and s["by_user"]["anon"] > 0
    assert s["today_usd"] == s["month_usd"] == s["total_usd"] > 0.01
    assert s["over_budget"] is True and led.over_budget()
    assert UsageLedger(_db(tmp_path, "b"), daily_budget_usd=None).summary()["over_budget"] is False


def test_summary_buckets_by_day(tmp_path):
    led = UsageLedger(_db(tmp_path, "u"))
    old = led.record("pilot", "claude-haiku-4-5", input_tokens=1_000_000)
    # a row from 3 days ago, appended directly to the store's log
    led.store.append("usage", {**old, "ts": old["ts"] - 3 * 86400})
    led.record("pilot", "claude-haiku-4-5", input_tokens=1_000_000)
    s = led.summary(now=time.time())
    assert abs(s["today_usd"] - 2.0) < 1e-6 and abs(s["total_usd"] - 3.0) < 1e-6


def test_record_completion_prices_by_table_or_by_provider(tmp_path):
    from fullpod_server.llm import Completion, Usage

    led = UsageLedger(_db(tmp_path, "u"))
    estimated = led.record_completion(
        "deck_draft",
        Completion(text="", usage=Usage(100, 10, 0, 50), model="claude-opus-5", provider="anthropic"),
    )
    assert estimated["provider"] == "anthropic" and estimated["cache_write"] == 50 and estimated["usd"] > 0
    charged = led.record_completion(
        "pilot",
        Completion(text="", usage=Usage(100, 10), model="some/other-model", provider="openrouter", usd=0.0123),
    )
    assert charged["priced"] and charged["usd"] == 0.0123  # the provider's charge, not the table
    s = led.summary()
    assert set(s["by_provider"]) == {"anthropic", "openrouter"} and s["by_provider"]["openrouter"] == 0.0123


def test_budget_warning_at_80_percent(tmp_path):
    led = UsageLedger(_db(tmp_path, "u"), daily_budget_usd=1.0)
    led.record("pilot", "claude-haiku-4-5", input_tokens=850_000)  # $0.85
    s = led.summary()
    assert s["budget_warning"] is True and s["over_budget"] is False


def _counting_rows(monkeypatch, store):
    """Counts reads of the whole usage log (`rows("usage")` with no filter)."""
    n = {"whole": 0}
    real = store.rows

    def rows(log, where=None):
        if log == "usage" and where is None:
            n["whole"] += 1
        return real(log, where)

    monkeypatch.setattr(store, "rows", rows)
    return n


def test_budget_user_and_game_spend_come_from_rollups_not_the_whole_log(tmp_path, monkeypatch):
    """#132: History priced its rows, `check_budget` and every pilot decision
    checked the budget by reading every usage row ever recorded. The rollups
    `record` keeps answer the same questions with one read each."""
    store = _db(tmp_path, "r")
    led = UsageLedger(store, daily_budget_usd=1.0)
    led.record("pilot", "claude-haiku-4-5", input_tokens=500_000, user="bob", game_id="g1")  # $0.50
    led.record("pilot", "claude-haiku-4-5", input_tokens=400_000, user="bob", game_id="g2")  # $0.40
    led.record("review", "claude-haiku-4-5", input_tokens=200_000, user="carol", game_id="g1")  # $0.20
    whole = _counting_rows(monkeypatch, store)
    b = led.budget()
    assert b["today_usd"] == b["month_usd"] == 1.1 and b["over_budget"] and led.over_budget()
    assert led.user_summary("bob") == {"today_usd": 0.9, "month_usd": 0.9}
    assert led.user_summary("nobody") == {"today_usd": 0.0, "month_usd": 0.0}
    assert led.game_spend(["g1", "g2", "g3"]) == {"g1": 0.7, "g2": 0.4}
    assert led.game_spend([]) == {}
    assert whole["whole"] == 0
    # and they agree with the whole-log summary the owner reads
    s = led.summary()
    assert (s["today_usd"], s["month_usd"]) == (b["today_usd"], b["month_usd"])


def test_rollups_fold_in_a_log_written_before_them_once(tmp_path, monkeypatch):
    """A store from before the rollups: the first ask folds the whole log in
    once (at boot, `ensure_rollups`), and never again."""
    store = _db(tmp_path, "old")
    now = time.time()
    store.append("usage", {"ts": now, "kind": "pilot", "usd": 0.25, "user": "bob", "game_id": "g1"})
    store.append("usage", {"ts": now, "kind": "pilot", "usd": 0.5, "user": None, "game_id": None})
    store.append("usage", {"ts": now - 40 * 86400, "kind": "pilot", "usd": 9.0, "user": "bob", "game_id": "g0"})
    whole = _counting_rows(monkeypatch, store)
    led = UsageLedger(store, daily_budget_usd=None)
    led.ensure_rollups()
    assert whole["whole"] == 1
    led.record("pilot", "claude-haiku-4-5", input_tokens=1_000_000, user="bob", game_id="g1")  # $1
    assert led.budget()["today_usd"] == 1.75
    assert led.user_summary("bob")["today_usd"] == 1.25 and led.user_summary("anon")["today_usd"] == 0.5
    assert led.game_spend(["g0", "g1"]) == {"g0": 9.0, "g1": 1.25}
    # a second ledger on the same store finds them built
    UsageLedger(store).ensure_rollups()
    assert whole["whole"] == 1
