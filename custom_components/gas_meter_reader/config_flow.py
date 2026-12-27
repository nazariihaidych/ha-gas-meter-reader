"""Config and options flow: one profile per house gas id."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_AUTO_SWITCH_METER,
    CONF_ENGINE,
    CONF_HOUSE_ID,
    CONF_MAX_DAILY_CONSUMPTION,
    CONF_METER_ID,
    CONF_NOTIFY_SERVICES,
    CONF_PERSISTENT_NOTIFICATION,
    CONF_PROFILE_NAME,
    CONF_REMINDER_ENABLED,
    CONF_REMINDER_INTERVAL_DAYS,
    CONF_REMINDER_REPEAT_DAYS,
    CONF_REMINDER_TIME,
    CONF_STORAGE_DIR,
    CONF_USE_EXIF_TIME,
    DEFAULT_AUTO_SWITCH_METER,
    DEFAULT_MAX_DAILY_CONSUMPTION,
    DEFAULT_PERSISTENT_NOTIFICATION,
    DEFAULT_REMINDER_ENABLED,
    DEFAULT_REMINDER_INTERVAL_DAYS,
    DEFAULT_REMINDER_REPEAT_DAYS,
    DEFAULT_REMINDER_TIME,
    DEFAULT_USE_EXIF_TIME,
    DOMAIN,
    ENGINE_AI_TASK,
    ENGINE_LOCAL,
    ENGINES,
)
from .manager import default_storage_dir, nested_house_folders, storage_dir_error
from .photo import normalize_meter_id, safe_component

_ENGINE_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(options=ENGINES, translation_key=CONF_ENGINE)
)
_AI_TASK_SELECTOR = selector.EntitySelector(selector.EntitySelectorConfig(domain="ai_task"))


class GasMeterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a profile."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the house gas id and the meter id."""
        errors: dict[str, str] = {}
        if user_input is not None:
            house_id = str(user_input[CONF_HOUSE_ID]).strip()
            meter_id = normalize_meter_id(user_input[CONF_METER_ID])
            storage_dir = str(user_input.get(CONF_STORAGE_DIR) or "").strip()
            storage_error = await self.hass.async_add_executor_job(
                storage_dir_error,
                self.hass,
                storage_dir,
                user_input.get(CONF_ENGINE, ENGINE_LOCAL),
            )
            if not safe_component(house_id, ""):
                errors[CONF_HOUSE_ID] = "invalid_house_id"
            elif not meter_id:
                errors[CONF_METER_ID] = "invalid_meter_id"
            elif (
                user_input.get(CONF_ENGINE) == ENGINE_AI_TASK
                and not user_input.get(CONF_AI_TASK_ENTITY)
            ):
                errors[CONF_AI_TASK_ENTITY] = "ai_task_required"
            elif storage_error:
                errors[CONF_STORAGE_DIR] = storage_error
            else:
                await self.async_set_unique_id(house_id)
                self._abort_if_unique_id_configured()
                name = str(user_input.get(CONF_PROFILE_NAME) or "").strip() or f"Gas {house_id}"
                options: dict[str, Any] = {
                    CONF_METER_ID: meter_id,
                    CONF_ENGINE: user_input.get(CONF_ENGINE, ENGINE_LOCAL),
                }
                if user_input.get(CONF_AI_TASK_ENTITY):
                    options[CONF_AI_TASK_ENTITY] = user_input[CONF_AI_TASK_ENTITY]
                if storage_dir and storage_dir != default_storage_dir(self.hass):
                    options[CONF_STORAGE_DIR] = storage_dir
                return self.async_create_entry(
                    title=name,
                    data={CONF_HOUSE_ID: house_id, CONF_PROFILE_NAME: name, CONF_METER_ID: meter_id},
                    options=options,
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_PROFILE_NAME): selector.TextSelector(),
                vol.Required(CONF_HOUSE_ID): selector.TextSelector(),
                vol.Required(CONF_METER_ID): selector.TextSelector(),
                vol.Required(CONF_ENGINE, default=ENGINE_LOCAL): _ENGINE_SELECTOR,
                vol.Optional(CONF_AI_TASK_ENTITY): _AI_TASK_SELECTOR,
                vol.Optional(CONF_STORAGE_DIR): selector.TextSelector(),
            }
        )
        suggested = user_input or {CONF_STORAGE_DIR: default_storage_dir(self.hass)}
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> GasMeterOptionsFlow:
        """Options."""
        return GasMeterOptionsFlow()


