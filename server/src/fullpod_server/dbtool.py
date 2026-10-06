"""`python -m fullpod_server.dbtool`: the document store's maintenance verbs
(docs/production.md, steps 1 and 4).

- `copy --to postgresql://… [--from HOME]` copies a sqlite home's store
  (`HOME/fullpod.sqlite3`, or a `.sqlite3` file named directly; default
  `$FULLPOD_HOME`) into an empty Postgres database: every document with its
  `updated` stamp, every log row in order, in one transaction — all of it
  lands or none does, and a database that already has rows is refused, so
  a second run cannot double the logs. Then it reads the counts back from
  the target and exits 1 if any differs. Stop the server first: a write
  after the copy stays behind in the sqlite file.
- `latency [--url URL] [--user ID] [--n N]` times what every authenticated
  request asks of the store (`deps.user_or_none`: one read of the user's
  row, which `touch` reuses) against the configured store or `--url`,
  for an account that exists there (default `owner`). It prints how long
  opening the store took, the first read after it — on a database that
  suspends when idle (Neon), the cold start — and the median, p95 and
  worst of the rest.
- `games [--url URL] [--home HOME]` checks the `games` index against the
  bucket's manifests and the games on this machine (`GamesIndex.compare`):
  how many game directories, manifests and rows there are, which rows are
  running (listed, not compared), every local game missing from the
  index, every row that is neither local nor stored, every row whose
  fields differ from what its local stream says now, every row whose
  current gen is not the bucket's (`pending`) and every manifest with no
  row (`orphaned`). Exits 0 when they agree, 1 when they don't. Read-only:
  the boot backfill fills the index, `backup now` the bucket. On a box:
  `/opt/fullpod/server/.venv/bin/python -m fullpod_server.dbtool games`
  (docs/production.md steps 4 and 5).
- `recompact [--home HOME] [--url URL] [--game ID]… [--dry-run]` rewrites
  each finished game's `events.jsonl` from full boards into the current
  format — printed text stripped under the rule its engine pin supports,
  boards as verified changesets (`recompact.py`, #80) — verifies the
  rewrite against the original, and replaces it atomically, keeping the
  original as `events.jsonl.orig`. Running and parked games are skipped
  (the stream says whether a game finished, the index's row whether a
  session holds it), and so is a stream with no full boards. One line per
  game, `id  before  after  boards  ok|skipped|failed: reason`, then the
  totals; exits 1 when any game failed (it is left as it was). `--dry-run`
  does everything but the rename. The card index is `FULLPOD_CARD_DB`,
  else `HOME/cards.sqlite3`. `recompact --drop-originals [--game ID]…`
  removes the `.orig` files once the bucket holds the converted streams
  (#72): per game, only when `GameArchive.stored_is_current` says the
  bucket's copy is exactly what is on the disk; a game whose copy is
  missing or older keeps its `.orig` and is listed.
- `dump [--url URL] [--file PATH]` writes the nightly store dump now
  (`store_dump.py`): to the bucket as `store/<today>.jsonl.zst`, keeping
  the last `FULLPOD_STORE_DUMPS_KEEP`, or to a file.
- `restore SOURCE [--to URL]` loads a dump — a bucket key or a file — into
  an empty store (sqlite or Postgres) in one transaction, refuses a store
  that has rows, and reads the counts back.

Fixed input, fixed output; a password in a URL is never printed.
"""

from __future__ import annotations

import argparse
import os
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
            # deps.user_or_none: one read of the user row; touch() stamps it
            # (a write at most every ten minutes, no read of its own).
            t = time.perf_counter()
            user = users.get(user_id)
            if user is not None:
                users.touch(user)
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


