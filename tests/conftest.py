"""Shared test defaults.

The local .env is a production configuration (device pairing enabled, a public
HTTPS URL), while tests exercise the app over an insecure TestClient. Default
those two settings off/empty for every test so the suite is hermetic; tests that
specifically exercise device pairing can still opt in via monkeypatch.
"""

from __future__ import annotations

import pytest

from app.config import settings


@pytest.fixture(autouse=True)
def _hermetic_test_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "device_auth_enabled", False)
    monkeypatch.setattr(settings, "public_url", "")
    monkeypatch.setattr(settings, "libgen_enabled", False)
    monkeypatch.setattr(settings, "llm_provider", "none")
