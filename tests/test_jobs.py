import asyncio
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from leasequeue import LostLease, Queue

import jobs
import worker
from app import MAX_BODY, app


def workflow(kind="llm"):
    return {"graph": {
        "name": "  Demo  ",
        "nodes": [{"id": key, "type": node_type, "text": "", "x": 0, "y": 0}
                  for key, node_type in (("a", "input"), ("b", kind), ("c", "output"))],
        "edges": [{"source": "a", "target": "b"}, {"source": "b", "target": "c"}],
    }, "input": "private input"}


class JobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "FLOWPILOT_QUEUE": str(root / "queue" / "jobs.sqlite3"),
            "FLOWPILOT_DB": str(root / "history.sqlite3"),
            "FLOWPILOT_PROVIDER": "mock", "FLOWPILOT_TRACEDOCK": "0",
        }))
        os.environ.pop("FLOWPILOT_QUEUE_DSN", None)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8001"))
        self.queue = jobs.open_queue()
        self.now = 100
        self.timed = Queue(self.queue.path, clock=lambda: self.now)

    async def submit(self, body=None, **options):
        response = await self.client.post("/api/jobs", json={**(body or workflow()), **options})
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def test_empty_dsn_cannot_silently_submit_to_sqlite(self):
        for dsn in ("", "  "):
            with patch.dict(os.environ, FLOWPILOT_QUEUE_DSN=dsn):
                response = await self.client.post("/api/jobs", json=workflow())
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "Local queue unavailable"})
        self.assertEqual(self.queue.recent(), [])

    async def test_missing_driver_and_failed_startup_stay_private(self):
        dsn = "postgresql://unit-test:secret@invalid/jobs"
        driver = SimpleNamespace(PostgresQueue=Mock(side_effect=OSError(dsn)))
        for module in (None, driver):
            with patch.dict(os.environ, FLOWPILOT_QUEUE_DSN=dsn), \
                    patch.dict(sys.modules, {"leasequeue.postgres": module}):
                response = await self.client.post("/api/jobs", json=workflow())
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("secret", response.text)
        self.assertEqual(self.queue.recent(), [])

    async def test_concurrent_api_calls_share_pool_and_shutdown_releases_it(self):
        dsn = "host=unit-test dbname=jobs user=flowpilot"
        driver = SimpleNamespace(PostgresQueue=Mock())
        queue = driver.PostgresQueue.return_value
        queue.recent.return_value = []
        self.addCleanup(jobs.close_queue)
        with patch.dict(os.environ, FLOWPILOT_QUEUE_DSN=dsn), \
                patch.dict(sys.modules, {"leasequeue.postgres": driver}):
            async with app.router.lifespan_context(app):
                replies = await asyncio.gather(*(self.client.get("/api/jobs") for _ in range(8)))
                self.assertEqual([r.json() for r in replies], [[]] * 8)
                self.assertEqual({r.headers['X-Queue-Backend'] for r in replies}, {'PostgreSQL'})
                driver.PostgresQueue.assert_called_once_with(dsn)
                self.assertEqual(queue.recent.call_count, 8)
                queue.close.assert_not_called()
                queue.recent.side_effect = OSError("private driver error")
                failure = await self.client.get("/api/jobs")
                self.assertEqual(failure.status_code, 503)
                self.assertNotIn("private", failure.text)
                os.environ.pop("FLOWPILOT_QUEUE_DSN")
                self.assertEqual((await self.client.get("/api/jobs")).status_code, 503)
            queue.close.assert_called_once_with()

    async def test_retry_after_lost_receipt_returns_one_job(self):
        headers = {"Idempotency-Key": "lost-receipt-1"}
        body = workflow()
        first = await self.client.post("/api/jobs", headers=headers, json=body)
        # Retry without knowing the original ID. Explicit defaults and JSON
        # member order do not change the requested job.
        retry = await self.client.post("/api/jobs", headers=headers, json={
            "input": body["input"], "graph": body["graph"], "delay": 0, "priority": 0})
        self.assertEqual((first.status_code, retry.status_code), (200, 200))
        self.assertEqual(first.json()["id"], retry.json()["id"])
        self.assertEqual(len(self.queue.recent()), 1)
        self.assertEqual(first.headers["Idempotency-Replayed"], "false")
        self.assertEqual(retry.headers["Idempotency-Replayed"], "true")

    async def test_ambiguous_or_invalid_keys_never_submit(self):
        name = "Idempotency-Key"
        for headers in ([(name, "a"), (name, "b")], [(name, "")], [(name, " ")],
                        [(name, "a,b")], [(name, "a b")], [(name, "x" * 129)]):
            response = await self.client.post("/api/jobs", headers=headers, json=workflow())
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.queue.recent(), [])

    async def test_same_key_different_job_is_a_private_conflict(self):
        headers = {"Idempotency-Key": "intent:abc_123.X"}
        body = {**workflow(), "priority": 2, "delay": 60}
        first = await self.client.post("/api/jobs", headers=headers, json=body)
        self.assertEqual(first.status_code, 200)
        for change in ({"input": "edited"}, {"priority": 1}, {"delay": 0},
                       {"graph": workflow("template")["graph"]}):
            response = await self.client.post("/api/jobs", headers=headers, json={**body, **change})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json(), {"detail": "Key already used for a different job"})
        listing = await self.client.get("/api/jobs")
        self.assertEqual(listing.json(), [first.json()])
        for response in (listing, first):
            self.assertNotIn(headers["Idempotency-Key"], response.text)
        cancelled = await self.client.delete(f"/api/jobs/{first.json()['id']}")
        retry = await self.client.post("/api/jobs", headers=headers, json=body)
        self.assertEqual(retry.json(), cancelled.json())
        self.assertEqual(retry.json()["state"], "cancelled")
        self.assertEqual(retry.headers["Idempotency-Replayed"], "true")

    async def test_parallel_retries_done_snapshot_and_intentional_new_runs(self):
        body = workflow()

        async def post(key):
            return await self.client.post("/api/jobs", headers={"Idempotency-Key": key}, json=body)

        replies = await asyncio.gather(*(post("race") for _ in range(8)))
        self.assertEqual({r.status_code for r in replies}, {200})
        self.assertCountEqual([r.headers["Idempotency-Replayed"] for r in replies],
                              ["false"] + ["true"] * 7)
        job_id, = {r.json()["id"] for r in replies}
        await worker.run(self.queue, once=True)
        done = (await post("race")).json()
        self.assertEqual((done["id"], done["state"], done["attempts"]), (job_id, "done", 1))
        self.assertIsNone(self.queue.claim())
        new = await post("Race")
        self.assertEqual(new.headers["Idempotency-Replayed"], "false")
        direct = [await self.client.post("/api/jobs", json=body) for _ in range(2)]
        self.assertTrue(all("Idempotency-Replayed" not in r.headers for r in direct))
        self.assertEqual(len({job_id, new.json()["id"], *(r.json()["id"] for r in direct)}), 4)

    async def test_lifecycle_and_privacy(self):
        body = workflow()
        body["graph"]["nodes"][1]["text"] = "fixed response"
        job = await self.submit(body)
        self.assertEqual(set(job), {"id", "name", "state", "priority", "attempts", "max_attempts",
                                    "ready_at", "last_error", "result"})
        self.assertEqual((job["name"], job["state"], job["priority"], job["attempts"], job["result"]),
                         ("Demo", "queued", 0, 0, None))
        url = f"/api/jobs/{job['id']}"
        self.assertEqual((await self.client.get(url)).json(), job)
        with patch("providers._post") as post:
            await worker.run(self.queue, once=True)
            post.assert_not_awaited()
        done = (await self.client.get(url)).json()
        self.assertEqual((done["state"], done["attempts"]), ("done", 1))
        result = done["result"]
        self.assertEqual(result["output"], "[mock] fixed response")
        self.assertEqual([e["status"] for e in result["events"]], ["running", "done"] * 3)
        self.assertTrue(all(0 <= e.get("elapsed_ms", 0) <= result["duration_ms"] for e in result["events"]))
        self.assertEqual(self.queue.get(job["id"])["result"], result)
        listing = await self.client.get("/api/jobs")
        self.assertEqual(listing.headers["cache-control"], "no-store")
        self.assertEqual(listing.headers['X-Queue-Backend'], 'SQLite')
        self.assertEqual(listing.json(), [done])
        for secret in (body["input"], '"graph"', '"token"', '"payload"', '"value"'):
            self.assertNotIn(secret, listing.text)
        self.assertEqual((await self.client.get("/api/runs")).json(), [])
        self.assertEqual((await self.client.delete(url)).status_code, 409)

    async def test_delayed_priority_cancel_and_recent(self):
        delayed = await self.submit(priority=100, delay=3600)
        self.assertEqual(delayed["priority"], 100)
        self.assertIsNone(self.queue.claim())
        url = f"/api/jobs/{delayed['id']}"
        self.assertEqual((await self.client.delete(url)).json()["state"], "cancelled")
        self.assertEqual((await self.client.delete(url)).status_code, 409)
        for method in (self.client.get, self.client.delete):
            self.assertEqual((await method("/api/jobs/999")).status_code, 404)
        low = await self.submit(priority=-100)
        high = await self.submit(priority=100)
        await worker.run(self.queue, once=True)
        self.assertEqual(self.queue.get(low["id"])["state"], "queued")
        self.assertEqual(self.queue.get(high["id"])["state"], "done")
        ids = [self.queue.enqueue(workflow()) for _ in range(30)]
        self.assertEqual([j["id"] for j in (await self.client.get("/api/jobs")).json()], ids[::-1])

    async def test_reject_invalid_before_enqueue(self):
        body = workflow()
        for field, values in (("priority", [-101, 101, True, 1.0, "0", None]),
                              ("delay", [-1, 3601, False, 1.5, "0", None]),
                              ("input", [1, "x" * 4001]), ("graph", [{}]),
                              ("provider", ["openai"]), ("max_attempts", [100])):
            for value in values:
                res = await self.client.post("/api/jobs", json={**body, field: value})
                self.assertEqual(res.status_code, 422)
                self.assertNotIn(body["input"], res.text)
        for raw in (b"[]", b"not-json", b" " * (MAX_BODY + 1),
                    json.dumps({**body, "input": "\ud800"}).encode()):
            res = await self.client.post("/api/jobs", content=raw, headers={"Content-Type": "application/json"})
            self.assertEqual(res.status_code, 422)
        self.assertEqual(self.queue.recent(), [])
        site = Path(jobs.__file__).with_name("docs")
        with patch.dict(os.environ, FLOWPILOT_QUEUE=str(site / "secret.sqlite3")):
            res = await self.client.get("/api/jobs")
            self.assertEqual(res.status_code, 503)
            self.assertNotIn("secret", res.text)

    async def test_mock_only_api_and_worker(self):
        job = await self.submit()
        for provider in ("openai", "ollama", "unknown"):
            with patch.dict(os.environ, FLOWPILOT_PROVIDER=provider), patch("providers.complete") as model:
                res = await self.client.post("/api/jobs", json=workflow())
                self.assertEqual(res.status_code, 503)
                with self.assertRaises(RuntimeError):
                    await worker.run(self.queue, once=True)
                model.assert_not_awaited()
        self.assertEqual((await self.client.get("/api/jobs")).json(), [job])

    async def test_worker_revalidates_and_sanitizes_failures(self):
        invalid = self.queue.enqueue({**workflow(), "provider": "openai"}, max_attempts=1)
        with patch("engine.execute") as execute:
            await worker.run(self.queue, once=True)
            execute.assert_not_awaited()
        self.assertEqual(self.queue.get(invalid)["state"], "dead")
        job = await self.submit(workflow("retrieve"))
        self.assertEqual(job["max_attempts"], 3)
        self.now = job["ready_at"]
        with patch("providers.retrieve", side_effect=RuntimeError("secret")) as retrieve:
            for attempt in range(1, 4):
                await worker.run(self.timed, once=True)
                row = self.timed.get(job["id"])
                self.assertEqual(row["attempts"], attempt)
                self.assertEqual(row["state"], "queued" if attempt < 3 else "dead")
                self.assertEqual(row["last_error"], jobs.FAILED)
                self.assertIsNone(row["result"])
                self.assertIsNone(self.timed.claim())
                self.now += attempt
            self.assertEqual(retrieve.await_count, 3)
        listing = await self.client.get("/api/jobs")
        self.assertNotIn("secret", listing.text)
        self.assertNotIn("private input", listing.text)

    async def test_worker_interruption_leaves_retry_to_expiry(self):
        job_id = self.timed.enqueue(workflow())
        started = asyncio.Event()

        async def interrupted(prompt):
            started.set()
            await asyncio.Event().wait()

        with patch("providers.complete", interrupted):
            async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                task = group.create_task(worker.run(self.timed))
                await started.wait()
                task.cancel()
        row = self.timed.get(job_id)
        self.assertEqual((row["state"], row["attempts"], row["result"]), ("leased", 1, None))
        self.now = row["expires_at"]
        await worker.run(self.timed, once=True)
        row = self.timed.get(job_id)
        self.assertEqual((row["state"], row["attempts"]), ("done", 2))

    async def test_expired_worker_cannot_overwrite_new_result(self):
        job_id = self.timed.enqueue(workflow())
        stale = self.timed.claim(lease=1)

        async def stalled(prompt):
            # Another worker recovers and commits before this attempt returns.
            self.now += 2
            with patch("worker.mock_complete", return_value="winner"):
                await worker.run(self.timed, once=True)
            return "stale result"

        with patch("providers.complete", stalled):
            await worker.process(self.timed, stale)
        row = self.timed.get(job_id)
        self.assertEqual((row["attempts"], row["result"]["output"]), (2, "winner"))
        with self.assertRaises(LostLease):
            self.timed.ack(job_id, stale.token, result={})

    async def test_concurrent_renewal_and_inflight_cancel(self):
        ids = [self.timed.enqueue({**workflow("retrieve"), "input": key}) for key in ("slow", "peer")]
        started = asyncio.Barrier(3)
        cancelled = asyncio.Event()
        renewed = asyncio.Event()
        loop = asyncio.get_running_loop()
        renew = self.timed.renew

        def track(job_id, token, **kwargs):
            expiry = renew(job_id, token, **kwargs)
            if job_id == ids[1] and expiry > 100 + worker.LEASE_SECONDS:
                loop.call_soon_threadsafe(renewed.set)
            return expiry

        async def retrieve(query):
            await started.wait()
            if query == "slow":
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            await cancelled.wait()
            await renewed.wait()
            return "retrieved"

        with patch("providers.retrieve", retrieve), patch("worker.RENEW_SECONDS", 0.01), \
                patch.object(self.timed, "renew", track), patch("jobs.open_queue", return_value=self.timed):
            async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                group.create_task(worker.run(self.timed, concurrency=2, once=True))
                await started.wait()
                self.now += 5
                response = await self.client.delete(f"/api/jobs/{ids[0]}")
                self.assertEqual(response.json()["state"], "cancelled")
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(self.timed.get(ids[0])["result"])
        self.assertEqual(self.timed.get(ids[1])["result"]["output"], "retrieved")


class WorkerPoolTests(unittest.TestCase):
    def test_failed_claim_closes_pool_and_hides_connection_details(self):
        driver = SimpleNamespace(PostgresQueue=Mock())
        queue = driver.PostgresQueue.return_value
        queue.claim.side_effect = OSError("private driver error")
        self.addCleanup(jobs.close_queue)
        with patch.dict(os.environ, FLOWPILOT_PROVIDER="mock", FLOWPILOT_QUEUE_DSN="password=secret"), \
                patch.dict(sys.modules, {"leasequeue.postgres": driver}), \
                patch.object(sys, "argv", ["worker.py", "--once"]), \
                patch.object(sys, "stderr", io.StringIO()) as errors, self.assertRaises(SystemExit) as exit:
            worker.main()
        self.assertEqual(exit.exception.code, 2)
        self.assertIn("Local queue unavailable", errors.getvalue())
        self.assertNotIn("secret", errors.getvalue())
        self.assertNotIn("private", errors.getvalue())
        queue.close.assert_called_once_with()
