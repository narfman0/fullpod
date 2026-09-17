"""Fast XMage process launching: precomputed classpaths + a shared server daemon.

Replaces `mvn exec:java` (Maven JVM boot + classpath resolve on every launch)
with direct `java -cp`, and hosts ONE long-lived XMage server for all games
instead of booting one per game. Measured startup was ~36s/game dominated by
4× (Maven + JVM + card-DB load); this removes Maven from the hot path and the
server boot + its card-DB load from every game after the first.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from fullpod_server.features import anthropic_api_key, dotenv_values, llm_enabled
from fullpod_server.oplog import log_event
from fullpod_server.paths import data_path, mage_root, repo_root

logger = logging.getLogger(__name__)

MAGE_ROOT = mage_root()
MAVEN_BIN = Path(os.environ.get("FULLPOD_MAVEN_BIN", str(repo_root() / "tools" / "maven" / "bin")))
CACHE_DIR = data_path("classpath")
# JVM heap ceilings (RSS is well under these; lower them on a small machine).
HEAP_SERVER = os.environ.get("FULLPOD_JVM_HEAP_SERVER", "1024m")
HEAP_OBSERVER = os.environ.get("FULLPOD_JVM_HEAP_OBSERVER", "1536m")
HEAP_BRIDGE = os.environ.get("FULLPOD_JVM_HEAP_BRIDGE", "512m")
JVM_OPENS = "--add-opens=java.base/java.io=ALL-UNNAMED"
SERVER_IDLE_SECONDS = 3600  # override XMage's 300s human auto-concede

_classpath_cache: dict[str, str] = {}
_reactor_cache: dict[Path, dict[str, Path]] = {}


def _mage_env() -> dict[str, str]:
    """Environment for engine subprocesses: ours, plus the dev `.env` defaults;
    the Anthropic key is whatever `features.anthropic_api_key()` resolved to."""
    env = dict(os.environ)
    env["PATH"] = f"{MAVEN_BIN}:{env['PATH']}"
    for key, value in dotenv_values(MAGE_ROOT / ".env").items():
        env.setdefault(key, value)
    env["ANTHROPIC_API_KEY"] = anthropic_api_key()
    return env


def _reactor_modules() -> dict[str, Path]:
    """Map artifactId -> target/classes for compiled reactor modules."""
    if MAGE_ROOT in _reactor_cache:
        return _reactor_cache[MAGE_ROOT]
    modules: dict[str, Path] = {}

    def scan(parent: Path) -> None:
        pom = parent / "pom.xml"
        if not pom.exists():
            return
        content = pom.read_text()
        parent_end = content.find("</parent>")
        search = content[parent_end:] if parent_end >= 0 else content
        m = re.search(r"<artifactId>([^<]+)</artifactId>", search)
        if m:
            classes = parent / "target" / "classes"
            if classes.is_dir():
                modules[m.group(1)] = classes
        for child in re.findall(r"<module>([^<]+)</module>", content):
            scan(parent / child)

    scan(MAGE_ROOT)
    _reactor_cache[MAGE_ROOT] = modules
    return modules


def _replace_reactor_jars(dep_classpath: str) -> str:
    """Swap ~/.m2 reactor JARs for fresh target/classes to avoid stale-JAR bugs."""
    reactor = _reactor_modules()
    if not reactor:
        return dep_classpath
    out = []
    for entry in dep_classpath.split(":"):
        replaced = False
        for artifact_id, classes_dir in reactor.items():
            if entry.endswith(".jar") and f"/org/mage/{artifact_id}/" in entry:
                out.append(str(classes_dir))
                replaced = True
                break
        if not replaced:
            out.append(entry)
    return ":".join(out)


def engine_version() -> str:
    """The vendored XMage version from mage-bench's root pom (e.g. 1.4.61)."""
    pom = MAGE_ROOT / "pom.xml"
    if pom.exists():
        m = re.search(r"<version>(\d+\.\d+\.\d+)</version>", pom.read_text(errors="replace"))
        if m:
            return m.group(1)
    return "unknown"


