"""
handlers.py — Telegram command and message handlers.
"""
from __future__ import annotations
import asyncio
from typing import Dict, Optional

from telegram import Update
from telegram.ext import ContextTypes

from src.config import get_settings
from src.supervisor.manager import get_manager, AgentState
from src.supervisor.events import Event, EventType, get_bus

# chat_id -> bound agent_id
_chat_bindings: Dict[int, str] = {}

CHUNK_SIZE = 4000


async def _send_chunked(update: Update, text: str) -> None:
    for i in range(0, len(text), CHUNK_SIZE):
        await update.message.reply_text(text[i:i + CHUNK_SIZE])


def _is_allowed(user_id: int) -> bool:
    ids = get_settings().allowed_ids
    if not ids:
        return False   # fail closed: empty allowlist → nobody allowed
    return user_id in ids


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        await update.message.reply_text("Access denied.")
        return
    await update.message.reply_text(
        "Multi-Agent Runtime online.\n"
        "Use /help for commands."
    )


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return
    text = (
        "Commands:\n"
        "/agents — list all agents\n"
        "/use <name> — bind this chat to an agent\n"
        "/status — system status\n"
        "/reset — clear agent memory for this chat\n"
        "/gex [root] [expiry] — gamma levels from the option chain (default QQQ next)\n"
        "/help — this message"
    )
    await update.message.reply_text(text)


async def cmd_gex(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/gex [root] [next|all|week|YYMMDD] — flip + walls, ready to paste into Pine."""
    if not _is_allowed(update.effective_user.id):
        return
    from src.options import fetch_chain, compute_levels, format_report
    from src.options.gex import resolve_expiries

    root = ctx.args[0] if ctx.args else "QQQ"
    spec = ctx.args[1] if len(ctx.args) > 1 else "next"
    try:
        chain = await fetch_chain(root)
        exps = resolve_expiries(chain, spec)
        if not exps:
            await update.message.reply_text(f"No expiry matches '{spec}' for {chain.symbol}.")
            return
        lv = compute_levels(chain, exps)
    except Exception as e:
        await update.message.reply_text(f"gex error: {e}")
        return
    report = format_report(lv, rows_each_side=6)
    await _send_chunked(update, f"```\n{report}\n```")


async def cmd_agents(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return
    mgr = get_manager()
    agents = mgr.list_agents()
    if not agents:
        await update.message.reply_text("No agents registered.")
        return
    lines = []
    for a in agents:
        lines.append(
            f"• {a['name']} [{a['state']}] msgs={a['msgs_in']}/{a['msgs_out']}"
        )
    await update.message.reply_text("\n".join(lines))


async def cmd_use(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return
    args = ctx.args
    if not args:
        await update.message.reply_text("Usage: /use <agent_name>")
        return
    name = args[0].lower()
    mgr = get_manager()
    agents = {a["name"].lower(): a["id"] for a in mgr.list_agents()}
    if name not in agents:
        await update.message.reply_text(
            f"Unknown agent: {name!r}. Use /agents to list available agents."
        )
        return
    _chat_bindings[update.effective_chat.id] = agents[name]
    await update.message.reply_text(f"Bound to agent: {args[0]}")


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return
    from src.supervisor.metrics import get_metrics_registry
    registry = get_metrics_registry()
    snap = registry.system_snapshot()
    cpu = f"{snap['cpu_pct']:.1f}%" if snap["cpu_pct"] is not None else "N/A"
    ram = f"{snap['ram_pct']:.1f}%" if snap["ram_pct"] is not None else "N/A"
    uptime = int(snap["uptime_s"])
    mgr = get_manager()
    agents = mgr.list_agents()
    running = sum(1 for a in agents if a["state"] == "running")
    text = (
        f"Uptime: {uptime}s\nCPU: {cpu}  RAM: {ram}\n"
        f"Agents: {running}/{len(agents)} running"
    )
    await update.message.reply_text(text)


async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return
    chat_id = update.effective_chat.id
    bound = _chat_bindings.get(chat_id)
    mgr = get_manager()
    if not bound:
        # reset all agents
        count = 0
        for a in mgr.list_agents():
            rec = mgr.get_record(a["id"])
            if rec.agent:
                count += rec.agent.clear_memory()
        await update.message.reply_text(f"Memory cleared ({count} files).")
        return
    rec = mgr.get_record(bound)
    if rec.agent:
        count = rec.agent.clear_memory(str(chat_id))
        await update.message.reply_text(f"Memory cleared ({count} files).")
    else:
        await update.message.reply_text("Agent not running.")


async def handle_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not _is_allowed(user_id):
        await update.message.reply_text("Access denied.")
        return

    text = update.message.text or ""
    chat_id = update.effective_chat.id
    bound = _chat_bindings.get(chat_id)

    bus = get_bus()
    await bus.publish(Event(
        type=EventType.TELEGRAM,
        data={
            "direction": "in",
            "chat_id": chat_id,
            "user_id": user_id,
            "text_snippet": text[:80],
        },
    ))

    mgr = get_manager()
    await update.message.chat.send_action("typing")

    try:
        reply = await mgr.route_message(
            text=text,
            chat_id=chat_id,
            user_id=user_id,
            bound_agent=bound,
        )
    except Exception as e:
        reply = f"[error] {e}"

    await bus.publish(Event(
        type=EventType.TELEGRAM,
        data={"direction": "out", "chat_id": chat_id, "text_snippet": reply[:80]},
    ))

    await _send_chunked(update, reply)
