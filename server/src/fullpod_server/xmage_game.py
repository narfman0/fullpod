"""XMage-backed game driver: real rules-enforced Magic with you in seat 1.

Process topology per game (all children of this server, killed on shutdown):
  - XMage server        (mvn exec:java in Mage.Server, unique port)
  - Observer spectator  (headless; creates the table from players config and
                         writes game_events.jsonl / server_game_events.jsonl)
  - AI pilot            (magebench pilot CLI: Haiku via native adapter, cached)
    with its own bridge JVM
  - Human bridge        (Mage.Client.Bridge JVM; we drive it over JSON-RPC and
                         route each pending decision to the browser)

Engine events are tailed from server_game_events.jsonl into the event stream.
Sharp edges honored (from the integration notes): unique usernames, XMage's
300s idle auto-concede (maxSecondsIdle raised in our server config copy),
matchTimeLimit left unset for human games.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from fullpod_server.bridge_protocol import (
    action_args_for,
    decision_meta,
    is_empty_priority_window,
    is_game_over,
    label_for_choice,
    options_for,
    should_auto_pass,
    summarize_decision,
)
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.gameplan import (
    compose_system_prompt,
    entries_from_dck,
    get_or_generate,
)
from fullpod_server.xmage_launch import MAGE_ROOT, free_port, java_cmd, wait_port

logger = logging.getLogger(__name__)

HUMAN_SEAT = "You"
AI_SEAT = "Haiku Rival"


def _mage_env_with_key() -> dict[str, str]:
    from fullpod_server.xmage_launch import _mage_env

    env = _mage_env()
    assert env.get("ANTHROPIC_API_KEY"), "ANTHROPIC_API_KEY required (spike/mage-bench/.env)"
    return env


def _pick_decks(rng: random.Random) -> tuple[dict, dict]:
    """Two distinct commander precons: (human, ai) registry entries."""
    deck_dir = MAGE_ROOT / "data" / "decks" / "commander"
    paths = sorted(deck_dir.glob("*.json"))
    assert len(paths) >= 2, f"need at least two commander decks in {deck_dir}"
    human_path, ai_path = rng.sample(paths, 2)
    return json.loads(human_path.read_text()), json.loads(ai_path.read_text())


def commander_of(deck: dict) -> str | None:
    """Commander name from a deck record's dck lines ("SB: 1 [SET:NUM] Name")."""
    for line in deck.get("cards") or []:
        if line.startswith("SB:"):
            m = re.match(r"^SB:\s*\d+\s+(?:\[[^\]]*\]\s*)?(.+?)\s*$", line)
            if m:
                return m.group(1)
    return None


def ai_label(deck: dict) -> str:
    """The AI seat is named after what it's piloting: its commander, else the deck."""
    return commander_of(deck) or deck.get("name") or AI_SEAT


def _write_dck(game_dir: Path, name: str, cards: list[str]) -> Path:
    safe = name.replace(" ", "-").replace("'", "").replace("/", "-")
    path = game_dir / f"{safe}.dck"
    path.write_text("\n".join(cards) + "\n")
    return path


class BridgeClient:
    """Plain JSON-RPC-over-HTTP client for the bridge's MCP endpoint."""

    def __init__(self, mcp_port: int):
        self._url = f"http://127.0.0.1:{mcp_port}/mcp"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None))
        self._next_id = 0

    async def call(self, tool: str, arguments: dict | None = None) -> dict:
        self._next_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        }
        response = await self._client.post(self._url, json=payload)
        response.raise_for_status()
        body = response.json()
        assert "result" in body, f"bridge error for {tool}: {body}"
        return json.loads(body["result"]["content"][0]["text"])

    async def close(self) -> None:
        await self._client.aclose()


