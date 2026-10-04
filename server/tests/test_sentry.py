"""FULLPOD_SENTRY_DSN: what the box tells Sentry about itself (docs/app-health.md "Sentry")."""

import sentry_sdk

from fullpod_server import app as app_module


def test_no_dsn_initialises_nothing(monkeypatch):
    monkeypatch.delenv("FULLPOD_SENTRY_DSN", raising=False)
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: calls.append(kw))
    app_module._init_sentry()
    assert calls == []


def test_a_dsn_initialises_with_the_build_and_the_box(monkeypatch):
    monkeypatch.setenv("FULLPOD_SENTRY_DSN", "https://key@o1.ingest.sentry.io/1")
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://fullpod-dev.fly.dev")
    monkeypatch.setattr(app_module, "GIT_SHA", "abc1234-dirty")
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: calls.append(kw))
    app_module._init_sentry()
    assert calls == [
        {
            "dsn": "https://key@o1.ingest.sentry.io/1",
            "release": "abc1234",
            "environment": "fullpod-dev.fly.dev",
            "traces_sample_rate": 0.0,
        }
    ]
