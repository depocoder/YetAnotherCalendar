import datetime
import uuid
from collections import Counter
from typing import Any

from fastapi import HTTPException
from redis.asyncio import ConnectionPool, Redis
from redis.asyncio.client import Pipeline
from redis.utils import str_if_bytes
from starlette import status
from loguru import logger

from yet_another_calendar.settings import settings
from .. import upstream_health
from .schema import (
    MtsLinkBody, MtsLinkPatch, MtsLinkPut, MtsRedirectMetrics, RedirectWindow, YandexCalendars, calendar_url,
)

LINK_KEY_PREFIX: str = "mtslink"
COURSE_KEY_PREFIX: str = "mtscourse"
_AUTO = b"yandex"
_DELETED = b"deleted"
_CALENDARS_KEY = "mts:yandex:calendars"
# Window name -> length in days. Reported side by side in the tutor panel.
REDIRECT_WINDOWS: dict[str, int] = {"week": 7, "month": 30}
_TOTAL_FIELD = "total"
_COURSE_PREFIX = "course:"


def _key(lesson_id: uuid.UUID) -> str:
    return f"{LINK_KEY_PREFIX}:{lesson_id}"


def _course_key(lesson_id: uuid.UUID) -> str:
    return f"{COURSE_KEY_PREFIX}:{lesson_id}"


def _source_key(lesson_id: uuid.UUID) -> str:
    return f"mtssource:{lesson_id}"


def _now() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.UTC)


def _redirect_key(day: datetime.date) -> str:
    return f"{settings.redis_redirect_metrix_prefix}:{day.isoformat()}"


def _missing_link() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="URL for this lesson is not found")


async def get_calendars(redis_pool: ConnectionPool) -> YandexCalendars:
    async with Redis(connection_pool=redis_pool) as redis:
        raw = await redis.get(_CALENDARS_KEY)
    if raw is None:
        # A saved empty mapping intentionally disables all cohorts.
        return YandexCalendars(calendars={year: calendar_url(layer) for year, layer in settings.yandex_layers.items()})
    return YandexCalendars.model_validate_json(raw)


async def save_calendars(redis_pool: ConnectionPool, sources: YandexCalendars) -> None:
    async with Redis(connection_pool=redis_pool) as redis, redis.pipeline() as pipe:
        pipe.set(_CALENDARS_KEY, sources.model_dump_json())
        if not sources.calendars:
            upstream_health.clear_yandex_status(pipe)
        await pipe.execute()


async def save_link(
    redis_pool: ConnectionPool, lesson_id: uuid.UUID, url: str, course: str | None = None,
) -> None:
    """Keep the original POST upsert, including clients that send no course."""
    async with Redis(connection_pool=redis_pool) as redis, redis.pipeline() as pipe:
        pipe.set(_key(lesson_id), url, ex=settings.redis_events_time_live)
        pipe.delete(_source_key(lesson_id))
        if course:
            pipe.set(_course_key(lesson_id), course, ex=settings.redis_events_time_live)
        await pipe.execute()


async def save_yandex_link(redis_pool: ConnectionPool, link: MtsLinkBody) -> bool:
    """Only update our own imports. An existing unmarked link belongs to a tutor."""
    key, source = _key(link.lesson_id), _source_key(link.lesson_id)
    url = str(link.url)

    async def write(pipe: Pipeline) -> bool:
        current, owner = await pipe.mget([key, source])
        if owner == _DELETED or (current and owner != _AUTO) or current == url.encode():
            return False
        ttl = settings.redis_events_time_live
        pipe.multi()
        pipe.set(key, url, ex=ttl)
        pipe.set(source, _AUTO, ex=ttl)
        if link.course:
            pipe.set(_course_key(link.lesson_id), link.course, ex=ttl)
        return True

    async with Redis(connection_pool=redis_pool) as redis:
        return await redis.transaction(write, key, source, value_from_callable=True)


async def read_link(redis_pool: ConnectionPool, lesson_id: uuid.UUID) -> MtsLinkBody:
    async with Redis(connection_pool=redis_pool) as redis:
        url, course = await redis.mget([_key(lesson_id), _course_key(lesson_id)])
    if not url:
        raise _missing_link()
    return MtsLinkBody.model_validate({"lessonId": lesson_id, "url": str_if_bytes(url), "course": course})


async def get_link(redis_pool: ConnectionPool, lesson_id: uuid.UUID) -> str:
    return str((await read_link(redis_pool, lesson_id)).url)


