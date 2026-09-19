"""Spectate, watched in a real browser (docs/spectate.md). Needs the built
engine and `web/dist`; no API key (a CPU opponent). Run from server/:

    uv run python tests/e2e/spectate_in_browser.py /tmp/some-dir

What it does: spawns a server with its own FULLPOD_HOME, starts a public
solo game as the owner and plays it headlessly (PLAY_LANDS, a few turns).
A friend's Playwright Firefox page opens the Spectate tab, and a
signed-out page opens the share link. Asserts:

  1. the friend's Spectate tab lists the game under "Live now" and Watch
     opens the viewer at the live edge (the "● live" pill);
  2. the next stop arrives on its own — the position readout moves without
     a reload;
  3. stepping back leaves the edge ("▶ Live" appears) and pressing it
     returns to the latest board;
  4. the signed-out share link opens the same viewer, live;
  5. when the game ends, both pages leave live mode and show the result —
     no reload.

Screenshots at each step land in the directory. Prints
SPECTATE-IN-BROWSER OK / FAILED. Not collected by pytest (a browser, the
engine, ~60 s) and still by hand: `browser-checks.yml` runs only the Skip
check (docs/deploy-fly.md §12).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import socket
import subprocess
import sys
from pathlib import Path

import httpx

os.environ.setdefault("FULLPOD_OWNER_EMAIL", "narfman0@gmail.com")
FRIEND_EMAIL = "friend@spectate.test"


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


def cookies(home: Path) -> tuple[str, str]:
    os.environ["FULLPOD_HOME"] = str(home)
    os.environ["FULLPOD_DB_URL"] = f"sqlite:///{home}/fullpod.sqlite3"
    from fullpod_server.auth import UserStore, make_cookie

    users = UserStore()
    owner = users.ensure_owner()["user_id"]
    friend = users.upsert_by_email(FRIEND_EMAIL)["user_id"]
    return make_cookie(owner), make_cookie(friend)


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
        owner_cookie, friend_cookie = cookies(home)
        async with FullPod(base, cookie=owner_cookie) as host:
            await host.wait_engine(300)
            game_id = await host.create_game({"opponents": [{}], "visibility": "public"})
            print(f"game {game_id}")
            host_play = asyncio.create_task(host.play(game_id, PLAY_LANDS, until_turn=10, timeout=180))

            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.firefox.launch()
                try:
                    ctx = await browser.new_context(viewport={"width": 1200, "height": 800})
                    await ctx.add_cookies([{"name": "fp_session", "value": friend_cookie, "url": base}])
                    page = await ctx.new_page()
                    await page.goto(base + "/#spectate")

                    # 1. Live now lists it; Watch opens at the edge.
                    row = page.locator(".recent-game.status-live")
                    await row.first.wait_for(state="visible", timeout=60_000)
                    await page.screenshot(path=str(out_dir / "friend-1-tab.png"))
                    await row.first.get_by_role("button", name="Watch").click()
                    await page.locator(".replay .live-edge").wait_for(state="visible", timeout=30_000)
                    check(True, "Watch opens the viewer at the live edge")
                    check("#spectate/" in page.url, f"the hash names the game ({page.url.split('#')[-1]})")
                    await page.screenshot(path=str(out_dir / "friend-2-live.png"))

                    # 2. The tail grows on its own.
                    pos = page.locator(".replay-pos")
                    before = await pos.inner_text()
                    await page.wait_for_function(
                        "(was) => document.querySelector('.replay-pos')?.innerText !== was", arg=before, timeout=60_000
                    )
                    after = await pos.inner_text()
                    check(before != after, f"the position moved without a reload ({before!r} -> {after!r})")
                    check(await page.locator(".replay .live-edge").count() == 1, "still at the edge after the new stop")

                    # 3. Step back: behind; Live: back at the edge.
                    await page.locator(".replay-controls button").first.click()  # ‹
                    await page.locator(".replay .live-behind").wait_for(state="visible", timeout=5_000)
                    check(True, "stepping back leaves the edge (Live button shows)")
                    m = re.search(r"(\d+)/(\d+)$", await pos.inner_text())
                    check(
                        bool(m) and int(m.group(1)) < int(m.group(2)),
                        f"the readout is behind ({await pos.inner_text()!r})",
                    )
                    await page.screenshot(path=str(out_dir / "friend-3-behind.png"))
                    await page.locator(".replay .live-behind").click()
                    await page.locator(".replay .live-edge").wait_for(state="visible", timeout=5_000)
                    m = re.search(r"(\d+)/(\d+)$", await pos.inner_text())
                    check(
                        bool(m) and m.group(1) == m.group(2),
                        f"Live returns to the latest board ({await pos.inner_text()!r})",
                    )

                    # 4. The share link, signed out, is live too.
                    anon = await browser.new_context(viewport={"width": 1200, "height": 800})
                    anon_page = await anon.new_page()
                    await anon_page.goto(f"{base}/#share/{game_id}")
                    await anon_page.locator(".replay .live-edge").wait_for(state="visible", timeout=30_000)
                    check(True, "the signed-out share link opens live")
                    hands = await anon_page.locator(".replay .hand-row > *").count()
                    check(hands == 0, f"no hand is shown to a stranger ({hands} cards)")
                    await anon_page.screenshot(path=str(out_dir / "anon-4-live.png"))

                    # 5. The end arrives without a reload.
                    with contextlib.suppress(BaseException):
                        await asyncio.wait_for(host_play, timeout=120)
                    await host.leave(game_id)
                    for name, pg in (("friend", page), ("anon", anon_page)):
                        await pg.wait_for_function(
                            "!document.querySelector('.replay .live-edge, .replay .live-behind')", timeout=30_000
                        )
                        brand = await pg.locator(".replay .brand").inner_text()
                        check(brand == "Replay", f"{name}: the viewer is a replay once the game ends ({brand!r})")
                        await pg.screenshot(path=str(out_dir / f"{name}-5-over.png"))
                finally:
                    await browser.close()
            host_play.cancel()
            with contextlib.suppress(BaseException):
                await host_play
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        with contextlib.suppress(Exception):
            proc.wait(timeout=15)
        log.close()
    print("SPECTATE-IN-BROWSER " + ("OK" if not failures else "FAILED: " + "; ".join(failures)))
    print(f"screenshots and server.log in {out_dir}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fullpod-spectate-in-browser"))))
