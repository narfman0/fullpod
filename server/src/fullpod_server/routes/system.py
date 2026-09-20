"""`/api/status` for the client, `/healthz` for the platform, and the
`/ws/keepalive` the app dials itself to hold its box up while a game runs
(`keepalive.py`)."""

from __future__ import annotations

import asyncio
import json
import secrets

from fastapi import APIRouter, Response, WebSocket, WebSocketDisconnect

from fullpod_server import shapes as S
from fullpod_server.deps import Svc, ws_services

router = APIRouter()


@router.websocket("/ws/keepalive")
async def keepalive_socket(ws: WebSocket, token: str = "") -> None:
    """Held open by this process, through the platform's proxy, while a game
    is live — so the proxy sees a connection and does not stop the machine.
    The token is the one this process minted at boot: anyone else is
    accepted and then closed 4403 (a close before accept reaches a client as
    a bare 1006). Answers `ping` with `pong` like the game socket, and
    otherwise just waits for the other end to go."""
    svc = ws_services(ws)
    await ws.accept()
    if not token or not secrets.compare_digest(token, svc.keepalive.token):
        await ws.close(code=4403, reason="not this box's keepalive")
        return
    try:
        while True:
            raw = await ws.receive_text()
            if json.loads(raw).get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        return


@router.get("/api/status")
async def status(svc: Svc) -> S.ServerStatus:
    return svc.status()


@router.get("/api/changelog")
async def changelog(svc: Svc) -> S.ChangelogView:
    """Public, like `/api/status`: the last few promotions, newest first, for
    the lobby's "what's new" pip (`docs/changelog.md`)."""
    return {"entries": await asyncio.to_thread(svc.changelog.list)}


@router.get("/healthz")
async def healthz(svc: Svc, response: Response) -> S.ServerStatus:
    """Liveness for the platform check, not engine readiness.

    200 while the pool is still filling ("warming"): the app serves the
    lobby fine, and the client polls /api/status for the "Warming up the
    engine…" pill. Failing the check during warmup only makes the proxy
    serve errors to a box that is coming up — and Fly clamps our 180s
    grace period to 60s, which a cold start can get close to. 503 is
    reserved for "down": the engine process is gone, which a restart may
    actually fix.
    """
    s = svc.status()
    response.status_code = 503 if s["engine"] == "down" else 200
    return s