class GasMeterOptionsFlow(OptionsFlow):
    """Meter id, reading, storage and reminder settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show all options in one form."""
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            meter_id = normalize_meter_id(user_input.get(CONF_METER_ID))
            storage_dir = str(user_input.get(CONF_STORAGE_DIR) or "").strip()
            engine = (
                user_input.get(CONF_ENGINE)
                or current.get(CONF_ENGINE)
                or (ENGINE_AI_TASK if user_input.get(CONF_AI_TASK_ENTITY) else ENGINE_LOCAL)
            )
            storage_error = await self.hass.async_add_executor_job(
                storage_dir_error, self.hass, storage_dir, engine
            )
            if not storage_error and await self.hass.async_add_executor_job(
                nested_house_folders,
                Path(current.get(CONF_STORAGE_DIR) or default_storage_dir(self.hass)),
                Path(storage_dir or default_storage_dir(self.hass)),
                safe_component(self.config_entry.data[CONF_HOUSE_ID]),
            ):
                storage_error = "storage_nested"
            if not meter_id:
                errors[CONF_METER_ID] = "invalid_meter_id"
            elif (
                user_input.get(CONF_ENGINE) == ENGINE_AI_TASK
                and not user_input.get(CONF_AI_TASK_ENTITY)
            ):
                errors[CONF_AI_TASK_ENTITY] = "ai_task_required"
            elif storage_error:
                errors[CONF_STORAGE_DIR] = storage_error
            else:
                if storage_dir == default_storage_dir(self.hass):
                    storage_dir = ""  # follow the default
                options = {**user_input, CONF_METER_ID: meter_id, CONF_STORAGE_DIR: storage_dir}
                # Cleared optional fields are left out of user_input.
                options.setdefault(CONF_AI_TASK_ENTITY, None)
                options.setdefault(
                    CONF_ENGINE,
                    current.get(CONF_ENGINE)
                    or (ENGINE_AI_TASK if options[CONF_AI_TASK_ENTITY] else ENGINE_LOCAL),
                )
                options.setdefault(CONF_NOTIFY_SERVICES, [])
                return self.async_create_entry(data=options)
            current = {**current, **user_input}

        notify_services = sorted(
            f"notify.{name}" for name in self.hass.services.async_services_for_domain("notify")
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_METER_ID): selector.TextSelector(),
                vol.Optional(CONF_ENGINE): _ENGINE_SELECTOR,
                vol.Optional(CONF_AI_TASK_ENTITY): _AI_TASK_SELECTOR,
                vol.Optional(CONF_STORAGE_DIR): selector.TextSelector(),
                vol.Required(CONF_USE_EXIF_TIME, default=DEFAULT_USE_EXIF_TIME): selector.BooleanSelector(),
                vol.Required(CONF_AUTO_SWITCH_METER, default=DEFAULT_AUTO_SWITCH_METER): selector.BooleanSelector(),
                vol.Required(CONF_MAX_DAILY_CONSUMPTION, default=DEFAULT_MAX_DAILY_CONSUMPTION): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=1000, step=0.5, unit_of_measurement="m³/day", mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Required(CONF_REMINDER_ENABLED, default=DEFAULT_REMINDER_ENABLED): selector.BooleanSelector(),
                vol.Required(CONF_REMINDER_INTERVAL_DAYS, default=DEFAULT_REMINDER_INTERVAL_DAYS): vol.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(min=1, max=365, step=1, unit_of_measurement="days", mode=selector.NumberSelectorMode.BOX)
                    ),
                    vol.Coerce(int),
                ),
                vol.Required(CONF_REMINDER_TIME, default=DEFAULT_REMINDER_TIME): selector.TimeSelector(),
                vol.Required(CONF_REMINDER_REPEAT_DAYS, default=DEFAULT_REMINDER_REPEAT_DAYS): vol.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(min=1, max=30, step=1, unit_of_measurement="days", mode=selector.NumberSelectorMode.BOX)
                    ),
                    vol.Coerce(int),
                ),
                vol.Optional(CONF_NOTIFY_SERVICES): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=notify_services, multiple=True, custom_value=True)
                ),
                vol.Required(CONF_PERSISTENT_NOTIFICATION, default=DEFAULT_PERSISTENT_NOTIFICATION): selector.BooleanSelector(),
            }
        )
        suggested = {k: v for k, v in current.items() if v is not None}
        suggested.setdefault(
            CONF_ENGINE, ENGINE_AI_TASK if current.get(CONF_AI_TASK_ENTITY) else ENGINE_LOCAL
        )
        if not suggested.get(CONF_STORAGE_DIR):
            suggested[CONF_STORAGE_DIR] = default_storage_dir(self.hass)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )
