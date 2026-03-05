"""
test_memory.py — per-agent memory store.
"""
from __future__ import annotations
import pytest


@pytest.fixture
def tmp_memory(tmp_path, monkeypatch):
    """Redirect memory storage to tmp_path."""
    import src.agent.memory as mem_mod
    monkeypatch.setattr(mem_mod, "MEMORY_DIR", tmp_path)
    # Also patch config
    import src.config as cfg_mod
    monkeypatch.setattr(cfg_mod, "MEMORY_DIR", tmp_path)
    return tmp_path


def test_add_and_retrieve(tmp_memory):
    from src.agent.memory import Memory
    mem = Memory("agent1", "chat1", max_turns=5)
    mem.add("user", "hello")
    mem.add("assistant", "world")
    msgs = mem.get_messages()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["content"] == "world"


def test_persistence(tmp_memory):
    from src.agent.memory import Memory
    mem = Memory("agent1", "chat2", max_turns=5)
    mem.add("user", "persisted")
    # Load fresh
    mem2 = Memory("agent1", "chat2", max_turns=5)
    assert mem2.get_messages()[0]["content"] == "persisted"


def test_max_turns_trimming(tmp_memory):
    from src.agent.memory import Memory
    mem = Memory("agent1", "chat3", max_turns=3)
    for i in range(20):
        mem.add("user", f"msg{i}")
    msgs = mem.get_messages()
    # max_turns=3 → max 6 messages (3 turns × 2)
    assert len(msgs) <= 6


def test_clear(tmp_memory):
    from src.agent.memory import Memory
    mem = Memory("agent1", "chat4", max_turns=5)
    mem.add("user", "test")
    mem.clear()
    assert mem.get_messages() == []
    assert not (tmp_memory / "agent1_chat4.json").exists()


def test_recent_redacts(tmp_memory, monkeypatch):
    """recent() returns truncated, redacted content."""
    import src.config as cfg_mod
    monkeypatch.setattr(cfg_mod, "_settings", None)
    from src.agent.memory import Memory
    mem = Memory("agent2", "chat1", max_turns=5)
    mem.add("user", "my key is sk-ant-secret123456789012345678")
    recent = mem.recent(1)
    # Should be redacted or at least truncated
    assert "sk-ant-" not in recent[0]["content"] or "REDACTED" in recent[0]["content"]


def test_registry_get_or_create(tmp_memory):
    from src.agent.memory import MemoryRegistry
    reg = MemoryRegistry()
    m1 = reg.get("ag", "c1")
    m2 = reg.get("ag", "c1")
    assert m1 is m2   # same object from cache
