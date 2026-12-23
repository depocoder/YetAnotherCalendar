"""Modeus API implementation."""
import asyncio
import re
from secrets import token_hex
from typing import Any

import httpx
import reretry
from bs4 import BeautifulSoup, Tag
from fastapi import HTTPException
from fastapi_cache import FastAPICache
from fastapi_cache.decorator import cache
from httpx import URL, AsyncClient
from pydantic import TypeAdapter
from starlette import status
from loguru import logger

from yet_another_calendar.settings import settings
from yet_another_calendar.web.cache_builder import key_builder
from .schema import (
    ModeusCalendar, Creds, get_person_id,
    FullEvent, FullModeusPersonSearch, SearchPeople, ExtendedPerson, ModeusEventsBody,
    Profile, ProfilesSearchBody, ProfilesSearchResponse, normalize_profile_name,
)
from ..utmn import integration as utmn_integration

_token_re = re.compile(r"id_token=([a-zA-Z0-9\-_.]+)")


async def get_post_url(session: AsyncClient, token_length: int = 16) -> URL:
    """
    Get auth post url for log in.
    """
    response = await session.get(settings.modeus_login_part)
    client_id = response.json()["wso"]["clientId"]
    auth_url = response.json()["wso"]["loginUrl"]
    auth_data = {
        "client_id": client_id,
        "redirect_uri": settings.modeus_base_url,
        "response_type": "id_token",
        "scope": "openid",
        "nonce": token_hex(token_length),
        "state": token_hex(token_length),
    }
    # HTTPX 0.28+ replaces the login URL query when passed params=.
    response = await session.get(URL(auth_url).copy_merge_params(auth_data), follow_redirects=True)
    post_url = response.url
    if post_url is None:
        raise HTTPException(detail=f"Modeus error. Can't get post_url. Response: {response.text}",
                            status_code=response.status_code)
    return post_url


async def get_auth_form(session: AsyncClient, username: str, password: str) -> Tag:
    """
    Get auth form.
    """
    post_url = await get_post_url(session)
    login_data = {
        "UserName": username,
        "Password": password,
        "AuthMethod": "FormsAuthentication",
    }
    response = await session.post(post_url, data=login_data, follow_redirects=True)
    response.raise_for_status()
    html_text = response.text

    html = BeautifulSoup(html_text, "lxml")
    error_tag = html.find(id="errorText")
    if error_tag is not None and error_tag.text != "":
        raise HTTPException(detail=f"Modeus error. {error_tag.text}", status_code=status.HTTP_401_UNAUTHORIZED)

    form = html.form
    if form is None:
        raise HTTPException(detail="Modeus error. Can't get form.", status_code=status.HTTP_401_UNAUTHORIZED)
    return form


async def login(username: str, __password: str, timeout: int = 15) -> str:
    """
    Log in Modeus, retrying transient token-extraction failures.

    Wrong credentials are detected earlier (errorText on the auth form), so
    a missing token in the final redirect is an upstream flake: users used
    to need a second manual attempt with the very same credentials.
    """
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            return await _login_attempt(username, __password, timeout)
        except HTTPException as exception:
            if "Can't get token" not in str(exception.detail) or attempt == attempts:
                raise
            logger.warning(f"Modeus auth transient failure, retrying ({attempt}/{attempts})")
            await asyncio.sleep(1)
    raise AssertionError("unreachable")  # pragma: no cover


