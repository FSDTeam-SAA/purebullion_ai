FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY prompts ./prompts
COPY alembic ./alembic
COPY alembic.ini README.md ./
RUN uv sync --frozen --no-dev

RUN useradd --system --uid 10001 app
USER app
EXPOSE 8000
CMD ["/bin/sh", "-c", "/opt/venv/bin/alembic upgrade head && exec /opt/venv/bin/uvicorn pb_ai.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --proxy-headers"]
