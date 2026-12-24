"""Yandex is optional. Only sustained loss of all calendar reads can raise an alarm."""
import datetime as dt
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from redis.asyncio import Redis

from yet_another_calendar.web import yandex_sync
from yet_another_calendar.web.api import upstream_health as health
from yet_another_calendar.web.api.mts import integration as mts
from yet_another_calendar.web.api.mts import yandex
from yet_another_calendar.web.api.mts.schema import YandexCalendars, calendar_url

START = dt.datetime(2026, 12, 4, 17, 7, 42, tzinfo=dt.UTC)
INTERVAL = dt.timedelta(seconds=yandex_sync.INTERVAL)
DAY = dt.timedelta(days=1)


async def cycle(pool, at, successes=0):
    results = [health.Outcome("yandex", "ok", 35)] * 3  # widget bootstrap succeeded
    results += [health.Outcome("yandex", "ok" if i < successes else "http:503", 120) for i in range(3)]
    await health.record_yandex_sync(pool, results, attempted=3, successful=successes, now=at)


async def stats(pool, at):
    async with Redis(connection_pool=pool) as redis:
        result = await health.build_summary(redis, now=at)
    return result.status, next(row for row in result.services if row.service == "yandex")


@pytest.mark.parametrize(("core", "expected"), [
    ([], "unknown"), (["ok"], "ok"), (["network"], "degraded"), (["timeout", "timeout"], "down"),
])
async def test_core_color_and_full_outage_threshold(fake_redis_pool, core, expected):
    pool = fake_redis_pool
    health.init(pool)
    try:
        await cycle(pool, START - INTERVAL, 3)
        # 97 successive failures including exactly +24 h. The first bucket is
        # already outside the rolling window by the time the alert can fire.
        for i in range(97):
            await cycle(pool, START + i * INTERVAL)
        await health.record([health.Outcome("modeus", code) for code in core], now=START + DAY)
        overall, row = await stats(pool, START + DAY)
        assert overall == expected and row.status == "degraded"
        assert row.last_attempt_at == START + DAY and row.failure_since == START
        assert row.last_success_at == START - INTERVAL
        assert row.windows["1h"].ok == 12
        assert row.windows["1h"].errors == {"503": 12}
        assert row.windows["24h"].errors == {"503": 288}
        overall, row = await stats(pool, START + DAY + dt.timedelta(seconds=1))
        assert overall == row.status == "down"
        # A partial response restores the original indicator even though
        # a majority of event requests still fail.
        recovered = START + DAY + INTERVAL
        await cycle(pool, recovered, 1)
        overall, row = await stats(pool, recovered)
        assert overall == expected and row.status == "degraded"
        assert row.failure_since is None and row.last_success_at == recovered
        await cycle(pool, recovered + INTERVAL)
        _, row = await stats(pool, recovered + INTERVAL)
        assert row.failure_since == recovered + INTERVAL
        await cycle(pool, recovered + 2 * INTERVAL, 3)
        _, row = await stats(pool, recovered + 2 * INTERVAL)
        assert row.status == "ok" and row.failure_since is None
    finally:
        health.init(None)