def engine_pin() -> str:
    """The fork commit the engine was built from (engine/mage-bench.pin —
    shipped next to the checkout in the image), else the checkout's HEAD.
    Recorded on every game: a resume needs the same engine."""
    pin = MAGE_ROOT.parent / "mage-bench.pin"
    if pin.exists():
        return pin.read_text().strip()
    head = MAGE_ROOT / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            return (MAGE_ROOT / ".git" / ref[5:]).read_text().strip()
        return ref
    except OSError:
        return "unknown"


def compute_classpath(module: str) -> str:
    """Classpath for a module (module target/classes + deps), cached on disk.

    First call per module runs `mvn dependency:build-classpath` (slow, ~seconds);
    subsequent calls read the cached file, so it's paid once per install.
    """
    if module in _classpath_cache:
        return _classpath_cache[module]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Keyed by the engine version so a refreshed XMage (new jar versions in
    # ~/.m2) never runs on a stale dependency list.
    cache_file = CACHE_DIR / f"{module}-{engine_version()}.deps.txt"
    module_dir = MAGE_ROOT / module
    shipped = module_dir / "target" / "classpath.txt"  # written at image build time: no Maven at runtime
    if not cache_file.exists() and shipped.exists():
        cache_file.write_text(shipped.read_text())
    if not cache_file.exists():
        out_file = module_dir / "target" / "classpath.txt"
        result = subprocess.run(
            [str(MAVEN_BIN / "mvn"), "-q", "dependency:build-classpath", f"-Dmdep.outputFile={out_file}"],
            cwd=module_dir,
            capture_output=True,
            text=True,
            env=_mage_env(),
            check=False,
        )
        assert result.returncode == 0, f"classpath build failed for {module}: {result.stderr[-500:]}"
        cache_file.write_text(out_file.read_text())
    dep_classpath = _replace_reactor_jars(cache_file.read_text().strip())
    classpath = f"{module_dir / 'target' / 'classes'}:{dep_classpath}"
    _classpath_cache[module] = classpath
    return classpath


def java_cmd(module: str, main_class: str, props: dict[str, str], max_heap: str) -> list[str]:
    """A direct `java -cp … main_class` command with system properties."""
    cmd = ["java", JVM_OPENS, f"-Xmx{max_heap}"]
    cmd += [f"-D{k}={v}" for k, v in props.items()]
    cmd += ["-cp", compute_classpath(module), main_class]
    return cmd


def write_server_config(dest: Path, port: int) -> Path:
    """XMage server config with our port + a human-friendly idle timeout."""
    tree = ET.parse(MAGE_ROOT / "Mage.Server" / "config" / "config.xml")
    server = tree.getroot().find("server")
    assert server is not None, "config.xml missing <server>"
    server.set("port", str(port))
    server.set("secondaryBindPort", str(port + 8))
    server.set("serverAddress", "127.0.0.1")  # only our own bridges/observers talk to the engine
    server.set("maxSecondsIdle", str(SERVER_IDLE_SECONDS))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dest)
    return dest


