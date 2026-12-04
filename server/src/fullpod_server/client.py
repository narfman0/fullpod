"""Drive a Full Pod game without a browser.

Importable (`FullPod`) and a tiny CLI (`python -m fullpod_server.client`):
sign in, create a game or host a table, connect the game websocket, answer
every decision for my seat with a pluggable policy, stop at turn N or at
game end, and hand back the event stream. Speaks exactly what the browser
speaks — the HTTP API and `/ws/games/{id}` (`docs/api.md`); there is no
second set of play endpoints.

    async with FullPod("http://127.0.0.1:8484", cookie=local_owner_cookie()) as fp:
        game_id = await fp.create_game({"opponents": [{"cpu": True}]})
        events = await fp.play(game_id, PASS, until_turn=3)
        assert not [e for e in events if e["type"] == "error"]

`make smoke` runs the same against a live engine (`smoke()` below).

Sign-in: `token=` (a personal access token, `POST /api/auth/tokens` or the
account sheet — the way for scripts and CI against a remote box), `cookie=`
(a session cookie you already have), `email=` with the `open_signin` flag on (`POST /api/auth/request` sets the cookie;
with the flag off it fails before asking for a magic link), or
`local_owner_cookie()` on the box that runs the server (mints the owner's
cookie from `$FULLPOD_HOME/secret` — the dev / smoke path). `status` reads a
public route and needs none of it.
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import contextlib
import json
import os
import random
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from fullpod_server.history import TURN_RE

# A policy answers one decision: (request data, events so far) -> option id.
# `request` is the `decision.requested` event's data: message, options
# [{id, label, detail?, ref?}], kind, ... (web/src/types.ts DecisionRequest).
Policy = Callable[[dict, list[dict]], str]


def PASS(req: dict, _events: list[dict]) -> str:
    """The do-nothing answer: "no" (pass / decline / keep the hand / no
    blocks) when offered, else the first option. What the server itself
    answers for a dropped seat."""
    ids = [o["id"] for o in req["options"]]
    return "no" if "no" in ids else ids[0]


def FIRST(req: dict, _events: list[dict]) -> str:
    return req["options"][0]["id"]


def PLAY_LANDS(req: dict, events: list[dict]) -> str:
    """Play a land when a priority window offers one, otherwise PASS — enough
    to see the engine accept an action every turn (what `make smoke` uses)."""
    if req.get("kind") == "priority":
        for o in req["options"]:
            if (o.get("ref") or {}).get("kind") == "land":
                return o["id"]
    if req.get("kind") == "choice":
        # A land with another way to use it (cycling, an adventure) asks how:
        # play it. Cancel would offer the land again, forever.
        for o in req["options"]:
            if str(o.get("label") or "").startswith("Play "):
                return o["id"]
    return PASS(req, events)


def random_legal(seed: int | None = None) -> Policy:
    """Any legal option, uniformly (never undo). Reproducible with a seed."""
    rng = random.Random(seed)

    def policy(req: dict, _events: list[dict]) -> str:
        return rng.choice([o["id"] for o in req["options"] if not o["id"].startswith("__undo__")])

    return policy


def scripted(choices: list[str], then: Policy = PASS) -> Policy:
    """Answer with the listed option ids in order (an id not offered falls
    through to `then`), then `then` for the rest."""
    queue = list(choices)

    def policy(req: dict, events: list[dict]) -> str:
        ids = {o["id"] for o in req["options"]}
        while queue:
            c = queue.pop(0)
            if c in ids:
                return c
        return then(req, events)

    return policy


def turn_of(events: list[dict]) -> int:
    """The highest turn number announced so far."""
    turn = 0
    for e in events:
        if e["type"] == "engine.message":
            m = TURN_RE.match(str(e["data"].get("text", "")))
            if m:
                turn = max(turn, int(m.group(1)))
    return turn


def local_owner_cookie() -> str:
    """The owner's session cookie, minted on the box that runs the server
    (needs `FULLPOD_OWNER_EMAIL` and the same `$FULLPOD_HOME`/`FULLPOD_SECRET`)."""
    from fullpod_server.auth import UserStore, make_cookie

    return make_cookie(UserStore().ensure_owner()["user_id"])


class FullPodError(RuntimeError):
    pass


OPEN_SIGNIN_OFF = (
    "open sign-in is off on this server, so --email cannot sign in: use a personal access token "
    "(--token, or FULLPOD_TOKEN in the environment; the account sheet or POST /api/auth/tokens mints one)"
)


@dataclass
class PlayResult:
    game_id: str
    events: list[dict]
    my_seat: str | None
    decisions: int = 0
    finished: bool = False
    stopped_at_turn: int = 0
    seconds: float = 0.0
    first_decision_s: float | None = None

    @property
    def errors(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "error"]


@dataclass
class FullPod:
    base_url: str
    cookie: str | None = None
    email: str | None = None
    token: str | None = None
    timeout: float = 30.0
    _http: httpx.AsyncClient = field(init=False)

    def __post_init__(self) -> None:
        from fullpod_server.auth import SESSION_COOKIE

        self.base_url = self.base_url.rstrip("/")
        cookies = {SESSION_COOKIE: self.cookie} if self.cookie else {}
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self._http = httpx.AsyncClient(base_url=self.base_url, cookies=cookies, headers=headers, timeout=self.timeout)

    async def __aenter__(self) -> FullPod:
        if self.cookie is None and self.token is None and self.email:
            await self.sign_in(self.email)
        return self

    async def __aexit__(self, *exc) -> None:
        await self._http.aclose()

    # ---- HTTP ----

    async def _json(self, method: str, path: str, **kw) -> dict:
        r = await self._http.request(method, path, **kw)
        if r.status_code >= 400:
            raise FullPodError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError as exc:
            # A 200 that isn't JSON is a proxy or maintenance page, not an
            # answer from the app — one error type, so callers that map
            # FullPodError to an exit code (status_cmd) keep their contract.
            raise FullPodError(f"{method} {path} -> {r.status_code}, not JSON: {r.text[:120]}") from exc

    async def sign_in(self, email: str) -> str:
        """Open sign-in (the `open_signin` flag): the response sets the session
        cookie. With the flag off the same POST mails / couriers the address a
        magic link instead, so the public `/api/status` is read first and an
        `email=` against such a box asks for nothing: a scheduled agent left on
        `--email` would otherwise send the owner a link every run."""
        features = (await self.status()).get("features") or {}
        if not features.get("open_signin"):
            raise FullPodError(OPEN_SIGNIN_OFF)
        body = await self._json("POST", "/api/auth/request", json={"email": email})
        if not body.get("signed_in"):
            raise FullPodError(OPEN_SIGNIN_OFF + " (a magic link was requested: the flag went off mid-call)")
        from fullpod_server.auth import SESSION_COOKIE

        self.cookie = self._http.cookies.get(SESSION_COOKIE)
        return self.cookie or ""

    async def status(self) -> dict:
        return await self._json("GET", "/api/status")

    async def me(self) -> dict:
        return await self._json("GET", "/api/me")

    async def wait_engine(self, timeout: float = 300.0) -> dict:
        """Until `/api/status` says the engine is ready (or off, for engine-less servers)."""
        deadline = time.monotonic() + timeout
        while True:
            s = await self.status()
            if s["engine"] in ("ready", "off"):
                return s
            if s["engine"] == "down":
                raise FullPodError("engine is down")
            if time.monotonic() > deadline:
                raise FullPodError(f"engine still {s['engine']} after {timeout:.0f}s")
            await asyncio.sleep(2.0)

    async def create_game(self, config: dict | None = None) -> str:
        """`POST /api/games` (docs/api.md: seat + opponents); returns the game id."""
        return (await self._json("POST", "/api/games", json=config or {}))["game_id"]

    async def game(self, game_id: str) -> dict:
        return await self._json("GET", f"/api/games/{game_id}")

    async def events(self, game_id: str, since: int = 0) -> list[dict]:
        return (await self._json("GET", f"/api/games/{game_id}/events", params={"since": since}))["events"]

    async def leave(self, game_id: str) -> None:
        await self._json("DELETE", f"/api/games/{game_id}")

    # decks (the shelf; docs/decks.md)
    async def decks(self) -> list[dict]:
        return (await self._json("GET", "/api/decks"))["decks"]

    async def deck(self, deck_id: str) -> dict:
        return await self._json("GET", f"/api/decks/{deck_id}")

    async def import_deck(self, paste: str, *, name: str | None = None, deck_id: str | None = None) -> dict:
        """`POST /api/decks {paste}` — a list imported, or re-imported over
        `deck_id`. The same route the paste box calls, so the deck gets the
        canonicalize / printing-art / validate pass every import gets."""
        body: dict = {"paste": paste}
        if name is not None:
            body["name"] = name
        if deck_id is not None:
            body["deck_id"] = deck_id
        return await self._json("POST", "/api/decks", json=body)

    async def link_deck(self, deck_id: str, url: str = "") -> dict:
        """The Moxfield deck this list is maintained on; an empty `url` unlinks."""
        return await self._json("POST", f"/api/decks/{deck_id}/moxfield", json={"url": url})

    async def delete_deck(self, deck_id: str) -> bool:
        return bool((await self._json("DELETE", f"/api/decks/{deck_id}"))["deleted"])

    # reports (the queue; docs/app-health.md)
    async def reports(self, state: str = "new", limit: int = 50) -> list[dict]:
        return (await self._json("GET", "/api/reports", params={"state": state, "limit": limit}))["reports"]

    async def report(self, report_id: str) -> dict:
        return await self._json("GET", f"/api/reports/{report_id}")

    async def patch_report(
        self,
        report_id: str,
        *,
        state: str | None = None,
        labels: list[str] | None = None,
        external_ref: str | None = None,
    ) -> dict:
        body = {
            k: v for k, v in {"state": state, "labels": labels, "external_ref": external_ref}.items() if v is not None
        }
        return await self._json("PATCH", f"/api/reports/{report_id}", json=body)

    async def note_report(self, report_id: str, text: str) -> dict:
        return await self._json("POST", f"/api/reports/{report_id}/notes", json={"text": text})

    # notices (the owner's mail; docs/app-health.md "Being told")
    async def engine_log(self, lines: int = 200) -> dict:
        return await self._json("GET", "/api/admin/engine-log", params={"lines": lines})

    async def notice(self, subject: str, text: str) -> dict:
        return await self._json("POST", "/api/admin/notice", json={"subject": subject, "text": text})

    # credits (the balance; docs/credits.md)
    async def credit_accounts(self) -> list[dict]:
        return (await self._json("GET", "/api/admin/credits"))["accounts"]

    async def credit_account(self, user_id: str) -> dict:
        return await self._json("GET", f"/api/admin/credits/{user_id}")

    async def grant_credit(self, user_id: str, usd: float, reason: str, note: str = "") -> dict:
        return await self._json(
            "POST", f"/api/admin/credits/{user_id}", json={"usd": usd, "reason": reason, "note": note}
        )

    # tables (pods)
    async def host_table(self, name: str = "Host", seats: int = 2, visibility: str | None = None) -> dict:
        body: dict = {"name": name, "seats": seats}
        if visibility:
            body["visibility"] = visibility
        return await self._json("POST", "/api/tables", json=body)

    async def set_visibility(self, game_id: str, visibility: str) -> dict:
        return await self._json("POST", f"/api/games/{game_id}/visibility", json={"visibility": visibility})

    async def table(self, code: str) -> dict:
        return await self._json("GET", f"/api/tables/{code}")

    async def join_table(self, code: str, name: str = "") -> dict:
        return await self._json("POST", f"/api/tables/{code}/join", json={"name": name})

    async def add_ai(self, code: str, cpu: bool = True, deck: dict | None = None) -> dict:
        return await self._json("POST", f"/api/tables/{code}/ai", json={"cpu": cpu, "deck": deck})

    async def set_seat(self, code: str, deck: dict | None = None, name: str | None = None) -> dict:
        return await self._json("POST", f"/api/tables/{code}/seat", json={"deck": deck, "name": name})

    async def ready(self, code: str, ready: bool = True) -> dict:
        return await self._json("POST", f"/api/tables/{code}/ready", json={"ready": ready})

    async def watch_table(self, code: str) -> dict:
        """Watch a started table's game read-only (docs/multiplayer-pods.md
        "Spectators by code"): what the table page does for a late arrival."""
        return await self._json("POST", f"/api/tables/{code}/watch")

    async def start_table(self, code: str) -> str:
        return (await self._json("POST", f"/api/tables/{code}/start"))["game_id"]

    # ---- play ----

    async def play(
        self,
        game_id: str,
        policy: Policy = PASS,
        *,
        until_turn: int | None = None,
        timeout: float = 600.0,
        since: int = 0,
        on_event: Callable[[dict], None] | None = None,
    ) -> PlayResult:
        """Connect the websocket and answer every `decision.requested` for my
        seat with `policy` until the game finishes, `until_turn` is announced,
        or `timeout` passes. Reconnects with `?since=` on a dropped socket.
        Returns the events seen (from `since`)."""
        import websockets

        from fullpod_server.auth import SESSION_COOKIE

        ws_base = self.base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        headers = (
            {"Authorization": f"Bearer {self.token}"}
            if self.token
            else {"Cookie": f"{SESSION_COOKIE}={self.cookie}"}
            if self.cookie
            else {}
        )
        result = PlayResult(game_id=game_id, events=[], my_seat=None)
        t0 = time.monotonic()
        deadline = t0 + timeout
        next_seq = since
        answered: set[str] = set()
        while time.monotonic() < deadline:
            try:
                async with websockets.connect(
                    f"{ws_base}/ws/games/{game_id}?since={next_seq}", additional_headers=headers, max_size=None
                ) as ws:
                    while time.monotonic() < deadline:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=max(1.0, deadline - time.monotonic()))
                        except TimeoutError:
                            break
                        msg = json.loads(raw)
                        if msg["type"] == "seat":
                            result.my_seat = msg["seat"]
                            continue
                        if msg["type"] == "error":
                            result.events.append({"seq": -1, "ts": time.time(), "type": "client.error", "data": msg})
                            continue
                        if msg["type"] != "event":
                            continue
                        e = msg["event"]
                        next_seq = int(e["seq"]) + 1
                        result.events.append(e)
                        if on_event is not None:
                            on_event(e)
                        if e["type"] == "game.finished":
                            result.finished = True
                            result.stopped_at_turn = turn_of(result.events)
                            result.seconds = time.monotonic() - t0
                            return result
                        if e["type"] == "engine.message" and until_turn is not None:
                            m = TURN_RE.match(str(e["data"].get("text", "")))
                            if m and int(m.group(1)) >= until_turn:
                                result.stopped_at_turn = int(m.group(1))
                                result.seconds = time.monotonic() - t0
                                return result
                        if (
                            e["type"] == "decision.requested"
                            and e.get("seat") == result.my_seat
                            and e["data"]["request_id"] not in answered
                        ):
                            rid = e["data"]["request_id"]
                            answered.add(rid)
                            if result.first_decision_s is None:
                                result.first_decision_s = time.monotonic() - t0
                            choice = policy(e["data"], result.events)
                            await ws.send(json.dumps({"type": "decision", "request_id": rid, "choice": choice}))
                            result.decisions += 1
            except websockets.exceptions.InvalidStatus as exc:
                # Refused before the upgrade (unknown game / not signed in / not
                # my game): starlette answers the close code as an HTTP status.
                raise FullPodError(f"websocket refused: HTTP {exc.response.status_code}") from exc
            except websockets.exceptions.ConnectionClosed as exc:
                if exc.rcvd is not None and exc.rcvd.code >= 4000:
                    raise FullPodError(f"websocket refused: {exc.rcvd.code} {exc.rcvd.reason}") from exc
                await asyncio.sleep(1.0)  # dropped: resume from next_seq
            except (OSError, websockets.exceptions.WebSocketException):
                await asyncio.sleep(1.0)  # dropped: resume from next_seq
        result.stopped_at_turn = turn_of(result.events)
        result.seconds = time.monotonic() - t0
        raise FullPodError(f"game {game_id} still going after {timeout:.0f}s (turn {result.stopped_at_turn})")


# ---- smoke ----


async def smoke(
    base_url: str,
    cookie: str,
    *,
    turns: int = 3,
    timeout: float = 240.0,
    table: bool = False,
    token: str | None = None,
    private: bool = False,
) -> PlayResult:
    """End to end against a live engine: a CPU game (or a hosted table with a
    CPU seat) reaches turn `turns` with no `error` events. Raises on failure.
    `private` keeps the game out of everyone else's sight (what CI runs)."""
    async with FullPod(base_url, cookie=cookie or None, token=token) as fp:
        me = await fp.me()
        s = await fp.wait_engine(timeout)
        print(f"engine {s['engine']}; signed in as {me.get('email') or me['user_id']}", file=sys.stderr)
        t0 = time.monotonic()
        visibility = "private" if private else None
        if table:
            t = await fp.host_table("Smoke", 2, visibility=visibility)
            await fp.add_ai(t["code"], cpu=True)
            await fp.ready(t["code"], True)
            game_id = await fp.start_table(t["code"])
        else:
            config: dict = {"opponents": [{"cpu": True}]}
            if visibility:
                config["visibility"] = visibility
            game_id = await fp.create_game(config)
        print(f"game {game_id} created in {time.monotonic() - t0:.1f}s", file=sys.stderr)
        try:
            r = await fp.play(game_id, PLAY_LANDS, until_turn=turns, timeout=timeout)
        finally:
            with contextlib.suppress(Exception):
                await fp.leave(game_id)
        info = await fp.game(game_id)
        print(
            f"turn {r.stopped_at_turn} after {r.seconds:.1f}s; first decision at {r.first_decision_s and round(r.first_decision_s, 1)}s; "
            f"{r.decisions} decisions; {len(r.events)} events; status {info['status']}",
            file=sys.stderr,
        )
        if r.errors:
            raise FullPodError("error events: " + "; ".join(str(e["data"].get("message")) for e in r.errors))
        if not r.finished and r.stopped_at_turn < turns:
            raise FullPodError(f"stopped at turn {r.stopped_at_turn} < {turns}")
        return r


