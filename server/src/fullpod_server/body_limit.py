"""A ceiling on every HTTP request body (#118), before anything reads it.

Nothing else bounds a body: FastAPI reads whatever arrives, and a body that
validates lands in a user row or a deck that every later request reads again
(`user_or_none` reads the user row on each request, people search reads every
row). The models cap their own fields (`models.py`); this is the floor under
all of them, public routes included.

The largest body the product sends is a builder save of a full deck: 100
lines and a 100-card considering list, each with two image URLs and tags,
plus a gameplan of up to `MAX_PLAN_CHARS` — about 105 KB, and about 230 KB
with both lists at their 250-line cap. A problem report (30 console lines
of 500 characters) or a Moxfield export pasted whole is a fraction of that.
`MAX_BODY_BYTES` leaves room over all of them; no route needs more.

A body that declares a larger `Content-Length` is refused at once; one that
does not (chunked) is read up to the cap and refused the moment it passes
it. Either way the answer is 413 and the route never runs."""

from __future__ import annotations

import json

MAX_BODY_BYTES = 512 * 1024


async def _too_large(send) -> None:
    body = json.dumps({"detail": f"request body over {MAX_BODY_BYTES // 1024} KB"}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BodyLimit:
    """ASGI middleware: HTTP bodies over `limit` bytes get a 413."""

    def __init__(self, app, limit: int = MAX_BODY_BYTES):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers") or ():
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = -1
                if declared > self.limit:
                    return await _too_large(send)
        # Read the body here, up to the cap, and replay it to the route: a
        # chunked body has no length to check up front.
        buffered: list[dict] = []
        size = 0
        while True:
            message = await receive()
            buffered.append(message)
            if message["type"] != "http.request":
                break
            size += len(message.get("body") or b"")
            if size > self.limit:
                return await _too_large(send)
            if not message.get("more_body"):
                break

        async def replay():
            return buffered.pop(0) if buffered else await receive()

        return await self.app(scope, replay, send)
