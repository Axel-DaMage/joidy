"""Request body size limit middleware (#2273).

Rejects oversized request bodies with ``413`` ahead of routing and JSON
parsing, closing the gap where a multi-GB body buffered through the whole
middleware stack before any validation saw it. Two enforcement paths:

- ``Content-Length`` present and above the cap: the header alone decides —
  the handler never runs and no body bytes are read.
- Missing/invalid ``Content-Length`` (``Transfer-Encoding: chunked``): the
  body is consumed in ASGI chunks and refused the moment the running total
  crosses the cap, so at most ``max_bytes`` is ever held in memory.

This is a pure ASGI middleware — not ``BaseHTTPMiddleware`` — because the
cap must intercept the ``receive`` channel: HTTP-level middleware can only
inspect the body after the downstream app has already materialized it.

The ``/upload`` routes are exempt: multipart uploads legitimately exceed this
cap and enforce their own ``upload_max_*_bytes`` limits via a streamed read
in ``routers/upload.py``.
"""

import logging
from collections.abc import Iterator

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)


class BodySizeLimitMiddleware:
    """Pure-ASGI middleware that rejects request bodies over ``max_bytes``."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        exempt_prefixes: tuple[str, ...] = ("/upload",),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.exempt_prefixes = exempt_prefixes

    def _is_exempt(self, scope: Scope) -> bool:
        """Segment-boundary prefix match — ``/upload`` exempts ``/upload/file``
        but never ``/uploads`` (the static mount) or ``/uploadish``."""
        path = scope.get("path", "")
        return any(path == p or path.startswith(p + "/") for p in self.exempt_prefixes)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        logger.info("[body-size] rejected oversized body on %s %s", scope.get("method", "?"), scope.get("path", "?"))
        response = JSONResponse(status_code=413, content={"detail": "Request body too large"})
        await response(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self._is_exempt(scope):
            await self.app(scope, receive, send)
            return

        # Fast path: a declared Content-Length above the cap rejects the
        # request on the header alone — the handler never runs and no body
        # bytes are consumed.
        content_length = Headers(scope=scope).get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = -1  # unparsable: fall through to the streaming check
            if declared > self.max_bytes:
                await self._reject(scope, receive, send)
                return
            if declared == 0:
                await self.app(scope, receive, send)
                return

        # Chunked or undeclared length: consume the body ourselves, counting
        # streamed bytes. The 413 fires the moment the running total crosses
        # the cap, so an oversized body is refused mid-stream without ever
        # holding more than ``max_bytes`` in memory.
        buffered: list[Message] = []
        received = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                # http.disconnect: the client went away — nothing to answer.
                return
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                await self._reject(scope, receive, send)
                return
            buffered.append(message)
            if not message.get("more_body", False):
                break

        # Replay the buffered body to the downstream app, then fall through to
        # the real channel for anything else (e.g. a late http.disconnect).
        pending: Iterator[Message] = iter(buffered)

        async def replay_receive() -> Message:
            try:
                return next(pending)
            except StopIteration:
                return await receive()

        await self.app(scope, replay_receive, send)
