"""Shared pytest fixtures for API Sentinel tests."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def set_test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "test-secret-key-123")
    monkeypatch.setenv("SELF_BASE_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("ENABLE_SCHEDULER", "false")
    monkeypatch.setenv("DATABASE_URL", "")
