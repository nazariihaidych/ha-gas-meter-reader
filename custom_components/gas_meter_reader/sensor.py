"""Sensors: the gas reading, the meter id, the last photo time and the status."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GasMeterConfigEntry
from .const import STATUSES
from .entity import GasMeterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GasMeterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the profile's sensors."""
    profile = entry.runtime_data
    async_add_entities(
        [
            GasReadingSensor(profile, "reading"),
            MeterIdSensor(profile, "meter_id"),
            LastPhotoSensor(profile, "last_photo_time"),
            StatusSensor(profile, "status"),
        ]
    )


class GasReadingSensor(GasMeterEntity, SensorEntity):
    """Last accepted meter reading; usable in the Energy dashboard."""

    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_suggested_display_precision = 3

    @property
    def native_value(self) -> float | None:
        """Reading in m³."""
        last = self.profile.last_accepted
        return last["value"] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Where the reading came from."""
        last = self.profile.last_accepted
        if not last:
            return {}
        return {
            "meter_id": last.get("meter_id"),
            "taken_at": last.get("taken_at"),
            "photo": last.get("path"),
            "manual": last.get("manual", False),
            "record_id": last["id"],
        }


class MeterIdSensor(GasMeterEntity, SensorEntity):
    """Id of the installed meter, with the history of replacements."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        """Current meter id."""
        return self.profile.meter_id or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """House id, meters over time and the id read from the last photo."""
        latest = self.profile.latest_record
        return {
            "house_id": self.profile.house_id,
            "meters": self.profile.data["meters"],
            "detected_on_last_photo": latest.get("detected_meter_id") if latest else None,
        }


class LastPhotoSensor(GasMeterEntity, SensorEntity):
    """When the last meter photo was taken."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Photo time."""
        last = self.profile.last_photo
        return datetime.fromisoformat(last["taken_at"]) if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Photo path and when the next reminder is due."""
        last = self.profile.last_photo
        return {
            "photo": last.get("path") if last else None,
            "next_reminder_due": self.profile.summary()["reminder"]["next_due"],
        }


class StatusSensor(GasMeterEntity, SensorEntity):
    """Result of the latest photo, and how many readings wait for review."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    @property
    def native_value(self) -> str | None:
        """Status of the newest record."""
        latest = self.profile.latest_record
        return latest["status"] if latest else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why, and what is pending."""
        latest = self.profile.latest_record
        return {
            "reasons": latest.get("reasons", []) if latest else [],
            "value_read": latest.get("value") if latest else None,
            "pending_reviews": len(self.profile.pending),
        }
