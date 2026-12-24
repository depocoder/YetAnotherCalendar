"""Yandex widget, deterministic matching, tutor ownership and scheduling."""
import asyncio
import json
import uuid
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from redis.asyncio import Redis
from redis.asyncio.client import Pipeline

from yet_another_calendar.web import lifespan, yandex_sync as sync
from yet_another_calendar.web.api.auth.utils import create_access_token, create_calendar_token
from yet_another_calendar.web.api.modeus.schema import CycleRealization, FullEvent
from yet_another_calendar.web.api.mts import integration as mts
from yet_another_calendar.web.api.mts import yandex
from yet_another_calendar.web.api.mts.schema import MtsLinkBody, YandexCalendars, calendar_url

PATH = "/api/mts/yandex-calendars"
WIDGET = "https://calendar.360.yandex.ru/embed/week?&tz_id=Europe/Moscow&layer_ids="
JOIN = "https://my.mts-link.ru/j/100/900"
OTHER = JOIN + "/session/200"
TODAY = date(2026, 12, 23)
SOURCES = {2024: calendar_url(123), 2025: calendar_url(456), 2026: calendar_url(789)}


def lesson(start="17:40", title="Математика I", teacher="Петров Иван") -> FullEvent:
    stamp = datetime.fromisoformat(f"{TODAY}T{start}:00+05:00")
    return FullEvent.model_validate({
        "id": uuid.uuid4(), "customLocation": "Нетология", "name": "Тема", "description": None,
        "start": stamp, "end": stamp + timedelta(minutes=90), "teacher_full_name": teacher,
        "course_name": title, "cycle_realization": "unknown",
    })


def webinar(url=JOIN, end="18:50", name="🔷 Математика. Группа 24.01. Иван Петров"):
    return yandex.Webinar(
        yandex._moscow_time(f"{TODAY}T15:40:00"), yandex._moscow_time(f"{TODAY}T{end}:00"),
        name, url,
    )


def link(lesson_id, url=JOIN):
    return MtsLinkBody.model_validate({"lessonId": lesson_id, "url": url, "course": "Математика"})


async def test_tutor_only_sources_and_disable_all(client, fake_redis_pool, monkeypatch):
    monkeypatch.setattr(mts.settings, "yandex_layers", {})
    auth = {"Authorization": f"Bearer {create_access_token()}"}
    student = {"Authorization": f"Bearer {create_calendar_token('student')}"}
    payload = {"calendars": {str(year): url for year, url in SOURCES.items()}}
    for headers in ({}, student):
        assert (await client.get(PATH, headers=headers)).status_code in (401, 403)
        assert (await client.put(PATH, headers=headers, json=payload)).status_code in (401, 403)
    assert (await client.get(PATH, headers=auth)).json() == {"calendars": {}}
    monkeypatch.setattr(mts.settings, "yandex_layers", {2024: 123})
    assert (await client.get(PATH, headers=auth)).json() == {"calendars": {"2024": SOURCES[2024]}}
    pasted = {"calendars": {**payload["calendars"], "2025": WIDGET + "456&layer_names=demo&uid=test-user"}}
    assert (await client.put(PATH, headers=auth, json=pasted)).json() == payload
    assert (await client.get(PATH, headers=auth)).json() == payload
    async with Redis(connection_pool=fake_redis_pool) as redis:
        assert await redis.ttl(mts._CALENDARS_KEY) == -1
        assert b"test-user" not in await redis.get(mts._CALENDARS_KEY)
    for bad in (
        "https://other.example/embed/week?layer_ids=123", WIDGET + "123,456", WIDGET + "123&layer_ids=456",
        WIDGET + "0", WIDGET + "789&private_token=test", WIDGET + "456", WIDGET + "123#fragment",
    ):
        invalid = {"calendars": {"2024": bad, "2025": WIDGET + "456"}}
        assert (await client.put(PATH, headers=auth, json=invalid)).status_code == 422
    assert (await client.get(PATH, headers=auth)).json() == payload
    assert (await client.put(PATH, headers=auth, json={"calendars": {}})).status_code == 200
    assert (await client.get(PATH, headers=auth)).json() == {"calendars": {}}
    with patch.object(yandex, "fetch_webinars") as fetch:
        assert await sync.sync_once(fake_redis_pool, TODAY) == 0
        fetch.assert_not_called()


async def test_widget_session_and_link_filter(monkeypatch):
    event = {
        "isAllDay": False, "layerId": 123, "timezone": "Europe/Moscow",
        "name": "🔺 Математика. Группы 24.01 и 24.02. Петров", "externalId": str(uuid.uuid4()),
        "startTs": "2026-12-23T12:40:00+00:00", "endTs": "2026-12-23T18:50:00", "description": JOIN,
    }
    data = {"data": {"events": [
        event, dict(event, description=f"два занятия\n{OTHER}"), dict(event, description=None),
        dict(event, description=f"{JOIN}\n{OTHER}"), dict(event, description="https://netology.ru/1"),
        dict(event, description="https://my.mts-link.ru.example.org/j/100/900"),
        dict(event, isAllDay=True), dict(event, layerId=456), dict(event, timezone="UTC"),
    ]}}

    def handle(request):
        assert request.url.host == "calendar.360.yandex.ru"
        assert "authorization" not in request.headers
        if request.method == "GET":
            assert request.url.params["layer_ids"] == "123"
            config = json.dumps({"ckey": "anon", "connectionId": "cid", "locale": "ru"})
            return httpx.Response(200, text=f'<script id="session-config">{config}</script>')
        assert request.url.path == "/embed/models"
        assert request.headers["x-yandex-maya-ckey"] == "anon"
        model = json.loads(request.content)["models"][0]
        assert model["name"] == "get-events" and model["params"]["layerId"] == [123]
        assert model["params"]["to"] == "2026-12-29"
        return httpx.Response(200, json={"models": [data]})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    items = await yandex.fetch_webinars(123, TODAY, TODAY + timedelta(days=6))
    assert items[0].start.hour == 15
    assert items[0].title == event["name"]
    assert items[0].external_id == event["externalId"]
    assert [item.url for item in items] == [JOIN, OTHER, None, None, None, None]
    data.update(error={"name": "validate"})
    with pytest.raises(ValueError, match="rejected"):
        await yandex.fetch_webinars(123, TODAY, TODAY + timedelta(days=6))


def test_match_consecutive_pairs_timezone_and_parallel_groups():
    first, second = lesson(), lesson("19:20")
    physics = lesson(title="Трек: Физика")
    items = [webinar(end="18:45"), webinar(OTHER, name="Физика. Петров")]
    assert {item.lesson_id: str(item.url) for item in yandex.match([first, second, physics], items)} == {
        first.id: JOIN, second.id: JOIN, physics.id: OTHER,
    }
    assert not yandex.match([first, lesson()], items)
    assert not yandex.match([first], [webinar(), webinar(OTHER)])
    assert not yandex.match([first], [webinar(), webinar(None)])
    assert not yandex.match([second], [webinar(end="18:44")])
    assert not yandex.match([first], [webinar(name="Математика. Петрова")])
    assert not yandex.match([lesson(teacher="unknown"), lesson(title="unknown")], [webinar()])


def assessment(group, start="17:40"):
    item = lesson(start)
    item.name = f"Повторная аттестация МА {group} нетология"
    return item


def combined(groups="Группы АТ-11 и АТ-12", **kwargs):
    return webinar(name=f"ППА. Математика. {groups}. Иван Петров", end="17:10", **kwargs)


@pytest.mark.parametrize(("title", "codes"), [
    ("Группы АТ-11 и АТ-12", ["АТ-12", "АТ-11"]),
    ("Группа 24.01 и 24.02", ["-24.01", "-24.02"]),
    ("Группы П-01, П-02 и П-03", ["П-02", "П-03", "П-01"]),
])
def test_shared_webinar_requires_every_listed_group_once(title, codes):
    lessons = [assessment(code) for code in codes]
    items = [combined(title)]
    assert {m.lesson_id: str(m.url) for m in yandex.match(lessons, items)} == {item.id: JOIN for item in lessons}
    assert not yandex.match(lessons[:-1], items)
    assert not yandex.match([*lessons, assessment("АТ-99")], items)
    assert not yandex.match([*lessons[:-1], assessment(codes[0])], items)
    assert not yandex.match([*lessons[:-1], lesson()], items)


