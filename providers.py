"""Model and retrieval adapters; no request-controlled credentials or URLs."""

import asyncio
import json
import os
import time
from contextlib import suppress

import httpx

QUERY_LIMIT = 500


def selected():
    provider = os.getenv("FLOWPILOT_PROVIDER", "mock").strip().lower()
    if provider not in ("mock", "openai", "ollama"):
        raise RuntimeError("Invalid FLOWPILOT_PROVIDER")
    return provider


async def _post(url, body, headers):
    async with httpx.AsyncClient(timeout=60, trust_env=False, follow_redirects=False) as client:
        async with client.stream("POST", url, json=body, headers=headers) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > 1024 * 1024:
                    raise ValueError("Oversized response")
                data.extend(chunk)
            return json.loads(data)


class RetrievalError(RuntimeError):
    """Safe to report without disclosing a query or server response."""


async def retrieve(query: str) -> str:
    if not query.strip() or len(query) > QUERY_LIMIT:
        raise RetrievalError(f"RAGForge requires a non-empty query of at most {QUERY_LIMIT} characters.")
    try:
        async with asyncio.timeout(10):
            hits = await _post("http://127.0.0.1:8200/api/search", {"query": query, "k": 3}, {})
        if not isinstance(hits, list) or len(hits) > 3:
            raise ValueError
        passages = []
        for i, hit in enumerate(hits, 1):
            source, text = hit["source"], hit["text"]
            start, end = hit["start_line"], hit["end_line"]
            if (not isinstance(source, str) or not isinstance(text, str)
                    or type(start) is not int or type(end) is not int or not 1 <= start <= end):
                raise ValueError
            passages.append(f"[{i}] {source}:{start}-{end}\n{text}")
        result = "\n\n".join(passages) or "No matching passages."
        result.encode("utf-8")
        return result
    except (httpx.RequestError, TimeoutError):
        raise RetrievalError("RAGForge unavailable. Start it on 127.0.0.1:8200 and try again.") from None
    except (httpx.HTTPStatusError, ValueError, TypeError, KeyError, RecursionError):
        raise RetrievalError("RAGForge rejected the query or returned an invalid response.") from None


async def _generate(provider, model, prompt):
    if provider == "mock":
        output = "[mock] " + prompt
        # Approximate counts only for the synthetic model.
        return output, (len(prompt) + 3) // 4, (len(output) + 3) // 4
    if provider == "openai":
        key = os.environ["OPENAI_API_KEY"].strip()
        if not key:
            raise ValueError("Missing API key")
        result = await _post(
            "https://api.openai.com/v1/chat/completions",
            {"model": model, "messages": [{"role": "user", "content": prompt}],
             "max_completion_tokens": 4096, "store": False},
            {"Authorization": f"Bearer {key}"},
        )
        usage = result.get("usage", {})
        return (result["choices"][0]["message"]["content"],
                usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
    result = await _post(
        "http://127.0.0.1:11434/api/generate",
        {"model": model, "prompt": prompt, "stream": False, "options": {"num_predict": 4096}},
        {},
    )
    return result["response"], result.get("prompt_eval_count", 0), result.get("eval_count", 0)


async def complete(prompt: str) -> str:
    provider = selected()
    model = {"mock": "mock", "openai": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
             "ollama": os.getenv("OLLAMA_MODEL", "llama3.2")}[provider]
    started = time.monotonic()
    incoming = outgoing = 0
    try:
        async with asyncio.timeout(65):
            output, incoming, outgoing = await _generate(provider, model, prompt)
        if not isinstance(output, str) or len(output) > 16000:
            raise ValueError("Invalid model response")
        output.encode("utf-8")
        status = 200
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
    except Exception:
        status = 502

    if os.getenv("FLOWPILOT_TRACEDOCK") == "1":
        elapsed = int((time.monotonic() - started) * 1000)
        with suppress(Exception):  # Optional metrics must never break a run.
            from telemetry import record
            async with asyncio.timeout(2):
                await record(model, int(incoming), int(outgoing), elapsed, status)
    if status != 200:
        raise RuntimeError("Model request failed")
    return output
