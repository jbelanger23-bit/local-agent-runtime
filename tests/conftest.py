"""
conftest.py — shared pytest fixtures.
"""
from __future__ import annotations
import asyncio
import os
import sys
from pathlib import Path

import pytest

# Ensure src is importable
sys.path.insert(0, str(Path(__file__).parent.parent))

# Minimal env so config doesn't fail
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key-000000000000000000000000")
os.environ.setdefault("TELEGRAM_ALLOWED_IDS", "123456789")
os.environ.setdefault("TELEGRAM_TOKEN", "")


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()
