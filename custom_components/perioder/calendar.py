"""Calendar platform for Perioder.

Seven `calendar` entities per cycle owner:

- `cycle_calendar` - the detailed, single-color one, all block kinds plus
  individual *logged* pill entries (taken/missed) with the confirmation
  delay vs. `reminder_time` in the description - the "see which dates the
  pill was actually taken, and how delayed" idea from
  ANALYZA-A-ROADMAP.md section 2.1 (added 2026-07-29). Admin dashboard only.
- `period_calendar` / `fertile_calendar` / `pms_calendar` / `pause_calendar`
  - the same predicted blocks, split one-kind-per-entity (added 2026-08-08)
  specifically so a Lovelace calendar card can list several of them
  together with a distinct `color:` per entity - the built-in card has no
  way to color events by type within a single calendar entity, only by
  which entity they come from. `pms_calendar` is deliberately left off the
  cycle owner's own dashboard (admin-only, same "supporters only, never
  the owner's own dashboard" convention as `binary_sensor.pms_active`) -
  the other three are fine for her to see directly.
- `pill_calendar` (added 2026-08-12) - same *logged* pill_log entries as
  `cycle_calendar`, but on their own entity with none of the period/
  fertile/pms/pause blocks mixed in. Reason: FullCalendar's dayGridMonth
  view sorts a day's events longest-duration-first by default (its
  `eventOrder` default is `start,-duration,...`), so a single-day pill
  entry sitting on top of a multi-day period/fertile block always loses
  and collapses into the "+n more" popover - reordering the list this
  module returns can't fix that, since FullCalendar re-sorts it anyway.
  Putting pill entries on their own calendar entity means the Lovelace
  card's built-in per-entity checkboxes (no YAML/code needed) let you
  toggle the block calendars off and see pill days with nothing to
  collapse behind, or combine them and just accept the popover on
  crowded days - admin's choice, not something this integration can
  force from the built-in card.
- `shared_calendar` - generic "sensitive period" blocks with no detail
  (no distinction between period/fertile/pause in the label, never any
  pill confirmations), for exporting into a shared family calendar. Which
  block *types* show up at all is controlled by the
  `shared_calendar_categories` setting (ANALYZA-A-ROADMAP.md section 2.7) -
  in this project's admin-controlled model that's still an Options
  Flow/`update_settings` choice, like every other setting (section 2.5).

Deliberately does NOT invent an event for every future/unlogged pill day -
only pack-pause windows (predictable) and pill_log entries that actually
exist in storage are shown, to avoid a wall of one-event-per-day noise.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import cycle_math as cm
from . import pill_math as pm
from .const import (
    DOMAIN,
    SHARED_CALENDAR_FERTILE,
    SHARED_CALENDAR_PAUSE,
    SHARED_CALENDAR_PERIOD,
    SHARED_CALENDAR_PMS,
)
from .settings import (
    effective_cycle_length,
    effective_period_duration,
    get_settings,
    ovulation_suppressed,
)
from .storage import PerioderData
from .time_util import local_today

# -- pure event generation, no I/O - shared by both calendar entities --------


def _period_and_fertile_blocks(
    last_start: date,
    cycle_length: int,
    period_duration: int,
    pms_window_days: int,
    start_date: date,
    end_date: date,
    *,
    real_period_end: date | None = None,
    emit_fertile: bool = True,
) -> list[tuple[str, CalendarEvent]]:
    """Predicted PMS + period + fertile-window blocks covering [start_date, end_date].

    Returns (kind, event) pairs, kind in {"pms", "period", "fertile"}, so
    callers can filter and/or relabel per calendar (detailed vs. shared).

    The PMS block for a given cycle sits *before* that cycle's period block -
    it's `cm.pms_window(cycle_start, pms_window_days)`, the same window
    `binary_sensor.*_pms_active` already uses - not the period block itself.
    Previously this function only emitted "period"/"fertile", so neither
    calendar entity ever showed PMS at all, which is why the shared
    calendar's generic "Citlivé období" block only ever lined up with the
    period dates. `pms_window_days` <= 0 disables the block entirely (same
    convention as `cm.is_pms_active`).

    `real_period_end` (v0.9.0) is the confirmed, logged last day of bleeding
    for the *current* period (the one starting exactly at `last_start`) -
    when set, that one block uses the real start-to-end span instead of the
    `period_duration` estimate; every other (past/future, still-predicted)
    period block is unaffected.

    `emit_fertile=False` (v0.11.0, M11) drops the "Plodné dny" blocks
    entirely. Callers pass it while `pill_math.is_ovulation_suppressed()`
    holds: with contraception active, `effective_cycle_length()` derives the
    cycle length from the pack rhythm, so those bars were days 10-17 of the
    *pack schedule* painted across the calendar as a fertile window for
    someone whose ovulation is suppressed. Suppression is a statement about
    now, so this drops the blocks for every cycle shown - past bars would be
    just as wrong, and they reappear in full the moment contraception stops.
    """
    blocks: list[tuple[str, CalendarEvent]] = []
    fertile_start_day, fertile_end_day = cm.fertile_window(cycle_length)

    lower = start_date - timedelta(days=cycle_length)
    first_cycle_start = last_start + timedelta(
        days=((lower - last_start).days // cycle_length) * cycle_length
    )

    cycle_start = first_cycle_start
    while cycle_start <= end_date:
        if pms_window_days > 0:
            pms_start, pms_end_inclusive = cm.pms_window(cycle_start, pms_window_days)
            pms_end = pms_end_inclusive + timedelta(days=1)
            if pms_end > start_date and pms_start < end_date:
                blocks.append(("pms", CalendarEvent(start=pms_start, end=pms_end, summary="PMS")))

        if cycle_start == last_start and real_period_end is not None and real_period_end >= cycle_start:
            period_end = real_period_end + timedelta(days=1)
            period_summary = "Perioda (potvrzený konec)"
        else:
            period_end = cycle_start + timedelta(days=period_duration)
            period_summary = "Perioda"
        if period_end > start_date and cycle_start < end_date:
            blocks.append(("period", CalendarEvent(start=cycle_start, end=period_end, summary=period_summary)))

        if emit_fertile:
            fertile_start = cycle_start + timedelta(days=fertile_start_day - 1)
            fertile_end = cycle_start + timedelta(days=fertile_end_day)
            if fertile_end > start_date and fertile_start < end_date:
                blocks.append(
                    ("fertile", CalendarEvent(start=fertile_start, end=fertile_end, summary="Plodné dny"))
                )

        cycle_start += timedelta(days=cycle_length)

    return blocks


def _pause_blocks(
    pack_start: date,
    pack_size: int,
    pause_days: int,
    start_date: date,
    end_date: date,
) -> list[tuple[str, CalendarEvent]]:
    """Predicted pack-pause (placebo) blocks covering [start_date, end_date]."""
    if pause_days <= 0:
        return []

    blocks: list[tuple[str, CalendarEvent]] = []
    total = pm.pack_cycle_length(pack_size, pause_days)
    lower = start_date - timedelta(days=total)
    first_cycle_start = pack_start + timedelta(days=((lower - pack_start).days // total) * total)

    cycle_start = first_cycle_start
    while cycle_start <= end_date:
        pause_start = cycle_start + timedelta(days=pack_size)
        pause_end = cycle_start + timedelta(days=total)
        if pause_end > start_date and pause_start < end_date:
            blocks.append(
                (
                    "pause",
                    CalendarEvent(start=pause_start, end=pause_end, summary="Pauza balení (bez tablet)"),
                )
            )
        cycle_start += timedelta(days=total)

    return blocks


def _pill_log_events(
    pill_log: dict[str, dict[str, Any]],
    reminder_time: time,
    start_date: date,
    end_date: date,
) -> list[CalendarEvent]:
    """One single-day event per *logged* pill_log entry - never guessed."""
    events: list[CalendarEvent] = []
    for date_str, entry in pill_log.items():
        log_date = date.fromisoformat(date_str)
        if not (start_date <= log_date < end_date):
            continue

        status = entry["status"]
        summary = "💊 Vzato" if status == "taken" else "💊 Vynecháno"
        description = None
        logged_at = entry.get("logged_at")
        if logged_at:
            delay = pm.delay_minutes(datetime.fromisoformat(logged_at), log_date, reminder_time)
            reminder_str = reminder_time.strftime("%H:%M")
            if delay > 0:
                description = f"Potvrzeno {delay} min po připomínce ({reminder_str})."
            elif delay < 0:
                description = f"Potvrzeno {-delay} min před připomínkou ({reminder_str})."
            else:
                description = f"Potvrzeno přesně v čase připomínky ({reminder_str})."

        events.append(
            CalendarEvent(
                start=log_date,
                end=log_date + timedelta(days=1),
                summary=summary,
                description=description,
            )
        )
    return events


def _sort_events(events: list[CalendarEvent]) -> list[CalendarEvent]:
    events.sort(key=lambda e: e.start if isinstance(e.start, date) else e.start.date())
    return events


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Perioder calendars for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            PerioderCalendar(entry, data),
            PerioderSharedCalendar(entry, data),
            PerioderCategoryCalendar(entry, data, "period_calendar", "period"),
            PerioderCategoryCalendar(entry, data, "fertile_calendar", "fertile"),
            PerioderCategoryCalendar(entry, data, "pms_calendar", "pms"),
            PerioderCategoryCalendar(entry, data, "pause_calendar", "pause"),
            PerioderPillCalendar(entry, data),
        ]
    )


class PerioderCalendar(CalendarEntity):
    """Detailed calendar: predicted period/fertile blocks + logged contraception events."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "cycle_calendar"
        self.entity_id = f"calendar.{slugify(entry.title)}_cycle_calendar"
        self._attr_unique_id = f"{entry.entry_id}_cycle_calendar"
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
    def event(self) -> CalendarEvent | None:
        """Current or next event, looked up over roughly the next year."""
        today = local_today()
        events = self._events_between(today, today + timedelta(days=400))
        return events[0] if events else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return self._events_between(start_date.date(), end_date.date())

    def _events_between(self, start_date: date, end_date: date) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        settings = get_settings(self._entry)
        contraception = self._data.contraception

        last_start = self._data.last_period_start
        if last_start is not None:
            events.extend(
                event
                for _kind, event in _period_and_fertile_blocks(
                    last_start,
                    effective_cycle_length(self._entry, self._data),
                    effective_period_duration(self._entry, self._data),
                    settings["pms_window_days"],
                    start_date,
                    end_date,
                    real_period_end=self._data.last_period_end,
                    emit_fertile=not ovulation_suppressed(self._entry, self._data),
                )
            )

        if contraception["active"] and contraception["pack_start_date"]:
            pack_start = date.fromisoformat(contraception["pack_start_date"])
            events.extend(
                event
                for _kind, event in _pause_blocks(
                    pack_start, settings["pack_size"], settings["pause_days"], start_date, end_date
                )
            )

        reminder_time = time.fromisoformat(settings["reminder_time"])
        events.extend(_pill_log_events(contraception["pill_log"], reminder_time, start_date, end_date))

        return _sort_events(events)


