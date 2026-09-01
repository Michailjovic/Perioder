"""Config and options flow for Perioder.

Config flow: one-time setup of a new cycle owner (basic settings only).
Options flow: edit those settings later, plus manage supporters - who gets
notified about what, and in how much detail. Options Flow is only reachable
by a Home Assistant administrator, which is a deliberate choice here (see
the project's ANALYZA-A-ROADMAP.md, section 2.5): the admin decides who
sees what, there is no separate consent step from the cycle owner.

Uses `OptionsFlowWithReload` (current HA API, no self.config_entry
assignment in __init__ - the base class provides that property once the
flow is created; see developers.home-assistant.io/docs/core/integration/options_flow).
Editing settings or supporters reloads the entry, so sensors always read
fresh values straight from entry.options (see settings.py).
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_BLEED_OFFSET_DAYS,
    CONF_CYCLE_LENGTH,
    CONF_DEBUG_NOTIFICATIONS,
    CONF_DRIFT_DETECTION_ENABLED,
    CONF_ESCALATION_GRACE_MINUTES,
    CONF_ESCALATION_MAX_COUNT,
    CONF_ESCALATION_REPEAT_MINUTES,
    CONF_GOAL,
    CONF_LOW_STOCK_THRESHOLD,
    CONF_NAME,
    CONF_NOTIFICATION_INTENSITY,
    CONF_OWNER_DASHBOARD_PATH,
    CONF_OWNER_NOTIFY_DEVICE,
    CONF_PACK_SIZE,
    CONF_PACK_START_NOTIFY_TIME,
    CONF_PAUSE_DAYS,
    CONF_PERIOD_DURATION,
    CONF_PERIOD_HEADS_UP_DAYS,
    CONF_PMS_WINDOW_DAYS,
    CONF_REGIMEN_TYPE,
    CONF_REMINDER_TIME,
    CONF_RESTOCK_DAYS_BEFORE,
    CONF_SHARED_CALENDAR_CATEGORIES,
    CONF_WATCHDOG_DAYS,
    DEFAULT_BLEED_OFFSET_DAYS,
    DEFAULT_CYCLE_LENGTH,
    DEFAULT_DEBUG_NOTIFICATIONS,
    DEFAULT_DRIFT_DETECTION_ENABLED,
    DEFAULT_ESCALATION_GRACE_MINUTES,
    DEFAULT_ESCALATION_MAX_COUNT,
    DEFAULT_ESCALATION_REPEAT_MINUTES,
    DEFAULT_GOAL,
    DEFAULT_LOW_STOCK_THRESHOLD,
    DEFAULT_NOTIFICATION_INTENSITY,
    DEFAULT_OWNER_DASHBOARD_PATH,
    DEFAULT_PACK_START_NOTIFY_TIME,
    DEFAULT_PERIOD_DURATION,
    DEFAULT_PERIOD_HEADS_UP_DAYS,
    DEFAULT_PMS_WINDOW_DAYS,
    DEFAULT_REGIMEN_TYPE,
    DEFAULT_REMINDER_TIME,
    DEFAULT_RESTOCK_DAYS_BEFORE,
    DEFAULT_SHARED_CALENDAR_CATEGORIES,
    DEFAULT_WATCHDOG_DAYS,
    DETAIL_GENERAL,
    DETAIL_LEVELS,
    DOMAIN,
    GOALS,
    NOTIFICATION_INTENSITIES,
    REGIMEN_PACK_DEFAULTS,
    REGIMEN_TYPES,
    SHARED_CALENDAR_CATEGORIES,
    SUPPORTER_CATEGORIES,
)

_LOGGER = logging.getLogger(__name__)


def _settings_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Schema shared by the initial setup step and the options settings step."""
    return vol.Schema(
        {
            vol.Required(CONF_CYCLE_LENGTH, default=defaults[CONF_CYCLE_LENGTH]): vol.All(
                vol.Coerce(int), vol.Range(min=15, max=60)
            ),
            vol.Required(CONF_PERIOD_DURATION, default=defaults[CONF_PERIOD_DURATION]): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=14)
            ),
            vol.Required(CONF_GOAL, default=defaults[CONF_GOAL]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=GOALS,
                    translation_key="goal",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_PMS_WINDOW_DAYS, default=defaults[CONF_PMS_WINDOW_DAYS]): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=10)
            ),
            vol.Required(CONF_REGIMEN_TYPE, default=defaults[CONF_REGIMEN_TYPE]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=REGIMEN_TYPES,
                    translation_key="regimen_type",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_PACK_SIZE, default=defaults[CONF_PACK_SIZE]): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=90)
            ),
            vol.Optional(CONF_PAUSE_DAYS, default=defaults[CONF_PAUSE_DAYS]): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=30)
            ),
            vol.Required(CONF_REMINDER_TIME, default=defaults[CONF_REMINDER_TIME]): selector.TimeSelector(),
            vol.Optional(
                CONF_OWNER_NOTIFY_DEVICE, default=defaults.get(CONF_OWNER_NOTIFY_DEVICE)
            ): vol.Any(
                None, selector.DeviceSelector(selector.DeviceSelectorConfig(integration="mobile_app"))
            ),
            vol.Required(
                CONF_NOTIFICATION_INTENSITY, default=defaults[CONF_NOTIFICATION_INTENSITY]
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=NOTIFICATION_INTENSITIES,
                    translation_key="notification_intensity",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_ESCALATION_GRACE_MINUTES, default=defaults[CONF_ESCALATION_GRACE_MINUTES]
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=360)),
            vol.Optional(
                CONF_ESCALATION_REPEAT_MINUTES, default=defaults[CONF_ESCALATION_REPEAT_MINUTES]
            ): vol.All(vol.Coerce(int), vol.Range(min=15, max=360)),
            vol.Optional(
                CONF_ESCALATION_MAX_COUNT, default=defaults[CONF_ESCALATION_MAX_COUNT]
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=20)),
            vol.Optional(
                CONF_RESTOCK_DAYS_BEFORE, default=defaults[CONF_RESTOCK_DAYS_BEFORE]
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
            # v0.9.29 - "blížící se perioda" heads-up to supporters subscribed
            # to CATEGORY_PERIOD (0 disables it entirely, same convention as
            # pms_window_days<=0/restock_days_before=0). See
            # _async_check_cycle_notifications() in __init__.py.
            vol.Optional(
                CONF_PERIOD_HEADS_UP_DAYS, default=defaults[CONF_PERIOD_HEADS_UP_DAYS]
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
            vol.Optional(
                CONF_SHARED_CALENDAR_CATEGORIES, default=defaults[CONF_SHARED_CALENDAR_CATEGORIES]
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=SHARED_CALENDAR_CATEGORIES,
                    translation_key="shared_calendar_category",
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Optional(
                CONF_LOW_STOCK_THRESHOLD, default=defaults[CONF_LOW_STOCK_THRESHOLD]
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
            # v0.9.27, deliberately last: on/off for the persistent_
            # notification + diagnostic sensor that _async_update_debug_trace()
            # (see __init__.py) writes after every notification-engine check.
            # Kept separate from every setting above it since it's not about
            # cycle/contraception behaviour at all, just diagnostics.
            vol.Required(
                CONF_DEBUG_NOTIFICATIONS, default=defaults.get(CONF_DEBUG_NOTIFICATIONS, DEFAULT_DEBUG_NOTIFICATIONS)
            ): selector.BooleanSelector(),
            # M8 (v0.9.39) - PARAMETERS-AND-UI.md section 2.2 / 6.9. Separate
            # morning time from reminder_time: ASK_PERIOD and the stock
            # check are "is it ready" preparation questions, reminder_time
            # stays the evening dose reminder.
            vol.Required(
                CONF_PACK_START_NOTIFY_TIME,
                default=defaults.get(CONF_PACK_START_NOTIFY_TIME, DEFAULT_PACK_START_NOTIFY_TIME),
            ): selector.TimeSelector(),
            vol.Required(
                CONF_DRIFT_DETECTION_ENABLED,
                default=defaults.get(CONF_DRIFT_DETECTION_ENABLED, DEFAULT_DRIFT_DETECTION_ENABLED),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_WATCHDOG_DAYS, default=defaults.get(CONF_WATCHDOG_DAYS, DEFAULT_WATCHDOG_DAYS)
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
            vol.Optional(
                CONF_BLEED_OFFSET_DAYS, default=defaults.get(CONF_BLEED_OFFSET_DAYS, DEFAULT_BLEED_OFFSET_DAYS)
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=7)),
            vol.Optional(
                CONF_OWNER_DASHBOARD_PATH,
                default=defaults.get(CONF_OWNER_DASHBOARD_PATH, DEFAULT_OWNER_DASHBOARD_PATH),
            ): selector.TextSelector(),
        }
    )


def _supporter_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("device_id"): selector.DeviceSelector(
                selector.DeviceSelectorConfig(integration="mobile_app")
            ),
            vol.Required("categories", default=[]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=SUPPORTER_CATEGORIES,
                    translation_key="supporter_category",
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Required("detail_level", default=DETAIL_GENERAL): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=DETAIL_LEVELS,
                    translation_key="detail_level",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )


class PerioderConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle initial setup - one config entry per cycle owner."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            if user_input[CONF_CYCLE_LENGTH] <= user_input[CONF_PERIOD_DURATION]:
                errors["base"] = "invalid_length"
            else:
                name = user_input.pop(CONF_NAME)
                return self.async_create_entry(title=name, data=user_input)

        # First-time setup has no config entry yet to read defaults from,
        # so build the defaults dict straight from const.py.
        pack_size, pause_days = REGIMEN_PACK_DEFAULTS[DEFAULT_REGIMEN_TYPE]
        defaults = {
            CONF_CYCLE_LENGTH: DEFAULT_CYCLE_LENGTH,
            CONF_PERIOD_DURATION: DEFAULT_PERIOD_DURATION,
            CONF_GOAL: DEFAULT_GOAL,
            CONF_PMS_WINDOW_DAYS: DEFAULT_PMS_WINDOW_DAYS,
            CONF_REGIMEN_TYPE: DEFAULT_REGIMEN_TYPE,
            CONF_PACK_SIZE: pack_size,
            CONF_PAUSE_DAYS: pause_days,
            CONF_REMINDER_TIME: DEFAULT_REMINDER_TIME,
            CONF_OWNER_NOTIFY_DEVICE: None,
            CONF_NOTIFICATION_INTENSITY: DEFAULT_NOTIFICATION_INTENSITY,
            CONF_ESCALATION_GRACE_MINUTES: DEFAULT_ESCALATION_GRACE_MINUTES,
            CONF_ESCALATION_REPEAT_MINUTES: DEFAULT_ESCALATION_REPEAT_MINUTES,
            CONF_ESCALATION_MAX_COUNT: DEFAULT_ESCALATION_MAX_COUNT,
            CONF_RESTOCK_DAYS_BEFORE: DEFAULT_RESTOCK_DAYS_BEFORE,
            CONF_PERIOD_HEADS_UP_DAYS: DEFAULT_PERIOD_HEADS_UP_DAYS,
            CONF_SHARED_CALENDAR_CATEGORIES: DEFAULT_SHARED_CALENDAR_CATEGORIES,
            CONF_LOW_STOCK_THRESHOLD: DEFAULT_LOW_STOCK_THRESHOLD,
            CONF_DEBUG_NOTIFICATIONS: DEFAULT_DEBUG_NOTIFICATIONS,
            CONF_PACK_START_NOTIFY_TIME: DEFAULT_PACK_START_NOTIFY_TIME,
            CONF_DRIFT_DETECTION_ENABLED: DEFAULT_DRIFT_DETECTION_ENABLED,
            CONF_WATCHDOG_DAYS: DEFAULT_WATCHDOG_DAYS,
            CONF_BLEED_OFFSET_DAYS: DEFAULT_BLEED_OFFSET_DAYS,
            CONF_OWNER_DASHBOARD_PATH: DEFAULT_OWNER_DASHBOARD_PATH,
        }

        schema = vol.Schema({vol.Required(CONF_NAME): str}).extend(_settings_schema(defaults).schema)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return PerioderOptionsFlow()


class PerioderOptionsFlow(OptionsFlowWithReload):
    """Manage settings and supporters for an existing cycle owner.

    Only reachable by a Home Assistant administrator (Settings > Devices &
    Services), which is what makes the admin the one who decides supporter
    access - the platform already gates this, we don't add anything extra.

    `self.config_entry` is provided automatically by the base class once
    the flow is instantiated - it must not be set explicitly here (doing so
    is a hard error on current Home Assistant versions).
    """

    def _ensure_working_copy(self) -> None:
        if not hasattr(self, "_options"):
            self._options: dict[str, Any] = dict(self.config_entry.options) or dict(
                self.config_entry.data
            )
            self._options.setdefault("supporters", [])
            # Entries created before v0.4.0 won't have these keys yet -
            # backfill them so _settings_schema() doesn't KeyError.
            self._options.setdefault(CONF_OWNER_NOTIFY_DEVICE, None)
            self._options.setdefault(CONF_ESCALATION_GRACE_MINUTES, DEFAULT_ESCALATION_GRACE_MINUTES)
            self._options.setdefault(CONF_ESCALATION_REPEAT_MINUTES, DEFAULT_ESCALATION_REPEAT_MINUTES)
            self._options.setdefault(CONF_ESCALATION_MAX_COUNT, DEFAULT_ESCALATION_MAX_COUNT)
            self._options.setdefault(CONF_RESTOCK_DAYS_BEFORE, DEFAULT_RESTOCK_DAYS_BEFORE)
            self._options.setdefault(CONF_PERIOD_HEADS_UP_DAYS, DEFAULT_PERIOD_HEADS_UP_DAYS)
            self._options.setdefault(CONF_SHARED_CALENDAR_CATEGORIES, DEFAULT_SHARED_CALENDAR_CATEGORIES)
            self._options.setdefault(CONF_LOW_STOCK_THRESHOLD, DEFAULT_LOW_STOCK_THRESHOLD)
            self._options.setdefault(CONF_NOTIFICATION_INTENSITY, DEFAULT_NOTIFICATION_INTENSITY)
            self._options.setdefault(CONF_DEBUG_NOTIFICATIONS, DEFAULT_DEBUG_NOTIFICATIONS)
            self._options.setdefault(CONF_PACK_START_NOTIFY_TIME, DEFAULT_PACK_START_NOTIFY_TIME)
            self._options.setdefault(CONF_DRIFT_DETECTION_ENABLED, DEFAULT_DRIFT_DETECTION_ENABLED)
            self._options.setdefault(CONF_WATCHDOG_DAYS, DEFAULT_WATCHDOG_DAYS)
            self._options.setdefault(CONF_BLEED_OFFSET_DAYS, DEFAULT_BLEED_OFFSET_DAYS)
            self._options.setdefault(CONF_OWNER_DASHBOARD_PATH, DEFAULT_OWNER_DASHBOARD_PATH)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        # "finish" (Done) lives directly in the base menu (v0.9.19) - it's
        # the only step that actually calls async_create_entry() and used to
        # be reachable only from inside "Manage supporters", so editing just
        # the settings meant diving into an unrelated submenu to find the
        # save button. Every submenu (settings, supporters) instead has its
        # own way back here after it's done, same as settings already did.
        return self.async_show_menu(step_id="init", menu_options=["settings", "supporters", "finish"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        errors: dict[str, str] = {}
        # self._options already has every settings key, seeded from
        # entry.options/entry.data in _ensure_working_copy(), plus any
        # edits made earlier in this same flow.
        defaults = self._options

        if user_input is not None:
            if user_input[CONF_CYCLE_LENGTH] <= user_input[CONF_PERIOD_DURATION]:
                errors["base"] = "invalid_length"
            else:
                self._options.update(user_input)
                return await self.async_step_init()

        return self.async_show_form(step_id="settings", data_schema=_settings_schema(defaults), errors=errors)

    async def async_step_supporters(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        supporters = self._options.get("supporters", [])
        menu_options = ["add_supporter"]
        if supporters:
            menu_options.append("remove_supporter")
        # v0.9.19: was "finish" here - Done now lives in the base menu
        # (async_step_init), reachable without touching supporters at all.
        # "back" just returns to that menu, same shape as add/remove_supporter
        # already returning to *this* menu after they're done.
        menu_options.append("back")
        return self.async_show_menu(step_id="supporters", menu_options=menu_options)

    async def async_step_back(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Return to the base menu - see async_step_supporters()."""
        return await self.async_step_init()

    async def async_step_add_supporter(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        if user_input is not None:
            supporter = {
                "id": uuid.uuid4().hex,
                "device_id": user_input["device_id"],
                "categories": user_input["categories"],
                "detail_level": user_input["detail_level"],
            }
            self._options.setdefault("supporters", []).append(supporter)
            return await self.async_step_supporters()

        return self.async_show_form(step_id="add_supporter", data_schema=_supporter_schema())

    async def async_step_remove_supporter(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        supporters = self._options.get("supporters", [])

        if user_input is not None:
            remove_id = user_input["supporter_id"]
            self._options["supporters"] = [s for s in supporters if s["id"] != remove_id]
            return await self.async_step_supporters()

        options = [
            selector.SelectOptionDict(
                value=s["id"], label=f"{s['device_id']} ({', '.join(s['categories']) or 'no categories'})"
            )
            for s in supporters
        ]
        schema = vol.Schema(
            {
                vol.Required("supporter_id"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(step_id="remove_supporter", data_schema=schema)

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._ensure_working_copy()
        return self.async_create_entry(data=self._options)
