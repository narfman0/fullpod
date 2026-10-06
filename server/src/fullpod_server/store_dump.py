"""The nightly store dump (docs/production.md step 1 and 5): the document
store's two tables — `documents` and `logs` — as zstd JSON lines in the
bucket, `store/<YYYY-MM-DD>.jsonl.zst`, the last `FULLPOD_STORE_DUMPS_KEEP`
(default 14) kept. A copy of every account, deck, report and index row that
does not depend on the database provider's own backups (Neon's
point-in-time restore), with no extra binary in the image (owner decision
2026-10-06: not `pg_dump`).

The format, one JSON object per line:

    {"dump": 1, "ts": <epoch s>, "documents": N, "logs": M}       # first
    {"collection": "...", "id": "...", "updated": <epoch s>, "body": {...}}
    {"log": "...", "body": {...}}                                  # in sequence order

The ops loop writes it once a UTC day, at the first tick from
`FULLPOD_STORE_DUMP_HOUR` (default 3; empty turns it off).
`python -m fullpod_server.dbtool dump` writes one now; `dbtool restore
<key or file> [--to URL]` loads one into an empty store, sqlite or
Postgres, and reads the counts back.
"""

from __future__ import annotations

import io
import json
import os
import re
import time

import zstandard

from fullpod_server.blobs import LEVEL, Blobs, decompress

PREFIX = "store/"
_KEY = re.compile(r"^store/(\d{4}-\d{2}-\d{2})\.jsonl\.zst$")


def keep() -> int:
    return int(os.environ.get("FULLPOD_STORE_DUMPS_KEEP", "14"))


def dump_hour() -> int | None:
    raw = os.environ.get("FULLPOD_STORE_DUMP_HOUR", "3").strip()
    return int(raw) if raw else None


def key_for(day: str) -> str:
    return f"{PREFIX}{day}.jsonl.zst"


def encode(store) -> tuple[bytes, dict]:
    """The dump of a store, compressed, and its counts."""
    docs, logs = store.export()
    out = io.BytesIO()
    with zstandard.ZstdCompressor(level=LEVEL).stream_writer(out, closefd=False) as w:
        head = {"dump": 1, "ts": time.time(), "documents": len(docs), "logs": len(logs)}
        w.write((json.dumps(head) + "\n").encode())
        for c, i, b, u in docs:
            w.write((json.dumps({"collection": c, "id": i, "updated": u, "body": b}) + "\n").encode())
        for lg, b in logs:
            w.write((json.dumps({"log": lg, "body": b}) + "\n").encode())
    return out.getvalue(), {"documents": len(docs), "logs": len(logs)}


def decode(data: bytes) -> tuple[list[tuple[str, str, dict, float]], list[tuple[str, dict]]]:
    """A dump's documents and log rows, checked against its header's counts."""
    lines = decompress(data).decode("utf-8").splitlines()
    if not lines:
        raise ValueError("an empty dump")
    head = json.loads(lines[0])
    if head.get("dump") != 1:
        raise ValueError("not a store dump (no header line)")
    docs: list[tuple[str, str, dict, float]] = []
    logs: list[tuple[str, dict]] = []
    for line in lines[1:]:
        r = json.loads(line)
        if "collection" in r:
            docs.append((r["collection"], r["id"], r["body"], float(r["updated"])))
        else:
            logs.append((r["log"], r["body"]))
    if len(docs) != head.get("documents") or len(logs) != head.get("logs"):
        raise ValueError(
            f"a cut-off dump: header says {head.get('documents')}/{head.get('logs')}, read {len(docs)}/{len(logs)}"
        )
    return docs, logs


def dumps(blobs: Blobs) -> list[str]:
    """The dumps in the bucket, oldest first."""
    return sorted(k for k in blobs.list(PREFIX) if _KEY.match(k))


def write(store, blobs: Blobs, day: str) -> dict:
    """Dump the store to `store/<day>.jsonl.zst` and keep the last `keep()`.
    {"key", "documents", "logs", "bytes", "removed": [keys]}."""
    data, counts = encode(store)
    key = key_for(day)
    blobs.put(key, data)
    removed = []
    n = keep()
    if n > 0:
        have = dumps(blobs)
        for old in have[: max(0, len(have) - n)]:
            blobs.delete(old)
            removed.append(old)
    return {"key": key, **counts, "bytes": len(data), "removed": removed}