async def pod(
    base_url: str,
    host_token: str,
    guest_tokens: list[str],
    *,
    turns: int = 3,
    timeout: float = 300.0,
    cpu_seats: int = 0,
    host_cookie: str | None = None,
    private: bool = False,
) -> list[PlayResult]:
    """End to end multiplayer (docs/multiplayer-pods.md): one account hosts a
    table, the others join by its code, everyone picks a random precon and
    readies up, the host starts, and every seat plays its own websocket to
    turn `turns` with no `error` events. Raises on any seat failing."""
    guests = [FullPod(base_url, token=t) for t in guest_tokens]
    async with FullPod(base_url, token=host_token, cookie=host_cookie) as host:
        for g in guests:
            await g.__aenter__()
        try:
            names = [(await host.me()).get("name") or "Host"] + [
                (await g.me()).get("name") or f"Guest {i}" for i, g in enumerate(guests, 2)
            ]
            s = await host.wait_engine(timeout)
            print(f"engine {s['engine']}; pod of {1 + len(guests)} humans + {cpu_seats} CPU", file=sys.stderr)
            t = await host.host_table(names[0], 1 + len(guests) + cpu_seats, visibility="private" if private else None)
            code = t["code"]
            for g, name in zip(guests, names[1:], strict=True):
                v = await g.join_table(code, name)
                assert any(seat.get("you") for seat in v["seats"]), f"{name} did not get a seat: {v}"
            for _ in range(cpu_seats):
                await host.add_ai(code, cpu=True)
            for p in (host, *guests):
                await p.set_seat(code, {"kind": "random"})
                await p.ready(code, True)
            t0 = time.monotonic()
            game_id = await host.start_table(code)
            print(f"table {code} → game {game_id} started in {time.monotonic() - t0:.1f}s", file=sys.stderr)
            try:
                results = await asyncio.gather(
                    *(p.play(game_id, PLAY_LANDS, until_turn=turns, timeout=timeout) for p in (host, *guests))
                )
            finally:
                with contextlib.suppress(Exception):
                    await host.leave(game_id)
            for name, r in zip(names, results, strict=True):
                print(
                    f"{name} ({r.my_seat}): turn {r.stopped_at_turn} after {r.seconds:.1f}s; {r.decisions} decisions; "
                    f"{len(r.events)} events; {len(r.errors)} errors",
                    file=sys.stderr,
                )
            bad = [
                (n, r)
                for n, r in zip(names, results, strict=True)
                if r.errors or (not r.finished and r.stopped_at_turn < turns)
            ]
            if bad:
                raise FullPodError(
                    "; ".join(
                        f"{n}: "
                        + (
                            "; ".join(str(e["data"].get("message")) for e in r.errors)
                            or f"stopped at turn {r.stopped_at_turn}"
                        )
                        for n, r in bad
                    )
                )
            seats = {r.my_seat for r in results}
            assert len(seats) == len(results), f"seats not distinct: {seats}"
            return results
        finally:
            for g in guests:
                await g.__aexit__(None, None, None)


