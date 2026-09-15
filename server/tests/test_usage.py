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


def test_record_anthropic_shape(tmp_path):
    from types import SimpleNamespace

    led = UsageLedger(_db(tmp_path, "u"))
    r = led.record_anthropic(
        "deck_draft",
        "claude-opus-5",
        SimpleNamespace(
            input_tokens=100, output_tokens=10, cache_read_input_tokens=None, cache_creation_input_tokens=50
        ),
    )
    assert r["input_tokens"] == 100 and r["cache_read"] == 0 and r["cache_write"] == 50 and r["usd"] > 0


def test_cache_hit_rate_and_warning(tmp_path):
    led = UsageLedger(_db(tmp_path, "u"))
    for _ in range(25):
        led.record("pilot", "claude-haiku-4-5", input_tokens=900, cache_read=100, output_tokens=10)
    s = led.summary()
    assert abs(s["cache_hit_rate"] - 0.1) < 1e-6 and s["cache_warning"] is True
    led2 = UsageLedger(_db(tmp_path, "v"))
    led2.record("pilot", "claude-haiku-4-5", input_tokens=100, cache_read=900)
    s2 = led2.summary()
    assert abs(s2["cache_hit_rate"] - 0.9) < 1e-6 and s2["cache_warning"] is False  # too few calls to warn
    assert UsageLedger(_db(tmp_path, "w")).summary()["cache_hit_rate"] is None


def test_budget_warning_at_80_percent(tmp_path):
    led = UsageLedger(_db(tmp_path, "u"), daily_budget_usd=1.0)
    led.record("pilot", "claude-haiku-4-5", input_tokens=850_000)  # $0.85
    s = led.summary()
    assert s["budget_warning"] is True and s["over_budget"] is False