async def test_silence_disabling_and_corrupt_state_are_not_proof_of_failure(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    await cycle(pool, START)
    later = START + 2 * DAY
    overall, row = await stats(pool, later)
    assert overall == row.status == "unknown"
    await cycle(pool, later)
    assert (await stats(pool, later))[1].failure_since == later
    async with Redis(connection_pool=pool) as redis:
        await redis.set(health._YANDEX_SYNC, b"broken")
    assert (await stats(pool, later))[1].status == "unknown"
    await cycle(pool, later)
    monkeypatch.setattr(health, "_now", lambda: later)
    assert (await health.get_summary(pool)).services[-1].failure_since == later
    await mts.save_calendars(pool, YandexCalendars(calendars={}))
    row = (await health.get_summary(pool)).services[-1]
    assert row.status == "unknown" and row.failure_since is None
    assert row.windows["1h"].errors == {"503": 6}
    await yandex_sync.sync_once(pool, later.date())
    assert (await stats(pool, later))[1].status == "unknown"


async def test_disabled_during_a_failed_request_cannot_restart_an_alert(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    monkeypatch.setattr(health, "_now", lambda: START)
    await mts.save_calendars(pool, YandexCalendars(calendars={2026: calendar_url(123)}))

    async def disable_during_request(*args, outcomes):
        await mts.save_calendars(pool, YandexCalendars(calendars={}))
        outcomes.append(health.Outcome("yandex", "timeout"))
        raise TimeoutError

    monkeypatch.setattr(yandex, "fetch_webinars", disable_during_request)
    assert await yandex_sync.sync_once(pool, START.date()) == 0
    overall, row = await stats(pool, START)
    assert overall == row.status == "unknown"
    assert row.failure_since is None and row.windows["1h"].errors == {"timeout": 1}


def widget(monkeypatch, replies):
    """Each entry is a failed bootstrap or the response to get-events."""
    remaining = iter(replies)
    calls = []
    current = None

    def handle(request):
        nonlocal current
        calls.append(request.method)
        if request.method == "GET":
            current = next(remaining)
            if current == "timeout":
                raise httpx.ReadTimeout("secret", request=request)
            if current == "bad-config":
                return httpx.Response(200, text="missing session")
            config = json.dumps({"ckey": "secret", "connectionId": "cid", "locale": "ru"})
            return httpx.Response(200, text=f'<script id="session-config">{config}</script>')
        if isinstance(current, int):
            return httpx.Response(current)
        return httpx.Response(200, json={"models": [{"data": {"events": current}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    return calls


async def test_actual_requests_partial_success_and_http_snapshot(fake_redis_pool, client, monkeypatch):
    pool = fake_redis_pool
    monkeypatch.setattr(health, "_now", lambda: START)
    await mts.save_calendars(pool, YandexCalendars(calendars={
        year: calendar_url(year) for year in (2024, 2025, 2026)
    }))
    calls = widget(monkeypatch, ["timeout", 403, [], "bad-config", 503, {}, [], [], []])
    assert (await client.get("/api/health/services/")).json()["services"][-1]["status"] == "unknown"
    assert await yandex_sync.sync_once(pool, START.date()) == 0
    assert calls == ["GET", "GET", "POST", "GET", "POST"]
    response = await client.get("/api/health/services/")
    row = response.json()["services"][-1]
    assert row["service"] == "yandex" and row["status"] == "degraded"
    assert row["last_success_at"] == "2026-12-04T17:07:42Z" and "failure_since" not in row
    hour = row["windows"]["1h"]
    assert hour["ok"] == 3 and hour["avg_latency_ms"] >= 0
    assert hour["errors"] == {"timeout": 1, "403": 1} and hour["auth"] == 0
    assert not any(token in response.text for token in ("secret", "layer_ids", "http://", "https://", "cid"))
    assert await yandex_sync.sync_once(pool, START.date()) == 0
    _, row = await stats(pool, START)
    assert row.failure_since == START
    assert row.windows["1h"].errors == {"timeout": 1, "403": 1, "format": 2, "503": 1}
    assert await yandex_sync.sync_once(pool, START.date()) == 0
    _, row = await stats(pool, START)
    assert row.status == "ok" and row.failure_since is None
    assert row.windows["1h"].ok + row.windows["1h"].bad == len(calls)


async def test_modeus_errors_do_not_count_as_yandex_failure(fake_redis_pool, monkeypatch):
    pool = fake_redis_pool
    monkeypatch.setattr(health, "_now", lambda: START)
    await mts.save_calendars(pool, YandexCalendars(calendars={2026: calendar_url(123)}))
    event = {
        "isAllDay": False, "layerId": 123, "timezone": "Europe/Moscow",
        "startTs": "2026-12-04T12:00:00", "endTs": "2026-12-04T13:00:00",
        "name": "Вебинар", "description": "https://my.mts-link.ru/j/100/900",
    }
    widget(monkeypatch, [[event]])
    monkeypatch.setattr(yandex, "fetch_lessons", AsyncMock(side_effect=TimeoutError()))
    assert await yandex_sync.sync_once(pool, START.date()) == 0
    _, row = await stats(pool, START)
    assert row.status == "ok" and row.windows["1h"].ok == 2 and row.windows["1h"].bad == 0