# ---- reports: the queue as a CLI (docs/app-health.md "Working it") ----

REPORT_STATES = ("new", "in_progress", "closed")
# An owner notice carries its own subject line so the owner's inbox sorts it
# without reading the body; the body is the caller's, read from stdin when long.
NOTICE_SUBJECT = "Full Pod: {subject}"
NOTICE_LINE = "{host}: notice to {to} via {sender} — {subject}"
TAKE_NOTE = "Taking this as: {title}. ({url})"
DONE_NOTE = "Done on main in {sha}: {what}. Reaches {host} with the next deploy."
DONE_LABEL = "fixed-on-main"


def issue_ref(issue: str) -> tuple[str, str]:
    """A backlog issue's title and URL (AGENTS.md "Open work"), read from `gh`
    so the caller composes no part of the note. `issue` is a number or a URL."""
    out = subprocess.run(["gh", "issue", "view", str(issue), "--json", "title,url"], capture_output=True, text=True)
    if out.returncode != 0:
        raise FullPodError(f"gh issue view {issue}: {out.stderr.strip() or out.returncode}")
    rec = json.loads(out.stdout)
    return rec["title"], rec["url"]


def take_note(issue: str) -> str:
    title, url = issue_ref(issue)
    return TAKE_NOTE.format(title=title, url=url)