def games(url: str, games_dir: Path, out=sys.stdout, blobs=None) -> int:
    from fullpod_server import blobs as blob_mod
    from fullpod_server.archive import GameArchive
    from fullpod_server.games_index import GamesIndex

    bucket = blobs or blob_mod.from_env()
    store = open_store(url)
    try:
        index = GamesIndex(games_dir, store)
        manifests = GameArchive(games_dir, index, bucket).manifests()
        r = index.compare(manifests)
    finally:
        store.close()
    running = " ".join(r["running"])
    print(f"store    {redact(url)}", file=out)
    print(f"bucket   {bucket.where}", file=out)
    print(f"games    {games_dir}", file=out)
    print(f"dirs     {r['dirs']}", file=out)
    print(f"stored   {r['stored']}", file=out)
    print(f"rows     {r['rows']}", file=out)
    print(f"running  {len(r['running'])} (not compared){': ' + running if running else ''}", file=out)
    print(f"missing  {len(r['missing'])}", file=out)
    print(f"extra    {len(r['extra'])}", file=out)
    print(f"differ   {len(r['differ'])}", file=out)
    print(f"pending  {len(r['pending'])}", file=out)
    print(f"orphaned {len(r['orphaned'])}", file=out)
    for gid in r["missing"]:
        print(f"  missing {gid}", file=out)
    for gid in r["extra"]:
        print(f"  extra   {gid}", file=out)
    for gid, fields in sorted(r["differ"].items()):
        print(f"  differ  {gid}: {', '.join(fields)}", file=out)
    for gid in r["pending"]:
        print(f"  pending {gid}", file=out)
    for gid in r["orphaned"]:
        print(f"  orphaned {gid}", file=out)
    print(f"agree    {'yes' if r['agree'] else 'no'}", file=out)
    return 0 if r["agree"] else 1


def cards_db(home_dir: Path) -> Path:
    """The card index a box reads: `FULLPOD_CARD_DB` (the image's seed), else the home's."""
    override = os.environ.get("FULLPOD_CARD_DB")
    return Path(override).expanduser() if override else home_dir / "cards.sqlite3"


def recompact(
    games_dir: Path,
    url: str,
    cards: Path,
    game_ids: list[str] | None = None,
    dry_run: bool = False,
    out=sys.stdout,
) -> int:
    from fullpod_server.card_data import CardIndex
    from fullpod_server.games_index import COLLECTION, GamesIndex
    from fullpod_server.history import summarize_game
    from fullpod_server.recompact import Result, recompact_game

    if not games_dir.is_dir():
        print(f"no games directory at {games_dir}", file=out)
        return 2
    index = CardIndex(db_path=cards)
    try:
        n_cards = index.count() if cards.is_file() else 0
    except sqlite3.Error:
        n_cards = 0
    if not n_cards:
        print(f"no card index at {cards}: boards would keep their printed text, so nothing is converted", file=out)
        return 2
    dirs = sorted(d for d in games_dir.iterdir() if d.is_dir() and (d / "events.jsonl").exists())
    if game_ids:
        unknown = sorted(set(game_ids) - {d.name for d in dirs})
        if unknown:
            print(f"no game {', '.join(unknown)} in {games_dir}", file=out)
            return 2
        dirs = [d for d in dirs if d.name in set(game_ids)]
    print(f"store      {redact(url)}", file=out)
    print(f"games      {games_dir}", file=out)
    print(f"cards      {cards} ({n_cards} cards)", file=out)
    print(f"mode       {'dry run: nothing is replaced' if dry_run else 'replace, keeping events.jsonl.orig'}", file=out)
    results: list[Result] = []
    store = open_store(url)
    try:
        for d in dirs:
            summary = summarize_game(d)
            row = store.get(COLLECTION, d.name) or {}
            res = Result(d.name, before=(d / "events.jsonl").stat().st_size, status="skipped")
            if summary is None:
                res.reason = "no game.created"
            elif row.get("state") == "running":
                res.reason = "running"
            elif not summary.get("finished"):
                res.reason = "parked"
            else:
                res = recompact_game(d, index, dry_run=dry_run)
                if res.status == "ok" and not dry_run and row:
                    # A write to the game: its row's gen moves on (its place
                    # in the listings doesn't), so the bucket's copy is
                    # uploaded again in the new form (archive.py).
                    GamesIndex(games_dir, store).update(d.name, touched=row.get("touched"))
            results.append(res)
            dash = lambda v: "-" if v is None else v  # noqa: E731
            print(
                f"{res.game_id}  {res.before:>11}  {dash(res.after):>11}  {dash(res.boards):>6}  "
                f"{res.status}{': ' + res.reason if res.reason else ''}",
                file=out,
            )
    finally:
        store.close()
    ok = [r for r in results if r.status == "ok"]
    skipped = _tally(r.reason or "" for r in results if r.status == "skipped")
    failed = [r for r in results if r.status == "failed"]
    before, after = sum(r.before for r in ok), sum(r.after or 0 for r in ok)
    print(f"games      {len(results)}", file=out)
    print(
        f"{'would convert' if dry_run else 'converted'}  {len(ok)}: {before} -> {after} bytes"
        + (f" ({100 * (before - after) / before:.1f} % less)" if before else ""),
        file=out,
    )
    print(f"skipped    {sum(skipped.values())}" + "".join(f", {n} {why}" for why, n in skipped.items()), file=out)
    print(f"failed     {len(failed)}" + (": " + " ".join(r.game_id for r in failed) if failed else ""), file=out)
    for r in failed:
        for p in r.problems[1:]:
            print(f"  {r.game_id}  {p}", file=out)
    return 1 if failed else 0


