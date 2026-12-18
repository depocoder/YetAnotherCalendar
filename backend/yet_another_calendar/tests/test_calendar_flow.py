"""Exercise the student calendar through FastAPI, replacing only upstream HTTP and Redis."""
import json
from datetime import datetime, timedelta

import httpx
import jwt
import pytest
from fastapi_cache import FastAPICache
from fastapi_cache.backends.redis import RedisBackend
from redis.asyncio import Redis

from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.auth.utils import CALENDAR_COOKIE

WEEK = {"timeMin": "2026-12-14", "timeMax": "2026-12-20"}
STUDENT = "00000000-0000-4000-8000-000000000001"
CLASS_ID = "00000000-0000-4000-8000-000000000002"
SESSION = "_netology-on-rails_session"
CREDENTIALS = {"username": "student@study.utmn.ru", "password": "valid"}


def netology(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == settings.netology_sign_in_part:
        if b"rejected" in request.content:
            return httpx.Response(401)
        return httpx.Response(201, headers={"Set-Cookie": f"{SESSION}=session; Path=/"})
    assert f"{SESSION}=session" in request.headers["cookie"]
    if path == settings.netology_get_course_part:
        return httpx.Response(200, json={"programs": [{"id": 1, "title": "Web"}, {"id": 2, "title": "Data"}]})
    for course in (1, 2):
        if path == settings.netology_get_programs_part.format(calendar_id=course):
            return httpx.Response(200, json={"profession_modules": [{"program": {"id": course + 10, "name": "Lab"}}]})
        if path == settings.netology_get_events_part.format(program_id=course + 10):
            items = [
                {"id": course, "lesson_id": course, "type": "webinar", "title": "Seminar",
                 "starts_at": "2026-12-15T08:00:00Z", "ends_at": "2026-12-15T09:00:00Z"},
                {"id": course + 20, "lesson_id": course, "type": "task", "title": "Exercise",
                 "path": f"/tasks/{course}", "deadline": "2026-12-18T12:00:00Z", "passed": False},
            ]
            return httpx.Response(200, json={"title": "Lab", "lessons": [{"lesson_items": items}]})
    raise AssertionError(path)


def modeus(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == settings.modeus_login_part:
        return httpx.Response(200, json={"wso": {"clientId": "calendar", "loginUrl": "/login"}})
    if path == "/login":
        if b"Password=rejected" in request.content:
            return httpx.Response(200, text='<span id="errorText">Access denied</span>')
        return httpx.Response(200, text='<form><input type="hidden" name="state" value="xyz"></form>')
    if request.url == settings.modeus_continue_auth_url:
        token = jwt.encode({"person_id": STUDENT}, "x" * 32)
        return httpx.Response(302, headers={"Location": f"{settings.modeus_base_url}#id_token={token}"})
    if request.method == "HEAD":
        return httpx.Response(200)
    assert path == settings.modeus_search_events_part
    assert json.loads(request.content)["attendeePersonId"] == [STUDENT]
    return httpx.Response(200, json={"_embedded": {
        "events": [{"id": CLASS_ID, "name": "Lecture", "_links": {}, "description": None,
                    "start": "2026-12-14T07:00:00Z", "end": "2026-12-14T08:30:00Z"}],
        "event-locations": [{"eventId": CLASS_ID, "customLocation": "Room 1"}],
    }})


@pytest.fixture
async def upstreams(monkeypatch, fake_redis_pool):
    due = {
        "label": "Due", "dataid": "duedate", "timestamp": datetime.fromisoformat("2026-12-16T13:00:00Z").timestamp(),
    }
    module = {"id": 42, "name": "Lab", "modname": "assign", "uservisible": True, "dates": [due]}
    moodle = {
        "core_user_get_users_by_field": [{"id": 7}],
        "core_enrol_get_users_courses": [{"id": 8, "shortname": "Web", "fullname": "Web development"}],
        "core_course_get_contents": [{"id": 9, "name": "Week", "modules": [module]}],
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "netology.ru":
            return netology(request)
        if request.url.host == "lms.utmn.ru":
            if request.url.path == settings.lms_login_part:
                return httpx.Response(200, json={"token": "lms-session"})
            assert request.url.params["wstoken"] == "lms-session"
            return httpx.Response(200, json=moodle[request.url.params["wsfunction"]])
        if request.url.host == "www.utmn.ru":
            html = ('<div class="item-employer"><div class="b-employer-photo"><img src="/photo"></div>'
                    '<div class="b-employer-desc"><a href="/staff">Tutor</a></div></div>')
            return httpx.Response(200, text=html if request.url.params["PAGEN_1"] == "1" else "")
        return modeus(request)

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport.handle_async_request)
    async with Redis(connection_pool=fake_redis_pool) as redis:
        FastAPICache.reset()
        FastAPICache.init(RedisBackend(redis), prefix=settings.redis_prefix)
        try:
            yield due
        finally:
            FastAPICache.reset()


async def test_rejected_login_does_not_issue_calendar_cookie(client, upstreams) -> None:
    rejected = {**CREDENTIALS, "password": "rejected"}
    first = await client.post("/api/netology/auth", json=rejected)
    assert first.status_code == 401 and "Netology" in first.json()["detail"]
    assert SESSION not in first.json()
    assert (await client.post("/api/netology/auth", json=CREDENTIALS)).status_code == 200
    second = await client.post("/api/modeus/person-id/", json=rejected)
    assert second.status_code == 401 and "Modeus" in second.json()["detail"]
    assert CALENDAR_COOKIE not in client.cookies


@pytest.fixture
async def student(client, upstreams):
    login = await client.post("/api/netology/auth", json=CREDENTIALS)
    client.headers[SESSION] = login.raise_for_status().json()[SESSION]
    person = await client.post("/api/modeus/person-id/", json=CREDENTIALS)
    assert person.raise_for_status().json() == STUDENT
    assert CALENDAR_COOKIE in client.cookies
    lms = (await client.post("/api/lms/auth", json=CREDENTIALS)).raise_for_status().json()
    client.headers.update({"modeus-person-id": person.json(), "lxp-id": str(lms["id"]), "lxp-token": lms["token"]})
    return client


async def test_selected_programs_and_time_zone(student) -> None:
    programs = (await student.get("/api/netology/courses/")).raise_for_status().json()["programs"]
    ids = [p["id"] for p in programs if p["has_schedule"]]
    assert ids == [1, 2]
    endpoint = "/api/bulk/events/"
    both = (await student.get(endpoint, params={**WEEK, "calendar_id": ids})).raise_for_status().json()
    assert {w["id"] for w in both["netology"]["webinars"]} == {1, 2}
    assert {h["id"] for h in both["netology"]["homework"]} == {21, 22}

    selected = {**WEEK, "calendar_id": ids[1]}
    utc = (await student.get(endpoint, params={**selected, "time_zone": "UTC"})).raise_for_status().json()
    assert not utc["failures"]
    assert [w["id"] for w in utc["netology"]["webinars"]] == [2]
    assert [h["id"] for h in utc["netology"]["homework"]] == [22]
    assert [e["id"] for e in utc["utmn"]["modeus_events"]] == [CLASS_ID]
    assert [e["id"] for e in utc["utmn"]["lms_events"]] == [42]
    local = (await student.get(endpoint, params={**selected, "time_zone": "Europe/Moscow"})).raise_for_status().json()
    assert utc["cached_at"] == local["cached_at"]
    for source, events, field, expected in (
        ("netology", "webinars", "starts_at", "2026-12-15T08:00:00Z"),
        ("netology", "homework", "deadline", "2026-12-18T12:00:00Z"),
        ("utmn", "modeus_events", "start", "2026-12-14T07:00:00Z"),
        ("utmn", "lms_events", "dt_end", "2026-12-16T13:00:00Z"),
    ):
        original = datetime.fromisoformat(utc[source][events][0][field])
        displayed = datetime.fromisoformat(local[source][events][0][field])
        assert original == displayed == datetime.fromisoformat(expected)
        assert original.utcoffset() == timedelta(0)
        assert displayed.utcoffset() == timedelta(hours=3)


async def test_refresh_detects_and_caches_a_moved_deadline(student, upstreams) -> None:
    params = {**WEEK, "calendar_id": 1, "time_zone": "UTC"}

    async def week(route="events"):
        response = await student.get(f"/api/bulk/{route}/", params=params)
        calendar = response.raise_for_status().json()
        assert not calendar["failures"]
        return calendar

    previous = (await week())["utmn"]["lms_events"][0]["dt_end"]
    assert (await week("refresh_events"))["changed"] is False
    upstreams["timestamp"] += timedelta(days=1).total_seconds()
    refreshed = await week("refresh_events")
    assert refreshed["changed"] is True
    updated = refreshed["utmn"]["lms_events"][0]["dt_end"]
    assert datetime.fromisoformat(updated) - datetime.fromisoformat(previous) == timedelta(days=1)
    assert (await week())["utmn"]["lms_events"][0]["dt_end"] == updated
