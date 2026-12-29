# NEO

NEO is a read-only shift assistant for **synthetic manufacturing data**. Its FastAPI service answers three kinds of questions with evidence from configured applications. The browser, API and local Agent Client Protocol adapter use the same question endpoint. Answers are deterministic. No model account, training data or external model call is required.

| Try asking | Where the answer comes from |
| --- | --- |
| Which aircraft are affected by part ET-1043? | NEXUS impact, an independent FOCUS graph trace, FOCUS planned finishes and the BLACKBOX job definition |
| How do FOCUS and BLACKBOX count open jobs? | FOCUS `work.open` and BLACKBOX `work.open_jobs` |
| What are the planned aircraft finish dates? | FOCUS `schedule.finish` grouped by aircraft |

The example part appears in the integration fixture. Generated shifts can have different parts. Use a single ET identifier from the current plan. Each turn is independent. An aircraft dependency alone cannot establish a delay.

## Local setup

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). Run from the repository root.

```sh
uv sync --locked
```

Set the following environment variables in the process that starts the server. Supply tokens via a secret manager or a private terminal session. Keep credentials out of files, browser code and URL parameters.

| Variable | Meaning |
| --- | --- |
| `NEO_TOKEN` | Bearer token for clients of this synthetic service. If absent, protected routes return 503. |
| `NEXUS_URL`, `NEXUS_TOKEN` | NEXUS service base URL and a separate read token for `GET /v1/impact` |
| `BLACKBOX_URL`, `BLACKBOX_TOKEN` | BLACKBOX service base URL and read token for `GET /v1/truths/work.open_jobs` |
| `FOCUS_URL`, `FOCUS_TOKEN` | FOCUS app base URL, without `/api/v1`, and a read token with `graph.read` and `metrics.read` when scoped authorization is enabled |

Use HTTPS except for loopback development. Only a local FOCUS synthetic fixture can omit its token. NEXUS must be configured for the same FOCUS and BLACKBOX sources. All three services need to be reachable for a part answer.

```sh
uv run --frozen python -m uvicorn neo.api:app --host 127.0.0.1 --port 8103
```

Open [the local assistant](http://127.0.0.1:8103/) and enter only the NEO token. The page keeps it in memory, with no application storage or cookies. Disconnect clears the conversation and token. The public UI shell and `GET /healthz` contain no application data. Health only indicates that NEO is running.

## API and application integration

A client or trusted gateway passes `Authorization: Bearer <NEO_TOKEN>` to `GET /v1/about`, `GET /v1/openapi.json` and `POST /v1/ask`. The body accepts only a question of 2–500 characters.

```sh
curl --fail-with-body http://127.0.0.1:8103/v1/ask \
  -H "Authorization: Bearer $NEO_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"question":"Which aircraft are affected by part ET-1043?"}'
```

A success has `answer`, `citations` (source, path, id and version), `plan_id`, `revision`, `shift_id`, `as_of`, `draft`, `stale` and `trace_id`. A part answer also includes `part`, `jobs` and `aircraft` with per-aircraft job counts and nullable finish times. The text previews up to five aircraft. Use the structured array for all returned rows.

- NEO reads only fixed paths with server credentials for each destination. User text cannot select a tool, supply a destination or change plans. Each valid W3C version 00 `traceparent` retains its trace ID and flags with fresh span IDs for the outgoing requests.
- Part answers check NEXUS against FOCUS plan, revision, shift, timestamp, draft state, part ID, aircraft IDs and job counts. NEO checks the referenced truth against BLACKBOX for identity, version, status and definition. A demo publication carries an explicit caveat about human approval. Snapshot checks cannot establish how recently a source ingested its data.
- FOCUS `work.open` counts unfinished work on aircraft whose 744 date has arrived. The BLACKBOX demo definition counts all jobs with open status and supplies no value. NEO never treats those definitions or the part's dependent-job count as interchangeable.
- FOCUS supplies up to 500 planned finish rows. Unknown or unreturned dates remain unknown. NEO never substitutes a cached plan, guessed completion date or generated fixture.
- Each worker accepts 12 simultaneous questions and runs at most four parallel reads per question with a 12-second budget and a 1 MiB response limit per read. The client declines redirects.
- Errors have `error.code`, `error.message`, `answer`, empty `citations` and `stale`. Handle 401 for access, 404 for missing evidence, 409 for stale or inconsistent evidence, 422 for unsupported or malformed questions, 429 for capacity and 503 for configuration or upstream failures.

For a shared installation, put authentication, authorization, rate and request-size limits at a trusted gateway. The service uses a shared demo bearer token and source-specific read identities. It has no tenant isolation, per-user delegation, approval actions or persistent history. Use synthetic data only. External OAuth, MCP server, A2A, UTCP and event distribution belong to the gateway.

## Local agent interfaces

**Agent Client Protocol.** Configure an ACP editor to run `uv run --frozen python -m neo.acp` in this checkout. Pass `NEO_URL` (for example `http://127.0.0.1:8103`) and `NEO_TOKEN` to that process. It supports ACP v1 over stdio, new sessions, text prompts, cancellation and cited agent message updates. Each process accepts 128 sessions before restart. It does not execute caller-supplied tools or read an editor workspace.

**MCP client.** For an independent local FOCUS trace, use a trusted FOCUS checkout prepared with its own dependencies and an existing, disposable synthetic SQLite demo. Set `FOCUS_MCP_ROOT` to the absolute checkout path, `FOCUS_MCP_DB` to the absolute path of its prepared application database and `FOCUS_MCP_PYTHON` to that checkout's Python executable. The executable defaults to NEO's Python when both apps share an environment.

```sh
uv run --frozen python -m neo.mcp ET-1043
```

The client starts the local FOCUS stdio server as a viewer and calls only `trace_constraints` in the `holds_up` direction. It validates the structured trace and prints the result as JSON. This diagnostic has no access to BLACKBOX or NEXUS through NEO. Use the question endpoint for cross-application evidence.

## Verification

```sh
uv run --frozen ruff format --check neo tests
uv run --frozen ruff check neo tests
uv run --frozen python -m pytest -q
node --check neo/web/ui.js
```

The offline tests use synthetic HTTP fixtures and real local ACP and MCP stdio sessions. They cover authentication, malformed questions, trace propagation, conflicting snapshots, missing evidence, definition boundaries, unknown dates, protected OpenAPI and the static UI. Node is needed only for the JavaScript syntax check.