def drop_originals(games_dir: Path, url: str, game_ids: list[str] | None = None, out=sys.stdout, blobs=None) -> int:
    """Remove each game's `events.jsonl.orig`, but only where the bucket's
    copy is exactly the converted directory (`GameArchive.stored_is_current`);
    a game whose copy is missing or older keeps its original and is listed."""
    from fullpod_server import blobs as blob_mod
    from fullpod_server.archive import GameArchive
    from fullpod_server.games_index import GamesIndex

    origs = sorted(games_dir.glob("*/events.jsonl.orig")) if games_dir.is_dir() else []
    if game_ids:
        origs = [p for p in origs if p.parent.name in set(game_ids)]
    bucket = blobs or blob_mod.from_env()
    print(f"bucket     {bucket.where}", file=out)
    print(f"originals  {len(origs)} ({sum(p.stat().st_size for p in origs)} bytes)", file=out)
    dropped = freed = 0
    kept: list[str] = []
    store = open_store(url)
    try:
        archive = GameArchive(games_dir, GamesIndex(games_dir, store), bucket)
        for p in origs:
            gid = p.parent.name
            if archive.stored_is_current(gid):
                size = p.stat().st_size
                p.unlink()
                dropped += 1
                freed += size
                print(f"{gid}  dropped  {size}", file=out)
            else:
                kept.append(gid)
                print(f"{gid}  kept: the bucket's copy is missing or older than the stream here", file=out)
    finally:
        store.close()
    print(f"dropped    {dropped} ({freed} bytes)", file=out)
    print(f"kept       {len(kept)}" + (" — `backup now` uploads them, then run this again" if kept else ""), file=out)
    return 1 if kept else 0


def dump(url: str, file: Path | None = None, out=sys.stdout, blobs=None) -> int:
    """The nightly store dump, now: to the bucket under today's key, or to `file`."""
    from datetime import UTC, datetime

    from fullpod_server import blobs as blob_mod
    from fullpod_server import store_dump

    store = open_store(url)
    try:
        if file is not None:
            data, counts = store_dump.encode(store)
            Path(file).write_bytes(data)
            r = {"key": str(file), **counts, "bytes": len(data), "removed": []}
        else:
            bucket = blobs or blob_mod.from_env()
            r = store_dump.write(store, bucket, datetime.now(UTC).date().isoformat())
            print(f"bucket   {bucket.where}", file=out)
    finally:
        store.close()
    print(f"store    {redact(url)}", file=out)
    print(f"wrote    {r['key']}", file=out)
    print(f"docs     {r['documents']}", file=out)
    print(f"logs     {r['logs']}", file=out)
    print(f"bytes    {r['bytes']}", file=out)
    for k in r["removed"]:
        print(f"  removed {k}", file=out)
    return 0


