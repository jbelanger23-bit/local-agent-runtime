"""
core.py — Agent: async message loop, LLM calls, tool execution.
"""
from __future__ import annotations
import asyncio
import json
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

import anthropic

from src.config import get_settings, redact
from src.agent.memory import Memory, MemoryRegistry
from src.agent.tools import ToolRegistry
from src.agent.prompts import get_system_prompt
from src.supervisor.events import Event, EventBus, EventType
from src.supervisor.queue import AgentQueue, Task
from src.supervisor.metrics import AgentMetrics

if __name__ != "__main__":
    from src.supervisor.manager import AgentConfig


class Agent:
    def __init__(
        self,
        config: "AgentConfig",
        queue: AgentQueue,
        bus: EventBus,
        metrics: AgentMetrics,
    ):
        self.config = config
        self.queue = queue
        self.bus = bus
        self.metrics = metrics
        self._stop_event = asyncio.Event()

        cfg = get_settings()
        self._client = anthropic.AsyncAnthropic(api_key=cfg.anthropic_api_key)
        self._model = config.model or cfg.anthropic_model
        self._max_tokens = cfg.agent_max_tokens

        self.tools = ToolRegistry(
            agent_id=config.id,
            enabled=config.tools_enabled or None,
            disabled=config.tools_disabled or None,
        )

        self._mem_registry = MemoryRegistry()
        self._system = get_system_prompt(config.role, config.system_prompt)

        # Ring buffers for dashboard
        self._log_buffer: Deque[dict] = deque(maxlen=500)
        self._pending_replies: Dict[str, asyncio.Future] = {}

    # ── Public controls ───────────────────────────────────────────────────────

    def request_stop(self) -> None:
        self._stop_event.set()

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def run(self) -> None:
        self._log(f"Agent {self.config.name!r} started")
        try:
            while not self._stop_event.is_set():
                try:
                    task = await asyncio.wait_for(
                        self.queue.get(), timeout=1.0
                    )
                except asyncio.TimeoutError:
                    continue

                self.metrics.current_task = task.label
                self.metrics.touch()
                try:
                    await self._handle_task(task)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.metrics.errors += 1
                    self._log(f"Error handling task {task.id}: {e}", level="error")
                    self._resolve_reply(task.id, f"[error] {e}")
                finally:
                    self.metrics.current_task = ""
                    self.queue.task_done()
        except asyncio.CancelledError:
            self._log(f"Agent {self.config.name!r} cancelled")
            raise
        finally:
            self._log(f"Agent {self.config.name!r} stopped")

    # ── Task handling ─────────────────────────────────────────────────────────

    async def _handle_task(self, task: Task) -> None:
        payload = task.payload
        text = payload.get("text", "")
        chat_id = str(payload.get("chat_id", "default"))

        self._log(f"Task {task.id}: {task.label}")
        mem = self._mem_registry.get(
            self.config.id, chat_id, self.config.max_turns
        )
        mem.add("user", text)
        self.metrics.msgs_in += 1

        await self.bus.publish(Event(
            type=EventType.MESSAGE_IN,
            agent_id=self.config.id,
            data={"task_id": task.id, "chat_id": chat_id,
                  "text_snippet": redact(text[:80])},
        ))

        reply = await self._llm_loop(text, mem)
        mem.add("assistant", reply)
        self.metrics.msgs_out += 1

        await self.bus.publish(Event(
            type=EventType.MESSAGE_OUT,
            agent_id=self.config.id,
            data={"task_id": task.id, "chat_id": chat_id,
                  "text_snippet": redact(reply[:80])},
        ))

        self._resolve_reply(task.id, reply)

    # ── LLM agentic loop ─────────────────────────────────────────────────────

    async def _llm_loop(self, user_text: str, mem: Memory) -> str:
        messages = mem.get_messages()
        # Ensure we don't duplicate: memory already has user msg, but we
        # pass the full history to the API (memory holds conversation so far
        # BEFORE we add the current user message, so we use it as context).
        # Actually memory.add was called before this, so messages already includes user.
        # We pass them as-is.

        tool_defs = self.tools.get_definitions()

        max_iters = 10
        for _ in range(max_iters):
            kwargs: dict = {
                "model": self._model,
                "max_tokens": self._max_tokens,
                "system": self._system,
                "messages": messages,
            }
            if tool_defs:
                kwargs["tools"] = tool_defs

            try:
                response = await self._client.messages.create(**kwargs)
            except anthropic.APIError as e:
                self._log(f"API error: {e}", level="error")
                return f"[API error] {redact(str(e))}"

            # Collect text content
            text_parts = []
            tool_use_blocks = []
            for block in response.content:
                if block.type == "text":
                    text_parts.append(block.text)
                elif block.type == "tool_use":
                    tool_use_blocks.append(block)

            if response.stop_reason == "end_turn" or not tool_use_blocks:
                return "\n".join(text_parts) or "(no response)"

            # Handle tool calls
            # Add assistant message with tool_use blocks
            messages.append({
                "role": "assistant",
                "content": response.content,
            })

            tool_results = []
            for block in tool_use_blocks:
                result, log_entry = await self.tools.call(
                    block.name, block.input, bus=self.bus
                )
                self.metrics.tool_calls += 1
                self._log(
                    f"Tool {block.name!r}: allowed={log_entry['allowed']} "
                    f"duration={log_entry['duration_s']}s"
                )
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": result,
                })

            messages.append({
                "role": "user",
                "content": tool_results,
            })

        return "[max tool iterations reached]"

    # ── Reply futures ─────────────────────────────────────────────────────────

    async def wait_for_reply(self, task_id: str, timeout: float = 60.0) -> str:
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending_replies[task_id] = fut
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            return "[timeout] Agent did not respond in time."
        finally:
            self._pending_replies.pop(task_id, None)

    def _resolve_reply(self, task_id: str, reply: str) -> None:
        fut = self._pending_replies.get(task_id)
        if fut and not fut.done():
            fut.set_result(reply)

    # ── Dashboard helpers ─────────────────────────────────────────────────────

    def _log(self, msg: str, level: str = "info") -> None:
        entry = {"ts": time.time(), "level": level, "msg": redact(msg)}
        self._log_buffer.append(entry)
        self.bus.log(msg, agent_id=self.config.id, level=level)

    def log_tail(self, n: int = 50) -> List[dict]:
        return list(self._log_buffer)[-n:]

    def recent_tool_calls(self, n: int = 20) -> List[dict]:
        return self.tools.recent_calls(n)

    def recent_messages(self, n: int = 10) -> List[dict]:
        # Return from default chat memory
        mem = self._mem_registry.get(self.config.id, "default",
                                     self.config.max_turns)
        return mem.recent(n)

    def clear_memory(self, chat_id: str = "default") -> int:
        return self._mem_registry.clear_all(self.config.id)
