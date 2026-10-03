"""`python -m fullpod_server.load`: N games at once, and what the box did under them
(docs/engine.md "Numbers under load").

Every game is the headless client's own (`FullPod.play`): one human seat
that plays its lands against XMage's CPU seats — free, no LLM. They start
together and run to a turn limit while a sampler reads the box's `/metrics`
(`prom.py`), so the answer has both sides: what a player waited, and what
the engine held. The output is one fixed table; exit 0 only if every game
got there with no error.

A script of its own rather than a `client.py` subcommand: run as
`__main__`, `client.py` is a second copy of itself, and its `FullPodError`
is then not the one this module catches.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import socket
import sys
import time
from dataclasses import dataclass, field

import httpx

from fullpod_server.client import PLAY_LANDS, FullPod, FullPodError, local_owner_cookie, spawned_server


@dataclass
class GameRun:
    n: int
    game_id: str = ""
    outcome: str = "ok"  # ok | refused | failed
    why: str = ""
    turn: int = 0
    seconds: float = 0.0
    decisions: int = 0
    first_decision_s: float | None = None
    waits: list[float] = field(default_factory=list)


def percentile(xs: list[float], p: float) -> float | None:
    """Nearest-rank: the value at or above which `p` of the samples sit."""
    if not xs:
        return None
    s = sorted(xs)
    rank = -(-len(s) * p // 100)  # ceil
    return s[int(min(len(s), max(1, rank))) - 1]


def decision_waits(events: list[dict], seat: str | None) -> list[float]:
    """Seconds between one question to `seat` and the next: the client
    answers at once, so the gap is the engine and the other seats — what a
    player sits through."""
    asked = [e["ts"] for e in events if e["type"] == "decision.requested" and e.get("seat") == seat and "ts" in e]
    return [round(b - a, 3) for a, b in zip(asked, asked[1:], strict=False)]


def parse_metrics(text: str) -> dict[str, float]:
    """A scrape as {name: value}; labelled series are summed under the name."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        series, _, value = line.rpartition(" ")
        with contextlib.suppress(ValueError):
            name = series.split("{", 1)[0]
            out[name] = out.get(name, 0.0) + float(value)
    return out


def _s(x: float | None) -> str:
    return "-" if x is None else f"{x:.1f}"


def _mb(x: float | None) -> str:
    return "-" if x is None else f"{x / (1 << 20):.0f} MB"


def report(runs: list[GameRun], samples: list[dict[str, float]], wall_s: float, turns: int) -> str:
    """The whole output. Fixed: one row a game, then the box."""
    lines = [
        f"{'game':<5}{'outcome':<9}{'turn':>5}{'secs':>8}{'decisions':>11}{'first':>7}{'p50':>7}{'p90':>7}{'max':>7}"
    ]
    for r in runs:
        lines.append(
            f"{r.n:<5}{r.outcome:<9}{r.turn:>5}{r.seconds:>8.1f}{r.decisions:>11}{_s(r.first_decision_s):>7}"
            f"{_s(percentile(r.waits, 50)):>7}{_s(percentile(r.waits, 90)):>7}{_s(max(r.waits, default=None)):>7}"
            + (f"  {r.why}" if r.why else "")
        )
    ok = [r for r in runs if r.outcome == "ok"]
    waits = [w for r in ok for w in r.waits]
    lines.append("")
    lines.append(
        f"games: {len(ok)}/{len(runs)} played to turn {turns} or their end"
        f" ({sum(r.outcome == 'refused' for r in runs)} refused, {sum(r.outcome == 'failed' for r in runs)} failed)"
        f" in {wall_s:.0f}s"
    )
    lines.append(
        f"wait between decisions (s): p50 {_s(percentile(waits, 50))}  p90 {_s(percentile(waits, 90))}"
        f"  max {_s(max(waits, default=None))}  over {len(waits)}"
    )
    if not samples:
        lines.append("engine: no /metrics to read (--metrics URL, or FULLPOD_METRICS_PORT on the box)")
        return "\n".join(lines)
    first, last = samples[0], samples[-1]

    def peak(name: str) -> float | None:
        seen = [s[name] for s in samples if name in s]
        return max(seen) if seen else None

    def grew(name: str) -> float:
        return last.get(name, 0.0) - first.get(name, 0.0)

    thinks, timeouts = grew("fullpod_cpu_thinks_total"), grew("fullpod_cpu_think_timeouts_total")
    lines.append(
        f"engine rss: start {_mb(first.get('fullpod_engine_rss_bytes'))}  peak {_mb(peak('fullpod_engine_rss_bytes'))}"
        f"  heap ceiling {_mb(last.get('fullpod_engine_heap_max_bytes'))}"
    )
    lines.append(
        f"cpu thinks: {thinks:.0f}, {timeouts:.0f} ran to their cap"
        f" ({100 * timeouts / thinks if thinks else 0:.0f}%), {grew('fullpod_cpu_think_seconds_total'):.0f}s thinking"
    )
    lines.append(
        f"games on engine: peak {_s(peak('fullpod_games_on_engine'))}"
        f"  engine restarts: {grew('fullpod_engine_restarts'):.0f}  samples: {len(samples)}"
    )
    return "\n".join(lines)