def restore(source: str, target_url: str, out=sys.stdout, blobs=None) -> int:
    """Load a store dump — a bucket key (`store/<date>.jsonl.zst`) or a local
    file — into an empty store, and read the counts back."""
    from fullpod_server import blobs as blob_mod
    from fullpod_server import store_dump

    path = Path(source).expanduser()
    if path.is_file():
        data = path.read_bytes()
        where = str(path)
    else:
        bucket = blobs or blob_mod.from_env()
        try:
            data = bucket.get(source)
        except (KeyError, ValueError):
            print(f"no dump {source} in {bucket.where} (and no such file)", file=out)
            return 2
        where = f"{bucket.where}/{source}"
    try:
        docs, logs = store_dump.decode(data)
    except ValueError as exc:
        print(f"refused: {exc}", file=out)
        return 2
    collections, log_counts = _tally(d[0] for d in docs), _tally(r[0] for r in logs)
    print(f"from {where}", file=out)
    print(f"to   {redact(target_url)}", file=out)
    target = open_store(target_url)
    try:
        try:
            target.load(docs, logs)  # type: ignore[attr-defined]
        except ValueError as exc:
            print(f"refused: {exc}; nothing was restored", file=out)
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
        f"restored {len(docs)} documents and {len(logs)} log rows"
        + ("; the target reads back the same counts" if not bad else f"; {bad} counts differ"),
        file=out,
    )
    return 1 if bad else 0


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
    g = sub.add_parser("games", help="check the games index against the bucket's manifests and the local games")
    g.add_argument("--url", default=None, help="the store (default FULLPOD_DB_URL, else the home's sqlite)")
    g.add_argument("--home", default=None, help="the FULLPOD_HOME whose games/ to scan (default $FULLPOD_HOME)")
    r = sub.add_parser("recompact", help="rewrite finished games' streams into the current board format")
    r.add_argument("--home", default=None, help="the FULLPOD_HOME whose games/ to convert (default $FULLPOD_HOME)")
    r.add_argument("--url", default=None, help="the store (default FULLPOD_DB_URL, else HOME's sqlite)")
    r.add_argument("--game", action="append", default=None, help="only this game id (repeatable)")
    r.add_argument("--dry-run", action="store_true", help="convert and verify, replace nothing")
    r.add_argument(
        "--drop-originals",
        action="store_true",
        help="remove the kept .orig files whose game the bucket holds as converted",
    )
    d = sub.add_parser("dump", help="dump the store to the bucket (store/<today>.jsonl.zst) or a file, now")
    d.add_argument("--url", default=None, help="the store (default FULLPOD_DB_URL, else the home's sqlite)")
    d.add_argument("--file", default=None, help="write here instead of the bucket")
    rs = sub.add_parser("restore", help="load a store dump into an empty store")
    rs.add_argument("source", help="a bucket key (store/<date>.jsonl.zst) or a local file")
    rs.add_argument(
        "--to", default=None, help="the empty target store (default FULLPOD_DB_URL, else the home's sqlite)"
    )
    a = p.parse_args(argv)
    if a.verb == "copy":
        return copy(a.source or home(), a.to)
    if a.verb == "games":
        return games(a.url or default_db_url(), Path(a.home or home()) / "games")
    if a.verb == "recompact":
        root = Path(a.home).expanduser() if a.home else home()
        url = a.url or os.environ.get("FULLPOD_DB_URL") or f"sqlite:///{root / 'fullpod.sqlite3'}"
        if a.drop_originals:
            return drop_originals(root / "games", url, a.game)
        return recompact(root / "games", url, cards_db(root), a.game, a.dry_run)
    if a.verb == "dump":
        return dump(a.url or default_db_url(), Path(a.file) if a.file else None)
    if a.verb == "restore":
        return restore(a.source, a.to or default_db_url())
    return latency(a.url or default_db_url(), a.user, a.n)


if __name__ == "__main__":
    sys.exit(main())