def host_of(base_url: str) -> str:
    """`https://fullpod-dev.fly.dev/` -> `fullpod-dev.fly.dev`: what a person
    calls the box, in the one place both the notes and `status` read it."""
    return base_url.split("//", 1)[-1].split("/", 1)[0]


def done_note(sha: str, what: str, base_url: str) -> str:
    return DONE_NOTE.format(sha=sha, what=what.rstrip("."), host=host_of(base_url))


def deployed(status: dict, external_ref: str, repo: str | os.PathLike[str] | None = None) -> bool:
    """Is the fix the report points at (`reports done --sha`) on this box? The
    box reports the promotion's HEAD (the changelog commit), so the fix is
    almost always an *ancestor* of it, which only git can say: ask the
    checkout this runs from (the cwd), fetching once when it has not seen
    the box's commit. The prefix match alone covers a box running the fix
    commit itself."""
    sha = str((status.get("version") or {}).get("sha") or "")
    if not external_ref or not sha:
        return False
    return sha.startswith(external_ref) or _is_ancestor(external_ref, sha, repo)


def _is_ancestor(ref: str, sha: str, repo: str | os.PathLike[str] | None) -> bool:
    def git(*args: str) -> int:
        try:
            return subprocess.run(["git", "-C", str(repo or "."), *args], capture_output=True).returncode
        except OSError:  # no git here
            return 2

    rc = git("merge-base", "--is-ancestor", ref, sha)
    if rc not in (0, 1):  # neither yes nor no: a commit is unknown here — fetch once and ask again
        git("fetch", "-q", "origin")
        rc = git("merge-base", "--is-ancestor", ref, sha)
    return rc == 0


def first_line(text: str | None, width: int = 100) -> str:
    text = (text or "").strip()
    return text.splitlines()[0][:width] if text else ""


def report_row(r: dict) -> str:
    """One queue row: who, what they said, and the latest note's first line
    when there is one — where a `Triaged …` marker shows that a report was
    already read (docs/app-health.md "Being told")."""
    note = first_line(r.get("note"))
    row = f"{r['id']}  {r['state']:11s} {r.get('category') or '-':8s} {r.get('reporter') or '-':12s} {json.dumps(note)}"
    latest = first_line((r.get("latest_note") or {}).get("text"))
    return f"{row}  — {latest}" if latest else row


