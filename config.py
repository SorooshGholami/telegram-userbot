"""Userbot configuration, loaded lazily from environment variables (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent

load_dotenv(PROJECT_ROOT / ".env")

_cached: Config | None = None


def anchor_path(value: str) -> Path:
    """Resolve relative paths against PROJECT_ROOT rather than the caller's cwd."""
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True, slots=True)
class Config:
    api_id: int
    api_hash: str
    session: str
    prefix: str
    db_path: str
    bulk_min_delay: float
    bulk_max_delay: float
    bulk_cap: int
    notify_spool_dir: str
    notify_poll_interval: float
    notify_min_delay: float
    notify_max_delay: float
    upload_root: str = ""


def load_config() -> Config:
    """Parse configuration from the current environment and cache it."""
    global _cached
    api_id = os.getenv("API_ID", "").strip()
    api_hash = os.getenv("API_HASH", "").strip()

    if not api_id.isdigit() or not api_hash:
        raise RuntimeError(
            "API_ID / API_HASH are not set. "
            "Get them from my.telegram.org > API development tools."
        )

    cfg = Config(
        api_id=int(api_id),
        api_hash=api_hash,
        session=os.getenv("SESSION_NAME", "userbot"),
        prefix=os.getenv("PREFIX", "."),
        db_path=os.getenv("DB_PATH", "userbot.db"),
        bulk_min_delay=float(os.getenv("BULK_MIN_DELAY", "15")),
        bulk_max_delay=float(os.getenv("BULK_MAX_DELAY", "40")),
        bulk_cap=int(os.getenv("BULK_CAP", "50")),
        notify_spool_dir=os.getenv("NOTIFY_SPOOL_DIR", "notify_spool"),
        notify_poll_interval=float(os.getenv("NOTIFY_POLL_INTERVAL", "5")),
        notify_min_delay=float(os.getenv("NOTIFY_MIN_DELAY", "2")),
        notify_max_delay=float(os.getenv("NOTIFY_MAX_DELAY", "6")),
        upload_root=os.getenv("UPLOAD_ROOT", "").strip(),
    )
    _cached = cfg
    return cfg


def get_config() -> Config:
    """Return the cached Config, loading it lazily on first access."""
    return _cached if _cached is not None else load_config()


def reset_config() -> None:
    """Clear the cached Config (useful in tests)."""
    global _cached
    _cached = None
