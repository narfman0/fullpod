"""Structured server log: one JSON line per notable event on stdout, so
`fly logs` alone tells the story of a game, plus a ring buffer of the last
WARN+ records for the admin health page.

Every record the app logs becomes `{"ts", "level", "logger", "msg", ...}`;
records emitted through `log_event()` also carry `"event"` and their fields
(`game_id`, `seat`, `user`, timings). Exceptions get an `"exc"` field with
the traceback. uvicorn keeps its own (plain-text) loggers — the request log
is noise here, the app records are the signal.

`FULLPOD_LOG_FORMAT=text` keeps the classic one-line format for a terminal.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import sys
import threading
from datetime import UTC, datetime

_EVENT_ATTR = "fullpod_event"
_FIELDS_ATTR = "fullpod_fields"
_CONFIGURED = False


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields) -> None:
    """`logger.log(level, event)` with the fields on the record; the JSON
    formatter flattens them into the line. Text mode appends them as k=v."""
    logger.log(level, event, extra={_EVENT_ATTR: event, _FIELDS_ATTR: fields})


def record_dict(record: logging.LogRecord) -> dict:
    """The structured view of a record (what the JSON line and the ring buffer hold)."""
    out: dict = {
        "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": record.levelname,
        "logger": record.name,
    }
    event = getattr(record, _EVENT_ATTR, None)
    if event:
        out["event"] = event
        out.update(getattr(record, _FIELDS_ATTR, None) or {})
    else:
        out["msg"] = record.getMessage()
    if record.exc_info and record.exc_info[1] is not None:
        out["exc"] = logging.Formatter().formatException(record.exc_info)[-4000:]
    return out


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(record_dict(record), separators=(",", ":"), default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        head = super().format(record)
        fields = getattr(record, _FIELDS_ATTR, None) or {}
        tail = " ".join(f"{k}={v}" for k, v in fields.items())
        return f"{head} {tail}" if tail else head


class RecentRecords(logging.Handler):
    """The last `size` WARN+ records, newest last, for `GET /api/admin/health`."""

    def __init__(self, size: int = 50):
        super().__init__(level=logging.WARNING)
        self.size = size
        self._buf: collections.deque[dict] = collections.deque(maxlen=size)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        d = record_dict(record)
        d["t"] = record.created  # epoch, for ages on the health page
        with self._lock:
            self._buf.append(d)

    def rows(self) -> list[dict]:
        with self._lock:
            return list(self._buf)

    def count_since(self, t: float) -> int:
        with self._lock:
            return sum(1 for r in self._buf if r["t"] >= t)


recent = RecentRecords()


def configure(level: int = logging.INFO) -> None:
    """Install the stdout handler on the root logger once. uvicorn's loggers
    don't propagate, so its request log stays as it was."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True
    root = logging.getLogger()
    root.setLevel(level)
    handler = logging.StreamHandler(sys.stdout)
    if os.environ.get("FULLPOD_LOG_FORMAT", "json").lower() == "text":
        handler.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    else:
        handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.addHandler(recent)
    # Third-party chatter that says nothing about the product.
    for name in ("httpx", "httpx2", "httpcore", "anthropic", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
