"""Celery tasks. Each task builds its own container (own event loop) and closes it."""

import asyncio
from typing import cast, get_args

from pb_ai.config import get_settings
from pb_ai.container import build_container
from pb_ai.content.briefings import BriefingType
from pb_ai.core.logging import configure_logging, get_logger
from pb_ai.worker import celery_app

log = get_logger(__name__)


async def _generate(briefing_type: BriefingType) -> str:
    container = build_container(get_settings())
    try:
        draft = await container.briefings().generate(briefing_type)
        return str(draft.id)
    finally:
        await container.aclose()


@celery_app.task(  # type: ignore[untyped-decorator]
    name="pb_ai.generate_briefing",
    autoretry_for=(Exception,),
    dont_autoretry_for=(ValueError,),
    retry_backoff=60,
    max_retries=3,
)
def generate_briefing(briefing_type: str) -> str:
    if briefing_type not in get_args(BriefingType):
        raise ValueError(f"unknown briefing type: {briefing_type}")
    configure_logging(get_settings().log_level)
    draft_id = asyncio.run(_generate(cast(BriefingType, briefing_type)))
    log.info("briefing_task_done", briefing_type=briefing_type, draft_id=draft_id)
    return draft_id
