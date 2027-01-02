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

### Submit a job and close the tab

**Upgrading an existing queue?** Stop the API and workers, back up the queue database, then update both processes together (rebuild both images for Compose). [LeaseQueue 0.3](https://github.com/jusyind-afk/leasequeue/releases/tag/v0.3.0) adds a column on first open. Do not use the new editor against an older API: it would ignore retry keys.

Keep the local API running. From a second terminal in the same directory and environment, run `python worker.py --concurrency 2`. The Compose setup already runs both processes with one shared volume. Keep both in `mock` mode: queued workflows reject real model providers. The public Pages editor shows setup instructions only.

1. In **Jobs**, enqueue the current workflow with a 60-second delay. Cancel it and check that the attempt count stays at zero.
2. Set the delay to zero and enqueue again. Reload the page and reopen Jobs. Expand the completed job to see its output and timed steps. Pausing updates pauses polling, not execution.
3. Stop the worker, enqueue two jobs with different priorities, then run `python worker.py --once`. With one slot, only the highest-priority ready job is claimed. Restart the normal worker to drain the rest.

```text
POST /api/jobs → validate graph → LeaseQueue (SQLite or PostgreSQL) ← worker.py
                                       ↑                       ↓
GET /api/jobs/{id} ← state & result ───┘              DAG → mock / RAGForge
```

| API | Contract |
| --- | --- |
| `POST /api/jobs` | Same `graph` and `input` as `/api/run`, optional integer `priority` (−100…100) and `delay` (0…3600 seconds). Without `Idempotency-Key`, each accepted submission creates a job. |
| `GET /api/jobs` · `GET /api/jobs/{id}` | Latest 30 snapshots or one job. No lease token, graph or separate input field. |
| `DELETE /api/jobs/{id}` | Revoke queued or active work. Does not erase data. Unknown ID: 404; terminal state: 409. |

**Failure model.** Each worker process has 1–8 slots. A 15-second lease is renewed every 3 seconds. A handler error delays retries by 1 then 2 seconds. An abandoned lease becomes eligible at expiry. Claims consume the three-attempt budget, including crashes. The [queue](https://github.com/jusyind-afk/leasequeue) checks ownership and commits output plus completion in one transaction. Cancellation fences stale writes; it cannot undo side effects. This is not exactly-once execution. High priorities can starve lower ones.

**Default storage.** Both processes share a dedicated `FLOWPILOT_QUEUE` file (default `data/jobs.sqlite3`) on one machine. Job payloads and final results persist beyond the 30-job view, without application encryption or automatic pruning. Keep data outside `docs/`. Direct SSE runs and job records are separate. `python check_recovery.py` and `python check_submission.py` always use disposable SQLite queues. `python check_jobs.py --retrieval` writes jobs to a running test server and requires a worker and seeded RAGForge.

### PostgreSQL

Use this optional setup to run two workers against one database. Only **background jobs** move to PostgreSQL; saved revisions and direct runs still use SQLite. The default setup needs no extra dependencies. There is **no automatic migration** between backends. Drain the old queue and resolve uncertain submissions before switching; IDs and retry keys belong to one store.

1. Stop anything using port 8100. Set `POSTGRES_PASSWORD` and `FLOWPILOT_PG_PASSWORD` to distinct, strong owner and runtime passwords in the environment. Keep them for subsequent starts. Never commit them. The role password is set on first database volume initialization, not rotated by changing an environment variable.
2. Run `docker compose -f compose.postgres.yaml up --build -d --scale worker=2`. This standalone stack publishes only the local API, not the database. The installer creates tables; the API and workers use `job_runner` with read, insert and update rights, not schema creation or deletion.
3. Open [Jobs](http://127.0.0.1:8100/) and look for **PostgreSQL** next to the last successful refresh. Submit a mock workflow. Stop with `docker compose -f compose.postgres.yaml down` to keep the volumes.

For native Python, install `python -m pip install -r requirements-postgres.txt`. Follow [LeaseQueue's setup](https://github.com/jusyind-afk/leasequeue/tree/v0.4.0#postgresql-what-happens-when-another-worker-holds-the-first-row) to initialize a dedicated database as the owner and grant the runtime role. Set `FLOWPILOT_QUEUE_DSN` on **both** the API and every worker (e.g. `host=127.0.0.1 dbname=jobs user=job_runner`; use a libpq password file). Restart after changing configuration. One process uses up to four pooled connections. The Jobs label reads `X-Queue-Backend` from a successful list request, not a live worker count.

An unset DSN selects SQLite. An empty DSN, missing driver or offline database returns 503 on queue access rather than writing to another store. A worker that exits after a database failure must be restarted. Restore the same database before retrying. PostgreSQL skips locked jobs, so the highest **available** priority wins. CI tests two workers, an abandoned lease and a database outage. This remains a trusted single-user mock service, not a public or multi-tenant deployment.

### What if the server commits but the response disappears?

Run `python check_submission.py` after installing the requirements. It starts two temporary loopback API processes on separate ports with one disposable database, **no worker or model**. Eight concurrent requests without a key create eight records. With one shared key, one inserts and seven replay. Both processes stop; a fresh process returns the original ID and schedule. Changing the delay under that key returns 409. The experiment checks row counts, not throughput.

In **Jobs**, **Enqueue** creates a fresh UUID, even for identical inputs. After a disconnect, a 12-second timeout, a server error or an unreadable receipt, choose **Retry original submission**. This resends the original snapshot and key, **not subsequent edits**. Closing the panel is fine. Reloading the page or closing the tab loses this in-memory retry. **Discard retry** only forgets the retry; it does not cancel a job. Check the queue before starting over. The Chrome test drops the response *after* a real commit and checks both retry and intentional resubmission.

| Local API request | Response |
| --- | --- |
| First valid request with a new `Idempotency-Key` | 200, job snapshot, `Idempotency-Replayed: false` |
| Same key and request | 200, same ID, **current** snapshot, `Idempotency-Replayed: true`. No rescheduling or revival of terminal jobs. |
| Same key, different valid request | 409; original job unchanged |
| Repeated header or invalid key | 422; no insertion |

Send one case-sensitive value matching `[A-Za-z0-9._:-]{1,128}`. Use opaque values, not secrets: the database retains keys for the life of each row. Matching includes the graph (including positions), input, priority and original delay. Workflow names are trimmed, omitted priority and delay default to zero, and JSON object member order is ignored. Array order matters. A key is scoped to the queue, not a tab or a user. This applies to `POST /api/jobs` only, not SSE `/api/run` or external side effects.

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
