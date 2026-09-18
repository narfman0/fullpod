"""The two requests the product makes to Scryfall's API, and their rules.

Everything the product knows about cards derives from one bulk dataset,
`default_cards` (every printing, in English or the printed language when a
card exists in only one — the product is English-only, owner decision
2026-09-18). Fetching it is `GET /bulk-data` for the listing, then the JSONL
file off Scryfall's CDN: two requests, no paging. Nothing else in the server
calls `api.scryfall.com` — the card index, the printings, the flavor names
and the token art are all read out of that file (`preprocess.py`), and the
running box only ever hotlinks `image_uris` (plan §07).

The rules still apply to those two requests: 50–100 ms between requests, a
429 for a burst, and a 429 does happen on a shared egress IP (a Fly builder
took one 0.2 s into its first request on 2026-09-18). One process-wide clock
paces every request from this module and a 429 is waited out (Retry-After
when sent, else a growing pause) up to five times before it is an error.
Stdlib only: the data image (`Dockerfile.oracle`) runs this without the venv.
"""

from __future__ import annotations

import gzip
import json
import logging
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
BULK_DATA = "https://api.scryfall.com/bulk-data"
DATASET = "default_cards"

PACE_S = 0.1
_RETRIES = 5
_last_request = 0.0
_pace_lock = threading.Lock()


def open_url(url: str, *, accept: str = "*/*", timeout: float = 120, sleep: Callable[[float], None] = time.sleep):
    """`urlopen` per Scryfall's rules: paced on a process-wide clock, a 429
    retried after Retry-After (or a growing pause) a few times. Scryfall 400s
    a request without both headers."""
    global _last_request
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    for attempt in range(_RETRIES):
        with _pace_lock:
            wait = _last_request + PACE_S - time.monotonic()
            if wait > 0:
                sleep(wait)
            _last_request = time.monotonic()
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == _RETRIES - 1:
                raise
            retry_after = (e.headers.get("Retry-After") or "").strip()
            pause = float(retry_after) if retry_after.isdigit() else 2.0 * (attempt + 1)
            logger.warning("scryfall 429 on %s; retrying in %.0fs", url, pause)
            sleep(pause)
    raise AssertionError("unreachable")


def fetch_json(url: str, *, sleep: Callable[[float], None] = time.sleep) -> dict:
    with open_url(url, accept="application/json", timeout=30, sleep=sleep) as resp:
        return json.loads(resp.read().decode())


def bulk_listing(dataset: str = DATASET, fetch: Callable[[str], dict] = fetch_json) -> dict:
    """The `/bulk-data` entry for a dataset: its `jsonl_download_uri` and
    `updated_at` (Scryfall regenerates every dataset about twice a day, so
    `updated_at` is provenance — which snapshot — not a skip condition)."""
    listing = fetch(BULK_DATA)
    for entry in listing.get("data", []):
        if entry.get("type") == dataset:
            return entry
    raise KeyError(f"no {dataset!r} in {BULK_DATA}")


def download(url: str, dest: Path, opener: Callable[..., object] = open_url) -> Path:
    """Stream a bulk file to `dest`, decompressing when the CDN hands back
    gzip regardless of the name (it has, both ways). Written beside and
    renamed into place, so a half-download is never mistaken for the file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = dest.with_suffix(dest.suffix + ".dl")
    with opener(url) as resp, open(raw, "wb") as f:
        shutil.copyfileobj(resp, f)
    with open(raw, "rb") as f:
        gzipped = f.read(2) == b"\x1f\x8b"
    if gzipped:
        plain = dest.with_suffix(dest.suffix + ".plain")
        with gzip.open(raw, "rb") as src, open(plain, "wb") as out:
            shutil.copyfileobj(src, out)
        raw.unlink()
        raw = plain
    raw.replace(dest)
    return dest