async def reports_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    if args.verb == "list":
        rows = await fp.reports(args.state)
        for r in rows:
            print(json.dumps(r, separators=(",", ":")) if args.json else report_row(r))
        return 0
    if args.verb == "show":
        rec = await fp.report(args.id)
        text = json.dumps(rec, indent=1)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print(args.out)
        else:
            print(text)
        return 0
    rec = await fp.report(args.id)
    labels = set(rec.get("labels") or [])
    if args.verb == "take":
        labels |= {rec.get("category") or "", *args.label} - {""}
        await fp.note_report(args.id, take_note(args.issue))
        out = await fp.patch_report(args.id, state="in_progress", labels=sorted(labels))
    elif args.verb == "done":
        await fp.note_report(args.id, done_note(args.sha, args.what, fp.base_url))
        out = await fp.patch_report(args.id, external_ref=args.sha, labels=sorted(labels | {DONE_LABEL}))
    elif args.verb == "close":
        ref = rec.get("external_ref") or ""
        if ref and not args.verified and not deployed(await fp.status(), ref):
            raise FullPodError(
                f"refusing to close {args.id}: its fix ({ref}) is not on {fp.base_url} — wait for the deploy, "
                "or --verified if the reporter confirmed"
            )
        if not ref and not args.what:
            raise FullPodError(f"refusing to close {args.id}: nothing was done, so say why (--what)")
        if args.what:
            await fp.note_report(args.id, args.what)
        out = await fp.patch_report(args.id, state="closed")
    else:
        out = await fp.note_report(args.id, args.text)
    latest = out.get("latest_note") or {}
    print(f"{out['id']}  {out['state']}  {latest.get('text', '')}")
    return 0


# ---- notify: the owner's own mail (docs/app-health.md "Being told") ----


async def notify_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    """One notice, one line of output. A scheduled agent's only way to reach the
    owner: it opens its pull requests as the owner, and GitHub notifies nobody of
    their own action."""
    text = sys.stdin.read() if args.text == "-" else args.text
    subject = " ".join(args.subject.split())
    if not subject or not text.strip():
        raise FullPodError("a notice needs a subject and a body")
    out = await fp.notice(NOTICE_SUBJECT.format(subject=subject), text.strip())
    print(NOTICE_LINE.format(host=host_of(fp.base_url), to=out["to"], sender=out["sender"], subject=subject))
    return 0


# ---- status: what is live on a box (docs/deploy-fly.md §10) ----

# Subcommands that read a public route and so never mint a sign-in.
# ---- engine-log: the box's JVM log, without `fly ssh` (docs/app-health.md) ----

ENGINE_LOG_HEAD = "# {host}: {path}, {size} bytes, modified {mtime}; last {n} line(s){cut}"
ENGINE_LOG_NONE = "# {host}: no engine log at {path}"


async def engine_log_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    """A header line, then the log's last lines as they are. Exit 1 when the
    box has no log yet (the engine never started there)."""
    out = await fp.engine_log(args.lines)
    host = host_of(fp.base_url)
    if not out["exists"]:
        print(ENGINE_LOG_NONE.format(host=host, path=out["path"]))
        return 1
    mtime = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(out["mtime"] or 0))
    cut = " (more above)" if out["cut"] else ""
    print(
        ENGINE_LOG_HEAD.format(host=host, path=out["path"], size=out["size"], mtime=mtime, n=len(out["lines"]), cut=cut)
    )
    for line in out["lines"]:
        print(line)
    return 0


PUBLIC_CMDS = ("status",)
STATUS_LINE = "{host}: engine {engine}, {games} game(s) running, build {sha}, engine pin {pin}, card data {cards}"
QUIET_LINE = "{host}: quiet after {waited:.0f}s — no games running"
BUSY_LINE = "{host}: still {games} game(s) running after {waited:.0f}s"
# `--wait-quiet --pin-move`: only the games an engine pin move would end count.
QUIET_PIN_LINE = (
    "{host}: quiet enough to move the engine pin after {waited:.0f}s — every running game replays across it"
)
BUSY_PIN_LINE = "{host}: still {games} game(s) after {waited:.0f}s that a new engine pin would end"
NO_ANSWER = "{host}: no answer from /api/status ({why})"
# Over this many days the card data is a stale snapshot, not a date (the same
# reading as the Health panel's heading; docs/derived-data.md "Staleness").
STALE_CARD_DATA_DAYS = 30
QUIET_POLL_S = 30.0


