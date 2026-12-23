import asyncio
from typing import Any
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from loguru import logger
from fastapi import FastAPI
from fastapi_cache import FastAPICache
from fastapi_cache.backends.redis import RedisBackend
from redis.asyncio import Redis, ConnectionPool
from starlette.requests import HTTPConnection
import rollbar
from rollbar.contrib.fastapi import ReporterMiddleware as RollbarMiddleware

from yet_another_calendar.log import mask_secrets
from yet_another_calendar.settings import settings
from yet_another_calendar.web.api import upstream_health


def init_redis(app: FastAPI) -> None:  # pragma: no cover
    """
    Creates connection pool for redis.

    :param app: current fastapi application.
    """
    app.state.redis_pool = ConnectionPool.from_url(
        str(settings.redis_url),
    )


async def shutdown_redis(app: FastAPI) -> None:  # pragma: no cover
    """
    Closes redis connection pool.

    :param app: current FastAPI app.
    """
    await app.state.redis_pool.disconnect()


@asynccontextmanager
async def lifespan_setup(
        app: FastAPI,
) -> AsyncGenerator[None, None]:  # pragma: no cover
    """
    Actions to run on application startup.

    This function uses fastAPI app to store data
    in the state, such as db_engine.

    :param app: the fastAPI application.
    :return: function that actually performs actions.
    """
    # Route modules import get_redis_pool from here, so load the worker after app assembly.
    from yet_another_calendar.web import yandex_sync  # noqa: PLC0415

    init_redis(app)
    upstream_health.init(app.state.redis_pool)
    redis = await Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        encoding='utf-8',
    )
    FastAPICache.init(RedisBackend(redis), prefix=settings.redis_prefix)

    sync_task = asyncio.create_task(yandex_sync.run(app.state.redis_pool), name="yandex-calendar-sync")
    try:
        yield
    finally:
        sync_task.cancel()
        await asyncio.gather(sync_task, return_exceptions=True)
        await redis.aclose()
        await shutdown_redis(app)


async def get_redis_pool(
        request: HTTPConnection,
) -> ConnectionPool:  # pragma: no cover
    """
    Returns connection pool.

    You can use it like this:

    >>> from redis.asyncio import ConnectionPool, Redis
    >>>
    >>> async def handler(redis_pool: ConnectionPool = Depends(get_redis_pool)):
    >>>     async with Redis(connection_pool=redis_pool) as redis:
    >>>         await redis.get('key')

    I use pools, so you don't acquire connection till the end of the handler.

    :param request: current HTTP request or WebSocket.
    :returns:  redis connection pool.
    """
    return request.app.state.redis_pool

def init_rollbar(app: FastAPI) -> None:  # pragma: no cover
    """
    Initializes rollbar.

    :param app: current fastapi application.
    """
    rollbar.init(
        settings.rollbar_token,
        environment=settings.rollbar_environment,
        handler='async',
        # Security: Scrub sensitive data from exceptions
        scrub_fields=[
            'password', 'secret', 'token', 'auth', 'authentication',
            'authorization', 'key', 'api_key', 'access_token', 'refresh_token',
            'csrf_token', 'session', 'cookie', 'pin', 'ssn', 'social_security',
            'credit_card', 'card_number', 'cvv', 'cvc', 'account_number',
            # Netology specific fields
            'rails_session', '_netology-on-rails_session', 'username',
            # LMS specific fields
            'lxp_token', 'lxp_id', 'lxp-token', 'lxp-id',
            # Modeus specific fields
            'modeus_jwt_token', 'donor_token', 'modeus-jwt-token', 'donor-token',
            'modeus_person_id', 'modeus-person-id',
            # JWT tokens and user identifiers
            'jwt', 'jwt_token', 'bearer_token', 'bearer',
            'person_id', 'user_id', 'client_id', 'client_secret',
        ],
        locals={
            'enabled': False,  # Don't capture local variables
        },
        )
    # scrub_fields covers headers/params, but subscription secrets live in the
    # URL path - mask them in every reported URL too.
    rollbar.events.add_payload_handler(_mask_payload_urls)
    app.add_middleware(RollbarMiddleware)
    logger.info(f"Rollbar initialized with environment: {settings.rollbar_environment}")


def _mask_payload_urls(payload: dict[str, Any], **_kwargs: object) -> dict[str, Any]:  # pragma: no cover
    """Mask client-held secrets in URLs reported to Rollbar."""
    request_data = payload.get('data', {}).get('request')
    if isinstance(request_data, dict) and isinstance(request_data.get('url'), str):
        request_data['url'] = mask_secrets(request_data['url'])
    return payload
