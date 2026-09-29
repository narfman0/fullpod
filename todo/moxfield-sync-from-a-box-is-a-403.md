# Sync and "Sync all" in the lobby do nothing on a deployed box, because Moxfield 403s Fly

Measured 2026-09-28, the two within a minute of each other:

```
POST /api/decks/e1f57320606a/moxfield/sync  (fullpod-dev)
  -> 502 "Moxfield turned the request away (403) — the deck is unchanged; try again later."
moxfield.fetch_deck("mdyk7Zw6tEuRmAR86ijzPw")  (the owner's machine)
  -> 200, 82 lines with their printings
```

Same deck, same public id, same `User-Agent`. It is not the deck, the link or
the code: Cloudflare turns Fly's egress away and answers a home connection.
`docs/decks.md` "Moxfield sync" records this now.

Nothing is broken by it — the route keeps its promise and the stored list is
untouched — but the lobby offers a button that cannot work anywhere the app is
actually deployed, on every linked deck and on "Sync all". Eleven of the
owner's decks on `fullpod-dev` carry a link today, so this is every row.

The workaround is in and is enough for the owner: `client.py decks sync` does
the fetch on the operator's machine and posts the list back
(`docs/decks.md` "The shelf as a CLI"). It is not enough for anyone else,
because a player has no CLI.

## What to decide

- **Say so in the UI, at least.** A Sync button that 403s every time is worse
  than one that isn't there. Cheapest honest version: the lobby asks the box
  once whether it can reach Moxfield (a `HEAD`-ish probe, or a flag the box
  sets at startup) and hides Link/Sync/Sync all when it can't, with a line
  saying where the list can be refreshed instead. Small.
- **Or get the fetch out of Fly.** Options, none investigated: a residential
  or proxy egress for that one request; Moxfield's own API terms (their API
  is not public, so there may be nothing to ask for); or dropping the
  server-side fetch and having the *browser* hand the list over — the browser
  can't call `api2.moxfield.com` (no CORS), but a player pasting a Moxfield
  URL into the box is already how a deck arrives, and a bookmarklet or a
  paste of their own export is not much worse than a button.
- **Or accept it as an operator feature.** Keep the routes for a local server
  (where they work, and where the tests live), take Link/Sync out of the
  lobby, and let the CLI be the only way. Smallest, and closest to the
  standing decision that maintenance is CLI tools — but it removes a feature
  a player can see today.

Owner's call which. Whichever wins, `tests/test_moxfield.py` and
`tests/test_client_decks.py` already mock the one upstream request, so none of
this needs the network to test.
