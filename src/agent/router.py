"""
router.py — routing logic helpers (used by AgentManager).
"""
from __future__ import annotations
from typing import Optional


def route(text: str, default: str = "trader") -> str:
    """Return agent ID based on message prefix."""
    t = text.strip().lower()
    if t.startswith("research:"):
        return "research"
    if t.startswith("trade:") or t.startswith("trader:"):
        return "trader"
    return default
