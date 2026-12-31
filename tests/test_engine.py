import asyncio
import unittest
from unittest.mock import AsyncMock

from engine import execute, validate


def node(key, kind, text="", **extra):
    return dict(id=key, type=kind, text=text, x=0, y=0, **extra)


def graph(middle=(), edges=(("i", "o"),)):
    return {
        "name": "Brief",
        "nodes": [node("i", "input"), *middle, node("o", "output")],
        "edges": [dict(zip(("source", "target", "branch"), edge)) for edge in edges],
    }


def diamond():
    return graph([node("a", "llm", "a"), node("b", "llm", "b")],
                 [("i", "a"), ("i", "b"), ("a", "o"), ("b", "o")])


def branch_graph():
    return graph([node("c", "contains", "Cat"), node("y", "template", "Y:{{input}}"),
                  node("m", "llm"), node("n", "template", "N:{{input}}")],
                 [("i", "c"), ("c", "y", "yes"), ("y", "m"), ("m", "o"),
                  ("c", "n", "no"), ("n", "o")])


class ValidationTests(unittest.TestCase):
    def test_schema_and_limits(self):
        validate(graph())
        for fields in ({"name": " "}, {"name": "x" * 81}, {"extra": 1}, {"nodes": None},
                       {"nodes": [None] * 2}, {"edges": [None]}, {"edges": [dict(source=[], target="o")]},
                       {"edges": [dict(source="i", target="o", branch=None)]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate(graph() | fields)
        for fields in ({"id": "o"}, {"id": "a\n"}, {"id": "x" * 33}, {"id": "1a"},
                       {"type": []}, {"type": "code"}, {"type": "output"}, {"text": "x" * 4001},
                       {"x": float("nan")}, {"x": True}, {"y": -10001}, {"y": float("inf")},
                       {"retries": False}, {"retries": 3}, {"retries": -1}, {"extra": 0}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                g = graph()
                g["nodes"][0].update(fields)
                validate(g)

    def test_topology(self):
        a, b = node("a", "template"), node("b", "llm")
        for g in (graph([a]), graph([a], [("i", "a"), ("i", "o")]),
                  graph([a], [("a", "o"), ("i", "o")]), graph(edges=[("i", "missing")]),
                  graph(edges=[("i", "o")] * 2),
                  graph([a, b], [("i", "a"), ("a", "b"), ("b", "a"), ("b", "o")])):
            with self.subTest(graph=g), self.assertRaises(ValueError):
                validate(g)

    def test_graph_size_limits(self):
        keys = [f"n{i}" for i in range(31)]
        middle = [node(key, "template") for key in keys]
        chain = list(zip(["i", *keys], [*keys, "o"]))
        with self.assertRaises(ValueError):
            validate(graph(middle, chain))
        keys, middle = keys[:30], middle[:30]
        edges = list(zip(["i", *keys], [*keys, "o"]))
        edges.extend((a, b) for index, a in enumerate(keys) for b in keys[index + 2:])
        validate(graph(middle, edges[:100]))
        with self.assertRaises(ValueError):
            validate(graph(middle, edges[:101]))

    def test_conditional_edges(self):
        validate(branch_graph())
        for change in (lambda g: g["nodes"][1].update(text=""),
                       lambda g: g["edges"][1].pop("branch"),
                       lambda g: g["edges"][1].update(branch="no"),
                       lambda g: g["edges"][1].update(branch="maybe"),
                       lambda g: g["edges"].append(dict(source="c", target="y", branch="no"))):
            g = branch_graph()
            change(g)
            with self.assertRaises(ValueError):
                validate(g)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []
        self.emit = AsyncMock(side_effect=self.events.append)

    async def test_branch_skips_propagate_and_rejoin(self):
        model = AsyncMock(return_value="[mock] Y:Cat")
        for text, result, skipped in (("Cat", "[mock] Y:Cat", {"n"}), ("cat", "N:cat", {"y", "m"}),
                                      ("", "N:", {"y", "m"})):
            self.events.clear()
            self.assertEqual(await execute(branch_graph(), text, model, self.emit), result)
            self.assertEqual({e["node"] for e in self.events if e["status"] == "skipped"}, skipped)
            self.assertEqual(self.events[-1], dict(node="o", status="done", attempt=1, value=result))
        model.assert_awaited_once_with("Y:Cat")

    async def test_opt_in_timing_includes_skipped_nodes(self):
        await execute(branch_graph(), "cat", AsyncMock(), self.emit, timed=True)
        skipped = [e for e in self.events if e["status"] == "skipped"]
        self.assertEqual({e["node"] for e in skipped}, {"y", "m"})
        for event in skipped:
            self.assertGreaterEqual(event["elapsed_ms"], 0)

    async def test_ready_descendant_unblocks_slow_sibling_and_join_uses_edge_order(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def model(prompt):
            if prompt == "slow":
                started.set()
                await release.wait()
            elif prompt == "fast":
                await started.wait()
            elif prompt == "fast/fast":
                release.set()
            return prompt

        g = graph([node("a", "llm", "slow"), node("b", "llm", "fast"),
                   node("c", "llm", "{{input}}/{{input}}")],
                  [("a", "o"), ("c", "o"), ("b", "c"), ("i", "a"), ("i", "b")])
        result = await asyncio.wait_for(execute(g, "", model, self.emit), 2)
        self.assertEqual(result, "slow\nfast/fast")

    async def test_model_retries_are_bounded_and_errors_are_private(self):
        g = graph([node("a", "llm", retries=2)], [("i", "a"), ("a", "o")])
        model = AsyncMock(side_effect=[OSError(), OSError(), "ok"])
        self.assertEqual(await execute(g, "hello", model, self.emit), "ok")
        self.assertEqual([(e["status"], e["attempt"]) for e in self.events if e["node"] == "a"],
                         [("running", 1), ("retry", 1), ("running", 2), ("retry", 2),
                          ("running", 3), ("done", 3)])
        model = AsyncMock(side_effect=OSError("secret"))
        with self.assertRaises(RuntimeError) as error:
            await execute(g, "hello", model, self.emit)
        self.assertNotIn("secret", str(error.exception) + str(self.events))
        self.assertEqual(model.await_count, 3)
        self.assertEqual(self.events[-1], dict(node="a", status="error", attempt=3))

    async def test_limits_before_and_after_model_call(self):
        g = graph([node("a", "llm", "{{input}}" * 5, retries=2)], [("i", "a"), ("a", "o")])
        model = AsyncMock(return_value="x" * 16001)
        with self.assertRaises(ValueError):
            await execute(g, "x" * 4001, model, self.emit)
        self.emit.assert_not_awaited()
        with self.assertRaises(RuntimeError):
            await execute(g, "x" * 4000, model, self.emit)
        model.assert_not_awaited()
        with self.assertRaises(RuntimeError):
            await execute(g, "x" * 3200, model, self.emit)
        model.assert_awaited_once_with("x" * 16000)

    async def test_failure_cancels_and_drains_sibling(self):
        started, drained = asyncio.Event(), asyncio.Event()

        async def model(prompt):
            if prompt == "a":
                await started.wait()
                raise OSError()
            started.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                drained.set()

        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(execute(diamond(), "", model, self.emit), 2)
        self.assertTrue(drained.is_set())

    async def test_external_cancellation_is_not_retried_or_converted_to_failure(self):
        active, started = set(), asyncio.Event()

        async def model(prompt):
            active.add(prompt)
            if len(active) == 2:
                started.set()
            try:
                await asyncio.Future()
            finally:
                active.remove(prompt)

        g = diamond()
        g["nodes"][1]["retries"] = 2
        task = asyncio.create_task(execute(g, "", model, self.emit))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        self.assertFalse(active)
        self.assertFalse(any(e["status"] in ("error", "retry") for e in self.events))
