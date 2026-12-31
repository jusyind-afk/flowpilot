"""Validate and run small FlowPilot DAGs with an injected async model and event sink."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from graphlib import CycleError, TopologicalSorter
from time import monotonic_ns

import providers


_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}")
_NODE_KEYS = {"id", "type", "text", "x", "y"}
_TOKEN = "{{input}}"
_LIMIT = 16_000


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def validate(graph: dict):
    """Return a topologically ordered plan with parents in original edge order."""
    _check(isinstance(graph, dict) and graph.keys() == {"name", "nodes", "edges"},
           "Expected name, nodes and edges")
    name, nodes, edges = graph["name"], graph["nodes"], graph["edges"]
    _check(isinstance(name, str) and 1 <= len(name.strip()) <= 80, "Invalid name")
    _check(isinstance(nodes, list) and 2 <= len(nodes) <= 32, "Expected 2–32 nodes")
    _check(isinstance(edges, list) and len(edges) <= 100, "Expected at most 100 edges")

    by_id = {}
    for node in nodes:
        _check(isinstance(node, dict) and _NODE_KEYS <= node.keys() <= _NODE_KEYS | {"retries"},
               "Invalid node fields")
        key, kind, text = node["id"], node["type"], node["text"]
        _check(isinstance(key, str) and _ID.fullmatch(key) and key not in by_id,
               "Invalid or duplicate node ID")
        _check(kind in ("input", "template", "retrieve", "llm", "contains", "output"), "Invalid node type")
        _check(isinstance(text, str) and len(text) <= 4000, "Invalid node text")
        _check(kind != "contains" or text, "Expected non-empty contains text")
        for coord in (node["x"], node["y"]):
            _check(type(coord) in (int, float) and -10000 <= coord <= 10000, "Invalid coordinate")
        retries = node.get("retries", 0)
        _check(type(retries) is int and 0 <= retries <= 2, "Invalid retries")
        by_id[key] = node.copy()

    parents = {key: [] for key in by_id}
    outgoing = {key: set() for key in by_id}
    seen = set()
    for edge in edges:
        _check(isinstance(edge, dict), "Invalid edge")
        source, target = edge.get("source"), edge.get("target")
        _check(all(isinstance(k, str) and k in by_id for k in (source, target)),
               "Unknown edge endpoint")
        _check((source, target) not in seen, "Duplicate edge")
        seen.add((source, target))
        branch = edge.get("branch")
        if by_id[source]["type"] == "contains":
            _check(edge.keys() == {"source", "target", "branch"} and branch in ("yes", "no"),
                   "Expected yes or no branch")
        else:
            _check(edge.keys() == {"source", "target"}, "Invalid edge fields")
        parents[target].append((source, branch))
        outgoing[source].add(branch)

    # In a DAG, a unique source and sink guarantee every node is on a path between them.
    for kind, links in (("input", parents), ("output", outgoing)):
        ids = [k for k in by_id if by_id[k]["type"] == kind]
        _check(len(ids) == 1 and ids == [k for k in by_id if not links[k]],
               f"Expected exactly one {kind} and no disconnected nodes")
    for key, node in by_id.items():
        if node["type"] == "contains":
            _check(outgoing[key] == {"yes", "no"}, "Both branches are required")
    try:
        order = TopologicalSorter({k: [p for p, _ in links] for k, links in parents.items()})
        return [(by_id[k], parents[k]) for k in order.static_order()]
    except CycleError:
        raise ValueError("Graph contains a cycle") from None


def _bounded(value: str) -> str:
    if not isinstance(value, str) or len(value) > _LIMIT:
        raise RuntimeError("Invalid or oversized value")
    return value


def _render(text: str, value: str, *, query: bool = False) -> str:
    template = text or _TOKEN
    # Check expansion before allocating a potentially much larger string.
    size = len(template) + template.count(_TOKEN) * (len(value) - len(_TOKEN))
    if query and size > providers.QUERY_LIMIT:
        raise providers.RetrievalError(f"RAGForge queries cannot exceed {providers.QUERY_LIMIT} characters.")
    if size > _LIMIT:
        raise RuntimeError("Prompt too long")
    return template.replace(_TOKEN, value)


async def execute(graph: dict, user_input: str, llm: Callable[[str], Awaitable[str]],
                  emit: Callable[[dict], Awaitable[None]], *, timed: bool = False) -> str:
    plan = validate(graph)
    _check(isinstance(user_input, str) and len(user_input) <= 4000, "Invalid user input")
    tasks = {}

    async def run(node, parents):
        key, kind, text = node["id"], node["type"], node["text"]
        attempt = 1

        async def event(status, **fields):
            if timed and status in ("done", "skipped", "error"):
                fields["elapsed_ms"] = (monotonic_ns() - started) // 1_000_000
            await emit({"node": key, "status": status, "attempt": attempt, **fields})

        active = []
        for source, branch in parents:
            value, selected = await tasks[source]
            if value is not None and branch == selected:
                active.append(value)
        started = monotonic_ns()  # Exclude time waiting on dependencies.
        if parents and not active:
            await event("skipped")
            return None, None

        await event("running")
        selected = None
        try:
            value = user_input if kind == "input" else _bounded("\n".join(active))
            if kind == "contains":
                selected = "yes" if text in value else "no"
            elif kind in ("template", "retrieve", "llm"):
                value = _render(text, value, query=kind == "retrieve")
            if kind == "retrieve":
                value = _bounded(await providers.retrieve(value))
            elif kind == "llm":
                attempts = 1 + node.get("retries", 0)
                for attempt in range(1, attempts + 1):
                    if attempt > 1:
                        await event("running")
                    try:
                        response = await llm(value)
                        break
                    except Exception:
                        if attempt == attempts:
                            raise RuntimeError("Model request failed") from None
                        await event("retry")
                value = _bounded(response)
        except RuntimeError:
            await event("error")
            raise
        await event("done", value=value)
        return value, selected

    # Only actual dependencies block a node; TaskGroup cancels and drains peers on failure.
    try:
        async with asyncio.TaskGroup() as group:
            for node, parents in plan:
                tasks[node["id"]] = group.create_task(run(node, parents))
    except ExceptionGroup as errors:
        for error in errors.exceptions:
            if isinstance(error, providers.RetrievalError):
                raise error from None
        raise RuntimeError("Workflow execution failed") from None
    output = plan[-1][0]["id"]
    return tasks[output].result()[0]
