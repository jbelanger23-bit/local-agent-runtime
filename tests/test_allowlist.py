"""
test_allowlist.py — Telegram allowlist enforcement.
"""
from __future__ import annotations
import os
import pytest


def test_allowed_ids_parsed():
    """Settings correctly parses comma-separated allowed IDs."""
    os.environ["TELEGRAM_ALLOWED_IDS"] = "111,222,333"
    # Force re-init by patching module-level singleton
    import src.config as cfg_mod
    cfg_mod._settings = None
    s = cfg_mod.get_settings()
    assert s.allowed_ids == [111, 222, 333]
    # reset
    cfg_mod._settings = None


def test_empty_allowed_ids():
    """Empty allowed IDs returns empty list."""
    os.environ["TELEGRAM_ALLOWED_IDS"] = ""
    import src.config as cfg_mod
    cfg_mod._settings = None
    s = cfg_mod.get_settings()
    assert s.allowed_ids == []
    cfg_mod._settings = None


def test_allowlist_enforcement():
    """Handler logic rejects non-allowlisted users."""
    os.environ["TELEGRAM_ALLOWED_IDS"] = "42"
    import src.config as cfg_mod
    cfg_mod._settings = None

    from src.telegram.handlers import _is_allowed
    assert _is_allowed(42) is True
    assert _is_allowed(99) is False

    cfg_mod._settings = None


def test_allowlist_empty_fails_closed():
    """Empty allowlist means no one is allowed (fail closed)."""
    os.environ["TELEGRAM_ALLOWED_IDS"] = ""
    import src.config as cfg_mod
    cfg_mod._settings = None

    from src.telegram.handlers import _is_allowed
    # Empty list → everyone blocked
    assert _is_allowed(42) is False
    assert _is_allowed(0) is False

    cfg_mod._settings = None
