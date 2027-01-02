"""FlowPilot local API and compiled browser editor."""

import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic_ns

import anyio
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from leasequeue import KeyConflict
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

import engine
import jobs
import providers
import storage


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        yield
    finally:
        await run_in_threadpool(jobs.close_queue)


app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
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


async def read_json(request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(422, "Expected application/json")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(422, "Request exceeds 2 MiB")
        raw.extend(chunk)
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(422, "Invalid workflow or input") from None


async def validated(request, *, run=False):
    body = await read_json(request)
    try:
        return jobs.validate_payload(body if run else {"graph": body, "input": ""})
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(422, "Invalid workflow or input") from None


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


async def queue_response(operation, *, headers=None):
    def perform():
        data = operation(jobs.open_queue())
        return JSONResponse(data, headers={"Cache-Control": "no-store", **(headers or {})})

    try:
        return await run_in_threadpool(perform)
    except (sqlite3.Error, OSError, ValueError, OverflowError):
        raise HTTPException(503, "Local queue unavailable") from None


@app.post("/api/jobs")
async def enqueue(request: Request):
    keys = request.headers.getlist("idempotency-key")
    if len(keys) > 1 or (keys and not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", keys[0])):
        raise HTTPException(422, "Invalid Idempotency-Key")
    key = keys[0] if keys else None
    body = await read_json(request)
    try:
        if not isinstance(body, dict):
            raise ValueError
        priority, delay = body.pop("priority", 0), body.pop("delay", 0)
        if type(priority) is not int or not -100 <= priority <= 100:
            raise ValueError
        if type(delay) is not int or not 0 <= delay <= 3600:
            raise ValueError
        jobs.validate_payload(body)
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(422, "Invalid job") from None
    try:
        jobs.require_mock()
    except RuntimeError:
        raise HTTPException(503, jobs.MOCK_ONLY) from None

    headers = {}

    def submit(queue):
        options = dict(priority=priority, delay=delay, max_attempts=jobs.MAX_ATTEMPTS)
        if key is None:
            job_id = queue.enqueue(body, **options)
        else:
            try:
                receipt = queue.enqueue_once(body, key="flowpilot:" + key, **options)
            except KeyConflict:
                raise HTTPException(409, "Key already used for a different job") from None
            job_id = receipt.id
            headers["Idempotency-Replayed"] = "true" if receipt.replayed else "false"
        return jobs.public(queue.get(job_id))

    return await queue_response(submit, headers=headers)


@app.get("/api/jobs")
async def recent_jobs():
    backend = 'PostgreSQL' if 'FLOWPILOT_QUEUE_DSN' in os.environ else 'SQLite'
    return await queue_response(lambda queue: [jobs.public(row) for row in queue.recent(limit=30)],
                                headers={'X-Queue-Backend': backend})


@app.api_route("/api/jobs/{job_id}", methods=["GET", "DELETE"])
async def job(request: Request, job_id: int):
    if not 1 <= job_id < 2**63:
        raise HTTPException(404, "Job not found")

    def lookup(queue):
        conflict = request.method == "DELETE" and not queue.cancel(job_id)
        row = queue.get(job_id)
        if row is None:
            raise HTTPException(404, "Job not found")
        if conflict:
            raise HTTPException(409, "Job is no longer pending")
        return jobs.public(row)

    return await queue_response(lookup)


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