async def wait_port(host: str, port: int, timeout: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            _, writer = await asyncio.open_connection(host, port)
            writer.close()
            return
        except OSError:
            if loop.time() > deadline:
                raise TimeoutError(f"port {port} not ready after {timeout}s") from None
            await asyncio.sleep(0.5)


def free_port(start: int) -> int:
    import socket

    for port in range(start, start + 200):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("no free port")


async def ensure_display(data_dir: Path) -> asyncio.subprocess.Process | None:
    """Headless box: start one shared Xvfb and export DISPLAY for every child
    JVM (observers need a display). One server instead of xvfb-run per JVM,
    which leaked an Xvfb every time a wrapper was killed."""
    import shutil

    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return None
    xvfb = shutil.which("Xvfb")
    if xvfb is None:
        return None
    display = f":{200 + os.getpid() % 700}"  # per-server display number
    data_dir.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        xvfb,
        display,
        "-screen",
        "0",
        "1920x1080x24",
        "-nolisten",
        "tcp",
        stdout=(data_dir / "xvfb.log").open("ab"),
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    await asyncio.sleep(0.8)
    os.environ["DISPLAY"] = display
    logger.info("Shared Xvfb on %s", display)
    return proc


class XMageServer:
    """One long-lived XMage server, shared by all games (started at app startup)."""

    def __init__(self, data_dir: Path, pool: bool = True):
        self.data_dir = data_dir
        self.want_pool = pool  # prewarm boots the engine for its card DB only
        self.host = "127.0.0.1"
        self.port = 0
        self._proc: asyncio.subprocess.Process | None = None
        self._starting = False
        self._log = None
        self.pool: WarmPool | None = None
        self._xvfb: asyncio.subprocess.Process | None = None
        self.started_at: float | None = None  # epoch of the last successful boot
        self.restarts = 0  # boots after the first (the watchdog's doing)

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def exited(self) -> bool:
        """The JVM was started and is gone (what the watchdog restarts)."""
        return self._proc is not None and self._proc.returncode is not None

    def info(self) -> dict:
        """For the health page: process facts the status pill doesn't show."""
        return {
            "running": self.running,
            "starting": self.starting,
            "pid": self._proc.pid if self._proc is not None else None,
            "returncode": self._proc.returncode if self._proc is not None else None,
            "port": self.port,
            "started_at": self.started_at,
            "uptime_s": round(time.time() - self.started_at) if self.started_at and self.running else None,
            "restarts": self.restarts,
            "heap": {"server": HEAP_SERVER, "observer": HEAP_OBSERVER, "bridge": HEAP_BRIDGE},
            "pool": self.pool.info() if self.pool is not None else None,
        }

    @property
    def starting(self) -> bool:
        """start() has begun and hasn't reported ready yet (boot in progress)."""
        return self._starting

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
            # A restart (the watchdog's): the old pool's JVMs were logged in to
            # the dead server and would sit there forever.
            self.restarts += 1
            if self.pool is not None:
                await self.pool.stop()
                self.pool = None
        self.port = free_port(17171)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        config = write_server_config(self.data_dir / "server_config.xml", self.port)
        cmd = java_cmd(
            "Mage.Server",
            "mage.server.Main",
            {"xmage.config.path": str(config)},
            max_heap=HEAP_SERVER,
        )
        self._log = (self.data_dir / "xmage-server.log").open("ab")
        logger.info("Starting shared XMage server on port %d", self.port)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(MAGE_ROOT / "Mage.Server"),
            env=_mage_env(),
            stdout=self._log,
            stderr=self._log,
            start_new_session=True,
        )
        await wait_port(self.host, self.port, 300)
        self.started_at = time.time()
        log_event(logger, "engine.ready", port=self.port, pid=self._proc.pid, restarts=self.restarts)
        self._xvfb = await ensure_display(self.data_dir)
        if self.want_pool:
            self.pool = WarmPool(self.host, self.port, self.data_dir / "warm", _mage_env())
            self.pool.start()

    async def stop(self) -> None:
        if self.pool is not None:
            await self.pool.stop()
        if self._xvfb is not None and self._xvfb.returncode is None:
            self._xvfb.terminate()
        if self._proc is not None and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(os.getpgid(self._proc.pid), 15)
        if self._log is not None:
            self._log.close()


# ---------------------------------------------------------------------------
# Warm pool: pre-started observer + human-bridge JVMs so a new game doesn't pay
# their boot + card-DB load (~13s + ~5s). The observer runs in keepAlive mode
# (tables created by a JSON line on stdin, readiness via its health server);
# the bridge in keepAlive mode joins a table on demand via the join_table MCP
# tool. Each warm process serves exactly one game; the pool refills itself.
# ---------------------------------------------------------------------------