def card_data_age(data: dict, now: float | None = None) -> str:
    """The card index's Scryfall snapshot date, flagged once it is over 30 days
    old: the data image is published by a workflow that never touches a deploy,
    so a quietly failed week shows here and nowhere else."""
    cards = (data or {}).get("cards") or {}
    date = str(cards.get("source_modified") or cards.get("built_at") or "")[:10]
    if not date:
        return "no manifest"
    try:
        stamped = calendar.timegm(time.strptime(date, "%Y-%m-%d"))
    except ValueError:
        return date
    days = int(((now if now is not None else time.time()) - stamped) // 86400)
    return f"{date} (stale: {days} days old)" if days > STALE_CARD_DATA_DAYS else date


def status_view(base_url: str, status: dict) -> dict:
    """The fixed shape this reader answers in — flat, so a caller asks for
    `engine_pin`, not for wherever `/api/status` keeps it today."""
    version = status.get("version") or {}
    return {
        "host": host_of(base_url),
        "engine": status.get("engine") or "?",
        "games_running": status.get("games_running") or 0,
        # Of those, the ones a promotion that moves the engine pin would end
        # (#21). A box from before it was counted says nothing, so every
        # running game counts — what moving the pin meant then.
        "games_pin_bound": status.get("games_pin_bound", status.get("games_running") or 0),
        # What the engine itself says it holds (docs/app-health.md "Orphans");
        # None when the box couldn't ask it. The line keeps to the app's count;
        # a script comparing the two reads this.
        "games_on_engine": status.get("games_on_engine"),
        "sha": version.get("sha") or "?",
        "engine_pin": version.get("engine_pin") or "?",
        "card_data": card_data_age(version.get("data") or {}),
        "features": sorted(k for k, v in (status.get("features") or {}).items() if v),
    }


def status_row(view: dict) -> str:
    """One box, one line; the flags trail it so the fixed part stays fixed."""
    line = STATUS_LINE.format(
        host=view["host"],
        engine=view["engine"],
        games=view["games_running"],
        sha=view["sha"][:12],
        pin=view["engine_pin"][:12],
        cards=view["card_data"],
    )
    return f"{line}, flags {','.join(view['features']) or '-'}"


def no_answer_why(exc: BaseException) -> str:
    """What went wrong, never blank: an `httpx` timeout's `str()` is empty, so
    the log says `ReadTimeout` rather than `()`."""
    return (str(exc) or type(exc).__name__)[:120]


async def status_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    """`status [--json] [--wait-quiet S]`. Exit 0 = read (and, with
    `--wait-quiet`, the box is quiet), 1 = games are still running at the
    deadline, 3 = the box did not answer — a caller decides what that means
    (a deploy goes ahead; `docs/deploy-fly.md` §10). With `--wait-quiet`
    every read is a poll, the first included: a poll that doesn't answer is a
    blip on a busy box, and only a deadline with no answer at all is exit 3."""
    host = host_of(fp.base_url)
    started = time.monotonic()
    deadline = started + (args.wait_quiet or 0.0)
    while True:
        try:
            view = status_view(fp.base_url, await fp.status())
            break
        except (httpx.HTTPError, FullPodError) as exc:
            if args.wait_quiet is None or time.monotonic() >= deadline:
                print(NO_ANSWER.format(host=host, why=no_answer_why(exc)), file=sys.stderr)
                return 3
        await asyncio.sleep(min(QUIET_POLL_S, max(0.0, deadline - time.monotonic())))
    print(json.dumps(view, separators=(",", ":")) if args.json else status_row(view))
    if args.wait_quiet is None:
        return 0
    # With --pin-move only the games a new engine pin would end hold it up;
    # the rest are parked and replayed across the pin (#21).
    counted = "games_pin_bound" if getattr(args, "pin_move", False) else "games_running"
    running = view[counted]
    while running and time.monotonic() < deadline:
        await asyncio.sleep(min(QUIET_POLL_S, max(0.0, deadline - time.monotonic())))
        with contextlib.suppress(httpx.HTTPError, FullPodError):
            running = status_view(fp.base_url, await fp.status())[counted]
    waited = time.monotonic() - started
    busy, quiet = (BUSY_PIN_LINE, QUIET_PIN_LINE) if counted == "games_pin_bound" else (BUSY_LINE, QUIET_LINE)
    if running:
        print(busy.format(host=view["host"], games=running, waited=waited), file=sys.stderr)
        return 1
    print(quiet.format(host=view["host"], waited=waited))
    return 0


# ---- decks: the shelf on a box ----

# Nothing here reads Moxfield (owner decision, 2026-09-29: no scrape, no fetch,
# no web request to them from either side — `docs/decks.md` "The Moxfield
# link"). A list gets onto a box as a list: export it wherever it is kept and
# `decks add` it, which is the ordinary import route with the file read here.
# `link` sets the URL a deck's page links out to, and reads it to nobody.
# A truncated field still leaves a gap before the next one (width 34, at most
# 32 characters of name), so a long name never runs into the commander.
DECK_ROW = "{id}  {name:<34.32s} {cmd:<22.20s} {cards:3d} cards {art:>7s} art  {plan:4s} {link}"
WARN_ROW = "    {warning}"
ADDED_LINE = "{id}  {name}: added from {source}, {cards} cards"
REPLACED_LINE = "{id}  {name}: list replaced from {source}, {cards} cards"
LINKED_LINE = "{id}  {name}: linked to {link}"
UNLINKED_LINE = "{id}  {name}: unlinked"
DELETED_LINE = "{id}  {name}: deleted"


def deck_row(view: dict) -> str:
    """One deck on a box, one line: what it is, how much of it carries a chosen
    printing (an import from a printing-less paste reads with default art),
    whether a gameplan is on it, and where the list is maintained."""
    lines = [*view["mainboard"], *view["commanders"]]
    art = sum(1 for c in lines if c.get("set_code"))
    public_id = (view.get("source") or {}).get("moxfield") or ""
    return DECK_ROW.format(
        id=view["deck_id"],
        name=view["name"],
        cmd=", ".join(c["name"] for c in view["commanders"]) or "(no commander)",
        cards=view["validation"]["card_count"],
        art=f"{art}/{len(lines)}",
        plan="plan" if view.get("gameplan") else "-",
        link=public_id or "-",
    )


def print_deck(view: dict, *, as_json: bool) -> None:
    """A deck's row, then the validation warnings under it — a list that won't
    load is the thing an operator most needs to see next to the row."""
    if as_json:
        print(json.dumps(view, separators=(",", ":")))
        return
    print(deck_row(view))
    for warning in view["validation"]["warnings"]:
        print(WARN_ROW.format(warning=warning))


async def decks_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    if args.verb == "list":
        for row in await fp.decks():
            print_deck(await fp.deck(row["deck_id"]), as_json=args.json)
        return 0
    if args.verb == "add":
        # A decklist file, read on this side: the operator's way to put a list
        # on a box, and — with --deck-id — to bring one up to date after
        # re-exporting it from wherever it is maintained. The deck keeps the
        # name the box knows it by unless --name says otherwise; a Moxfield
        # title edit is not a reason to rename it here.
        path = Path(args.file)
        try:
            paste = path.read_text()
        except OSError as exc:
            raise SystemExit(f"can't read {args.file}: {exc}") from exc
        if not paste.strip():
            raise SystemExit(f"{args.file} is empty")
        name = args.name
        if args.deck_id and not name:
            name = (await fp.deck(args.deck_id))["name"]
        view = await fp.import_deck(paste, name=name, deck_id=args.deck_id)
        template = REPLACED_LINE if args.deck_id else ADDED_LINE
        print(
            template.format(
                id=view["deck_id"], name=view["name"], source=path.name, cards=view["validation"]["card_count"]
            )
        )
        for warning in view["validation"]["warnings"]:
            print(WARN_ROW.format(warning=warning))
        return 0
    if args.verb == "link":
        view = await fp.link_deck(args.deck_id, args.url or "")
        template = LINKED_LINE if args.url else UNLINKED_LINE
        print(template.format(id=view["deck_id"], name=view["name"], link=(view.get("source") or {}).get("moxfield")))
        return 0
    view = await fp.deck(args.deck_id)  # rm: name the deck in the line, after it is gone
    await fp.delete_deck(args.deck_id)
    print(DELETED_LINE.format(id=view["deck_id"], name=view["name"]))
    return 0


# ---- credits: the balance as a CLI (docs/credits.md "Granting") ----

CREDIT_REASONS = ("grant", "purchase", "refund", "adjust")
GRANT_NOTE = "{user}: {reason} {sign}${usd:.2f} — balance ${balance:.2f}"


def account_row(a: dict) -> str:
    """One account, one line: id, name, plan, balance, charged this month."""
    return (
        f"{a['user_id']:14s} {(a['name'] or '-')[:18]:18s} {a['plan']:9s} "
        f"${a['balance_usd']:8.2f}  ${a['month_charged_usd']:7.2f}/mo"
    )


def entry_row(e: dict) -> str:
    """One ledger row: when, what for, how much, against what, by whom."""
    when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(e["ts"]))
    return f"{when}  {e['reason']:8s} {e['delta_usd']:+9.4f}  {e.get('ref') or '-':24s} {e.get('by') or '-'}"


