"""FlowPilot local API and compiled browser editor."""

import json
import os
import re
import sqlite3
from pathlib import Path
from time import monotonic_ns

import anyio
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

import engine
import providers
import storage

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
MAX_BODY = 2 * 1024 * 1024
LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?")


class LocalOnly:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            host = headers.get("host", "").lower()
            match = LOCAL_HOST.fullmatch(host)
            origins = headers.getlist("origin")
            peer = scope.get("client")
            if (not match or int(match[1] or 0) > 65535
                    or len(headers.getlist("host")) != 1
                    or (origins and origins != [f"{scope['scheme']}://{host}"])
                    or (peer and peer[0] not in ("127.0.0.1", "::1", "testclient")
                        and os.getenv("FLOWPILOT_CONTAINER") != "1")):
                return await Response(status_code=403)(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(LocalOnly)


async def validated(request, *, run=False):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(422, "Expected application/json")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(422, "Request exceeds 2 MiB")
        raw.extend(chunk)
    try:
        graph = json.loads(raw.decode("utf-8"))
        text = ""
        if run:
            if not isinstance(graph, dict) or graph.keys() != {"graph", "input"}:
                raise ValueError
            graph, text = graph["graph"], graph["input"]
            if not isinstance(text, str) or len(text) > 4000:
                raise ValueError
        engine.validate(graph)
        graph["name"] = graph["name"].strip()
        # Reject unpaired surrogates before any model or SQLite interaction.
        json.dumps([graph, text], ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(422, "Invalid workflow or input") from None
    return graph, text


async def persist(operation, *args):
    try:
        return await run_in_threadpool(operation, *args)
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Local history unavailable") from None


@app.get("/api/info")
async def info():
    try:
        return JSONResponse({"provider": providers.selected()}, headers={"Cache-Control": "no-store"})
    except RuntimeError:
        raise HTTPException(503, "Invalid provider configuration") from None


@app.post("/api/workflows")
async def save_workflow(request: Request):
    graph, _ = await validated(request)
    return await persist(storage.save_workflow, graph)


@app.get("/api/workflows")
async def workflows():
    return await persist(storage.workflows)


@app.get("/api/runs")
async def runs():
    return await persist(storage.runs)


class RunStream(Response):
    """Send with backpressure; cancel the engine even during a slow model call."""

    def __init__(self, graph, text):
        super().__init__(media_type="text/event-stream", headers={
            "Cache-Control": "no-store", "X-Accel-Buffering": "no",
        })
        del self.headers["content-length"]
        self.graph, self.text = graph, text

    async def __call__(self, scope, receive, send):
        writer = anyio.Lock()  # Independent branches can emit concurrently.
        events = []

        async def emit(event):
            body = f"data: {json.dumps(event)}\n\n".encode()
            try:
                async with writer:
                    await send({"type": "http.response.body", "body": body, "more_body": True})
                    if "node" in event:
                        events.append(event)
            except OSError:
                group.cancel_scope.cancel()
            await anyio.sleep(0)

        async def disconnect():
            while (await receive())["type"] != "http.disconnect":
                pass
            group.cancel_scope.cancel()

        await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
        async with anyio.create_task_group() as group:
            group.start_soon(disconnect)
            started = monotonic_ns()
            try:
                output = await engine.execute(self.graph, self.text, providers.complete, emit, timed=True)
                event = {"status": "complete", "value": output}
            except providers.RetrievalError as exc:
                output = ""
                event = {"status": "failed", "message": str(exc)}
            except Exception:
                output = ""
                event = {"status": "failed", "message": "Workflow execution failed"}
            duration_ms = (monotonic_ns() - started) // 1_000_000
            try:
                run_id = await persist(storage.save_run, self.graph["name"], event["status"], output,
                                       events, duration_ms)
                if event["status"] == "complete":
                    event["run_id"] = run_id
            except HTTPException:
                event = {"status": "failed", "message": "Could not save run history"}
            await emit(event)
            await send({"type": "http.response.body", "body": b""})
            group.cancel_scope.cancel()


@app.post("/api/run")
async def run(request: Request):
    return RunStream(*await validated(request, run=True))


docs = Path(__file__).with_name("docs")
if docs.is_dir():
    app.mount("/", StaticFiles(directory=docs, html=True))
