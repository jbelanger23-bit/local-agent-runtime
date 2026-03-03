"""
test_agent_lifecycle.py — agent state machine transitions.
"""
from __future__ import annotations
import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


def _fresh_manager():
    """Return a fresh AgentManager (bypasses singleton)."""
    from src.supervisor.manager import AgentManager
    return AgentManager()


def _make_config(aid="test_agent", name="TestAgent", role="assistant"):
    from src.supervisor.manager import AgentConfig
    return AgentConfig(id=aid, name=name, role=role)


@pytest.mark.asyncio
async def test_register_agent():
    mgr = _fresh_manager()
    cfg = _make_config()
    rec = mgr.register(cfg)
    assert rec.config.id == "test_agent"
    from src.supervisor.manager import AgentState
    assert rec.state == AgentState.STOPPED


@pytest.mark.asyncio
async def test_start_stop_lifecycle():
    from src.supervisor.manager import AgentState

    mgr = _fresh_manager()
    cfg = _make_config("lc1")
    mgr.register(cfg)

    # Mock Agent so no real API calls are made
    with patch("src.agent.core.anthropic.AsyncAnthropic"):
        await mgr.start_agent("lc1")
        assert mgr.get_record("lc1").state == AgentState.RUNNING

        await mgr.stop_agent("lc1")
        assert mgr.get_record("lc1").state == AgentState.STOPPED


@pytest.mark.asyncio
async def test_double_start_is_noop():
    """Starting a running agent does not crash."""
    from src.supervisor.manager import AgentState

    mgr = _fresh_manager()
    cfg = _make_config("lc2")
    mgr.register(cfg)

    with patch("src.agent.core.anthropic.AsyncAnthropic"):
        await mgr.start_agent("lc2")
        state_before = mgr.get_record("lc2").state
        await mgr.start_agent("lc2")  # should be noop
        assert mgr.get_record("lc2").state == state_before
        await mgr.stop_agent("lc2")


@pytest.mark.asyncio
async def test_restart():
    from src.supervisor.manager import AgentState

    mgr = _fresh_manager()
    cfg = _make_config("lc3")
    mgr.register(cfg)

    with patch("src.agent.core.anthropic.AsyncAnthropic"):
        await mgr.start_agent("lc3")
        await mgr.restart_agent("lc3")
        assert mgr.get_record("lc3").state == AgentState.RUNNING
        await mgr.stop_agent("lc3")


@pytest.mark.asyncio
async def test_unknown_agent_raises():
    mgr = _fresh_manager()
    with pytest.raises(KeyError):
        mgr.get_record("nonexistent")


@pytest.mark.asyncio
async def test_list_agents():
    mgr = _fresh_manager()
    mgr.register(_make_config("a1", "Agent1"))
    mgr.register(_make_config("a2", "Agent2"))
    agents = mgr.list_agents()
    ids = [a["id"] for a in agents]
    assert "a1" in ids
    assert "a2" in ids
