"""The host's Skip, watched in a real browser (docs/multiplayer-pods.md "A
present-but-idle player"). Needs the built engine and `web/dist`; no API key
(two human seats, no AI). Run from server/:

    uv run python tests/e2e/skip_in_browser.py /tmp/some-dir

What it does: spawns a server with FULLPOD_IDLE_SEAT_S=2 and its own
FULLPOD_HOME, hosts a two-seat table as the owner, joins it as a friend,
starts the game. The owner's decisions are answered by the headless client
(PLAY_LANDS); the friend connects a websocket and never answers. Two
Playwright Firefox pages: the owner's (the host) and the friend's. Asserts:

  1. the host's page shows "<friend> is taking a while" with a Skip button
     once the friend's decision has waited past the threshold;
  2. the friend's page shows no Skip (only the host gets it) and its tab title
     turns to "Your turn — Full Pod" three quarters of the way there;
  3. pressing Skip answers the friend's pending decision: the stream carries
     `decision.taken` for it and "<friend>'s decision was skipped by the host",
     and the marker leaves the host's page.

Screenshots of both pages at each step land in the directory. Prints
SKIP-IN-BROWSER OK / FAILED. Not collected by pytest (a browser, the engine,
~40 s); `.github/workflows/browser-checks.yml` runs it on a runner
(docs/deploy-fly.md §12).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websockets

os.environ.setdefault("FULLPOD_OWNER_EMAIL", "narfman0@gmail.com")
IDLE_S = 2.0
GUEST_EMAIL = "guest@skip.test"
GUEST_NAME = "Guestine"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int, home: Path, log) -> subprocess.Popen:
    env = {
        **os.environ,
        "FULLPOD_HOME": str(home),
        "FULLPOD_LOG_FORMAT": "text",
        "FULLPOD_IDLE_SEAT_S": str(IDLE_S),
        # The friend stays connected; nothing must auto-pass for it but Skip.
        "FULLPOD_DISCONNECT_GRACE_S": "3600",
    }
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "fullpod_server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )


async def wait_healthy(base: str, proc: subprocess.Popen) -> None:
    async with httpx.AsyncClient(timeout=5.0) as http:
        for _ in range(240):
            if proc.poll() is not None:
                raise RuntimeError(f"server exited early ({proc.returncode})")
            with contextlib.suppress(httpx.HTTPError):
                if (await http.get(f"{base}/healthz")).status_code < 500:
                    return
            await asyncio.sleep(0.5)
    raise RuntimeError("server never answered /healthz")


def cookies(home: Path) -> tuple[str, str]:
    """The owner's and the friend's session cookies, minted against the
    spawned server's own home (its secret and its user store)."""
    os.environ["FULLPOD_HOME"] = str(home)
    os.environ["FULLPOD_DB_URL"] = f"sqlite:///{home}/fullpod.sqlite3"
    from fullpod_server.auth import UserStore, make_cookie

    users = UserStore()
    owner = users.ensure_owner()["user_id"]
    guest = users.upsert_by_email(GUEST_EMAIL)["user_id"]
    return make_cookie(owner), make_cookie(guest)


async def idle_socket(base: str, cookie: str, game_id: str, seen: list[dict], stop: asyncio.Event) -> None:
    """The friend, present but not answering: connected, reading, silent."""
    ws_base = base.replace("http://", "ws://", 1)
    async with websockets.connect(
        f"{ws_base}/ws/games/{game_id}?since=0", additional_headers={"Cookie": f"fp_session={cookie}"}, max_size=None
    ) as ws:
        while not stop.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
            except TimeoutError:
                continue
            msg = json.loads(raw)
            if msg.get("type") == "event":
                seen.append(msg["event"])


