"""Image entity showing the latest meter photo."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GasMeterConfigEntry
from .entity import GasMeterEntity
from .manager import GasMeterProfile


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GasMeterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the photo entity."""
    async_add_entities([LastPhotoImage(hass, entry.runtime_data)])


class LastPhotoImage(GasMeterEntity, ImageEntity):
    """The latest photo that was not rejected."""

    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, profile: GasMeterProfile) -> None:
        """Create the entity."""
        GasMeterEntity.__init__(self, profile, "last_photo")
        ImageEntity.__init__(self, hass)
        self._update_time()

    def _update_time(self) -> None:
        last = self.profile.last_photo
        self._attr_image_last_updated = (
            datetime.fromisoformat(last["uploaded_at"]) if last else None
        )

    @callback
    def _handle_update(self) -> None:
        self._update_time()
        self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        """Bytes of the photo."""
        last = self.profile.last_photo
        path = self.profile.abs_path(last) if last else None
        if path is None:
            return None

        def _read() -> bytes | None:
            return path.read_bytes() if path.is_file() else None

        return await self.hass.async_add_executor_job(_read)
