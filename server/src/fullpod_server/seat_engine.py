"""The engine: one JVM hosting games in-process (docs/rearch.md).

`mage.player.seat.SeatHost` from our own XMage fork (engine/mage,
github.com/narfman0/mage:fullpod, pinned by engine/mage.pin). The product
talks to it over a loopback socket in newline-delimited JSON: create_game,
next_decision, choose_action, state, rollback, concede, set, end_game, ping.
Decisions arrive as the JSON described in docs/engine.md, which
bridge_protocol.py translates for the client.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from fullpod_server.oplog import log_event
from fullpod_server.paths import data_path, mage_root, repo_root

logger = logging.getLogger(__name__)

SEAT_ROOT = mage_root()
# The fork builds into its own Maven repo (`make engine`), apart from any
# other XMage build on the box with the same org.mage:*:1.4.61 coordinates.
SEAT_M2 = Path(os.environ.get("FULLPOD_SEAT_M2", "~/.m2-fullpod-engine/repository")).expanduser()
HEAP_SEAT = os.environ.get("FULLPOD_JVM_HEAP_SEAT", "2048m")
SEAT_MODULE = "Mage.Player.Seat"
MAIN_CLASS = "mage.player.seat.SeatHost"
JVM_OPENS = "--add-opens=java.base/java.io=ALL-UNNAMED"
# The engine's own log (log4j 1), written next to the JVM into seat-host.log
# through stderr. Without a config log4j drops everything ("No appenders"),
# including the CPU's "AI player thinks too long" warning (player,
# battlefield size, stack, freeze chain) and the seat host's stall lines.
LOG4J_CONFIG = """\
log4j.rootLogger=ERROR, stderr
log4j.logger.mage.player.ai=WARN
log4j.logger.mage.player.seat=INFO
log4j.appender.stderr=org.apache.log4j.ConsoleAppender
log4j.appender.stderr.Target=System.err
log4j.appender.stderr.layout=org.apache.log4j.PatternLayout
log4j.appender.stderr.layout.ConversionPattern=%d{ISO8601} %-5p [%t] %c{1} %m%n
"""


ENGINE_LOG = "seat-host.log"
# What `GET /api/admin/engine-log` hands back at most: a tail, never the file
# (it is appended to for the life of the volume).
TAIL_MAX_LINES = 2000
TAIL_MAX_BYTES = 512 * 1024


def engine_log_path() -> Path:
    """`$FULLPOD_HOME/engine/seat-host.log`, where the app's `SeatEngine` writes."""
    return data_path("engine", ENGINE_LOG)


def tail_log(path: Path, lines: int = 200) -> dict:
    """The last `lines` lines of `path` (at most TAIL_MAX_LINES, and from at
    most the last TAIL_MAX_BYTES), with its size and mtime. `cut` = there is
    more above what came back. A missing file is `exists: False`, not an error."""
    lines = max(1, min(int(lines), TAIL_MAX_LINES))
    try:
        st = path.stat()
    except OSError:
        return {"path": str(path), "exists": False, "size": 0, "mtime": None, "lines": [], "cut": False}
    start = max(0, st.st_size - TAIL_MAX_BYTES)
    with path.open("rb") as f:
        f.seek(start)
        text = f.read(st.st_size - start).decode("utf-8", errors="replace")
    got = text.splitlines()
    if start > 0 and got:
        got = got[1:]  # the first line began before the window
    return {
        "path": str(path),
        "exists": True,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "lines": got[-lines:],
        "cut": start > 0 or len(got) > lines,
    }


def engine_version() -> str:
    """The XMage version the fork is based on (its root pom)."""
    pom = SEAT_ROOT / "pom.xml"
    if pom.exists():
        m = re.search(r"<version>(\d+\.\d+\.\d+)</version>", pom.read_text(errors="replace"))
        if m:
            return m.group(1)
    return "unknown"


def engine_pin(root: Path = SEAT_ROOT) -> str:
    """The fork commit the engine was built from (engine/mage.pin — shipped next
    to the checkout in the image — else the checkout's HEAD). Recorded on every
    game: a resume needs the same engine."""
    pin = root.parent / "mage.pin"
    if pin.exists():
        return pin.read_text().strip()
    head = root / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            return (root / ".git" / ref[5:]).read_text().strip()
        return ref
    except OSError:
        return "unknown"


