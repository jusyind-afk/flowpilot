"""Run queued mock workflows independently of FlowPilot's HTTP server."""

import argparse
import asyncio
import sqlite3
from time import monotonic_ns

from leasequeue import LostLease

import engine
import jobs
import providers

LEASE_SECONDS = 15
RENEW_SECONDS = 3
POLL_SECONDS = 0.5


async def mock_complete(prompt):
    # Recheck at the point of use, including after an async retrieval node.
    jobs.require_mock()
    return await providers.complete(prompt)


async def execute(payload):
    graph, text = jobs.validate_payload(payload)
    events = []

    async def emit(event):
        events.append(jobs.tick(event))

    started = monotonic_ns()
    output = await engine.execute(graph, text, mock_complete, emit, timed=True)
    return {"output": output, "duration_ms": (monotonic_ns() - started) // 1_000_000,
            "events": events}


async def process(queue, lease):
    async def heartbeat():
        while True:
            await asyncio.sleep(RENEW_SECONDS)
            await asyncio.to_thread(queue.renew, lease.id, lease.token, lease=LEASE_SECONDS)

    try:
        # A failed renewal cancels the workflow. A concurrent cancel/expiry at
        # the finish line is fenced by the token check inside ack/fail itself.
        async with asyncio.TaskGroup() as group:
            renewal = group.create_task(heartbeat())
            try:
                jobs.require_mock()
                result = await execute(lease.payload)
            except Exception:
                await asyncio.to_thread(queue.fail, lease.id, lease.token, jobs.FAILED,
                                        delay=min(lease.attempt, 2))
            else:
                await asyncio.to_thread(queue.ack, lease.id, lease.token, result=result)
            finally:
                renewal.cancel()
    except* LostLease:
        pass  # Never publish a result or reschedule a lease we no longer own.


async def run(queue, *, concurrency=1, once=False):
    jobs.require_mock()

    async def slot():
        while True:
            lease = await asyncio.to_thread(queue.claim, lease=LEASE_SECONDS)
            if lease is not None:
                await process(queue, lease)
            if once:
                return
            if lease is None:
                await asyncio.sleep(POLL_SECONDS)

    async with asyncio.TaskGroup() as group:
        for _ in range(concurrency):
            group.create_task(slot())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="try one claim per slot, then exit")
    parser.add_argument("--concurrency", type=int, choices=range(1, 9), default=1)
    args = parser.parse_args()
    try:
        jobs.require_mock()
        queue = jobs.open_queue()
        try:
            asyncio.run(run(queue, concurrency=args.concurrency, once=args.once))
        finally:
            jobs.close_queue()
    except KeyboardInterrupt:
        pass  # Interrupted leases are recovered by the queue after expiry.
    except RuntimeError:
        parser.error(jobs.MOCK_ONLY)
    except (sqlite3.Error, OSError, ValueError, ExceptionGroup):
        parser.error("Local queue unavailable")


if __name__ == "__main__":
    main()
