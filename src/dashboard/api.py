"""
api.py — REST endpoints for agent control/status.
"""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.supervisor.manager import get_manager, AgentState
from src.supervisor.metrics import get_metrics_registry
from src.supervisor.events import get_bus
from src.config import get_settings, CONFIG_DIR

router = APIRouter(prefix="/api")


# ── Status ────────────────────────────────────────────────────────────────────

@router.get("/status")
async def get_status():
    mgr = get_manager()
    metrics = get_metrics_registry()
    bus = get_bus()
    return {
        "agents": mgr.list_agents(),
        "system": metrics.system_snapshot(),
        "queues": {},  # simplified
        "recent_events": bus.recent(50),
    }


@router.get("/agents")
async def list_agents():
    return get_manager().list_agents()


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str):
    mgr = get_manager()
    try:
        return mgr.get_agent_snapshot(agent_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id!r} not found")


# ── Lifecycle ─────────────────────────────────────────────────────────────────

@router.post("/agents/{agent_id}/start")
async def start_agent(agent_id: str):
    mgr = get_manager()
    try:
        await mgr.start_agent(agent_id)
        return {"ok": True, "state": mgr.get_record(agent_id).state}
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/agents/{agent_id}/stop")
async def stop_agent(agent_id: str):
    mgr = get_manager()
    try:
        await mgr.stop_agent(agent_id)
        return {"ok": True, "state": mgr.get_record(agent_id).state}
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")


@router.post("/agents/{agent_id}/restart")
async def restart_agent(agent_id: str):
    mgr = get_manager()
    try:
        await mgr.restart_agent(agent_id)
        return {"ok": True, "state": mgr.get_record(agent_id).state}
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")


@router.post("/agents/all/start")
async def start_all():
    await get_manager().start_all()
    return {"ok": True}


@router.post("/agents/all/stop")
async def stop_all():
    await get_manager().stop_all()
    return {"ok": True}


@router.post("/agents/all/restart")
async def restart_all():
    await get_manager().restart_all()
    return {"ok": True}


# ── Memory ────────────────────────────────────────────────────────────────────

@router.post("/agents/{agent_id}/memory/clear")
async def clear_memory(agent_id: str):
    mgr = get_manager()
    try:
        rec = mgr.get_record(agent_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")
    if rec.agent:
        count = rec.agent.clear_memory()
    else:
        from src.agent.memory import Memory
        count = Memory.clear_all_for_agent(agent_id)
    return {"ok": True, "cleared": count}


# ── Tool toggles ──────────────────────────────────────────────────────────────

class ToolToggle(BaseModel):
    enabled: bool


@router.post("/agents/{agent_id}/tools/{tool_name}")
async def toggle_tool(agent_id: str, tool_name: str, body: ToolToggle):
    mgr = get_manager()
    try:
        if body.enabled:
            mgr.enable_tool(agent_id, tool_name)
        else:
            mgr.disable_tool(agent_id, tool_name)
        _persist_runtime_config()
        return {"ok": True, "tool": tool_name, "enabled": body.enabled}
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")


def _persist_runtime_config() -> None:
    """Save current tool permissions to data/config/runtime.json."""
    mgr = get_manager()
    data = {}
    for a in mgr.list_agents():
        rec = mgr.get_record(a["id"])
        data[a["id"]] = {
            "tools_enabled": rec.config.tools_enabled,
            "tools_disabled": rec.config.tools_disabled,
        }
    path = CONFIG_DIR / "runtime.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ── Events / logs ─────────────────────────────────────────────────────────────

@router.get("/events")
async def get_events(n: int = 100):
    return get_bus().recent(min(n, 2000))


@router.get("/agents/{agent_id}/logs")
async def get_logs(agent_id: str, n: int = 50):
    mgr = get_manager()
    try:
        rec = mgr.get_record(agent_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Agent not found")
    if rec.agent:
        return rec.agent.log_tail(n)
    return []


# ── Settings (read-only) ──────────────────────────────────────────────────────

@router.get("/settings")
async def get_settings_view():
    cfg = get_settings()
    return {
        "model": cfg.anthropic_model,
        "dashboard_host": cfg.dashboard_host,
        "dashboard_port": cfg.dashboard_port,
        "agent_max_turns": cfg.agent_max_turns,
        "agent_max_tokens": cfg.agent_max_tokens,
        "telegram_enabled": bool(cfg.telegram_token),
        "allowed_ids": cfg.allowed_ids,
        "telegram_rate_limit": cfg.telegram_rate_limit,
    }