class _Crashed(Exception):
    """An `error` event: the game is not going to reach its turn."""


def _stop_on_error(e: dict) -> None:
    if e["type"] == "error":
        raise _Crashed(str(e["data"].get("message"))[:120])


async def _one(fp: FullPod, n: int, *, cpus: int, turns: int, timeout: float, delay: float = 0.0) -> GameRun:
    run = GameRun(n=n)
    await asyncio.sleep(delay)
    t0 = time.monotonic()
    try:
        run.game_id = await fp.create_game({"opponents": [{"cpu": True}] * cpus, "visibility": "private"})
    except FullPodError as exc:
        run.outcome, run.why = ("refused" if " 503" in str(exc) or " 429" in str(exc) else "failed"), str(exc)[:120]
        return run
    try:
        r = await fp.play(run.game_id, PLAY_LANDS, until_turn=turns, timeout=timeout, on_event=_stop_on_error)
        run.turn, run.decisions, run.first_decision_s = r.stopped_at_turn, r.decisions, r.first_decision_s
        run.waits = decision_waits(r.events, r.my_seat)
        if not r.finished and r.stopped_at_turn < turns:
            run.outcome, run.why = "failed", f"stopped at turn {r.stopped_at_turn}"
    except (FullPodError, _Crashed) as exc:
        run.outcome, run.why = "failed", str(exc)[:120]
    finally:
        run.seconds = time.monotonic() - t0
        with contextlib.suppress(Exception):
            await fp.leave(run.game_id)
    return run


async def _sample(url: str, into: list[dict[str, float]], every: float) -> None:
    async with httpx.AsyncClient(timeout=5.0) as http:
        while True:
            with contextlib.suppress(httpx.HTTPError):
                r = await http.get(url)
                if r.status_code == 200:
                    into.append(parse_metrics(r.text))
            await asyncio.sleep(every)


async def load(
    fp: FullPod,
    *,
    games: int,
    turns: int = 12,
    cpus: int = 3,
    timeout: float = 900.0,
    stagger: float = 0.0,
    metrics_url: str | None = None,
    every: float = 2.0,
) -> tuple[str, bool]:
    """Run it; returns (the table, whether every game got there). `stagger`
    spaces the starts; 0 starts them in the same instant, which is itself a
    test (#62)."""
    await fp.wait_engine(300)
    samples: list[dict[str, float]] = []
    sampler = asyncio.create_task(_sample(metrics_url, samples, every)) if metrics_url else None
    if sampler is not None:
        await asyncio.sleep(every)  # one reading of the idle box first
    t0 = time.monotonic()
    try:
        runs = await asyncio.gather(
            *(
                _one(fp, n, cpus=cpus, turns=turns, timeout=timeout, delay=stagger * (n - 1))
                for n in range(1, games + 1)
            )
        )
    finally:
        if sampler is not None:
            await asyncio.sleep(every)  # and one after the last game left
            sampler.cancel()
    return report(list(runs), samples, time.monotonic() - t0, turns), all(r.outcome == "ok" for r in runs)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fullpod-load", description=__doc__.split("\n\n")[0])
    p.add_argument("--base", default="http://127.0.0.1:8484", help="server URL")
    p.add_argument("--token", help="a personal access token (fp_…), or set FULLPOD_TOKEN; default: the local owner")
    p.add_argument("--games", type=int, required=True, help="games to run at once")
    p.add_argument("--turns", type=int, default=12, help="each game stops when this turn is announced")
    p.add_argument("--cpus", type=int, default=3, help="CPU seats a game (3 = a full pod)")
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--stagger", type=float, default=0.0, help="seconds between one start and the next")
    p.add_argument("--metrics", help="the box's /metrics URL to sample (prom.py); --spawn sets its own")
    p.add_argument("--spawn", action="store_true", help="start a server on a free port, uncapped, for the run")
    args = p.parse_args(argv)
    token = args.token or os.environ.get("FULLPOD_TOKEN") or None

    async def against(base: str, metrics_url: str | None) -> int:
        async with FullPod(base, cookie=None if token else local_owner_cookie(), token=token) as fp:
            table, ok = await load(
                fp,
                games=args.games,
                turns=args.turns,
                cpus=args.cpus,
                timeout=args.timeout,
                stagger=args.stagger,
                metrics_url=metrics_url,
            )
        print(table)
        return 0 if ok else 1

    async def run() -> int:
        if not args.spawn:
            return await against(args.base, args.metrics)
        # The run's own box: no cap (finding it is the point) and a metrics
        # port for the sampler.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            metrics_port = sock.getsockname()[1]
        os.environ.update(FULLPOD_MAX_GAMES="0", FULLPOD_METRICS_PORT=str(metrics_port))
        async with spawned_server() as base:
            return await against(base, f"http://127.0.0.1:{metrics_port}/metrics")

    try:
        return asyncio.run(run())
    except FullPodError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