async def main(out_dir: Path) -> int:
    from fullpod_server.client import PLAY_LANDS, FullPod

    out_dir.mkdir(parents=True, exist_ok=True)
    home = out_dir / "home"
    home.mkdir(exist_ok=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log = open(out_dir / "server.log", "w")  # noqa: SIM115 — closed in the finally below
    proc = start_server(port, home, log)
    failures: list[str] = []

    def check(cond: bool, what: str) -> None:
        print(("  ok   " if cond else "  FAIL ") + what)
        if not cond:
            failures.append(what)

    try:
        await wait_healthy(base, proc)
        owner_cookie, guest_cookie = cookies(home)
        async with FullPod(base, cookie=owner_cookie) as host, FullPod(base, cookie=guest_cookie) as guest:
            await host.wait_engine(300)
            t = await host.host_table("Host", 2)
            code = t["code"]
            await guest.join_table(code, GUEST_NAME)
            for p in (host, guest):
                await p.set_seat(code, {"kind": "random"})
                await p.ready(code, True)
            game_id = await host.start_table(code)
            print(f"table {code} -> game {game_id}")

            # The host's decisions are answered headlessly; the browser tab for
            # the same seat only watches. The friend never answers.
            stop = asyncio.Event()
            guest_seen: list[dict] = []
            host_play = asyncio.create_task(host.play(game_id, PLAY_LANDS, until_turn=4, timeout=120))
            guest_idle = asyncio.create_task(idle_socket(base, guest_cookie, game_id, guest_seen, stop))

            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.firefox.launch()
                try:

                    async def open_page(cookie: str, name: str):
                        ctx = await browser.new_context(viewport={"width": 1200, "height": 800})
                        await ctx.add_cookies([{"name": "fp_session", "value": cookie, "url": base}])
                        await ctx.add_init_script(
                            f"sessionStorage.setItem('fullpod.game', JSON.stringify({{gameId: {json.dumps(game_id)}}}))"
                        )
                        page = await ctx.new_page()
                        page.on("console", lambda m: None)
                        await page.goto(base + "/")
                        await page.wait_for_selector(".game", timeout=30_000)
                        await page.screenshot(path=str(out_dir / f"{name}-1-open.png"))
                        return page

                    host_page = await open_page(owner_cookie, "host")
                    guest_page = await open_page(guest_cookie, "guest")

                    # 1. The marker and the Skip button on the host's page.
                    skip = host_page.locator("button[data-skip-seat]")
                    await skip.first.wait_for(state="visible", timeout=int((IDLE_S + 25) * 1000))
                    bar = await host_page.locator(".waiting-bar").inner_text()
                    check("taking a while" in bar, f"host sees the idle marker: {bar.strip()!r}")
                    idle_seat = await skip.first.get_attribute("data-skip-seat")
                    check(idle_seat == "P2", f"the idle seat is the friend's ({idle_seat})")
                    await host_page.screenshot(path=str(out_dir / "host-2-idle.png"))

                    # 2. The friend's page: no Skip, and the nudge in the title.
                    await guest_page.wait_for_function(
                        "document.title.startsWith('Your turn')", timeout=int((IDLE_S + 25) * 1000)
                    )
                    check(await guest_page.locator("button[data-skip-seat]").count() == 0, "the friend gets no Skip")
                    check(
                        (await guest_page.title()).startswith("Your turn"),
                        f"the friend's tab says {await guest_page.title()!r}",
                    )
                    await guest_page.screenshot(path=str(out_dir / "guest-2-idle.png"))

                    # 3. Skip answers the friend's pending decision, on the record.
                    pending_before = [
                        e for e in guest_seen if e["type"] == "decision.requested" and e.get("seat") == "P2"
                    ]
                    check(bool(pending_before), "the friend had a decision pending")
                    rid = pending_before[-1]["data"]["request_id"] if pending_before else None
                    await skip.first.click()
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        taken = any(
                            e["type"] == "decision.taken" and e["data"].get("request_id") == rid for e in guest_seen
                        )
                        said = any(
                            e["type"] == "engine.message" and "skipped by the host" in str(e["data"].get("text", ""))
                            for e in guest_seen
                        )
                        if taken and said:
                            break
                        await asyncio.sleep(0.25)
                    check(taken, "the skipped decision is answered (decision.taken on the stream)")
                    check(said, "the stream says the host skipped it")
                    await host_page.wait_for_function(
                        "!document.querySelector('button[data-skip-seat]')", timeout=10_000
                    )
                    check(
                        await host_page.locator("button[data-skip-seat]").count() == 0,
                        "the marker leaves the host's page",
                    )
                    await host_page.screenshot(path=str(out_dir / "host-3-skipped.png"))
                    await guest_page.screenshot(path=str(out_dir / "guest-3-skipped.png"))
                finally:
                    await browser.close()
            stop.set()
            host_play.cancel()
            for task in (host_play, guest_idle):
                with contextlib.suppress(BaseException):
                    await task
            with contextlib.suppress(Exception):
                await host.leave(game_id)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        with contextlib.suppress(Exception):
            proc.wait(timeout=15)
        log.close()
    print("SKIP-IN-BROWSER " + ("OK" if not failures else "FAILED: " + "; ".join(failures)))
    print(f"screenshots and server.log in {out_dir}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fullpod-skip-in-browser"))))
