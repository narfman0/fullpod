"""Fast XMage process launching: precomputed classpaths + a shared server daemon.

Replaces `mvn exec:java` (Maven JVM boot + classpath resolve on every launch)
with direct `java -cp`, and hosts ONE long-lived XMage server for all games
instead of booting one per game. Measured startup was ~36s/game dominated by
4× (Maven + JVM + card-DB load); this removes Maven from the hot path and the
server boot + its card-DB load from every game after the first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

logger = logging.getLogger(__name__)

MAGE_ROOT = Path(os.environ.get("FULLPOD_MAGE_ROOT", str(Path.home() / "workspace/fullpod/spike/mage-bench")))
MAVEN_BIN = Path(os.environ.get("FULLPOD_MAVEN_BIN", str(Path.home() / "workspace/fullpod/tools/maven/bin")))
CACHE_DIR = Path(os.environ.get("FULLPOD_DATA_DIR", str(Path.home() / ".fullpod" / "games"))).parent / "classpath"
JVM_OPENS = "--add-opens=java.base/java.io=ALL-UNNAMED"
SERVER_IDLE_SECONDS = 3600  # override XMage's 300s human auto-concede

_classpath_cache: dict[str, str] = {}
_reactor_cache: dict[Path, dict[str, Path]] = {}


def _mage_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = f"{MAVEN_BIN}:{env['PATH']}"
    dotenv = MAGE_ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                env.setdefault(key.strip(), value.strip().strip("\"'"))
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


def compute_classpath(module: str) -> str:
    """Classpath for a module (module target/classes + deps), cached on disk.

    First call per module runs `mvn dependency:build-classpath` (slow, ~seconds);
    subsequent calls read the cached file, so it's paid once per install.
    """
    if module in _classpath_cache:
        return _classpath_cache[module]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{module}.deps.txt"
    module_dir = MAGE_ROOT / module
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


class XMageServer:
    """One long-lived XMage server, shared by all games (started at app startup)."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.host = "127.0.0.1"
        self.port = 0
        self._proc: asyncio.subprocess.Process | None = None
        self._log = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        if self.running:
            return
        self.port = free_port(17171)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        config = write_server_config(self.data_dir / "server_config.xml", self.port)
        cmd = java_cmd(
            "Mage.Server",
            "mage.server.Main",
            {"xmage.config.path": str(config)},
            max_heap="1024m",
        )
        self._log = (self.data_dir / "xmage-server.log").open("ab")
        logger.info("Starting shared XMage server on port %d", self.port)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(MAGE_ROOT / "Mage.Server"), env=_mage_env(),
            stdout=self._log, stderr=self._log, start_new_session=True,
        )
        await wait_port(self.host, self.port, 300)
        logger.info("Shared XMage server ready on port %d", self.port)

    async def stop(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), 15)
            except ProcessLookupError:
                pass
        if self._log is not None:
            self._log.close()
