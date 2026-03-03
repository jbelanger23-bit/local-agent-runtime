"""
config.py — environment config, validation, and defaults.
"""
from __future__ import annotations
import re
from pathlib import Path
from typing import List, Optional
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).parent.parent
DATA_DIR = BASE_DIR / "data"
MEMORY_DIR = DATA_DIR / "memory"
CONFIG_DIR = DATA_DIR / "config"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Anthropic ──────────────────────────────────────────────────────────────
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-4-6"

    # ── Telegram ────────────────────────────────────────────────────────────────
    telegram_token: str = ""
    telegram_allowed_ids: str = ""          # comma-separated integers
    telegram_rate_limit: float = 1.0        # msgs per second
    telegram_rate_burst: int = 5

    # ── Dashboard ───────────────────────────────────────────────────────────────
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8080
    dashboard_auth_user: str = ""           # optional basic-auth
    dashboard_auth_pass: str = ""

    # ── Agent defaults ──────────────────────────────────────────────────────────
    agent_max_turns: int = 20               # memory window
    agent_max_tokens: int = 4096
    event_buffer_size: int = 2000

    # ── Computed ────────────────────────────────────────────────────────────────
    @property
    def allowed_ids(self) -> List[int]:
        if not self.telegram_allowed_ids.strip():
            return []
        return [int(x.strip()) for x in self.telegram_allowed_ids.split(",") if x.strip()]

    @field_validator("anthropic_api_key")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        return v  # validated at runtime

    @model_validator(mode="after")
    def _ensure_dirs(self) -> "Settings":
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        return self


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        # Ensure .env is loaded into os.environ before pydantic-settings reads it.
        # pydantic-settings v2.13+ may not load env_file before field defaults are
        # evaluated; loading via dotenv first ensures the values are always present.
        try:
            # Load .env file values only into variables that are unset OR empty.
            # This allows tests to pre-set env vars (e.g. TELEGRAM_ALLOWED_IDS)
            # while still overcoming shells that export ANTHROPIC_API_KEY="" (empty).
            import os as _os
            from dotenv import dotenv_values as _dv
            for _k, _v in _dv(BASE_DIR / ".env").items():
                if not _os.environ.get(_k):   # unset or empty → use .env value
                    _os.environ[_k] = _v or ""
        except ImportError:
            pass
        _settings = Settings()
    return _settings


# ── Secret redaction ──────────────────────────────────────────────────────────
_SECRET_RE = re.compile(
    r"(sk-ant-[A-Za-z0-9\-_]+|[0-9]{8,}:[A-Za-z0-9\-_]+|AAAA[A-Za-z0-9\-_]{10,})",
    re.IGNORECASE,
)

def redact(text: str) -> str:
    """Redact known secret patterns from a string."""
    if not text:
        return text
    cfg = get_settings()
    for secret in (cfg.anthropic_api_key, cfg.telegram_token):
        if secret and len(secret) > 8:
            text = text.replace(secret, "***REDACTED***")
    return _SECRET_RE.sub("***REDACTED***", text)
