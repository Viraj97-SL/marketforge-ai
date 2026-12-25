"""An ID for each API request: in the logs, in error replies and in X-Request-ID."""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bound_contextvars


def request_id_of(scope: MutableMapping[str, Any]) -> str:
    """The ID of this request. One is made if the middleware has not run."""
    state = scope.setdefault("state", {})
    return str(state.setdefault("request_id", uuid4().hex))


class RequestIdMiddleware:
    """
    Register it last, so that it is the outermost layer and covers every reply.

    The ID is always our own: one sent by the caller would end up in the logs.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = request_id_of(scope)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with bound_contextvars(request_id=request_id):
            await self.app(scope, receive, send_with_id)
