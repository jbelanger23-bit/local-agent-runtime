"""
manager.py — AgentManager: registry, lifecycle, routing.
"""
from __future__ import annotations
import asyncio
import time
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from src.supervisor.events import Event, EventBus, EventType, get_bus
from src.supervisor.queue import AgentQueue, QueueRegistry, get_queue_registry, Task
from src.supervisor.metrics import AgentMetrics, MetricsRegistry, get_metrics_registry
from src.config import get_settings, redact

if TYPE_CHECKING:
    from src.agent.core import Agent


class AgentState(str, Enum):
    STOPPED  = "stopped"
    STARTING = "starting"
    RUNNING  = "running"
    STOPPING = "stopping"
    ERROR    = "error"


@dataclass
class AgentConfig:
    id: str
    name: str
    role: str = "assistant"
    system_prompt: str = ""
    tools_enabled: List[str] = field(default_factory=list)
    tools_disabled: List[str] = field(default_factory=list)
    max_turns: int = 20
    model: Optional[str] = None     # override global model


@dataclass
class AgentRecord:
    config: AgentConfig
    state: AgentState = AgentState.STOPPED
    task: Optional[asyncio.Task] = None
    agent: Optional[Any] = None     # Agent instance
    error_msg: str = ""
    started_at: Optional[float] = None


