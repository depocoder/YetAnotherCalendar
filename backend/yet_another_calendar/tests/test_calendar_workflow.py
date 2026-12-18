"""Calendar workflows via HTTP, with a private Redis and synthetic provider responses."""
import datetime
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi_cache import FastAPICache
from fastapi_cache.backends.redis import RedisBackend
from httpx import AsyncClient
from icalendar import Calendar
from redis.asyncio import ConnectionPool, Redis

from yet_another_calendar.settings import settings
from yet_another_calendar.web.api.auth.utils import create_calendar_token
from yet_another_calendar.web.api.bulk import integration as bulk
from yet_another_calendar.web.api.bulk import schema as bulk_schema
from yet_another_calendar.web.api.lms import integration as lms
from yet_another_calendar.web.api.lms import schema as lms_schema
from yet_another_calendar.web.api.modeus import integration as modeus
from yet_another_calendar.web.api.netology import integration as netology
from yet_another_calendar.web.api.netology import schema as netology_schema

PERSON = "00000000-0000-0000-0000-000000000001"
HEADERS = {"modeus-person-id": PERSON, "lxp-token": "demo", "lxp-id": "42", "_netology-on-rails_session": "demo"}
TASK_PATH = "/profile/program/example/lessons/31/lesson_items/32"
MOSCOW = ZoneInfo("Europe/Moscow")


