"""Gas Meter Reader: read a gas meter from photos and expose it as a gas sensor."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    DOMAIN,
    MODEL_DIR,
    PANEL_COMPONENT,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL,
    STATIC_URL,
)
from .http import async_register_views
from .manager import GasMeterProfile
from .services import async_register_services
from .websocket import async_register_websocket

PLATFORMS: list[Platform] = [Platform.IMAGE, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type GasMeterConfigEntry = ConfigEntry[GasMeterProfile]

_FRONTEND_DIR = Path(__file__).parent / "frontend"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the panel, the HTTP views, websocket commands and services."""
    version = await hass.async_add_executor_job(_frontend_version)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(_FRONTEND_DIR), cache_headers=False)]
    )
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name=PANEL_COMPONENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL}/gas-meter-panel.js?v={version}",
        require_admin=False,
    )
    async_register_views(hass)
    async_register_websocket(hass)
    async_register_services(hass)
    return True


def _frontend_version() -> str:
    """Cache buster for the panel script."""
    return str(int((_FRONTEND_DIR / "gas-meter-panel.js").stat().st_mtime))


async def async_setup_entry(hass: HomeAssistant, entry: GasMeterConfigEntry) -> bool:
    """Set up one gas meter profile."""
    profile = GasMeterProfile(hass, entry)
    await profile.async_load()
    entry.runtime_data = profile
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: GasMeterConfigEntry) -> None:
    """Apply changed options without reloading."""
    await entry.runtime_data.async_options_updated()


async def async_unload_entry(hass: HomeAssistant, entry: GasMeterConfigEntry) -> bool:
    """Unload a profile."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.async_unload()
    return unloaded



async def async_remove_entry(hass: HomeAssistant, entry: GasMeterConfigEntry) -> None:
    """Delete what the local reader learned; photos are kept."""
    import shutil  # noqa: PLC0415

    folder = Path(hass.config.path(".storage", MODEL_DIR, entry.entry_id))
    await hass.async_add_executor_job(shutil.rmtree, folder, True)