class WarmObserver:
    def __init__(self, proc: asyncio.subprocess.Process, health_port: int, username: str, log_path: Path):
        self.proc = proc
        self.health_port = health_port
        self.username = username
        self.log_path = log_path

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def wait_ready(self, timeout: float = 180) -> None:
        import httpx

        # The health server binds during JVM startup; wait for the socket, then
        # long-poll until the lobby (server connection) is initialized.
        await wait_port("127.0.0.1", self.health_port, timeout)
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout + 5, read=timeout + 5)) as client:
            r = await client.get(f"http://127.0.0.1:{self.health_port}/health", params={"timeout": int(timeout)})
            assert r.status_code == 200, f"warm observer not ready: {r.text}"

    async def create_table(
        self,
        game_dir: Path,
        players_config: dict,
        timeout: float = 240,
        game_seed: int | None = None,
        replay_from: Path | None = None,
    ) -> str:
        """Ask the observer to create + auto-start a table; returns its id.
        `game_seed` seeds the engine RNG for this game (GameOptions.gameSeed);
        `replay_from` names a recorded engine log whose decisions the server's
        replay feeder answers first — seed-based resume (docs/save-resume.md)."""
        import httpx

        assert self.proc.stdin is not None
        cmd = json.dumps(
            {
                "gameDir": str(game_dir),
                "playersConfig": players_config,
                **({"gameSeed": game_seed} if game_seed is not None else {}),
                **({"replayFrom": str(replay_from)} if replay_from is not None else {}),
            }
        )
        self.proc.stdin.write((cmd + "\n").encode())
        await self.proc.stdin.drain()
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout + 5, read=timeout + 5)) as client:
            r = await client.post(
                f"http://127.0.0.1:{self.health_port}/wait-for-ready",
                json={"gameDir": str(game_dir), "timeout": int(timeout)},
            )
            body = r.json()
            assert body.get("ready") and body.get("tableId"), f"observer table creation failed: {body}"
            return str(body["tableId"])

    async def end_table(self) -> None:
        """Tell the engine the game is over: the observer removes the table it
        created, which ends the match. Without this an abandoned game's CPU
        players keep playing each other on the shared JVM (docs/game-runtime.md)."""
        if self.proc.stdin is None or not self.alive:
            return
        try:
            self.proc.stdin.write((json.dumps({"command": "end_table"}) + "\n").encode())
            await asyncio.wait_for(self.proc.stdin.drain(), 2.0)
            await asyncio.sleep(0.5)  # let the JVM send removeTable before it is killed
        except (OSError, TimeoutError, asyncio.CancelledError):
            pass


class WarmBridge:
    def __init__(
        self, proc: asyncio.subprocess.Process, mcp_port: int, username: str, log_path: Path, state_path: Path
    ):
        self.proc = proc
        self.mcp_port = mcp_port
        self.username = username
        self.log_path = log_path
        # Every board change the bridge sees, appended as JSONL (BridgeStateLog).
        self.state_path = state_path

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def wait_ready(self, timeout: float = 180) -> None:
        await wait_port("127.0.0.1", self.mcp_port, timeout)


