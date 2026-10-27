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

```bash
# 1. Install
uv sync

# 2. Configure
cp .env.example .env        # then fill in values

# 3. Infra
docker compose up -d postgres redis

# 4. Database
uv run alembic upgrade head

# 5. Run
uv run fastapi dev src/pb_ai/main.py             # API → http://localhost:8000/docs
uv run celery -A pb_ai.worker worker -l info     # background jobs
uv run celery -A pb_ai.worker beat -l info       # scheduled briefings
```

## Environment variables

| Variable | Description |
|---|---|
| `APP_ENV` | `local` / `staging` / `production` |
| `SERVICE_TOKEN` | Token NestJS must send to call this service |
| `BACKEND_API_BASE_URL` | Base URL of the backend data APIs |
| `BACKEND_API_TOKEN` | Token this service uses to call the backend |
| `BACKEND_API_TIMEOUT_S` | Request timeout for backend calls (default `10`) |
| `OPENAI_API_KEY` | LLM provider key |
| `LLM_MODEL` | Chat model for the assistant |
| `LLM_MODEL_CONTENT` | Model for briefings / rationales |
| `EMBEDDING_MODEL` | Embedding model for the knowledge base |
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host:5432/db` |
| `REDIS_URL` | `redis://localhost:6379/0` |
| `TIER_LIMITS_JSON` | Per-tier daily message limits, e.g. `{"basic": 20, "pro": 100}` (values TBD) |
| `LOG_LEVEL` | `INFO` by default |

## API

Interactive docs at `/docs` when running locally.

| Method | Path | Description |
|---|---|---|
| POST | `/v1/chat` | Send a message, receive an SSE stream (`token`, `tool_call`, `done`, `error` events) |
| GET | `/v1/chat/conversations/{id}` | Conversation history |
| POST | `/v1/briefings/generate` | Generate a briefing draft (internal/admin) |
| POST | `/v1/signals/rationale` | Generate rationale + SMS line for a signal |
| POST | `/v1/knowledge/ingest` | Ingest or re-embed a content item |
| GET | `/health` | Health check |

All `/v1/*` routes require `Authorization: Bearer <SERVICE_TOKEN>`.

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
- A standard disclaimer is appended by code to every response and generated item.
- Every conversation turn is stored in an append-only audit log.

See [AGENTS.md](AGENTS.md) for the full rules.

## For coding agents

- [AGENTS.md](AGENTS.md) — project rules for any coding agent
- [CLAUDE.md](CLAUDE.md) — Claude Code specifics (imports AGENTS.md)
- `.claude/settings.json` — Claude Code permissions
