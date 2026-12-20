"""One Redis reader per application, only while health subscribers exist."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import WebSocket, WebSocketDisconnect
from loguru import logger
from redis.asyncio import ConnectionPool
from redis.exceptions import RedisError

from .. import upstream_health

POLL_SECONDS = 2
READ_TIMEOUT_SECONDS = 5


class HealthStream:
    """Broadcast full snapshots. Slow readers only need the latest state."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool
        self._readers: set[asyncio.Queue[str | None]] = set()
        self._poller: asyncio.Task[None] | None = None
        self._latest: str | None = None

    def _publish(self, payload: str | None) -> None:
        for queue in self._readers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(payload)

    async def _poll(self) -> None:
        previous: upstream_health.ServicesHealth | None = None
        while True:
            try:
                async with asyncio.timeout(READ_TIMEOUT_SECONDS):
                    summary = await upstream_health.get_summary(self._pool)
            except (RedisError, OSError):
                logger.warning("Health data unavailable. Closing health subscriptions.")
                self._latest = None
                self._publish(None)
                return

            # Keep the timestamp current for new subscribers, but don't send
            # existing subscribers a frame just because the HTTP cache expired.
            self._latest = summary.model_dump_json()
            if previous is None or summary.status != previous.status or summary.services != previous.services:
                self._publish(self._latest)
            previous = summary
            await asyncio.sleep(POLL_SECONDS)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[str | None]]:
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
        self._readers.add(queue)
        if self._latest is not None:
            queue.put_nowait(self._latest)
        if self._poller is None or self._poller.done():
            self._poller = asyncio.create_task(self._poll())
        try:
            yield queue
        finally:
            self._readers.remove(queue)
            if not self._readers:
                task, self._poller = self._poller, None
                self._latest = None
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def serve(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self.subscribe() as queue, asyncio.TaskGroup() as group:
            # A quiet feed may send nothing for hours. Don't wait for the next
            # change to notice that the browser has already gone away.
            reader = group.create_task(_wait_for_disconnect(websocket))
            sender = group.create_task(_send_updates(websocket, queue))
            _, pending = await asyncio.wait((reader, sender), return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass  # No subscription parameters or client data are needed.


async def _send_updates(websocket: WebSocket, queue: asyncio.Queue[str | None]) -> None:
    try:
        while (payload := await queue.get()) is not None:
            await websocket.send_text(payload)
        await websocket.close(code=1013)  # Temporary unavailability: retry later.
    except (WebSocketDisconnect, OSError):
        pass  # The peer disconnected during a send.
