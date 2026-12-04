# purebullion-ai

AI service for **Pure Bullion Financial** — the Python backend behind the member Research Assistant,
AI-drafted market briefings, and signal rationales.

> Pure Bullion is a market-research and trading-community platform. This service never executes trades,
> never manages funds, and never gives personalized investment advice.

## Features

| Feature | What it does |
|---|---|
| **Research Assistant** | Member chat ("Why is MSFT moving?", "Compare AAPL vs MSFT"). LLM + tool-calling over backend data. Streams via SSE. |
| **Market briefings** | Morning snapshot, daily briefing, weekly wrap, week-ahead. Generated as drafts → admin approves → published. |
| **Signal rationale** | Plain-English explanation + SMS line for each rule-based signal. |
| **Knowledge base** | RAG over Pure Bullion commentary, methodology, and education content (pgvector). |

Not in this repo: signal engine/scanner, auth, billing, notifications, frontend.

## Architecture

```
Next.js ─► NestJS API ─► purebullion-ai ─┬─► Backend data APIs ─► trading/market platforms
                                         ├─► LLM provider (OpenAI)
                                         ├─► PostgreSQL + pgvector
                                         └─► Redis (cache, rate limits, Celery)
```

- All market data, news, earnings, and signals come from the **backend team's internal APIs**.
  This service never calls data vendors directly.
- Internal-only service. NestJS authenticates users and calls this service with a service token
  plus `X-User-Id` / `X-User-Tier`.

## Tech stack

Python 3.12 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2 (async) · Alembic · PostgreSQL 16 + pgvector ·
Redis · Celery · OpenAI SDK · httpx · structlog · pytest · ruff · mypy

## Quick start

With Docker, create `.env` from `.env.example` and fill in `POSTGRES_PASSWORD` and the application
settings. Build the image locally, then start the stack. The VPS uses the same Compose file and
pulls the image from Docker Hub.

```bash
docker buildx build --load -t tauhidhasansaa/purebullion-ai:latest .
docker compose pull postgres redis
docker compose up -d --wait --pull never
curl --fail http://localhost:8000/health/ready
```

For a host-run API, start the datastores in Docker and run the application commands on the host.

```bash
# 1. Install
uv sync

# 2. Configure
cp .env.example .env        # then fill in values (LLM_PROVIDER=fake runs without an API key)

# 3. Infra
docker compose up -d postgres redis

# 4. Database
uv run alembic upgrade head

# 5. Run
uv run fastapi dev src/pb_ai/main.py             # API → http://localhost:8000/docs
uv run celery -A pb_ai.worker worker -l info     # background jobs
uv run celery -A pb_ai.worker beat -l info       # scheduled briefings
```

If host ports `5432`, `6379`, or `8000` are occupied, set `PB_AI_POSTGRES_PORT`, `PB_AI_REDIS_PORT`,
or `PB_AI_API_PORT` in `.env`. For a host-run API, use the configured PostgreSQL password and
host ports in `DATABASE_URL` and `REDIS_URL`. Containers use the Compose service names and
container ports.

## Environment variables

Application settings are read by `pb_ai.config.Settings`. `.env.example` also lists the
host-port settings used by Compose.

