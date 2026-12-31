"""Local SQLite history. Each call owns its connection and transaction."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4


@contextmanager
def database():
    path = Path(os.getenv("FLOWPILOT_DB", "data/flowpilot.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL,
            graph TEXT NOT NULL, UNIQUE(name, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            output TEXT NOT NULL)""")
        # Legacy runs stay intact. Pruning a run also removes its optional trace.
        db.execute("""CREATE TABLE IF NOT EXISTS run_traces (
            run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
            duration_ms INTEGER NOT NULL, events TEXT NOT NULL)""")
        yield db


def save_workflow(graph):
    workflow_id = uuid4().hex
    name = graph["name"]
    with database() as db:
        # Serialize version allocation, including across multiple server workers.
        db.execute("BEGIN IMMEDIATE")
        version = db.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM workflows WHERE name=?", (name,)
        ).fetchone()[0]
        db.execute("INSERT INTO workflows VALUES (?, ?, ?, ?)",
                   (workflow_id, name, version, json.dumps(graph, ensure_ascii=False)))
    return {"id": workflow_id, "version": version}


def workflows():
    with database() as db:
        rows = db.execute("SELECT * FROM workflows ORDER BY rowid DESC LIMIT 30")
        return [{**row, "graph": json.loads(row["graph"])} for row in rows]


def save_run(name, status, output, events=None, duration_ms=0):
    run_id = uuid4().hex
    with database() as db:
        db.execute("INSERT INTO runs (id,name,status,output) VALUES (?,?,?,?)",
                   (run_id, name, status, output))
        if events is not None:
            fields = ("node", "status", "attempt", "elapsed_ms")
            trace = [{key: event[key] for key in fields if key in event} for event in events]
            db.execute("INSERT INTO run_traces (run_id,duration_ms,events) VALUES (?,?,?)",
                       (run_id, duration_ms, json.dumps(trace)))
        db.execute("DELETE FROM runs WHERE rowid NOT IN (SELECT rowid FROM runs ORDER BY rowid DESC LIMIT 30)")
    return run_id


def runs():
    with database() as db:
        rows = db.execute("""SELECT runs.*, run_traces.duration_ms, run_traces.events
                             FROM runs LEFT JOIN run_traces ON runs.id = run_traces.run_id
                             ORDER BY runs.rowid DESC LIMIT 30""")
        result = []
        for row in rows:
            run = dict(row)
            if run["events"] is None:
                del run["events"], run["duration_ms"]
            else:
                run["events"] = json.loads(run["events"])
            result.append(run)
        return result
