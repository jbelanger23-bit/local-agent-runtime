"""
memory.py — per-agent, per-chat memory stored in ./data/memory/.
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from src.config import MEMORY_DIR


class Memory:
    """
    Sliding window memory for one (agent, chat) pair.
    Persisted to MEMORY_DIR/{agent_id}_{chat_id}.json.
    """

    def __init__(self, agent_id: str, chat_id: str = "default",
                 max_turns: int = 20):
        self.agent_id = agent_id
        self.chat_id = chat_id
        self.max_turns = max_turns
        self._path = MEMORY_DIR / f"{agent_id}_{chat_id}.json"
        self._messages: List[Dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._messages = data.get("messages", [])[-self.max_turns * 2:]
            except Exception:
                self._messages = []

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps({"messages": self._messages}, indent=2),
            encoding="utf-8",
        )

    def add(self, role: str, content: str) -> None:
        self._messages.append({"role": role, "content": content})
        # trim to max_turns (each turn = user + assistant)
        if len(self._messages) > self.max_turns * 2:
            self._messages = self._messages[-self.max_turns * 2:]
        self._save()

    def get_messages(self) -> List[Dict[str, Any]]:
        return list(self._messages)

    def clear(self) -> None:
        self._messages = []
        if self._path.exists():
            self._path.unlink()

    def recent(self, n: int = 10) -> List[Dict[str, str]]:
        """Return last n messages with content truncated/redacted for UI."""
        from src.config import redact
        msgs = self._messages[-n:]
        return [
            {
                "role": m["role"],
                "content": redact(str(m.get("content", ""))[:200]),
            }
            for m in msgs
        ]

    @staticmethod
    def clear_all_for_agent(agent_id: str) -> int:
        count = 0
        for p in MEMORY_DIR.glob(f"{agent_id}_*.json"):
            p.unlink()
            count += 1
        return count


class MemoryRegistry:
    """Cache of Memory objects so we don't reload JSON on every message."""

    def __init__(self):
        self._cache: Dict[str, Memory] = {}

    def get(self, agent_id: str, chat_id: str = "default",
            max_turns: int = 20) -> Memory:
        key = f"{agent_id}::{chat_id}"
        if key not in self._cache:
            self._cache[key] = Memory(agent_id, chat_id, max_turns)
        return self._cache[key]

    def clear(self, agent_id: str, chat_id: str = "default") -> None:
        key = f"{agent_id}::{chat_id}"
        mem = self._cache.pop(key, None)
        if mem:
            mem.clear()
        else:
            Memory(agent_id, chat_id).clear()

    def clear_all(self, agent_id: str) -> int:
        keys = [k for k in self._cache if k.startswith(f"{agent_id}::")]
        for k in keys:
            self._cache.pop(k).clear()
        return Memory.clear_all_for_agent(agent_id)
