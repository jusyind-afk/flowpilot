"""Best-effort, explicit opt-in for a separate TraceDock instance on loopback."""
import logging
import os

import httpx


async def record(model: str, input_tokens: int, output_tokens: int,
                 latency_ms: int, status: int) -> None:
    if os.getenv('FLOWPILOT_TRACEDOCK') != '1':
        return
    event = {
        'model': model, 'input_tokens': input_tokens, 'output_tokens': output_tokens,
        'latency_ms': latency_ms, 'status': status,
        'input_usd_per_million': os.getenv('FLOWPILOT_INPUT_RATE', '0'),
        'output_usd_per_million': os.getenv('FLOWPILOT_OUTPUT_RATE', '0'),
    }
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=1, follow_redirects=False) as client:
            response = await client.post('http://127.0.0.1:8000/api/events', json=event)
            response.raise_for_status()
    except httpx.HTTPError:
        # A failure here must not trigger retries of a billable inference.
        logging.getLogger(__name__).warning('TraceDock unavailable or rejected usage metadata')
