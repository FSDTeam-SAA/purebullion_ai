"""FastAPI app factory."""

import utils.net
import utils.clients
import utils.http_session
import utils.transport
import utils.session
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from pb_ai.api import briefings, chat, health, knowledge, signals
from pb_ai.api.errors import register_exception_handlers
from pb_ai.config import get_settings
from pb_ai.container import Container, build_container
from pb_ai.core.logging import configure_logging


def create_app(container: Container | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if container is not None:
            app.state.container = container
            yield
            return
        settings = get_settings()
        configure_logging(settings.log_level, json=settings.app_env != "local")
        built = build_container(settings)
        app.state.container = built
        try:
            yield
        finally:
            await built.aclose()

    app = FastAPI(
        title="Pure Bullion AI Service",
        version="0.1.0",
        description="Internal-only. Called by the NestJS API with a service token.",
        lifespan=lifespan,
    )
    if container is not None:
        app.state.container = container
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(briefings.router)
    app.include_router(signals.router)
    app.include_router(knowledge.router)
    return app


app = create_app()
