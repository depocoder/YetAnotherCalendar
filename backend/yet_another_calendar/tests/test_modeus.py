import json
import typing
from unittest.mock import patch, AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend
from pydantic import ValidationError

from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.auth import utils as auth_utils
from yet_another_calendar.web.api.modeus import integration, schema


@pytest.mark.asyncio
async def test_get_post_url_invalid_app_config(modeus_bad_client) -> None:
    with pytest.raises(KeyError) as exc_info:
        await integration.get_post_url(modeus_bad_client)

    assert str(exc_info.value) == "'clientId'"


@pytest.mark.asyncio
async def test_get_post_url_ok(modeus_client) -> None:
    post_url = await integration.get_post_url(modeus_client)

    assert str(post_url) == "https://fs.utmn.ru/adfs/ls?aboba=true"


@pytest.mark.asyncio
async def test_login_preserves_query_from_modeus_config() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == settings.modeus_login_part:
            return httpx.Response(200, json={"wso": {
                "clientId": "calendar", "loginUrl": "/login?tenant=utmn&client_id=old",
            }})
        assert request.url.path == "/login"
        assert request.url.params["tenant"] == "utmn"
        assert request.url.params.get_list("client_id") == ["calendar"]
        return httpx.Response(200)

    async with httpx.AsyncClient(base_url="https://modeus.test", transport=httpx.MockTransport(handle)) as client:
        await integration.get_post_url(client)


@pytest.mark.asyncio
async def test_get_auth_form_bad_request(modeus_bad_client) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_post_url",
               return_value="https://fs.utmn.ru/bad-request"):
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await integration.get_auth_form(modeus_bad_client, "ivan", "12345")

    assert exc_info.type is httpx.HTTPStatusError
    assert exc_info.value.response.status_code == 400


@pytest.mark.asyncio
async def test_get_auth_form_with_error_tag(modeus_bad_client) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_post_url",
               return_value="https://fs.utmn.ru/error-tag"):
        with pytest.raises(HTTPException) as exc_info:
            await integration.get_auth_form(modeus_bad_client, "ivan", "12345")

        assert exc_info.value.detail == "Modeus error. ERROR"
        assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_get_auth_form_none(modeus_bad_client) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_post_url",
               return_value="https://fs.utmn.ru/form-none"):
        with pytest.raises(HTTPException) as exc_info:
            await integration.get_auth_form(modeus_bad_client, "ivan", "12345")

        assert exc_info.value.detail == "Modeus error. Can't get form."
        assert exc_info.value.status_code == 401


@pytest.mark.asyncio
@typing.no_type_check
async def test_get_auth_form_ok(modeus_client) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_post_url",
               return_value="https://fs.utmn.ru/form-ok"):
        form = await integration.get_auth_form(modeus_client, "ivan", "12345")

        assert not form.is_empty_element
        assert form.get("action") == "/submit"
        assert form.find_all("input")[0].get("name") == "username"
        assert form.find_all("input")[1].get("name") == "password"
        assert form.find("button").text == "Login"


@pytest.mark.asyncio
async def test_login_bad_request(monkeypatch: pytest.MonkeyPatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == settings.modeus_login_part:
            return httpx.Response(200, json={"wso": {"clientId": "calendar", "loginUrl": "/login"}})
        if request.url.path == "/login":
            return httpx.Response(200, text='<form><input type="hidden" name="state" value="xyz"></form>')
        assert request.method == "POST" and request.url == settings.modeus_continue_auth_url
        assert request.content == b"state=xyz"
        return httpx.Response(400, text="Invalid state")

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport.handle_async_request)
    with pytest.raises(httpx.HTTPStatusError) as error:
        await integration.login("student", "password")
    assert error.value.response.status_code == 400
    assert error.value.response.text == "Invalid state"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "https://example.com/page?no_token_here=true",
    "https://example.com/page?user=abc&value=123",
])
async def test_extract_token_from_url_none_return(url: str) -> None:
    # Should return None safely (no match, so broken line not reached)
    assert integration._extract_token_from_url(url) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("url, expected_token", [
    ("https://example.com/callback?id_token=abc123-def456.ghi789_xyz", "abc123-def456.ghi789_xyz"),
    ("https://example.com/page?id_token=tok-en.123_456&other=1", "tok-en.123_456"),
])
async def test_extract_token_from_url_raises_typeerror(url: str, expected_token: str) -> None:
    # Match is found -> code reaches broken line -> TypeError

    assert integration._extract_token_from_url(url) == expected_token