async def update_link(
    redis_pool: ConnectionPool, lesson_id: uuid.UUID, body: MtsLinkPatch,
) -> MtsLinkBody:
    """WATCH prevents an edit racing with DELETE or expiry from recreating the link."""
    key, course_key = _key(lesson_id), _course_key(lesson_id)

    async def write(pipe: Pipeline) -> MtsLinkBody:
        ttl = await pipe.pttl(key)
        if ttl in {-2, 0}:
            raise _missing_link()
        course = body.course if isinstance(body, MtsLinkPut) else await pipe.get(course_key)
        link = MtsLinkBody(lessonId=lesson_id, url=body.url, course=str_if_bytes(course) if course else None)
        pipe.multi()
        pipe.set(key, str(link.url), keepttl=True)
        pipe.delete(_source_key(lesson_id))
        if isinstance(body, MtsLinkPut):
            if link.course:
                pipe.set(course_key, link.course, px=ttl if ttl > 0 else None)
            else:
                pipe.delete(course_key)
        return link

    async with Redis(connection_pool=redis_pool) as redis:
        return await redis.transaction(write, key, course_key, value_from_callable=True)


async def delete_link(redis_pool: ConnectionPool, lesson_id: uuid.UUID) -> None:
    """Keep an explicit tutor deletion from being undone on the next import."""
    key = _key(lesson_id)

    async def remove(pipe: Pipeline) -> None:
        if not await pipe.exists(key):
            raise _missing_link()
        pipe.multi()
        pipe.delete(key, _course_key(lesson_id))
        pipe.set(_source_key(lesson_id), _DELETED, ex=settings.redis_events_time_live)

    async with Redis(connection_pool=redis_pool) as redis:
        await redis.transaction(remove, key)


async def get_course(redis_pool: ConnectionPool, lesson_id: uuid.UUID) -> str | None:
    """The course a lesson belongs to, if it was known when the link was saved."""
    async with Redis(connection_pool=redis_pool) as redis:
        course = await redis.get(_course_key(lesson_id))
    return str_if_bytes(course) if course else None


async def get_links(redis_pool: ConnectionPool, lesson_ids: list[uuid.UUID]) -> dict[str, str]:
    """Get URLs for multiple lesson IDs from Redis."""
    async with Redis(connection_pool=redis_pool) as redis:
        keys = [_key(lesson_id) for lesson_id in lesson_ids]
        urls = await redis.mget(keys)

        result = {}
        for lesson_id, url in zip(lesson_ids, urls, strict=False):
            if url:
                result[str(lesson_id)] = str_if_bytes(url)

        return result


async def count_redirect(
    redis_pool: ConnectionPool, lesson: uuid.UUID | MtsLinkBody, now: datetime.datetime | None = None,
) -> None:
    """
    Count one follow-through of a link left on a lesson.

    Only counters are kept - one per day, plus one per day and course - so
    the metric is anonymous by construction: nothing about who followed the
    link is stored, and repeated follow-throughs by the same person all count.

    Never raises - a statistic must not cost anyone their webinar.
    """
    key = _redirect_key((now or _now()).date())
    try:
        course = lesson.course if isinstance(lesson, MtsLinkBody) else await get_course(redis_pool, lesson)
        async with Redis(connection_pool=redis_pool) as redis, redis.pipeline(transaction=False) as pipe:
            pipe.hincrby(key, _TOTAL_FIELD, 1)
            if course:
                pipe.hincrby(key, f"{_COURSE_PREFIX}{course}", 1)
            pipe.expire(key, settings.redis_redirect_metrix_live)
            await pipe.execute()
    except Exception:
        logger.exception("Can't count a redirect to a webinar")


def _decode_bucket(raw: dict[Any, Any]) -> dict[str, int]:
    decoded: dict[str, int] = {}
    for field, value in raw.items():
        name = field.decode() if isinstance(field, bytes) else str(field)
        try:
            decoded[name] = int(value)
        except (TypeError, ValueError):
            continue
    return decoded


def _window(buckets: list[dict[str, int]]) -> RedirectWindow:
    courses: Counter[str] = Counter()
    for bucket in buckets:
        for field, count in bucket.items():
            if field.startswith(_COURSE_PREFIX):
                courses[field.removeprefix(_COURSE_PREFIX)] += count
    return RedirectWindow(
        redirects=sum(bucket.get(_TOTAL_FIELD, 0) for bucket in buckets),
        courses=dict(courses.most_common()),
    )


async def count_redirects(
    redis_pool: ConnectionPool, now: datetime.datetime | None = None,
) -> MtsRedirectMetrics:
    """How often the links were followed over each of the REDIRECT_WINDOWS."""
    today = (now or _now()).date()
    longest = max(REDIRECT_WINDOWS.values())
    # Newest first, so a window is simply the head of the list.
    days = [today - datetime.timedelta(days=offset) for offset in range(longest)]
    async with Redis(connection_pool=redis_pool) as redis, redis.pipeline(transaction=False) as pipe:
        for day in days:
            pipe.hgetall(_redirect_key(day))
        raw_buckets = await pipe.execute()
    buckets = [_decode_bucket(raw) for raw in raw_buckets]
    return MtsRedirectMetrics(
        week=_window(buckets[:REDIRECT_WINDOWS["week"]]),
        month=_window(buckets[:REDIRECT_WINDOWS["month"]]),
    )
