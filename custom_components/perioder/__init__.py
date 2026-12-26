"""The Perioder integration.

v0.1.x covered the cycle/fertility/PMS foundation: read-only cycle sensors,
a settable `date` entity to log/backdate the period start, and a `select`
entity for the PMS override. v0.2.0 (M2) added the contraception core:
pack-day status, a "Confirm pill taken" button, and the matching services.
v0.3.0 (M3) closed out the cycle/fertility milestone: a `calendar` entity
predicting periods/fertile windows/pack-pauses and showing logged pill
confirmations (with delay vs. the reminder time), plus `update_settings` for
editing settings outside of Options Flow (automations/voice/NFC).

v0.4.0 (M4) adds the notification engine: the daily contraception
reminder + escalation to the cycle owner's own device (`owner_notify_device`),
a missed-dose notification to supporters subscribed to that category (with a
fertility-window heads-up folded in), a one-shot "pack running low" notice,
and `pause_notifications` (service + `switch.pause_notifications`) to mute
all of it without losing data. Scope note (closed in v0.9.29, see below):
only `missed_dose` and `contraception_restock` were wired up to actually
fire in the original M4 release - `pms`/`period`/`fertility` as
*transition-triggered* supporter notifications (vs. the fertility-window
mention folded into the missed-dose message) were intentionally left for a
follow-up.

v0.9.29 closes that scope note: `_async_check_cycle_notifications()` fires
three more one-shot-per-cycle supporter notifications - a "blížící se
perioda" heads-up (`period_heads_up_days` before the predicted start,
CATEGORY_PERIOD), and "just started" notices for the PMS window
(CATEGORY_PMS) and the fertile window (CATEGORY_FERTILITY). Deliberately
independent of `contraception.active` (unlike the contraception check
below) - the cycle itself is tracked regardless of contraception -  but
still respects `pause_notifications`, same as everything else here.

v0.8.0 adds a real pill-stock count (`number.*_pills_in_stock`, auto-decremented
per confirmed dose, see storage.py) with its own low-stock warning - separate
from the existing pack-days-remaining check, which is about the *current
pack* running out, not the physical supply at home - plus actionable buttons
("Vzal(a) jsem" / "Odložit") on the owner's reminder/escalation notifications,
handled here via a shared `mobile_app_notification_action` event listener.

Settings and supporters live in the config entry (data/options) and are
handled by config_flow.py + settings.py; this module only owns the runtime
Store (storage.py) for cycle/contraception/symptom state. Because the
options flow uses `OptionsFlowWithReload`, editing settings or supporters
reloads the entry automatically - there is no manual update listener here.

v0.9.30 adds `async_setup()` (below), which registers a bundled custom
Lovelace card (`perioder-calendar-card`, see `frontend/`) as a frontend
resource - a month-grid calendar with fixed per-category colors and an
always-visible pill-taken badge, replacing the built-in `type: calendar`
card's two unfixable limitations (auto-assigned colors, and a single-day
event losing to "+n more" behind multi-day blocks). See
CALENDAR-CARD-ADR.md for the full design history.
"""
from __future__ import annotations

import csv
import io
import logging

# `date` and `time` are aliased to `dt_date`/`dt_time` here - NOT cosmetic,
# do not "clean up" back to bare `date`/`time`. This package also has
# `date.py` and `time.py` submodules (the Platform.DATE / Platform.TIME
# entity files). The moment `hass.config_entries.async_forward_entry_setups()`
# imports either, Python's import machinery binds that submodule as the
# matching attribute on *this* package/module - silently overwriting
# whatever `from datetime import date`/`from datetime import time` bound
# here at import time. Every bare `date.today()`/`date.fromisoformat()` (or
# `time.fromisoformat()`/`time.min`) call after that point then breaks with
# `AttributeError: module '...perioder.date' has no attribute 'today'` (hit
# live 2026-08-07 for `date`, via start_new_pack; hit again live 2026-08-09
# for `time`, once Platform.TIME/`time.py` were added in v0.9.19 - same bug,
# same fix, just never applied to `time` until now since it didn't exist
# yet). Aliasing sidesteps it entirely since nothing here ever reads either
# clobbered name.
from datetime import date as dt_date
from datetime import datetime, timedelta
from datetime import time as dt_time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    EVENT_HOMEASSISTANT_STARTED,
    CoreState,
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from . import cycle_math as cm
from . import notifications, pack_state
from . import pill_math as pm
from .const import (
    ACTION_APPLY_DRIFT_PREFIX,
    ACTION_CATCHUP_ALL_MISSED_PREFIX,
    ACTION_CATCHUP_ALL_TAKEN_PREFIX,
    ACTION_CONFIRM_PILL_LATE_PREFIX,
    ACTION_CONFIRM_PILL_PREFIX,
    ACTION_DISMISS_DRIFT_PREFIX,
    ACTION_NO_PILLS_PREFIX,
    ACTION_PACK_STARTED_PREFIX,
    ACTION_PERIOD_NOT_YET_PREFIX,
    ACTION_PERIOD_STARTED_TODAY_PREFIX,
    ACTION_POSTPONE_PILL_PREFIX,
    ACTION_STILL_PERIOD_PREFIX,
    ACTION_STOCK_OK_PREFIX,
    ACTION_WATCHDOG_ISSUE_PREFIX,
    ACTION_WATCHDOG_SKIP_PREFIX,
    ACTION_WATCHDOG_STILL_TAKING_PREFIX,
    CATEGORY_CONTRACEPTION_RESTOCK,
    CATEGORY_FERTILITY,
    CATEGORY_MISSED_DOSE,
    CATEGORY_PERIOD,
    CATEGORY_PMS,
    CONF_BLEED_OFFSET_DAYS,
    CONF_CYCLE_LENGTH,
    CONF_DEBUG_NOTIFICATIONS,
    CONF_DRIFT_DETECTION_ENABLED,
    CONF_ESCALATION_GRACE_MINUTES,
    CONF_ESCALATION_MAX_COUNT,
    CONF_ESCALATION_REPEAT_MINUTES,
    CONF_GOAL,
    CONF_LOW_STOCK_THRESHOLD,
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
    DOMAIN,
    EVENT_MOBILE_APP_NOTIFICATION_ACTION,
    FERTILITY_FERTILE,
    GOAL_AVOID,
    GOALS,
    NOTIFICATION_INTENSITIES,
    REGIMEN_TYPES,
    SHARED_CALENDAR_CATEGORIES,
    SYMPTOMS,
)
from .frontend import JSModuleRegistration
from .settings import (
    effective_cycle_length,
    effective_period_duration,
    get_settings,
    ovulation_suppressed,
)
from .storage import PerioderData
from .time_util import local_now, local_today

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.DATE,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.TIME,
]

SERVICE_LOG_PERIOD_START = "log_period_start"
SERVICE_LOG_PERIOD_END = "log_period_end"
SERVICE_SET_PMS_OVERRIDE = "set_pms_override"
SERVICE_LOG_PILL_TAKEN = "log_pill_taken"
SERVICE_START_NEW_PACK = "start_new_pack"
SERVICE_SET_CONTRACEPTION_ACTIVE = "set_contraception_active"
SERVICE_UPDATE_SETTINGS = "update_settings"
SERVICE_PAUSE_NOTIFICATIONS = "pause_notifications"
SERVICE_LOG_SYMPTOM = "log_symptom"
SERVICE_EXPORT_SYMPTOM_LOG = "export_symptom_log"
SERVICE_SET_PILLS_IN_STOCK = "set_pills_in_stock"
SERVICE_SET_PILL_LOG_RANGE = "set_pill_log_range"
SERVICE_EXPORT_PILL_LOG = "export_pill_log"
SERVICE_UNDO_PILL_TAKEN = "undo_pill_taken"
SERVICE_REMOVE_PERIOD_RECORD = "remove_period_record"

_PMS_OVERRIDE_VALUES = {"auto": None, "active": True, "inactive": False}
_ALL_SERVICES = (
    SERVICE_LOG_PERIOD_START,
    SERVICE_LOG_PERIOD_END,
    SERVICE_SET_PMS_OVERRIDE,
    SERVICE_LOG_PILL_TAKEN,
    SERVICE_START_NEW_PACK,
    SERVICE_SET_CONTRACEPTION_ACTIVE,
    SERVICE_UPDATE_SETTINGS,
    SERVICE_PAUSE_NOTIFICATIONS,
    SERVICE_LOG_SYMPTOM,
    SERVICE_EXPORT_SYMPTOM_LOG,
    SERVICE_SET_PILLS_IN_STOCK,
    SERVICE_SET_PILL_LOG_RANGE,
    SERVICE_EXPORT_PILL_LOG,
    SERVICE_UNDO_PILL_TAKEN,
    SERVICE_REMOVE_PERIOD_RECORD,
)

_ENTRY_TARGET_SCHEMA = {
    vol.Required("config_entry_id"): selector.ConfigEntrySelector(
        selector.ConfigEntrySelectorConfig(integration=DOMAIN)
    ),
}

_HEARTBEAT = timedelta(hours=6)
# v0.9.19: the notification engine no longer polls on a fixed interval at
# all (0.9.18's 1-minute `async_track_time_interval` was a stopgap, not the
# real fix). It now schedules exactly one `async_track_point_in_time` call
# for the next instant that actually matters - `reminder_time`, the grace
# deadline, the next escalation, or local midnight (for the plain cycle
# sensors, which need a nudge to roll over even with contraception
# untouched) - and reschedules itself from scratch every time it runs, from
# the fresh state left by that run. This is the difference between "roughly
# every N minutes" (which is what a human reads as "randomly a few minutes
# late") and firing at the literal configured second.
#
# v0.9.34: `_HEARTBEAT` used to be 5 minutes, justified as "the plain 'pack
# running low' / 'stock low' checks aren't otherwise time-anchored to
# anything". That reasoning didn't actually hold: the pack-running-low
# check only depends on today's date, already covered by the midnight
# candidate below; the stock-low check only changes on two explicit writes
# (a confirmed dose, or the admin retyping `number.*_pills_in_stock`) that
# now call `data.async_request_reschedule()` themselves (see number.py,
# button.py's `ConfirmPillTakenButton`, and `handle_set_pills_in_stock`
# below) - the same pattern switch.py/select.py/time.py already used for
# their own settings. With every write path wired to reschedule itself
# immediately, nothing left genuinely needs 5-minute polling; `_HEARTBEAT`
# is now purely a coarse safety net against a future write path that
# forgets to call `async_request_reschedule()` (self-healing, not routine
# operation - see `_async_run_and_reschedule()`'s own docstring). Michael
# asked for 6 hours as "bohatě stačí" for that role.
# See `_compute_next_check_at()` / `_async_run_and_reschedule()`.


# Key under which the shared (not per-entry) mobile_app_notification_action
# listener's unsubscribe callable is stashed in hass.data - registered once
# on the first config entry's setup, removed once the last one unloads, same
# lifecycle as _ALL_SERVICES below.
_ACTION_LISTENER_KEY = f"{DOMAIN}_action_listener"

# Set once the last entry's removal took the card's Lovelace resource with it.
_FRONTEND_REMOVED_KEY = f"{DOMAIN}_frontend_removed"


def _rows_to_csv(rows: list[dict[str, Any]], fieldnames: list[str]) -> str:
    """Render export rows as CSV text (v0.11.0).

    In-memory only, on purpose: the exports used to write into `www/`, which
    Home Assistant serves publicly at `/local/` with no authentication - see
    `handle_export_symptom_log()` for the full reasoning. Building the CSV as
    a string and handing it back through the service response keeps the data
    on the authenticated connection and leaves nothing on disk. No executor
    job needed either, since nothing here touches the filesystem.
    """
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _get_entry_data(hass: HomeAssistant, config_entry_id: str) -> PerioderData:
    """Resolve a config_entry_id from a service call to its PerioderData."""
    entry = hass.config_entries.async_get_entry(config_entry_id)
    if entry is None or entry.entry_id not in hass.data.get(DOMAIN, {}):
        raise ValueError(f"Unknown Perioder cycle owner: {config_entry_id}")
    return hass.data[DOMAIN][entry.entry_id]


