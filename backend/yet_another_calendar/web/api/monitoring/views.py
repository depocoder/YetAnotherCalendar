from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket
from redis.asyncio import ConnectionPool

from .. import upstream_health
from ...lifespan import get_redis_pool
from .stream import HealthStream

router = APIRouter()


@router.get("/health")
def health_check() -> None:
    """
    Checks the health of a project.

    It returns 200 if the project is healthy.
    """


@router.get("/health/services/")
async def services_health(
        redis_pool: Annotated[ConnectionPool, Depends(get_redis_pool)],
) -> upstream_health.ServicesHealth:
    """
    Health of the upstream services (Netology, Modeus, LMS).

    Aggregated from the calls made while building calendars: successful
    and failed calls per service for the last 15 minutes, hour and day.
    Anonymous by construction - only counters are ever stored.
    """
    return await upstream_health.get_summary(redis_pool)


@router.websocket("/health/services/ws")
async def services_health_ws(
        websocket: WebSocket,
        redis_pool: Annotated[ConnectionPool, Depends(get_redis_pool)],
) -> None:
    """Send the public HTTP snapshot on connection and on subsequent changes."""
    state = websocket.app.state
    if not hasattr(state, "health_stream"):
        state.health_stream = HealthStream(redis_pool)
    await state.health_stream.serve(websocket)
