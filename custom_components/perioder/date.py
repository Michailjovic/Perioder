"""Date platform for Perioder.

Four settable `date` entities per cycle owner (a fifth as of M8 phase C,
v0.9.40):

- `last_period_start`: reading it shows the currently stored last period
  start; setting it *is* the "log period start" action, with backdating
  built in (just pick an earlier date) - no external input_datetime helper
  or script needed. `perioder.log_period_start` still exists as a service
  for automations/voice/NFC use cases, and calls the same underlying
  storage method.
- `last_period_end` (v0.9.0): the real, confirmed last day of the current
  period (inclusive) - optional, and reset back to unset every time a new
  period start is logged (it's a per-cycle fact, see storage.py). Lets the
  calendar show the actual start-to-end span for the period that just
  happened instead of just the `period_duration` estimate. `perioder.log_period_end`
  is the matching service.
- `pack_start_date` (v0.9.9): the contraception equivalent of
  `last_period_start` - pick a date, that date becomes `pack_start_date`
  and tracking activates, same underlying call as `perioder.start_new_pack`
  / the old `button.*_start_new_pack` (removed in v0.9.9, this replaces it).
  A date picker fits this better than a today-only button ever did: setting
  it *is* both "turn tracking on" and "tell it which day to count from" in
  one step, and everything else (pill day vs. pause day, restock timing,
  the calendar's pause blocks, reminders) already computes itself
  automatically from that single date via `pill_math.day_in_pack()`'s
  modulo wraparound - nothing here needs touching again unless the real
  start date needs correcting.
- `log_pill_for_date` (M8, v0.9.40): retroactive single-day pill
  confirmation - pick any day, it logs that day as taken via the same
  `async_log_pill_taken()` every other confirm route uses (idempotent,
  decrements stock only on the first "taken" for that date - see
  storage.py). Reading it back shows the last date logged this way (a
  separate bookkeeping field, `ContraceptionState.last_logged_for_date` -
  NOT simply "the most recent `pill_log` entry", since the ordinary daily
  confirm button/actions write to the same log). Guards per
  PARAMETERS-AND-UI.md 4.3: no future dates, and nothing more than one
  full pack+pause cycle back (a stale control tapped weeks later must not
  rewrite ancient history). Deliberately does NOT reject a date the model
  calls a pause day - a confirmed dose there is drift signal D1, the
  single strongest evidence `pack_start_date` is wrong; rejecting it would
  throw away the best data the safety net will ever get.
"""
from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from datetime import timedelta

from .const import CONF_PACK_SIZE, CONF_PAUSE_DAYS, DOMAIN
from .pill_math import pack_cycle_length
from .settings import get_settings
from .storage import PerioderData
from .time_util import local_today


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Perioder date entities for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            LastPeriodStartDate(entry, data),
            LastPeriodEndDate(entry, data),
            PackStartDate(entry, data),
            LogPillForDateDate(entry, data),
        ]
    )


class LastPeriodStartDate(DateEntity):
    """Settable date: last period start. Setting it logs a new period start."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "last_period_start"
        self.entity_id = f"date.{slugify(entry.title)}_last_period_start"
        self._attr_unique_id = f"{entry.entry_id}_last_period_start"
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
    def native_value(self) -> date | None:
        return self._data.last_period_start

    async def async_set_value(self, value: date) -> None:
        if value > local_today():
            raise ValueError("Cannot log a period start in the future")
        await self._data.async_set_last_period_start(value)
        # M8, A10: same pattern as time.py/select.py/switch.py/button.py -
        # a new period start feeds drift signal D2 and the ASK_PERIOD/
        # WAIT_RESTART conversation, both scheduler-relevant.
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class LastPeriodEndDate(DateEntity):
    """Settable date: the real, confirmed last day of the current period
    (inclusive). Optional - if never set, the calendar just keeps using the
    `period_duration` estimate for the current cycle's block.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "last_period_end"
        self.entity_id = f"date.{slugify(entry.title)}_last_period_end"
        self._attr_unique_id = f"{entry.entry_id}_last_period_end"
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
    def native_value(self) -> date | None:
        return self._data.last_period_end

    async def async_set_value(self, value: date) -> None:
        if value > local_today():
            raise ValueError("Cannot log a period end in the future")
        last_start = self._data.last_period_start
        if last_start is not None and value < last_start:
            raise ValueError("Period end cannot be before its logged start")
        await self._data.async_set_last_period_end(value)
        # M8, A10 - see LastPeriodStartDate.async_set_value() above.
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class PackStartDate(DateEntity):
    """Settable date: contraception pack start. Setting it activates tracking
    and (re)sets `pack_start_date` in one step - see storage.py's
    `async_start_new_pack()`.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "pack_start_date"
        self.entity_id = f"date.{slugify(entry.title)}_pack_start_date"
        self._attr_unique_id = f"{entry.entry_id}_pack_start_date"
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
    def native_value(self) -> date | None:
        pack_start_date = self._data.contraception["pack_start_date"]
        return date.fromisoformat(pack_start_date) if pack_start_date else None

    async def async_set_value(self, value: date) -> None:
        if value > local_today():
            raise ValueError("Cannot start a pack in the future")
        await self._data.async_start_new_pack(value)
        # M8, A10 (found while writing IMPLEMENTATION-BRIEF.md): this entity
        # is THE most consequential change anyone can make -
        # time.py/select.py/switch.py/button.py all already call this after
        # writing; date.py never did, so setting pack_start_date only took
        # effect at whatever wake was already pending (up to the 6h
        # heartbeat) instead of immediately. See CHANGELOG.md.
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()



class LogPillForDateDate(DateEntity):
    """Retroactive single-day pill confirmation - see the module docstring's
    `log_pill_for_date` bullet above.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "log_pill_for_date"
        self.entity_id = f"date.{slugify(entry.title)}_log_pill_for_date"
        self._attr_unique_id = f"{entry.entry_id}_log_pill_for_date"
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
    def native_value(self) -> date | None:
        last_logged = self._data.contraception.get("last_logged_for_date")
        return date.fromisoformat(last_logged) if last_logged else None

    async def async_set_value(self, value: date) -> None:
        today = local_today()
        if value > today:
            raise ValueError("Cannot log a pill taken in the future")
        settings = get_settings(self._entry)
        window = pack_cycle_length(settings[CONF_PACK_SIZE], settings[CONF_PAUSE_DAYS])
        if value < today - timedelta(days=window):
            raise ValueError(
                f"Cannot backdate a pill confirmation more than {window} days - use the "
                "perioder.set_pill_log_range repair service for older corrections"
            )
        await self._data.async_log_pill_taken(value)
        await self._data.async_set_last_logged_for_date(value)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()
