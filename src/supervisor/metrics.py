"""
metrics.py — counters, gauges, uptime per agent + global.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class AgentMetrics:
    agent_id: str
    started_at: float = field(default_factory=time.time)
    msgs_in: int = 0
    msgs_out: int = 0
    tool_calls: int = 0
    errors: int = 0
    last_activity: float = field(default_factory=time.time)
    current_task: str = ""

    def touch(self) -> None:
        self.last_activity = time.time()

    def to_dict(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "uptime_s": round(time.time() - self.started_at, 1),
            "msgs_in": self.msgs_in,
            "msgs_out": self.msgs_out,
            "tool_calls": self.tool_calls,
            "errors": self.errors,
            "last_activity": self.last_activity,
            "current_task": self.current_task,
        }


class MetricsRegistry:
    def __init__(self):
        self._metrics: Dict[str, AgentMetrics] = {}
        self._global_start: float = time.time()

    def get_or_create(self, agent_id: str) -> AgentMetrics:
        if agent_id not in self._metrics:
            self._metrics[agent_id] = AgentMetrics(agent_id=agent_id)
        return self._metrics[agent_id]

    def reset(self, agent_id: str) -> None:
        self._metrics[agent_id] = AgentMetrics(agent_id=agent_id)

    def remove(self, agent_id: str) -> None:
        self._metrics.pop(agent_id, None)

    def snapshot(self) -> Dict[str, dict]:
        return {aid: m.to_dict() for aid, m in self._metrics.items()}

    def global_uptime(self) -> float:
        return round(time.time() - self._global_start, 1)

    def system_snapshot(self) -> dict:
        snap = {"uptime_s": self.global_uptime()}
        try:
            import psutil
            snap["cpu_pct"] = psutil.cpu_percent(interval=None)
            snap["ram_pct"] = psutil.virtual_memory().percent
        except ImportError:
            snap["cpu_pct"] = None
            snap["ram_pct"] = None
        return snap


_registry: Optional[MetricsRegistry] = None


def get_metrics_registry() -> MetricsRegistry:
    global _registry
    if _registry is None:
        _registry = MetricsRegistry()
    return _registry