@pytest.mark.asyncio
async def test_post_modeus_unauthorized(modeus_bad_client) -> None:
    body = schema.ModeusEventsBody.model_validate({
        "timeMin": "2024-09-23",
        "timeMax": "2024-09-29",
        "size": 50,
        "attendeePersonId": ["307ad0dd-7211-4152-b0db-d6242b6c81f0", "47124e24-1c6c-40ae-ba89-49503d8e9a3c"],
    })

    with pytest.raises(HTTPException) as exc_info:
        await integration.post_modeus("a.b.c", body, "/unauthorized")

    assert exc_info.value.detail == "Modeus token expired!"
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_post_modeus_ok(modeus_client) -> None:
    body = schema.ModeusEventsBody.model_validate({
        "timeMin": "2024-09-23",
        "timeMax": "2024-09-29",
        "size": 50,
        "attendeePersonId": ["307ad0dd-7211-4152-b0db-d6242b6c81f0", "47124e24-1c6c-40ae-ba89-49503d8e9a3c"],
    })

    response_text = await integration.post_modeus("a.b.c", body, "/ok")

    assert json.loads(response_text) == {"ok": True}


@pytest.mark.asyncio
async def test_get_events_unauthorized(modeus_bad_client) -> None:
    body = schema.ModeusEventsBody.model_validate({
        "timeMin": "2024-09-23",
        "timeMax": "2024-09-29",
        "size": 50,
        "attendeePersonId": ["307ad0dd-7211-4152-b0db-d6242b6c81f0", "47124e24-1c6c-40ae-ba89-49503d8e9a3c"],
    })

    with pytest.raises(HTTPException) as exc_info:
        _ = await integration.get_events(body, "a.b.c")

    assert exc_info.value.detail == "Modeus token expired!"
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_get_events_ok(modeus_client) -> None:
    body = schema.ModeusEventsBody.model_validate({
        "timeMin": "2024-09-23",
        "timeMax": "2024-09-29",
        "size": 50,
        "attendeePersonId": ["307ad0dd-7211-4152-b0db-d6242b6c81f0", "47124e24-1c6c-40ae-ba89-49503d8e9a3c"],
    })

    events = await integration.get_events(body, "a.b.c")

    assert len(events) == 5
    assert events[0].custom_location == "Нетология"
    assert str(events[1].id) == "6859c910-da4f-4ba1-954a-8017b1a13f91"
    assert not events[2].is_lxp
    assert events[3].name == "Контрольная работа 3."
    assert events[4].course_name == "Технологии анимации"


@pytest.mark.asyncio
async def test_get_people_empty_response(modeus_bad_client) -> None:
    body = schema.FullModeusPersonSearch.model_validate({
        "fullName": "Комаев Олег Азаматович",
        "sort": "+fullName",
        "size": 10,
        "page": 0,
    })

    filtered_people = await integration.get_people("a.b.c", body)

    assert filtered_people == []


@pytest.mark.asyncio
async def test_get_people_ok(modeus_client) -> None:
    body = schema.FullModeusPersonSearch.model_validate({
        "fullName": "Комаев Азамат Олегович",
        "sort": "+fullName",
        "size": 12345,
        "page": 0,
    })

    filtered_people = await integration.get_people("a.b.c", body)

    assert len(filtered_people) == 1
    assert str(filtered_people[0].id) == "d69c87c8-aece-4f39-b6a2-7b467b968211"
    assert filtered_people[0].full_name == "Комаев Азамат Олегович"
    assert filtered_people[0].specialty_code == "09.03.02"


@pytest.mark.asyncio
@pytest.mark.parametrize("username,expected", [
    ("ivan@utmn.ru", "ivan@study.utmn.ru"),
    ("ivan@study.utmn.ru", "ivan@study.utmn.ru"),
])
async def test_valid_usernames_creds(username: str, expected: str) -> None:
    creds = schema.Creds(username=username, password="secret")
    assert creds.username == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("username, error_msg", [
    ("ivanutmn.ru", "Email must contain one @."),
    ("ivan@@utmn.ru", "Email must contain one @."),
    ("ivan@gmail.com", "Email must contain @study.utmn.ru."),
])
async def test_invalid_usernames_creds(username: str, error_msg: str) -> None:
    with pytest.raises(ValidationError):
        schema.Creds(username=username, password="secret")


def test_day_events_request_validation() -> None:
    """Test DayEventsRequest validation."""
    from yet_another_calendar.web.api.modeus.schema import DayEventsRequest
    import datetime

    request = DayEventsRequest(
        date=datetime.date(2024, 1, 15),
        learningStartYear=[2024],
        profileName=["Test Profile"],
        specialtyCode=["09.03.02"],
    )

    payload = request.to_search_payload()

    assert "timeMin" in payload
    assert "timeMax" in payload
    assert payload["learningStartYear"] == [2024]
    assert payload["profileName"] == ["Test Profile"]
    assert payload["specialtyCode"] == ["09.03.02"]


