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

Deliberately does NOT invent an event for a future pill day, to avoid a wall
of one-event-per-day noise. A *past* pill day without a record is shown as
"Nepotvrzeno" (v0.12.0) - before, it looked exactly like a pause day.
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


# Marks a block nobody confirmed. The card draws anything carrying it hatched
# (`ESTIMATE` in frontend/perioder-calendar-card.js) - keep the two in step.
ESTIMATE = " (odhad)"


def _cycle_blocks(
    entry: ConfigEntry, data: PerioderData, start_date: date, end_date: date
) -> list[tuple[str, CalendarEvent]]:
    """PMS + period + fertile-window blocks covering [start_date, end_date).

    Returns (kind, event) pairs, kind in {"pms", "period", "fertile"}, so
    callers can filter and/or relabel per calendar (detailed vs. shared).

    v0.12.0: a period that was really logged (`PerioderData.period_history`)
    is told apart from a projected one, which carries `ESTIMATE` in its
    summary. A logged period with a logged end uses that real span; without
    one, its length is still the usual duration. The fertile window and PMS
    are never observed, so they are always estimates.

    The PMS block sits *before* the cycle's own period - the same window
    `binary_sensor.*_pms_active` uses. `pms_window_days` <= 0 disables it.

    The fertile blocks are dropped entirely while ovulation is suppressed
    (v0.11.0, M11): with contraception active the cycle length comes from the
    pack rhythm, so they would be days 10-17 of the *pack schedule* painted
    across the calendar as a fertile window. Suppression is a statement about
    now, so this drops them for every cycle shown.
    """
    last_start = data.last_period_start
    if last_start is None:
        return []
    cycle_length = effective_cycle_length(entry, data)
    period_duration = effective_period_duration(entry, data)
    pms_window_days = get_settings(entry)["pms_window_days"]
    emit_fertile = not ovulation_suppressed(entry, data)
    fertile_start_day, fertile_end_day = cm.fertile_window(cycle_length)
    history = data.period_history
    # An assumed start (nobody answered) can still have a logged end.
    ends = {last_start: data.last_period_end, **history}

    blocks: list[tuple[str, CalendarEvent]] = []

    def add(kind: str, first: date, last: date, summary: str) -> None:
        end = last + timedelta(days=1)
        if end > start_date and first < end_date:
            blocks.append((kind, CalendarEvent(start=first, end=end, summary=summary)))

    # Reach past both edges: a cycle starting before the range still has its
    # fertile window in it, and one starting after it still has its PMS there.
    for cycle_start, recorded in cm.cycle_starts(
        history,
        last_start,
        cycle_length,
        start_date - timedelta(days=cycle_length),
        end_date + timedelta(days=max(pms_window_days, 0)),
    ):
        if pms_window_days > 0:
            add("pms", *cm.pms_window(cycle_start, pms_window_days), "PMS" + ESTIMATE)

        real_end = ends.get(cycle_start)
        if real_end is not None and real_end >= cycle_start:
            add("period", cycle_start, real_end, "Perioda (potvrzený konec)")
        else:
            add(
                "period",
                cycle_start,
                cycle_start + timedelta(days=period_duration - 1),
                "Perioda" if recorded else "Perioda" + ESTIMATE,
            )

        if emit_fertile:
            add(
                "fertile",
                cycle_start + timedelta(days=fertile_start_day - 1),
                cycle_start + timedelta(days=fertile_end_day - 1),
                "Plodné dny" + ESTIMATE,
            )

    return blocks


def _pause_blocks(
    entry: ConfigEntry, data: PerioderData, start_date: date, end_date: date
) -> list[tuple[str, CalendarEvent]]:
    """Pack-pause (placebo) blocks covering [start_date, end_date).

    A coming pause is a plan, not a guess, so only pauses before the first
    logged pack are marked as an estimate.
    """
    if not data.contraception["active"]:
        return []
    settings = get_settings(entry)
    blocks: list[tuple[str, CalendarEvent]] = []
    for first, cycle_end, known in pm.pack_cycles(
        _pack_starts(data), settings["pack_size"], settings["pause_days"], start_date, end_date
    ):
        pause_start = first + timedelta(days=settings["pack_size"])
        if pause_start < cycle_end and cycle_end > start_date and pause_start < end_date:
            summary = "Pauza balení (bez tablet)" if known else "Pauza balení" + ESTIMATE
            blocks.append(("pause", CalendarEvent(start=pause_start, end=cycle_end, summary=summary)))
    return blocks


def _pack_starts(data: PerioderData) -> list[date]:
    return [date.fromisoformat(day) for day in data.contraception["pack_starts"]]


def _pill_events(
    entry: ConfigEntry, data: PerioderData, start_date: date, end_date: date
) -> list[CalendarEvent]:
    """Logged pill entries, plus past pill days without any (v0.12.0)."""
    settings = get_settings(entry)
    contraception = data.contraception
    events = _pill_log_events(
        contraception["pill_log"], time.fromisoformat(settings["reminder_time"]), start_date, end_date
    )
    if not contraception["active"]:
        return events
    awaiting_since = contraception["awaiting_restart_since"]
    events.extend(
        CalendarEvent(
            start=day,
            end=day + timedelta(days=1),
            summary="💊 Nepotvrzeno",
            description="Chybí záznam. Neznamená to, že tabletka nebyla vzata.",
        )
        for day in pm.unconfirmed_pill_days(
            pack_starts=_pack_starts(data),
            pack_size=settings["pack_size"],
            pause_days=settings["pause_days"],
            pill_log=contraception["pill_log"],
            start=start_date,
            end=end_date,
            today=local_today(),
            skip_pack_for=contraception["skip_pack_for"],
            awaiting_restart_since=date.fromisoformat(awaiting_since) if awaiting_since else None,
        )
    )
    return events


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
        blocks = _cycle_blocks(self._entry, self._data, start_date, end_date)
        blocks += _pause_blocks(self._entry, self._data, start_date, end_date)
        events = [event for _kind, event in blocks]
        events += _pill_events(self._entry, self._data, start_date, end_date)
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
        enabled = set(get_settings(self._entry)["shared_calendar_categories"])
        blocks = _cycle_blocks(self._entry, self._data, start_date, end_date)
        blocks += _pause_blocks(self._entry, self._data, start_date, end_date)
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
    """Only the pill entries (taken/missed/unconfirmed), no blocks at all.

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
        return _sort_events(_pill_events(self._entry, self._data, start_date, end_date))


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
        source = _pause_blocks if self._kind == "pause" else _cycle_blocks
        blocks = source(self._entry, self._data, start_date, end_date)
        return _sort_events([event for kind, event in blocks if kind == self._kind])
