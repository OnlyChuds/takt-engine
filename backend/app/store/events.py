"""Lightweight in-process async EventBus for real-time SSE streaming."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from typing import Any, AsyncGenerator


class EventBus:
    """Thread-safe / asyncio-safe pub-sub event bus with recent history buffer."""

    def __init__(self, maxlen: int = 100) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._seq = 0

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self._seq += 1
        evt = {
            "id": self._seq,
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "payload": payload or {},
        }
        self._history.append(evt)
        for q in list(self._subscribers):
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                pass
        return evt

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        return list(self._history)[-limit:]

    async def subscribe(self) -> AsyncGenerator[dict[str, Any], None]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        try:
            while True:
                evt = await queue.get()
                yield evt
        finally:
            self._subscribers.discard(queue)


event_bus = EventBus()