def test_day_events_request_defaults() -> None:
    """Test DayEventsRequest with default values."""
    from yet_another_calendar.web.api.modeus.schema import DayEventsRequest
    import datetime

    request = DayEventsRequest(
        date=datetime.date(2024, 1, 15),
        learningStartYear=[2024],
    )

    assert request.profile_name == ["Разработка IT-продуктов и информационных систем"]
    assert request.specialty_code == ["09.03.02"]


def test_day_events_request_to_search_payload() -> None:
    """Test DayEventsRequest to_search_payload method."""
    from yet_another_calendar.web.api.modeus.schema import DayEventsRequest
    import datetime

    test_date = datetime.date(2024, 1, 15)
    request = DayEventsRequest(
        date=test_date,
        learningStartYear=[2024],
        profileName=["Custom Profile"],
        specialtyCode=["Custom Code"],
    )

    payload = request.to_search_payload()

    assert payload["timeMin"] == "2024-01-15T00:00:00+00:00"
    assert payload["timeMax"] == "2024-01-15T23:59:59+00:00"
    assert payload["learningStartYear"] == [2024]
    assert payload["profileName"] == ["Custom Profile"]
    assert payload["specialtyCode"] == ["Custom Code"]
    # Modeus pages results by 10 unless told otherwise, which silently
    # dropped events of a day with several cohorts.
    assert payload["size"] == settings.modeus_search_page_size


LATIN_PROFILE = "Разработка IT-продуктов и информационных систем"
CYRILLIC_PROFILE = "Разработка ИТ-продуктов и информационных систем"


@pytest.mark.parametrize("name, same_as", [
    (CYRILLIC_PROFILE, LATIN_PROFILE),
    ("Разработка ИT-продуктов и информационных систем", LATIN_PROFILE),  # mixed scripts
    ("разработка it-продуктов и информационных систем", LATIN_PROFILE),
    ("Разработка IT продуктов и информационных систем", LATIN_PROFILE),
    ("  Разработка «IT-продуктов» и информационных систем ", LATIN_PROFILE),
    ("Рaзрaбoткa IT-продуктов и информационных систем", LATIN_PROFILE),  # Latin look-alikes
])
def test_normalize_profile_name_unifies_spellings(name: str, same_as: str) -> None:
    assert schema.normalize_profile_name(name) == schema.normalize_profile_name(same_as)


def test_normalize_profile_name_keeps_different_profiles_apart() -> None:
    assert schema.normalize_profile_name("Web-разработка и технологии интеллектуальных систем") != (
        schema.normalize_profile_name(LATIN_PROFILE)
    )


@pytest.fixture
def in_memory_cache() -> typing.Generator[None, None, None]:
    """The profile list is cached, and the cache decorator needs a backend."""
    InMemoryBackend._store.clear()  # class-wide store, would leak between tests
    FastAPICache.init(InMemoryBackend())
    yield
    FastAPICache.reset()


@pytest.mark.asyncio
async def test_get_profiles(modeus_client, in_memory_cache) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_donor_token",
               new=AsyncMock(return_value="a.b.c")):
        profiles = await integration.get_profiles()
        assert await integration.get_profiles() == profiles  # served from the cache, still typed

    assert [profile.name for profile in profiles] == [
        "IT-юрист", "Web-разработка и технологии интеллектуальных систем", LATIN_PROFILE,
    ]
    assert profiles[2].specialty_code == "09.03.02"
    assert profiles[2].id == "afb8dead-8b93-4232-877e-7ed92fe332bb"


@pytest.mark.asyncio
async def test_get_profiles_collects_all_pages(in_memory_cache) -> None:
    pages = [
        '{"_embedded": {"profiles": [{"id": "afb8dead-8b93-4232-877e-7ed92fe332bb", "name": "A"}]},'
        ' "page": {"size": 1, "totalElements": 2, "totalPages": 2, "number": 0}}',
        # Not every real profile id is a UUID.
        '{"_embedded": {"profiles": [{"id": "212e1512-60f3-4163-88d6-6b55091fdqqq", "name": "B"}]},'
        ' "page": {"size": 1, "totalElements": 2, "totalPages": 2, "number": 1}}',
    ]
    post_modeus = AsyncMock(side_effect=pages)
    with (
        patch("yet_another_calendar.web.api.modeus.integration.get_donor_token", new=AsyncMock(return_value="a.b.c")),
        patch("yet_another_calendar.web.api.modeus.integration.post_modeus", new=post_modeus),
    ):
        profiles = await integration.get_profiles()

    assert [profile.name for profile in profiles] == ["A", "B"]
    assert [call.args[1].page for call in post_modeus.call_args_list] == [0, 1]


