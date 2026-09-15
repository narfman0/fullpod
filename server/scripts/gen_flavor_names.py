"""Regenerate `fullpod_server/data/flavor_names.json` — the flavor-name alias map.

Flavor names ("Widow-Making Infiltrator" for Dauthi Voidwalker) are a *printing*
level Scryfall field: they exist in the default-cards/all-cards bulk, never in
oracle-cards, which is what the card index is built from. Decklist sites export
them, so a pasted list can carry names the index has never seen.

  uv run python scripts/gen_flavor_names.py             # from the Scryfall API (~4 requests)
  uv run python scripts/gen_flavor_names.py --bulk PATH # from a default-cards bulk dump

Pick the newest printing when a flavor name appears on more than one.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "fullpod_server" / "data" / "flavor_names.json"
SEARCH = "https://api.scryfall.com/cards/search"
USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"


def from_api() -> list[dict]:
    url = f"{SEARCH}?{urllib.parse.urlencode({'q': 'has:flavorname', 'unique': 'prints', 'order': 'released'})}"
    out: list[dict] = []
    while url:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = json.loads(resp.read().decode())
        out.extend(page.get("data") or [])
        url = page.get("next_page")
    return out


def from_bulk(path: Path) -> list[dict]:
    """One card per line (Scryfall's bulk dumps), only the rows we care about."""
    out = []
    with open(path) as f:
        for line in f:
            if '"flavor_name"' not in line:
                continue
            card = json.loads(line.strip().rstrip(","))
            if card.get("flavor_name"):
                out.append(card)
    return out


def build(cards: list[dict]) -> dict:
    aliases: dict[str, dict] = {}
    real_names = {c["name"] for c in cards if c.get("name")}
    for card in sorted(cards, key=lambda c: c.get("released_at") or ""):
        flavor, name = card.get("flavor_name"), card.get("name")
        if not flavor or not name or flavor == name or flavor in real_names:
            continue
        aliases[flavor] = {
            "name": name,
            "set": (card.get("set") or "").upper(),
            "number": card.get("collector_number") or "",
        }
    return {"version": 1, "aliases": dict(sorted(aliases.items()))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", type=Path, help="a Scryfall default-cards/all-cards dump (one card per line)")
    args = ap.parse_args()
    cards = from_bulk(args.bulk) if args.bulk else from_api()
    data = build(cards)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"{len(data['aliases'])} flavor names -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