def _get_entry(hass: HomeAssistant, config_entry_id: str) -> ConfigEntry:
    """Resolve a config_entry_id from a service call to its ConfigEntry."""
    entry = hass.config_entries.async_get_entry(config_entry_id)
    if entry is None or entry.entry_id not in hass.data.get(DOMAIN, {}):
        raise ValueError(f"Unknown Perioder cycle owner: {config_entry_id}")
    return entry


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the bundled `perioder-calendar-card` frontend resource (v0.9.30).

    This is the integration-wide setup hook, called once per Home Assistant
    instance regardless of how many Perioder config entries (cycle owners)
    exist - deliberately NOT done in `async_setup_entry()` below, which runs
    once *per config entry* and would otherwise try to register the same
    Lovelace resource redundantly for every cycle owner. See
    CALENDAR-CARD-ADR.md for the full rationale and the reference this
    pattern is based on.

    Registration is deferred to `EVENT_HOMEASSISTANT_STARTED` on a fresh
    boot (Lovelace's own resource storage may not be ready any earlier -
    same "don't race other integrations' startup" reasoning as
    `_async_initial_run()` below) - but runs immediately if HA has already
    finished starting, which is the normal case for a config entry
    reload/first setup while HA is already running.
    """

    async def _register_frontend(_event: Event | None = None) -> None:
        await JSModuleRegistration(hass).async_register()

    if hass.state == CoreState.running:
        await _register_frontend()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _register_frontend)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Perioder from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    if hass.data.pop(_FRONTEND_REMOVED_KEY, False):
        # Removed and added again without a restart: `async_setup()` does not
        # run a second time, so put the card's resource back here.
        await JSModuleRegistration(hass).async_register()

    data = PerioderData(hass, entry.entry_id)
    await data.async_load()
    hass.data[DOMAIN][entry.entry_id] = data

    _schedule = {"cancel": None}  # holds the one live async_track_point_in_time unsub

    async def _async_run_and_reschedule(now=None, hass=hass, entry=entry, data=data) -> None:
        """Run one check, then arrange the next one for the next instant that
        actually matters (see `_HEARTBEAT` above) - not a fixed interval.

        Every check (both the reschedule-computation and, since v0.9.29,
        each of the two independent notification checks below) is wrapped
        in its own try/except: an unhandled exception here would otherwise
        silently kill the whole chain forever - the line that reschedules
        the *next* wake would simply never run, and nothing would tell you
        why the reminder just stopped coming entirely on some day. A bug in
        one check should cost at most one missed check (falls back to a
        plain `_HEARTBEAT` retry) and never take the *other*, unrelated
        check down with it - see CHANGELOG.md.
        """
        data.request_refresh()
        try:
            contraception_outcome = await _async_check_contraception_notifications(hass, entry, data)
        except Exception as err:  # noqa: BLE001 - must never kill the reschedule chain, see above
            _LOGGER.exception(
                "Perioder: contraception notification check failed for '%s' - will retry in %s",
                entry.title,
                _HEARTBEAT,
            )
            contraception_outcome = f"CHYBA při kontrole antikoncepce: {err} (detail v Nastavení > Systém > Logy)"
        try:
            cycle_outcome = await _async_check_cycle_notifications(hass, entry, data)
        except Exception as err:  # noqa: BLE001 - same reasoning, independent of the check above
            _LOGGER.exception(
                "Perioder: cycle notification check failed for '%s' - will retry in %s", entry.title, _HEARTBEAT
            )
            cycle_outcome = f"CHYBA při kontrole cyklu: {err} (detail v Nastavení > Systém > Logy)"
        try:
            state_trace = _pack_state_debug_suffix(entry, data)
        except Exception as err:  # noqa: BLE001 - a debug aid must never break the reschedule chain
            _LOGGER.exception(
                "Perioder: could not compute pack_state debug suffix for '%s'", entry.title
            )
            state_trace = f"stav balení: CHYBA ({err})"
        outcome = f"{contraception_outcome} | {cycle_outcome} | {state_trace}"
        try:
            next_at, next_reason = _compute_next_check_at(entry, data)
        except Exception as err:  # noqa: BLE001 - same reasoning
            _LOGGER.exception(
                "Perioder: could not compute next check time for '%s' - falling back to heartbeat",
                entry.title,
            )
            next_at = local_now() + _HEARTBEAT
            next_reason = f"záložní kontrola za {_HEARTBEAT} (CHYBA při plánování: {err})"
        # v0.10.2: cancel the previous timer BEFORE arming the next one.
        # Without this every manual async_request_reschedule() - every
        # notification action, every entity write, every service call - added
        # a permanently live parallel scheduler chain, and `_cancel_schedule`
        # on unload only ever cancelled the last one. After an entry reload
        # (OptionsFlowWithReload does one on every settings save) the orphans
        # kept running the old closure against the old PerioderData, which
        # holds the SAME Store key - two instances writing the same file,
        # lost writes, and notifications sent from pre-reload settings.
        if _schedule["cancel"] is not None:
            _schedule["cancel"]()
            _schedule["cancel"] = None
        _schedule["cancel"] = async_track_point_in_time(hass, _async_run_and_reschedule, next_at)
        await _async_update_debug_trace(hass, entry, data, outcome, next_at, next_reason)

    def _cancel_schedule() -> None:
        if _schedule["cancel"] is not None:
            _schedule["cancel"]()

    entry.async_on_unload(_cancel_schedule)
    data.async_request_reschedule = _async_run_and_reschedule

    async def _async_initial_run(_hass: HomeAssistant) -> None:
        # v0.9.26: NOT `await _async_run_and_reschedule()` directly here -
        # confirmed live 2026-08-09 that running the first check inline,
        # during Perioder's own async_setup_entry, races other integrations'
        # startup. Perioder has no formal dependency on `mobile_app` (nor
        # should it - it's optional), so on a full HA restart Perioder can
        # finish setting up, and this immediate first check can run, BEFORE
        # `mobile_app` has registered its `notify.mobile_app_*` services -
        # producing exactly the confusing "no legacy notify.mobile_app_*
        # service found for device ..." log even though the device is
        # configured correctly and the same lookup succeeds moments later
        # (e.g. pressing "Test notification" once HA has finished starting).
        # `async_at_started()` runs the callback once HA has fully started -
        # immediately, if it already has (the normal case: entry
        # reload/first setup while HA is already running) - so this only
        # actually delays anything on a full HA restart, which is exactly
        # the case that needs it.
        await _async_run_and_reschedule()

    entry.async_on_unload(async_at_started(hass, _async_initial_run))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _async_register_services(hass)

    if _ACTION_LISTENER_KEY not in hass.data:

        @callback
        def _handle_notification_action_event(event: Event) -> None:
            # Must be @callback (not a bare lambda/plain function): an
            # undecorated listener is dispatched by the event bus via
            # hass.async_add_executor_job (a worker thread), and calling
            # hass.async_create_task() from there trips the
            # "calls hass.async_create_task from a thread other than the
            # event loop" frame-helper warning. @callback tells HA this
            # listener is safe to run inline on the event loop instead.
            hass.async_create_task(_async_handle_notification_action(hass, event))

        hass.data[_ACTION_LISTENER_KEY] = hass.bus.async_listen(
            EVENT_MOBILE_APP_NOTIFICATION_ACTION,
            _handle_notification_action_event,
        )

    return True


async def _async_handle_notification_action(hass: HomeAssistant, event: Event) -> None:
    """React to a tap on the reminder/escalation notification's action buttons.

    Registered once for the whole integration (not per config entry), since
    the `mobile_app_notification_action` event carries no config_entry_id -
    only the action identifier, which is why `notifications.pill_actions()`
    suffixes it with the entry_id in the first place.
    """
    action = event.data.get("action") or ""

    if action.startswith(ACTION_CONFIRM_PILL_PREFIX) and not action.startswith(ACTION_CONFIRM_PILL_LATE_PREFIX):
        # The `and not ...LATE_...` guard matters: ACTION_CONFIRM_PILL_PREFIX
        # ("PERIODER_CONFIRM_PILL_") is a literal string-prefix of
        # ACTION_CONFIRM_PILL_LATE_PREFIX ("PERIODER_CONFIRM_PILL_LATE_"),
        # so a plain `.startswith()` here would have silently swallowed
        # every "Vzala jsem, jen nepotvrdila" tap (S1, added in v0.9.39) -
        # it would have matched this branch first, parsed "LATE_<entry_id>"
        # as the entry_id, found nothing in hass.data, and returned with no
        # effect. Found on review while implementing increment D.
        entry_id = action[len(ACTION_CONFIRM_PILL_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return  # entry removed since the notification was sent
        await data.async_log_pill_taken(local_today())
        # v0.9.37: mirror ConfirmPillTakenButton.async_press() - without
        # this, tapping "Vzal(a) jsem" right on the notification logged the
        # dose but left the notification engine waiting for the next
        # scheduled wake (up to the 6h heartbeat) to notice, so the very
        # notification just confirmed from could sit there un-cleared for
        # hours instead of disappearing immediately.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_POSTPONE_PILL_PREFIX):
        entry_id = action[len(ACTION_POSTPONE_PILL_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        settings = get_settings(entry)
        until = local_now() + timedelta(minutes=settings[CONF_ESCALATION_REPEAT_MINUTES])
        await data.async_snooze(until)
        # v0.10.2 (#5): the only action handler that skipped this. The
        # scheduler reads `snoozed_until` directly, so a snooze shorter than
        # the already-scheduled wake was a no-op - the escalation arrived at
        # exactly the time it would have without tapping "Odložit".
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    # -- M8, v0.9.39: the ASK_PERIOD / WAIT_RESTART conversation and the
    # conditional stock check (PARAMETERS-AND-UI.md 2.2/B5). Every branch
    # ends with a reschedule - each one changes something the scheduler's
    # next wake depends on (non-negotiable 6).

    if action.startswith(ACTION_PERIOD_STARTED_TODAY_PREFIX):
        entry_id = action[len(ACTION_PERIOD_STARTED_TODAY_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None:
            return
        await data.async_set_last_period_start(local_today(), source="confirmed")
        if entry is not None:
            await notifications.async_clear_owner_notification(
                hass, entry, notifications.notification_tag(entry_id, notifications.TAG_CONVERSATION)
            )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_PERIOD_NOT_YET_PREFIX):
        entry_id = action[len(ACTION_PERIOD_NOT_YET_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return
        # Nothing written - ask_period_notified_on already points at today
        # (set when the question was SENT), so tomorrow's fresh date makes
        # it re-ask on its own. See PARAMETERS-AND-UI.md 2.2.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_PACK_STARTED_PREFIX):
        entry_id = action[len(ACTION_PACK_STARTED_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return
        # v0.10.2 (#11): only accept this while a restart is actually being
        # awaited. The action writes `pack_start_date = today`, so a
        # notification tapped three days late used to shift the entire
        # schedule by three days - re-creating the exact class of error M8
        # exists to prevent. `awaiting_restart` is set when WAIT_RESTART
        # starts asking and cleared by async_start_new_pack(), so it is
        # precisely "is this tap still answering a live question?", and it
        # makes a double tap idempotent for free. Same staleness discipline
        # ACTION_APPLY_DRIFT already uses.
        if not data.contraception.get("awaiting_restart", False):
            _LOGGER.debug(
                "Perioder: ignoring a stale 'Začala jsem' tap - no restart is being awaited"
            )
            return
        # async_start_new_pack() also clears awaiting_restart - a fresh
        # pack starting is exactly the event WAIT_RESTART exists to catch.
        await data.async_start_new_pack(local_today())
        # v0.10.2 (#2): starting a pack means tablet number one was taken.
        # Without this she was told "confirmed you started" and then still
        # got the evening reminder, the escalations, and "Včera zůstal
        # nevzatý prášek" the next morning.
        await data.async_log_pill_taken(local_today())
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_STILL_PERIOD_PREFIX):
        entry_id = action[len(ACTION_STILL_PERIOD_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return
        # Re-arm for tomorrow, same tag, no escalation - awaiting_restart
        # stays True, so WAIT_RESTART keeps asking daily until resolved.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_NO_PILLS_PREFIX):
        entry_id = action[len(ACTION_NO_PILLS_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        # Shared by WAIT_RESTART's "Nemám balení" and the stock check's own
        # "Nemám" - both mean the same thing: no pills at home right now.
        await data.async_set_pills_in_stock(0)
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_CONTRACEPTION_RESTOCK,
            title="Perioder",
            general_message="Doma nejsou žádné antikoncepční tablety.",
            detailed_message="Doma nejsou žádné antikoncepční tablety - potvrzeno přímo z notifikace.",
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_RESTOCK),
                "group": notifications.NOTIFICATION_GROUP,
            },
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_CONFIRM_PILL_LATE_PREFIX):
        entry_id = action[len(ACTION_CONFIRM_PILL_LATE_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return
        # S1: "Vzala jsem, jen nepotvrdila" - same effect as the ordinary
        # confirm action, just reachable from the escalation notification.
        await data.async_log_pill_taken(local_today())
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_STOCK_OK_PREFIX):
        entry_id = action[len(ACTION_STOCK_OK_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        if data is None:
            return
        # Nothing to write - stock_check_notified_for is already set for
        # this cycle (set when the question was sent), so it won't ask
        # again until the next cycle regardless of the tap.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith((ACTION_CATCHUP_ALL_TAKEN_PREFIX, ACTION_CATCHUP_ALL_MISSED_PREFIX)):
        # M8 phase C (v0.9.40) - PARAMETERS-AND-UI.md 4.2b. Re-derive the
        # unconfirmed days fresh at tap time rather than trusting whatever
        # the notification text said when it was sent (same "never apply a
        # stale computation" spirit as increment D's drift re-assessment) -
        # a day may already have been individually resolved via the
        # dashboard by the time she taps one of these two buttons.
        all_taken = action.startswith(ACTION_CATCHUP_ALL_TAKEN_PREFIX)
        prefix = ACTION_CATCHUP_ALL_TAKEN_PREFIX if all_taken else ACTION_CATCHUP_ALL_MISSED_PREFIX
        entry_id = action[len(prefix):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        settings = get_settings(entry)
        contraception = data.contraception
        pack_start_raw = contraception.get("pack_start_date")
        if pack_start_raw is None:
            return
        unconfirmed = _unconfirmed_pill_days(
            contraception,
            dt_date.fromisoformat(pack_start_raw),
            settings[CONF_PACK_SIZE],
            settings[CONF_PAUSE_DAYS],
            local_today(),
        )
        for log_date in unconfirmed:
            if all_taken:
                await data.async_log_pill_taken(log_date)
            else:
                await data.async_log_pill_missed(log_date)
        await notifications.async_clear_owner_notification(
            hass, entry, notifications.notification_tag(entry_id, notifications.TAG_CATCHUP)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_APPLY_DRIFT_PREFIX):
        # M8 phase D (v0.10.0) - "re-run assess_drift() before applying,
        # since the notification may be days old" (IMPLEMENTATION-BRIEF.md
        # increment D). If the re-assessment no longer proposes exactly the
        # date encoded in the action, do nothing rather than apply a stale
        # shift - landmine-adjacent territory, same care as D2's own
        # normalisation.
        remainder = action[len(ACTION_APPLY_DRIFT_PREFIX):]
        proposed_date_str, _, entry_id = remainder.partition("_")
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        settings = get_settings(entry)
        contraception = data.contraception
        pack_start_raw = contraception.get("pack_start_date")
        drift_tag = notifications.notification_tag(entry_id, notifications.TAG_DRIFT)
        if pack_start_raw is None:
            await notifications.async_clear_owner_notification(hass, entry, drift_tag)
            return
        fresh = pack_state.assess_drift(
            pack_start_date=dt_date.fromisoformat(pack_start_raw),
            today=local_today(),
            pack_size=settings[CONF_PACK_SIZE],
            pause_days=settings[CONF_PAUSE_DAYS],
            pill_log=contraception["pill_log"],
            last_period_start=data.last_period_start,
            active=contraception["active"],
            bleed_offset_days=settings[CONF_BLEED_OFFSET_DAYS],
            drift_enabled=settings[CONF_DRIFT_DETECTION_ENABLED],
            drift_dismissed_for=data.notifications.get("drift_dismissed_for"),
        )
        if (
            fresh is not None
            and fresh.proposed_pack_start is not None
            and fresh.proposed_pack_start.isoformat() == proposed_date_str
        ):
            await data.async_start_new_pack(fresh.proposed_pack_start)
        else:
            _LOGGER.info(
                "Perioder: drift apply for '%s' skipped - re-assessment no longer proposes %s",
                entry.title,
                proposed_date_str,
            )
        await notifications.async_clear_owner_notification(hass, entry, drift_tag)
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_DISMISS_DRIFT_PREFIX):
        entry_id = action[len(ACTION_DISMISS_DRIFT_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        settings = get_settings(entry)
        contraception = data.contraception
        pack_start_raw = contraception.get("pack_start_date")
        if pack_start_raw is not None:
            cycle_key = pm.current_pack_start(
                dt_date.fromisoformat(pack_start_raw),
                local_today(),
                settings[CONF_PACK_SIZE],
                settings[CONF_PAUSE_DAYS],
            ).isoformat()
            await data.async_set_drift_dismissed_for(cycle_key)
        await notifications.async_clear_owner_notification(
            hass, entry, notifications.notification_tag(entry_id, notifications.TAG_DRIFT)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_WATCHDOG_STILL_TAKING_PREFIX):
        entry_id = action[len(ACTION_WATCHDOG_STILL_TAKING_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        # No data change - `watchdog_notified_on` already suppresses a
        # re-fire until watchdog_days pass again (see the call site).
        await notifications.async_clear_owner_notification(
            hass, entry, notifications.notification_tag(entry_id, notifications.TAG_WATCHDOG)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_WATCHDOG_SKIP_PREFIX):
        entry_id = action[len(ACTION_WATCHDOG_SKIP_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        settings = get_settings(entry)
        contraception = data.contraception
        pack_start_raw = contraception.get("pack_start_date")
        if pack_start_raw is not None:
            cycle_key = pm.current_pack_start(
                dt_date.fromisoformat(pack_start_raw),
                local_today(),
                settings[CONF_PACK_SIZE],
                settings[CONF_PAUSE_DAYS],
            ).isoformat()
            await data.async_set_skip_pack_for(cycle_key)
        await notifications.async_clear_owner_notification(
            hass, entry, notifications.notification_tag(entry_id, notifications.TAG_WATCHDOG)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return

    if action.startswith(ACTION_WATCHDOG_ISSUE_PREFIX):
        entry_id = action[len(ACTION_WATCHDOG_ISSUE_PREFIX):]
        data = hass.data.get(DOMAIN, {}).get(entry_id)
        entry = hass.config_entries.async_get_entry(entry_id)
        if data is None or entry is None:
            return
        # "Něco nesedí" - no automatic action is safe to guess here; raise
        # an admin-facing persistent_notification so Michael looks, rather
        # than the integration silently picking one of skip/still-taking on
        # her behalf.
        await hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": f"Perioder – {entry.title}: watchdog",
                "message": (
                    "Odpověděla \"Něco nesedí\" na kontrolu ticha - zkontroluj stav "
                    "ručně (pack_start_date, pill_log, skip switch)."
                ),
                "notification_id": f"perioder_watchdog_issue_{entry_id}",
            },
        )
        await notifications.async_clear_owner_notification(
            hass, entry, notifications.notification_tag(entry_id, notifications.TAG_WATCHDOG)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()
        return


def _next_local_midnight(now: datetime) -> datetime:
    """The start of the next local day - the plain cycle sensors (cycle_day,
    phase, next_period, ...) have nothing else to wake them up when
    contraception tracking is off/uninvolved, so this is always at least one
    of the candidates in `_compute_next_check_at()`.
    """
    return datetime.combine(now.date() + timedelta(days=1), dt_time.min)


def _compute_next_check_at(entry: ConfigEntry, data: PerioderData) -> tuple[datetime, str]:
    """The next instant `_async_check_contraception_notifications()` actually
    needs to run again - mirroring that function's own branching (reminder_time,
    a live snooze, the grace deadline, the next escalation) so the scheduled
    wake lines up with the literal configured moment instead of a fixed
    polling interval that may or may not happen to land nearby (see v0.9.19
    in CHANGELOG.md). Doesn't need to be byte-perfect: if it's ever off by a
    branch, the mismatched wake just re-runs the check a little early/late,
    finds nothing to do yet, and reschedules itself correctly from the fresh
    state it reads at that point - self-healing, never a missed or duplicate
    notification, see `_async_run_and_reschedule()` in `async_setup_entry()`.

    Returns `(when, why)` (v0.9.22) - `why` is a short Czech label for
    whichever candidate won, surfaced in the debug trace (see
    `_async_update_debug_trace()`) so it's visible *before* something goes
    wrong, not just after.
    """
    now = local_now()
    today = local_today()
    settings = get_settings(entry)
    notif_state = data.notifications
    candidates: list[tuple[datetime, str]] = [
        (now + _HEARTBEAT, "pravidelná kontrola (nejdéle za 6 h, jen záložní síť)"),
        (_next_local_midnight(now), "půlnoc (přechod na nový den)"),
    ]

    # v0.10.2 (#4): a guaranteed daily wake at the morning time. The
    # skip-ended, catch-up, drift, long-pause and watchdog branches are all
    # gated on it, and previously none of them had a candidate of their own -
    # so the only moment their condition was ever observed was midnight, and
    # that is when they arrived on her phone. One unconditional candidate is
    # cheaper than five conditional ones and cannot fall out of sync with the
    # engine's branches the way a hand-mirrored condition can (that mismatch
    # is exactly bug #8). An over-eager wake is harmless by this function's
    # own contract: the check re-runs, finds nothing, reschedules.
    morning_today = datetime.combine(today, dt_time.fromisoformat(settings[CONF_PACK_START_NOTIFY_TIME]))
    candidates.append(
        (
            morning_today if now < morning_today else morning_today + timedelta(days=1),
            "ranní kontrola (drift, watchdog, dohánění)",
        )
    )

    # -- cycle transition notifications (v0.9.29) - independent of
    # contraception, see _async_check_cycle_notifications() -------------
    last_start = data.last_period_start
    if last_start is not None and not notif_state["paused"]:
        cycle_length = effective_cycle_length(entry, data)
        next_start = cm.next_period_date(last_start, cycle_length, today)
        next_start_key = next_start.isoformat()

        heads_up_days = settings[CONF_PERIOD_HEADS_UP_DAYS]
        if heads_up_days > 0 and notif_state.get("period_notified_for") != next_start_key:
            heads_up_at = datetime.combine(next_start - timedelta(days=heads_up_days), dt_time.min)
            candidates.append((heads_up_at, "blížící se perioda (upozornění podporovatelům)"))

        pms_days = settings[CONF_PMS_WINDOW_DAYS]
        if pms_days > 0 and notif_state.get("pms_notified_for") != next_start_key:
            pms_start, _pms_end = cm.pms_window(next_start, pms_days)
            candidates.append(
                (datetime.combine(pms_start, dt_time.min), "začátek PMS okna (upozornění podporovatelům)")
            )

        if notif_state.get("fertility_notified_for") != last_start.isoformat():
            fertile_start, _fertile_end = cm.fertile_window_dates(last_start, cycle_length)
            candidates.append(
                (
                    datetime.combine(fertile_start, dt_time.min),
                    "začátek plodného okna (upozornění podporovatelům)",
                )
            )

    contraception = data.contraception
    if contraception["active"] and contraception["pack_start_date"]:
        pack_start = dt_date.fromisoformat(contraception["pack_start_date"])
        pack_size = settings[CONF_PACK_SIZE]
        pause_days = settings[CONF_PAUSE_DAYS]
        day = pm.day_in_pack(pack_start, today, pack_size, pause_days)
        reminder_dt = datetime.combine(today, dt_time.fromisoformat(settings[CONF_REMINDER_TIME]))
        pack_start_notify_dt = datetime.combine(
            today, dt_time.fromisoformat(settings[CONF_PACK_START_NOTIFY_TIME])
        )

        # -- M8, v0.9.39: the ASK_PERIOD / WAIT_RESTART conversation and the
        # conditional stock check (B7). Mirrors
        # _async_check_contraception_notifications()'s own
        # pack_state.evaluate() call so the two can't drift apart.
        state = pack_state.evaluate(
            active=True,
            pack_start_date=pack_start,
            today=today,
            pack_size=pack_size,
            pause_days=pause_days,
            pill_log=contraception["pill_log"],
            pills_in_stock=data.pills_in_stock,
            low_stock_threshold=settings[CONF_LOW_STOCK_THRESHOLD],
            skip_pack_for=contraception.get("skip_pack_for"),
            notifications_paused=notif_state["paused"],
            last_period_start=data.last_period_start,
            last_period_end=data.last_period_end,
            last_confirmed_period_start=data.last_confirmed_period_start,
            period_duration=effective_period_duration(entry, data),
            drift_dismissed_for=notif_state.get("drift_dismissed_for"),
            drift_enabled=settings[CONF_DRIFT_DETECTION_ENABLED],
            bleed_offset_days=settings[CONF_BLEED_OFFSET_DAYS],
            awaiting_restart=contraception.get("awaiting_restart", False),
            awaiting_restart_since=(
                dt_date.fromisoformat(contraception["awaiting_restart_since"])
                if contraception.get("awaiting_restart_since")
                else None
            ),
            watchdog_days=settings[CONF_WATCHDOG_DAYS],
        )

        if not state.reminder_suppressed:
            if (
                state.conversation == pack_state.CONV_WAIT_RESTART
                and notif_state.get("wait_restart_notified_on") != today.isoformat()
            ):
                candidates.append((reminder_dt, "dotaz na nové platíčko (WAIT_RESTART)"))
            elif (
                state.conversation == pack_state.CONV_ASK_PERIOD
                and notif_state.get("ask_period_notified_on") != today.isoformat()
            ):
                candidates.append((pack_start_notify_dt, "dotaz na periodu (ASK_PERIOD)"))

            # v0.10.2 (#8): mirrors the engine - the last day of the cycle
            # is `pack_cycle_length`, not one less (day_in_pack() is 1-based).
            day_before_restart = pm.pack_cycle_length(
                settings[CONF_PACK_SIZE], settings[CONF_PAUSE_DAYS]
            )
            if (
                state.phase == pack_state.PHASE_PAUSE
                and state.day == day_before_restart
                and data.pills_in_stock < pack_size
                and notif_state.get("stock_check_notified_for") != state.cycle_start.isoformat()
            ):
                candidates.append((pack_start_notify_dt, "dotaz na zásobu pro nové platíčko"))

        if not notif_state["paused"] and pm.is_pill_day(day, settings[CONF_PACK_SIZE]):
            logged_today = contraception["pill_log"].get(today.isoformat())
            already_taken = logged_today is not None and logged_today["status"] == "taken"

            if not already_taken:
                if notif_state["last_reminder_date"] != today.isoformat():
                    candidates.append((reminder_dt, f"denní připomínka ({reminder_dt.strftime('%H:%M')})"))
                else:
                    snoozed_until = notif_state.get("snoozed_until")
                    if snoozed_until and now < datetime.fromisoformat(snoozed_until):
                        candidates.append((datetime.fromisoformat(snoozed_until), "konec odložení (Odložit)"))
                    else:
                        grace_end = reminder_dt + timedelta(
                            minutes=settings[CONF_ESCALATION_GRACE_MINUTES]
                        )
                        if notif_state["escalation_count"] == 0:
                            candidates.append((grace_end, "konec grace periody -> 1. eskalace"))
                        elif notif_state["escalation_count"] < settings[CONF_ESCALATION_MAX_COUNT]:
                            last_escalation_at = notif_state["last_escalation_at"]
                            base = (
                                datetime.fromisoformat(last_escalation_at)
                                if last_escalation_at
                                else grace_end
                            )
                            next_num = notif_state["escalation_count"] + 1
                            candidates.append(
                                (
                                    base + timedelta(minutes=settings[CONF_ESCALATION_REPEAT_MINUTES]),
                                    f"eskalace #{next_num}",
                                )
                            )

    when, why = min(candidates, key=lambda c: c[0])
    return max(when, now + timedelta(seconds=1)), why


async def _async_update_debug_trace(
    hass: HomeAssistant,
    entry: ConfigEntry,
    data: PerioderData,
    outcome: str,
    next_at: datetime,
    next_reason: str,
) -> None:
    """Surface what the notification engine just did and what it's planning
    next (v0.9.22). The whole point is being able to answer "why didn't it
    fire" by looking at something in Home Assistant, not by pasting logs
    into a chat and waiting.

    - `data.debug_trace`: a plain dict, read by
      `sensor.*_notification_debug`'s attributes (see sensor.py) - a normal
      entity, browsable in Developer Tools > States or a dashboard card,
      keeps the last value until overwritten (no bell-icon clutter). Always
      kept up to date regardless of the toggle below - it's just an entity
      state, nothing to turn off.
    - A `persistent_notification` with a *fixed* `notification_id` per
      entry, so every run updates the same one in place instead of spamming
      the bell icon - the fastest way to check "what just happened" without
      hunting for an entity or turning on debug logging first. Gated by
      `debug_notifications_enabled` (v0.9.27, Options Flow > Edit settings,
      last field) - this is the one people actually asked to be able to
      switch off once things are working; if it's off and a notification
      from an earlier "on" period is still showing, it's dismissed here too
      instead of just left stale on the bell icon.

    Wrapped in its own try/except: a debug aid must never itself be the
    thing that breaks the actual notification engine.
    """
    checked_at = local_now()
    data.debug_trace = {
        "checked_at": checked_at.isoformat(timespec="seconds"),
        "outcome": outcome,
        "next_check_at": next_at.isoformat(timespec="seconds"),
        "next_check_reason": next_reason,
    }
    data.request_refresh()
    notification_id = f"perioder_debug_{entry.entry_id}"
    try:
        if get_settings(entry)[CONF_DEBUG_NOTIFICATIONS]:
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": f"Perioder – {entry.title}: poslední kontrola",
                    "message": (
                        f"**{checked_at.strftime('%H:%M:%S')}**: {outcome}\n\n"
                        f"Další kontrola naplánována na **{next_at.strftime('%H:%M:%S')}** ({next_reason})."
                    ),
                    "notification_id": notification_id,
                },
            )
        else:
            await hass.services.async_call(
                "persistent_notification", "dismiss", {"notification_id": notification_id}
            )
    except Exception:  # noqa: BLE001 - see docstring
        _LOGGER.exception("Perioder: could not update debug persistent_notification for '%s'", entry.title)


def _unconfirmed_pill_days(
    contraception: dict, pack_start: dt_date, pack_size: int, pause_days: int, today: dt_date
) -> list[dt_date]:
    """M8 phase C (v0.9.40, PARAMETERS-AND-UI.md 4.1) - every pill day up to
    (not including) today, within the current `pack_size + pause_days`
    window, whose `pill_log` status is not "taken". Bounded the same way
    D1's scan window is bounded (pack_state.assess_drift()) - never widen
    this past the current cycle, or the August 2026 historical mess
    generates endless false catch-up prompts once it's corrected (landmine
    4/5.5). `missed` is the usual case here, not the exception - the
    escalation already writes it at first crossing - so this deliberately
    does NOT special-case "no entry at all" vs. "logged as missed".
    """
    total = pm.pack_cycle_length(pack_size, pause_days)
    pill_log = contraception["pill_log"]
    window_start = today - timedelta(days=total - 1)
    unconfirmed: list[dt_date] = []
    day = window_start
    while day < today:
        day_in_pack = pm.day_in_pack(pack_start, day, pack_size, pause_days)
        if pm.is_pill_day(day_in_pack, pack_size):
            entry_log = pill_log.get(day.isoformat())
            if entry_log is None or entry_log.get("status") != "taken":
                unconfirmed.append(day)
        day += timedelta(days=1)
    return unconfirmed


def _format_czech_date_list(dates: list[dt_date]) -> str:
    """"29., 30. a 31. 8." - PARAMETERS-AND-UI.md 4.2's exact wording shape.

    Builds this with plain `%d`/`%m` + `int(...)` rather than the
    platform-specific `%-d`/`%-m` (or `%e`) strftime flags - those aren't
    available on Windows' C runtime, which is where this integration
    actually runs (Michael's HA install).
    """
    formatted = [f"{d.day}." for d in dates[:-1]]
    last = f"{dates[-1].day}. {dates[-1].month}."
    if not formatted:
        return last
    return ", ".join(formatted) + f" a {last}"


def _pack_state_debug_suffix(entry: ConfigEntry, data: PerioderData) -> str:
    """M8, A8 - extend the debug trace to name the pack's phase, the open
    conversation, every active blocker, and whether drift is suspected -
    the incident's "dnes je pauza balení, není co připomínat" was true and
    still useless, because it didn't say which pause, until when, or
    whether anything corroborated it (perioder-pack-drift-incident.md).
    Both this and sensor.*_attention call pack_state.evaluate(), never
    their own bespoke math, so they can never disagree - see pack_state.py.
    """
    settings = get_settings(entry)
    contraception = data.contraception
    state = pack_state.evaluate(
        active=contraception["active"],
        pack_start_date=(
            dt_date.fromisoformat(contraception["pack_start_date"])
            if contraception["pack_start_date"]
            else None
        ),
        today=local_today(),
        pack_size=settings[CONF_PACK_SIZE],
        pause_days=settings[CONF_PAUSE_DAYS],
        pill_log=contraception["pill_log"],
        pills_in_stock=data.pills_in_stock,
        low_stock_threshold=settings[CONF_LOW_STOCK_THRESHOLD],
        skip_pack_for=contraception.get("skip_pack_for"),
        notifications_paused=data.notifications["paused"],
        last_period_start=data.last_period_start,
        last_period_end=data.last_period_end,
        # v0.10.2 (#3): D2 must see ONLY confirmed observations, never the
        # silent "assumed" write - see pack_state.assess_drift().
        last_confirmed_period_start=data.last_confirmed_period_start,
        period_duration=effective_period_duration(entry, data),
        drift_dismissed_for=data.notifications.get("drift_dismissed_for"),
        drift_enabled=settings[CONF_DRIFT_DETECTION_ENABLED],
        bleed_offset_days=settings[CONF_BLEED_OFFSET_DAYS],
        awaiting_restart=contraception.get("awaiting_restart", False),
        awaiting_restart_since=(
            dt_date.fromisoformat(contraception["awaiting_restart_since"])
            if contraception.get("awaiting_restart_since")
            else None
        ),
        watchdog_days=settings[CONF_WATCHDOG_DAYS],
    )
    blocker_ids = ", ".join(b.id for b in state.blockers) or "-"
    drift = "ano" if state.drift is not None else "ne"
    watchdog = f"{state.watchdog_days_silent} dní ticho" if state.watchdog_days_silent is not None else "ne"
    return (
        f"stav balení: {state.phase} (den {state.day}) | "
        f"konverzace: {state.conversation} | blockery: {blocker_ids} | drift: {drift} | watchdog: {watchdog}"
    )


async def _async_check_contraception_notifications(
    hass: HomeAssistant, entry: ConfigEntry, data: PerioderData
) -> str:
    """Daily reminder/escalation, the ASK_PERIOD/WAIT_RESTART conversation,
    the conditional stock check, missed-dose alert to supporters, pack
    restock notice.

    Called at the exact instants `_compute_next_check_at()` computes (v0.9.19)
    - `reminder_time`, `pack_start_notify_time`, the grace deadline, each
    escalation, or a live snooze - not on a fixed polling interval, so this
    fires right at the configured moment rather than merely "soon after" it.

    v0.9.39 (M8, increment B) restructured this around a single
    `pack_state.evaluate()` call, per PARAMETERS-AND-UI.md section 2.2: the
    ASK_PERIOD/WAIT_RESTART conversation is dispatched *before* falling
    through to the ordinary pill-day reminder/escalation logic below it, so
    the two can never both fire for the same run, and the notification
    engine can never disagree with `sensor.*_attention`/the debug trace
    about what the pack is doing (both call the same `evaluate()`).

    Returns a short, human-readable Czech summary of what this particular
    run did (or precisely why it did nothing) - v0.9.22, purely for the
    debug trace (`_async_update_debug_trace()`) so "why didn't it fire" is
    answerable by reading a notification/entity, not by guessing from code.
    """
    contraception = data.contraception
    if not contraception["active"] or not contraception["pack_start_date"]:
        return "sledování antikoncepce není aktivní (nebo nemá pack_start_date)"

    notif_state = data.notifications
    settings = get_settings(entry)
    today = local_today()
    now = local_now()
    reminder_time = dt_time.fromisoformat(settings[CONF_REMINDER_TIME])
    pack_start_notify_time = dt_time.fromisoformat(settings[CONF_PACK_START_NOTIFY_TIME])
    pack_start = dt_date.fromisoformat(contraception["pack_start_date"])
    pack_size = settings[CONF_PACK_SIZE]
    pause_days = settings[CONF_PAUSE_DAYS]

    state = pack_state.evaluate(
        active=True,
        pack_start_date=pack_start,
        today=today,
        pack_size=pack_size,
        pause_days=pause_days,
        pill_log=contraception["pill_log"],
        pills_in_stock=data.pills_in_stock,
        low_stock_threshold=settings[CONF_LOW_STOCK_THRESHOLD],
        skip_pack_for=contraception.get("skip_pack_for"),
        notifications_paused=notif_state["paused"],
        last_period_start=data.last_period_start,
        last_period_end=data.last_period_end,
        # v0.10.2 (#3): D2 must see ONLY confirmed observations, never the
        # silent "assumed" write - see pack_state.assess_drift().
        last_confirmed_period_start=data.last_confirmed_period_start,
        period_duration=effective_period_duration(entry, data),
        drift_dismissed_for=notif_state.get("drift_dismissed_for"),
        drift_enabled=settings[CONF_DRIFT_DETECTION_ENABLED],
        bleed_offset_days=settings[CONF_BLEED_OFFSET_DAYS],
        awaiting_restart=contraception.get("awaiting_restart", False),
        awaiting_restart_since=(
            dt_date.fromisoformat(contraception["awaiting_restart_since"])
            if contraception.get("awaiting_restart_since")
            else None
        ),
        watchdog_days=settings[CONF_WATCHDOG_DAYS],
    )

    pill_reminder_tag = notifications.notification_tag(entry.entry_id, notifications.TAG_PILL_REMINDER)
    conversation_tag = notifications.notification_tag(entry.entry_id, notifications.TAG_CONVERSATION)

    if state.reminder_suppressed:
        # Boundary 3 / non-negotiable 10: only an explicit user switch may
        # suppress a reminder - `state.reminder_suppressed` is only ever
        # true because of one of those three blockers (structurally
        # guaranteed, see pack_state.py's test suite), so clearing
        # everything and stopping here is always the correct call, not a
        # silent-failure risk.
        await notifications.async_clear_owner_notification(hass, entry, pill_reminder_tag)
        await notifications.async_clear_owner_notification(hass, entry, conversation_tag)
        blocked = ", ".join(b.id for b in state.blockers if b.suppresses_reminder)
        return f"blocker aktivní ({blocked}), nic se neposílá"

    side_notes: list[str] = []
    current_cycle_start = state.cycle_start.isoformat()
    # v0.10.2 (#6): the cycle that just ended, for the skip-ended notice.
    previous_cycle_start = (
        state.cycle_start - timedelta(days=pm.pack_cycle_length(pack_size, pause_days))
    ).isoformat()

    # -- pack running low (once per pack) --------------------------------
    days_left = pm.days_until_pack_ends(state.day, pack_size)
    # Dedup key is the *current* cycle's own start date, not the stored
    # pack_start_date - that one never changes once set (day_in_pack() wraps
    # to the next pack automatically via modulo, on purpose, so nothing has
    # to be re-pressed each cycle - see pill_math.py). Keying off the raw
    # pack_start_date meant this notification only ever fired once, for the
    # very first pack, and then silently never again for any later
    # automatic cycle.
    restock_tag = notifications.notification_tag(entry.entry_id, notifications.TAG_RESTOCK)
    restock_due = (
        pm.is_pill_day(state.day, pack_size) and days_left <= settings[CONF_RESTOCK_DAYS_BEFORE]
    )
    if restock_due and notif_state["restock_notified_for"] != current_cycle_start:
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_CONTRACEPTION_RESTOCK,
            title="Perioder",
            general_message="Antikoncepční balení brzy dojde.",
            detailed_message=f"Antikoncepční balení brzy dojde - zbývá {days_left} dní aktivních tablet.",
            data={"tag": restock_tag, "group": notifications.NOTIFICATION_GROUP},
        )
        await data.async_mark_restock_notified(current_cycle_start)
        side_notes.append("odesláno upozornění na docházející balení")
    elif not restock_due and (
        notif_state["restock_notification_active"]
        # Self-heal for pushes sent BEFORE v0.10.1: they predate the
        # "is it showing" flag, so the only evidence they went out is the
        # dedup key. Same self-healing approach v0.9.37 took for the pill
        # reminder - a fix that only helps notifications sent after the fix
        # leaves the actual stale ones on the phone forever. One-shot:
        # async_mark_restock_notification_cleared() nulls the dedup key.
        or notif_state["restock_notified_for"] is not None
    ):
        # v0.10.1: the pack is no longer running out (pause reached, or
        # pack_start_date corrected) - take the push back down. Until this,
        # TAG_RESTOCK and TAG_LOW_STOCK were the only kinds with no
        # proactive clear, so a stale "balení brzy dojde" sat in the
        # supporters' shades forever and read as a live warning. Hit live
        # 2026-09-01: the wrong pack model pinned pack_days_remaining at 0,
        # the notice fired, and it was still showing long after the model
        # was fixed. See notifications.py's module note.
        await notifications.async_clear_supporter_notifications(
            hass, entry, CATEGORY_CONTRACEPTION_RESTOCK, restock_tag
        )
        await data.async_mark_restock_notification_cleared()
        side_notes.append("zhasnuto neaktuální upozornění na docházející balení")

    # -- physical stock low, once until restocked (v0.8.0) -----------------
    # Separate signal from the pack-days-remaining check above: that one is
    # about the *current pack* (its active days are running out); this one
    # is about the real count in number.*_pills_in_stock (is there actually a
    # next pack at home, or is it time to buy more).
    low_stock_tag = notifications.notification_tag(entry.entry_id, notifications.TAG_LOW_STOCK)
    # v0.10.2 (#15): `pills_in_stock` defaults to 0, so on a brand-new entry
    # the very first engine run pushed "Doma zbývá jen 0 tablet(y)" to the
    # owner and every supporter before anyone could enter a count. An empty
    # pill_log means nothing has ever been tracked - treat the count as
    # unknown rather than as zero.
    stock_ever_established = bool(contraception["pill_log"]) or data.pills_in_stock > 0
    low_stock_due = stock_ever_established and data.pills_in_stock <= settings[CONF_LOW_STOCK_THRESHOLD]
    if low_stock_due and not notif_state["low_stock_notified"]:
        low_stock_data = {
            "tag": low_stock_tag,
            "group": notifications.NOTIFICATION_GROUP,
        }
        await notifications.async_notify_owner(
            hass,
            entry,
            "💊 Dochází zásoba",
            f"Doma zbývá jen {data.pills_in_stock} tablet(y) antikoncepce - je čas dokoupit.",
            data=low_stock_data,
            perioder_data=data,
        )
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_CONTRACEPTION_RESTOCK,
            title="Perioder",
            general_message="Dochází zásoba antikoncepčních tablet doma.",
            detailed_message=f"Doma zbývá jen {data.pills_in_stock} tablet(y) antikoncepce.",
            data=low_stock_data,
        )
        await data.async_mark_low_stock_notified()
        side_notes.append("odesláno upozornění na nízkou zásobu")
    elif not low_stock_due and (
        notif_state["low_stock_notification_active"]
        # Same pre-v0.10.1 self-heal as the restock branch above.
        or notif_state["low_stock_notified"]
    ):
        # v0.10.1, same reasoning as the restock clear above. Note this
        # cannot key off `low_stock_notified`: async_set_pills_in_stock()
        # resets that the moment the admin confirms a new count, while the
        # old push is still showing - hence the separate "is it showing"
        # flag in storage.py.
        await notifications.async_clear_owner_notification(hass, entry, low_stock_tag)
        await notifications.async_clear_supporter_notifications(
            hass, entry, CATEGORY_CONTRACEPTION_RESTOCK, low_stock_tag
        )
        await data.async_mark_low_stock_notification_cleared()
        side_notes.append("zhasnuto neaktuální upozornění na nízkou zásobu")

    # -- B5: conditional stock check, day before the new pack ---------------
    # Only if stock is actually short - with a healthy count this never
    # fires, which is the whole point (PARAMETERS-AND-UI.md 2.2/B5).
    # v0.10.2 (#8): day_in_pack() is 1-based, so the last day of the cycle -
    # where pause_ends_in == 1 and "Zítra" is actually true - is
    # `pack_cycle_length`, not one less. The old value made the message a day
    # early and disagreed with pack_state's own low_pills_for_pack blocker,
    # which correctly keys off pause_ends_in == 1.
    day_before_restart = pm.pack_cycle_length(pack_size, pause_days)
    if (
        state.phase == pack_state.PHASE_PAUSE
        and state.day == day_before_restart
        and data.pills_in_stock < pack_size
        and notif_state.get("stock_check_notified_for") != current_cycle_start
        and now >= datetime.combine(today, pack_start_notify_time)
    ):
        await notifications.async_notify_owner(
            hass,
            entry,
            "💊 Zítra nové platíčko",
            f"Zítra začíná nové platíčko. Máš ho doma? (Doma je jich jen {data.pills_in_stock}.)",
            data={
                "actions": notifications.stock_check_actions(entry.entry_id),
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_STOCK_CHECK),
                "group": notifications.NOTIFICATION_GROUP,
            },
            perioder_data=data,
        )
        await data.async_mark_stock_check_notified(current_cycle_start)
        side_notes.append("odeslán dotaz na zásobu pro nové platíčko")

    # v0.10.2 (#4): the four branches below (skip-ended, catch-up, drift,
    # watchdog) had no time condition and no scheduler candidate, so the only
    # scheduled moment their condition could ever be observed was
    # _next_local_midnight() - they all landed on her phone at 00:00, at
    # `critical` intensity, which bypasses silent mode. Gating them on the
    # morning time also means they can no longer swallow the evening
    # reminder: by 21:00 each one's own dedup key is already set for today.
    morning_due = now >= datetime.combine(today, pack_start_notify_time)

    # -- M8 phase C: skip-ended notice ---------------------------------------
    # The moment a skipped pack's cycle rolls over into a new one (the
    # switch has "self-cleared" - see pack_state.py's `skipped` check and
    # switch.py's `SkipCurrentPackSwitch`), say so once before the ordinary
    # pack-start/reminder flow below (NOTIFICATION-LOGIC-PLAN.md 6.5).
    if (
        morning_due
        and state.day == 1
        # v0.10.2 (#6): only when the skip applied to the cycle that just
        # ENDED. `skip_pack_for` is never nulled (the switch self-clears by
        # comparing keys, not by writing), so "is not None and != current"
        # was true for every future cycle forever - the notice repeated on
        # day 1 of every pack until the field happened to be overwritten.
        and contraception.get("skip_pack_for") == previous_cycle_start
        and notif_state.get("pack_start_notified_for") != current_cycle_start
    ):
        await notifications.async_notify_owner(
            hass,
            entry,
            "💊 Nové platíčko",
            "Nové balení začíná, vynechání skončilo.",
            # v0.10.2 (#7): this was the one send in the package with no tag
            # at all - TAG_SKIP_ENDED was defined and never used. With #6 it
            # stacked in the shade indefinitely: the v0.9.37 bug.
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_SKIP_ENDED),
                "group": notifications.NOTIFICATION_GROUP,
            },
            perioder_data=data,
        )
        await data.async_mark_pack_start_notified(current_cycle_start)
        side_notes.append("odeslána zpráva o konci vynechání balení")

    # -- M8 phase C: catch-up prompt (PARAMETERS-AND-UI.md 4.2b) -------------
    if morning_due and state.phase != pack_state.PHASE_SKIPPED:
        unconfirmed = _unconfirmed_pill_days(contraception, pack_start, pack_size, pause_days, today)
        # v0.10.2 (#12): key on the EARLIEST unconfirmed day, not the latest.
        # The latest moves every day a run grows, so the prompt was re-sent
        # daily on top of the reminder and up to three escalations - against
        # "at most one open question". The earliest is stable for the whole
        # run and only changes once the run itself does.
        if len(unconfirmed) >= 2 and notif_state.get("catchup_notified_for") != unconfirmed[0].isoformat():
            dashboard_path = settings.get(CONF_OWNER_DASHBOARD_PATH)
            catchup_data = {
                "actions": notifications.catchup_actions(entry.entry_id),
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_CATCHUP),
                "group": notifications.NOTIFICATION_GROUP,
            }
            if dashboard_path:
                catchup_data["clickAction"] = dashboard_path
            await notifications.async_notify_owner(
                hass,
                entry,
                "💊 Chybí potvrzení",
                f"Chybí potvrzení za {_format_czech_date_list(unconfirmed)}. Vzala jsi je?",
                data=catchup_data,
                perioder_data=data,
            )
            await data.async_mark_catchup_notified(unconfirmed[0].isoformat())
            side_notes.append("odeslán dotaz na dodatečné potvrzení tablet")

    prefix = (", ".join(side_notes) + "; ") if side_notes else ""

    # -- WAIT_RESTART conversation (B3/B4) ----------------------------------
    if state.conversation == pack_state.CONV_WAIT_RESTART:
        if not contraception.get("awaiting_restart", False):
            # First time this triggers this cycle - latch it (see
            # pack_state.evaluate()'s docstring for why this can't just be
            # re-derived from pack_start_date/day_in_pack every run), and
            # silently record the assumed period start if ASK_PERIOD was
            # never answered (B4) - never overwrites a value she already
            # confirmed via ASK_PERIOD.
            await data.async_set_awaiting_restart(True, since=today)
            period_confirmed_this_cycle = (
                data.last_period_start is not None and data.last_period_start >= state.cycle_start
            )
            if not period_confirmed_this_cycle:
                assumed_start = state.cycle_start + timedelta(days=pack_size + settings[CONF_BLEED_OFFSET_DAYS])
                await data.async_set_last_period_start(assumed_start, source="assumed")
                side_notes.append(f"perioda tiše odhadnuta na {assumed_start.isoformat()} (assumed)")
                prefix = (", ".join(side_notes) + "; ") if side_notes else ""
        if now < datetime.combine(today, reminder_time):
            return prefix + f"čeká se na čas dotazu na nové platíčko (nastaveno na {reminder_time.strftime('%H:%M')})"
        if notif_state.get("wait_restart_notified_on") == today.isoformat():
            return prefix + "dotaz na nové platíčko dnes už odeslán, čeká se na odpověď"
        await notifications.async_clear_owner_notification(hass, entry, pill_reminder_tag)
        await notifications.async_notify_owner(
            hass,
            entry,
            "💊 Nové platíčko?",
            "Začínáš nové platíčko?",
            data={
                "actions": notifications.wait_restart_actions(entry.entry_id),
                "tag": conversation_tag,
                "group": notifications.NOTIFICATION_GROUP,
            },
            perioder_data=data,
        )
        await data.async_mark_wait_restart_notified(today)
        return prefix + "odeslán dotaz na nové platíčko (WAIT_RESTART)"

    # -- ASK_PERIOD conversation (B3) ---------------------------------------
    if state.conversation == pack_state.CONV_ASK_PERIOD:
        if now < datetime.combine(today, pack_start_notify_time):
            return prefix + f"čeká se na čas dotazu na periodu (nastaveno na {pack_start_notify_time.strftime('%H:%M')})"
        if notif_state.get("ask_period_notified_on") == today.isoformat():
            return prefix + "dotaz na periodu dnes už odeslán, čeká se na odpověď"
        await notifications.async_notify_owner(
            hass,
            entry,
            "🩸 Perioda?",
            "Začala perioda?",
            data={
                "actions": notifications.ask_period_actions(entry.entry_id),
                "tag": conversation_tag,
                "group": notifications.NOTIFICATION_GROUP,
            },
            perioder_data=data,
        )
        await data.async_mark_ask_period_notified(today)
        return prefix + "odeslán dotaz na periodu (ASK_PERIOD)"

    # -- M8 phase D: long pause (v0.10.2, #10) -------------------------------
    # `long_pause_notified_for` was declared in NotificationState and
    # defaulted, but read and written by nobody - the message existed only as
    # an attention blocker and never went out as a push, though
    # PARAMETERS-AND-UI.md 2.2 requires both. Fact plus a pointer to the
    # leaflet, once per cycle, nothing more (boundary 2: no day count of lost
    # protection, no recommendation).
    long_pause_blocker = next((b for b in state.blockers if b.id == "long_pause"), None)
    if (
        morning_due
        and long_pause_blocker is not None
        and notif_state.get("long_pause_notified_for") != current_cycle_start
    ):
        await notifications.async_notify_owner(
            hass,
            entry,
            "🌙 Dlouhá pauza",
            long_pause_blocker.message,
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_LONG_PAUSE),
                "group": notifications.NOTIFICATION_GROUP,
            },
            perioder_data=data,
        )
        await data.async_mark_long_pause_notified(current_cycle_start)
        side_notes.append("odeslána zpráva o dlouhé pauze")

    # -- M8 phase D: drift notification (NOTIFICATION-LOGIC-PLAN.md 6.6 rule 4) --
    # Only reached once no conversation is open (both blocks above already
    # `return`ed otherwise) - same "at most one open question" ethos as
    # PARAMETERS-AND-UI.md 2.2, just not formalised as a CONV_* state.
    if (
        morning_due
        and state.drift is not None
        and notif_state.get("drift_notified_for") != current_cycle_start
    ):
        proposed = state.drift.proposed_pack_start
        if proposed is not None:
            await notifications.async_notify_owner(
                hass,
                entry,
                "🧭 Rozvrh nesedí",
                f"Rozvrh nesedí: {state.drift.evidence}. Navrhuji posunout začátek balení na "
                f"{proposed.day}. {proposed.month}.",
                data={
                    "actions": notifications.drift_actions(entry.entry_id, proposed.isoformat()),
                    "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_DRIFT),
                    "group": notifications.NOTIFICATION_GROUP,
                },
                perioder_data=data,
            )
            await data.async_mark_drift_notified(current_cycle_start)
            return prefix + f"odesláno upozornění na možný posun rozvrhu (návrh {proposed.isoformat()})"
        # D3 (low confidence, no proposal) - surfaced via sensor.*_attention
        # already (the "watchdog_silence"/"pack_drift" blockers cover the
        # same ground); not escalated to a push since there's nothing
        # actionable to offer ([Posunout] needs a date). Deliberately does
        # NOT mark drift_notified_for here - a D3 signal is meant to keep
        # showing on the attention sensor for as long as it holds, not be
        # dismissed by a push that was never sent.

    # -- M8 phase D: watchdog (NOTIFICATION-LOGIC-PLAN.md 6.4) ---------------
    if morning_due and state.watchdog_days_silent is not None:
        last_notified_raw = notif_state.get("watchdog_notified_on")
        due = last_notified_raw is None or (
            today - dt_date.fromisoformat(last_notified_raw)
        ).days >= settings[CONF_WATCHDOG_DAYS]
        if due:
            await notifications.async_notify_owner(
                hass,
                entry,
                "🐕 Kontrola",
                f"Už {state.watchdog_days_silent} dní se nepotvrdil žádný prášek. Je všechno v pořádku?",
                data={
                    "actions": notifications.watchdog_actions(entry.entry_id),
                    "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_WATCHDOG),
                    "group": notifications.NOTIFICATION_GROUP,
                },
                perioder_data=data,
            )
            await data.async_mark_watchdog_notified(today)
            return prefix + f"odeslána kontrola ticha ({state.watchdog_days_silent} dní)"

    # -- ordinary daily reminder / escalation / missed-dose alert -----------
    if state.phase != pack_state.PHASE_PILL:
        # v0.9.37: proactively clear any lingering "Čas na prášek" / "...
        # nepotvrzeno" notification the moment a pause day is reached -
        # self-heals notifications that piled up before this version (no
        # tag meant no automatic replace) and covers any future edge case
        # where a reminder somehow went out on the very last active day and
        # was never dismissed. See notifications.py's module note.
        await notifications.async_clear_owner_notification(hass, entry, pill_reminder_tag)
        return prefix + "dnes je pauza balení, není co připomínat"
    logged_today = contraception["pill_log"].get(today.isoformat())
    if logged_today is not None and logged_today["status"] == "taken":
        await notifications.async_clear_owner_notification(hass, entry, pill_reminder_tag)
        return prefix + "dnešní dávka je už potvrzená jako vzatá"
    # A "missed" entry does NOT stop here - escalation keeps nagging the
    # owner (up to escalation_max_count) even after the day's status has
    # flipped to "missed"; only an actual "taken" confirmation ends it.
    if now < datetime.combine(today, reminder_time):
        return prefix + f"ještě není čas denní připomínky (nastaveno na {reminder_time.strftime('%H:%M')})"

    # B3/LAST_PILL: fold the "poslední tableta" heads-up into the ordinary
    # reminder text instead of a separate notification - text only, the
    # actions stay the same two-button [Vzal(a) jsem][Odložit].
    last_pill_note = " Poslední tableta z platíčka, zítra začíná pauza." if state.day == pack_size else ""

    # v0.9.20: merges in the configured push intensity (quiet/normal/urgent/
    # critical - see notifications.INTENSITY_DATA) alongside the actionable
    # buttons. Only the owner's reminder + escalation use this - not the
    # supporter or low-stock notifications, which stay at plain defaults.
    pill_action_data = {
        **notifications.intensity_data(settings[CONF_NOTIFICATION_INTENSITY]),
        "actions": notifications.pill_actions(entry.entry_id),
        "tag": pill_reminder_tag,
        "group": notifications.NOTIFICATION_GROUP,
    }

    if notif_state["last_reminder_date"] != today.isoformat():
        # Always send *today's* initial reminder, even if snoozed_until is
        # still sitting in the future - a snooze ("Odložit") is only meant to
        # postpone the escalation nag after today's reminder already went
        # out, never block the next day's fresh one. Checking
        # last_reminder_date before the snooze check (v0.9.17) also self-heals
        # a snooze stuck in the future for any reason (a leftover value from
        # the pre-0.9.16 clock bug, an unusually long escalation_repeat_minutes,
        # ...) - previously that stale value permanently blocked every future
        # reminder, since only a successful send (async_mark_reminder_sent,
        # right below) ever clears it - a deadlock, since a blocked reminder
        # can never reach the call that would unblock it.
        await notifications.async_notify_owner(
            hass,
            entry,
            "💊 Čas na prášek",
            f"Nezapomeň dnes vzít antikoncepci.{last_pill_note}",
            data=pill_action_data,
            perioder_data=data,
        )
        await data.async_mark_reminder_sent(today)
        return prefix + "odeslána denní připomínka ownerovi" + (" (poslední tableta)" if last_pill_note else "")

    # Only past this point (today's initial reminder already sent) does a
    # snooze apply - it postpones the escalation nag, not the daily reminder.
    snoozed_until = notif_state.get("snoozed_until")
    if snoozed_until and now < datetime.fromisoformat(snoozed_until):
        return prefix + f"odloženo přes 'Odložit' do {datetime.fromisoformat(snoozed_until).strftime('%H:%M')}"

    grace_end = datetime.combine(today, reminder_time) + timedelta(
        minutes=settings[CONF_ESCALATION_GRACE_MINUTES]
    )
    if now < grace_end:
        return prefix + f"připomínka odeslána, grace perioda běží do {grace_end.strftime('%H:%M')}"

    # B2/S1: the escalation gains a third action ("Vzala jsem, jen
    # nepotvrdila") - still exactly 3, the Companion app's hard cap.
    escalation_action_data = {**pill_action_data, "actions": notifications.escalation_actions(entry.entry_id)}

    if notif_state["escalation_count"] == 0:
        # first time crossing into "missed" today - this is the moment the
        # sensor's status also flips to "missed" (same grace period), so
        # persist it and tell everyone who's subscribed.
        await data.async_log_pill_missed(today)

        # v0.11.0 (M11): this one deliberately keeps the RAW estimate and does
        # not pass `ovulation_suppressed=`. We are inside the branch that has
        # just recorded a missed dose, which is precisely the case where the
        # suppression claim stops holding - see
        # `pill_math.is_ovulation_suppressed()`. Suppressing the warning here
        # would silence it exactly when it matters.
        fertility_note = ""
        last_start = data.last_period_start
        if last_start is not None:
            cycle_day = cm.cycle_day(last_start, today)
            if cm.fertility(cycle_day, effective_cycle_length(entry, data)) == FERTILITY_FERTILE:
                fertility_note = " Dnes je navíc plodné okno - zvaž zálohovou ochranu."

        await notifications.async_notify_owner(
            hass,
            entry,
            "⚠️ Antikoncepce nepotvrzena",
            f"Dnešní dávka nebyla potvrzena.{fertility_note}",
            data=escalation_action_data,
            perioder_data=data,
        )
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_MISSED_DOSE,
            title="Perioder",
            general_message="Vynechaná dávka antikoncepce.",
            detailed_message=f"Dnešní dávka antikoncepce nebyla potvrzena.{fertility_note}",
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_MISSED_DOSE),
                "group": notifications.NOTIFICATION_GROUP,
            },
        )
        await data.async_mark_escalation_sent(now)
        return prefix + "dávka označena jako vynechaná, odeslána 1. eskalace"

    if notif_state["escalation_count"] >= settings[CONF_ESCALATION_MAX_COUNT]:
        return prefix + f"dosažen max. počet eskalací ({settings[CONF_ESCALATION_MAX_COUNT]}), dál se nenaguje"

    last_escalation_at = notif_state["last_escalation_at"]
    last_escalation_dt = datetime.fromisoformat(last_escalation_at) if last_escalation_at else grace_end
    minutes_since = (now - last_escalation_dt).total_seconds() / 60
    if minutes_since >= settings[CONF_ESCALATION_REPEAT_MINUTES]:
        await notifications.async_notify_owner(
            hass,
            entry,
            "⚠️ Stále nepotvrzeno",
            "Připomínka: dnešní dávka antikoncepce pořád není potvrzená.",
            data=escalation_action_data,
            perioder_data=data,
        )
        await data.async_mark_escalation_sent(now)
        return prefix + f"odeslána eskalace č. {notif_state['escalation_count'] + 1}"

    minutes_left = round(settings[CONF_ESCALATION_REPEAT_MINUTES] - minutes_since)
    return prefix + f"čekám na další eskalaci (za cca {minutes_left} min)"


async def _async_check_cycle_notifications(
    hass: HomeAssistant, entry: ConfigEntry, data: PerioderData
) -> str:
    """Transition-triggered supporter notifications for the menstrual cycle
    itself (v0.9.29) - closes the M4 scope note in this module's docstring.

    Three independent, once-per-cycle notices:
      - "blížící se perioda" (CATEGORY_PERIOD), `period_heads_up_days`
        before the predicted start;
      - PMS window just started (CATEGORY_PMS), the moment `today` reaches
        the automatic `pms_window` start (the manual PMS override is a
        display-only concept - see cycle_math.is_pms_active() - it doesn't
        have a "start date" of its own, so it's not consulted here);
      - fertile window just started (CATEGORY_FERTILITY).

    Deliberately does NOT gate on `contraception.active` (unlike
    `_async_check_contraception_notifications()`) - the cycle is tracked
    whether or not the owner is also on contraception (see const.GOALS).
    Still respects `notif_state["paused"]`, same as every other supporter
    notification (ANALYZA-A-ROADMAP.md section 2.8 - pause mutes *all* of
    them, not just the contraception ones).

    Each notice is a dedup-by-cycle one-shot - same `restock_notified_for`
    pattern as the contraception check (keyed to a value that moves forward
    every cycle on its own, so it fires again automatically next cycle
    without anything having to re-arm it by hand) - not a literal
    "yesterday vs. today" comparison, since this only actually runs at the
    exact instants `_compute_next_check_at()` schedules it for, not
    continuously; see that function for the matching candidates.

    Returns a short Czech summary for the debug trace, same convention as
    `_async_check_contraception_notifications()`.
    """
    last_start = data.last_period_start
    if last_start is None:
        return "cyklus zatím nemá zapsaný začátek periody, není co hlídat"

    notif_state = data.notifications
    if notif_state["paused"]:
        return "cyklus: notifikace jsou pozastavené"

    settings = get_settings(entry)
    today = local_today()
    cycle_length = effective_cycle_length(entry, data)
    next_start = cm.next_period_date(last_start, cycle_length, today)
    next_start_key = next_start.isoformat()
    fertility_key = last_start.isoformat()

    sent: list[str] = []

    # -- blížící se perioda (N dní předem, 0 = vypnuto) ---------------------
    heads_up_days = settings[CONF_PERIOD_HEADS_UP_DAYS]
    if (
        heads_up_days > 0
        and notif_state.get("period_notified_for") != next_start_key
        and today >= next_start - timedelta(days=heads_up_days)
    ):
        days_left = (next_start - today).days
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_PERIOD,
            title="Perioder",
            general_message="Blíží se perioda.",
            detailed_message=f"Perioda se předpokládá za {days_left} dní ({next_start.strftime('%d.%m.')}).",
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_PERIOD_HEADS_UP),
                "group": notifications.NOTIFICATION_GROUP,
            },
        )
        await data.async_mark_period_notified(next_start_key)
        sent.append("blížící se perioda")

    # -- start PMS okna (0 = vypnuto) -----------------------------------------
    pms_days = settings[CONF_PMS_WINDOW_DAYS]
    if pms_days > 0:
        pms_start, _pms_end = cm.pms_window(next_start, pms_days)
        if notif_state.get("pms_notified_for") != next_start_key and today >= pms_start:
            await notifications.async_notify_supporters(
                hass,
                entry,
                CATEGORY_PMS,
                title="Perioder",
                general_message="Začíná PMS okno - buď ohleduplný/á.",
                detailed_message=(
                    f"Začíná PMS okno ({pms_days} dní před predikovanou periodou "
                    f"{next_start.strftime('%d.%m.')})."
                ),
                data={
                    "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_PMS_WINDOW),
                    "group": notifications.NOTIFICATION_GROUP,
                },
            )
            await data.async_mark_pms_notified(next_start_key)
            sent.append("start PMS okna")

    # -- start plodného okna --------------------------------------------------
    #
    # v0.11.0 (M11): skipped entirely while ovulation is suppressed. Telling
    # supporters "Začíná plodné okno" about someone taking hormonal
    # contraception correctly is the same false statement `sensor.*_fertility`
    # used to make - and with contraception active the window's dates come
    # from `effective_cycle_length()`, i.e. the pack rhythm, so it is not even
    # a bad estimate, it is an arbitrary one. Deliberately does NOT mark the
    # dedup key: if contraception stops mid-cycle the notification should
    # still be able to fire for the window it is actually in.
    fertile_start, fertile_end = cm.fertile_window_dates(last_start, cycle_length)
    if (
        notif_state.get("fertility_notified_for") != fertility_key
        and today >= fertile_start
        and not ovulation_suppressed(entry, data)
    ):
        # M8 phase D (NOTIFICATION-LOGIC-PLAN.md 6.5) - while contraception
        # isn't actually protecting (off entirely, or this pack cycle is
        # being skipped) and the goal is explicitly "avoid", sensor.*_fertility
        # stops being decorative - state the fact, never a recommendation
        # (boundary 2: no "you should").
        unprotected_suffix = ""
        if settings[CONF_GOAL] == GOAL_AVOID:
            contraception = data.contraception
            pack_start_raw = contraception.get("pack_start_date")
            currently_skipped = False
            if contraception.get("active") and pack_start_raw:
                cycle_key = pm.current_pack_start(
                    dt_date.fromisoformat(pack_start_raw),
                    today,
                    settings[CONF_PACK_SIZE],
                    settings[CONF_PAUSE_DAYS],
                ).isoformat()
                currently_skipped = contraception.get("skip_pack_for") == cycle_key
            if not contraception.get("active") or currently_skipped:
                unprotected_suffix = " (bez antikoncepce)"
        await notifications.async_notify_supporters(
            hass,
            entry,
            CATEGORY_FERTILITY,
            title="Perioder",
            general_message=f"Začíná plodné okno.{unprotected_suffix}",
            detailed_message=f"Začíná plodné okno (do {fertile_end.strftime('%d.%m.')}).{unprotected_suffix}",
            data={
                "tag": notifications.notification_tag(entry.entry_id, notifications.TAG_FERTILITY_WINDOW),
                "group": notifications.NOTIFICATION_GROUP,
            },
        )
        await data.async_mark_fertility_notified(fertility_key)
        sent.append("start plodného okna")

    if not sent:
        return "cyklus: nic nového k odeslání"
    return "cyklus: odesláno - " + ", ".join(sent)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)

    if not hass.data.get(DOMAIN):
        for service in _ALL_SERVICES:
            hass.services.async_remove(DOMAIN, service)
        unsub = hass.data.pop(_ACTION_LISTENER_KEY, None)
        if unsub is not None:
            unsub()

    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete what the integration leaves behind (v0.12.0).

    The Store file first: it is a health record, it is keyed by `entry_id`, and
    a new entry never gets the same id - so once the entry is gone nothing can
    read it any more, it would only sit in `.storage` (and every backup)
    unnoticed. Then, with the last cycle owner, the card's Lovelace resource.
    """
    await PerioderData(hass, entry.entry_id).async_remove()
    if any(other.entry_id != entry.entry_id for other in hass.config_entries.async_entries(DOMAIN)):
        return
    await JSModuleRegistration(hass).async_unregister()
    hass.data[_FRONTEND_REMOVED_KEY] = True


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_LOG_PERIOD_START):
        return

    async def handle_log_period_start(call: ServiceCall) -> None:
        log_date = call.data.get("date", local_today())
        if log_date > local_today():
            raise ValueError("Cannot log a period start in the future")
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_last_period_start(log_date)
        # v0.10.2 (#5): the entity equivalents all reschedule after writing
        # (time.py's docstring explains why); the services did not, so a
        # change made from an automation, voice or NFC stayed invisible until
        # the next accidental wake - up to the 6h heartbeat.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_PERIOD_START,
        handle_log_period_start,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Optional("date"): cv.date}),
    )

    async def handle_log_period_end(call: ServiceCall) -> None:
        log_date = call.data["date"]
        if log_date > local_today():
            raise ValueError("Cannot log a period end in the future")
        data = _get_entry_data(hass, call.data["config_entry_id"])
        last_start = data.last_period_start
        if last_start is not None and log_date < last_start:
            raise ValueError("Period end cannot be before its logged start")
        await data.async_set_last_period_end(log_date)
        # v0.10.2 (#5): the entity equivalents all reschedule after writing
        # (time.py's docstring explains why); the services did not, so a
        # change made from an automation, voice or NFC stayed invisible until
        # the next accidental wake - up to the 6h heartbeat.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_PERIOD_END,
        handle_log_period_end,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Required("date"): cv.date}),
    )

    async def handle_set_pms_override(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_pms_override(_PMS_OVERRIDE_VALUES[call.data["value"]])

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PMS_OVERRIDE,
        handle_set_pms_override,
        schema=vol.Schema(
            {**_ENTRY_TARGET_SCHEMA, vol.Required("value"): vol.In(_PMS_OVERRIDE_VALUES)}
        ),
    )

    async def handle_log_pill_taken(call: ServiceCall) -> None:
        log_date = call.data.get("date", local_today())
        if log_date > local_today():
            raise ValueError("Cannot log a dose taken in the future")
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_log_pill_taken(log_date)
        # v0.10.2 (#5): the entity equivalents all reschedule after writing
        # (time.py's docstring explains why); the services did not, so a
        # change made from an automation, voice or NFC stayed invisible until
        # the next accidental wake - up to the 6h heartbeat.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_PILL_TAKEN,
        handle_log_pill_taken,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Optional("date"): cv.date}),
    )

    async def handle_start_new_pack(call: ServiceCall) -> None:
        start_date = call.data.get("date", local_today())
        if start_date > local_today():
            raise ValueError("Cannot start a pack in the future")
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_start_new_pack(start_date)
        # v0.10.2 (#5): the entity equivalents all reschedule after writing
        # (time.py's docstring explains why); the services did not, so a
        # change made from an automation, voice or NFC stayed invisible until
        # the next accidental wake - up to the 6h heartbeat.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_START_NEW_PACK,
        handle_start_new_pack,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Optional("date"): cv.date}),
    )

    async def handle_set_contraception_active(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_contraception_active(call.data["active"])
        # v0.10.2 (#5): the entity equivalents all reschedule after writing
        # (time.py's docstring explains why); the services did not, so a
        # change made from an automation, voice or NFC stayed invisible until
        # the next accidental wake - up to the 6h heartbeat.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_CONTRACEPTION_ACTIVE,
        handle_set_contraception_active,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Required("active"): cv.boolean}),
    )

    async def handle_update_settings(call: ServiceCall) -> None:
        entry = _get_entry(hass, call.data["config_entry_id"])
        updates = {}
        for key, value in call.data.items():
            if key == "config_entry_id" or value is None:
                continue
            # cv.time validates the input but yields a datetime.time object;
            # settings.py/pill_math.py/calendar.py all expect an isoformat
            # string here (same shape TimeSelector produces in Config/Options
            # Flow), and a bare time object isn't JSON-serializable for the
            # config entry store anyway.
            if key in (CONF_REMINDER_TIME, CONF_PACK_START_NOTIFY_TIME):
                value = value.isoformat()
            updates[key] = value
        if not updates:
            return
        merged = {**get_settings(entry), **updates}
        if merged[CONF_CYCLE_LENGTH] <= merged[CONF_PERIOD_DURATION]:
            raise ValueError("Cycle length must be longer than period duration")
        base = dict(entry.options) if entry.options else dict(entry.data)
        base.update(updates)
        hass.config_entries.async_update_entry(entry, options=base)
        # Same staleness issue time.py's reminder-time entity had (v0.9.21) -
        # this writes entry.options directly, same as that entity, so it
        # needs the same nudge.
        data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if data is not None and data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_SETTINGS,
        handle_update_settings,
        schema=vol.Schema(
            {
                **_ENTRY_TARGET_SCHEMA,
                vol.Optional(CONF_CYCLE_LENGTH): vol.All(vol.Coerce(int), vol.Range(min=15, max=60)),
                vol.Optional(CONF_PERIOD_DURATION): vol.All(vol.Coerce(int), vol.Range(min=1, max=14)),
                vol.Optional(CONF_GOAL): vol.In(GOALS),
                vol.Optional(CONF_PMS_WINDOW_DAYS): vol.All(vol.Coerce(int), vol.Range(min=0, max=10)),
                vol.Optional(CONF_REGIMEN_TYPE): vol.In(REGIMEN_TYPES),
                vol.Optional(CONF_PACK_SIZE): vol.All(vol.Coerce(int), vol.Range(min=1, max=90)),
                vol.Optional(CONF_PAUSE_DAYS): vol.All(vol.Coerce(int), vol.Range(min=0, max=30)),
                vol.Optional(CONF_REMINDER_TIME): cv.time,
                vol.Optional(CONF_OWNER_NOTIFY_DEVICE): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(integration="mobile_app")
                ),
                vol.Optional(CONF_ESCALATION_GRACE_MINUTES): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=360)
                ),
                vol.Optional(CONF_ESCALATION_REPEAT_MINUTES): vol.All(
                    vol.Coerce(int), vol.Range(min=15, max=360)
                ),
                vol.Optional(CONF_ESCALATION_MAX_COUNT): vol.All(vol.Coerce(int), vol.Range(min=0, max=20)),
                vol.Optional(CONF_RESTOCK_DAYS_BEFORE): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
                vol.Optional(CONF_PERIOD_HEADS_UP_DAYS): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
                vol.Optional(CONF_SHARED_CALENDAR_CATEGORIES): [vol.In(SHARED_CALENDAR_CATEGORIES)],
                vol.Optional(CONF_LOW_STOCK_THRESHOLD): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                vol.Optional(CONF_NOTIFICATION_INTENSITY): vol.In(NOTIFICATION_INTENSITIES),
                vol.Optional(CONF_DEBUG_NOTIFICATIONS): cv.boolean,
                vol.Optional(CONF_PACK_START_NOTIFY_TIME): cv.time,
                vol.Optional(CONF_DRIFT_DETECTION_ENABLED): cv.boolean,
                vol.Optional(CONF_WATCHDOG_DAYS): vol.All(vol.Coerce(int), vol.Range(min=0, max=14)),
                vol.Optional(CONF_BLEED_OFFSET_DAYS): vol.All(vol.Coerce(int), vol.Range(min=0, max=7)),
                vol.Optional(CONF_OWNER_DASHBOARD_PATH): cv.string,
            }
        ),
    )

    async def handle_pause_notifications(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_notifications_paused(call.data["paused"])
        # Unpausing while the previous schedule was computed under "paused"
        # (which skips every contraception-specific candidate in
        # _compute_next_check_at()) would otherwise sit until the next plain
        # heartbeat/midnight wake - nudge it immediately instead (v0.9.21).
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_PAUSE_NOTIFICATIONS,
        handle_pause_notifications,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Required("paused"): cv.boolean}),
    )

    async def handle_log_symptom(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_log_symptom(call.data["symptom"])

    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_SYMPTOM,
        handle_log_symptom,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Required("symptom"): vol.In(SYMPTOMS)}),
    )

    async def handle_export_symptom_log(call: ServiceCall) -> ServiceResponse:
        """Return the full symptom history as a service response (v0.11.0).

        Until v0.10.3 this wrote a CSV into Home Assistant's `www/` folder.
        That folder is served at `/local/<filename>` **with no
        authentication at all** - that is its documented purpose, it exists
        for public assets like dashboard images - and the filename was
        deterministic (`perioder_<slugified name>_symptoms.csv`). On any
        instance reachable from outside (Nabu Casa, a reverse proxy, a
        forwarded port) a complete symptom history was therefore
        retrievable by anyone who could guess the cycle owner's name: no
        token, no login. For a menstrual-health integration whose stated
        design principle is "everything lives in the HA instance, no cloud"
        (ANALYZA-A-ROADMAP.md sections 1 and 6) that was the worst-shaped
        hole the project could have had.

        The data now comes back over the authenticated WebSocket connection
        as a service response instead, so **nothing is written to disk** and
        there is no URL to leak, no file to rotate, and no new HTTP surface
        to maintain. Call it from Developer Tools > Actions with "Return
        response data" ticked, or from a script with `response_variable`.

        Returns both shapes because they serve different needs: `rows` for
        templates and automations, `csv` as flat text to paste into a file
        for a gynaecologist consultation (the use case section 2.4 of the
        roadmap names).
        """
        data = _get_entry_data(hass, call.data["config_entry_id"])
        rows = data.symptom_log
        return {
            "count": len(rows),
            "rows": rows,
            "csv": _rows_to_csv(rows, ["symptom", "logged_at"]),
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT_SYMPTOM_LOG,
        handle_export_symptom_log,
        schema=vol.Schema(_ENTRY_TARGET_SCHEMA),
        supports_response=SupportsResponse.ONLY,
    )

    async def handle_set_pills_in_stock(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_pills_in_stock(call.data["value"])
        # v0.9.34: re-check/reschedule immediately - same reasoning as
        # number.py's PillsInStockNumber and button.py's
        # ConfirmPillTakenButton, see _HEARTBEAT's docstring above.
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PILLS_IN_STOCK,
        handle_set_pills_in_stock,
        schema=vol.Schema(
            {**_ENTRY_TARGET_SCHEMA, vol.Required("value"): vol.All(vol.Coerce(int), vol.Range(min=0, max=500))}
        ),
    )

    async def handle_set_pill_log_range(call: ServiceCall) -> None:
        """M8 phase C (v0.9.40, PARAMETERS-AND-UI.md 5.1) - admin bulk
        repair of a date range. See storage.py's `async_set_pill_log_range()`
        for the actual semantics (adjust_stock default, logged_at: None,
        the "cleared" status).
        """
        start_date = call.data["start_date"]
        end_date = call.data["end_date"]
        if end_date < start_date:
            raise ValueError("end_date must not be before start_date")
        if end_date > local_today():
            raise ValueError("Cannot repair a range into the future")
        if (end_date - start_date).days > 120:
            raise ValueError("Range too long (max ~120 days) - split into smaller calls")
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_set_pill_log_range(
            start_date, end_date, call.data["status"], call.data.get("adjust_stock", False)
        )
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PILL_LOG_RANGE,
        handle_set_pill_log_range,
        schema=vol.Schema(
            {
                **_ENTRY_TARGET_SCHEMA,
                vol.Required("start_date"): cv.date,
                vol.Required("end_date"): cv.date,
                vol.Required("status"): vol.In(["taken", "missed", "cleared"]),
                vol.Optional("adjust_stock", default=False): cv.boolean,
            }
        ),
    )

    async def handle_export_pill_log(call: ServiceCall) -> ServiceResponse:
        """M8 phase C (v0.9.40, PARAMETERS-AND-UI.md 5.2) - same shape as
        `export_symptom_log`, plus two columns computed at export time from
        the *current* `pack_start_date` - a wrong pack model shows up as a
        column mismatch instead of something to reason out by hand.

        v0.11.0: returned as a service response rather than written into
        `www/`. See `handle_export_symptom_log()` above for why that folder
        was the wrong place for this data.
        """
        entry = _get_entry(hass, call.data["config_entry_id"])
        data = _get_entry_data(hass, call.data["config_entry_id"])
        contraception = data.contraception
        pack_start_raw = contraception.get("pack_start_date")
        pack_start = dt_date.fromisoformat(pack_start_raw) if pack_start_raw else None
        settings = get_settings(entry)
        pack_size = settings[CONF_PACK_SIZE]
        pause_days = settings[CONF_PAUSE_DAYS]
        rows = []
        for log_date_str, entry_data in sorted(contraception["pill_log"].items()):
            row = {
                "date": log_date_str,
                "status": entry_data.get("status"),
                "logged_at": entry_data.get("logged_at"),
                "modelled_day_in_pack": "",
                "modelled_is_pill_day": "",
            }
            if pack_start is not None:
                log_date = dt_date.fromisoformat(log_date_str)
                modelled_day = pm.day_in_pack(pack_start, log_date, pack_size, pause_days)
                row["modelled_day_in_pack"] = modelled_day
                row["modelled_is_pill_day"] = pm.is_pill_day(modelled_day, pack_size)
            rows.append(row)
        return {
            "count": len(rows),
            "pack_start_date": pack_start.isoformat() if pack_start else None,
            "rows": rows,
            "csv": _rows_to_csv(
                rows,
                ["date", "status", "logged_at", "modelled_day_in_pack", "modelled_is_pill_day"],
            ),
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT_PILL_LOG,
        handle_export_pill_log,
        schema=vol.Schema(_ENTRY_TARGET_SCHEMA),
        supports_response=SupportsResponse.ONLY,
    )

    async def handle_remove_period_record(call: ServiceCall) -> None:
        data = _get_entry_data(hass, call.data["config_entry_id"])
        if not await data.async_remove_period_record(call.data["date"]):
            raise ValueError(f"No period start is logged for {call.data['date']}")
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_REMOVE_PERIOD_RECORD,
        handle_remove_period_record,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Required("date"): cv.date}),
    )

    async def handle_undo_pill_taken(call: ServiceCall) -> None:
        log_date = call.data.get("date", local_today())
        data = _get_entry_data(hass, call.data["config_entry_id"])
        await data.async_undo_pill_taken(log_date)
        if data.async_request_reschedule is not None:
            await data.async_request_reschedule()

    hass.services.async_register(
        DOMAIN,
        SERVICE_UNDO_PILL_TAKEN,
        handle_undo_pill_taken,
        schema=vol.Schema({**_ENTRY_TARGET_SCHEMA, vol.Optional("date"): cv.date}),
    )