class PerioderSharedCalendar(CalendarEntity):
    """Shared calendar: generic "sensitive period" blocks, no detail, no pill data.

    Only the block *kinds* listed in the `shared_calendar_categories` setting
    show up at all, and every one of them is relabeled to the same generic
    summary with no description - the point is a family/shared calendar
    knowing "something's going on", not what.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "shared_calendar"
        self.entity_id = f"calendar.{slugify(entry.title)}_shared_calendar"
        self._attr_unique_id = f"{entry.entry_id}_shared_calendar"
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
    def event(self) -> CalendarEvent | None:
        today = local_today()
        events = self._events_between(today, today + timedelta(days=400))
        return events[0] if events else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return self._events_between(start_date.date(), end_date.date())

    def _events_between(self, start_date: date, end_date: date) -> list[CalendarEvent]:
        settings = get_settings(self._entry)
        enabled = set(settings["shared_calendar_categories"])
        blocks: list[tuple[str, CalendarEvent]] = []

        last_start = self._data.last_period_start
        if last_start is not None and (
            SHARED_CALENDAR_PMS in enabled
            or SHARED_CALENDAR_PERIOD in enabled
            or SHARED_CALENDAR_FERTILE in enabled
        ):
            blocks.extend(
                _period_and_fertile_blocks(
                    last_start,
                    effective_cycle_length(self._entry, self._data),
                    effective_period_duration(self._entry, self._data),
                    settings["pms_window_days"],
                    start_date,
                    end_date,
                    real_period_end=self._data.last_period_end,
                    emit_fertile=not ovulation_suppressed(self._entry, self._data),
                )
            )

        contraception = self._data.contraception
        if (
            SHARED_CALENDAR_PAUSE in enabled
            and contraception["active"]
            and contraception["pack_start_date"]
        ):
            pack_start = date.fromisoformat(contraception["pack_start_date"])
            blocks.extend(
                _pause_blocks(pack_start, settings["pack_size"], settings["pause_days"], start_date, end_date)
            )

        kind_to_category = {
            "pms": SHARED_CALENDAR_PMS,
            "period": SHARED_CALENDAR_PERIOD,
            "fertile": SHARED_CALENDAR_FERTILE,
            "pause": SHARED_CALENDAR_PAUSE,
        }
        events = [
            CalendarEvent(start=event.start, end=event.end, summary="Citlivé období")
            for kind, event in blocks
            if kind_to_category[kind] in enabled
        ]

        return _sort_events(events)


class PerioderPillCalendar(CalendarEntity):
    """Only the *logged* pill_log entries (taken/missed), no blocks at all.

    Same events as the pill_log part of `PerioderCalendar`, split onto its
    own entity precisely so it can be viewed (or toggled on) without any
    period/fertile/pms/pause block competing for the same day cell - see
    the "pill_calendar" note in the module docstring.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "pill_calendar"
        self.entity_id = f"calendar.{slugify(entry.title)}_pill_calendar"
        self._attr_unique_id = f"{entry.entry_id}_pill_calendar"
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
    def event(self) -> CalendarEvent | None:
        today = local_today()
        events = self._events_between(today, today + timedelta(days=400))
        return events[0] if events else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return self._events_between(start_date.date(), end_date.date())

    def _events_between(self, start_date: date, end_date: date) -> list[CalendarEvent]:
        settings = get_settings(self._entry)
        reminder_time = time.fromisoformat(settings["reminder_time"])
        events = _pill_log_events(self._data.contraception["pill_log"], reminder_time, start_date, end_date)
        return _sort_events(events)