| Variable | Description |
|---|---|
| `APP_ENV` | `local` / `staging` / `production` |
| `LOG_LEVEL` | `INFO` by default |
| `SERVICE_TOKEN` | Token NestJS must send to call this service |
| `BACKEND_API_BASE_URL` | Backend internal AI API, e.g. `http://localhost:5000/api/v1/internal/ai` |
| `BACKEND_API_TOKEN` | Token this service uses to call the backend (= backend `AI_SERVICE_TOKEN`) |
| `BACKEND_API_TIMEOUT_S` | Request timeout for backend calls (default `10`) |
| `BACKEND_API_MAX_RETRIES` | Retries on timeouts / 5xx (not on `503 DATA_UNAVAILABLE`), default `2` |
| `LLM_PROVIDER` | `openai` (default) or `fake` (canned answers, no key — local wiring checks only) |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` | LLM provider credentials / optional base URL |
| `LLM_MODEL` | Chat model for the assistant |
| `LLM_MODEL_CONTENT` | Model for briefings / rationales |
| `LLM_TEMPERATURE` / `LLM_TIMEOUT_S` | Sampling temperature / request timeout |
| `EMBEDDING_MODEL` / `EMBEDDING_DIMENSIONS` | Embedding model; dimensions must match the migration (`1536`) |
| `DATABASE_URL` | PostgreSQL URL. Render's standard internal `postgresql://` URL is accepted |
| `REDIS_URL` | `redis://localhost:6379/0` |
| `POSTGRES_PASSWORD` | Compose PostgreSQL password. Use hexadecimal characters and keep the same value for an existing database volume |
| `PB_AI_API_PORT` / `PB_AI_POSTGRES_PORT` / `PB_AI_REDIS_PORT` | Compose loopback ports, default `8000` / `5432` / `6379` |
| `TIER_LIMITS_JSON` | Per-tier message limits per window, e.g. `{"basic": 20, "pro": 100}` (values TBD). Tiers not listed have no assistant access |
| `TIER_MODELS_JSON` | Optional per-tier model override, e.g. `{"pro": "gpt-4o"}` |
| `RATE_LIMIT_WINDOW_S` | Rate-limit window (default `86400`) |
| `ASSISTANT_MAX_TOOL_ROUNDS` / `ASSISTANT_HISTORY_MESSAGES` / `ASSISTANT_MAX_MESSAGE_CHARS` | Agent loop limits |
| `CACHE_TTL_*_S` | Redis TTLs for backend data (quote, overview, history, profile, earnings, news, signals) |
| `RAG_CHUNK_CHARS` / `RAG_CHUNK_OVERLAP_CHARS` | Knowledge-base chunking |
| `BRIEFING_SCHEDULE_ENABLED` | Enable Celery beat briefing drafts (default `false`) |
| `MARKET_TIMEZONE` | `America/New_York` |

## Render deployment

