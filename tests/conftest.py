"""Fixtures for Gas Meter Reader tests."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.core import HomeAssistant


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request: pytest.FixtureRequest) -> None:
    """Load custom_components/ in every test.

    A test that uses the recorder gets it before hass, as the recorder
    fixtures require; requesting hass here first would break that order.
    """
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_mock")
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture
def media_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """A media folder for the test instance."""
    folder = tmp_path / "media"
    folder.mkdir()
    hass.config.media_dirs = {"local": str(folder)}
    hass.config.allowlist_external_dirs = {str(folder)}
    return folder


@pytest.fixture(autouse=True)
def no_frontend(hass: HomeAssistant) -> Generator[AsyncMock]:
    """The frontend package is not installed in tests: skip the panel."""
    hass.config.components.update({"frontend", "panel_custom"})
    with patch(
        "homeassistant.components.panel_custom.async_register_panel", AsyncMock()
    ) as mock:
        yield mock