@pytest.mark.asyncio
async def test_get_profiles_nothing_found(in_memory_cache) -> None:
    # Modeus drops _embedded entirely when nothing matched.
    with (
        patch("yet_another_calendar.web.api.modeus.integration.get_donor_token", new=AsyncMock(return_value="a.b.c")),
        patch("yet_another_calendar.web.api.modeus.integration.post_modeus",
              new=AsyncMock(return_value='{"page": {"size": 500, "totalElements": 0, "totalPages": 0, "number": 0}}')),
    ):
        assert await integration.get_profiles() == []


def _profiles(*names: str) -> list[schema.Profile]:
    return [schema.Profile(id=str(index), name=name) for index, name in enumerate(names)]


@pytest.mark.asyncio
async def test_resolve_profile_names_uses_modeus_spelling() -> None:
    """The Cyrillic 'ИТ' rename on our side must still find the Latin 'IT' profile in Modeus."""
    with patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
               new=AsyncMock(return_value=_profiles("IT-юрист", LATIN_PROFILE))):
        resolved = await integration.resolve_profile_names([CYRILLIC_PROFILE])

    assert resolved == [LATIN_PROFILE]


@pytest.mark.asyncio
async def test_resolve_profile_names_keeps_every_spelling_modeus_has() -> None:
    """After a rename old cohorts may stay on the old profile: search both (Modeus ORs them)."""
    with patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
               new=AsyncMock(return_value=_profiles(LATIN_PROFILE, CYRILLIC_PROFILE))):
        resolved = await integration.resolve_profile_names([CYRILLIC_PROFILE, LATIN_PROFILE])

    assert resolved == [LATIN_PROFILE, CYRILLIC_PROFILE]


@pytest.mark.asyncio
async def test_resolve_profile_names_passes_unknown_names_through() -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
               new=AsyncMock(return_value=_profiles(LATIN_PROFILE))):
        resolved = await integration.resolve_profile_names(["Программная инженерия", CYRILLIC_PROFILE])

    assert resolved == ["Программная инженерия", LATIN_PROFILE]


@pytest.mark.asyncio
async def test_resolve_profile_names_survives_modeus_failure() -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
               new=AsyncMock(side_effect=httpx.ConnectError("boom"))):
        resolved = await integration.resolve_profile_names([CYRILLIC_PROFILE])

    assert resolved == [CYRILLIC_PROFILE]


@pytest.mark.asyncio
async def test_day_events_endpoint_searches_with_modeus_spelling(fastapi_app, client) -> None:
    fastapi_app.dependency_overrides[integration.get_donor_token] = lambda: "a.b.c"
    get_day_events = AsyncMock(return_value=[])
    with (
        patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
              new=AsyncMock(return_value=_profiles(LATIN_PROFILE))),
        patch("yet_another_calendar.web.api.modeus.integration.get_day_events", new=get_day_events),
    ):
        response = await client.post(
            "/api/modeus/day-events/",
            json={"date": "2026-09-16", "learningStartYear": [2024], "profileName": [CYRILLIC_PROFILE]},
            headers={"Authorization": f"Bearer {auth_utils.create_access_token()}"},
        )

    assert response.status_code == 200, response.text
    assert response.json() == []
    payload = get_day_events.call_args.args[1]
    assert payload["profileName"] == [LATIN_PROFILE]
    assert payload["size"] == settings.modeus_search_page_size


@pytest.mark.asyncio
async def test_profiles_endpoint(client) -> None:
    with patch("yet_another_calendar.web.api.modeus.integration.get_profiles",
               new=AsyncMock(return_value=[
                   schema.Profile(id="1", name="Web-разработка", specialtyId="09.03.02"),
                   schema.Profile(id="2", name="IT-юрист", specialtyId="40.04.01"),
               ])):
        response = await client.get(
            "/api/modeus/profiles/",
            headers={"Authorization": f"Bearer {auth_utils.create_access_token()}"},
        )

    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": "2", "name": "IT-юрист", "specialtyId": "40.04.01"},
        {"id": "1", "name": "Web-разработка", "specialtyId": "09.03.02"},
    ]


@pytest.mark.asyncio
async def test_profiles_endpoint_requires_tutor(client) -> None:
    response = await client.get("/api/modeus/profiles/")

    assert response.status_code == 403


@pytest.mark.asyncio
class TestModeusIntegration:
    """Tests for the integration logic in `integration.py`."""

    async def test_get_day_events_success(self, modeus_client) -> None:
        """
        Tests successful retrieval of day events from the mocked Modeus API.
        """
        jwt = "fake-jwt-token"
        payload = {"timeMin": "2024-09-02T00:00:00Z"}
        events = await integration.get_day_events(jwt, payload)

        assert len(events) == 6
