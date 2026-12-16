"""HTTP and WebSocket health endpoints use the same anonymous snapshot."""
import asyncio
import datetime
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import patch

from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import ConnectionPool, Redis
from redis.exceptions import RedisError
from starlette.types import Message

from yet_another_calendar.web.api import upstream_health
from yet_another_calendar.web.api.monitoring import stream
from yet_another_calendar.web.lifespan import get_redis_pool


@asynccontextmanager
async def connected(app: FastAPI) -> AsyncIterator[asyncio.Queue[Message]]:
    """Run the actual ASGI route on the same event loop as the fake Redis."""
    incoming: asyncio.Queue[Message] = asyncio.Queue()
    outgoing: asyncio.Queue[Message] = asyncio.Queue()
    scope = {
        "type": "websocket", "scheme": "ws", "path": "/api/health/services/ws",
        "headers": [], "query_string": b"", "subprotocols": [],
    }
    incoming.put_nowait({"type": "websocket.connect"})
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        group.create_task(app(scope, incoming.get, outgoing.put))
        assert (await outgoing.get())["type"] == "websocket.accept"
        try:
            yield outgoing
        finally:
            incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})


async def test_anonymous_socket_matches_http_and_updates(
        fastapi_app: FastAPI, client: AsyncClient, fake_redis_pool: ConnectionPool, monkeypatch,
) -> None:
    # Exercise HTTPConnection injection rather than the test dependency override.
    fastapi_app.dependency_overrides.pop(get_redis_pool)
    fastapi_app.state.redis_pool = fake_redis_pool
    monkeypatch.setattr(stream, "POLL_SECONDS", 0.01)
    upstream_health.init(fake_redis_pool)
    try:
        await upstream_health.record([upstream_health.Outcome("modeus", "ok", 125)])
        async with connected(fastapi_app) as frames:
            first = json.loads((await frames.get())["text"])
            assert first == (await client.get("/api/health/services/")).json()
            assert set(first) == {"status", "generated_at", "services"}
            assert first["status"] == "ok"

            # Simulate cache expiry. No HTTP request triggers this update.
            await upstream_health.record([upstream_health.Outcome("lms", "http:503")])
            async with Redis(connection_pool=fake_redis_pool) as redis:
                await redis.delete("health:summary")
            changed = json.loads((await frames.get())["text"])
            assert changed["status"] == "degraded"
            assert changed == (await client.get("/api/health/services/")).json()
    finally:
        upstream_health.init(None)


async def test_two_readers_share_polls_and_ignore_timestamp_only_changes(
        fastapi_app: FastAPI, fake_redis_pool: ConnectionPool, monkeypatch,
) -> None:
    first = await upstream_health.get_summary(fake_redis_pool)
    newer = first.model_copy(update={"generated_at": first.generated_at + datetime.timedelta(seconds=30)})
    changed = newer.model_copy(deep=True)
    changed.services[0].windows["1h"].auth += 1  # Overall status didn't change.
    snapshots = asyncio.Queue()
    snapshots.put_nowait(first)
    monkeypatch.setattr(stream, "POLL_SECONDS", 0)

    async def poll(_pool: ConnectionPool) -> upstream_health.ServicesHealth:
        return await snapshots.get()

    with patch.object(upstream_health, "get_summary", side_effect=poll):
        async with connected(fastapi_app) as left:
            assert (await left.get())["text"] == first.model_dump_json()
            feed = fastapi_app.state.health_stream
            poller = feed._poller
            async with connected(fastapi_app) as right:
                assert (await right.get())["text"] == first.model_dump_json()
                assert feed._poller is poller
                snapshots.put_nowait(newer)
                snapshots.put_nowait(changed)
                assert (await left.get())["text"] == changed.model_dump_json()
                assert (await right.get())["text"] == changed.model_dump_json()
            assert not poller.done()
            snapshots.put_nowait(first)
            assert (await left.get())["text"] == first.model_dump_json()
        assert poller.done()
        assert not feed._readers


async def test_redis_failure_closes_without_exposing_details_and_allows_reconnect(fastapi_app: FastAPI) -> None:
    with patch.object(upstream_health, "get_summary", side_effect=RedisError("private diagnostic")):
        async with connected(fastapi_app) as frames:
            frame = await frames.get()
            assert frame["type"] == "websocket.close"
            assert frame["code"] == 1013
            assert not frame.get("reason")
    async with connected(fastapi_app) as frames:
        assert json.loads((await frames.get())["text"])["status"] == "unknown"


async def test_slow_reader_keeps_only_the_latest_snapshot(fake_redis_pool: ConnectionPool) -> None:
    feed = stream.HealthStream(fake_redis_pool)
    async with feed.subscribe() as slow, feed.subscribe() as fast:
        feed._publish("first")
        assert fast.get_nowait() == "first"
        feed._publish("second")
        assert fast.get_nowait() == slow.get_nowait() == "second"
        assert slow.empty()
