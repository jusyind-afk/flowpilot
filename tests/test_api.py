import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

import providers
import storage
from app import MAX_BODY, app


GRAPH = {
    "name": " Brief ",
    "nodes": [{"id": kind, "type": kind, "text": "", "x": 0, "y": 0}
              for kind in ("input", "llm", "output")],
    "edges": [{"source": "input", "target": "llm"}, {"source": "llm", "target": "output"}],
}
BODY = {"graph": GRAPH, "input": "line one\n\ndata: user text"}


def retrieval_body(text="{{input}}"):
    first, middle, last = GRAPH["nodes"]
    nodes = [first, {**middle, "type": "retrieve", "text": text}, last]
    return {"graph": {**GRAPH, "nodes": nodes}, "input": "reset password link"}


def events(response):
    return [json.loads(chunk.removeprefix("data: ")) for chunk in response.text.split("\n\n") if chunk]


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "FLOWPILOT_DB": str(Path(root) / "test.sqlite3"), "FLOWPILOT_PROVIDER": "mock",
            "FLOWPILOT_TRACEDOCK": "0", "FLOWPILOT_CONTAINER": "0",
        }))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8001"))

    async def test_local_only(self):
        info = "/api/info"
        origin = "http://localhost:8001"
        self.assertEqual((await self.client.get(info, headers={"Origin": origin})).json(), {"provider": "mock"})
        for headers in ({"Host": "localhost.evil"}, {"Host": "127.0.0.1:65536"},
                        {"Origin": "null"}, {"Origin": "http://localhost:9000"},
                        [("Origin", origin), ("Origin", "http://evil.example")]):
            self.assertEqual((await self.client.get(info, headers=headers)).status_code, 403)
        transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 1234))
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            self.assertEqual((await client.get(info)).status_code, 403)

    async def test_rejected_before_streaming(self):
        for invalid in ({}, {**BODY, "provider": "openai"}, {**BODY, "input": 1},
                        {**BODY, "input": "x" * 4001}, {**BODY, "graph": {**GRAPH, "edges": []}}):
            result = await self.client.post("/api/run", json=invalid)
            self.assertEqual(result.status_code, 422)
        for raw in (b"not json", b" " * (MAX_BODY + 1), b"[" * 3000):
            result = await self.client.post("/api/workflows", content=raw,
                                            headers={"Content-Type": "application/json"})
            self.assertEqual(result.status_code, 422)
        self.assertEqual((await self.client.get("/api/runs")).json(), [])

    async def test_versions_and_history(self):
        url = "/api/workflows"
        results = await asyncio.gather(*(self.client.post(url, json=GRAPH) for _ in range(4)))
        self.assertEqual(sorted(r.json()["version"] for r in results), [1, 2, 3, 4])
        rows = (await self.client.get(url)).json()
        self.assertEqual([r["version"] for r in rows], [4, 3, 2, 1])
        self.assertEqual(rows[0]["graph"], {**GRAPH, "name": "Brief"})
        self.assertEqual(len({r["id"] for r in rows}), 4)
        for i in range(31):
            await asyncio.to_thread(storage.save_run, "Brief", "complete", str(i))
        self.assertEqual([r["output"] for r in storage.runs()], [str(i) for i in range(30, 0, -1)])

    async def test_live_events_and_final_run(self):
        with patch("providers._post") as post, patch("telemetry.record") as record:
            result = await self.client.post("/api/run", json=BODY)
            post.assert_not_awaited()
            record.assert_not_awaited()
        self.assertTrue(result.headers["content-type"].startswith("text/event-stream"))
        stream = events(result)
        self.assertEqual([e["status"] for e in stream], ["running", "done"] * 3 + ["complete"])
        row, = (await self.client.get("/api/runs")).json()
        self.assertEqual(row["output"], "[mock] " + BODY["input"])
        self.assertEqual(stream[-1], {"status": "complete", "run_id": row["id"], "value": row["output"]})

    async def test_disconnect_cancels_active_model(self):
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": json.dumps(BODY).encode()})
        scope = {"type": "http", "method": "POST", "path": "/api/run", "scheme": "http",
                 "query_string": b"", "headers": [(b"host", b"localhost"), (b"content-type", b"application/json")]}
        sent = []
        cancelled = asyncio.Event()

        async def send(message):
            if message.get("body"):
                sent.append(json.loads(message["body"][6:]))

        async def wait_for_cancel(prompt):
            incoming.put_nowait({"type": "http.disconnect"})
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        with patch("providers.complete", wait_for_cancel):
            await asyncio.wait_for(app(scope, incoming.get, send), 3)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(sent[-1], {"node": "llm", "status": "running", "attempt": 1})
        self.assertFalse(storage.runs())

    async def test_retrieval_and_trace(self):
        hits = [{"source": "doc.md", "start_line": 1, "end_line": 2, "text": "Alpha\nBeta"},
                {"source": "guide", "start_line": 5, "end_line": 5, "text": "Gamma"}]
        requests = []

        def search(request):
            requests.append(request)
            return httpx.Response(200, json=hits)

        transport = httpx.MockTransport(search)
        client = httpx.AsyncClient
        with patch("providers.httpx.AsyncClient", side_effect=lambda **kw: client(transport=transport, **kw)) as factory, \
                patch("providers.complete") as model:
            result = await self.client.post("/api/run", json=retrieval_body("find {{input}}"))
            model.assert_not_awaited()
        self.assertFalse(factory.call_args.kwargs["trust_env"])
        self.assertFalse(factory.call_args.kwargs["follow_redirects"])
        request, = requests
        self.assertEqual((request.method, str(request.url)), ("POST", "http://127.0.0.1:8200/api/search"))
        self.assertEqual(json.loads(request.content), {"query": "find reset password link", "k": 3})
        stream = events(result)
        self.assertEqual(stream[-1]["value"], "[1] doc.md:1-2\nAlpha\nBeta\n\n[2] guide:5-5\nGamma")
        row, = (await self.client.get("/api/runs")).json()
        self.assertGreaterEqual(row["duration_ms"], 0)
        self.assertEqual(row["events"], [{k: v for k, v in e.items() if k != "value"} for e in stream[:-1]])
        self.assertNotIn("reset password", json.dumps(row))
        for event in row["events"]:
            if event["status"] == "done":
                self.assertTrue(0 <= event["elapsed_ms"] <= row["duration_ms"])

    async def test_retrieval_failures_and_limits(self):
        with patch("providers._post", side_effect=httpx.ConnectError("secret")) as post:
            failed = await self.client.post("/api/run", json=retrieval_body())
            post.assert_awaited_once()
            post.reset_mock()
            for text in (" ", "x" * 501, "{{input}}" * 30):
                result = await self.client.post("/api/run", json=retrieval_body(text))
                self.assertIn("500", events(result)[-1]["message"])
            expanded = {**retrieval_body("{{input}}" * 5), "input": "x" * 4000}
            result = await self.client.post("/api/run", json=expanded)
            self.assertIn("500", events(result)[-1]["message"])
            body = retrieval_body()
            body["graph"]["nodes"][1]["url"] = "https://example.org"
            self.assertEqual((await self.client.post("/api/run", json=body)).status_code, 422)
            post.assert_not_awaited()
        self.assertNotIn("secret", failed.text)
        self.assertIn("127.0.0.1:8200", events(failed)[-1]["message"])
        for row in storage.runs():
            self.assertEqual((row["status"], row["output"]), ("failed", ""))
            self.assertNotIn("reset password", json.dumps(row))
            self.assertEqual(row["events"][-1]["status"], "error")
            self.assertGreaterEqual(row["events"][-1]["elapsed_ms"], 0)

    async def test_literal_search_empty_and_invalid_results(self):
        with patch("providers._post", side_effect=[[], [{}]]) as post:
            body = retrieval_body("q" * 500)
            result = await self.client.post("/api/run", json=body)
            self.assertEqual(post.await_args.args[1]["query"], "q" * 500)
            self.assertEqual(events(result)[-1]["value"], "No matching passages.")
            result = await self.client.post("/api/run", json=body)
            self.assertEqual(events(result)[-1]["status"], "failed")

    async def test_legacy_runs_and_trace_pruning(self):
        with closing(sqlite3.connect(os.environ["FLOWPILOT_DB"])) as db, db:
            db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, name TEXT, status TEXT, created_at TEXT, output TEXT)")
            db.execute("INSERT INTO runs VALUES ('old', 'Brief', 'complete', 'yesterday', 'legacy')")
        await self.client.post("/api/run", json=BODY)
        current, legacy = (await self.client.get("/api/runs")).json()
        self.assertEqual(legacy["output"], "legacy")
        self.assertNotIn("events", legacy)
        self.assertIn("events", current)
        for i in range(30):
            await asyncio.to_thread(storage.save_run, "Brief", "complete", str(i))
        with storage.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_traces").fetchone()[0], 0)

    async def test_sanitized_failure(self):
        with patch.dict(os.environ, FLOWPILOT_PROVIDER="openai", OPENAI_API_KEY="secret"), \
                patch("providers._post", side_effect=ValueError("secret")) as post:
            result = await self.client.post("/api/run", json=BODY)
            post.assert_awaited_once()
        self.assertEqual(events(result)[-1]["status"], "failed")
        self.assertNotIn("secret", result.text)
        row, = storage.runs()
        self.assertEqual((row["status"], row["output"]), ("failed", ""))

    async def test_opt_in_adapters_without_network(self):
        with patch.dict(os.environ, FLOWPILOT_TRACEDOCK="1", OPENAI_API_KEY="test"), \
                patch("providers._post") as post, patch("telemetry.record", side_effect=RuntimeError) as record:
            os.environ["FLOWPILOT_PROVIDER"] = "openai"
            post.return_value = {"choices": [{"message": {"content": "a"}}],
                                 "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
            self.assertEqual(await providers.complete("private"), "a")
            self.assertEqual(post.await_args.args[0], "https://api.openai.com/v1/chat/completions")
            self.assertEqual(record.await_args.args[1:3], (3, 4))
            self.assertNotIn("private", record.await_args.args)
            os.environ["FLOWPILOT_PROVIDER"] = "ollama"
            post.return_value = {"response": "b"}
            self.assertEqual(await providers.complete("private"), "b")
            self.assertEqual(post.await_args.args[0], "http://127.0.0.1:11434/api/generate")
            self.assertEqual(post.await_args.args[2], {})
