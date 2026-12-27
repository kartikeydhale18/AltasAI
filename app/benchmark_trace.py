"""Opt-in metadata-only tracing for local benchmark runs."""
from contextvars import ContextVar
import hashlib
import json
import logging
import os
from pathlib import Path
from time import perf_counter, time_ns

from starlette.types import ASGIApp, Receive, Scope, Send

from app.schemas.common import MAX_OPEN_RESPONSE_BYTES

logger = logging.getLogger("uvicorn.error")


_details = ContextVar("benchmark_details", default=None)


def record(**metrics):
    fields = _details.get()
    if fields is not None:
        fields.update(metrics)


class BenchmarkTrace:
    def __init__(self, app: ASGIApp, directory: Path = Path("data")):
        self.app = app
        self.key = os.urandom(32)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"benchmark-{time_ns()}.jsonl"
        self.path.touch(mode=0o600, exist_ok=False)
        logger.info("Benchmark trace file %s", self.path)

    def tag(self, value):
        if isinstance(value, str):
            return hashlib.blake2s(value.encode(), key=self.key, digest_size=10).hexdigest()

    def summarize(self, request, response):
        fields = {key: self.tag(request[key]) for key in ("query", "url", "slice_id") if key in request}
        if "error" in response:
            fields["error"] = response["error"]["code"]
        if "warnings" in response:
            fields["warnings"] = [w["code"] for w in response["warnings"]]
        for name, key in (("results", "url"), ("outline", "slice_id")):
            if name in response:
                fields[name] = [self.tag(item[key]) for item in response[name]]
        if "content" in response:
            fields["content_chars"] = len(response["content"].strip())
            fields["kind"] = response["kind"]
        return fields

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["path"] not in {"/find", "/inspect", "/open"}:
            return await self.app(scope, receive, send)

        start = perf_counter()
        event = dict(endpoint=scope["path"], started_ns=time_ns(), status=None, bytes=0)
        token = _details.set(event)
        request, response = bytearray(), bytearray()

        async def read():
            message = await receive()
            chunk = message.get("body", b"")
            request.extend(chunk[:max(0, 65537 - len(request))])
            return message

        async def write(message):
            if message["type"] == "http.response.start":
                event["status"] = message["status"]
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                event["bytes"] += len(chunk)
                if event["bytes"] <= MAX_OPEN_RESPONSE_BYTES:
                    response.extend(chunk)
            await send(message)

        try:
            await self.app(scope, read, write)
        finally:
            _details.reset(token)
            event["ms"] = round((perf_counter() - start) * 1000)
            try:
                if len(request) > 65536 or len(response) != event["bytes"]:
                    raise ValueError
                body = json.loads(request)
                event.update(self.summarize(body, json.loads(response)))
                event.update(account_present=bool(body.get("account")), supplied=bool(body.get("source")))
            except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
                event["incomplete"] = True
            try:
                with self.path.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(event) + "\n")
            except OSError:
                logger.warning("Cannot write benchmark trace")
