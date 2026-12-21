"""Tables (pods): a host opens a table, friends join with a 6-character code,
everyone picks a deck and readies up, the host adds AI/CPU seats and starts.
Design: docs/multiplayer-pods.md.

A table is a document (`tables` collection) plus an in-memory fan-out so the
join page updates live. People are identified by `person_id` (the account
when auth is on; the per-browser anon cookie on the LAN), so two phones at
the same table are two seats even without email login.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field

from fullpod_server.storage import DocumentStore, default_store

COLLECTION = "tables"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
MAX_SEATS = 4
# A table's status is one of these or "done"; the lobby reads the rest by it.
OPEN_STATUSES = ("open", "starting", "playing")
# An open table nobody touched for this long is closed by the ops loop.
TABLE_IDLE_S = 6 * 3600
# A closed table is deleted this long after it closed (the daily sweep).
TABLE_KEEP_DONE_S = 7 * 86400
# What one account may open and ask (#132): every lobby load reads the open
# tables it may join, so they are capped per host, and so are the invites
# that put a table on someone else's Play tab. The owner is not capped.
MAX_OPEN_TABLES = 3  # open or starting, per host: a 4th is 409
TABLES_PER_HOUR = 20  # per host
MAX_INVITES_PER_TABLE = 12
INVITES_PER_HOUR = 30  # per host
# A lobby asks for the tables of the hosts it knows this many at a time.
_HOSTS_PER_QUERY = 200


# The table's rules as the engine plays them unless the host says otherwise
# (models.TableRules): the London mulligan with one free one (the common
# multiplayer table rule), the host choosing who goes first, the table's
# chat on — a pod is people talking — and Quick CPUs (docs/ai-opponents.md
# "CPU speed").
DEFAULT_RULES: dict = {"free_mulligans": 1, "starting_player": "host", "chat": True, "cpu_speed": "quick"}


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


@dataclass
class TableHub:
    """Live subscribers per table (websockets on the join page)."""

    _subs: dict[str, list[asyncio.Queue]] = field(default_factory=dict)

    def subscribe(self, table_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs.setdefault(table_id, []).append(q)
        return q

    def unsubscribe(self, table_id: str, q: asyncio.Queue) -> None:
        subs = self._subs.get(table_id, [])
        if q in subs:
            subs.remove(q)

    def publish(self, table_id: str, doc: dict) -> None:
        for q in self._subs.get(table_id, []):
            q.put_nowait(doc)


class TableStore:
    def __init__(self, store: DocumentStore | None = None, hub: TableHub | None = None):
        self.store = store or default_store()
        self.hub = hub or TableHub()

    # ---- lookup ----
    def get(self, table_id: str) -> dict | None:
        return self.store.get(COLLECTION, table_id)

    def by_code(self, code: str) -> dict | None:
        code = code.strip().upper()
        return next((t for t in self.store.list(COLLECTION, where={"code": code}) if t.get("status") != "done"), None)

    def open_for(self, person_id: str) -> list[dict]:
        """Tables this person sits at that haven't finished (lobby "your tables"):
        one read filtered to them (`people`, the seated accounts)."""
        return [
            t
            for t in self.store.list(COLLECTION, where={"status": OPEN_STATUSES, "people": person_id})
            if any(s.get("person") == person_id for s in t["seats"])
        ]

    def open_to(self, person_id: str, hosts: set[str] | list[str] = ()) -> list[dict]:
        """Open tables with a seat free that this person does not sit at yet
        and may join without the code (`routes.tables.my_tables`): the host
        invited them (`invited_ids`), or the host is one of `hosts` — the
        people the caller knows. Filtered reads only: never every open table
        on the box (#132)."""
        found: dict[str, dict] = {}
        for t in self.store.list(COLLECTION, where={"status": "open", "invited_ids": person_id}):
            found[t["table_id"]] = t
        known = sorted(set(hosts) - {person_id})
        for i in range(0, len(known), _HOSTS_PER_QUERY):
            for t in self.store.list(
                COLLECTION, where={"status": "open", "host": tuple(known[i : i + _HOSTS_PER_QUERY])}
            ):
                found[t["table_id"]] = t
        return sorted(
            (
                t
                for t in found.values()
                if len(t["seats"]) < t["size"] and not any(s.get("person") == person_id for s in t["seats"])
            ),
            key=lambda t: t.get("created") or 0,
        )

    def open_hosted_by(self, host: str) -> int:
        """How many tables this account hosts that are open or starting."""
        return len(self.store.list(COLLECTION, where={"status": ("open", "starting"), "host": host}))

    # ---- mutations (each persists + fans out) ----
    def _save(self, t: dict) -> dict:
        t["updated"] = time.time()
        # Who sits and who is asked, as plain ids the lobby's reads filter by.
        t["people"] = [s["person"] for s in t["seats"] if s.get("person")]
        t["invited_ids"] = [i["person"] for i in t.get("invited") or []]
        self.store.put(COLLECTION, t["table_id"], t)
        self.hub.publish(t["table_id"], public_view(t))
        return t

    def by_game(self, game_id: str) -> dict | None:
        """The table a game was started from, while it is still playing."""
        return next(
            (t for t in self.store.list(COLLECTION, where={"game_id": game_id}) if t.get("status") != "done"), None
        )

    def create(self, host: str, host_name: str, seats: int = 2, visibility: str = "private") -> dict:
        seats = max(2, min(MAX_SEATS, int(seats)))
        code = new_code()
        while self.by_code(code):
            code = new_code()
        t = {
            "table_id": secrets.token_hex(6),
            "code": code,
            "host": host,
            "created": time.time(),
            "status": "open",  # open | starting | playing | done
            # private (default): the code seats invited players but admits no
            # watchers, and the game it starts is private too. Public: anyone
            # signed in may watch (docs/multiplayer-pods.md "Visibility").
            "visibility": visibility if visibility in ("public", "private") else "private",
            "size": seats,
            "rules": dict(DEFAULT_RULES),
            "seats": [
                {
                    "seat": "P1",
                    "kind": "human",
                    "person": host,
                    "name": host_name or "Host",
                    "deck": None,
                    "ready": False,
                }
            ],
            "game_id": None,
        }
        return self._save(t)

    def join(self, t: dict, person: str, name: str) -> dict:
        if any(s.get("person") == person for s in t["seats"]):
            return t
        assert t["status"] == "open", "the game already started"
        assert len(t["seats"]) < t["size"], "table is full"
        n = len(t["seats"]) + 1
        t["seats"].append(
            {
                "seat": f"P{n}",
                "kind": "human",
                "person": person,
                "name": name or f"Player {n}",
                "deck": None,
                "ready": False,
            }
        )
        return self._save(t)

    def invite(self, t: dict, host: str, person: str, name: str) -> dict:
        """The host invites an account: the table shows on that person's Play
        tab, joinable without the code. Idempotent; a seated person is not
        invited again."""
        assert t["host"] == host, "only the host invites"
        assert t["status"] == "open", "the game already started"
        invited = t.setdefault("invited", [])
        if self._seat_of(t, person) is None and not is_invited(t, person):
            assert len(invited) < MAX_INVITES_PER_TABLE, f"a table asks at most {MAX_INVITES_PER_TABLE} people"
            invited.append({"person": person, "name": name})
        return self._save(t)

    def uninvite(self, t: dict, host: str, person: str) -> dict:
        assert t["host"] == host, "only the host invites"
        t["invited"] = [i for i in t.get("invited") or [] if i["person"] != person]
        return self._save(t)

    def leave(self, t: dict, person: str) -> dict:
        assert t["status"] == "open", "the game already started"
        t["seats"] = [s for s in t["seats"] if s.get("person") != person]
        if not any(s["kind"] == "human" for s in t["seats"]):
            t["status"] = "done"
        elif t["host"] == person:
            t["host"] = next(s["person"] for s in t["seats"] if s["kind"] == "human")
        self._renumber(t)
        return self._save(t)

    def set_deck(self, t: dict, person: str, deck: dict | None, name: str | None = None) -> dict:
        seat = self._seat_of(t, person)
        assert seat is not None, "you are not at this table"
        seat["deck"] = deck
        seat["ready"] = False
        if name:
            seat["name"] = name[:24]
        return self._save(t)

    def set_ready(self, t: dict, person: str, ready: bool) -> dict:
        seat = self._seat_of(t, person)
        assert seat is not None, "you are not at this table"
        seat["ready"] = bool(ready)
        return self._save(t)

    def add_ai(self, t: dict, host: str, cpu: bool, deck: dict | None) -> dict:
        assert t["host"] == host, "only the host adds AI seats"
        assert t["status"] == "open", "the game already started"
        assert len(t["seats"]) < t["size"], "table is full"
        n = len(t["seats"]) + 1
        t["seats"].append(
            {
                "seat": f"P{n}",
                "kind": "cpu" if cpu else "ai",
                "person": None,
                "name": "XMage AI" if cpu else "LLM pilot",
                "deck": deck,
                "ready": True,
            }
        )
        return self._save(t)

    def remove_seat(self, t: dict, host: str, seat_id: str) -> dict:
        assert t["host"] == host, "only the host removes seats"
        t["seats"] = [s for s in t["seats"] if not (s["seat"] == seat_id and s["kind"] != "human")]
        self._renumber(t)
        return self._save(t)

    def resize(self, t: dict, host: str, size: int) -> dict:
        assert t["host"] == host, "only the host resizes"
        t["size"] = max(max(2, len(t["seats"])), min(MAX_SEATS, int(size)))
        return self._save(t)

    def set_rules(self, t: dict, host: str, rules: dict) -> dict:
        """The table's rules (models.TableRules, validated by the route); the host
        sets them while the table is open — they ride on the game at start."""
        assert t["host"] == host, "only the host sets the rules"
        assert t["status"] == "open", "the game has started"
        t["rules"] = {**DEFAULT_RULES, **{k: rules[k] for k in DEFAULT_RULES if k in rules}}
        return self._save(t)

    def set_visibility(self, t: dict, host: str | None, visibility: str) -> dict:
        """Public or private; the host decides, before or during the game
        (None = the server itself, following a change made on the game)."""
        assert host is None or t["host"] == host, "only the host changes who can watch"
        assert visibility in ("public", "private"), "visibility is public or private"
        assert t["status"] != "done", "the table is closed"
        t["visibility"] = visibility
        return self._save(t)

    @staticmethod
    def can_start(t: dict) -> str | None:
        """None when startable, else the reason."""
        humans = [s for s in t["seats"] if s["kind"] == "human"]
        if t["status"] != "open":
            return "already started"
        if len(t["seats"]) < 2:
            return "need at least two seats"
        if not all(s["ready"] for s in humans):
            return "everyone must be ready"
        return None

    def mark_starting(self, t: dict) -> dict:
        t["status"] = "starting"
        return self._save(t)

    def mark_playing(self, t: dict, game_id: str) -> dict:
        t["status"] = "playing"
        t["game_id"] = game_id
        return self._save(t)

    def mark_done(self, t: dict) -> dict:
        t["status"] = "done"
        return self._save(t)

    def finish_game(self, game_id: str) -> dict | None:
        """The game a table started is over: close the table so it leaves
        everyone's lobby and its code stops answering. A paused game keeps
        its table (Rejoin / Resume live in History either way)."""
        t = next(iter(self.store.list(COLLECTION, where={"game_id": game_id})), None)
        if t is None or t.get("status") == "done":
            return None
        return self.mark_done(t)

    def sweep_idle(self, idle_s: float = TABLE_IDLE_S, now: float | None = None) -> int:
        """Close open tables nobody has touched for `idle_s` (a host who made
        one and walked away); returns how many. Playing tables are the game's
        business (finish_game)."""
        cutoff = (now if now is not None else time.time()) - idle_s
        n = 0
        for t in self.store.list(COLLECTION, where={"status": ("open", "starting")}):
            if float(t.get("updated") or t.get("created") or 0) < cutoff:
                self.mark_done(t)
                n += 1
        return n

    def prune_done(self, keep_s: float = TABLE_KEEP_DONE_S, now: float | None = None) -> int:
        """Delete tables closed more than `keep_s` ago (the daily sweep); nothing reads them."""
        cutoff = (now if now is not None else time.time()) - keep_s
        n = 0
        for t in self.store.list(COLLECTION, where={"status": "done"}):
            if float(t.get("updated") or t.get("created") or 0) < cutoff:
                n += self.store.delete(COLLECTION, t["table_id"])
        return n

    def backfill_ids(self) -> int:
        """Open tables saved before `people`/`invited_ids` existed get them
        (once, at boot): the lobby's reads filter by them."""
        n = 0
        for t in self.store.list(COLLECTION, where={"status": OPEN_STATUSES}):
            if "people" not in t or "invited_ids" not in t:
                self.store.put(
                    COLLECTION,
                    t["table_id"],
                    {
                        **t,
                        "people": [s["person"] for s in t["seats"] if s.get("person")],
                        "invited_ids": [i["person"] for i in t.get("invited") or []],
                    },
                )
                n += 1
        return n

    def reopen(self, t: dict) -> dict:
        """A start that failed: back to open so people can retry."""
        t["status"] = "open"
        t["game_id"] = None
        return self._save(t)

    # ---- helpers ----
    @staticmethod
    def _seat_of(t: dict, person: str) -> dict | None:
        return next((s for s in t["seats"] if s.get("person") == person), None)

    @staticmethod
    def _renumber(t: dict) -> None:
        for i, s in enumerate(t["seats"], start=1):
            s["seat"] = f"P{i}"


def is_invited(t: dict, person: str) -> bool:
    return any(i["person"] == person for i in t.get("invited") or [])


def open_view(t: dict, person: str) -> dict:
    """An open table as the lobby lists it to someone who may join it without
    typing the code: who hosts, who sits, how many seats, and whether the
    host asked for them by name."""
    host = next((s["name"] for s in t["seats"] if s.get("person") == t["host"]), "Host")
    return {
        "code": t["code"],
        "host_name": host,
        "seats": [s["name"] for s in t["seats"]],
        "size": t["size"],
        "invited": is_invited(t, person),
    }


def public_view(t: dict, person: str | None = None) -> dict:
    """What the join page sees: no deck contents, and only your own deck choice."""
    seats = []
    for s in t["seats"]:
        mine = person is not None and s.get("person") == person
        deck = s.get("deck")
        seats.append(
            {
                "seat": s["seat"],
                "kind": s["kind"],
                "name": s["name"],
                "ready": s["ready"],
                "is_host": s.get("person") == t["host"] and s["kind"] == "human",
                "you": mine,
                "deck_label": (deck or {}).get("label") if deck else None,
                "deck": deck if (mine or s["kind"] != "human") else None,
            }
        )
    return {
        "table_id": t["table_id"],
        "code": t["code"],
        "status": t["status"],
        "visibility": t.get("visibility") or "private",
        "size": t["size"],
        "rules": {**DEFAULT_RULES, **(t.get("rules") or {})},
        "seats": seats,
        "game_id": t.get("game_id"),
        "you_are_host": person is not None and t["host"] == person,
        # Who the host invited and who has not sat down yet — the host's own
        # list; nobody else at the table learns who else was asked.
        "invited": [
            {"user_id": i["person"], "name": i["name"]}
            for i in (t.get("invited") or [])
            if person is not None
            and t["host"] == person
            and not any(s.get("person") == i["person"] for s in t["seats"])
        ],
        "can_start": TableStore.can_start(t),
    }
