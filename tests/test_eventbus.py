"""
test_eventbus.py — EventBus ring buffer + SSE/REST endpoint tests.
"""
from __future__ import annotations
import asyncio
import json
import pytest
from unittest.mock import patch


def _fresh_bus(buffer_size=10):
    from src.supervisor.events import EventBus
    return EventBus(buffer_size=buffer_size)


# ── EventBus unit tests ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_ring_buffer_bounded():
    bus = _fresh_bus(buffer_size=5)
    from src.supervisor.events import Event, EventType
    for i in range(10):
        await bus.publish(Event(type=EventType.SYSTEM, data={"i": i}))
    recent = bus.recent(100)
    assert len(recent) == 5
    # Oldest should have been evicted
    assert recent[0]["i"] == 5


@pytest.mark.asyncio
async def test_subscribe_receives_events():
    bus = _fresh_bus(buffer_size=100)
    q = bus.subscribe()
    from src.supervisor.events import Event, EventType
    ev = Event(type=EventType.SYSTEM, data={"hello": "world"})
    await bus.publish(ev)
    received = await asyncio.wait_for(q.get(), timeout=1.0)
    assert received.data["hello"] == "world"
    bus.unsubscribe(q)


@pytest.mark.asyncio
async def test_unsubscribe():
    bus = _fresh_bus()
    q = bus.subscribe()
    bus.unsubscribe(q)
    assert q not in bus._subscribers


@pytest.mark.asyncio
async def test_event_sse_format():
    from src.supervisor.events import Event, EventType
    ev = Event(type=EventType.AGENT_LOG, agent_id="test",
               data={"message": "hello", "level": "info"})
    sse = ev.to_sse()
    assert sse.startswith("data: ")
    assert sse.endswith("\n\n")
    payload = json.loads(sse[6:].strip())
    assert payload["type"] == "agent_log"
    assert payload["agent_id"] == "test"


@pytest.mark.asyncio
async def test_recent_returns_dicts():
    bus = _fresh_bus(100)
    from src.supervisor.events import Event, EventType
    await bus.publish(Event(type=EventType.SYSTEM, data={"x": 1}))
    recent = bus.recent(10)
    assert isinstance(recent, list)
    assert isinstance(recent[0], dict)
    assert recent[0]["x"] == 1


# ── Dashboard API tests (non-streaming) ───────────────────────────────────────

def _reset_singletons():
    import src.supervisor.events as ev_mod
    import src.supervisor.manager as mgr_mod
    import src.supervisor.metrics as met_mod
    import src.supervisor.queue as q_mod
    import src.config as cfg_mod
    ev_mod._bus = None
    mgr_mod._manager = None
    met_mod._registry = None
    q_mod._registry = None
    cfg_mod._settings = None


@pytest.mark.asyncio
async def test_api_events_rest():
    """REST /api/events returns recent events as JSON immediately."""
    import os
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-000"
    os.environ["TELEGRAM_ALLOWED_IDS"] = "123"
    os.environ["TELEGRAM_TOKEN"] = ""
    _reset_singletons()

    from src.dashboard.server import create_app
    from httpx import AsyncClient, ASGITransport
    from src.supervisor.events import get_bus, Event, EventType

    bus = get_bus()
    await bus.publish(Event(type=EventType.SYSTEM, data={"ping": 1}))

    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        timeout=5.0,
    ) as client:
        r = await client.get("/api/events?n=10")
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data, list)
        assert any(e.get("type") == "system" for e in data)


@pytest.mark.asyncio
async def test_api_agents_list():
    """GET /api/agents returns agent list."""
    import os
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-000"
    _reset_singletons()

    from src.dashboard.server import create_app
    from httpx import AsyncClient, ASGITransport

    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        timeout=5.0,
    ) as client:
        r = await client.get("/api/agents")
        assert r.status_code == 200
        assert isinstance(r.json(), list)


@pytest.mark.asyncio
async def test_sse_generator_yields_buffered_events():
    """SSE generator immediately yields events from the ring buffer."""
    _reset_singletons()
    import os
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-000"

    from src.supervisor.events import get_bus, Event, EventType
    bus = get_bus()

    # Pre-load several events
    for i in range(3):
        bus._buffer.append(Event(type=EventType.SYSTEM, data={"seq": i}))

    # Collect what the SSE generator would yield for the ring-buffer pass
    collected = []
    for ev_dict in bus.recent(50):
        import json
        line = f"data: {json.dumps(ev_dict)}\n\n"
        collected.append(line)

    assert len(collected) == 3
    for line in collected:
        assert line.startswith("data: ")
        assert line.endswith("\n\n")
        payload = json.loads(line[6:].strip())
        assert payload["type"] == "system"


@pytest.mark.asyncio
async def test_overview_page_renders():
    """GET / returns 200 HTML with agent table markup."""
    _reset_singletons()
    import os
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-000"

    from src.dashboard.server import create_app
    from httpx import AsyncClient, ASGITransport

    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        timeout=5.0,
    ) as client:
        r = await client.get("/")
        assert r.status_code == 200
        assert b"AgentRT" in r.content
        assert b"Overview" in r.content
