"""
test_tool_permissions.py — tool permission gate behavior.
"""
from __future__ import annotations
import pytest


def _fresh_registry(agent_id="test", enabled=None, disabled=None):
    from src.agent.tools import ToolRegistry
    return ToolRegistry(agent_id=agent_id, enabled=enabled, disabled=disabled)


def test_defaults():
    reg = _fresh_registry()
    assert reg.is_allowed("read_file") is True
    assert reg.is_allowed("list_dir") is True
    assert reg.is_allowed("http_get") is False
    assert reg.is_allowed("shell") is False


def test_enable_tool():
    reg = _fresh_registry()
    assert reg.is_allowed("http_get") is False
    reg.enable("http_get")
    assert reg.is_allowed("http_get") is True


def test_disable_tool():
    reg = _fresh_registry()
    assert reg.is_allowed("read_file") is True
    reg.disable("read_file")
    assert reg.is_allowed("read_file") is False


def test_blocked_tool_returns_blocked_message():
    """Calling a blocked tool returns a [blocked] message, not an error."""
    reg = _fresh_registry()

    async def _run():
        result, log = await reg.call("shell", {"command": "echo hi"})
        return result, log

    import asyncio
    result, log = asyncio.run(_run())
    assert "[blocked]" in result
    assert log["allowed"] is False


@pytest.mark.asyncio
async def test_allowed_read_file(tmp_path):
    """read_file works when enabled."""
    f = tmp_path / "test.txt"
    f.write_text("hello world")

    reg = _fresh_registry()
    result, log = await reg.call("read_file", {"path": str(f)})
    assert result == "hello world"
    assert log["allowed"] is True


@pytest.mark.asyncio
async def test_blocked_http_get():
    """http_get blocked by default."""
    reg = _fresh_registry()
    result, log = await reg.call("http_get", {"url": "https://example.com"})
    assert "[blocked]" in result


def test_get_definitions_respects_permissions():
    """Only enabled tools appear in get_definitions()."""
    reg = _fresh_registry(enabled=["read_file"], disabled=["list_dir", "http_get", "shell"])
    defs = reg.get_definitions()
    names = [d["name"] for d in defs]
    assert "read_file" in names
    assert "http_get" not in names
    assert "shell" not in names


def test_tool_status_all():
    reg = _fresh_registry()
    status = reg.all_tools_status()
    assert isinstance(status, dict)
    assert "read_file" in status
    assert status["read_file"] is True
    assert status["shell"] is False


def test_call_log_appended():
    """Every call (allowed or not) appends to call log."""
    reg = _fresh_registry()

    import asyncio
    asyncio.run(reg.call("shell", {"command": "echo x"}))
    asyncio.run(reg.call("read_file", {"path": "/nonexistent"}))

    calls = reg.recent_calls()
    assert len(calls) == 2
    assert calls[0]["tool"] == "shell"
    assert calls[1]["tool"] == "read_file"
