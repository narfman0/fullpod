"""Player chat, watched in real browsers (docs/game-runtime.md "Player
chat"). Needs the built engine and `web/dist`; no API key (two human seats,
no AI). Run from server/:

    uv run python tests/e2e/chat_in_browser.py /tmp/some-dir

What it does: spawns a server with its own FULLPOD_HOME, hosts a public
two-seat table as the owner, joins it as a friend, starts the game, and
admits a third account as a spectator by the table's code. The owner's and
the friend's decisions are answered headlessly (PLAY_LANDS) so the game
keeps moving. Three Playwright Firefox pages — the host's, the friend's and
the spectator's. Asserts:

  1. the host types into the chat composer and presses Enter: the line lands
     in the host's own panel, marked as theirs;
  2. the friend's page shows the same line, by name, with a composer of its
     own, and the game log carries it too (chat lines are events);
  3. the spectator's page shows the line and has no composer at all.

Screenshots of every page at each step land in the directory. Prints
CHAT-IN-BROWSER OK / FAILED. Not collected by pytest (a browser, the engine,
~60 s) and still by hand: `browser-checks.yml` runs only the Skip check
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
from pathlib import Path

import httpx

os.environ.setdefault("FULLPOD_OWNER_EMAIL", "narfman0@gmail.com")
GUEST_EMAIL = "guest@chat.test"
GUEST_NAME = "Guestine"
WATCHER_EMAIL = "watcher@chat.test"
SAID = "gl hf everyone"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int, home: Path, log) -> subprocess.Popen:
    env = {**os.environ, "FULLPOD_HOME": str(home), "FULLPOD_LOG_FORMAT": "text"}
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


def cookies(home: Path) -> tuple[str, str, str]:
    """The owner's, the friend's and the spectator's session cookies, minted
    against the spawned server's own home (its secret and its user store)."""
    os.environ["FULLPOD_HOME"] = str(home)
    os.environ["FULLPOD_DB_URL"] = f"sqlite:///{home}/fullpod.sqlite3"
    from fullpod_server.auth import UserStore, make_cookie

    users = UserStore()
    owner = users.ensure_owner()["user_id"]
    guest = users.upsert_by_email(GUEST_EMAIL)["user_id"]
    watcher = users.upsert_by_email(WATCHER_EMAIL)["user_id"]
    return make_cookie(owner), make_cookie(guest), make_cookie(watcher)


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
        owner_cookie, guest_cookie, watcher_cookie = cookies(home)
        async with (
            FullPod(base, cookie=owner_cookie) as host,
            FullPod(base, cookie=guest_cookie) as guest,
            FullPod(base, cookie=watcher_cookie) as watcher,
        ):
            await host.wait_engine(300)
            t = await host.host_table("Host", 2, visibility="public")
            code = t["code"]
            await guest.join_table(code, GUEST_NAME)
            for p in (host, guest):
                await p.set_seat(code, {"kind": "random"})
                await p.ready(code, True)
            game_id = await host.start_table(code)
            print(f"table {code} -> game {game_id}")
            # A spectator by code: the same road the table page sends a late
            # arrival down (docs/multiplayer-pods.md "Spectators by code").
            watched = await watcher.watch_table(code)
            check(watched.get("game_id") == game_id, "the spectator is admitted by the table's code")

            # Both seats' decisions are answered headlessly; the browser tabs
            # only watch and talk.
            playing = [
                asyncio.create_task(p.play(game_id, PLAY_LANDS, until_turn=6, timeout=180)) for p in (host, guest)
            ]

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
                        await page.goto(base + "/")
                        await page.wait_for_selector(".chat", timeout=30_000)
                        await page.screenshot(path=str(out_dir / f"{name}-1-open.png"))
                        return page

                    host_page = await open_page(owner_cookie, "host")
                    guest_page = await open_page(guest_cookie, "guest")
                    watcher_page = await open_page(watcher_cookie, "watcher")

                    # 1. The host says something: Enter sends it.
                    await host_page.fill(".chat-compose input", SAID)
                    await host_page.press(".chat-compose input", "Enter")
                    mine = host_page.locator(".chat li.mine")
                    await mine.first.wait_for(state="visible", timeout=15_000)
                    check(SAID in await mine.first.inner_text(), "the host's own line is in the host's panel")
                    check(
                        await host_page.input_value(".chat-compose input") == "",
                        "the composer clears after sending",
                    )
                    await host_page.screenshot(path=str(out_dir / "host-2-said.png"))

                    # 2. The friend sees it — in the chat and in the log.
                    said = guest_page.locator(".chat li.said")
                    await said.first.wait_for(state="visible", timeout=15_000)
                    line = await said.first.inner_text()
                    check(SAID in line, f"the friend sees the host's line: {line.strip()!r}")
                    check(
                        await guest_page.locator(".chat li.mine").count() == 0,
                        "it is not marked as the friend's own",
                    )
                    check(
                        await guest_page.locator(".log .ev-chat-message").count() > 0,
                        "the line is in the game log too (chat lines are events)",
                    )
                    check(
                        await guest_page.locator(".chat-compose input").count() == 1,
                        "the friend, seated, has a composer",
                    )
                    await guest_page.screenshot(path=str(out_dir / "guest-2-heard.png"))

                    # 3. The spectator reads it and cannot write.
                    heard = watcher_page.locator(".chat li.said")
                    await heard.first.wait_for(state="visible", timeout=15_000)
                    check(SAID in await heard.first.inner_text(), "the spectator reads the table's chat")
                    check(
                        await watcher_page.locator(".chat-compose").count() == 0,
                        "the spectator has no composer",
                    )
                    await watcher_page.screenshot(path=str(out_dir / "watcher-3-read-only.png"))
                finally:
                    await browser.close()
            for task in playing:
                task.cancel()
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
    print("CHAT-IN-BROWSER " + ("OK" if not failures else "FAILED: " + "; ".join(failures)))
    print(f"screenshots and server.log in {out_dir}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fullpod-chat-in-browser"))))
