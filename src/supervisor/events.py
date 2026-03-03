"""
events.py — EventBus: publish/subscribe with ring buffer and SSE fanout.
"""
from __future__ import annotations
import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Callable, Coroutine, Deque, Dict, List, Optional, Set
from src.config import redact


class EventType(str, Enum):
    AGENT_STATE   = "agent_state"
    AGENT_LOG     = "agent_log"
    TOOL_CALL     = "tool_call"
    MESSAGE_IN    = "message_in"
    MESSAGE_OUT   = "message_out"
    SYSTEM        = "system"
    TELEGRAM      = "telegram"
    ERROR         = "error"


@dataclass
class Event:
    type: EventType
    agent_id: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_sse(self) -> str:
        payload = {
            "type": self.type,
            "agent_id": self.agent_id,
            "ts": self.ts,
            **self.data,
        }
        # redact before sending to UI
        text = redact(json.dumps(payload))
        return f"data: {text}\n\n"

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "agent_id": self.agent_id,
            "ts": self.ts,
            **self.data,
        }


class EventBus:
    def __init__(self, buffer_size: int = 2000):
        self._buffer: Deque[Event] = deque(maxlen=buffer_size)
        self._subscribers: Set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()

    async def publish(self, event: Event) -> None:
        self._buffer.append(event)
        dead: List[asyncio.Queue] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        async with self._lock:
            for q in dead:
                self._subscribers.discard(q)

    def publish_sync(self, event: Event) -> None:
        """Thread/sync-safe: schedules a publish on the running loop."""
        self._buffer.append(event)
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def subscribe(self, maxsize: int = 200) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def recent(self, n: int = 100) -> List[dict]:
        events = list(self._buffer)[-n:]
        return [e.to_dict() for e in events]

    def log(self, msg: str, agent_id: Optional[str] = None,
            level: str = "info") -> None:
        """Convenience: publish an agent_log event (fire-and-forget)."""
        event = Event(
            type=EventType.AGENT_LOG,
            agent_id=agent_id,
            data={"message": redact(msg), "level": level},
        )
        self._buffer.append(event)
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass


# ── module-level singleton ────────────────────────────────────────────────────
_bus: Optional[EventBus] = None


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        from src.config import get_settings
        _bus = EventBus(buffer_size=get_settings().event_buffer_size)
    return _bus
