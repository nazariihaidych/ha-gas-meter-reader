"""Websocket commands used by the panel."""

from __future__ import annotations

from datetime import timedelta
import math
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import DOMAIN, REGIONS
from .manager import get_profile, loaded_profiles
from .ocr import parse_manual_reading

def _finite(value: Any) -> float:
    """A float that is not NaN or infinite (NaN passes vol.Range unnoticed)."""
    number = float(value)
    if not math.isfinite(number):
        raise vol.Invalid("must be a finite number")
    return number


_TILT = vol.All(_finite, vol.Range(min=-15, max=15))

_REGION = vol.Any(
    None,
    vol.Schema(
        {
            vol.Required("x"): vol.Coerce(float),
            vol.Required("y"): vol.Coerce(float),
            vol.Required("w"): vol.Coerce(float),
            vol.Required("h"): vol.Coerce(float),
        }
    ),
)


@callback
def async_register_websocket(hass: HomeAssistant) -> None:
    """Register the commands."""
    for command in (
        ws_profiles,
        ws_history,
        ws_save_calibration,
        ws_reprocess,
        ws_resolve,
        ws_manual_reading,
        ws_set_meter_id,
        ws_send_reminder,
        ws_learning,
        ws_level,
        ws_set_storage,
        ws_delete,
        ws_usage,
    ):
        websocket_api.async_register_command(hass, command)


def _error(connection: websocket_api.ActiveConnection, msg_id: int, err: Exception) -> None:
    connection.send_error(msg_id, "gas_meter_reader_error", str(err))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/profiles"})
