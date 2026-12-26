"""Services for automations: read a photo file, set a reading, change the meter."""

from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import ALLOWED_EXTENSIONS, DOMAIN
from .manager import get_profile
from .ocr import parse_manual_reading

ATTR_CONFIG_ENTRY_ID = "config_entry_id"

_BASE = {vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string}


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register the services."""

    async def process_photo(call: ServiceCall) -> ServiceResponse:
        profile = get_profile(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        path = Path(call.data["file_path"])
        if not hass.config.is_allowed_path(str(path)):
            raise ServiceValidationError(
                f"{path} is not in allowlist_external_dirs or a media folder"
            )
        if path.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise ServiceValidationError("Use a JPEG, PNG or WebP photo")
        if not await hass.async_add_executor_job(path.is_file):
            raise ServiceValidationError(f"{path} does not exist")
        data = await hass.async_add_executor_job(path.read_bytes)
        record = await profile.async_process_photo(data, "service", path.name)
        if call.data["delete_source"]:
            await hass.async_add_executor_job(path.unlink)
        return record

    async def set_reading(call: ServiceCall) -> ServiceResponse:
        profile = get_profile(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        try:
            value = parse_manual_reading(call.data["reading"])
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        if record_id := call.data.get("record_id"):
            return await profile.async_resolve(record_id, value)
        return await profile.async_add_manual_reading(value, call.data.get("taken_at"))

    async def set_meter_id(call: ServiceCall) -> None:
        profile = get_profile(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        await profile.async_set_meter_id(call.data["meter_id"], call.data["same_model"])

    async def send_reminder(call: ServiceCall) -> None:
        await get_profile(hass, call.data[ATTR_CONFIG_ENTRY_ID]).async_send_reminder()

    hass.services.async_register(
        DOMAIN,
        "process_photo",
        process_photo,
        schema=vol.Schema(
            {
                **_BASE,
                vol.Required("file_path"): cv.string,
                vol.Optional("delete_source", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "set_reading",
        set_reading,
        schema=vol.Schema(
            {
                **_BASE,
                vol.Required("reading"): vol.Any(cv.string, vol.Coerce(float)),
                vol.Optional("record_id"): cv.string,
                vol.Optional("taken_at"): cv.datetime,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "set_meter_id",
        set_meter_id,
        schema=vol.Schema(
            {
                **_BASE,
                vol.Required("meter_id"): cv.string,
                vol.Optional("same_model", default=True): cv.boolean,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "send_reminder", send_reminder, schema=vol.Schema(_BASE)
    )
