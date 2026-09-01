"""Switch platform for Perioder.

- `pause_notifications`: pausing notifications entirely (owner's daily
  contraception reminder/escalation, and every supporter category) - e.g.
  while on vacation together or otherwise not wanting pings, without
  losing any cycle/contraception data or having to remove supporters.
  `perioder.pause_notifications` still exists as a service for automations.
- `skip_current_pack` (M8, v0.9.40, NOTIFICATION-LOGIC-PLAN.md 6.5): skip
  reminders/escalation/restock/stock-check for THIS pack cycle only,
  without touching cycle/period/PMS/fertility tracking. Backed by
  `contraception.skip_pack_for` holding the cycle's own key
  (`pill_math.current_pack_start(...).isoformat()`), not a plain bool, so
  it self-clears the moment the cycle rolls over - nothing to remember to
  reset. `pack_state.evaluate()` already turns this into a
  `suppresses_reminder` blocker and skips writing any `missed` entries
  while it's on (see that module) - this entity is just the on/off surface
  for it.
- `contraception_active` (M8, v0.9.40): the existing
  `perioder.set_contraception_active` service, now also reachable as a
  switch from her own dashboard - "stopped taking the pill indefinitely"
  (as opposed to skipping one pack), same two-level model as above.
"""
from __future__ import annotations

from datetime import date

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import pill_math as pm
from .const import CONF_PACK_SIZE, CONF_PAUSE_DAYS, DOMAIN
from .settings import get_settings
from .storage import PerioderData
from .time_util import local_today


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Perioder switches for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            PauseNotificationsSwitch(entry, data),
            SkipCurrentPackSwitch(entry, data),
            ContraceptionActiveSwitch(entry, data),
        ]
    )


class PauseNotificationsSwitch(SwitchEntity):
    """On = notifications paused for this cycle owner."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._data = data
        self._attr_translation_key = "pause_notifications"
        self.entity_id = f"switch.{slugify(entry.title)}_pause_notifications"
        self._attr_unique_id = f"{entry.entry_id}_pause_notifications"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._data.add_listener(self._handle_update))

    def _handle_update(self) -> None:
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return self._data.notifications["paused"]

    async def async_turn_on(self, **kwargs) -> None:
        await self._data.async_set_notifications_paused(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._data.async_set_notifications_paused(False)
        # Unpausing while the previously scheduled wake was computed under
        # "paused" (which skips every contraception-specific candidate in
        # __init__.py's _compute_next_check_at()) would otherwise sit idle
        # until the next plain heartbeat/midnight wake - nudge it right now
        # instead (v0.9.21).
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()



class SkipCurrentPackSwitch(SwitchEntity):
    """On = this pack cycle is being skipped on purpose (M8, v0.9.40) - see
    the module docstring above.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "skip_current_pack"
        self.entity_id = f"switch.{slugify(entry.title)}_skip_current_pack"
        self._attr_unique_id = f"{entry.entry_id}_skip_current_pack"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._data.add_listener(self._handle_update))

    def _handle_update(self) -> None:
        self.async_write_ha_state()

    def _current_cycle_key(self) -> str | None:
        contraception = self._data.contraception
        pack_start_date = contraception.get("pack_start_date")
        if not contraception.get("active") or not pack_start_date:
            return None
        settings = get_settings(self._entry)
        return pm.current_pack_start(
            date.fromisoformat(pack_start_date),
            local_today(),
            settings[CONF_PACK_SIZE],
            settings[CONF_PAUSE_DAYS],
        ).isoformat()

    @property
    def is_on(self) -> bool:
        skip_pack_for = self._data.contraception.get("skip_pack_for")
        return skip_pack_for is not None and skip_pack_for == self._current_cycle_key()

    async def async_turn_on(self, **kwargs) -> None:
        cycle_key = self._current_cycle_key()
        if cycle_key is None:
            # No active pack to skip - nothing to do (mirrors the "no
            # active pack" state pack_state.evaluate() already handles).
            return
        await self._data.async_set_skip_pack_for(cycle_key)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()

    async def async_turn_off(self, **kwargs) -> None:
        await self._data.async_set_skip_pack_for(None)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class ContraceptionActiveSwitch(SwitchEntity):
    """On = contraception tracking is active (M8, v0.9.40) - same
    underlying flag as `perioder.set_contraception_active`.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._data = data
        self._attr_translation_key = "contraception_active"
        self.entity_id = f"switch.{slugify(entry.title)}_contraception_active"
        self._attr_unique_id = f"{entry.entry_id}_contraception_active"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._data.add_listener(self._handle_update))

    def _handle_update(self) -> None:
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return self._data.contraception.get("active", False)

    async def async_turn_on(self, **kwargs) -> None:
        await self._data.async_set_contraception_active(True)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()

    async def async_turn_off(self, **kwargs) -> None:
        await self._data.async_set_contraception_active(False)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()