@callback
def ws_profiles(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """List profiles with their current state."""
    connection.send_result(msg["id"], [p.summary() for p in loaded_profiles(hass)])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/history",
        vol.Required("entry_id"): str,
        vol.Optional("limit", default=100): vol.All(int, vol.Range(min=1, max=1000)),
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
    }
)
@callback
def ws_history(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Readings, newest first."""
    try:
        profile = get_profile(hass, msg["entry_id"])
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], profile.history(msg["limit"], msg["offset"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/save_calibration",
        vol.Required("entry_id"): str,
        vol.Optional("record_id"): vol.Any(None, str),
        vol.Required("calibration"): vol.Schema(
            {
                vol.Optional("rotation"): vol.In([0, 90, 180, 270]),
                vol.Optional("tilt"): vol.Any(None, _TILT),
                vol.Optional("integer_digits"): vol.Any(None, vol.All(int, vol.Range(min=1, max=12))),
                vol.Optional("decimal_digits"): vol.All(int, vol.Range(min=0, max=4)),
                vol.Optional("meter_id_hint"): str,
                vol.Optional("regions"): {vol.In(REGIONS): _REGION},
            }
        ),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_calibration(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Store calibration."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        await profile.async_save_calibration(msg["calibration"], msg.get("record_id"))
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], profile.calibration)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/reprocess",
        vol.Required("entry_id"): str,
        vol.Required("record_id"): str,
        vol.Optional("commit", default=False): bool,
    }
)
@websocket_api.async_response
async def ws_reprocess(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Read a stored photo again; with commit, replace the stored result."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        result = await profile.async_reprocess(msg["record_id"], msg["commit"])
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/resolve",
        vol.Required("entry_id"): str,
        vol.Required("record_id"): str,
        vol.Optional("value"): vol.Any(None, str, vol.Coerce(float)),
        vol.Optional("accept_meter_id", default=False): bool,
        vol.Optional("reject", default=False): bool,
        vol.Optional("new_meter_id"): vol.Any(None, str),
        vol.Optional("same_model", default=True): bool,
    }
)
@websocket_api.async_response
async def ws_resolve(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Confirm, correct or reject a reading.

    Anyone may confirm, correct or reject. Changing the meter through it
    (accepting the id on the photo or entering a new one) is for admins, like
    set_meter_id: it can forget what the built-in reader learned.
    """
    if (msg["accept_meter_id"] or msg.get("new_meter_id")) and not connection.user.is_admin:
        connection.send_error(
            msg["id"],
            websocket_api.ERR_UNAUTHORIZED,
            "Only an administrator can change the meter",
        )
        return
    try:
        value = msg.get("value")
        parsed = None if value in (None, "") else parse_manual_reading(value)
        profile = get_profile(hass, msg["entry_id"])
        record = await profile.async_resolve(
            msg["record_id"],
            parsed,
            msg["accept_meter_id"],
            msg["reject"],
            msg.get("new_meter_id") or None,
            msg["same_model"],
        )
    except (HomeAssistantError, ValueError) as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], record)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/manual_reading",
        vol.Required("entry_id"): str,
        vol.Required("value"): vol.Any(str, vol.Coerce(float)),
        vol.Optional("taken_at"): vol.Any(None, str),
    }
)
@websocket_api.async_response
async def ws_manual_reading(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Add a reading without a photo."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        taken_at = dt_util.parse_datetime(msg["taken_at"]) if msg.get("taken_at") else None
        if msg.get("taken_at") and taken_at is None:
            raise ValueError("taken_at is not a date and time")
        if taken_at is not None and taken_at.tzinfo is None:
            taken_at = taken_at.replace(tzinfo=dt_util.get_default_time_zone())
        if taken_at is not None and taken_at > dt_util.now() + timedelta(minutes=5):
            raise ValueError("The reading time is in the future")
        record = await profile.async_add_manual_reading(
            parse_manual_reading(msg["value"]), taken_at
        )
    except (HomeAssistantError, ValueError) as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], record)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_meter_id",
        vol.Required("entry_id"): str,
        vol.Required("meter_id"): str,
        vol.Optional("same_model", default=True): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_set_meter_id(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Change the installed meter."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        await profile.async_set_meter_id(msg["meter_id"], msg["same_model"])
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], profile.summary())


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/send_reminder",
        vol.Required("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_send_reminder(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the reminder now, to test notifications."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        await profile.async_send_reminder()
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], True)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/learning",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(["relearn", "forget", "keep_calibration"]),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_learning(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Re-learn, forget the learned digits, or keep the calibration for a new meter."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        if msg["action"] == "forget":
            await profile.async_forget_digits()
        elif msg["action"] == "keep_calibration":
            await profile.async_keep_calibration()
        else:
            await profile.async_relearn()
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], profile.local.stats())


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/level",
        vol.Required("entry_id"): str,
        vol.Optional("record_id"): vol.Any(None, str),
        vol.Required("rotation"): vol.In([0, 90, 180, 270]),
        vol.Optional("from_tilt", default=0.0): vol.Any(None, _TILT),
        vol.Optional("to_tilt"): vol.Any(None, _TILT),
        vol.Optional("regions", default={}): {vol.In(REGIONS): _REGION},
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_level(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Straighten the calibration photo automatically (no to_tilt) or by hand."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        result = await profile.async_level(
            msg.get("record_id"),
            msg["rotation"],
            float(msg.get("from_tilt") or 0.0),
            msg.get("to_tilt"),
            msg["regions"],
        )
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_storage",
        vol.Required("entry_id"): str,
        vol.Required("folder"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_set_storage(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Change the photo folder; existing photos are moved to it."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        result = await profile.async_set_storage_dir(msg["folder"])
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/delete",
        vol.Required("entry_id"): str,
        vol.Required("record_id"): str,
        vol.Optional("delete_photo", default=True): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Delete a reading, and its photo unless delete_photo is false."""
    try:
        profile = get_profile(hass, msg["entry_id"])
        result = await profile.async_delete_record(msg["record_id"], msg["delete_photo"])
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/usage", vol.Required("entry_id"): str}
)
@websocket_api.async_response
async def ws_usage(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Number of readings and photos, and the space they take."""
    try:
        result = await get_profile(hass, msg["entry_id"]).async_usage()
    except HomeAssistantError as err:
        _error(connection, msg["id"], err)
        return
    connection.send_result(msg["id"], result)
