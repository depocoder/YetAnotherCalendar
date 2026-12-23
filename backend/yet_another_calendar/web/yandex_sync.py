"""Periodic, server-side synchronization shared by all Uvicorn workers."""
import asyncio
from datetime import date, datetime, timedelta
from uuid import UUID

from loguru import logger
from redis.asyncio import ConnectionPool, Redis

from .api.mts import integration as mts
from .api.mts import yandex
from .api.mts.schema import MtsLinkBody, layer_id

INTERVAL = 15 * 60
_CLAIM = "mts:yandex:sync"


async def sync_once(pool: ConnectionPool, today: date) -> int:
    """Fetch each admission year separately. Resolve shared lessons before writing."""
    sources = await mts.get_calendars(pool)
    last = today + timedelta(days=6)
    proposals: dict[UUID, MtsLinkBody | None] = {}
    for year, url in sources.calendars.items():
        try:
            async with asyncio.timeout(60):
                webinars = await yandex.fetch_webinars(layer_id(url), today, last)
                if not any(item.url for item in webinars):
                    continue
                lessons = await yandex.fetch_lessons(year, today, last)
                links = yandex.match(lessons, webinars)
        except Exception as exc:
            # A broken calendar must not suppress the other cohorts. Never log upstream payloads.
            logger.warning("Calendar synchronization failed for {} ({})", year, type(exc).__name__)
            continue
        for link in links:
            previous = proposals.setdefault(link.lesson_id, link)
            if previous is not None and previous.url != link.url:
                proposals[link.lesson_id] = None

    if not proposals or sources != await mts.get_calendars(pool):
        return 0
    written = 0
    for proposal in proposals.values():
        if proposal is not None and await mts.save_yandex_link(pool, proposal):
            written += 1
    return written


async def run(pool: ConnectionPool) -> None:
    """Run on startup and every 15 minutes. Keep the claim for the full interval."""
    while True:
        try:
            async with asyncio.timeout(INTERVAL - 30), Redis(connection_pool=pool) as redis:
                if await redis.set(_CLAIM, "1", nx=True, ex=INTERVAL):
                    written = await sync_once(pool, datetime.now(yandex.MOSCOW).date())
                    logger.info("Yandex Calendar synchronization saved {} webinar links", written)
                # Workers started later use the same deadline. Fetch time is part of the interval.
                delay = max(1.0, await redis.pttl(_CLAIM) / 1000)
        except Exception as exc:
            logger.warning("Yandex Calendar sync unavailable ({})", type(exc).__name__)
            delay = 30
        await asyncio.sleep(delay)
