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
        db.execute("""CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL,
            graph TEXT NOT NULL, UNIQUE(name, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            output TEXT NOT NULL)""")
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


def save_run(name, status, output):
    run_id = uuid4().hex
    with database() as db:
        db.execute("INSERT INTO runs (id,name,status,output) VALUES (?,?,?,?)",
                   (run_id, name, status, output))
        db.execute("DELETE FROM runs WHERE rowid NOT IN (SELECT rowid FROM runs ORDER BY rowid DESC LIMIT 30)")
    return run_id


def runs():
    with database() as db:
        return [dict(row) for row in db.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT 30")]
