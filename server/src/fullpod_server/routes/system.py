"""`/api/status` for the client and `/healthz` for the platform."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response

from fullpod_server import shapes as S
from fullpod_server.deps import Svc

router = APIRouter()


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