- Set `DATABASE_URL` and `REDIS_URL` on the AI service to the PostgreSQL and Key Value internal
  URLs. The resources must share a workspace and region with the service to use these URLs.
  [Render Postgres connections](https://render.com/tutorials/postgres-on-render/connection-strings) ·
  [Render Key Value connections](https://render.com/docs/key-value#connect-to-your-key-value-instance)
- Leave Render's **Docker Command** setting blank so it uses the Dockerfile's default command.
  The default runs `alembic upgrade head`, then starts the API on Render's `PORT`.
  [Render Docker settings](https://render.com/docs/docker#building-from-a-dockerfile)
- Set the AI health check path to `/health/ready`. After deployment, verify that both dependencies
  report `true`. Check `PB_AI_BASE_URL`, the matching service tokens, and the tier mapping in the
  [backend integration contract](docs/BACKEND_AI_INTEGRATION.md#2-config-and-credentials).

## VPS deployment without a checkout

Copy `docker-compose.yml` and `.env.example` to the VPS. Rename the example to `.env` and set
`APP_ENV=production`, the service credentials, tier limits, and a hexadecimal `POSTGRES_PASSWORD`
for a new database. Compose sets the internal PostgreSQL and Redis URLs and stores their data in
Docker volumes.

Publish the image to Docker Hub from a machine with the source and registry access. Use the VPS
architecture for `--platform`, such as `linux/amd64` for an x86-64 VPS.

```bash
docker buildx build --platform linux/amd64 --push -t tauhidhasansaa/purebullion-ai:latest .
```

Start the services from the directory containing the VPS files. Sign in to Docker Hub on the
VPS first if the image is private. The migration container exits after a successful upgrade.
The API, worker, and scheduler run continuously.

```bash
docker compose pull
docker compose up -d --wait --pull never
curl --fail http://127.0.0.1:8000/health/ready
```

If NestJS runs on Render, point its `PB_AI_BASE_URL` at a protected HTTPS endpoint on the VPS
that proxies to the API's loopback port. All published ports bind to loopback.

## API

Interactive docs at `/docs` when running locally.

| Method | Path | Description |
|---|---|---|
| POST | `/v1/chat` | Send a message, receive an SSE stream (`token`, `tool_call`, `done`, `error` events) |
| GET | `/v1/chat/conversations/{id}` | Conversation history |
| POST | `/v1/briefings/generate` | Generate a briefing draft (internal/admin) |
| POST | `/v1/signals/rationale` | Generate rationale + SMS line for a signal |
| POST | `/v1/knowledge/ingest` | Ingest or re-embed a content item |
| GET | `/health` | Liveness |
| GET | `/health/ready` | Readiness (database + Redis) |

All `/v1/*` routes require `Authorization: Bearer <SERVICE_TOKEN>`. Chat routes also require
`X-User-Id` and `X-User-Tier`. Errors use `{"error": {"code", "message"}}`.

### Chat SSE events

| Event | Data | Notes |
|---|---|---|
| `meta` | `{conversation_id}` | First event |
| `tool_call` | `{name, status}` | `started` / `completed` / `failed` (no payloads) |
| `token` | `{text, html}` | Append the text or HTML fragment as the answer streams |
| `replace` | `{text, html}` | Replace the preview with the full checked answer or fallback |
| `done` | `{conversation_id, message_id, replaced, usage}` | Last event on success |
| `error` | `{code, message}` | Last event on failure |

Tool status and answer fragments stream as they become available. The final answer includes the full
rendered HTML, which is also available for assistant messages in conversation history.

## Backend data API

Market, news, earnings and signal data come only from the backend's internal API
(`/api/v1/internal/ai/*`, all `GET`, Bearer `AI_SERVICE_TOKEN`): `market-overview`, `quote/:symbol`,
`quotes`, `history/:symbol`, `profile/:symbol`, `movers`, `earnings`, `news`, `signals`,
`signals/:signalId`. Response models live in `src/pb_ai/providers/backend_models.py`; test fixtures
in `tests/fixtures/backend/` mirror the backend's examples.

## Project structure

```
src/pb_ai/
├── api/          # FastAPI routers
├── assistant/    # agent loop, tools, guardrails
├── content/      # briefings + signal rationale
├── rag/          # chunking, embeddings, retrieval
├── providers/    # backend data client, LLM, embeddings (+ fakes)
├── db/           # models, session, repositories
├── core/         # auth, rate limits, compliance, errors, logging
├── prompts.py    # prompt loader
├── config.py     # settings
├── worker.py     # Celery
└── main.py
prompts/          # versioned prompt files
tests/            # unit, integration, evals
```

## Prompts

Prompts live in `prompts/` as Markdown with YAML front matter (`name`, `version`, `variables`).

| File | Used by |
|---|---|
| `assistant_system.md` | Research Assistant system prompt |
| `daily_briefing.md` | Briefing generator (JSON output) |
| `signal_rationale.md` | Signal rationale generator (JSON output) |

Changing a prompt → bump its `version` and update/add an eval case.

## Testing

```bash
uv run pytest            # unit + integration — no real LLM or backend calls
uv run pytest -m eval    # behaviour evals against the real LLM (costs money)
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

## Compliance guardrails

- Every market number shown must come from backend data in the same turn — no model memory.
- Personalized buy/sell/sizing requests are declined and redirected to research.
- Signals are reported exactly as published; the AI never creates or alters them.
- Generated briefings and signal rationales include a standard disclaimer supplied by code.
- Every conversation turn is stored in an append-only audit log.

See [AGENTS.md](AGENTS.md) for the full rules.

## For coding agents

- [AGENTS.md](AGENTS.md) — project rules for any coding agent
- [CLAUDE.md](CLAUDE.md) — Claude Code specifics (imports AGENTS.md)
- `.claude/settings.json` — Claude Code permissions