@reretry.retry(exceptions=httpx.TransportError, tries=settings.retry_tries, delay=settings.retry_delay)
async def _login_attempt(username: str, __password: str, timeout: int = 15) -> str:
    """
    Log in Modeus.

    Raises:
        CannotAuthenticateError: if something changed in API
    """
    async with httpx.AsyncClient(
            base_url=settings.modeus_base_url,
            timeout=timeout,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0",
            },
            follow_redirects=True,
    ) as session:
        form = await get_auth_form(session, username, __password)
        auth_data = {}
        for input_html in form.find_all("input", type="hidden"):
            auth_data[input_html["name"]] = input_html["value"]
        response = await session.post(
            settings.modeus_continue_auth_url,
            data=auth_data,  # type: ignore
            follow_redirects=False,
        )
        if response.status_code >= status.HTTP_400_BAD_REQUEST:
            response.raise_for_status()
        headers = {"Referer": "https://fs.utmn.ru/"}
        # This auth request redirects to another URL, which redirects to Modeus home page,
        #  so we use HEAD in the latter one to get only target URL and extract the token
        response = await session.head(response.headers["Location"], headers=headers)
        # Upstream can answer 200 here even when auth failed, so never reuse
        # its status code: a 2xx error response used to reach the frontend as
        # "success" and corrupt the stored person id.
        if response.url is None:
            raise HTTPException(detail='Modeus error. Username/password is incorrect.',
                                status_code=status.HTTP_401_UNAUTHORIZED)
        token = _extract_token_from_url(response.url.fragment)
        if token is None:
            raise HTTPException(
                detail=f"Modeus error. Can't get token. Response: {response.text}",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        return token


def _extract_token_from_url(url: str, match_index: int = 1) -> str | None:
    """Get token from url."""
    if (match := _token_re.search(url)) is None:
        return None
    return match[match_index]


@reretry.retry(exceptions=httpx.TransportError, tries=settings.retry_tries, delay=settings.retry_delay)
async def post_modeus(__jwt: str, body: Any, url_part: str, timeout: int = 15) -> str:
    """
    Post into modeus.
    """
    async with AsyncClient(
        http2=True,
        base_url=settings.modeus_base_url,
        timeout=timeout,
    ) as session:
        session.headers["Authorization"] = f"Bearer {__jwt}"
        session.headers["content-type"] = "application/json"
        response = await session.post(
            url_part,
            content=body.model_dump_json(by_alias=True),
        )
        if response.status_code == status.HTTP_401_UNAUTHORIZED:
            raise HTTPException(detail='Modeus token expired!', status_code=response.status_code)
        response.raise_for_status()
        return response.text


async def get_events(
        body: ModeusEventsBody,
        __jwt: str,

) -> list[FullEvent]:
    """Get events for student in modeus"""

    response = await post_modeus(__jwt, body, settings.modeus_search_events_part)
    modeus_calendar = ModeusCalendar.model_validate_json(response)
    page = modeus_calendar.page
    if page and page.total_elements > len(modeus_calendar.embedded.events):
        logger.warning(
            f"Modeus returned {len(modeus_calendar.embedded.events)} of {page.total_elements} events "
            f"for {body.time_min.date()}..{body.time_max.date()}, raise modeus_search_page_size",
        )
    teachers = await utmn_integration.get_all_teachers()
    return modeus_calendar.serialize_modeus_response(teachers_profiles=teachers)


async def get_people(
        __jwt: str,
        body: FullModeusPersonSearch,
) -> list[ExtendedPerson]:
    """Get people from modeus"""

    response = await post_modeus(__jwt, body, settings.modeus_search_people_part)
    search_people = SearchPeople.model_validate_json(response)
    return search_people.serialize_modeus_response()


@cache(expire=settings.redis_jwt_time_live, key_builder=key_builder)  # 12 hours
async def get_donor_token() -> str:
    """Get donor account token (cached for 12 hours)."""
    if not settings.modeus_username or not settings.modeus_password:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Donor account credentials not configured",
        )

    logger.info("Authenticating donor account")
    token = await login(
        settings.modeus_username,
        settings.modeus_password,
    )
    logger.info("Donor account authenticated successfully")
    return token


_donor_refresh_lock = asyncio.Lock()


