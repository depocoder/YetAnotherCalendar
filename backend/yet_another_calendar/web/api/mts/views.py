import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from redis.asyncio import ConnectionPool

from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.auth.utils import verify_tutor_token
from . import integration
from .schema import MtsLinkBody, MtsLinkPatch, MtsLinkPut, MtsLinkRequest, MtsLinkResponse, MtsLinkSaved
from .schema import MtsRedirectMetrics, YandexCalendars
from ...lifespan import get_redis_pool

router = APIRouter()
_AUTH_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Invalid tutor token"},
    403: {"description": "Tutor credentials required"},
}
_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No link for this lesson"}}
_EDIT_ERRORS = {**_AUTH_ERRORS, **_NOT_FOUND}


@router.get("/yandex-calendars", summary="Read calendar sources by admission year", responses=_AUTH_ERRORS)
async def get_calendars(
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> YandexCalendars:
    return await integration.get_calendars(redis)


@router.put("/yandex-calendars", summary="Replace calendar sources by admission year", responses=_AUTH_ERRORS)
async def save_calendars(
        body: YandexCalendars,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> YandexCalendars:
    await integration.save_calendars(redis, body)
    return body


@router.post("/link", summary="Create or overwrite a webinar link", responses=_AUTH_ERRORS)
async def add_link(
        body: MtsLinkBody,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> MtsLinkSaved:
    """Tutor only. Saving again replaces the address and renews the link lifetime."""
    await integration.save_link(redis, body.lesson_id, str(body.url), body.course)
    return MtsLinkSaved()


@router.get("/link/{lesson_id}", summary="Read a webinar link without following it", responses=_NOT_FOUND)
async def read_link(
        lesson_id: uuid.UUID,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
) -> MtsLinkBody:
    """Return the address and course without incrementing the redirect counters."""
    return await integration.read_link(redis, lesson_id)


@router.put("/link/{lesson_id}", summary="Replace a webinar link and course", responses=_EDIT_ERRORS)
async def replace_link(
        lesson_id: uuid.UUID,
        body: MtsLinkPut,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> MtsLinkBody:
    """Tutor only. Omit the course to clear it. The original expiration stays in effect."""
    return await integration.update_link(redis, lesson_id, body)


@router.patch("/link/{lesson_id}", summary="Change only the webinar URL", responses=_EDIT_ERRORS)
async def edit_link_url(
        lesson_id: uuid.UUID,
        body: MtsLinkPatch,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> MtsLinkBody:
    """Tutor only. Keep the existing course and expiration."""
    return await integration.update_link(redis, lesson_id, body)


@router.delete(
    "/link/{lesson_id}", summary="Remove a webinar link", responses=_EDIT_ERRORS,
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_link(
        lesson_id: uuid.UUID,
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> Response:
    """Tutor only. Remove the address and course while retaining past redirect counts."""
    await integration.delete_link(redis, lesson_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/links", summary='get links for multiple lesson IDs')
async def get_multiple_links(
        body: MtsLinkRequest,
        redis: ConnectionPool = Depends(get_redis_pool),
) -> MtsLinkResponse:
    links = await integration.get_links(redis, body.lesson_ids)
    return MtsLinkResponse(links=links)


@router.get("/metrics/", summary='how often the links were followed')
async def get_redirect_metrics(
        redis: Annotated[ConnectionPool, Depends(get_redis_pool)],
        _: Annotated[None, Depends(verify_tutor_token)],
) -> MtsRedirectMetrics:
    """
    How often the links left on the lessons were followed.

    Counted per day in Redis and summed over the last week and month, with
    a breakdown by course. Anonymous by construction - only counters are
    ever stored, so the numbers are follow-throughs and not unique people.
    """
    return await integration.count_redirects(redis)


# Declared after /metrics/: the path below swallows any single segment.
@router.get("/{lesson_id}", summary='redirect to webinar')
async def redirect_to_mts(
        lesson_id: uuid.UUID,
        background_tasks: BackgroundTasks,
        redis: ConnectionPool = Depends(get_redis_pool),
) -> RedirectResponse:
    try:
        link = await integration.read_link(redis, lesson_id)
    except HTTPException:
        # Редирект на 404 страницу фронтенда вместо HTTP 404
        return RedirectResponse(f"{settings.app_domain}/404")
    # Attribute the click to the course that was current when the URL was read.
    background_tasks.add_task(integration.count_redirect, redis, link)
    return RedirectResponse(str(link.url))
