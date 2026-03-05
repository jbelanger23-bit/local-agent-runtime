"""
queue.py — per-agent task queue + global queue.
"""
from __future__ import annotations
import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
import uuid


@dataclass
class Task:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    label: str = ""
    payload: Dict[str, Any] = field(default_factory=dict)
    source: str = "internal"          # "telegram" | "dashboard" | "internal"
    created_at: float = field(default_factory=time.time)
    priority: int = 0                 # higher = more urgent (not used yet)


class AgentQueue:
    def __init__(self, maxsize: int = 100):
        self._q: asyncio.Queue[Task] = asyncio.Queue(maxsize=maxsize)

    async def put(self, task: Task) -> None:
        await self._q.put(task)

    def put_nowait(self, task: Task) -> None:
        self._q.put_nowait(task)

    async def get(self) -> Task:
        return await self._q.get()

    def task_done(self) -> None:
        self._q.task_done()

    def qsize(self) -> int:
        return self._q.qsize()

    def empty(self) -> bool:
        return self._q.empty()


class QueueRegistry:
    def __init__(self):
        self._queues: Dict[str, AgentQueue] = {}

    def get_or_create(self, agent_id: str) -> AgentQueue:
        if agent_id not in self._queues:
            self._queues[agent_id] = AgentQueue()
        return self._queues[agent_id]

    def remove(self, agent_id: str) -> None:
        self._queues.pop(agent_id, None)

    def snapshot(self) -> Dict[str, int]:
        return {aid: q.qsize() for aid, q in self._queues.items()}


_registry: Optional[QueueRegistry] = None


def get_queue_registry() -> QueueRegistry:
    global _registry
    if _registry is None:
        _registry = QueueRegistry()
    return _registry
