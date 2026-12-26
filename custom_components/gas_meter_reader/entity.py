"""Base entity: one device per profile, refreshed when the profile changes."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME, SIGNAL_UPDATED
from .manager import GasMeterProfile


class GasMeterEntity(Entity):
    """Common parts of the profile's entities."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, profile: GasMeterProfile, key: str) -> None:
        """Create the entity."""
        self.profile = profile
        self._attr_unique_id = f"{profile.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, profile.entry_id)},
            name=profile.name,
            manufacturer=NAME,
            model="Photo-read gas meter",
            serial_number=profile.house_id,
        )

    async def async_added_to_hass(self) -> None:
        """Follow profile updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATED.format(self.profile.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
