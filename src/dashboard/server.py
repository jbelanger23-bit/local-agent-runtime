"""
server.py — FastAPI application: pages, SSE endpoint, WebSocket.
"""
from __future__ import annotations
import asyncio
import json
import os
import time
from pathlib import Path
from typing import AsyncGenerator, Optional

from fastapi import FastAPI, Request, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from src.dashboard.api import router as api_router
from src.supervisor.events import get_bus
from src.supervisor.manager import get_manager
from src.supervisor.metrics import get_metrics_registry
from src.config import get_settings

DASHBOARD_DIR = Path(__file__).parent
TEMPLATES_DIR = DASHBOARD_DIR / "views"
STATIC_DIR = DASHBOARD_DIR / "static"


# ── Basic-auth middleware (optional) ─────────────────────────────────────────

class BasicAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, username: str, password: str):
        super().__init__(app)
        self.username = username
        self.password = password

    async def dispatch(self, request: Request, call_next):
        # Skip auth for SSE and websocket paths to avoid issues
        if request.url.path.startswith("/events") or request.url.path.startswith("/ws"):
            return await call_next(request)
        import base64
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode("utf-8")
                u, p = decoded.split(":", 1)
                if u == self.username and p == self.password:
                    return await call_next(request)
            except Exception:
                pass
        return Response(
            content="Unauthorized",
            status_code=401,
            headers={"WWW-Authenticate": "Basic realm=\"Agent Dashboard\""},
        )


def create_app() -> FastAPI:
    app = FastAPI(title="Agent Dashboard", docs_url=None, redoc_url=None)

    cfg = get_settings()
    if cfg.dashboard_auth_user and cfg.dashboard_auth_pass:
        app.add_middleware(
            BasicAuthMiddleware,
            username=cfg.dashboard_auth_user,
            password=cfg.dashboard_auth_pass,
        )

    # Static files
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    # Include API router
    app.include_router(api_router)

    # ── Page routes ───────────────────────────────────────────────────────────

    @app.get("/", response_class=HTMLResponse)
    async def overview(request: Request):
        mgr = get_manager()
        metrics = get_metrics_registry()
        agents = mgr.list_agents()
        system = metrics.system_snapshot()
        events = get_bus().recent(50)
        return templates.TemplateResponse(request, "overview.html", {
            "agents": agents,
            "system": system,
            "events": events,
        })

    @app.get("/agents/{agent_id}", response_class=HTMLResponse)
    async def agent_detail(request: Request, agent_id: str):
        mgr = get_manager()
        try:
            snap = mgr.get_agent_snapshot(agent_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Agent not found")
        from src.agent.tools import TOOL_DEFINITIONS
        return templates.TemplateResponse(request, "agent_detail.html", {
            "agent": snap,
            "all_tools": list(TOOL_DEFINITIONS.keys()),
        })

    @app.get("/trading", response_class=HTMLResponse)
    async def trading_page(request: Request):
        return templates.TemplateResponse(request, "trading.html", {
            "active_page": "trading",
        })

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        cfg = get_settings()
        settings_data = {
            "model": cfg.anthropic_model,
            "dashboard_host": cfg.dashboard_host,
            "dashboard_port": cfg.dashboard_port,
            "agent_max_turns": cfg.agent_max_turns,
            "agent_max_tokens": cfg.agent_max_tokens,
            "telegram_enabled": bool(cfg.telegram_token),
            "allowed_ids": cfg.allowed_ids,
            "telegram_rate_limit": cfg.telegram_rate_limit,
        }
        return templates.TemplateResponse(request, "settings.html", {
            "settings": settings_data,
        })

    # ── SSE endpoint ──────────────────────────────────────────────────────────

    @app.get("/events/stream")
    async def event_stream(request: Request):
        bus = get_bus()
        queue = bus.subscribe(maxsize=300)

        async def generator() -> AsyncGenerator[str, None]:
            # Send recent events immediately
            for ev in bus.recent(50):
                yield f"data: {json.dumps(ev)}\n\n"

            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield event.to_sse()
                    except asyncio.TimeoutError:
                        # heartbeat
                        yield ": heartbeat\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                bus.unsubscribe(queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    # ── WebSocket endpoint ────────────────────────────────────────────────────

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        await ws.accept()
        bus = get_bus()
        queue = bus.subscribe(maxsize=300)
        # Send recent events
        for ev in bus.recent(50):
            await ws.send_text(json.dumps(ev))
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    await ws.send_text(event.to_sse().replace("data: ", "").strip())
                except asyncio.TimeoutError:
                    await ws.send_text(json.dumps({"type": "heartbeat"}))
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            bus.unsubscribe(queue)

    # ── HTMX partials ─────────────────────────────────────────────────────────

    @app.get("/partials/agents", response_class=HTMLResponse)
    async def agents_partial(request: Request):
        agents = get_manager().list_agents()
        return templates.TemplateResponse(request, "partials/agents_table.html", {
            "agents": agents,
        })

    @app.get("/partials/agent/{agent_id}", response_class=HTMLResponse)
    async def agent_partial(request: Request, agent_id: str):
        mgr = get_manager()
        try:
            snap = mgr.get_agent_snapshot(agent_id)
        except KeyError:
            return HTMLResponse("<p>Agent not found</p>", status_code=404)
        return templates.TemplateResponse(request, "partials/agent_status.html", {
            "agent": snap,
        })

    @app.get("/partials/events", response_class=HTMLResponse)
    async def events_partial(request: Request):
        events = get_bus().recent(50)
        return templates.TemplateResponse(request, "partials/events_list.html", {
            "events": events,
        })

    return app