@pytest.mark.parametrize("title", [
    "Группа АТ-15 и АТ-16", "Группы АТ-11 и АТ-120", "Группы АТ-11 и АТ-11",
    "Группы АТ-11 и АТ-12 и неизвестная", "Группы АТ-11 и АТ-12, АТ-13",
    "Группы 24.11 и 24.12", "Группы АТ-11 и АТ-12. Группа АТ-13", "Группы АТ-11/АТ-12",
])
def test_shared_mismatch_cannot_fall_back_to_single_lesson(title):
    first, second = assessment("АТ-11"), assessment("АТ-12")
    assert not yandex.match([first, second], [combined(title)])
    assert not yandex.match([first], [combined(title)])


def test_shared_webinar_cycle_codes_must_agree_with_lesson_names():
    first, second = lesson(), lesson()
    for item, code in [(first, "ат–11"), (second, "АТ-12")]:
        item.cycle_realization = CycleRealization(id=uuid.uuid4(), name="Зачёт", code=f"МА {code}")
    assert len(yandex.match([first, second], [combined()])) == 2
    first.name = "Зачёт АТ-12"
    assert not yandex.match([first, second], [combined()])


def test_shared_webinar_rejects_competing_events_times_and_unknown_groups():
    first, second = assessment("АТ-11"), assessment("АТ-12")
    for other in (combined(), combined(url=None), webinar(OTHER), webinar(None)):
        assert not yandex.match([first, second], [combined(), other])
    assert not yandex.match([first, second], [combined(url=None)])
    assert not yandex.match([first, second], [combined("Отмена. Группы АТ-11 и АТ-12")])
    second.end_time -= timedelta(minutes=5)
    assert not yandex.match([first, second], [combined()])
    second.end_time = first.end_time
    second.teacher_full_name = "Петров Пётр"
    assert not yandex.match([first, second], [combined()])
    second.teacher_full_name = first.teacher_full_name
    second.course_name = "Математика II"
    assert not yandex.match([first, second], [combined()])
    second.course_name = first.course_name
    second.id = first.id
    assert not yandex.match([first, second], [combined()])


def test_separately_named_practice_and_consultation_require_order_and_full_coverage():
    items = [webinar(name="Математика. Группа П-19. Консультация. Группа К-19. Иван Петров")]
    first, second = assessment("П-19"), assessment("К-19", "19:20")
    assert {m.lesson_id for m in yandex.match([second, first], items)} == {first.id, second.id}
    assert not yandex.match([first], items)
    assert not yandex.match([first, assessment("К-19")], items)
    assert not yandex.match([assessment("К-19"), assessment("П-19", "19:20")], items)
    assert not yandex.match([first, second], [*items, webinar(None, end="17:10")])