class WarmPool:
    """One idle observer and one idle human bridge, replaced as they're used."""

    def __init__(self, host: str, port: int, data_dir: Path, env: dict, *, size: int = 1):
        self.host, self.port = host, port
        self.data_dir = data_dir
        self.env = env
        self.size = size
        self.observers: list[WarmObserver] = []
        self.bridges: list[WarmBridge] = []
        self.ai_bridges: list[WarmBridge] = []
        self.ai_size = int(os.environ.get("FULLPOD_WARM_AI_BRIDGES", "2")) if llm_enabled() else 0
        self._tasks: set[asyncio.Task] = set()
        self._n = 0
        # Concurrent spawns must not all pick the same "free" port before any
        # JVM has bound it: hand ports out from a moving cursor.
        self._port_cursor = {"mcp": 19100, "health": 19600}
        # Health: a game that found the pool empty paid a cold spawn ("starved").
        self.cold_spawns = 0
        self.last_cold_spawn: float | None = None
        self.last_spawn: float | None = None
        self.spawning = 0  # spawns in flight (fills + cold)
        self.spawn_failures = 0

    def info(self) -> dict:
        return {
            "observers": sum(1 for o in self.observers if o.alive),
            "bridges": sum(1 for b in self.bridges if b.alive),
            "ai_bridges": sum(1 for b in self.ai_bridges if b.alive),
            "size": self.size,
            "ai_size": self.ai_size,
            "spawning": self.spawning,
            "last_spawn": self.last_spawn,
            "cold_spawns": self.cold_spawns,
            "last_cold_spawn": self.last_cold_spawn,
            "spawn_failures": self.spawn_failures,
            "ready": self.ready,
        }

    # ---- spawning ----

    def _tag(self) -> str:
        # Monotone and zero-padded: bridges are handed out FIFO, so within a
        # role the name order is the acquisition order — the seat order. The
        # engine's replay feeder maps a record's players to a resumed game's
        # by name order (docs/save-resume.md), which is what makes that hold.
        self._n += 1
        return f"{self._n:04d}-{os.urandom(2).hex()}"

    def _next_port(self, kind: str) -> int:
        port = free_port(self._port_cursor[kind])
        self._port_cursor[kind] = port + 1
        return port

    def _log(self, name: str):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return (self.data_dir / f"{name}.log").open("ab")

    async def spawn_observer(self) -> WarmObserver:
        from fullpod_server.xmage_game import XMageGame  # xvfb wrapper

        tag = self._tag()
        username = f"spec-{tag}"
        health_port = self._next_port("health")
        # No xmage.aiPuppeteer.autoStart here: in keepAlive mode tables come
        # from stdin commands; auto-start would build a default 4-bot table
        # from a missing config and exit (seen: "AI puppeteer decks not found").
        props = {
            "sun.java2d.xrender": "true",
            "xmage.observer.noWindow": "true",
            "xmage.observer.keepAlive": "true",
            "xmage.observer.healthPort": str(health_port),
            "xmage.aiPuppeteer.autoConnect": "true",
            "xmage.aiPuppeteer.disableWhatsNew": "true",
            "xmage.aiPuppeteer.server": self.host,
            "xmage.aiPuppeteer.port": str(self.port),
            "xmage.aiPuppeteer.user": username,
            "xmage.aiPuppeteer.password": "",
        }
        env = dict(self.env)
        env.update(
            {
                "XMAGE_AI_PUPPETEER": "1",
                "XMAGE_AI_PUPPETEER_USER": username,
                "XMAGE_AI_PUPPETEER_PASSWORD": "",
                "XMAGE_AI_PUPPETEER_SERVER": self.host,
                "XMAGE_AI_PUPPETEER_PORT": str(self.port),
                "XMAGE_AI_PUPPETEER_DISABLE_WHATS_NEW": "1",
            }
        )
        cmd = XMageGame._maybe_xvfb(
            java_cmd("Mage.Client.Observer", "mage.client.observer.ObserverMain", props, max_heap=HEAP_OBSERVER)
        )
        log_path = self.data_dir / f"observer-{tag}.log"
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(MAGE_ROOT / "Mage.Client.Observer"),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=self._log(f"observer-{tag}"),
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        obs = WarmObserver(proc, health_port, username, log_path)
        t0 = time.time()
        self.spawning += 1
        try:
            await obs.wait_ready()
        except BaseException:
            self.spawn_failures += 1
            raise
        finally:
            self.spawning -= 1
        self.last_spawn = time.time()
        log_event(logger, "pool.spawned", kind="observer", user=username, seconds=round(time.time() - t0, 1))
        return obs

    async def spawn_bridge(self, role: str = "You") -> WarmBridge:
        tag = self._tag()
        username = f"{role}-{tag}"
        mcp_port = self._next_port("mcp")
        props = {
            "xmage.bridge.server": self.host,
            "xmage.bridge.port": str(self.port),
            "xmage.bridge.mcpPort": str(mcp_port),
            "xmage.bridge.username": username,
            "xmage.bridge.keepAlive": "true",
            "xmage.bridge.maxInteractionsPerTurn": "500",
            "xmage.bridge.stateLog": str(self.data_dir / f"bridge-{tag}-state.jsonl"),
        }
        cmd = java_cmd("Mage.Client.Bridge", "mage.client.bridge.BridgeClient", props, max_heap=HEAP_BRIDGE)
        log_path = self.data_dir / f"bridge-{tag}.log"
        state_path = self.data_dir / f"bridge-{tag}-state.jsonl"
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(MAGE_ROOT / "Mage.Client.Bridge"),
            env=self.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=self._log(f"bridge-{tag}"),
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        bridge = WarmBridge(proc, mcp_port, username, log_path, state_path)
        t0 = time.time()
        self.spawning += 1
        try:
            await bridge.wait_ready()
        except BaseException:
            self.spawn_failures += 1
            raise
        finally:
            self.spawning -= 1
        self.last_spawn = time.time()
        log_event(logger, "pool.spawned", kind=f"bridge:{role}", user=username, seconds=round(time.time() - t0, 1))
        return bridge

    # ---- pool bookkeeping (spawners injectable for tests) ----

    def _track(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _fill_observer(self) -> None:
        try:
            self.observers.append(await self.spawn_observer())
        except Exception:
            logger.exception("warm observer spawn failed")

    async def _fill_bridge(self) -> None:
        try:
            self.bridges.append(await self.spawn_bridge())
        except Exception:
            logger.exception("warm bridge spawn failed")

    async def _fill_ai_bridge(self) -> None:
        try:
            self.ai_bridges.append(await self.spawn_bridge("AI"))
        except Exception:
            logger.exception("warm AI bridge spawn failed")

    def start(self) -> None:
        """Begin filling the pool in the background."""
        for _ in range(self.size):
            self._track(self._fill_observer())
            self._track(self._fill_bridge())
        for _ in range(self.ai_size):
            self._track(self._fill_ai_bridge())

    def reserve_bridges(self, n: int) -> int:
        """A table with `n` human seats is forming: have that many idle human
        bridges ready so the start doesn't pay a cold JVM boot per guest.
        Counts bridges idle or already spawning; returns how many it started."""
        idle = sum(1 for b in self.bridges if b.alive)
        pending = sum(1 for t in self._tasks if t.get_name() == "fill-bridge" and not t.done())
        started = 0
        while idle + pending + started < n:
            self._track(self._fill_bridge()).set_name("fill-bridge")
            started += 1
        if started:
            log_event(logger, "pool.reserve", bridges=n, spawned=started)
        return started

    @property
    def ready(self) -> bool:
        """A game can start without waiting on a spawn."""
        return any(o.alive for o in self.observers) and any(b.alive for b in self.bridges)

    def _cold(self, kind: str) -> None:
        self.cold_spawns += 1
        self.last_cold_spawn = time.time()
        log_event(logger, "pool.starved", logging.WARNING, kind=kind, cold_spawns=self.cold_spawns)

    async def acquire_observer(self) -> WarmObserver:
        """A ready observer (spawned on demand if the pool is empty); refills behind it."""
        self.observers = [o for o in self.observers if o.alive]
        if self.observers:
            obs = self.observers.pop(0)
            log_event(logger, "pool.take", kind="observer", user=getattr(obs, "username", None))
        else:
            self._cold("observer")
            obs = await self.spawn_observer()
        self._track(self._fill_observer())
        return obs

    async def acquire_bridge(self) -> WarmBridge:
        self.bridges = [b for b in self.bridges if b.alive]
        if self.bridges:
            bridge = self.bridges.pop(0)
            log_event(logger, "pool.take", kind="bridge:You", user=getattr(bridge, "username", None))
        else:
            self._cold("bridge:You")
            bridge = await self.spawn_bridge()
        self._track(self._fill_bridge())
        return bridge

    async def acquire_ai_bridge(self) -> WarmBridge:
        """A ready bridge for an AI pilot to attach to (pilot --bridge-url)."""
        self.ai_bridges = [b for b in self.ai_bridges if b.alive]
        if self.ai_bridges:
            bridge = self.ai_bridges.pop(0)
            log_event(logger, "pool.take", kind="bridge:AI", user=getattr(bridge, "username", None))
        else:
            self._cold("bridge:AI")
            bridge = await self.spawn_bridge("AI")
        self._track(self._fill_ai_bridge())
        return bridge

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for proc in [o.proc for o in self.observers] + [b.proc for b in self.bridges + self.ai_bridges]:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(os.getpgid(proc.pid), 15)
        self.observers.clear()
        self.bridges.clear()
        self.ai_bridges.clear()