class PerioderCategoryCalendar(CalendarEntity):
    """One block *kind* only ("period"/"fertile"/"pms"/"pause"), own entity.

    Exists purely so a Lovelace calendar card can list several of these
    together with a distinct `color:` per entity - see module docstring.
    Same predicted-block math as `PerioderCalendar`, just filtered to one
    `kind`, with no pill_log events (those stay on `cycle_calendar` only).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData, key: str, kind: str) -> None:
        self._entry = entry
        self._data = data
        self._kind = kind
        self._attr_translation_key = key
        self.entity_id = f"calendar.{slugify(entry.title)}_{key}"
        self._attr_unique_id = f"{entry.entry_id}_{key}"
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
    def event(self) -> CalendarEvent | None:
        today = local_today()
        events = self._events_between(today, today + timedelta(days=400))
        return events[0] if events else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return self._events_between(start_date.date(), end_date.date())

    def _events_between(self, start_date: date, end_date: date) -> list[CalendarEvent]:
        settings = get_settings(self._entry)

        if self._kind == "pause":
            contraception = self._data.contraception
            if not (contraception["active"] and contraception["pack_start_date"]):
                return []
            pack_start = date.fromisoformat(contraception["pack_start_date"])
            events = [
                event
                for _kind, event in _pause_blocks(
                    pack_start, settings["pack_size"], settings["pause_days"], start_date, end_date
                )
            ]
            return _sort_events(events)

        last_start = self._data.last_period_start
        if last_start is None:
            return []
        events = [
            event
            for kind, event in _period_and_fertile_blocks(
                last_start,
                effective_cycle_length(self._entry, self._data),
                effective_period_duration(self._entry, self._data),
                settings["pms_window_days"],
                start_date,
                end_date,
                real_period_end=self._data.last_period_end,
                emit_fertile=not ovulation_suppressed(self._entry, self._data),
            )
            if kind == self._kind
        ]
        return _sort_events(events)
