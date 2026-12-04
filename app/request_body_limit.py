"""Bound request bodies before FastAPI starts parsing or authenticating them."""

from tempfile import SpooledTemporaryFile

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Receive, Scope, Send

MIB = 1024 * 1024
DEFAULT_LIMIT = MIB
BUFFER_CHUNK = 64 * 1024


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, upload_route: BaseRoute, upload_limit: int):
        self.app = app
        self.upload_route = upload_route
        self.upload_limit = upload_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        match, _ = self.upload_route.matches(scope)
        if match is Match.NONE and scope["path"].endswith("/"):
            # Use the upload limit on the router's trailing-slash redirect too.
            redirect_scope = {**scope, "path": scope["path"].rstrip("/")}
            match, _ = self.upload_route.matches(redirect_scope)
        limit = self.upload_limit if match is Match.FULL else DEFAULT_LIMIT
        limit_text = str(limit)
        for length in Headers(scope=scope).getlist("content-length"):
            digits = length.strip().lstrip("0")
            if digits.isascii() and digits.isdecimal() and (
                len(digits) > len(limit_text)
                or (len(digits) == len(limit_text) and digits > limit_text)
            ):
                await self.reject(scope, receive, send)
                return

        # Validate the entire body before handing it off. Large bodies spill to disk
        # in a temporary file that is closed on rejection, disconnect, or cancellation.
        with SpooledTemporaryFile(max_size=BUFFER_CHUNK) as body:
            size = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                previous_size = size
                size += len(chunk)
                if size > limit:
                    await self.reject(scope, receive, send)
                    return
                if chunk:
                    if previous_size <= BUFFER_CHUNK < size:
                        await run_in_threadpool(body.rollover)
                    if size > BUFFER_CHUNK:
                        await run_in_threadpool(body.write, chunk)
                    else:
                        body.write(chunk)
                if not message.get("more_body", False):
                    break
            body.seek(0)

            remaining = size
            complete = False

            async def replay():
                nonlocal remaining, complete
                if complete:
                    return await receive()
                if size > BUFFER_CHUNK:
                    chunk = await run_in_threadpool(body.read, BUFFER_CHUNK)
                else:
                    chunk = body.read(BUFFER_CHUNK)
                remaining -= len(chunk)
                complete = remaining == 0
                if complete:
                    body.close()
                return {"type": "http.request", "body": chunk, "more_body": not complete}

            await self.app(scope, replay, send)

    @staticmethod
    async def reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse({"detail": "请求体超过大小限制。"}, status_code=413)
        await response(scope, receive, send)
