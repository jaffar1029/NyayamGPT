"""Bound actual bytes (including chunked requests) before JSON/multipart parsing."""
from starlette.responses import JSONResponse


class BodyLimit:
    def __init__(self, app, limit=32768):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PATCH", "PUT", "DELETE"}:
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(body) + len(chunk) > self.limit:
                response = JSONResponse({"detail": "Request exceeds 32 KiB"}, status_code=413)
                return await response(scope, receive, send)
            body.extend(chunk)
            if not event.get("more_body"):
                break

        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