@dataclass
class XMageGame:
    stream: EventStream
    router: DecisionRouter
    game_dir: Path
    server_host: str
    server_port: int
    human_deck_dck: str | None = None
    human_deck_name: str | None = None
    # Card index (oracle text) for gameplan generation; None = pilot plays without a plan.
    card_index: object | None = None
    # AI seat deck override ({name, strategy, cards}); None = random precon.
    ai_deck: dict | None = None
    # Human display name (lobby setting); the seat id stays "You".
    player_name: str | None = None
    procs: list[asyncio.subprocess.Process] = field(default_factory=list)
    bridge: BridgeClient | None = None
    human_user: str = "You"
    ai_user: str = "AI"
    # Stops: False = Arena-style (main phases, blocks, EOT, non-empty stack);
    # True = ask at every priority window. Toggled live from the client.
    full_control: bool = False
    _display: dict = field(default_factory=dict)
    _engine_offset: int = 0
    _finished: bool = False
    _started: float = 0.0

    async def run(self) -> None:
        env = _mage_env_with_key()
        rng = random.Random()
        try:
            await self._run(env, rng)
        finally:
            await self._cleanup()

    @staticmethod
    def _maybe_xvfb(args: list[str]) -> list[str]:
        """Wrap a JVM launch in xvfb-run when headless (observer needs a display)."""
        import shutil

        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            return args
        xvfb = shutil.which("xvfb-run")
        assert xvfb is not None, "headless: install xvfb (dnf install xorg-x11-server-Xvfb)"
        return [xvfb, "--auto-servernum", "--server-args=-screen 0 1920x1080x24", *args]

    async def _spawn(self, name: str, args: list[str], cwd: Path, env: dict, maven_opts: str = "") -> asyncio.subprocess.Process:
        spawn_env = dict(env)
        if maven_opts:
            spawn_env["MAVEN_OPTS"] = maven_opts
        log = await asyncio.to_thread((self.game_dir / f"{name}.log").open, "ab")
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(cwd), env=spawn_env, stdout=log, stderr=log, start_new_session=True
        )
        self.procs.append(proc)
        return proc

    async def _run(self, env: dict, rng: random.Random) -> None:
        stream = self.stream
        host, port = self.server_host, self.server_port
        mcp_port = free_port(19100)
        # Per-game unique XMage usernames so a stray process from a prior game
        # can't collide with this one (duplicate usernames kick each other on
        # the shared server). Display labels stay clean via _display.
        suffix = self.game_dir.name[:6]
        self.human_user = f"You-{suffix}"
        self.ai_user = f"AI-{suffix}"
        started = asyncio.get_running_loop().time()

        human_deck, ai_deck = _pick_decks(rng)
        if self.ai_deck is not None:
            ai_deck = self.ai_deck
        # Display labels: engine usernames -> what people see. The AI is named
        # after its commander; the human after their chosen name.
        human_label = (self.player_name or "").strip()[:24] or HUMAN_SEAT
        self._display = {self.human_user: human_label, self.ai_user: ai_label(ai_deck)}
        seat_labels = {HUMAN_SEAT: human_label, AI_SEAT: ai_label(ai_deck)}
        # Use the player's chosen deck if provided, else a random precon.
        if self.human_deck_dck:
            human_name = self.human_deck_name or "Your deck"
            human_dck = self.game_dir / "human.dck"
            human_dck.write_text(self.human_deck_dck)
            human_strategy = ""
        else:
            human_name = human_deck["name"]
            human_dck = _write_dck(self.game_dir, human_deck["name"], human_deck["cards"])
            human_strategy = human_deck.get("strategy", "")
        ai_dck = _write_dck(self.game_dir, ai_deck["name"], ai_deck["cards"])

        await stream.append(
            "game.created",
            {
                "players": [HUMAN_SEAT, AI_SEAT],
                "mode": "xmage",
                "format": "Commander (1v1)",
                "seat_labels": seat_labels,
                "display": dict(self._display),
            },
        )
        await stream.append("seat.joined", {"deck": human_name, "strategy": human_strategy}, seat=HUMAN_SEAT)
        await stream.append(
            "seat.joined",
            {"deck": ai_deck["name"], "strategy": ai_deck.get("strategy", ""), "ai_deck_id": ai_deck.get("ai_deck_id")},
            seat=AI_SEAT,
        )

        # The AI's gameplan: cached per decklist, generated once (one Haiku call).
        # It becomes the pilot's system prompt suffix — the cached stable prefix.
        system_prompt_path: Path | None = None
        if self.card_index is not None:
            await stream.append("engine.message", {"text": f"Preparing the AI's gameplan for {ai_deck['name']}…"})
            try:
                entries = entries_from_dck(ai_deck["cards"])
                plan = await asyncio.to_thread(
                    get_or_generate, ai_deck["name"], entries, self.card_index.get, env["ANTHROPIC_API_KEY"]  # type: ignore[attr-defined]
                )
                default_prompt = (MAGE_ROOT / "puppeteer" / "prompts" / "default.md").read_text()
                system_prompt_path = self.game_dir / "ai-system-prompt.md"
                system_prompt_path.write_text(compose_system_prompt(default_prompt, ai_deck["name"], plan["plan"]))
                await stream.append(
                    "ai.gameplan",
                    {"deck": ai_deck["name"], "hash": plan["hash"], "cached": plan["cached"], "plan": plan["plan"]},
                    seat=AI_SEAT,
                )
            except Exception as exc:  # the game is the product: play on without a plan, loudly
                logger.exception("gameplan generation failed")
                await stream.append("error", {"message": f"AI gameplan unavailable ({type(exc).__name__}: {exc}); the AI plays without one"})
                system_prompt_path = None
        await stream.append("engine.message", {"text": "Creating table on the shared engine…"})

        # Observer: creates the table + writes the engine event stream. Headless
        # (noWindow) and launched directly via java -cp (no Maven in the hot path).
        players_config = json.dumps(
            {
                "players": [
                    {"type": "pilot", "name": self.human_user, "deck": str(human_dck)},
                    {"type": "pilot", "name": self.ai_user, "deck": str(ai_dck)},
                ],
                "gameType": "Commander Free For All",
                "deckType": "Variant Magic - Freeform Commander",
            }
        )
        # Unique observer username too: two concurrent games whose observers
        # both log in as "spectator" kick each other off the shared server.
        spectator = f"spec-{suffix}"
        observer_env = dict(env)
        observer_env.update(
            {
                "XMAGE_AI_PUPPETEER": "1",
                "XMAGE_AI_PUPPETEER_USER": spectator,
                "XMAGE_AI_PUPPETEER_PASSWORD": "",
                "XMAGE_AI_PUPPETEER_SERVER": host,
                "XMAGE_AI_PUPPETEER_PORT": str(port),
                "XMAGE_AI_PUPPETEER_DISABLE_WHATS_NEW": "1",
                "XMAGE_AI_PUPPETEER_PLAYERS_CONFIG": players_config,
            }
        )
        observer_cmd = java_cmd(
            "Mage.Client.Observer",
            "mage.client.observer.ObserverMain",
            {
                "sun.java2d.xrender": "true",
                "xmage.observer.noWindow": "true",
                "xmage.aiPuppeteer.autoConnect": "true",
                "xmage.aiPuppeteer.autoStart": "true",
                "xmage.aiPuppeteer.disableWhatsNew": "true",
                "xmage.aiPuppeteer.server": host,
                "xmage.aiPuppeteer.port": str(port),
                "xmage.aiPuppeteer.user": spectator,
                "xmage.aiPuppeteer.password": "",
                "xmage.observer.gameDir": str(self.game_dir),
            },
            max_heap="1536m",
        )
        await self._spawn("observer", self._maybe_xvfb(observer_cmd), MAGE_ROOT / "Mage.Client.Observer", observer_env)
        table_id = await self._await_table_id()
        await stream.append("engine.message", {"text": "Table up. Seating players…"})

        # AI pilot (spawns its own bridge JVM via the magebench CLI). Pin it to
        # this game's table_id so it never joins a stale table on the shared
        # server (that regressed startup to ~4 min).
        ai_pilot_cmd = [
            str(MAGE_ROOT / ".venv" / "bin" / "python"), "-m", "magebench.pilot.pilot",
            "--server", host, "--port", str(port),
            "--username", self.ai_user, "--project-root", str(MAGE_ROOT), "--deck", str(ai_dck),
            "--model", "claude-haiku-4-5", "--provider", "anthropic",
            "--game-dir", str(self.game_dir), "--cache-control", '{"type": "ephemeral"}',
        ]
        if table_id:
            ai_pilot_cmd += ["--table-id", table_id]
        if system_prompt_path is not None:
            ai_pilot_cmd += ["--system-prompt", system_prompt_path.read_text()]
        await self._spawn("ai-pilot", ai_pilot_cmd, MAGE_ROOT, env)

        # Human bridge: direct java -cp, pinned to this game's table_id.
        bridge_props = {
            "xmage.bridge.server": host,
            "xmage.bridge.port": str(port),
            "xmage.bridge.mcpPort": str(mcp_port),
            "xmage.bridge.username": self.human_user,
            "xmage.bridge.deck": str(human_dck),
            "xmage.bridge.maxInteractionsPerTurn": "500",
        }
        if table_id:
            bridge_props["xmage.bridge.tableId"] = table_id
        bridge_cmd = java_cmd("Mage.Client.Bridge", "mage.client.bridge.BridgeClient", bridge_props, max_heap="512m")
        await self._spawn("human-bridge", bridge_cmd, MAGE_ROOT / "Mage.Client.Bridge", env)
        await wait_port(host, mcp_port, 240)
        self.bridge = BridgeClient(mcp_port)

        tails = [asyncio.create_task(self._tail_engine_events()), asyncio.create_task(self._tail_pilot_log())]
        final: dict | None = None
        self._started = started
        try:
            final = await self._human_loop()
        finally:
            for t in tails:
                t.cancel()
            # The bridge reports game over before the engine's game_end line is
            # tailed; drain once more so the winner reaches the stream, and fall
            # back to the bridge's result if the engine never wrote one.
            with contextlib.suppress(Exception):
                await self._drain_engine_events()
            if final is not None and not self._finished:
                await self._emit_finished_from_bridge(final)

    async def _await_table_id(self) -> str | None:
        """Wait for the observer to create the table; return its id from the log."""
        path = self.game_dir / "observer.log"
        deadline = asyncio.get_running_loop().time() + 240
        pattern = re.compile(r"join table ([0-9a-f-]{36})")
        while True:
            if path.exists():
                content = await asyncio.to_thread(path.read_text, errors="replace")
                if "waiting for" in content:
                    m = pattern.search(content)
                    return m.group(1) if m else None
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("observer never created a table")
            await asyncio.sleep(1)

    async def _wait_for_log(self, name: str, needle: str, timeout: float) -> None:
        path = self.game_dir / name
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            if path.exists():
                content = await asyncio.to_thread(path.read_text, errors="replace")
                if needle in content:
                    return
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"{name}: never saw {needle!r}")
            await asyncio.sleep(2)

    async def _tail_engine_events(self) -> None:
        """Forward server_game_events.jsonl into the stream as it grows."""
        while True:
            await self._drain_engine_events()
            await asyncio.sleep(0.5)

    async def _drain_engine_events(self) -> None:
        """Forward every complete new line of the engine's event log."""
        path = self.game_dir / "server_game_events.jsonl"
        if not path.exists():
            return
        text = await asyncio.to_thread(path.read_text)
        for line in text[self._engine_offset :].splitlines(keepends=True):
            if not line.endswith("\n"):
                break
            self._engine_offset += len(line)
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            await self._forward_engine_event(raw)

    async def _emit_finished_from_bridge(self, result: dict) -> None:
        """game.finished from the bridge's own game-over result (no engine game_end seen)."""
        winner = result.get("winner")
        if result.get("player_dead") and not winner:
            text = "You lost"
        elif winner:
            text = f"Winner: {self._display.get(winner, winner)}"
        else:
            text = "Game over"
        self._finished = True
        await self.stream.append("game.finished", {"result": text, "source": "bridge"})

    async def _tail_pilot_log(self) -> None:
        """Surface the AI pilot's LLM failures in the game log. A silently
        failing pilot just passes every turn and looks like bad play."""
        path = self.game_dir / f"{self.ai_user}_llm.jsonl"
        offset = 0
        errors = 0
        while True:
            if path.exists():
                text = await asyncio.to_thread(path.read_text)
                for line in text[offset:].splitlines(keepends=True):
                    if not line.endswith("\n"):
                        break
                    offset += len(line)
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    etype = raw.get("type")
                    if etype == "llm_error":
                        errors += 1
                        # First failure loudly, then every 10th so a broken pilot stays visible without flooding.
                        if errors == 1 or errors % 10 == 0:
                            msg = str(raw.get("error_message", ""))[:200]
                            await self.stream.append(
                                "error", {"message": f"AI pilot LLM error #{errors}: {raw.get('error_type')}: {msg}"}
                            )
                    elif etype == "permanent_llm_failure":
                        await self.stream.append("error", {"message": f"AI pilot gave up: {raw.get('reason')}"})
                    elif etype == "auto_pilot_mode":
                        await self.stream.append(
                            "error", {"message": f"AI pilot switched to autopilot (passing everything): {raw.get('reason')}"}
                        )
            await asyncio.sleep(2)

    async def _forward_engine_event(self, raw: dict) -> None:
        etype = raw.get("type")
        if etype == "turn_change":
            actor = self._display.get(raw.get("active_player"), raw.get("active_player"))
            await self.stream.append("engine.message", {"text": f"— Turn {raw.get('turn')} ({actor}) —", "game_seq": raw.get("seq")})
        elif etype == "game_action":
            await self.stream.append("engine.message", {"text": raw.get("message", ""), "game_seq": raw.get("seq")})
        elif etype == "decision" and raw.get("player") == self.ai_user:
            response = raw.get("response") or {}
            label = response.get("name") or response.get("value") or response.get("type")
            await self.stream.append(
                "decision.taken",
                {"request_id": f"engine-{raw.get('seq')}", "choice": str(label), "label": str(label)},
                seat=AI_SEAT,
            )
        elif etype == "game_end":
            if self._finished:
                return
            self._finished = True
            winner = raw.get("winner")
            await self.stream.append(
                "game.finished",
                {
                    "result": f"Winner: {self._display.get(winner, winner)}",
                    "winner": self._display.get(winner, winner),
                    "life_totals": {self._display.get(k, k): v for k, v in (raw.get("life_totals") or {}).items()},
                },
            )

    async def _human_loop(self) -> dict:
        """Drive the human seat until the game ends; returns the final bridge result."""
        assert self.bridge is not None
        result = await self.bridge.call("pass_priority", {})
        # Startup metric for the always-hot-engine work: created -> first decision.
        elapsed = asyncio.get_running_loop().time() - self._started
        await self.stream.append("engine.message", {"text": f"Table ready in {elapsed:.0f}s", "setup_seconds": round(elapsed, 1)})
        while True:
            if is_game_over(result):
                return result
            if not result.get("action_pending"):
                result = await self.bridge.call("pass_priority", {})
                continue

            board = result.get("board")
            if board:
                await self.stream.append("board.state", {"board": board, "game_seq": result.get("game_seq")})
            # "Play instants and activated abilities?" with nothing castable:
            # answer it here so the player isn't asked at every step of every
            # turn. The board above still refreshes on each of these stops.
            if is_empty_priority_window(result) or should_auto_pass(result, self.human_user, self.full_control):
                result = await self.bridge.call("choose_action", {"choice": "no"})
                continue
            choice = await self.router.ask(
                HUMAN_SEAT,
                summarize_decision(result),
                options_for(result),
                meta=decision_meta(result),
                labeler=label_for_choice,
            )
            result = await self.bridge.call("choose_action", action_args_for(choice))
            if result.get("error"):
                note = f"Engine rejected that: {result['error']}"
                if result.get("retryable"):
                    await self.stream.append("engine.message", {"text": note})
                    result = await self.bridge.call("get_action_choices", {})
                else:
                    await self.stream.append("error", {"message": note})
                    result = await self.bridge.call("pass_priority", {})

    async def _cleanup(self) -> None:
        if self.bridge is not None:
            await self.bridge.close()
        for proc in self.procs:
            if proc.returncode is None:
                try:
                    os.killpg(os.getpgid(proc.pid), 15)
                except ProcessLookupError:
                    pass
        await asyncio.sleep(0)
