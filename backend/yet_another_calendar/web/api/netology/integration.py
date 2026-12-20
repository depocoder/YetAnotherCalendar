"""Netology API implementation."""
import asyncio
from collections import defaultdict
from typing import Any

import httpx
import reretry
from fastapi import HTTPException
from loguru import logger
from httpx import AsyncClient
from starlette import status

from yet_another_calendar.settings import settings
from . import schema, transport
from ..modeus.schema import ModeusTimeBody


@reretry.retry(exceptions=httpx.TransportError, tries=settings.retry_tries, delay=settings.retry_delay)
async def auth_netology(username: str, password: str, timeout: int = 15) -> schema.NetologyCookies:
    """
    Auth in Netology, required username and password.

    Args:
        username (str): Netology username.
        password (str): Netology password.
        timeout (str): Netology service timeout.

    Returns:
        dict: Cookies for API.
    """
    async with AsyncClient(
        http2=True,
        base_url=settings.netology_base_url,
        timeout=timeout,
    ) as session:
        # Match the browser's sign-in form. Netology rejects the previous
        # URL-encoded request without Origin/Referer with an empty HTTP 403.
        response = await transport.request(
            session, method="POST", url=settings.netology_sign_in_part,
            files={
                "login": (None, username),
                "password": (None, password),
                "remember": (None, "1"),
            },
            headers={
                "Origin": settings.netology_base_url,
                "Referer": f"{settings.netology_base_url}/?modal=sign_in",
                "Accept": "application/json, text/plain, */*",
            },
        )
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(detail='Netology error. Username/password is incorrect.',
                                status_code=response.status_code)
        response.raise_for_status()
        rails_session = session.cookies.get("_netology-on-rails_session")
        if not rails_session:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=transport.UNAVAILABLE)
        return schema.NetologyCookies.model_validate({"_netology-on-rails_session": rails_session})


@reretry.retry(exceptions=httpx.TransportError, tries=settings.retry_tries, delay=settings.retry_delay)
async def send_request(
        cookies: schema.NetologyCookies, request_settings: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
    """Send request from httpx."""
    async with AsyncClient(
            http2=True, base_url=settings.netology_base_url, timeout=timeout,
    ) as session:
        session.cookies = httpx.Cookies(cookies.model_dump(by_alias=True))
        response = await transport.request(session, **request_settings)
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(detail='Netology error. Cookies expired.', status_code=response.status_code)
        response.raise_for_status()
        return response.json()


async def get_netology_courses(cookies: schema.NetologyCookies) -> schema.CoursesResponse:
    """Get netology courses from netology API."""
    request_settings = {'method': 'GET', 'url': settings.netology_get_course_part}

    response = await send_request(cookies, request_settings=request_settings)
    netology_program = schema.CoursesResponse(**response)
    return netology_program

async def get_utmn_course(cookies: schema.NetologyCookies) -> schema.NetologyProgramId:
    """Get utmn course from netology API."""
    netology_programs = await get_netology_courses(cookies)

    netology_program = netology_programs.get_utmn_program()
    if not netology_program:
        raise HTTPException(detail=f"Netology error. Can't find netology program {settings.netology_course_name}",
                            status_code=status.HTTP_404_NOT_FOUND)
    return netology_program





async def get_events_by_id(
        cookies: schema.NetologyCookies,
        program_id: int,
) -> schema.CalendarResponse:
    """Get events by program id ."""
    response = await send_request(
        cookies,
        request_settings={
            'method': 'GET',
            'url': settings.netology_get_events_part.format(program_id=program_id),
        })

    return schema.CalendarResponse.model_validate(response)


async def get_program_ids(
        cookies: schema.NetologyCookies,
        calendar_id: int,
) -> set[int]:
    """Get program ids by calendar_id."""
    response = await send_request(
        cookies,
        request_settings={
            'method': 'GET',
            'url': settings.netology_get_programs_part.format(calendar_id=calendar_id),
        })

    return schema.ProfessionResponse.model_validate(response).get_lesson_ids()


async def get_netology_courses_with_availability(
        cookies: schema.NetologyCookies,
) -> schema.CoursesResponse:
    """Get courses and probe which of them actually have a schedule.

    Non-profession programs answer 404 on professions/{id}/schedule - they
    are marked has_schedule=False so the frontend can disable them. Other
    probe failures are treated as available: an upstream flake must not
    lock a course out of the picker.
    """
    netology_programs = await get_netology_courses(cookies)
    probe_results = await asyncio.gather(
        *[get_program_ids(cookies, program.id) for program in netology_programs.programs],
        return_exceptions=True,
    )
    for program, probe_result in zip(netology_programs.programs, probe_results, strict=True):
        is_missing = isinstance(probe_result, BaseException) and _is_not_found(probe_result)
        program.has_schedule = not is_missing
    return netology_programs


def _is_not_found(exception: BaseException) -> bool:
    if isinstance(exception, HTTPException):
        return exception.status_code == status.HTTP_404_NOT_FOUND
    if isinstance(exception, httpx.HTTPStatusError):
        return exception.response.status_code == status.HTTP_404_NOT_FOUND
    return False


async def get_calendar(
        cookies: schema.NetologyCookies,
        calendar_id: int | tuple[int, ...],
        body: ModeusTimeBody,
        *, include_boundary_days: bool = False,
) -> schema.SerializedEvents:
    """Get extended calendar for one or more professions."""
    calendar_ids = (calendar_id,) if isinstance(calendar_id, int) else calendar_id
    program_id_sets = await asyncio.gather(
        *[get_program_ids(cookies, one_calendar_id) for one_calendar_id in calendar_ids],
        return_exceptions=True,
    )
    program_ids: set[int] = set()
    for one_calendar_id, id_set in zip(calendar_ids, program_id_sets, strict=True):
        if isinstance(id_set, BaseException):
            # Netology lists non-profession programs (e.g. "Вводный курс") in
            # /filters, but professions/{id}/schedule answers 404 for them.
            # One such id must not break the whole calendar - skip it.
            if _is_not_found(id_set):
                logger.warning(f"Netology calendar {one_calendar_id} has no schedule (404), skipping")
                continue
            raise id_set
        program_ids |= id_set
    serialized_events = defaultdict(list)
    tasks = []
    async with asyncio.TaskGroup() as tg:
        for program_id in program_ids:
            tasks.append(tg.create_task(get_events_by_id(cookies, program_id=program_id)))
    seen_homework_ids: set[int] = set()
    seen_webinar_ids: set[int] = set()
    for task in tasks:
        homework_events, webinars_events = task.result().get_serialized_lessons(
            body, include_boundary_days=include_boundary_days,
        )
        for homework in homework_events:
            if homework.id not in seen_homework_ids:
                seen_homework_ids.add(homework.id)
                serialized_events['homework'].append(homework)
        for webinar in webinars_events:
            if webinar.id not in seen_webinar_ids:
                seen_webinar_ids.add(webinar.id)
                serialized_events['webinars'].append(webinar)
    return schema.SerializedEvents.model_validate(serialized_events)
