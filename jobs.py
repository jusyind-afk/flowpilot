"""Shared validation and public representation for queued FlowPilot runs."""

import json
import os
from pathlib import Path
from threading import Lock

from leasequeue import Queue

import engine
import providers

MAX_ATTEMPTS = 3
FAILED = "Workflow execution failed"
MOCK_ONLY = "Queued jobs require FLOWPILOT_PROVIDER=mock"
_pool_lock = Lock()
_postgres = None


def open_queue():
    """SQLite opens per operation; share one lazy PostgreSQL pool per process."""
    global _postgres
    dsn = os.getenv("FLOWPILOT_QUEUE_DSN")
    with _pool_lock:
        if _postgres is not None:
            configured, queue = _postgres
            if dsn != configured:
                raise OSError("Restart before changing queue configuration")
            return queue
        if dsn is not None:
            if not dsn.strip():
                raise OSError("Empty queue DSN")
            try:
                from leasequeue.postgres import PostgresQueue
                queue = PostgresQueue(dsn)
            except (ImportError, OSError, ValueError):
                # Never expose driver diagnostics or redirect work to SQLite.
                raise OSError("PostgreSQL queue unavailable") from None
            _postgres = (dsn, queue)
            return queue
    path = Path(os.getenv("FLOWPILOT_QUEUE", "data/jobs.sqlite3")).resolve()
    if path.is_relative_to(Path(__file__).with_name("docs").resolve()):
        raise ValueError("Queue must be outside the static site")
    path.parent.mkdir(parents=True, exist_ok=True)
    return Queue(path)


def close_queue():
    """Called only after the API requests or worker slots have drained."""
    global _postgres
    with _pool_lock:
        if _postgres is not None:
            _, queue = _postgres
            _postgres = None
            queue.close()


def require_mock():
    if providers.selected() != "mock":
        raise RuntimeError(MOCK_ONLY)


def validate_payload(payload):
    if not isinstance(payload, dict) or payload.keys() != {"graph", "input"}:
        raise ValueError
    graph, text = payload["graph"], payload["input"]
    if not isinstance(text, str) or len(text) > 4000:
        raise ValueError
    engine.validate(graph)
    graph["name"] = graph["name"].strip()
    # Reject unpaired surrogates before any model or database interaction.
    json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return graph, text


def tick(event):
    # Like run history, never persist intermediate values, including the input node.
    return {k: event[k] for k in ("node", "status", "attempt", "elapsed_ms") if k in event}


def public(row):
    job = {k: row[k] for k in ("id", "state", "priority", "attempts", "max_attempts", "ready_at")}
    error = row["last_error"]
    job["last_error"] = error if error in (None, "lease expired") else FAILED
    job["result"] = None
    try:
        graph, _ = validate_payload(row["payload"])
    except (ValueError, RecursionError, OverflowError):
        job["name"] = "Invalid workflow"
        return job
    job["name"] = graph["name"]
    if row["state"] == "done" and row["result"] is not None:
        result = row["result"]
        job["result"] = {"output": result["output"], "duration_ms": result["duration_ms"],
                         "events": [tick(event) for event in result["events"]]}
    return job
