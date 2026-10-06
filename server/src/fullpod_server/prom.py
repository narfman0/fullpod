"""How full the box is, as a time series (docs/app-health.md "Saturation").

`GET /metrics` in the Prometheus text format, on its own port
(`FULLPOD_METRICS_PORT`; Fly's `[metrics]` scrapes it over the private
network, and the public service never serves it). Gauges are read from the
live services at scrape time; counters are bumped at the seams that already
exist — the box's admission check, the engine's perf records, the usage
ledger — and live in this process, so a restart starts them at zero, which
is what a Prometheus counter is allowed to do.

No dependency: the format is `name{label="value"} number` a line.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import threading
import time
from pathlib import Path

from fullpod_server.oplog import recent

METRICS_PORT = int(os.environ.get("FULLPOD_METRICS_PORT", "0"))

# name -> (type, help). The whole vocabulary: `inc` refuses a name not here.
COUNTERS = {
    "fullpod_games_started_total": "Games started, by how (new, resume)",
    "fullpod_games_refused_total": "Game starts refused, by reason (full, share, rate)",
    "fullpod_generations_refused_total": "A person's own model calls refused for the hourly count, by kind",
    "fullpod_cpu_thinks_total": "XMage CPU thinks the engine timed",
    "fullpod_cpu_think_timeouts_total": "CPU thinks that ran to their cap",
    "fullpod_cpu_think_seconds_total": "Seconds spent in CPU thinks",
    "fullpod_table_waits_total": "Windows a human seat waited on the CPU seats",
    "fullpod_table_wait_seconds_total": "Seconds human seats waited on the CPU seats",
    "fullpod_snapshot_seconds_total": "Seconds spent writing saved boards",
    "fullpod_board_delta_mismatches_total": "Board deltas that failed their check on write (written whole instead)",
    "fullpod_llm_calls_total": "LLM calls recorded in the usage ledger, by kind",
    "fullpod_llm_usd_total": "LLM spend recorded in the usage ledger, by kind",
}


class Counters:
    def __init__(self) -> None:
        self._values: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._lock = threading.Lock()

    def inc(self, name: str, by: float = 1.0, **labels: str) -> None:
        assert name in COUNTERS, name
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + by

    def items(self) -> list[tuple[str, tuple[tuple[str, str], ...], float]]:
        with self._lock:
            return [(name, labels, v) for (name, labels), v in sorted(self._values.items())]

    def reset(self) -> None:
        with self._lock:
            self._values.clear()


counters = Counters()


def note_perf(records: list[dict]) -> None:
    """The engine's perf records (docs/engine.md "Perf records") as counters."""
    for r in records:
        kind, ms = r.get("kind"), r.get("ms")
        secs = ms / 1000 if isinstance(ms, (int, float)) else 0.0
        if kind == "cpu_think":
            counters.inc("fullpod_cpu_thinks_total")
            counters.inc("fullpod_cpu_think_seconds_total", secs)
            if r.get("timed_out"):
                counters.inc("fullpod_cpu_think_timeouts_total")
        elif kind == "table_window":
            counters.inc("fullpod_table_waits_total")
            counters.inc("fullpod_table_wait_seconds_total", secs)
        elif kind == "snapshot":
            counters.inc("fullpod_snapshot_seconds_total", secs)


def heap_bytes(spec: str) -> int | None:
    """`-Xmx` notation ("1536m", "2g") in bytes."""
    m = re.fullmatch(r"(\d+)([kmg]?)", spec.strip().lower())
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30}[m.group(2)]


def rss_bytes(pid: int | None, proc: Path = Path("/proc")) -> int | None:
    """What the kernel says a process holds; None off Linux or once it is gone."""
    if not pid:
        return None
    try:
        for line in (proc / str(pid) / "status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def gauges(svc) -> list[tuple[str, str, float | None]]:
    """(name, help, value) read from the live services; None = not known, not
    written (no engine, no answer yet) rather than a zero that reads as one."""
    registry = svc.registry
    server = registry.xmage_server
    info = server.info() if server is not None and hasattr(server, "info") else {}
    live = [g for g in registry.games.values() if g.task is None or not g.task.done()]
    now = time.time()
    try:
        disk = shutil.disk_usage(registry.data_dir if registry.data_dir.exists() else registry.data_dir.parent).free
    except OSError:
        disk = None
    return [
        ("fullpod_games_running", "Games running on this box", len(live)),
        ("fullpod_games_max", "The most this box runs at once (0 = no cap)", svc.max_games),
        ("fullpod_games_on_engine", "Games the engine itself says it holds", info.get("games")),
        ("fullpod_games_stuck", "Running games flagged stuck", sum(1 for g in live if g.stuck_flagged)),
        ("fullpod_sockets_open", "Game websockets open", sum(sum(g.connections.values()) for g in live)),
        ("fullpod_engine_up", "1 when the engine is ready", 1 if svc.engine_state() == "ready" else 0),
        ("fullpod_engine_restarts", "Engine restarts since this process started", info.get("restarts")),
        ("fullpod_engine_rss_bytes", "Resident memory of the engine JVM", rss_bytes(info.get("pid"))),
        (
            "fullpod_engine_heap_max_bytes",
            "The engine JVM's heap ceiling",
            heap_bytes(str((info.get("heap") or {}).get("seat") or "")),
        ),
        ("fullpod_disk_free_bytes", "Free space on the data volume", disk),
        ("fullpod_log_warnings_10m", "WARN+ log records in the last ten minutes", recent.count_since(now - 600)),
    ]


def _label(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(svc) -> str:
    lines: list[str] = []
    for name, help_, value in gauges(svc):
        if value is None:
            continue
        lines += [f"# HELP {name} {help_}", f"# TYPE {name} gauge", f"{name} {float(value):g}"]
    seen: set[str] = set()
    for name, labels, value in counters.items():
        if name not in seen:
            seen.add(name)
            lines += [f"# HELP {name} {COUNTERS[name]}", f"# TYPE {name} counter"]
        tags = ",".join(f'{k}="{_label(v)}"' for k, v in labels)
        lines.append(f"{name}{{{tags}}} {value:g}" if tags else f"{name} {value:g}")
    return "\n".join(lines) + "\n"


async def serve(svc, port: int = METRICS_PORT, host: str = "0.0.0.0") -> asyncio.Server:
    """The scrape listener: one path, one answer, nothing else on the port."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await asyncio.wait_for(reader.readline(), 5)
            while (await asyncio.wait_for(reader.readline(), 5)) not in (b"\r\n", b"\n", b""):
                pass
            parts = request.split()
            if len(parts) >= 2 and parts[0] == b"GET" and parts[1].split(b"?")[0] == b"/metrics":
                status, body = "200 OK", render(svc).encode()
            else:
                status, body = "404 Not Found", b"only /metrics\n"
            writer.write(
                f"HTTP/1.1 {status}\r\nContent-Type: text/plain; version=0.0.4; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        except (TimeoutError, OSError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, host, port)
