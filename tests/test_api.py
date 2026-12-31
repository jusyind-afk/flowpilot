import asyncio
import json
import os
import tempfile
import unittest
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

    async def test_sanitized_failure(self):
        with patch.dict(os.environ, FLOWPILOT_PROVIDER="openai", OPENAI_API_KEY="secret"), \
                patch("providers._post", side_effect=ValueError("secret")):
            result = await self.client.post("/api/run", json=BODY)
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
