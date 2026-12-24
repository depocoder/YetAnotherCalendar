"""Periodic, server-side synchronization shared by all Uvicorn workers."""
import asyncio
from datetime import date, datetime, timedelta
from uuid import UUID

from loguru import logger
from redis.asyncio import ConnectionPool, Redis

from .api import upstream_health
from .api.mts import integration as mts
from .api.mts import yandex
from .api.mts.schema import MtsLinkBody, layer_id

INTERVAL = upstream_health.YANDEX_INTERVAL
_CLAIM = "mts:yandex:sync"


async def sync_once(pool: ConnectionPool, today: date) -> int:
    """Fetch each admission year separately. Resolve shared lessons before writing."""
    sources = await mts.get_calendars(pool)
    last = today + timedelta(days=6)
    proposals: dict[UUID, MtsLinkBody | None] = {}
    outcomes: list[upstream_health.Outcome] = []
    successful = 0
    for year, url in sources.calendars.items():
        try:
            async with asyncio.timeout(60):
                webinars = await yandex.fetch_webinars(layer_id(url), today, last, outcomes=outcomes)
                # Empty calendars and later Modeus errors are still successful Yandex reads.
                successful += 1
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

    await upstream_health.record_yandex_sync(
        pool, outcomes, attempted=len(sources.calendars), successful=successful,
    )
    if not sources.calendars:
        return 0
    if sources != await mts.get_calendars(pool):
        # A tutor changed sources while the worker was running. Retain the
        # HTTP counts, but don't publish old sync state for the new settings.
        await upstream_health.record_yandex_sync(pool, [], attempted=0, successful=0)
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
