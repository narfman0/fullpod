"""`python -m fullpod_server.backup`: the games in the bucket
(docs/production.md step 5; `archive.py` is how it works).

- `now [--home HOME] [--url URL]` uploads every game whose index row says
  the bucket's copy is not current — no `stored_gen` (a game from before
  the bucket: the one-time backfill of a box), or a `gen` newer than it —
  and every row whose manifest is missing from the bucket. Running games
  are left to their session. One line per game, then the totals; exits 1
  if any upload failed. Runs beside a running server (it touches only
  games no session holds) and is safe to run twice: a game whose copy is
  current is read and hashed, and nothing is sent.
- `list [--home HOME] [--url URL]` prints every stored game (its gen, file
  count and size in the bucket), the count beside the index's, and the
  store dumps (`store_dump.py`).
- `restore --to HOME [--game ID]` copies every stored game (or one) into
  `HOME/games/`, each file checked against its manifest; a game already
  there is left alone. An app booted on that home indexes them (the boot
  backfill); the accounts come back with `dbtool restore`.

The bucket is the configured one (`BUCKET_NAME`, else `FULLPOD_BLOB_DIR`;
`blobs.py`), the store `FULLPOD_DB_URL` or `--url`. Fixed input, fixed
output; nothing secret is printed.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from fullpod_server import blobs as blob_mod
from fullpod_server import store_dump
from fullpod_server.archive import FetchFailed, GameArchive
from fullpod_server.dbtool import redact
from fullpod_server.games_index import GamesIndex
from fullpod_server.paths import home
from fullpod_server.storage import default_db_url, open_store


def _mb(n: int | float | None) -> str:
    return f"{(n or 0) / 1e6:.2f} MB"


def now(home_dir: Path, url: str, out=sys.stdout, blobs=None) -> int:
    bucket = blobs or blob_mod.from_env()
    store = open_store(url)
    try:
        games = home_dir / "games"
        archive = GameArchive(games, GamesIndex(games, store), bucket)
        todo = archive.pending(legacy=True)
        stored = set(archive.stored_ids())
        rows = archive.index.rows({"state": ("finished", "parked")})
        todo += sorted(
            r["game_id"]
            for r in rows
            if r["game_id"] not in todo and r.get("summary") is not None and r["game_id"] not in stored
        )
        print(f"bucket   {bucket.where}", file=out)
        print(f"store    {redact(url)}", file=out)
        print(f"games    {games}", file=out)
        print(f"pending  {len(todo)}", file=out)
        counts = {"stored": 0, "current": 0, "missing": 0, "running": 0, "unknown": 0, "failed": 0}
        sent = 0
        for gid in todo:
            try:
                r = archive.upload(gid)
            except Exception as exc:
                counts["failed"] += 1
                print(f"  {gid}  failed: {exc!r}", file=out)
                continue
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            sent += int(r.get("bytes") or 0)
            if r["status"] in ("stored", "current"):
                print(
                    f"  {gid}  {r['status']:<8} gen {r['gen']}  files {r['files']}  sent {r['sent']}"
                    f"  {_mb(r.get('bytes'))} -> {_mb(r.get('stored'))} stored",
                    file=out,
                )
            else:
                print(f"  {gid}  {r['status']}", file=out)
    finally:
        store.close()
    print(
        f"stored   {counts['stored']} ({_mb(sent)} read), current {counts['current']}, "
        f"missing {counts['missing']}, running {counts['running']}, failed {counts['failed']}",
        file=out,
    )
    return 1 if counts["failed"] else 0


def list_(home_dir: Path, url: str, out=sys.stdout, blobs=None) -> int:
    bucket = blobs or blob_mod.from_env()
    store = open_store(url)
    try:
        games = home_dir / "games"
        index = GamesIndex(games, store)
        archive = GameArchive(games, index, bucket)
        rows = index.rows()
        total = 0
        ids = archive.stored_ids()
        print(f"bucket   {bucket.where}", file=out)
        for gid in ids:
            m = archive.manifest(gid) or {}
            files = m.get("files") or {}
            size = sum(int(f.get("stored") or 0) for f in files.values())
            total += size
            at = datetime.fromtimestamp(float(m.get("stored_at") or 0), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            print(f"  {gid}  gen {m.get('gen')}  files {len(files)}  {_mb(size)}  {at}", file=out)
    finally:
        store.close()
    not_running = sum(1 for r in rows if r.get("state") != "running" and r.get("summary") is not None)
    print(f"games    {len(ids)} stored ({_mb(total)})", file=out)
    print(f"index    {len(rows)} rows, {not_running} not running", file=out)
    keys = store_dump.dumps(bucket)
    print(f"dumps    {len(keys)}", file=out)
    for k in keys:
        print(f"  {k}", file=out)
    return 0


def restore(to: Path, game: str | None = None, out=sys.stdout, blobs=None) -> int:
    bucket = blobs or blob_mod.from_env()
    games = Path(to) / "games"
    # A restore reads the bucket only: the index it is given is never asked.
    archive = GameArchive(games, GamesIndex(games), bucket)
    ids = [game] if game else archive.stored_ids()
    print(f"bucket   {bucket.where}", file=out)
    print(f"to       {games}", file=out)
    counts = {"fetched": 0, "exists": 0, "absent": 0, "failed": 0}
    for gid in ids:
        try:
            r = archive.fetch(gid, into=games)
        except FetchFailed as exc:
            counts["failed"] += 1
            print(f"  {gid}  failed: {exc}", file=out)
            continue
        counts[r["status"]] += 1
        if r["status"] == "fetched":
            print(f"  {gid}  restored  files {r['files']}  {_mb(r['bytes'])}", file=out)
        else:
            print(f"  {gid}  {'not in the bucket' if r['status'] == 'absent' else 'exists'}", file=out)
    print(
        f"restored {counts['fetched']}, exists {counts['exists']}, absent {counts['absent']}, failed {counts['failed']}",
        file=out,
    )
    return 1 if counts["failed"] or counts["absent"] else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fullpod-backup", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="verb", required=True)
    for name, text in (("now", "upload every game whose bucket copy is not current"), ("list", "the stored games")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--home", default=None, help="the FULLPOD_HOME whose games/ to read (default $FULLPOD_HOME)")
        s.add_argument("--url", default=None, help="the store (default FULLPOD_DB_URL, else the home's sqlite)")
    r = sub.add_parser("restore", help="copy stored games into a home's games/")
    r.add_argument("--to", required=True, help="the FULLPOD_HOME to restore into")
    r.add_argument("--game", default=None, help="one game id (default every stored game)")
    a = p.parse_args(argv)
    if a.verb == "restore":
        return restore(Path(a.to).expanduser(), a.game)
    home_dir = Path(a.home).expanduser() if a.home else home()
    url = a.url or default_db_url()
    return now(home_dir, url) if a.verb == "now" else list_(home_dir, url)


if __name__ == "__main__":
    sys.exit(main())