async def test_shared_import_preserves_manual_link_and_explicit_deletion(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    first, second = assessment("АТ-11"), assessment("АТ-12")
    monkeypatch.setattr(mts.settings, "yandex_layers", {2025: 123})
    monkeypatch.setattr(yandex, "fetch_webinars", AsyncMock(return_value=[combined()]))
    monkeypatch.setattr(yandex, "fetch_lessons", AsyncMock(return_value=[first, second]))
    await mts.save_link(pool, first.id, OTHER, "Курс вручную")
    assert await sync.sync_once(pool, TODAY) == 1
    assert await mts.get_links(pool, [first.id, second.id]) == {str(first.id): OTHER, str(second.id): JOIN}
    assert await mts.get_course(pool, first.id) == "Курс вручную"
    await mts.delete_link(pool, second.id)
    assert await sync.sync_once(pool, TODAY) == 0
    assert await mts.get_links(pool, [first.id, second.id]) == {str(first.id): OTHER}


@pytest.mark.parametrize(("course", "title"), [
    ("Иностранный язык: английский (средний уровень I)_1 триместр", "Ин. яз. Группа Int 26.02"),
    ("Иностранный язык: английский (предпороговый уровень II)", "ППА Ин. яз."),
    ('Мастерская "История России"', "История России"),
    ('Философия: технологии мышления (мастерская "Человек: природа и этика")', "Зачёт. Философия: технологии мышления"),
    ("Дискретная математика 2", "Дискретная математика"),
    ("Дискретная математика 2", "Дискретная математика 2"),
    ("Базы данных и визуализация данных-1", "Базы данных и визуализация данных"),
    ("Статическое и динамическое моделирование-2", "Статическое и динамическое моделирование"),
])
def test_widget_course_names_still_require_a_unique_teacher_and_time(course, title):
    meeting = webinar(name=f"{title}. Петров")
    one = lesson(title=course)
    two = lesson(title=course, teacher="Иванова")
    assert [m.lesson_id for m in yandex.match([one, two], [meeting])] == [one.id]
    assert not yandex.match([one, lesson(title=course)], [meeting])
    assert not yandex.match([lesson("16:00", title=course)], [meeting])
    assert not yandex.match([one], [meeting, webinar(OTHER, name=f"{title}. Петров")])


def test_conflicting_semester_cancellation_and_different_language():
    course = lesson(title="Дискретная математика 2")
    for title in ("Дискретная математика 1", "Дискретная математика 20", "Отмена! Дискретная математика"):
        assert not yandex.match([course], [webinar(name=f"{title}. Петров")])
    assert not yandex.match([lesson()], [webinar(name="Математика Петров (отменён)")])
    assert not yandex.match([lesson(title="Иностранный язык: немецкий")], [webinar(name="Ин. яз. Петров")])


def test_assessment_without_course_requires_whole_title_and_teacher():
    exam = lesson(title="unknown")
    exam.name = "Основная ПА Компьютерные сети разница за 2 семестр"
    item = webinar(name=f"{exam.name} Петров")
    assert yandex.match([exam], [item])[0].course is None
    assert not yandex.match([exam], [webinar(name=exam.name)])
    assert not yandex.match([exam], [webinar(name="Основная ПА Компьютерные сети Петров")])


async def test_modeus_dates_cohort_refresh_and_partial_page(monkeypatch):
    response = httpx.Response(401, request=httpx.Request("POST", "https://example.test/"))
    calendar = Mock(page=None)
    calendar.serialize_modeus_response.return_value = [lesson()]
    search = AsyncMock(side_effect=[httpx.HTTPStatusError("expired", request=response.request, response=response),
                                   calendar, calendar])
    monkeypatch.setattr(yandex.modeus, "get_donor_token", AsyncMock(return_value="old"))
    monkeypatch.setattr(yandex.modeus, "refresh_donor_token", AsyncMock(return_value="new"))
    monkeypatch.setattr(yandex.modeus, "resolve_profile_names", AsyncMock(return_value=["IT"]))
    monkeypatch.setattr(yandex.modeus, "search_calendar", search)
    assert len(await yandex.fetch_lessons(2025, TODAY, TODAY + timedelta(days=6))) == 1
    token, payload = search.await_args.args
    assert token == "new" and payload["learningStartYear"] == [2025]
    assert payload["timeMin"] == "2026-12-22T21:00:00+00:00"
    assert payload["timeMax"] == "2026-12-29T20:59:59+00:00"
    calendar.page = Mock(total_elements=2)
    calendar.embedded.events = [lesson()]
    with pytest.raises(ValueError, match="Incomplete"):
        await yandex.fetch_lessons(2025, TODAY, TODAY)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH"])
async def test_auto_refresh_then_manual_override_and_delete(method, client, fake_redis_pool):
    pool, target = fake_redis_pool, uuid.uuid4()
    assert await mts.save_yandex_link(pool, link(target))
    assert not await mts.save_yandex_link(pool, link(target))
    assert await mts.save_yandex_link(pool, link(target, OTHER))
    assert (await client.get(f"/api/mts/{target}")).headers["location"] == OTHER
    assert (await client.post("/api/mts/links", json={"lessonIds": [str(target)]})).json()["links"][str(target)] == OTHER
    path = f"/api/mts/link/{target}"
    auth = {"Authorization": f"Bearer {create_access_token()}"}
    # Even saving the same URL manually must end automatic ownership.
    body = {"url": OTHER}
    if method == "POST":
        body["lessonId"] = str(target)
    if method != "PATCH":
        body["course"] = "Ручной курс"
    endpoint = "/api/mts/link" if method == "POST" else path
    assert (await client.request(method, endpoint, json=body, headers=auth)).status_code == 200
    assert not await mts.save_yandex_link(pool, link(target))
    assert await mts.get_link(pool, target) == OTHER
    assert await mts.get_course(pool, target) == body.get("course", "Математика")
    assert (await client.delete(path, headers=auth)).status_code == 204
    assert not await mts.save_yandex_link(pool, link(target))
    assert await mts.get_links(pool, [target]) == {}
    await mts.save_link(pool, target, OTHER)
    assert await mts.get_link(pool, target) == OTHER


async def test_tutor_wins_between_watch_and_exec(fake_redis_pool, monkeypatch):
    pool, target = fake_redis_pool, uuid.uuid4()
    original = Pipeline.mget
    calls = 0

    async def interleave(pipe, keys):
        nonlocal calls
        values = await original(pipe, keys)
        calls += 1
        if calls == 1:
            await mts.save_link(pool, target, OTHER, "Manual")
        return values

    monkeypatch.setattr(Pipeline, "mget", interleave)
    assert not await mts.save_yandex_link(pool, link(target))
    assert calls >= 2
    assert await mts.get_link(pool, target) == OTHER
    assert await mts.get_course(pool, target) == "Manual"


async def test_independent_cohorts_conflict_and_failure(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    await mts.save_calendars(pool, YandexCalendars(calendars=SOURCES))
    shared, single = lesson(), lesson("19:20")
    layers = AsyncMock(side_effect=[[webinar()], [webinar(OTHER)], TimeoutError()])
    lessons = AsyncMock(side_effect=[[shared, single], [shared]])
    monkeypatch.setattr(yandex, "fetch_webinars", layers)
    monkeypatch.setattr(yandex, "fetch_lessons", lessons)
    assert await sync.sync_once(pool, TODAY) == 1
    assert [call.args[0] for call in layers.await_args_list] == [123, 456, 789]
    assert [call.args[0] for call in lessons.await_args_list] == [2024, 2025]
    assert all(call.args[1:] == (TODAY, TODAY + timedelta(days=6)) for call in layers.await_args_list)
    assert await mts.get_links(pool, [shared.id, single.id]) == {str(single.id): JOIN}


async def test_missing_link_and_source_change_during_import(fake_redis_pool, monkeypatch):
    pool, target = fake_redis_pool, lesson()
    monkeypatch.setattr(mts.settings, "yandex_layers", {2024: 123})
    layers = AsyncMock(side_effect=[[webinar(None)], [webinar()]])
    monkeypatch.setattr(yandex, "fetch_webinars", layers)

    async def disable_while_fetching(*_):
        await mts.save_calendars(pool, YandexCalendars(calendars={}))
        return [target]

    fetch = AsyncMock(side_effect=disable_while_fetching)
    monkeypatch.setattr(yandex, "fetch_lessons", fetch)
    assert await sync.sync_once(pool, TODAY) == 0
    fetch.assert_not_called()
    assert await sync.sync_once(pool, TODAY) == 0
    fetch.assert_awaited_once()
    assert await mts.get_links(pool, [target.id]) == {}


async def test_lifespan_starts_worker_and_cancels_before_redis_shutdown(fastapi_app, fake_redis_pool, monkeypatch):
    started, stopped = asyncio.Event(), asyncio.Event()

    async def work(pool):
        assert pool is fake_redis_pool
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def shutdown(app):
        assert stopped.is_set()

    fastapi_app.state.redis_pool = fake_redis_pool
    monkeypatch.setattr(lifespan, "init_redis", Mock())
    monkeypatch.setattr(lifespan, "shutdown_redis", shutdown)
    monkeypatch.setattr(lifespan, "Redis", AsyncMock())
    monkeypatch.setattr(lifespan.upstream_health, "init", Mock())
    monkeypatch.setattr(lifespan.FastAPICache, "init", Mock())
    monkeypatch.setattr(sync, "run", work)
    async with asyncio.timeout(3), lifespan.lifespan_setup(fastapi_app):
        await started.wait()
    assert stopped.is_set()


async def test_workers_share_interval_and_recover(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    work = AsyncMock(side_effect=[TimeoutError(), 1])
    monkeypatch.setattr(sync, "sync_once", work)
    sleeping = asyncio.Queue()
    wake_up = asyncio.Event()

    async def pause(seconds):
        sleeping.put_nowait(seconds)
        await wake_up.wait()

    monkeypatch.setattr(sync, "asyncio", Mock(timeout=asyncio.timeout, sleep=pause))
    tasks = [asyncio.create_task(sync.run(pool)) for _ in range(2)]
    try:
        async with asyncio.timeout(3):
            delays = [await sleeping.get(), await sleeping.get()]
            assert work.await_count == 1
            assert 899 <= max(delays) <= 900
            async with Redis(connection_pool=pool) as redis:
                await redis.delete(sync._CLAIM)
            wake_up.set()
            wake_up.clear()
            await sleeping.get()
            await sleeping.get()
            assert work.await_count == 2
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
