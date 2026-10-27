# CLAUDE.md

@AGENTS.md

## Claude Code specifics

- **Plan before editing** anything in `assistant/`, `core/compliance.py`, or `prompts/` —
  these carry compliance weight. Summarize the plan, then implement.
- Before saying a task is done, run:
  `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest`
- Never read or edit `.env` / `.env.local` / `.env.production`. Use `.env.example`.
- Never edit an Alembic migration that already exists; create a new one.
- Never call the real LLM or backend data APIs from tests; use the `Fake*` providers and `tests/fixtures/backend/`.
- All market/news/signal data comes from the backend team's APIs via `providers/backend_client.py`.
  Never add a market-data or news vendor SDK, and never scrape.
- Don't run `pytest -m eval` unless asked (it costs money).
- Prefer small, focused diffs. Don't refactor unrelated code.
- If a requirement touches an open question in AGENTS.md §12, stop and ask.
- Keep replies and commit messages short. Commit format: `type(scope): summary`
  (e.g. `feat(assistant): add get_earnings_calendar tool`).
