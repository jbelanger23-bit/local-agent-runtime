"""
tools.py — tool registry + per-agent permission gate.

Default tool states:
  read_file  → enabled
  list_dir   → enabled
  http_get   → disabled
  shell      → disabled
"""
from __future__ import annotations
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.config import CONFIG_DIR


# ── Tool definitions (Anthropic tool-use format) ──────────────────────────────

TOOL_DEFINITIONS: Dict[str, dict] = {
    "read_file": {
        "name": "read_file",
        "description": "Read a local file and return its contents.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute or relative file path"}
            },
            "required": ["path"],
        },
    },
    "list_dir": {
        "name": "list_dir",
        "description": "List files and directories at a given path.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory path"}
            },
            "required": ["path"],
        },
    },
    "http_get": {
        "name": "http_get",
        "description": "Perform an HTTP GET request and return the response body.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to fetch"},
                "headers": {
                    "type": "object",
                    "description": "Optional HTTP headers",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["url"],
        },
    },
    "shell": {
        "name": "shell",
        "description": "Run a shell command and return stdout/stderr.",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to run"},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 30)"},
            },
            "required": ["command"],
        },
    },
}

# Default enable/disable state
_DEFAULT_ENABLED = {"read_file", "list_dir"}
_DEFAULT_DISABLED = {"http_get", "shell"}


# ── Tool execution implementations ────────────────────────────────────────────

async def _exec_read_file(args: dict) -> str:
    p = Path(args["path"])
    if not p.exists():
        return f"[error] File not found: {p}"
    if p.stat().st_size > 200_000:
        return f"[error] File too large (>{200_000} bytes): {p}"
    return p.read_text(encoding="utf-8", errors="replace")


async def _exec_list_dir(args: dict) -> str:
    p = Path(args["path"])
    if not p.exists():
        return f"[error] Path not found: {p}"
    if not p.is_dir():
        return f"[error] Not a directory: {p}"
    entries = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name))
    lines = []
    for e in entries[:200]:
        prefix = "DIR " if e.is_dir() else "FILE"
        lines.append(f"{prefix}  {e.name}")
    if len(list(p.iterdir())) > 200:
        lines.append("... (truncated)")
    return "\n".join(lines)


async def _exec_http_get(args: dict) -> str:
    try:
        import httpx
        headers = args.get("headers", {})
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            r = await client.get(args["url"], headers=headers)
        body = r.text[:10_000]
        return f"[status={r.status_code}]\n{body}"
    except Exception as e:
        return f"[error] {e}"


async def _exec_shell(args: dict) -> str:
    import asyncio
    cmd = args["command"]
    timeout = int(args.get("timeout", 30))
    try:
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=float(timeout)
        )
        out = stdout.decode("utf-8", errors="replace")[:8000]
        err = stderr.decode("utf-8", errors="replace")[:2000]
        return f"[rc={proc.returncode}]\nSTDOUT:\n{out}\nSTDERR:\n{err}"
    except asyncio.TimeoutError:
        return f"[error] Command timed out after {timeout}s"
    except Exception as e:
        return f"[error] {e}"


_EXECUTORS: Dict[str, Callable] = {
    "read_file": _exec_read_file,
    "list_dir": _exec_list_dir,
    "http_get": _exec_http_get,
    "shell": _exec_shell,
}


# ── ToolRegistry ──────────────────────────────────────────────────────────────

class ToolRegistry:
    """Per-agent tool permission and execution manager."""

    def __init__(self, agent_id: str,
                 enabled: Optional[List[str]] = None,
                 disabled: Optional[List[str]] = None):
        self.agent_id = agent_id
        self._enabled: set = set(enabled) if enabled else set(_DEFAULT_ENABLED)
        self._disabled: set = set(disabled) if disabled else set(_DEFAULT_DISABLED)
        # Ensure consistency: anything in enabled is not in disabled
        self._disabled -= self._enabled
        self._call_log: List[dict] = []   # ring buffer

    def enable(self, name: str) -> None:
        self._disabled.discard(name)
        self._enabled.add(name)

    def disable(self, name: str) -> None:
        self._enabled.discard(name)
        self._disabled.add(name)

    def is_allowed(self, name: str) -> bool:
        return name in self._enabled and name not in self._disabled

    def get_definitions(self) -> List[dict]:
        """Return Anthropic tool definitions for currently allowed tools."""
        return [
            TOOL_DEFINITIONS[name]
            for name in self._enabled
            if name in TOOL_DEFINITIONS
        ]

    def all_tools_status(self) -> Dict[str, bool]:
        return {name: self.is_allowed(name) for name in TOOL_DEFINITIONS}

    async def call(self, name: str, args: dict,
                   bus: Any = None) -> Tuple[str, dict]:
        """Execute a tool call, enforcing permissions."""
        from src.supervisor.events import Event, EventType
        start = time.time()
        allowed = self.is_allowed(name)
        result = ""
        if allowed and name in _EXECUTORS:
            try:
                result = await _EXECUTORS[name](args)
            except Exception as e:
                result = f"[error] {e}"
        else:
            result = f"[blocked] Tool '{name}' is not enabled for this agent."

        duration = round(time.time() - start, 3)
        log_entry = {
            "ts": start,
            "tool": name,
            "args_summary": json.dumps(args)[:120],
            "allowed": allowed,
            "duration_s": duration,
            "result_snippet": result[:80],
        }
        self._call_log.append(log_entry)
        if len(self._call_log) > 200:
            self._call_log = self._call_log[-200:]

        if bus:
            await bus.publish(Event(
                type=EventType.TOOL_CALL,
                agent_id=self.agent_id,
                data=log_entry,
            ))

        return result, log_entry

    def recent_calls(self, n: int = 20) -> List[dict]:
        return list(self._call_log[-n:])
