"""
bot.py — Telegram bot setup + rate limiter.
"""
from __future__ import annotations
import asyncio
import time
from collections import defaultdict
from typing import Dict, Optional

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
)

from src.config import get_settings
from src.supervisor.events import Event, EventType, get_bus
from src.telegram.handlers import (
    cmd_agents, cmd_gex, cmd_help, cmd_reset, cmd_start, cmd_status, cmd_use,
    handle_message,
)


class RateLimiter:
    def __init__(self, rate: float = 1.0, burst: int = 5):
        self.rate = rate
        self.burst = burst
        self._tokens: Dict[int, float] = defaultdict(lambda: float(burst))
        self._last: Dict[int, float] = defaultdict(time.time)

    def allow(self, user_id: int) -> bool:
        now = time.time()
        elapsed = now - self._last[user_id]
        self._last[user_id] = now
        self._tokens[user_id] = min(
            self.burst,
            self._tokens[user_id] + elapsed * self.rate,
        )
        if self._tokens[user_id] >= 1.0:
            self._tokens[user_id] -= 1.0
            return True
        return False


def build_application() -> Application:
    cfg = get_settings()
    if not cfg.telegram_token:
        raise RuntimeError("TELEGRAM_TOKEN not set in environment.")

    allowed = cfg.allowed_ids
    if not allowed:
        raise RuntimeError(
            "TELEGRAM_ALLOWED_IDS is empty — refusing to start Telegram "
            "in open (unauthenticated) mode for security. "
            "Set TELEGRAM_ALLOWED_IDS=<your_user_id> in .env"
        )

    app = (
        Application.builder()
        .token(cfg.telegram_token)
        .build()
    )

    limiter = RateLimiter(
        rate=cfg.telegram_rate_limit,
        burst=cfg.telegram_rate_burst,
    )

    # Wrap every handler with allowlist + rate limit
    async def guarded_message(update, ctx):
        uid = update.effective_user.id
        if uid not in allowed:
            return
        if not limiter.allow(uid):
            await update.message.reply_text("Rate limit exceeded. Please slow down.")
            return
        await handle_message(update, ctx)

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("agents", cmd_agents))
    app.add_handler(CommandHandler("use", cmd_use))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("gex", cmd_gex))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, guarded_message)
    )

    bus = get_bus()
    bus.log("Telegram bot configured", level="info")
    return app


async def run_bot(stop_event: Optional[asyncio.Event] = None) -> None:
    """Run polling; stops when stop_event is set."""
    app = build_application()
    bus = get_bus()

    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)
        bus.log("Telegram polling started")
        await get_bus().publish(Event(
            type=EventType.SYSTEM,
            data={"message": "Telegram bot online"},
        ))

        try:
            if stop_event:
                await stop_event.wait()
            else:
                await asyncio.Event().wait()   # run forever
        except asyncio.CancelledError:
            pass
        finally:
            bus.log("Telegram bot stopping")
            await app.updater.stop()
            await app.stop()
