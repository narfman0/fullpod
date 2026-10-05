"""`python -m fullpod_server.dbtool`: the document store's two maintenance
verbs (docs/production.md, step 1).

- `copy --to postgresql://… [--from HOME]` copies a sqlite home's store
  (`HOME/fullpod.sqlite3`, or a `.sqlite3` file named directly; default
  `$FULLPOD_HOME`) into an empty Postgres database: every document with its
  `updated` stamp, every log row in order, in one transaction — all of it
  lands or none does, and a database that already has rows is refused, so
  a second run cannot double the logs. Then it reads the counts back from
  the target and exits 1 if any differs. Stop the server first: a write
  after the copy stays behind in the sqlite file.
- `latency [--url URL] [--user ID] [--n N]` times what every authenticated
  request asks of the store (`deps.identity_or_none`: the user read, then
  `touch`'s read of the same row) against the configured store or `--url`,
  for an account that exists there (default `owner`). It prints how long
  opening the store took, the first read after it — on a database that
  suspends when idle (Neon), the cold start — and the median, p95 and
  worst of the rest.

Fixed input, fixed output; a password in a URL is never printed.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fullpod_server.auth import UserStore
from fullpod_server.load import percentile
from fullpod_server.paths import home
from fullpod_server.storage import PostgresStore, default_db_url, open_store


def redact(url: str) -> str:
    """The URL without its password."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    netloc = parts.netloc.replace(f":{parts.password}@", ":***@", 1)
    return urlunsplit(parts._replace(netloc=netloc))


def sqlite_path(source: str | Path) -> Path:
    p = Path(source).expanduser()
    return p / "fullpod.sqlite3" if p.is_dir() else p


def read_sqlite(path: Path) -> tuple[list[tuple[str, str, dict, float]], list[tuple[str, dict]]]:
    """Every document (collection, id, body, updated) and log row (log, body),
    straight from the file, read-only, in id and sequence order."""
    import json

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        docs = [
            (c, i, json.loads(b), float(u))
            for c, i, b, u in conn.execute(
                "SELECT collection, id, body, updated FROM documents ORDER BY collection, id"
            )
        ]
        logs = [(lg, json.loads(b)) for lg, b in conn.execute("SELECT log, body FROM logs ORDER BY seq")]
    finally:
        conn.close()
    return docs, logs


def _tally(keys) -> dict[str, int]:
    out: dict[str, int] = {}
    for k in keys:
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def copy(source: str | Path, target_url: str, out=sys.stdout) -> int:
    path = sqlite_path(source)
    if not path.is_file():
        print(f"no sqlite store at {path}", file=out)
        return 2
    if not target_url.startswith(("postgresql://", "postgres://")):
        print("--to must be a postgresql:// URL", file=out)
        return 2
    docs, logs = read_sqlite(path)
    collections, log_counts = _tally(d[0] for d in docs), _tally(r[0] for r in logs)
    print(f"from {path}", file=out)
    print(f"to   {redact(target_url)}", file=out)
    target = PostgresStore(target_url)
    try:
        try:
            target.load(docs, logs)
        except ValueError as exc:
            print(f"refused: {exc}; nothing was copied", file=out)
            return 1
        bad = 0
        for kind, counts, read in (
            ("collection", collections, target.count),
            ("log", log_counts, lambda name: len(target.rows(name))),
        ):
            for name, n in counts.items():
                got = read(name)
                bad += got != n
                print(
                    f"{kind:<10}  {name:<24} {n:>7}" + ("" if got == n else f"  MISMATCH: target has {got}"), file=out
                )
    finally:
        target.close()
    print(
        f"copied {len(docs)} documents in {len(collections)} collections and "
        f"{len(logs)} log rows in {len(log_counts)} logs"
        + ("; the target reads back the same counts" if not bad else f"; {bad} counts differ"),
        file=out,
    )
    return 1 if bad else 0


def latency(url: str, user_id: str = "owner", n: int = 200, out=sys.stdout) -> int:
    t0 = time.perf_counter()
    store = open_store(url)
    opened = time.perf_counter() - t0
    try:
        users = UserStore(store)

        def identity_read() -> float:
            # deps.identity_or_none: the user row, then touch() reads it again
            # (and writes it at most every ten minutes).
            t = time.perf_counter()
            users.get(user_id)
            users.touch(user_id)
            return time.perf_counter() - t

        first = identity_read()
        if users.get(user_id) is None:
            print(f"no user {user_id!r} in {redact(url)}", file=out)
            return 2
        rest = [identity_read() for _ in range(n)]
    finally:
        store.close()
    ms = lambda s: f"{s * 1000:8.2f} ms"  # noqa: E731
    print(f"store  {redact(url)}", file=out)
    print(f"user   {user_id}", file=out)
    print(f"open   {ms(opened)}", file=out)
    print(f"first  {ms(first)}", file=out)
    print(f"p50    {ms(percentile(rest, 50) or 0)}", file=out)
    print(f"p95    {ms(percentile(rest, 95) or 0)}", file=out)
    print(f"max    {ms(max(rest, default=0))}", file=out)
    print(f"n      {n:8d}", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fullpod-dbtool", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="verb", required=True)
    c = sub.add_parser("copy", help="copy a sqlite home's store into an empty Postgres database")
    c.add_argument("--to", required=True, help="postgresql:// URL of the target database")
    c.add_argument(
        "--from", dest="source", default=None, help="a FULLPOD_HOME or a .sqlite3 file (default $FULLPOD_HOME)"
    )
    lat = sub.add_parser("latency", help="time the store reads every authenticated request makes")
    lat.add_argument("--url", default=None, help="the store to time (default FULLPOD_DB_URL, else the home's sqlite)")
    lat.add_argument("--user", default="owner", help="an account in that store (default owner)")
    lat.add_argument("--n", type=int, default=200, help="timed reads after the first (default 200)")
    a = p.parse_args(argv)
    if a.verb == "copy":
        return copy(a.source or home(), a.to)
    return latency(a.url or default_db_url(), a.user, a.n)


if __name__ == "__main__":
    sys.exit(main())