@pytest.fixture
async def week(fake_redis_pool: ConnectionPool, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict]:
    """The subscription feed and the one-week download see the same Wednesday."""
    today = datetime.datetime.now(tz=datetime.UTC).date()
    monday = today - datetime.timedelta(days=today.weekday())
    wednesday = monday + datetime.timedelta(days=2)
    due = datetime.datetime.combine(wednesday, datetime.time(20, 45), tzinfo=MOSCOW)
    task = {
        "id": 32, "lesson_id": 31, "type": "task", "title": f"Обработка ошибок (дедлайн {wednesday:%d.%m.%Y})",
        "path": TASK_PATH, "passed": True,
        "lesson_task": {
            "task_type": "common", "deadline": due.isoformat(),
            "homework": {"status": "accepted", "score": "excellent"},
        },
    }
    webinar = {
        "id": 33, "lesson_id": 31, "type": "webinar", "title": "Тестирование API",
        "starts_at": f"{wednesday}T12:15:00Z", "ends_at": f"{wednesday}T13:45:00Z",
    }
    date_only = {
        "id": 35, "lesson_id": 31, "type": "task", "title": f"Тест (дедлайн {monday:%d.%m.%Y})",
        "path": "/profile/program/example/lessons/31/lesson_items/35", "passed": False,
    }
    no_time = {**date_only, "id": 36, "title": "Без времени", "lesson_task": {"deadline": str(monday)}}
    midnight = {**date_only, "id": 37, "lesson_task": {"deadline": f"{wednesday}T00:00:00+03:00"}}
    naive = {**date_only, "id": 38, "title": "Без зоны", "lesson_task": {"deadline": f"{monday}T00:01:00"}}
    later = {**webinar, "id": 34, "starts_at": f"{wednesday + datetime.timedelta(days=7)}T12:15:00Z",
             "ends_at": f"{wednesday + datetime.timedelta(days=7)}T13:45:00Z"}
    answers = {
        settings.netology_get_programs_part.format(calendar_id=51): {
            "profession_modules": [{"program": {"id": 52, "name": "РКСП"}}],
        },
        settings.netology_get_events_part.format(program_id=52): {
            "title": "РКСП",
            "lessons": [{"lesson_items": [task, webinar, later, date_only, no_time, midnight, naive]}],
        },
        settings.netology_student_calendar_part: {
            "programs": [{"title": "5 семестр. РКСП", "access_levels": [{"current_program_id": 52}]}],
        },
        settings.netology_program_homework_part.format(program_id=52): {"lesson_items": [task, naive, date_only, no_time]},
        settings.netology_student_actual_part: {"expert_feedback": {
            "homework_url": f"https://netology.ru{TASK_PATH}", "content": "Проверки пройдены.",
            "homework_status": "accepted",
        }},
    }

    async def netology_call(
            cookies: netology_schema.NetologyCookies, request_settings: dict, timeout: int = 15,
    ) -> dict:
        return answers[request_settings["url"]]

    async def lms_call(request_settings: dict) -> list | dict:
        params = request_settings["params"]
        if params["wsfunction"] == "core_enrol_get_users_courses":
            return [{"id": 61, "shortname": "РКСП", "fullname": "РКСП"}]
        if params["wsfunction"] == "core_course_get_contents":
            return [{"id": 62, "name": "Практика", "modules": [{
                "id": 63, "name": "Проект", "uservisible": True, "modname": "assign",
                "dates": [{"label": "Сдать до", "timestamp": int(due.timestamp()), "dataid": "duedate"}],
            }]}]
        assert params["wsfunction"] == "gradereport_user_get_grade_items"
        if params["courseid"] == 70:
            raise HTTPException(400, "moodle_exception")
        return {"usergrades": [{"gradeitems": [
            {"itemtype": "mod", "cmid": 64, "graderaw": 8, "grademax": 20},
            {"itemtype": "mod", "cmid": 63, "graderaw": 17, "grademax": 20},
        ]}]}

    monkeypatch.setattr(netology, "send_request", netology_call)
    monkeypatch.setattr(lms, "send_request", lms_call)
    monkeypatch.setattr(modeus, "get_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(modeus, "login", AsyncMock(return_value="local-only"))
    async with Redis(connection_pool=fake_redis_pool) as redis:
        FastAPICache.reset()
        FastAPICache.init(RedisBackend(redis))
        try:
            yield {"timeMin": monday.isoformat(), "timeMax": (monday + datetime.timedelta(days=6)).isoformat(),
                   "calendar_id": 51, "time_zone": "Europe/Moscow"}
        finally:
            FastAPICache.reset()


async def test_calendar_task_matches_expert_review(client: AsyncClient, week: dict) -> None:
    calendar = await client.get("/api/bulk/events/", params=week, headers=HEADERS)
    grades = await client.get("/api/grades/netology/", headers=HEADERS)
    assert calendar.status_code == grades.status_code == 200
    assert calendar.json()["failures"] == []
    result, = [item for item in grades.json()["programs"][0]["tasks"] if item["id"] == 32]
    card, = [item for item in calendar.json()["netology"]["homework"] if item["id"] == result["id"]]
    feedback = grades.json()["feedback"]
    assert card["id"] == result["id"] == 32
    assert card["review_status"] == result["status"] == feedback["homework_status"] == "accepted"
    assert card["score"] == result["score"] == "excellent"
    assert datetime.datetime.fromisoformat(card["deadline"]) == datetime.datetime.fromisoformat(result["deadline"])
    assert card["url"] == result["url"] == feedback["homework_url"]
    assert (feedback["semester"], feedback["content"]) == (5, "Проверки пройдены.")


async def test_lms_calendar_card_uses_its_own_grade(client: AsyncClient, week: dict) -> None:
    calendar = await client.get("/api/bulk/events/", params=week, headers=HEADERS)
    assert calendar.status_code == 200
    card, = calendar.json()["utmn"]["lms_events"]
    grades = await client.get("/api/grades/lms/", params={"course_id": card["course_id"]}, headers=HEADERS)
    assert grades.status_code == 200
    assert grades.json()[str(card["id"])]["text"] == "17 из 20"
    closed = await client.get("/api/grades/lms/", params={"course_id": 70}, headers=HEADERS)
    assert closed.status_code == 200 and closed.json() == {}


async def test_week_download_imports_webinar_and_due_date(client: AsyncClient, week: dict) -> None:
    download = await client.get("/api/bulk/export_ics/", params=week, headers=HEADERS)
    assert download.status_code == 200
    calendar = Calendar.from_ical(download.content)
    assert not calendar.get_missing_tzids()
    assert "Europe/Moscow" in {str(zone["TZID"]) for zone in calendar.walk("VTIMEZONE")}
    events = calendar.walk("VEVENT")
    by_id = {str(event["UID"]): event for event in events}
    assert set(by_id) == {"32", "33", "35", "36", "37", "38", "63"}  # excludes the webinar from next week
    wednesday = datetime.date.fromisoformat(week["timeMin"]) + datetime.timedelta(days=2)
    webinar = by_id["33"]
    assert str(webinar["SUMMARY"]) == "Netology: РКСП"
    assert "Тестирование API" in str(webinar["DESCRIPTION"])
    assert webinar.decoded("DTSTART") == datetime.datetime.combine(wednesday, datetime.time(15, 15), tzinfo=MOSCOW)
    assert webinar.decoded("DTEND") == datetime.datetime.combine(wednesday, datetime.time(16, 45), tzinfo=MOSCOW)
    due = datetime.datetime.combine(wednesday, datetime.time(20, 45), tzinfo=MOSCOW)
    assert by_id["63"].decoded("DTEND") == due
    assert by_id["32"].decoded("DTEND") == due
    assert by_id["37"].decoded("DTEND") == datetime.datetime.combine(wednesday, datetime.time(), tzinfo=MOSCOW)
    assert "17 из 20" in str(by_id["63"]["DESCRIPTION"])
    assert "отлично" in str(by_id["32"]["DESCRIPTION"])


async def test_monday_deadlines_survive_week_filter(client: AsyncClient, week: dict) -> None:
    monday = datetime.date.fromisoformat(week["timeMin"])
    start = datetime.datetime.combine(monday, datetime.time(), tzinfo=datetime.UTC)
    calendar = await client.get("/api/bulk/events/", params=week, headers=HEADERS)
    grades = await client.get("/api/grades/netology/", headers=HEADERS)
    download = await client.get("/api/bulk/export_ics/", params=week, headers=HEADERS)
    assert calendar.status_code == grades.status_code == download.status_code == 200
    assert calendar.json()["failures"] == []
    cards = {item["id"]: item for item in calendar.json()["netology"]["homework"]}
    tasks = {item["id"]: item for item in grades.json()["programs"][0]["tasks"]}
    events = {int(event["UID"]): event for event in Calendar.from_ical(download.content).walk("VEVENT")}
    # Both title and ISO dates are Monday at 00:00 UTC. Keep the existing evening slot in the export.
    for uid in (35, 36):
        assert datetime.datetime.fromisoformat(cards[uid]["deadline"]) == start
        assert events[uid].decoded("DTEND") == start + datetime.timedelta(hours=18)
    end_of_day = datetime.datetime.combine(monday, datetime.time(23, 59, 59), tzinfo=MOSCOW)
    for uid in (35, 36):
        assert datetime.datetime.fromisoformat(tasks[uid]["deadline"]) == end_of_day
    due = start + datetime.timedelta(minutes=1)
    assert datetime.datetime.fromisoformat(cards[38]["deadline"]) == due
    assert datetime.datetime.fromisoformat(tasks[38]["deadline"]) == due
    assert events[38].decoded("DTEND") == due


async def test_local_week_edges_share_one_cache_without_dropping_or_duplicating_deadlines(
        client: AsyncClient, week: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monday = datetime.date.fromisoformat(week["timeMin"])
    sunday = monday + datetime.timedelta(days=6)
    following = sunday + datetime.timedelta(days=1)
    deadlines = {
        41: f"{monday}T00:01:00+03:00",
        42: f"{sunday}T23:59:59.500Z",
        43: f"{following}T00:00:00+03:00",
        44: f"{sunday}T23:54:00-05:00",
        45: monday.isoformat(),
    }

    async def lessons(cookies: netology_schema.NetologyCookies, program_id: int) -> netology_schema.CalendarResponse:
        return netology_schema.CalendarResponse.model_validate({
            "title": "Lab", "lessons": [{"lesson_items": [
                {"id": uid, "type": "task", "title": "Lab", "path": f"/{uid}", "lesson_id": 1,
                 "passed": False, "lesson_task": {"deadline": deadline}}
                for uid, deadline in deadlines.items()
            ]}],
        })

    monkeypatch.setattr(netology, "get_events_by_id", lessons)
    client.cookies.set("yac_calendar", create_calendar_token(PERSON))

    async def fetch(route: str = "events", **params: object) -> tuple[set[int], dict]:
        r = await client.get(f"/api/bulk/{route}/", params={**week, **params}, headers=HEADERS)
        data = r.raise_for_status().json()
        assert not data["failures"]
        return {task["id"] for task in data["netology"]["homework"]}, data

    local, initial = await fetch()
    assert local == {41, 45}
    utc, cached = await fetch(time_zone="UTC", cache_only=True)
    assert utc == {42, 43, 45}
    assert cached["cached_at"] == initial["cached_at"]
    assert (await fetch(time_zone="America/New_York", cache_only=True))[0] == {42, 43, 44, 45}
    next_week = {"timeMin": following.isoformat(), "timeMax": (following + datetime.timedelta(days=6)).isoformat()}
    assert (await fetch(**next_week))[0] == {42, 43, 44}
    download = await client.get("/api/bulk/export_ics/", params=week, headers=HEADERS)
    events = Calendar.from_ical(download.raise_for_status().content).walk("VEVENT")
    assert {int(e["UID"]) for e in events} == {41, 45, 63}
    deadlines[43] = f"{following}T01:00:00+03:00"
    ids, refreshed = await fetch("refresh_events")
    assert ids == local and not refreshed["changed"]
    deadlines[43] = f"{sunday}T23:59:59+03:00"
    ids, refreshed = await fetch("refresh_events")
    assert ids == {41, 43, 45} and refreshed["changed"]


def test_ics_homework_slot_lasts_two_hours_across_spring_clock_change() -> None:
    calendar = bulk_schema.CalendarResponse.model_validate({
        "netology": {"webinars": [], "homework": [{
            "id": 41, "type": "task", "title": "DST", "block_title": "Lab", "path": "/41", "lesson_id": 1,
            "passed": False, "lesson_task": {"deadline": "2026-03-29T03:30:00+02:00"},
        }]},
        "utmn": {"modeus_events": [], "lms_events": []},
    })
    data = b"".join(bulk.export_to_ics(calendar.change_timezone("Europe/Berlin")))
    event, = Calendar.from_ical(data).walk("VEVENT")
    assert event.decoded("DTSTART").astimezone(datetime.UTC) == datetime.datetime.fromisoformat("2026-03-28T23:30:00Z")
    assert event.decoded("DTEND").astimezone(datetime.UTC) == datetime.datetime.fromisoformat("2026-03-29T01:30:00Z")


async def test_subscription_feed_stops_after_revocation(
        client: AsyncClient, week: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ics_pepper", "only-for-local-tests")
    cookies = netology_schema.NetologyCookies.model_validate({"_netology-on-rails_session": "demo"})
    monkeypatch.setattr(netology, "auth_netology", AsyncMock(return_value=cookies))
    monkeypatch.setattr(lms, "auth_lms", AsyncMock(return_value=lms_schema.User(id=42, token="demo")))
    created = await client.post("/api/subscription/", json={
        "netology": {"username": "student@example.invalid", "password": "demo-only"},
        "lxp": {"username": "student@study.utmn.ru", "password": "demo-only"},
        "modeus_person_id": PERSON, "calendar_ids": [week["calendar_id"]], "time_zone": week["time_zone"],
    })
    assert created.status_code == 200
    feed = urlsplit(created.json()["url"]).path
    first = await client.get(feed)
    assert first.status_code == 200 and first.headers["content-type"].startswith("text/calendar")
    events = Calendar.from_ical(first.content).walk("VEVENT")
    assert any("Тестирование API" in str(event["DESCRIPTION"]) for event in events)
    assert (await client.get(feed)).content == first.content
    revoked = await client.delete(feed.removesuffix("/calendar.ics"))
    assert revoked.status_code == 200 and revoked.json() == {"deleted": True}
    stopped = await client.get(feed)
    assert stopped.status_code == 404 and b"VCALENDAR" not in stopped.content
