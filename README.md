# FlowPilot

[Open the workflow editor](https://jusyind-afk.github.io/flowpilot/) · [简体中文](README.zh-CN.md)

Draw a small directed acyclic graph, run a message through it and inspect the output of each step. The hosted demo is a **browser simulator**, not a public inference endpoint. It does not need a key. The optional local Python service executes independent branches concurrently, streams node events and keeps revision history.

![Support triage: the urgent path executes while the standard queue is skipped](preview.png)

## Try two paths in a minute

1. Open **Support triage** and press **Run workflow**. The input contains `urgent`: the top path runs and the ordinary queue is marked `skipped`.
2. Replace the input with `Routine` and run again. The result is `Standard queue: Routine`, with no model call. Click a timeline entry to inspect its value.
3. Select **Parallel review**. The risks and actions prompts receive the same input. They join in connection order, even when the second one finishes first. The browser simulates steps sequentially; the Python scheduler can run both at once.

Drag nodes to reposition them. Click a node to edit it; drag between ports to connect. Select a node or edge and press Delete to remove it. Export JSON before closing a static session. Import validates the graph before replacing the current workflow.

## Run locally

Python 3.11+ is sufficient for the included frontend build. In a virtual environment at the repository root:

```sh
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8100 --no-proxy-headers --no-access-log
```

Alternatively, `docker compose up --build` runs a loopback-only mock deployment with a persistent volume. Visit [localhost](http://127.0.0.1:8100/) and check for **Local · mock**. **Save revision** allocates a new version per workflow name. **Versions and runs** loads saved graphs and displays final outputs. No process on port 8100 is required for the hosted simulator.

### Search evidence without a model

Select **Knowledge search** and run `reset password link`. Inspect `reset.md:1-3`, the expiry time and each step's duration. The public simulator searches four bundled articles, not your computer or another tab. Browser revisions and runs (latest 30 each) disappear on reload. Save a revision, change examples, open **Versions and runs** and compare against the editor or open a copy. Switch theme or UI language in the toolbar.

For private documents, run FlowPilot natively as above. In a second terminal inside [RAGForge](https://github.com/jusyind-afk/ragforge) install its requirements and run `python -m uvicorn kb:app --host 127.0.0.1 --port 8200 --no-proxy-headers`. Import a trusted file in [the library](http://127.0.0.1:8200/knowledge.html). The **Retrieve** node sends the expanded query (1–500 characters) to the fixed loopback `/api/search` endpoint and returns up to three passages. A separate Docker container cannot reach the host via loopback.

Run history stores timing and state, not intermediate values, **but final outputs can contain complete passages**. Deleting the source does not erase those copies. Connecting retrieved content to a hosted model can transmit it externally; treat retrieved instructions as untrusted. `python check_retrieval.py` is an integration check for disposable local databases only. It adds a temporary file, verifies a citation, removes it and checks for a miss. CI uses a pinned RAGForge checkout.

### Model selection

Set server environment variables before starting Uvicorn. The browser never accepts credentials or model endpoints.

| `FLOWPILOT_PROVIDER` | Behavior |
| --- | --- |
| `mock` (default) | Prefix the prompt with `[mock] `. No inference. |
| `ollama` | Use an already running local Ollama at `127.0.0.1:11434`, `OLLAMA_MODEL` defaults to `llama3.2`. |
| `openai` | Send prompts to OpenAI Chat Completions using server-only `OPENAI_API_KEY` and `OPENAI_MODEL` (default `gpt-4o-mini`). This can incur charges, including on retries. |

Optional: run [TraceDock](https://github.com/jusyind-afk/tracedock) separately on the same host at `127.0.0.1:8000`. Set `FLOWPILOT_TRACEDOCK=1` and supply `FLOWPILOT_INPUT_RATE` and `FLOWPILOT_OUTPUT_RATE` in USD per million tokens (both default to zero). Only model name, token counts, elapsed time, status and rates are sent. Mock counts are estimates of one token per four characters, rounded up. Reporting is best effort. Loopback inside a container is not the Docker host; use native processes for this combination.

## Execution contract

```text
React Flow → POST /api/run → FastAPI → graph validation → asyncio.TaskGroup
                 ↑              ↓                               ↓
              node SSE       SQLite                    mock / local / hosted
```

- One input and one output. Every node must be on a path between them. Cycles and duplicate connections are rejected. Limits: 32 nodes, 100 edges, 4,000 characters per node or input and 16,000 per intermediate value.
- Template and LLM nodes substitute the literal `{{input}}` with active parent outputs joined by newlines. No expression evaluation. **Contains** does case-sensitive substring matching and requires both yes and no branches. A node with only inactive parents is skipped.
- Each task waits only for its own parents. A model call can retry up to twice; failure cancels remaining work. Disconnecting the local stream cancels pending tasks, not external calls already processed. There is no checkpoint resume or exactly-once guarantee.
- `POST /api/run` accepts `{"graph": <exported object>, "input": "Routine"}` and emits SSE `data:` JSON records for node transitions, then `complete` or `failed`. This is node-level progress, not token streaming. `POST /api/workflows` saves the graph object itself. `GET /api/workflows` and `GET /api/runs` return the latest 30 entries. `GET /api/info` reports the provider.

**Privacy:** single-user, no authentication. Keep it on loopback. The unencrypted SQLite database (`FLOWPILOT_DB`, default `data/flowpilot.sqlite3`) retains saved graph revisions and the most recent 30 final run outputs, which may contain input text. Never use `docs/` for the database, private prompts or credentials. Review imported graphs before enabling a real provider.

## Development

Run `python -m unittest discover -s tests -v`. For the editor use Node 24 from `web/`: `npm ci --ignore-scripts`, `npm run typecheck`, `npm test`, `npm run build`. The last command replaces `docs/` with the static Vite build. CI also exercises the browser, local SSE and Compose with the mock provider. Real inference is not part of the test suite.
