"""Number platform for Perioder (v0.8.0, extended M8 phase C v0.9.40).

- `number.*_pills_in_stock`: how many pills (tablets) are physically at
  home right now. The admin/cycle owner types in the real count after buying
  more; each confirmed dose (`perioder.log_pill_taken` / the "Confirm pill
  taken" button) decrements it by one automatically (see storage.py), so it
  stays roughly in sync without extra bookkeeping. `perioder.set_pills_in_stock`
  exists for the same thing via automation/voice/NFC.

  This is deliberately a raw physical tablet count, not a pack/box count -
  that's the literal thing the cycle owner and supporters actually want to
  know ("how many pills do we have at home"), and it doesn't assume pills are
  always bought in fixed-size packs.

- `number.*_pill_number_today` (M8, v0.9.40): "Kolikatou tabletu z platicka
  dnes beres?" - see PARAMETERS-AND-UI.md 2.1. Setting `n` computes
  `pack_start_date = today - (n - 1)` and activates tracking (same
  underlying call as `date.*_pack_start_date` / `perioder.start_new_pack`).
  This exists because asking "which date did you start the pack?" is a
  memory question - the exact mistake that caused the 2026-08-31 incident
  (`pack_start_date` set to the day the integration was configured, not the
  day the pack was opened). The blister she is physically holding is a
  counter, not a date, so this asks a counting question instead - right the
  first time, and self-checking on read-back: if it says 25 and the blister
  says 3, the mismatch is visible without anyone reasoning about a modulo.
"""
from __future__ import annotations

from datetime import date, timedelta

from homeassistant.components.number import NumberEntity, NumberMode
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
    """Set up the Perioder number entities for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            PillsInStockNumber(entry, data),
            PillNumberTodayNumber(entry, data),
        ]
    )


class PillsInStockNumber(NumberEntity):
    """Settable count of pills physically at home."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_native_min_value = 0
    _attr_native_max_value = 500
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = "ks"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._data = data
        self._attr_translation_key = "pills_in_stock"
        self.entity_id = f"number.{slugify(entry.title)}_pills_in_stock"
        self._attr_unique_id = f"{entry.entry_id}_pills_in_stock"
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
    def native_value(self) -> int:
        return self._data.pills_in_stock

    async def async_set_native_value(self, value: float) -> None:
        await self._data.async_set_pills_in_stock(int(value))
        # v0.9.34: re-check/reschedule immediately instead of waiting for
        # the (now much coarser) _HEARTBEAT ceiling - same pattern
        # switch.py/select.py/time.py already use for their own settings.
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()



class PillNumberTodayNumber(NumberEntity):
    """Which tablet from the pack are you taking today? - see the module
    docstring above and PARAMETERS-AND-UI.md 2.1. `native_max_value` tracks
    the configured `pack_size` (updated live via Options Flow reload, same
    as every other settings-derived value in this integration).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_native_min_value = 1
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "pill_number_today"
        self.entity_id = f"number.{slugify(entry.title)}_pill_number_today"
        self._attr_unique_id = f"{entry.entry_id}_pill_number_today"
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
    def native_max_value(self) -> int:
        return get_settings(self._entry)[CONF_PACK_SIZE]

    @property
    def native_value(self) -> int | None:
        """Reads back the model's current belief - see the module docstring's
        "self-checking" point. `None` (unknown) while no pack has been
        started yet, or while the model itself is in its pause window
        (there is no "which tablet" to show on a pause day).
        """
        pack_start_date = self._data.contraception["pack_start_date"]
        if not pack_start_date:
            return None
        settings = get_settings(self._entry)
        day = pm.day_in_pack(
            date.fromisoformat(pack_start_date),
            local_today(),
            settings[CONF_PACK_SIZE],
            settings[CONF_PAUSE_DAYS],
        )
        return day if pm.is_pill_day(day, settings[CONF_PACK_SIZE]) else None

    async def async_set_native_value(self, value: float) -> None:
        n = int(value)
        start_date = local_today() - timedelta(days=n - 1)
        await self._data.async_start_new_pack(start_date)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()