async def refresh_donor_token(rejected_token: str) -> str:
    """Replace a cached donor token Modeus has just rejected.

    Without this a dead token stayed cached for up to 12 hours, and every
    calendar in the meantime failed as if the user's own login had expired.
    Requests failing together re-login once: whoever comes second finds
    the token already replaced.
    """
    async with _donor_refresh_lock:
        backend = FastAPICache.get_backend()
        coder = FastAPICache.get_coder()
        key = key_builder(get_donor_token, f"{FastAPICache.get_prefix()}:", args=(), kwargs={})
        cached = await backend.get(key)
        if cached is not None and coder.decode(cached) != rejected_token:
            return str(coder.decode(cached))
        logger.warning("Modeus rejected the donor token, authenticating again")
        token = await login(settings.modeus_username, settings.modeus_password)
        await backend.set(key, coder.encode(token), settings.redis_jwt_time_live)
        return token


@cache(expire=settings.redis_modeus_profiles_time_live, key_builder=key_builder)  # 1 day
async def get_profiles_cached() -> list[dict[str, Any]]:
    """Fetch every curriculum profile Modeus knows, page by page."""
    profiles: list[dict[str, Any]] = []
    page = 0
    while True:
        body = ProfilesSearchBody(page=page)
        response = await post_modeus(await get_donor_token(), body, settings.modeus_search_profiles_part)
        search = ProfilesSearchResponse.model_validate_json(response)
        profiles.extend(profile.model_dump(mode="json", by_alias=True) for profile in search.embedded.profiles)
        page += 1
        if search.page is None or page >= search.page.total_pages:
            return profiles


async def get_profiles() -> list[Profile]:
    """Curriculum profiles as Modeus spells them right now."""
    adapter = TypeAdapter(list[Profile])
    return adapter.validate_python(await get_profiles_cached())


async def resolve_profile_names(names: list[str]) -> list[str]:
    """Map requested profile names onto the spelling Modeus uses today.

    The events search filters by the exact profile name, so a rename such
    as "IT" -> "ИТ" (or back) silently empties the schedule. Names are
    matched by normalize_profile_name and every profile behind the key is
    kept (Modeus ORs the names, and a rename may leave old cohorts on the
    old profile). Unknown names are passed on as given, and the whole step
    is best effort: a Modeus hiccup here must not break the search itself.
    """
    try:
        profiles = await get_profiles()
    except Exception:
        logger.exception("Can't load Modeus profiles, searching with the names as given")
        return names
    names_by_key: dict[str, list[str]] = {}
    for profile in profiles:
        names_by_key.setdefault(normalize_profile_name(profile.name), []).append(profile.name)
    resolved: list[str] = []
    for name in names:
        found = names_by_key.get(normalize_profile_name(name))
        if not found:
            logger.warning(f"Modeus knows no profile like {name!r}, searching as is")
            found = [name]
        elif found != [name]:
            logger.info(f"Modeus profile {name!r} resolved to {found}")
        resolved.extend(found)
    return list(dict.fromkeys(resolved))


async def search_calendar(jwt: str, payload: dict[str, Any]) -> ModeusCalendar:
    """Fetch a cohort schedule without fetching the university photo directory."""
    headers = {
        "Authorization": f"Bearer {jwt}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    async with AsyncClient(base_url=settings.modeus_base_url, timeout=30) as client:
        resp = await client.post(settings.modeus_search_events_part, json=payload, headers=headers)
        resp.raise_for_status()

    return ModeusCalendar.model_validate_json(resp.text)


async def get_day_events(jwt: str, payload: dict[str, Any]) -> list[FullEvent]:
    calendar = await search_calendar(jwt, payload)
    if calendar.page and calendar.page.total_elements > len(calendar.embedded.events):
        logger.warning(
            f"Modeus returned {len(calendar.embedded.events)} of {calendar.page.total_elements} events "
            f"for {payload}, raise modeus_search_page_size",
        )
    teachers = await utmn_integration.get_all_teachers()
    return calendar.serialize_modeus_response(skip_lxp=False, skip_not_netology=True, teachers_profiles=teachers)

async def get_person_id_depends(
    creds: Creds,
) -> str:
    """Authenticate with credentials in modeus and return person id."""
    return get_person_id(await login(creds.username, creds.password))