def grant_note(account: dict, reason: str, usd: float) -> str:
    return GRANT_NOTE.format(
        user=account["user_id"],
        reason=reason,
        sign="+" if usd > 0 else "-",
        usd=abs(usd),
        balance=account["balance_usd"],
    )


async def credits_cmd(fp: FullPod, args: argparse.Namespace) -> int:
    if args.verb == "list":
        for a in await fp.credit_accounts():
            print(json.dumps(a, separators=(",", ":")) if args.json else account_row(a))
        return 0
    if args.verb == "show":
        view = await fp.credit_account(args.user)
        print(account_row(view["account"]))
        for e in view["entries"][: args.limit]:
            print("  " + entry_row(e))
        return 0
    view = await fp.grant_credit(args.user, args.usd, args.reason, args.note)
    print(grant_note(view["account"], args.reason, args.usd))
    return 0


@contextlib.asynccontextmanager
async def spawned_server(port: int | None = None):
    """A server subprocess on a free port for the length of the block (the
    engine boots in the background; `wait_engine` covers it). Its log goes
    to stderr so a failing smoke run shows why."""
    import os
    import socket

    if port is None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        "fullpod_server.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        env={**os.environ, "FULLPOD_LOG_FORMAT": os.environ.get("FULLPOD_LOG_FORMAT", "text")},
        stdout=sys.stderr,
        stderr=sys.stderr,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            for _ in range(120):
                if proc.returncode is not None:
                    raise FullPodError(f"server exited early ({proc.returncode})")
                with contextlib.suppress(httpx.HTTPError):
                    if (await http.get(f"{base}/healthz")).status_code < 500:
                        break
                await asyncio.sleep(0.5)
            else:
                raise FullPodError("server never answered /healthz")
        yield base
    finally:
        if proc.returncode is None:
            proc.terminate()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), 30)
            if proc.returncode is None:
                proc.kill()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fullpod-client", description=__doc__.split("\n\n")[0])
    p.add_argument("--base", default="http://127.0.0.1:8484", help="server URL")
    auth = p.add_mutually_exclusive_group()
    auth.add_argument("--token", help="a personal access token (fp_…), or set FULLPOD_TOKEN")
    auth.add_argument("--cookie", help="a session cookie value")
    auth.add_argument("--email", help="sign in with open_signin on (checked first: off, it asks for no link)")
    auth.add_argument("--local-owner", action="store_true", help="mint the owner cookie on this box (default)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sm = sub.add_parser("smoke", help="CPU game to turn N with no errors (make smoke)")
    sm.add_argument("--turns", type=int, default=3)
    sm.add_argument("--timeout", type=float, default=240)
    sm.add_argument("--table", action="store_true", help="host a table and seat a CPU instead of POST /api/games")
    sm.add_argument("--private", action="store_true", help="a private game: listed and watchable by nobody else (CI)")
    sm.add_argument("--spawn", action="store_true", help="start a server on a free port for the run (make smoke)")
    pd = sub.add_parser("pod", help="host a table, guests join by code, everyone plays to turn N (multiplayer smoke)")
    pd.add_argument(
        "--guest-token",
        action="append",
        default=[],
        help="a guest account's token (repeat for more seats); or FULLPOD_GUEST_TOKENS, comma-separated",
    )
    pd.add_argument("--cpu", type=int, default=0, help="CPU seats to add")
    pd.add_argument("--private", action="store_true", help="a private table: nobody but its players can watch (CI)")
    pd.add_argument("--turns", type=int, default=3)
    pd.add_argument("--timeout", type=float, default=300)
    pd.add_argument("--spawn", action="store_true", help="start a server on a free port for the run")
    pl = sub.add_parser("play", help="create a game (or join --game) and play it with a policy")
    pl.add_argument("--game", help="an existing game id to (re)join")
    pl.add_argument("--config", default='{"opponents":[{"cpu":true}]}', help="POST /api/games body (JSON)")
    pl.add_argument("--policy", choices=["pass", "lands", "first", "random"], default="lands")
    pl.add_argument("--seed", type=int)
    pl.add_argument("--turns", type=int, help="stop after this turn is announced")
    pl.add_argument("--timeout", type=float, default=600)
    pl.add_argument("--leave", action="store_true", help="abort the game afterwards")
    pl.add_argument("--events", help="write the events seen to this JSONL file")
    ev = sub.add_parser("events", help="print a game's events")
    ev.add_argument("game")
    ev.add_argument("--since", type=int, default=0)
    rp = sub.add_parser("reports", help="work the problem-report queue (docs/app-health.md)")
    rps = rp.add_subparsers(dest="verb", required=True)
    rl = rps.add_parser("list", help='the queue, oldest first: id  state  category  reporter  "note"')
    rl.add_argument("--state", choices=REPORT_STATES, default="new")
    rl.add_argument("--json", action="store_true", help="one JSON record per line instead")
    rs = rps.add_parser("show", help="one report's full capture as JSON")
    rs.add_argument("id")
    rs.add_argument("--out", help="write it here and print the path (the events window is long)")
    rt = rps.add_parser("take", help="in_progress, labelled with its category, noted with the issue's title")
    rt.add_argument("id")
    rt.add_argument("--issue", required=True, help="the GitHub issue (number or URL) that is the diagnosis")
    rt.add_argument("--label", action="append", default=[])
    rd = rps.add_parser("done", help="record the fixing commit on main; the reporter reads the note")
    rd.add_argument("id")
    rd.add_argument("--sha", required=True)
    rd.add_argument("--what", required=True, help="one sentence for the reporter")
    rc = rps.add_parser(
        "close", help="closed for ever — a recorded fix must be on the box (or --verified); no fix needs --what"
    )
    rc.add_argument("id")
    rc.add_argument("--what", help="a last note for the reporter (required when nothing was done)")
    rc.add_argument("--verified", action="store_true", help="the reporter confirmed it")
    rn = rps.add_parser("note", help="a free note when the templates don't fit")
    rn.add_argument("id")
    rn.add_argument("text")
    nt = sub.add_parser("notify", help="email the owner a notice (a scheduled agent saying what it found)")
    nt.add_argument("subject", help='one line; the mail subject becomes "Full Pod: <subject>"')
    nt.add_argument("--text", required=True, help="the body, or - to read it from stdin")
    st = sub.add_parser("status", help="what is live on a box: engine, games, build, pin, card data (no sign-in)")
    st.add_argument("--json", action="store_true", help="the same reading as one JSON object instead")
    st.add_argument(
        "--wait-quiet",
        type=float,
        metavar="SECONDS",
        help="poll until no game is running; exit 1 if any still is at the deadline",
    )
    st.add_argument(
        "--pin-move",
        action="store_true",
        help="with --wait-quiet: wait only for the games a new engine pin would end (games_pin_bound)",
    )
    el = sub.add_parser("engine-log", help="the tail of the box's engine log (seat-host.log), owner-only")
    el.add_argument("--lines", type=int, default=200, help="how many lines from the end (the box caps it at 2000)")
    dk = sub.add_parser("decks", help="the deck shelf on a box (docs/decks.md)")
    dks = dk.add_subparsers(dest="verb", required=True)
    dl = dks.add_parser("list", help="every deck: id  name  commander  cards  art  plan  moxfield link")
    dl.add_argument("--json", action="store_true", help="one JSON deck per line instead")
    da = dks.add_parser("add", help="a decklist file as a deck on the box (export it from wherever it is kept)")
    da.add_argument("file", help="a decklist: one card per line, commander last after a blank line")
    da.add_argument("--name", help="the name on the box (default: the commander's)")
    da.add_argument("--deck-id", help="replace this deck's list instead of adding a new deck")
    dln = dks.add_parser("link", help="set the Moxfield deck a list is maintained on, to link out to (no url unlinks)")
    dln.add_argument("deck_id")
    dln.add_argument("url", nargs="?")
    drm = dks.add_parser("rm", help="delete a deck from the box")
    drm.add_argument("deck_id")
    cr = sub.add_parser("credits", help="balances and grants, owner-only (docs/credits.md)")
    crs = cr.add_subparsers(dest="verb", required=True)
    cl = crs.add_parser("list", help="every account: user_id  name  plan  balance  charged/mo")
    cl.add_argument("--json", action="store_true", help="one JSON record per line instead")
    cs = crs.add_parser("show", help="one account's balance and its ledger, newest first")
    cs.add_argument("user")
    cs.add_argument("--limit", type=int, default=20, help="ledger rows to print")
    cg = crs.add_parser("grant", help="put credit into an account (a negative amount takes it back)")
    cg.add_argument("user")
    cg.add_argument("usd", type=float)
    cg.add_argument("--reason", choices=CREDIT_REASONS, default="grant")
    cg.add_argument("--note", default="", help="what it was for; stored as the row's ref")
    args = p.parse_args(argv)

    cookie = args.cookie
    email = args.email
    token = args.token or os.environ.get("FULLPOD_TOKEN") or None
    # `/api/status` is public, so `status` needs no secret and mints none: CI
    # and a stranger's terminal read a box the same way.
    if cookie is None and email is None and token is None and args.cmd not in PUBLIC_CMDS:
        cookie = local_owner_cookie()

    async def run() -> int:
        if args.cmd == "pod":
            guest_tokens = list(args.guest_token) or [
                t for t in os.environ.get("FULLPOD_GUEST_TOKENS", "").split(",") if t.strip()
            ]
            if not guest_tokens:
                raise SystemExit("pod needs at least one --guest-token (or FULLPOD_GUEST_TOKENS)")
            if args.spawn:
                async with spawned_server() as base:
                    await pod(
                        base,
                        token or "",
                        guest_tokens,
                        turns=args.turns,
                        timeout=args.timeout,
                        cpu_seats=args.cpu,
                        host_cookie=cookie,
                        private=args.private,
                    )
            else:
                await pod(
                    args.base,
                    token or "",
                    guest_tokens,
                    turns=args.turns,
                    timeout=args.timeout,
                    cpu_seats=args.cpu,
                    host_cookie=cookie,
                    private=args.private,
                )
            print("pod: OK", file=sys.stderr)
            return 0
        if args.cmd == "smoke":
            if args.spawn:
                async with spawned_server() as base:
                    await smoke(
                        base,
                        cookie or "",
                        turns=args.turns,
                        timeout=args.timeout,
                        table=args.table,
                        token=token,
                        private=args.private,
                    )
            else:
                await smoke(
                    args.base,
                    cookie or "",
                    turns=args.turns,
                    timeout=args.timeout,
                    table=args.table,
                    token=token,
                    private=args.private,
                )
            print("smoke: OK", file=sys.stderr)
            return 0
        async with FullPod(args.base, cookie=cookie, email=email, token=token) as fp:
            if args.cmd == "status":
                return await status_cmd(fp, args)
            if args.cmd == "reports":
                return await reports_cmd(fp, args)
            if args.cmd == "decks":
                return await decks_cmd(fp, args)
            if args.cmd == "credits":
                return await credits_cmd(fp, args)
            if args.cmd == "notify":
                return await notify_cmd(fp, args)
            if args.cmd == "engine-log":
                return await engine_log_cmd(fp, args)
            if args.cmd == "events":
                for e in await fp.events(args.game, args.since):
                    print(json.dumps(e, separators=(",", ":")))
                return 0
            policy = {"pass": PASS, "lands": PLAY_LANDS, "first": FIRST, "random": random_legal(args.seed)}[args.policy]
            game_id = args.game or await fp.create_game(json.loads(args.config))
            print(f"game {game_id}", file=sys.stderr)

            def show(e: dict) -> None:
                if e["type"] in ("engine.message", "error", "game.finished", "decision.taken"):
                    print(f"{e['seq']:5d} {e['type']:18s} {e.get('seat') or '':6s} {json.dumps(e['data'])[:140]}")

            try:
                r = await fp.play(game_id, policy, until_turn=args.turns, timeout=args.timeout, on_event=show)
            finally:
                if args.leave:
                    with contextlib.suppress(Exception):
                        await fp.leave(game_id)
            if args.events:
                with open(args.events, "w", encoding="utf-8") as f:
                    for e in r.events:
                        f.write(json.dumps(e, separators=(",", ":")) + "\n")
            print(
                f"turn {r.stopped_at_turn}, {r.decisions} decisions, {len(r.errors)} errors, {r.seconds:.0f}s",
                file=sys.stderr,
            )
            return 1 if r.errors else 0

    try:
        return asyncio.run(run())
    except FullPodError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
