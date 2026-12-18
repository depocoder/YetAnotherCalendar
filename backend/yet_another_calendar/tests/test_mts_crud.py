"""Ф15. Manage webinar links without cross-lesson edits or lost redirect metrics."""
import uuid

import pytest
from httpx import AsyncClient
from redis.asyncio import ConnectionPool, Redis
from redis.asyncio.client import Pipeline

from yet_another_calendar.web.api.auth import utils as auth
from yet_another_calendar.web.api.mts import integration

LINK = "/api/mts/link"
ORIGINAL = {"url": "https://webinar.test/room/1", "course": "Основы программирования"}
UPDATED = {"url": "https://webinar.test/room/2", "course": "РКСП"}


@pytest.fixture
def tutor() -> dict[str, str]:
    return {"Authorization": f"Bearer {auth.create_access_token()}"}


async def create(client: AsyncClient, tutor: dict[str, str]) -> str:
    lesson_id = str(uuid.uuid4())
    response = await client.post(LINK, headers=tutor, json={"lessonId": lesson_id, **ORIGINAL})
    assert response.status_code == 200 and response.json() == {"status": "ok"}
    return lesson_id


async def test_crud_isolated_lessons_and_redirect_history(
    client: AsyncClient, tutor: dict[str, str], fake_redis_pool: ConnectionPool,
) -> None:
    lesson, other = await create(client, tutor), await create(client, tutor)
    path = f"{LINK}/{lesson}"
    redirect = f"/api/mts/{lesson}"
    assert (await client.get(path)).json() == {"lessonId": lesson, **ORIGINAL}
    assert (await client.get(redirect)).headers["location"] == ORIGINAL["url"]

    updated = await client.put(path, headers=tutor, json=UPDATED)
    assert updated.status_code == 200
    assert updated.json() == {"lessonId": lesson, **UPDATED}
    assert (await client.get(path)).json() == updated.json()

    address = {"url": "https://webinar.test/new-room"}
    patched = await client.patch(path, headers=tutor, json=address)
    assert patched.status_code == 200
    assert patched.json() == {**updated.json(), **address}
    assert (await client.get(path)).json() == patched.json()
    assert (await client.get(redirect)).headers["location"] == address["url"]

    deleted = await client.delete(path, headers=tutor)
    assert deleted.status_code == 204 and deleted.content == b""
    assert (await client.get(path)).status_code == 404
    assert (await client.get(redirect)).headers["location"].endswith("/404")
    assert await integration.get_course(fake_redis_pool, uuid.UUID(lesson)) is None
    assert (await client.get(f"{LINK}/{other}")).json() == {"lessonId": other, **ORIGINAL}
    links = await client.post("/api/mts/links", json={"lessonIds": [lesson, other]})
    assert links.json() == {"links": {other: ORIGINAL["url"]}}

    metrics = await client.get("/api/mts/metrics/", headers=tutor)
    for window in ("week", "month"):
        assert metrics.json()[window] == {"redirects": 2, "courses": {ORIGINAL["course"]: 1, UPDATED["course"]: 1}}


async def test_errors_leave_the_same_server_and_link_usable(client: AsyncClient, tutor: dict[str, str]) -> None:
    lesson = await create(client, tutor)
    path = f"{LINK}/{lesson}"
    for payload in (
        {"url": "ftp://invalid.test/room"},
        {"url": UPDATED["url"], "course": "x" * 201},
        {"url": UPDATED["url"], "lessonId": str(uuid.uuid4())},
        {},
    ):
        assert (await client.put(path, headers=tutor, json=payload)).status_code == 422
    assert (await client.patch(path, headers=tutor, json=UPDATED)).status_code == 422
    assert (await client.get(f"{LINK}/bad-uuid")).status_code == 422
    assert (await client.get("/api/health")).status_code == 200
    assert (await client.get(path)).json() == {"lessonId": lesson, **ORIGINAL}
    assert (await client.put(path, headers=tutor, json=UPDATED)).status_code == 200


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
async def test_only_tutor_can_edit_and_missing_links_stay_missing(
    client: AsyncClient, tutor: dict[str, str], method: str,
) -> None:
    lesson = await create(client, tutor)
    path = f"{LINK}/{lesson}"
    student = {"Authorization": f"Bearer {auth.create_calendar_token('student')}"}
    payload = None if method == "DELETE" else {"url": UPDATED["url"]}
    assert (await client.request(method, path, json=payload)).status_code == 403
    assert (await client.request(method, path, json=payload, headers=student)).status_code == 401
    assert (await client.get(path)).json() == {"lessonId": lesson, **ORIGINAL}
    assert (await client.delete(path, headers=tutor)).status_code == 204
    assert (await client.request(method, path, json=payload, headers=tutor)).status_code == 404
    assert (await client.get(path)).status_code == 404


async def test_edits_preserve_expiry_and_put_can_clear_course(
    client: AsyncClient, tutor: dict[str, str], fake_redis_pool: ConnectionPool,
) -> None:
    lesson = await create(client, tutor)
    path = f"{LINK}/{lesson}"
    key, course = integration._key(uuid.UUID(lesson)), integration._course_key(uuid.UUID(lesson))
    async with Redis(connection_pool=fake_redis_pool) as redis:
        await redis.expire(key, 60)
        assert (await client.put(path, headers=tutor, json=UPDATED)).status_code == 200
        assert 0 < await redis.ttl(key) <= 60
        assert 0 < await redis.ttl(course) <= 60
        assert (await client.patch(path, headers=tutor, json={"url": ORIGINAL["url"]})).status_code == 200
        assert 0 < await redis.ttl(key) <= 60
        assert (await redis.get(course)).decode() == UPDATED["course"]
        response = await client.put(path, headers=tutor, json={"url": UPDATED["url"]})
        assert response.json()["course"] is None
        assert await redis.get(course) is None


async def test_openapi_documents_link_methods(client: AsyncClient) -> None:
    paths = (await client.get("/api/openapi.json")).json()["paths"]
    resource = paths[LINK + "/{lesson_id}"]
    assert "200" in paths[LINK]["post"]["responses"]
    for method in ("get", "put", "patch", "delete"):
        responses = resource[method]["responses"]
        assert {"404", "422"} <= responses.keys()
        if method != "get":
            assert resource[method]["security"] and {"401", "403"} <= responses.keys()
    assert "content" not in resource["delete"]["responses"]["204"]


async def test_concurrent_delete_wins_over_pending_update(
    client: AsyncClient, tutor: dict[str, str], fake_redis_pool: ConnectionPool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Interleave a deletion between WATCH and EXEC, while a redirect counter is pending."""
    lesson = uuid.UUID(await create(client, tutor))
    snapshot = await integration.read_link(fake_redis_pool, lesson)
    original_pttl = Pipeline.pttl

    async def delete_after_read(pipe: Pipeline, key: str) -> int:
        remaining = await original_pttl(pipe, key)
        if remaining > 0:
            await integration.delete_link(fake_redis_pool, lesson)
        return remaining

    monkeypatch.setattr(Pipeline, "pttl", delete_after_read)
    path = f"{LINK}/{lesson}"
    assert (await client.put(path, headers=tutor, json=UPDATED)).status_code == 404
    assert (await client.get(path)).status_code == 404
    assert await integration.get_course(fake_redis_pool, lesson) is None
    await integration.count_redirect(fake_redis_pool, snapshot)
    assert (await integration.count_redirects(fake_redis_pool)).week.courses == {ORIGINAL["course"]: 1}
