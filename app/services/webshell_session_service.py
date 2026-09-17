from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from fastapi import WebSocket

from app.services import task_event_bus_service


logger = logging.getLogger(__name__)
USER_SESSION_REVOKED_EVENT = "user_session_revoked"


@dataclass(slots=True)
class WebshellConnection:
    connection_id: str
    user_id: int
    websocket: WebSocket
    revoked: asyncio.Event


class WebshellConnectionManager:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._connections: dict[str, WebshellConnection] = {}
        self._user_connections: dict[int, set[str]] = {}
        self._event_bus_stop = asyncio.Event()
        self._event_bus_task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        if not task_event_bus_service.event_bus_enabled():
            return
        async with self._lock:
            if self._event_bus_task is not None and not self._event_bus_task.done():
                return
            self._event_bus_stop = asyncio.Event()
            self._event_bus_task = asyncio.create_task(
                task_event_bus_service.pump_task_events(
                    self.handle_event_bus_payload,
                    stop_event=self._event_bus_stop,
                ),
                name="webshell-session-event-bus",
            )

    async def register(self, user_id: int, websocket: WebSocket) -> WebshellConnection:
        connection = WebshellConnection(
            connection_id=uuid4().hex,
            user_id=int(user_id),
            websocket=websocket,
            revoked=asyncio.Event(),
        )
        async with self._lock:
            self._connections[connection.connection_id] = connection
            self._user_connections.setdefault(connection.user_id, set()).add(connection.connection_id)
        return connection

    async def unregister(self, connection_id: str) -> None:
        async with self._lock:
            connection = self._connections.pop(connection_id, None)
            if connection is None:
                return
            connection_ids = self._user_connections.get(connection.user_id)
            if connection_ids is not None:
                connection_ids.discard(connection_id)
                if not connection_ids:
                    self._user_connections.pop(connection.user_id, None)

    async def revoke_user(self, user_id: int) -> None:
        async with self._lock:
            connection_ids = set(self._user_connections.get(int(user_id), set()))
            connections = [self._connections[item] for item in connection_ids if item in self._connections]

        for connection in connections:
            connection.revoked.set()
            with contextlib.suppress(Exception):
                await connection.websocket.close(code=4403)

    def revoke_user_sync(self, user_id: int) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is loop:
            logger.warning("Skip synchronous WebShell revocation from the event loop thread")
            return
        future = asyncio.run_coroutine_threadsafe(self.revoke_user(user_id), loop)
        try:
            future.result(timeout=2.0)
        except Exception:
            future.cancel()
            logger.warning("Local WebShell revocation did not complete", exc_info=True)

    async def handle_event_bus_payload(self, payload: dict[str, Any]) -> None:
        if str(payload.get("type") or "").strip() != USER_SESSION_REVOKED_EVENT:
            return
        try:
            user_id = int(payload.get("user_id") or 0)
        except (TypeError, ValueError):
            return
        if user_id > 0:
            await self.revoke_user(user_id)

    async def shutdown(self) -> None:
        event_bus_task = self._event_bus_task
        self._event_bus_task = None
        self._event_bus_stop.set()
        if event_bus_task is not None:
            event_bus_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await event_bus_task

        async with self._lock:
            connections = list(self._connections.values())
            self._connections.clear()
            self._user_connections.clear()
        for connection in connections:
            connection.revoked.set()
            with contextlib.suppress(Exception):
                await connection.websocket.close(code=1001)
        self._loop = None


def publish_user_revocation(user_id: int) -> bool:
    """Publish a user session revocation event without exposing session data."""
    published = task_event_bus_service.publish_task_events(
        [
            {
                "type": USER_SESSION_REVOKED_EVENT,
                "user_id": int(user_id),
            }
        ]
    )
    return published > 0


webshell_connection_manager = WebshellConnectionManager()


def revoke_user_sessions(user_id: int) -> None:
    """Close local WebShell sessions and notify other Web instances."""
    webshell_connection_manager.revoke_user_sync(int(user_id))
    publish_user_revocation(int(user_id))