def _reactor_classes(root: Path) -> dict[str, Path]:
    """artifactId -> target/classes for every compiled module under a Maven reactor."""
    modules: dict[str, Path] = {}

    def scan(parent: Path) -> None:
        pom = parent / "pom.xml"
        if not pom.exists():
            return
        content = pom.read_text()
        parent_end = content.find("</parent>")
        search = content[parent_end:] if parent_end >= 0 else content
        m = re.search(r"<artifactId>([^<]+)</artifactId>", search)
        if m and (parent / "target" / "classes").is_dir():
            modules[m.group(1)] = parent / "target" / "classes"
        for child in re.findall(r"<module>([^<]+)</module>", content):
            scan(parent / child)

    scan(root)
    return modules


def seat_classpath(root: Path = SEAT_ROOT) -> str:
    """Classpath for SeatHost: the module's classes, the fork's compiled
    modules, and the jars its build resolved. Resolved once per pin with
    Maven (against SEAT_M2), or shipped as target/classpath.txt in the image.
    `root` is the app's engine checkout unless a caller (the golden games)
    brings its own."""
    cache_dir = data_path("classpath")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"seat-{engine_pin(root)[:12]}.deps.txt"
    module_dir = root / SEAT_MODULE
    shipped = module_dir / "target" / "classpath.txt"
    if not cache_file.exists() and shipped.exists():
        cache_file.write_text(shipped.read_text())
    if not cache_file.exists():
        mvn = shutil.which("mvn") or str(repo_root() / "tools" / "maven" / "bin" / "mvn")
        result = subprocess.run(
            [
                mvn,
                "-q",
                "-o",
                f"-Dmaven.repo.local={SEAT_M2}",
                "dependency:build-classpath",
                f"-Dmdep.outputFile={shipped}",
            ],
            cwd=module_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"seat classpath build failed: {result.stderr[-500:] or result.stdout[-500:]}"
        cache_file.write_text(shipped.read_text())
    reactor = _reactor_classes(root)
    entries = []
    for entry in cache_file.read_text().strip().split(":"):
        m = re.search(r"/org/mage/([^/]+)/", entry)
        if entry.endswith(".jar") and m and m.group(1) in reactor:
            entries.append(str(reactor[m.group(1)]))
        else:
            entries.append(entry)
    return ":".join([str(module_dir / "target" / "classes"), *entries])


class SeatEngine:
    """One long-lived SeatHost JVM, shared by all games (the app starts it).
    Same surface as XMageServer where the app looks: running / exited /
    starting / info() / start() / stop(); `pool` is None (seating is a call)."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.host = "127.0.0.1"
        self.port = 0
        self.pool = None
        self._proc: asyncio.subprocess.Process | None = None
        self._starting = False
        self._log = None
        self._drain: asyncio.Task | None = None
        self.started_at: float | None = None
        self.restarts = 0
        # What the JVM says it still holds, as of the last `ping` (the ops loop
        # asks; docs/app-health.md "Orphans"). None = it has not answered.
        self.games_on_engine: int | None = None
        self.pinged_at: float | None = None
        # Games the engine holds that the app has let go of: the two counts
        # read together and the difference confirmed over two ticks
        # (`note_orphans`). None = there is nothing to compare.
        self.orphans: int | None = None
        self._orphans_seen: int | None = None
        self._ops: SeatClient | None = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and self.port > 0

    @property
    def exited(self) -> bool:
        return self._proc is not None and self._proc.returncode is not None

    @property
    def starting(self) -> bool:
        return self._starting

    def info(self) -> dict:
        return {
            "running": self.running,
            "starting": self.starting,
            "pid": self._proc.pid if self._proc is not None else None,
            "returncode": self._proc.returncode if self._proc is not None else None,
            "port": self.port,
            "started_at": self.started_at,
            "uptime_s": round(time.time() - self.started_at) if self.started_at and self.running else None,
            "restarts": self.restarts,
            "heap": {"seat": HEAP_SEAT},
            "pool": None,
            "pin": engine_pin(),
            "games": self.games_on_engine,
            "orphans": self.orphans,
        }

    async def start(self) -> None:
        if self.running:
            return
        self._starting = True
        try:
            await self._start()
        finally:
            self._starting = False

    async def _start(self) -> None:
        if self._proc is not None:
            self.restarts += 1
        cwd = self.data_dir / "seat"
        cwd.mkdir(parents=True, exist_ok=True)
        # The card DB is relative to the working directory; seed it from the
        # checkout's copy so the first boot doesn't rebuild it from 32k classes.
        seed_db = SEAT_ROOT / SEAT_MODULE / "db"
        if not (cwd / "db").exists() and seed_db.is_dir():
            shutil.copytree(seed_db, cwd / "db")
        self.port = 0
        log4j = cwd / "log4j.properties"
        log4j.write_text(LOG4J_CONFIG)
        cmd = [
            "java",
            JVM_OPENS,
            f"-Xmx{HEAP_SEAT}",
            # A JVM that has thrown OutOfMemoryError plays on poisoned: dead
            # game threads, a dead connection thread, a card DB that can't
            # query. Exiting hands it to the watchdog (ops.py), which parks
            # every game and starts a fresh engine (docs/app-health.md).
            "-XX:+ExitOnOutOfMemoryError",
            f"-Dlog4j.configuration={log4j.resolve().as_uri()}",
            "-cp",
            seat_classpath(),
            MAIN_CLASS,
            "--port",
            "0",
        ]
        self._log = (self.data_dir / ENGINE_LOG).open("ab")
        logger.info("Starting the seat engine (%s)", engine_pin()[:12])
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=self._log,
            start_new_session=True,
        )
        assert self._proc.stdout is not None
        deadline = time.time() + 300
        while True:
            line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=max(1, deadline - time.time()))
            if not line:
                raise RuntimeError(f"seat engine exited during boot (rc={self._proc.returncode}); see seat-host.log")
            self._log.write(line)
            self._log.flush()
            if line.startswith(b"SEATHOST_PORT="):
                self.port = int(line.split(b"=", 1)[1].strip())
                break
        self._drain = asyncio.create_task(self._drain_stdout(), name="seat-host-stdout")
        self.started_at = time.time()
        log_event(logger, "engine.ready", kind="seat", port=self.port, pid=self._proc.pid, restarts=self.restarts)

    async def _drain_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None and self._log is not None
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                return
            self._log.write(line)
            self._log.flush()

    async def ping(self) -> int | None:
        """How many games the JVM still holds. The engine's own count, over one
        connection kept for the purpose, so it can be compared with what the app
        thinks is running — a game the app let go of and the engine still has is
        an orphan (`health.health`). None when it isn't running or didn't answer.
        """
        if not self.running:
            await self._drop_ops()
            return None
        try:
            if self._ops is None:
                self._ops = await self.connect()
            r = await self._ops.call("ping", {}, timeout=10)
            self.games_on_engine = int(r.get("games") or 0)
            self.pinged_at = time.time()
        except Exception:
            # A dead socket (a restart brings a new port) is not worth a line in
            # the log every 5 s: drop it and let the next tick reconnect.
            await self._drop_ops()
        return self.games_on_engine

    def note_orphans(self, games_known: int) -> None:
        """Pair what `ping` just answered with what the app holds at that same
        moment, and keep only a difference that was already there a tick ago.

        Both halves matter. A game leaves the registry before `shutdown()`
        reaches `end_game`, so counts read seconds apart show a ghost orphan
        after every Leave, abort or pause; and a tick is long enough for that
        shutdown to finish, so a difference still standing on the next tick is
        a game nobody is coming back for (docs/app-health.md "Orphans").
        """
        seen = None if self.games_on_engine is None else max(0, self.games_on_engine - games_known)
        self.orphans = None if seen is None else min(seen, self._orphans_seen or 0)
        self._orphans_seen = seen

    async def _drop_ops(self) -> None:
        self.games_on_engine = None
        client, self._ops = self._ops, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()

    async def connect(self) -> SeatClient:
        client = SeatClient(self.host, self.port)
        await client.connect()
        return client

    async def stop(self) -> None:
        await self._drop_ops()
        if self._drain is not None:
            self._drain.cancel()
        if self._proc is not None and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(os.getpgid(self._proc.pid), 15)
        if self._log is not None:
            self._log.close()


# A reply is one line: the whole board of a long game, its stack, and the
# question's options. asyncio's default line limit is 64 KiB, and a 28-land
# Aftermath Analyst return built a reply over it (report 11da84c086): the
# reader raised, and the game was reported as "connection closed" with the
# engine alive. The same board is megabytes as a snapshot; this is the bound
# for a line, not a guess at a board.
LINE_LIMIT = 16 * 1024 * 1024
CLOSED = "seat host connection closed"
# What may be asked again on a new socket after a reply the reader could not
# take: a read of the seat's state. An answer is not — the host has already
# taken it, and asking twice would answer the next question with it.
RESEND = frozenset({"next_decision", "state", "ping"})


class SeatClient:
    """One connection to the seat host: requests carry an id, responses are
    matched by it, so several seats' blocking next_decision calls share a socket.

    A connection the host closed is a lost engine: the seats are objects
    inside the one JVM, so there is nothing to reconnect to. What matters is
    that every seat waiting on it finds out at once — the game driver turns
    that into an `error` on the stream (`game._run_driver`) while the ops
    watchdog restarts the JVM (docs/game-runtime.md "A stalled engine
    socket"). A reader that fails on a live socket — a reply over the line
    limit — is the other case: the JVM and the seats live on, so the next
    call opens a new socket, and a read that was waiting (`RESEND`) is asked
    again on it instead of failing the game."""

    def __init__(self, host: str, port: int, limit: int = LINE_LIMIT):
        self.host = host
        self.port = port
        self.limit = limit
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next_id = 0
        self._reader_task: asyncio.Task | None = None
        # Set when the socket is gone, so a call made after it never waits out
        # its own timeout (a seat's next_decision would sit there 75 s).
        self._gone = False
        # Why it is gone — what a call made after it is told.
        self._why = CLOSED
        # The reader failed on a live socket, so a new one can be opened.
        self._reconnectable = False
        self._reconnect_lock = asyncio.Lock()
        self.reconnects = 0

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port, limit=self.limit)
        self._gone = False
        self._reconnectable = False
        self._reader_task = asyncio.create_task(self._read_loop(), name="seat-client-reader")

    async def _read_loop(self) -> None:
        assert self._reader is not None
        why = CLOSED
        reconnectable = False
        try:
            while True:
                line = await self._reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("seat host sent a non-JSON line: %r", line[:200])
                    continue
                fut = self._pending.pop(int(msg.get("id") or 0), None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # readline raises ValueError for a line over the limit and drops
            # it; the socket is still the host's. Said as what it is, never
            # as a closed connection.
            why = f"seat host reply could not be read ({type(exc).__name__}: {exc})"
            reconnectable = True
            log_event(
                logger, "engine.reader_failed", logging.ERROR, error=f"{type(exc).__name__}: {exc}", limit=self.limit
            )
        finally:
            self._gone = True
            self._why = why
            self._reconnectable = reconnectable
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError(why))
            self._pending.clear()

    async def _reconnect(self) -> bool:
        """A new socket after the reader failed on a live one. False when the
        connection is gone for good (closed by the host, or by `close`) or
        the host does not take a new one; one caller reconnects for all."""
        async with self._reconnect_lock:
            if not self._gone:
                return True
            if not self._reconnectable:
                return False
            old = self._writer
            try:
                await self.connect()
            except OSError as exc:
                self._why = f"{self._why}; reconnect failed: {exc}"
                self._reconnectable = False
                return False
            self.reconnects += 1
            log_event(logger, "engine.reconnected", logging.WARNING, reconnects=self.reconnects)
            if old is not None:
                old.close()
            return True

    async def call(self, cmd: str, args: dict | None = None, timeout: float = 120.0) -> dict:
        """Send one request; returns the host's response (`ok` false carries `error`)."""
        assert self._writer is not None, "not connected"
        if self._gone and not await self._reconnect():
            raise ConnectionError(self._why)
        try:
            return await self._send(cmd, args, timeout)
        except ConnectionError:
            # The reader failed under this call. The host has answered, so a
            # read is asked again on a new socket; an answer is not (RESEND).
            if cmd not in RESEND or not await self._reconnect():
                raise
            return await self._send(cmd, args, timeout)

    async def _send(self, cmd: str, args: dict | None, timeout: float) -> dict:
        assert self._writer is not None
        self._next_id += 1
        rid = self._next_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        payload = {"id": rid, "cmd": cmd, **(args or {})}
        self._writer.write((json.dumps(payload) + "\n").encode())
        await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(rid, None)

    async def close(self) -> None:
        self._gone = True
        self._reconnectable = False
        if self._reader_task is not None:
            self._reader_task.cancel()
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
