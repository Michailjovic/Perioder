"""Storage layer for Perioder - runtime state only.

Deliberately does NOT hold settings or supporters: those are "declarative
config" the admin sets via Config/Options Flow and belong in the config
entry's data/options (see settings.py), which Home Assistant already
persists and which OptionsFlowWithReload keeps in sync automatically.

This Store instead holds things that change through services/automations
between config changes: the last period start date, a manual PMS override,
contraception pack state, and symptom history. One Store per config entry
(one cycle owner), isolated by entry_id.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, TypedDict, cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from . import cycle_math as cm
from .const import STORAGE_KEY_PREFIX, STORAGE_VERSION
from .time_util import local_now

_LOGGER = logging.getLogger(__name__)


class PillLogEntry(TypedDict):
    status: str  # "taken" | "missed"
    logged_at: str | None  # full isoformat datetime of the confirmation, if known


class ContraceptionState(TypedDict):
    """Current contraception pack state."""

    active: bool
    pack_start_date: str | None
    pill_log: dict[str, PillLogEntry]  # date_str -> {"status", "logged_at"}
    skip_pack_for: str | None  # M8 - cycle key (current_pack_start().isoformat()) being skipped
    # M8, v0.9.39 - sticky "the WAIT_RESTART question is still open" flag.
    # NOT derivable from pack_start_date/day_in_pack alone: day_in_pack()
    # wraps back to day 1 the day after WAIT_RESTART naturally triggers
    # (day == pack_size + pause_days is the LAST possible day value before
    # the modulo wraps), regardless of whether a new pack was actually
    # started - see pack_state.py's evaluate() docstring for the same
    # point. Set True the first time WAIT_RESTART is asked; only
    # "Začala jsem" (async_start_new_pack()) clears it, so the question
    # keeps being asked for as many days as it takes, even once the raw
    # pack math has silently moved on to what it thinks is a new pack.
    awaiting_restart: bool
    # M8 phase C (v0.9.40) - the last date confirmed via
    # date.*_log_pill_for_date specifically, so that entity can read back
    # "the last thing I picked" the way every other settable entity does -
    # NOT the same as "the most recent taken pill_log entry" (that's also
    # written by the ordinary daily confirm button/actions, which aren't
    # this control).
    last_logged_for_date: str | None
    # M8, v0.10.0 - the calendar date `awaiting_restart` FIRST became true
    # this cycle (never re-stamped while it stays true) - what finally
    # makes the "long pause" blocker/watchdog's over-long-pause branch
    # computable (pack_state.py's evaluate()/assess_watchdog() docstrings).
    # Cleared alongside `awaiting_restart` by `async_start_new_pack()`.
    awaiting_restart_since: str | None
    # v0.12.0 - every logged pack start, oldest first. `pack_start_date` is
    # overwritten by each new pack, so without this the calendar could only
    # guess where the previous packs (and their pauses) really were.
    pack_starts: list[str]


class NotificationState(TypedDict):
    """Runtime state for the M4 notification engine (__init__.py's tick + notifications.py).

    Not settings (those live in the config entry, see settings.py) - this is
    "where things stand right now" bookkeeping so the periodic tick knows
    what it has already sent today and doesn't repeat/spam.
    """

    paused: bool  # perioder.pause_notifications / switch.pause_notifications
    last_reminder_date: str | None  # date the initial daily reminder was last sent
    escalation_count: int  # escalations sent so far for the current missed dose
    last_escalation_at: str | None  # isoformat datetime of the last escalation sent
    restock_notified_for: str | None  # start date of the pack+pause cycle already notified about restock
    low_stock_notified: bool  # already warned about pills_in_stock being low (v0.8.0)
    # v0.10.1 - "is a push of this kind currently SHOWING on a phone", which is
    # deliberately NOT the same thing as the dedup flags above. Setting
    # number.*_pills_in_stock re-arms `low_stock_notified` (see
    # async_set_pills_in_stock) while the old push is still sitting in the
    # shade, so one flag cannot answer both "may I send again?" and "is there
    # something to clear?". These two answer the second question.
    restock_notification_active: bool
    low_stock_notification_active: bool
    snoozed_until: str | None  # isoformat datetime; reminder/escalation muted until then (v0.8.0)
    # v0.9.29 - dedup keys for the cycle transition notifications (see
    # __init__.py's _async_check_cycle_notifications()). Same
    # "keyed to a value that changes every cycle, not the raw setting"
    # pattern as restock_notified_for above - period/pms are keyed to that
    # cycle's predicted next_period_date, fertility to that cycle's own
    # last_period_start (see cycle_math.fertile_window_dates()).
    period_notified_for: str | None  # "blížící se perioda" heads-up already sent for this next_period_date
    pms_notified_for: str | None  # PMS-window-start notice already sent for this next_period_date
    fertility_notified_for: str | None  # fertile-window-start notice already sent for this last_period_start
    # M8 (2026-08-31 pack-drift incident) - see IMPLEMENTATION-BRIEF.md /
    # NOTIFICATION-LOGIC-PLAN.md. All dedup-keyed to a value that moves
    # forward each cycle on its own (current_pack_start()/last_period_start),
    # never to the raw pack_start_date - same pattern as restock_notified_for.
    pack_start_notified_for: str | None
    ask_period_notified_on: str | None  # ISO date, re-asked daily until answered
    wait_restart_notified_on: str | None  # ISO date, re-asked daily until answered
    stock_check_notified_for: str | None
    drift_notified_for: str | None
    drift_dismissed_for: str | None
    long_pause_notified_for: str | None
    watchdog_notified_on: str | None  # ISO date
    notify_failures: int  # consecutive failed owner notify.mobile_app_* sends - invariant I5
    # M8 phase C (v0.9.40) - the catch-up prompt (PARAMETERS-AND-UI.md 4.2b),
    # dedup-keyed to the newest unconfirmed pill day it covers (like
    # restock_notified_for, this moves forward on its own as days get
    # confirmed/cleared, so a fresh gap always re-triggers it).
    catchup_notified_for: str | None


class PerioderStorageData(TypedDict):
    version: int
    last_period_start: str | None
    last_period_end: str | None  # real, logged end of the current/most recent period (v0.9.0)
    # M8 - provenance of last_period_start. Only a "confirmed" value may
    # feed drift signal D2 (pack_state.assess_drift()) - an "assumed" value
    # (an unanswered ASK_PERIOD closing itself, see storage's
    # async_set_last_period_start()) must never be allowed to validate the
    # very model it was derived from. See perioder-pack-drift-incident.md.
    last_period_start_source: str  # "confirmed" | "assumed"
    last_confirmed_period_start: str | None  # never overwritten by an assumed value
    pms_override: bool | None
    contraception: ContraceptionState
    symptoms: dict[str, str]  # symptom -> iso timestamp of the most recent log
    symptom_log: list[dict[str, str]]  # full history: [{"symptom", "logged_at"}]
    notifications: NotificationState
    pills_in_stock: int  # physical tablets at home right now (v0.8.0)
    # M8, v0.10.0 - rolling window of observed period durations (days,
    # inclusive of both ends), one sample per volunteered start/end pair -
    # see `async_set_last_period_end()`'s docstring and
    # `settings.effective_period_duration()`.
    period_duration_samples: list[int]
    # v0.12.0 - every CONFIRMED period, start -> last day (None = not logged).
    # Lets the calendar tell what was observed from what is only projected;
    # `last_period_start` alone forgets each period once the next one starts.
    # Never holds an "assumed" start, same rule as last_confirmed_period_start.
    period_history: dict[str, str | None]


def _default_contraception() -> ContraceptionState:
    return {
        "active": False,
        "pack_start_date": None,
        "pill_log": {},
        "skip_pack_for": None,
        "awaiting_restart": False,
        "last_logged_for_date": None,
        "awaiting_restart_since": None,
        "pack_starts": [],
    }


def _default_notifications() -> NotificationState:
    return {
        "paused": False,
        "last_reminder_date": None,
        "escalation_count": 0,
        "last_escalation_at": None,
        "restock_notified_for": None,
        "low_stock_notified": False,
        "restock_notification_active": False,
        "low_stock_notification_active": False,
        "snoozed_until": None,
        "period_notified_for": None,
        "pms_notified_for": None,
        "fertility_notified_for": None,
        "pack_start_notified_for": None,
        "ask_period_notified_on": None,
        "wait_restart_notified_on": None,
        "stock_check_notified_for": None,
        "drift_notified_for": None,
        "drift_dismissed_for": None,
        "long_pause_notified_for": None,
        "watchdog_notified_on": None,
        "notify_failures": 0,
        "catchup_notified_for": None,
    }


def _default_data() -> PerioderStorageData:
    return {
        "version": STORAGE_VERSION,
        "last_period_start": None,
        "last_period_end": None,
        "last_period_start_source": "confirmed",
        "last_confirmed_period_start": None,
        "pms_override": None,
        "contraception": _default_contraception(),
        "symptoms": {},
        "symptom_log": [],
        "notifications": _default_notifications(),
        "pills_in_stock": 0,
        "period_duration_samples": [],
        "period_history": {},
    }


class PerioderData:
    """Manages persisted runtime data for a single Perioder config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.hass = hass
        self.store: Store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY_PREFIX}_{entry_id}")
        self.data: PerioderStorageData | None = None
        self._listeners: list[Any] = []
        # Set by __init__.py's async_setup_entry once the notification
        # engine's scheduler exists (v0.9.21) - a zero-arg async callable
        # that re-checks and immediately reschedules it, for entities that
        # write straight to entry.options without going through Options
        # Flow's reload (time.py's reminder-time entity, select.py's
        # notification-intensity entity). Without this, changing those from
        # the cycle owner's own dashboard had no effect until whatever the
        # *previously* scheduled wake happened to be - which could be hours
        # away or after the moment that just got configured, silently
        # dropping the change. Deliberately NOT wired through
        # add_listener()/_notify_listeners() below: this same class's own
        # request_refresh() already calls _notify_listeners() on every
        # scheduler tick, which would immediately re-trigger a listener
        # calling back into the scheduler - a self-reentrant loop.
        self.async_request_reschedule: Any = None
        # Set by __init__.py's _async_update_debug_trace() after every
        # notification-engine run (v0.9.22) - read by
        # sensor.*_notification_debug (sensor.py). Empty until the first run
        # completes (normally within seconds of HA starting).
        self.debug_trace: dict[str, Any] = {}
        # v0.10.2 - bumped on every save, so callers can cache values derived
        # from this data (see sensor._evaluate_pack_state()) without having to
        # guess when they went stale.
        self.version: int = 0

    async def async_load(self) -> None:
        """Load data from storage, backfilling any keys missing from an older schema."""
        stored = await self.store.async_load()
        if stored is None:
            self.data = _default_data()
            await self.async_save()
            return

        data = cast(PerioderStorageData, stored)
        # v0.12.0 - start both histories from the one entry older versions
        # kept. Before the backfill below, and only while the key is missing:
        # a record removed later must not come back on the next restart.
        if "period_history" not in data:
            last_start = data.get("last_period_start")
            confirmed = data.get("last_confirmed_period_start")
            if confirmed is None and data.get("last_period_start_source", "confirmed") == "confirmed":
                confirmed = last_start
            end = data.get("last_period_end") if confirmed == last_start else None
            data["period_history"] = {confirmed: end} if confirmed else {}
        if "pack_starts" not in data["contraception"]:
            pack_start = data["contraception"].get("pack_start_date")
            data["contraception"]["pack_starts"] = [pack_start] if pack_start else []
        defaults = _default_data()
        for key, value in defaults.items():
            data.setdefault(key, value)
        for key, value in defaults["contraception"].items():
            data["contraception"].setdefault(key, value)
        for key, value in defaults["notifications"].items():
            data["notifications"].setdefault(key, value)

        # v0.2.0 stored pill_log values as a plain "taken"/"missed" string;
        # v0.3.0 needs the confirmation time too (to show delay vs.
        # reminder_time in the calendar), so normalize old entries in place.
        pill_log = data["contraception"]["pill_log"]
        for log_date, entry in list(pill_log.items()):
            if isinstance(entry, str):
                pill_log[log_date] = {"status": entry, "logged_at": None}

        self.data = data

    async def async_save(self) -> None:
        if self.data is not None:
            await self.store.async_save(self.data)
            self.version += 1
            self._notify_listeners()

    async def async_remove(self) -> None:
        """Delete the stored file for good (v0.12.0) - the entry was removed."""
        await self.store.async_remove()

    def add_listener(self, listener: Any) -> Any:
        """Register a callback to run whenever stored data changes. Returns an unsubscribe function."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify_listeners(self) -> None:
        for listener in self._listeners:
            listener()

    def request_refresh(self) -> None:
        """Ask all entities bound to this entry to recompute now, without changing data.

        Used for the periodic tick in __init__.py so time-only changes (e.g. the
        cycle day rolling over at midnight) show up without waiting for the next
        service call.
        """
        self._notify_listeners()

    # -- cycle ----------------------------------------------------------

    @property
    def last_period_start(self) -> date | None:
        if self.data and self.data["last_period_start"]:
            return date.fromisoformat(self.data["last_period_start"])
        return None

    async def async_set_last_period_start(self, value: date, source: str = "confirmed") -> None:
        """Log a new period start - and with it, a new cycle.

        Resets `pms_override` back to automatic (`None`): the override is
        documented as being *per cycle* (ANALYZA-A-ROADMAP.md section 2.2 -
        "protože to nemusí platit každý měsíc stejně"), so carrying last
        cycle's manual on/off across into a brand new one would silently
        contradict that. Found while reviewing PMS-override-across-cycles
        as an M7 edge case - this was a real gap, not a hypothetical one.

        Also resets `last_period_end` (v0.9.0) - the confirmed end date is
        just as much a per-cycle fact as the override, so a new period
        starting means last cycle's confirmed end no longer applies to
        anything going forward.

        `source` (M8, default "confirmed") - existing callers (the service,
        date.py) don't pass this and so keep writing confirmed values,
        which also update `last_confirmed_period_start`. Only the M8
        ASK_PERIOD flow's "closes as assumed" path passes
        `source="assumed"` - that value feeds the calendar/cycle sensors
        like any other, but must NEVER update `last_confirmed_period_start`
        - a prediction must not be allowed to validate the model it came
        from (drift signal D2, pack_state.assess_drift()). See
        perioder-pack-drift-incident.md.
        """
        if self.data:
            self.data["last_period_start"] = value.isoformat()
            self.data["last_period_start_source"] = source
            if source == "confirmed":
                self.data["last_confirmed_period_start"] = value.isoformat()
                history = self.data["period_history"]
                for corrected in cm.superseded_starts(history, value):
                    del history[corrected]
                history[value.isoformat()] = None
                # v0.10.2 (#14): only a CONFIRMED new cycle clears these.
                # They used to be wiped unconditionally, so the silent
                # once-a-cycle "assumed" write - which the user never sees
                # and never asked for - deleted a hand-logged period end and
                # a hand-set PMS override without any signal. A prediction
                # must not destroy an observation.
                self.data["last_period_end"] = None
                self.data["pms_override"] = None
            await self.async_save()

    @property
    def last_period_start_source(self) -> str:
        return self.data.get("last_period_start_source", "confirmed") if self.data else "confirmed"

    @property
    def last_confirmed_period_start(self) -> date | None:
        if self.data and self.data.get("last_confirmed_period_start"):
            return date.fromisoformat(self.data["last_confirmed_period_start"])
        return None

    @property
    def last_period_end(self) -> date | None:
        if self.data and self.data.get("last_period_end"):
            return date.fromisoformat(self.data["last_period_end"])
        return None

    async def async_set_last_period_end(self, value: date) -> None:
        """Log the real (confirmed) end date of the current/most recent
        period - the last day bleeding was actually present, inclusive.
        Lets the calendar show the real span instead of just the
        `period_duration` estimate for that one cycle (v0.9.0).

        M8, v0.10.0: when a `last_period_start` is also known and doesn't
        postdate this end, records one `period_duration_samples` observation
        (inclusive day count) - see `settings.effective_period_duration()`
        for how these get turned into a learned duration. Capped to the
        most recent 6 samples (a handful of recent cycles, not a lifetime
        average that never adapts to a real change).
        """
        if self.data:
            self.data["last_period_end"] = value.isoformat()
            last_start_raw = self.data.get("last_period_start")
            if last_start_raw in self.data["period_history"]:
                self.data["period_history"][last_start_raw] = value.isoformat()
            if last_start_raw:
                last_start = date.fromisoformat(last_start_raw)
                if last_start <= value:
                    duration = (value - last_start).days + 1
                    samples = self.data.setdefault("period_duration_samples", [])
                    samples.append(duration)
                    del samples[:-6]
            await self.async_save()

    @property
    def period_history(self) -> dict[date, date | None]:
        """Confirmed periods, start -> last day or None (v0.12.0)."""
        raw = self.data["period_history"] if self.data else {}
        return {
            date.fromisoformat(start): date.fromisoformat(end) if end else None
            for start, end in raw.items()
        }

    async def async_remove_period_record(self, start: date) -> bool:
        """Delete a period logged by mistake (v0.12.0). False if there is none.

        Removing the most recent one makes the previous record the last
        period again, so the sensors and the calendar keep telling one story.
        """
        if not self.data or start.isoformat() not in self.data["period_history"]:
            return False
        history = self.data["period_history"]
        del history[start.isoformat()]
        previous = max(history, default=None)
        if self.data["last_confirmed_period_start"] == start.isoformat():
            self.data["last_confirmed_period_start"] = previous
        if self.data["last_period_start"] == start.isoformat():
            self.data["last_period_start"] = previous
            self.data["last_period_start_source"] = "confirmed"
            self.data["last_period_end"] = history[previous] if previous else None
        await self.async_save()
        return True

    @property
    def pms_override(self) -> bool | None:
        return self.data.get("pms_override") if self.data else None

    async def async_set_pms_override(self, value: bool | None) -> None:
        if self.data:
            self.data["pms_override"] = value
            await self.async_save()

    # -- contraception ------------------------------------------------------

    @property
    def contraception(self) -> ContraceptionState:
        return self.data["contraception"] if self.data else _default_contraception()

    async def async_set_contraception_active(self, active: bool) -> None:
        if self.data:
            self.data["contraception"]["active"] = active
            await self.async_save()

    def _set_pack_start(self, start_date: date) -> None:
        contraception = self.data["contraception"]
        contraception["pack_start_date"] = start_date.isoformat()
        corrected = cm.superseded_starts(contraception["pack_starts"], start_date)
        contraception["pack_starts"] = sorted(
            {*contraception["pack_starts"]} - {*corrected} | {start_date.isoformat()}
        )

    async def async_start_new_pack(self, start_date: date) -> None:
        """Also clears `awaiting_restart`/`awaiting_restart_since` (M8,
        v0.9.39/v0.10.0) - a new pack starting is exactly the event that
        question exists to catch, so a fresh WAIT_RESTART must be free to
        fire again next cycle rather than staying permanently "already
        asked".
        """
        if not self.data:
            return
        self._set_pack_start(start_date)
        self.data["contraception"]["active"] = True
        self.data["contraception"]["awaiting_restart"] = False
        self.data["contraception"]["awaiting_restart_since"] = None
        await self.async_save()

    async def async_set_awaiting_restart(self, value: bool, *, since: date | None = None) -> None:
        """`since` (M8, v0.10.0) - pass the date `awaiting_restart` is
        FIRST becoming true (only meaningful when `value=True`); ignored
        when it was already true, so the timestamp never gets bumped
        forward on a later call that just re-confirms the same open
        question - see `ContraceptionState.awaiting_restart_since`.
        """
        if not self.data:
            return
        contraception = self.data["contraception"]
        already_true = contraception.get("awaiting_restart", False)
        contraception["awaiting_restart"] = value
        if value and not already_true and since is not None:
            contraception["awaiting_restart_since"] = since.isoformat()
        elif not value:
            contraception["awaiting_restart_since"] = None
        await self.async_save()

    async def async_set_skip_pack_for(self, cycle_key: str | None) -> None:
        """`switch.*_skip_current_pack` (M8 phase C, NOTIFICATION-LOGIC-PLAN.md
        6.5) - `cycle_key` is `pill_math.current_pack_start(...).isoformat()`
        for the cycle being skipped, never a plain bool, so the switch
        self-clears the moment the pack cycle rolls over (the stored value
        just stops matching the new cycle's own key - see
        `pack_state.evaluate()`'s `skipped` check). Turning the switch back
        off explicitly (mid-cycle, changing her mind) passes `None` here
        directly, same effect.
        """
        if self.data:
            self.data["contraception"]["skip_pack_for"] = cycle_key
            await self.async_save()

    async def async_log_pill_taken(self, log_date: date) -> None:
        """Confirm a dose taken - and, the first time for this date, take one
        tablet off `pills_in_stock` (v0.8.0). Re-confirming the same date
        (e.g. a double tap) does not decrement a second time; a date that was
        previously "missed" and now gets confirmed still decrements once,
        since that tablet genuinely was taken from stock.

        v0.9.7: confirming a dose while tracking isn't active yet is treated
        as "yes, I'm on this" and auto-activates it, so a logged pill can
        never again sit next to `contraception_active: off` (which is
        exactly what happened before this: `button.*_confirm_pill_taken`
        only ever wrote to `pill_log` and never touched `active`/
        `pack_start_date`, so tapping it repeatedly looked like nothing was
        happening). If no pack has ever been started, `pack_start_date`
        becomes `log_date`; if a pack already exists but tracking was merely
        paused, this just resumes it in place (same as
        `perioder.set_contraception_active(true)`) rather than restarting
        the pack. `button.*_start_new_pack` / `perioder.start_new_pack`
        still exist for explicitly (re)setting/backdating the pack start
        date - this is only the implicit, "I just took a pill" case.
        """
        if not self.data:
            return
        contraception = self.data["contraception"]
        if not contraception["active"]:
            contraception["active"] = True
            if contraception["pack_start_date"] is None:
                self._set_pack_start(log_date)
        log_key = log_date.isoformat()
        previous = contraception["pill_log"].get(log_key)
        already_taken = previous is not None and previous["status"] == "taken"
        contraception["pill_log"][log_key] = {
            "status": "taken",
            "logged_at": local_now().isoformat(),
        }
        if not already_taken:
            self.data["pills_in_stock"] = max(0, self.data.get("pills_in_stock", 0) - 1)
        await self.async_save()

    async def async_log_pill_missed(self, log_date: date) -> None:
        if self.data:
            self.data["contraception"]["pill_log"][log_date.isoformat()] = {
                "status": "missed",
                "logged_at": local_now().isoformat(),
            }
            await self.async_save()

    async def async_undo_pill_taken(self, log_date: date) -> None:
        """M8 phase C (v0.9.40, PARAMETERS-AND-UI.md 4.4) - delete a
        `pill_log` entry entirely and give the stock decrement back if it
        was "taken" (a "missed" entry never touched stock, so undoing one
        of those is a plain delete). Backs both `button.*_undo_pill_today`
        and `perioder.undo_pill_taken`. A no-op if nothing was logged for
        that date.
        """
        if not self.data:
            return
        entry = self.data["contraception"]["pill_log"].pop(log_date.isoformat(), None)
        if entry is not None and entry.get("status") == "taken":
            self.data["pills_in_stock"] = self.data.get("pills_in_stock", 0) + 1
        await self.async_save()

    async def async_set_last_logged_for_date(self, value: date) -> None:
        """Bookkeeping only for `date.*_log_pill_for_date`'s own read-back -
        see `ContraceptionState.last_logged_for_date`'s docstring.
        """
        if self.data:
            self.data["contraception"]["last_logged_for_date"] = value.isoformat()
            await self.async_save()

    async def async_set_pill_log_range(
        self, start_date: date, end_date: date, status: str, adjust_stock: bool = False
    ) -> None:
        """`perioder.set_pill_log_range` (M8 phase C, PARAMETERS-AND-UI.md
        5.1) - admin bulk repair of a date range, inclusive on both ends.

        `status` is "taken" / "missed" / "cleared" - "cleared" removes the
        entries entirely rather than guessing, the honest record for days
        nobody actually knows about (see the service docs). Every
        taken/missed entry written here gets `logged_at: None` - these are
        reconstructions, not observations, and `pill_math.delay_minutes()`
        must never invent a delay for one (audited: `sensor.py`'s
        `ContraceptionStatusSensor.extra_state_attributes` and `calendar.py`
        both already guard on `logged_at` being `None`).

        `adjust_stock` defaults to `False` - only touches
        `pills_in_stock` for the *transition* into/out of "taken" for each
        date (idempotent, same reasoning as `async_log_pill_taken()`), never
        a blanket decrement across the whole range. Bulk-correcting 21
        tablets because of one historical fix is almost never intended
        (PARAMETERS-AND-UI.md 5.1) - the admin sets the real shelf count
        separately via `number.*_pills_in_stock` afterwards.
        """
        if not self.data:
            return
        pill_log = self.data["contraception"]["pill_log"]
        stock_delta = 0
        day = start_date
        while day <= end_date:
            key = day.isoformat()
            previous = pill_log.get(key)
            was_taken = previous is not None and previous.get("status") == "taken"
            if status == "cleared":
                if key in pill_log:
                    del pill_log[key]
                if adjust_stock and was_taken:
                    stock_delta += 1
            else:
                pill_log[key] = {"status": status, "logged_at": None}
                is_taken = status == "taken"
                if adjust_stock and is_taken and not was_taken:
                    stock_delta -= 1
                elif adjust_stock and not is_taken and was_taken:
                    stock_delta += 1
            day += timedelta(days=1)
        if stock_delta:
            self.data["pills_in_stock"] = max(0, self.data.get("pills_in_stock", 0) + stock_delta)
        await self.async_save()

    # -- pill stock (v0.8.0) --------------------------------------------------

    @property
    def pills_in_stock(self) -> int:
        return self.data.get("pills_in_stock", 0) if self.data else 0

    async def async_set_pills_in_stock(self, value: int) -> None:
        """Set the physical pill count directly (restocking after a purchase,
        or correcting drift). Re-arms the low-stock warning: whatever the new
        count is, the admin just deliberately confirmed it, so it's fair to
        warn again later if it drops back below the threshold.
        """
        if self.data:
            self.data["pills_in_stock"] = max(0, value)
            self.data["notifications"]["low_stock_notified"] = False
            await self.async_save()

    # -- symptoms -----------------------------------------------------------

    @property
    def symptoms(self) -> dict[str, str]:
        return self.data.get("symptoms", {}) if self.data else {}

    @property
    def symptom_log(self) -> list[dict[str, str]]:
        """Full symptom history: [{"symptom", "logged_at"}, ...], oldest first."""
        return self.data.get("symptom_log", []) if self.data else []

    async def async_log_symptom(self, symptom: str) -> None:
        if self.data:
            now = local_now().isoformat()
            self.data["symptoms"][symptom] = now
            self.data.setdefault("symptom_log", []).append({"symptom": symptom, "logged_at": now})
            await self.async_save()

    # -- notifications (M4) --------------------------------------------------

    @property
    def notifications(self) -> NotificationState:
        return self.data["notifications"] if self.data else _default_notifications()

    async def async_set_notifications_paused(self, paused: bool) -> None:
        if self.data:
            self.data["notifications"]["paused"] = paused
            await self.async_save()

    async def async_mark_reminder_sent(self, log_date: date) -> None:
        """Record that today's initial reminder went out, resetting escalation
        counters and any leftover snooze from a previous day (v0.8.0) - a
        snooze is only meant to delay *today's* nag, not bleed into tomorrow.
        """
        if self.data:
            self.data["notifications"]["last_reminder_date"] = log_date.isoformat()
            self.data["notifications"]["escalation_count"] = 0
            self.data["notifications"]["last_escalation_at"] = None
            self.data["notifications"]["snoozed_until"] = None
            await self.async_save()

    async def async_mark_escalation_sent(self, when: datetime) -> None:
        if self.data:
            self.data["notifications"]["escalation_count"] += 1
            self.data["notifications"]["last_escalation_at"] = when.isoformat()
            await self.async_save()

    async def async_mark_restock_notified(self, cycle_start_date: str) -> None:
        """Record that the restock notice went out for the pack+pause cycle
        starting on `cycle_start_date` (see `pill_math.current_pack_start()`
        - NOT the stored `contraception.pack_start_date`, which never
        changes once set and would only ever dedupe the very first pack).
        """
        if self.data:
            self.data["notifications"]["restock_notified_for"] = cycle_start_date
            self.data["notifications"]["restock_notification_active"] = True
            await self.async_save()

    async def async_mark_long_pause_notified(self, cycle_start_date: str) -> None:
        """Record that the long-pause notice went out for this cycle
        (v0.10.2, #10). `long_pause_notified_for` existed since v0.10.0 but
        nothing ever wrote it, so the message only ever appeared as an
        attention blocker and never as a push.
        """
        if self.data:
            self.data["notifications"]["long_pause_notified_for"] = cycle_start_date
            await self.async_save()

    async def async_mark_low_stock_notified(self) -> None:
        if self.data:
            self.data["notifications"]["low_stock_notified"] = True
            self.data["notifications"]["low_stock_notification_active"] = True
            await self.async_save()

    async def async_mark_restock_notification_cleared(self) -> None:
        """The restock push has been dismissed - and re-arm the dedup key
        (v0.10.1). Safe to re-arm within the same cycle: `days_left` only
        decreases inside a pack, so once the send condition has gone false
        it cannot become true again before the cycle key itself changes.
        """
        if self.data:
            self.data["notifications"]["restock_notification_active"] = False
            self.data["notifications"]["restock_notified_for"] = None
            await self.async_save()

    async def async_mark_low_stock_notification_cleared(self) -> None:
        """The low-stock push has been dismissed (v0.10.1).

        Also clears `low_stock_notified`, which is what makes this a
        one-shot: the caller's pre-v0.10.1 self-heal branch keys off that
        flag, so leaving it set would re-clear on every single scheduler
        run forever. Stock is above the threshold whenever this runs, so
        re-arming the warning is the correct state anyway.
        """
        if self.data:
            self.data["notifications"]["low_stock_notification_active"] = False
            self.data["notifications"]["low_stock_notified"] = False
            await self.async_save()

    async def async_mark_period_notified(self, next_period_date_key: str) -> None:
        """Record that the "blížící se perioda" heads-up went out for the
        cycle whose predicted start is `next_period_date_key` (see
        cycle_math.next_period_date()) - v0.9.29.
        """
        if self.data:
            self.data["notifications"]["period_notified_for"] = next_period_date_key
            await self.async_save()

    async def async_mark_pms_notified(self, next_period_date_key: str) -> None:
        """Record that the PMS-window-start notice went out for the cycle
        whose predicted start is `next_period_date_key` - v0.9.29.
        """
        if self.data:
            self.data["notifications"]["pms_notified_for"] = next_period_date_key
            await self.async_save()

    async def async_mark_fertility_notified(self, last_period_start_key: str) -> None:
        """Record that the fertile-window-start notice went out for the
        cycle starting on `last_period_start_key` (see
        cycle_math.fertile_window_dates()) - v0.9.29.
        """
        if self.data:
            self.data["notifications"]["fertility_notified_for"] = last_period_start_key
            await self.async_save()

    async def async_mark_ask_period_notified(self, log_date: date) -> None:
        """M8, v0.9.39 - ASK_PERIOD is re-asked daily until answered, so
        this is dedup-keyed to the plain ISO date, not a cycle key (see
        pack_state.CONV_ASK_PERIOD / __init__.py's dispatch).
        """
        if self.data:
            self.data["notifications"]["ask_period_notified_on"] = log_date.isoformat()
            await self.async_save()

    async def async_mark_wait_restart_notified(self, log_date: date) -> None:
        """M8, v0.9.39 - see async_mark_ask_period_notified() above; same
        "re-asked daily until answered" dedup shape for WAIT_RESTART.
        """
        if self.data:
            self.data["notifications"]["wait_restart_notified_on"] = log_date.isoformat()
            await self.async_save()

    async def async_mark_stock_check_notified(self, cycle_start_date: str) -> None:
        """M8, v0.9.39 - the conditional "do you have the next pack" check
        (PARAMETERS-AND-UI.md 2.2/B5) is a one-shot per cycle, so this is
        keyed to `pill_math.current_pack_start()` like `restock_notified_for`
        - never the raw `pack_start_date`, see that method's docstring.
        """
        if self.data:
            self.data["notifications"]["stock_check_notified_for"] = cycle_start_date
            await self.async_save()

    async def async_mark_pack_start_notified(self, cycle_start_date: str) -> None:
        """M8 phase C (v0.9.40) - the one-shot "Nové balení začíná, vynechání
        skončilo." notice sent the moment a skipped pack's cycle rolls over
        into a new one (NOTIFICATION-LOGIC-PLAN.md 6.5). Keyed to the new
        cycle's own start date, same `current_pack_start()` pattern as
        every other per-cycle dedup here.
        """
        if self.data:
            self.data["notifications"]["pack_start_notified_for"] = cycle_start_date
            await self.async_save()

    async def async_mark_catchup_notified(self, newest_unconfirmed_date: str) -> None:
        """M8 phase C (v0.9.40) - the catch-up prompt (PARAMETERS-AND-UI.md
        4.2b), dedup-keyed to the newest unconfirmed pill day it covers.
        """
        if self.data:
            self.data["notifications"]["catchup_notified_for"] = newest_unconfirmed_date
            await self.async_save()

    async def async_mark_drift_notified(self, cycle_start_date: str) -> None:
        """M8 phase D (v0.10.0, NOTIFICATION-LOGIC-PLAN.md 6.6 rule 4) -
        dedup-keyed to the model's own current cycle start, same
        `current_pack_start()` pattern as every other per-cycle dedup here.
        """
        if self.data:
            self.data["notifications"]["drift_notified_for"] = cycle_start_date
            await self.async_save()

    async def async_set_drift_dismissed_for(self, cycle_start_date: str) -> None:
        """"Je to správně" (M8 phase D) - `pack_state.assess_drift()` won't
        propose anything again for this cycle once dismissed (see its
        `drift_dismissed_for` parameter); a genuinely new signal next cycle
        is a different `cycle_start_date` key, so it isn't silenced forever.
        """
        if self.data:
            self.data["notifications"]["drift_dismissed_for"] = cycle_start_date
            await self.async_save()

    async def async_mark_watchdog_notified(self, log_date: date) -> None:
        """M8 phase D (v0.10.0, NOTIFICATION-LOGIC-PLAN.md 6.4) - "fires at
        most once per `watchdog_days` window": the caller in __init__.py
        checks this date is at least `watchdog_days` old before firing
        again, rather than a plain "already asked today" dedup.
        """
        if self.data:
            self.data["notifications"]["watchdog_notified_on"] = log_date.isoformat()
            await self.async_save()

    async def async_mark_notify_result(self, success: bool) -> None:
        """Track consecutive owner-notify send failures (invariant I5, A7).

        Reset to 0 on a successful send; incremented on a failure (i.e. when
        `notifications._legacy_notify_service()` couldn't resolve a service
        for `owner_notify_device`). Read by notifications.py's failure
        tracker to raise/dismiss an admin-facing `persistent_notification`
        at >= 2 consecutive failures - this is the one invariant whose
        violation makes every other part of the notification engine
        invisible, since a send that silently no-ops still lets the debug
        trace report success for everything *around* it.
        """
        if not self.data:
            return
        current = self.data["notifications"].get("notify_failures", 0)
        if success:
            if current != 0:
                self.data["notifications"]["notify_failures"] = 0
                await self.async_save()
            return
        self.data["notifications"]["notify_failures"] = current + 1
        await self.async_save()

    async def async_snooze(self, until: datetime) -> None:
        """Postpone the reminder/escalation nag until `until` (v0.8.0) -
        triggered by tapping "Odložit" on the push notification itself.
        Does not touch escalation_count/pill_log: it's a pure delay, not a
        confirmation.
        """
        if self.data:
            self.data["notifications"]["snoozed_until"] = until.isoformat()
            await self.async_save()
