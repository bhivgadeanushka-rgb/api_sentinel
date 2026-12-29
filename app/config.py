"""Environment-based configuration for API Sentinel."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_key: str
    self_base_url: str
    port: int
    scheduler_tick_seconds: float
    enable_scheduler: bool
    default_interval_s: int = 30
    min_interval_s: int = 10
    default_timeout_s: float = 5.0
    default_max_latency_ms: float = 2000.0
    failures_to_open_incident: int = 3
    successes_to_close_incident: int = 2
    anomaly_min_samples: int = 30
    max_redirects: int = 5
    flaky_slow_seconds: float = 1.5


def get_settings() -> Settings:
    """Read current settings from environment variables."""
    port = int(os.getenv("PORT", "8000"))
    self_base_url = (
        os.getenv("SELF_BASE_URL")
        or os.getenv("RENDER_EXTERNAL_URL")
        or f"http://127.0.0.1:{port}"
    ).strip().rstrip("/")
    return Settings(
        database_url=os.getenv("DATABASE_URL", "").strip(),
        api_key=os.getenv("API_KEY", "").strip(),
        self_base_url=self_base_url,
        port=port,
        scheduler_tick_seconds=max(0.5, float(os.getenv("SCHEDULER_TICK_SECONDS", "2"))),
        enable_scheduler=_parse_bool(os.getenv("ENABLE_SCHEDULER"), True),
        flaky_slow_seconds=max(0.0, float(os.getenv("FLAKY_SLOW_SECONDS", "1.5"))),
    )
