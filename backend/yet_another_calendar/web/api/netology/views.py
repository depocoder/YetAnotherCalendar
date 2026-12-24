"""
Netology API implemented using a controller.
"""

from fastapi import APIRouter, Depends, HTTPException, Response

import yet_another_calendar.web.api.modeus.schema
from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.auth.rate_limiter import rate_limited_dependency
from yet_another_calendar.web.api.auth.upstream import authenticate
from . import integration, schema, subtitles

router = APIRouter()


@router.get("/subtitles/{video}.vtt", response_class=Response)
async def download_subtitles(video: str, key: str) -> Response:
    """Read or save the recording's original Russian subtitle track."""
    if not subtitles.valid_request(video, key):
        raise HTTPException(403, "Недействительная ссылка на субтитры")
    try:
        track = await subtitles.fetch_subtitles(video)
    except subtitles.InvalidTrackError:
        raise HTTPException(502, "Ошибка загрузки субтитров Kinescope") from None
    if track is None:
        raise HTTPException(404, "Русские субтитры пока недоступны")
    return Response(track, media_type="text/vtt", headers={
        "Content-Disposition": 'attachment; filename="webinar.ru.vtt"',
        "Cache-Control": "private, max-age=900",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/auth")
async def get_netology_cookies(
    item: schema.NetologyCreds,
    _: None = Depends(rate_limited_dependency),
) -> schema.NetologyCookies:
    """
    Auth in Netology and return cookies.
    """
    return await authenticate(
        "netology", integration.auth_netology(item.username, item.password), settings.netology_auth_deadline,
    )


@router.get('/course/')
async def get_course(
        cookies: schema.NetologyCookies = Depends(schema.get_cookies_from_headers),
) -> schema.NetologyProgramId:
    """
    Get netology course ID, filter by utmn name.
    """
    return await integration.get_utmn_course(cookies)


@router.get('/courses/')
async def get_courses(
        cookies: schema.NetologyCookies = Depends(schema.get_cookies_from_headers),
) -> schema.CoursesResponse:
    """
    Get netology courses with schedule availability (has_schedule flag).
    """
    return await integration.get_netology_courses_with_availability(cookies)

@router.get('/calendar/')
async def get_calendar(
        body: schema.ModeusTimeBody = Depends(yet_another_calendar.web.api.modeus.schema.get_time_from_query),
        calendar_id: int | tuple[int, ...] = Depends(schema.get_calendar_ids_from_query),
        cookies: schema.NetologyCookies = Depends(schema.get_cookies_from_headers),
) -> schema.SerializedEvents:
    """
    Get Netology Calendar by time. Supports repeated calendar_id params for multiple courses.
    """
    return await integration.get_calendar(cookies=cookies, calendar_id=calendar_id, body=body)