class AgentManager:
    def __init__(self):
        self._records: Dict[str, AgentRecord] = {}
        self._bus: EventBus = get_bus()
        self._queues: QueueRegistry = get_queue_registry()
        self._metrics: MetricsRegistry = get_metrics_registry()

    # ── Registration ──────────────────────────────────────────────────────────

    def register(self, cfg: AgentConfig) -> AgentRecord:
        if cfg.id in self._records:
            raise ValueError(f"Agent {cfg.id!r} already registered")
        rec = AgentRecord(config=cfg)
        self._records[cfg.id] = rec
        self._queues.get_or_create(cfg.id)
        self._metrics.get_or_create(cfg.id)
        self._bus.log(f"Agent {cfg.name!r} registered", agent_id=cfg.id)
        return rec

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def start_agent(self, agent_id: str) -> None:
        rec = self._get(agent_id)
        if rec.state in (AgentState.RUNNING, AgentState.STARTING):
            return
        await self._set_state(agent_id, AgentState.STARTING)
        try:
            from src.agent.core import Agent
            q = self._queues.get_or_create(agent_id)
            m = self._metrics.get_or_create(agent_id)
            agent = Agent(
                config=rec.config,
                queue=q,
                bus=self._bus,
                metrics=m,
            )
            rec.agent = agent
            rec.started_at = time.time()
            self._metrics.reset(agent_id)
            t = asyncio.create_task(
                agent.run(), name=f"agent-{agent_id}"
            )
            t.add_done_callback(lambda fut: self._on_agent_done(agent_id, fut))
            rec.task = t
            await self._set_state(agent_id, AgentState.RUNNING)
        except Exception as e:
            rec.error_msg = str(e)
            await self._set_state(agent_id, AgentState.ERROR)
            raise

    async def stop_agent(self, agent_id: str) -> None:
        rec = self._get(agent_id)
        if rec.state == AgentState.STOPPED:
            return
        await self._set_state(agent_id, AgentState.STOPPING)
        if rec.agent:
            rec.agent.request_stop()
        if rec.task and not rec.task.done():
            rec.task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(rec.task), timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        rec.task = None
        rec.agent = None
        await self._set_state(agent_id, AgentState.STOPPED)

    async def restart_agent(self, agent_id: str) -> None:
        await self.stop_agent(agent_id)
        await asyncio.sleep(0.2)
        await self.start_agent(agent_id)

    async def start_all(self) -> None:
        for aid in list(self._records):
            try:
                await self.start_agent(aid)
            except Exception:
                pass

    async def stop_all(self) -> None:
        for aid in list(self._records):
            await self.stop_agent(aid)

    async def restart_all(self) -> None:
        await self.stop_all()
        await self.start_all()

    # ── Queries ───────────────────────────────────────────────────────────────

    def list_agents(self) -> List[dict]:
        result = []
        for aid, rec in self._records.items():
            m = self._metrics.get_or_create(aid)
            q = self._queues.get_or_create(aid)
            result.append({
                "id": aid,
                "name": rec.config.name,
                "role": rec.config.role,
                "state": rec.state,
                "error": rec.error_msg,
                "queue_depth": q.qsize(),
                **m.to_dict(),
            })
        return result

    def get_agent_snapshot(self, agent_id: str) -> dict:
        rec = self._get(agent_id)
        m = self._metrics.get_or_create(agent_id)
        q = self._queues.get_or_create(agent_id)
        snap = {
            "id": agent_id,
            "name": rec.config.name,
            "role": rec.config.role,
            "state": rec.state,
            "error": rec.error_msg,
            "queue_depth": q.qsize(),
            "tools_enabled": rec.config.tools_enabled,
            "tools_disabled": rec.config.tools_disabled,
            **m.to_dict(),
        }
        if rec.agent:
            snap["log_tail"] = rec.agent.log_tail(50)
            snap["recent_tool_calls"] = rec.agent.recent_tool_calls(20)
            snap["recent_messages"] = rec.agent.recent_messages(10)
        else:
            snap["log_tail"] = []
            snap["recent_tool_calls"] = []
            snap["recent_messages"] = []
        return snap

    def get_record(self, agent_id: str) -> AgentRecord:
        return self._get(agent_id)

    # ── Tool toggles ──────────────────────────────────────────────────────────

    def enable_tool(self, agent_id: str, tool_name: str) -> None:
        rec = self._get(agent_id)
        if tool_name in rec.config.tools_disabled:
            rec.config.tools_disabled.remove(tool_name)
        if tool_name not in rec.config.tools_enabled:
            rec.config.tools_enabled.append(tool_name)
        if rec.agent:
            rec.agent.tools.enable(tool_name)

    def disable_tool(self, agent_id: str, tool_name: str) -> None:
        rec = self._get(agent_id)
        if tool_name in rec.config.tools_enabled:
            rec.config.tools_enabled.remove(tool_name)
        if tool_name not in rec.config.tools_disabled:
            rec.config.tools_disabled.append(tool_name)
        if rec.agent:
            rec.agent.tools.disable(tool_name)

    # ── Routing ───────────────────────────────────────────────────────────────

    async def route_message(self, text: str, chat_id: int,
                             user_id: int, bound_agent: Optional[str] = None) -> str:
        """Route a Telegram message to the appropriate agent."""
        target_id = bound_agent
        if not target_id:
            # Simple routing rules
            t = text.lower()
            if t.startswith("research:"):
                target_id = "research"
            elif t.startswith("trade:"):
                target_id = "trader"
            else:
                target_id = "trader"   # default

        if target_id not in self._records:
            target_id = next(iter(self._records), None)

        if not target_id:
            return "No agents available."

        rec = self._records[target_id]
        if rec.state != AgentState.RUNNING:
            return f"Agent '{rec.config.name}' is not running (state={rec.state})."

        q = self._queues.get_or_create(target_id)
        task = Task(
            label=f"tg:{chat_id}:{text[:40]}",
            payload={"text": text, "chat_id": chat_id, "user_id": user_id},
            source="telegram",
        )
        await q.put(task)

        # Wait for reply with timeout
        if rec.agent:
            return await rec.agent.wait_for_reply(task.id, timeout=60.0)
        return "Agent busy, task queued."

    # ── Internal ──────────────────────────────────────────────────────────────

    def _get(self, agent_id: str) -> AgentRecord:
        if agent_id not in self._records:
            raise KeyError(f"Unknown agent: {agent_id!r}")
        return self._records[agent_id]

    async def _set_state(self, agent_id: str, state: AgentState) -> None:
        rec = self._records[agent_id]
        old = rec.state
        rec.state = state
        await self._bus.publish(Event(
            type=EventType.AGENT_STATE,
            agent_id=agent_id,
            data={
                "old_state": old,
                "new_state": state,
                "name": rec.config.name,
            },
        ))

    def _on_agent_done(self, agent_id: str, fut: asyncio.Future) -> None:
        rec = self._records.get(agent_id)
        if not rec:
            return
        if fut.cancelled():
            return
        exc = fut.exception()
        if exc:
            rec.error_msg = str(exc)
            rec.state = AgentState.ERROR
            self._bus.log(
                f"Agent {rec.config.name!r} crashed: {exc}",
                agent_id=agent_id, level="error"
            )


# ── singleton ──────────────────────────────────────────────────────────────────
_manager: Optional[AgentManager] = None


def get_manager() -> AgentManager:
    global _manager
    if _manager is None:
        _manager = AgentManager()
    return _manager
