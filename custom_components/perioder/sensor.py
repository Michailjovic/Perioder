"""Sensor platform for Perioder.

Read-only, computed on demand from stored data + today's date - nothing is
polled. Entities refresh when storage changes (a service call) and on a
periodic tick registered in __init__.py, to catch the plain passage of time
(e.g. midnight rolling the cycle day over) without any user action.
Settings (cycle_length, period_duration, ...) come from the config entry
via settings.get_settings(), not from the runtime Store - see storage.py.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import cycle_math as cm
from . import pack_state as ps
from . import pill_math as pm
from .const import (
    CONF_BLEED_OFFSET_DAYS,
    CONF_DRIFT_DETECTION_ENABLED,
    CONF_WATCHDOG_DAYS,
    DOMAIN,
    FERTILITY_LEVELS,
    SYMPTOMS,
)
from .settings import (
    effective_cycle_length,
    effective_period_duration,
    get_settings,
    get_supporters,
    ovulation_suppressed,
)
from .storage import PerioderData
from .time_util import local_now, local_today


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Perioder sensors for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            CycleDaySensor(entry, data),
            PhaseSensor(entry, data),
            FertilitySensor(entry, data),
            NextPeriodSensor(entry, data),
            ContraceptionStatusSensor(entry, data),
            PackDaysRemainingSensor(entry, data),
            LastSymptomSensor(entry, data),
            SupportersSensor(entry, data),
            NotificationDebugSensor(entry, data),
            AttentionSensor(entry, data),
        ]
    )


_PACK_STATE_CACHE: dict[str, tuple[tuple, ps.PackState]] = {}


def _evaluate_pack_state(entry: ConfigEntry, data: PerioderData) -> ps.PackState:
    """Shared by AttentionSensor and PackDaysRemainingSensor (M8, A5/A6) so
    the two entities can never disagree about what the pack is doing - both
    call `pack_state.evaluate()`, never their own bespoke math. See
    pack_state.py's module docstring.
    """
    # v0.10.2 - memoised on (entry, day, storage version). AttentionSensor
    # calls this in both native_value and extra_state_attributes,
    # PackDaysRemainingSensor calls it again, and async_save() re-renders every
    # listener - so one engine run that wrote three times triggered about a
    # dozen full evaluations, each walking up to 28 days twice for D1/D3 plus
    # up to 60 iterations in assess_watchdog(). The version counter makes
    # invalidation exact rather than guessed.
    #
    # get_settings() is deliberately NOT cached the same way: time.py and
    # select.py write straight to entry.options without a reload, so there is
    # no reliable invalidation signal, and a stale settings dict would be a
    # correctness bug rather than a slow path.
    cache_key = (data.version, local_today(), id(entry.options), id(entry.data))
    cached = _PACK_STATE_CACHE.get(entry.entry_id)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    settings = get_settings(entry)
    contraception = data.contraception
    state = ps.evaluate(
        active=contraception["active"],
        pack_start_date=(
            date.fromisoformat(contraception["pack_start_date"]) if contraception["pack_start_date"] else None
        ),
        today=local_today(),
        pack_size=settings["pack_size"],
        pause_days=settings["pause_days"],
        pill_log=contraception["pill_log"],
        pills_in_stock=data.pills_in_stock,
        low_stock_threshold=settings["low_stock_threshold"],
        skip_pack_for=contraception.get("skip_pack_for"),
        notifications_paused=data.notifications["paused"],
        last_period_start=data.last_period_start,
        last_period_end=data.last_period_end,
        # v0.10.2 (#3): D2 must see ONLY confirmed observations - see
        # pack_state.assess_drift(). Passing last_period_start here left the
        # detector validating the model it came from.
        last_confirmed_period_start=data.last_confirmed_period_start,
        period_duration=effective_period_duration(entry, data),
        drift_dismissed_for=data.notifications.get("drift_dismissed_for"),
        drift_enabled=settings[CONF_DRIFT_DETECTION_ENABLED],
        bleed_offset_days=settings[CONF_BLEED_OFFSET_DAYS],
        awaiting_restart=contraception.get("awaiting_restart", False),
        awaiting_restart_since=(
            date.fromisoformat(contraception["awaiting_restart_since"])
            if contraception.get("awaiting_restart_since")
            else None
        ),
        watchdog_days=settings[CONF_WATCHDOG_DAYS],
    )
    _PACK_STATE_CACHE[entry.entry_id] = (cache_key, state)
    return state


class _PerioderSensorBase(SensorEntity):
    """Shared plumbing: device grouping per cycle owner + storage listener."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, data: PerioderData, key: str) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = key
        self.entity_id = f"sensor.{slugify(entry.title)}_{key}"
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
    def _last_start(self) -> date | None:
        return self._data.last_period_start


class CycleDaySensor(_PerioderSensorBase):
    """Current 1-based day of the cycle."""

    _attr_native_unit_of_measurement = "d"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "cycle_day")

    @property
    def native_value(self) -> int | None:
        last_start = self._last_start
        if last_start is None:
            return None
        return cm.cycle_day(last_start, local_today())

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        if self._last_start is None:
            return {"status": "no data - call perioder.log_period_start"}
        return {}


class PhaseSensor(_PerioderSensorBase):
    """Current cycle phase: menstruation / follicular / ovulation / luteal."""

    _attr_device_class = "enum"
    _attr_options = ["menstruation", "follicular", "ovulation", "luteal"]

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "phase")

    @property
    def native_value(self) -> str | None:
        last_start = self._last_start
        if last_start is None:
            return None
        day = cm.cycle_day(last_start, local_today())
        return cm.phase(
            day, effective_cycle_length(self._entry, self._data), effective_period_duration(self._entry, self._data)
        )


class FertilitySensor(_PerioderSensorBase):
    """Current fertility level: fertile / low / safer / suppressed.

    `suppressed` (v0.11.0, M11) is reported while hormonal contraception is
    active with no dose recorded missed in the last full pack cycle. Before
    that, this sensor published a calendar estimate unconditionally - and
    because `effective_cycle_length()` derives the cycle length from the pack
    rhythm whenever contraception is active, the "fertile window" it reported
    was days 10-17 of the *pack schedule*, a number with no referent at all,
    for someone whose ovulation is suppressed. See
    `pill_math.is_ovulation_suppressed()` and `const.FERTILITY_SUPPRESSED`.
    """

    _attr_device_class = "enum"
    _attr_options = FERTILITY_LEVELS

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "fertility")

    @property
    def native_value(self) -> str | None:
        last_start = self._last_start
        if last_start is None:
            return None
        day = cm.cycle_day(last_start, local_today())
        return cm.fertility(
            day,
            effective_cycle_length(self._entry, self._data),
            ovulation_suppressed=ovulation_suppressed(self._entry, self._data),
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Say *why* the estimate is or is not being published.

        `calendar_estimate` keeps the raw calendar value visible even while
        suppressed - it is what the sensor used to report, and hiding it
        entirely would make the change hard to reason about on a dashboard.
        It is explicitly not a prediction while `suppressed` is the state.
        """
        last_start = self._last_start
        if last_start is None:
            return {}
        suppressed = ovulation_suppressed(self._entry, self._data)
        day = cm.cycle_day(last_start, local_today())
        return {
            "suppressed_by_contraception": suppressed,
            "reason": (
                "Hormonální antikoncepce je aktivní a v posledním balení nechybí "
                "žádná potvrzená dávka - kalendářní odhad plodnosti se neuplatňuje."
                if suppressed
                else "Kalendářní odhad podle délky cyklu. Není to lékařská metoda."
            ),
            "calendar_estimate": cm.fertility(day, effective_cycle_length(self._entry, self._data)),
        }


class NextPeriodSensor(_PerioderSensorBase):
    """Days until the next predicted period."""

    _attr_native_unit_of_measurement = "d"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "next_period")

    @property
    def native_value(self) -> int | None:
        last_start = self._last_start
        if last_start is None:
            return None
        return cm.days_until_next_period(last_start, effective_cycle_length(self._entry, self._data), local_today())


class ContraceptionStatusSensor(_PerioderSensorBase):
    """Today's contraception status: inactive / paused / pending / taken / missed."""

    _attr_device_class = "enum"
    _attr_options = ["inactive", "paused", "pending", "taken", "missed"]

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "contraception_status")

    @property
    def native_value(self) -> str:
        settings = get_settings(self._entry)
        contraception = self._data.contraception
        reminder_time = time.fromisoformat(settings["reminder_time"])
        return pm.pill_status(
            active=contraception["active"],
            pack_start_date=(
                date.fromisoformat(contraception["pack_start_date"])
                if contraception["pack_start_date"]
                else None
            ),
            today=local_today(),
            pack_size=settings["pack_size"],
            pause_days=settings["pause_days"],
            pill_log=contraception["pill_log"],
            now=local_now(),
            reminder_time=reminder_time,
            grace_minutes=settings["escalation_grace_minutes"],
        )

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        settings = get_settings(self._entry)
        today_entry = self._data.contraception["pill_log"].get(local_today().isoformat())
        if not today_entry or not today_entry.get("logged_at"):
            return {}
        logged_at = datetime.fromisoformat(today_entry["logged_at"])
        reminder_time = time.fromisoformat(settings["reminder_time"])
        return {
            "logged_at": today_entry["logged_at"],
            "delay_minutes": pm.delay_minutes(logged_at, local_today(), reminder_time),
        }


class PackDaysRemainingSensor(_PerioderSensorBase):
    """Days left in the current pack's active-pill part (0 on the last pill day)."""

    _attr_native_unit_of_measurement = "d"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "pack_days_remaining")

    @property
    def native_value(self) -> int | None:
        settings = get_settings(self._entry)
        contraception = self._data.contraception
        if not contraception["active"] or not contraception["pack_start_date"]:
            return None
        pack_start = date.fromisoformat(contraception["pack_start_date"])
        day = pm.day_in_pack(pack_start, local_today(), settings["pack_size"], settings["pause_days"])
        return pm.days_until_pack_ends(day, settings["pack_size"])

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        """M8, A6 - so the dashboard/status line can say e.g. "Pauza, nové
        platíčko 4. 9. (za 3 dny)" instead of a bare "paused", which is
        exactly the silence that hid the 2026-08-31 incident. See
        pack_state.PackState.next_pack_start / pause_ends_in.
        """
        contraception = self._data.contraception
        if not contraception["active"] or not contraception["pack_start_date"]:
            return {}
        state = _evaluate_pack_state(self._entry, self._data)
        return {
            "next_pack_start": state.next_pack_start.isoformat() if state.next_pack_start else None,
            "pause_ends_in": state.pause_ends_in,
        }


class LastSymptomSensor(_PerioderSensorBase):
    """Which symptom (see const.SYMPTOMS) was logged most recently, and when."""

    _attr_device_class = "enum"
    _attr_options = list(SYMPTOMS)

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "last_symptom")

    @property
    def native_value(self) -> str | None:
        symptoms = self._data.symptoms
        if not symptoms:
            return None
        return max(symptoms, key=lambda symptom: symptoms[symptom])

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        symptoms = self._data.symptoms
        if not symptoms:
            return {}
        last_symptom = max(symptoms, key=lambda symptom: symptoms[symptom])
        return {"logged_at": symptoms[last_symptom], "log_entry_count": len(self._data.symptom_log)}


class SupportersSensor(_PerioderSensorBase):
    """How many supporters are configured, with their subscriptions as attributes.

    Exists so a dashboard markdown card can show a "supporters overview"
    (ANALYZA-A-ROADMAP.md section 2.9) via `state_attr(...)`, since supporters
    themselves aren't Home Assistant entities - they're config entry options
    (see settings.py).
    """

    _attr_native_unit_of_measurement = "supporters"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "supporters")

    @property
    def native_value(self) -> int:
        return len(get_supporters(self._entry))

    @property
    def extra_state_attributes(self) -> dict[str, list[dict[str, str]]]:
        return {
            "supporters": [
                {
                    "device_id": supporter["device_id"],
                    "categories": ", ".join(supporter.get("categories", [])) or "none",
                    "detail_level": supporter.get("detail_level", "general"),
                }
                for supporter in get_supporters(self._entry)
            ]
        }


class AttentionSensor(_PerioderSensorBase):
    """M8 - "is everything OK?" sensor (A5). State = number of open items
    (an integer, so a dashboard can compare it against 0), attributes carry
    the list plus the raw drift assessment. NOT EntityCategory.DIAGNOSTIC -
    unlike NotificationDebugSensor above, this belongs on the main card
    (PARAMETERS-AND-UI.md section 3's "Něco chybí" section) - it's the one
    thing the cycle owner is ever meant to react to.
    """

    _attr_native_unit_of_measurement = "položek"

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "attention")

    @property
    def native_value(self) -> int:
        return len(_evaluate_pack_state(self._entry, self._data).blockers)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = _evaluate_pack_state(self._entry, self._data)
        items = [
            {"id": b.id, "severity": b.severity, "message": b.message, "fix_hint": b.fix_hint}
            for b in state.blockers
        ]
        most_severe: str | None = None
        if items:
            order = {ps.SEVERITY_BLOCK: 0, ps.SEVERITY_WARN: 1, ps.SEVERITY_INFO: 2}
            most_severe = min(state.blockers, key=lambda b: order[b.severity]).id
        drift: dict[str, Any] | None = None
        if state.drift is not None:
            drift = {
                "confidence": state.drift.confidence,
                "evidence": state.drift.evidence,
                "offset_days": state.drift.offset_days,
                "proposed_pack_start": (
                    state.drift.proposed_pack_start.isoformat()
                    if state.drift.proposed_pack_start
                    else None
                ),
            }
        return {"items": items, "most_severe": most_severe, "drift": drift}


class NotificationDebugSensor(_PerioderSensorBase):
    """What the notification engine's last run did, and what it's planning
    next (v0.9.22) - see `_async_update_debug_trace()` in `__init__.py`,
    which is what actually fills `data.debug_trace`. Diagnostic-category so
    it doesn't clutter the main device card, but is right there in
    Developer Tools > States (or a dashboard card, e.g. for Michael's admin
    dashboard) whenever "why didn't it fire" needs answering - no debug
    logging to enable, no log file to find, matches the same information a
    `persistent_notification` also gets on every run.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        super().__init__(entry, data, "notification_debug")

    @property
    def native_value(self) -> str:
        outcome = self._data.debug_trace.get("outcome") or "zatím žádná kontrola neproběhla"
        # Home Assistant refuses a state over 255 characters and shows
        # "unknown" instead; the full text is in the `outcome` attribute.
        return outcome if len(outcome) <= 255 else outcome[:254] + "…"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        trace = self._data.debug_trace
        return {
            "outcome": trace.get("outcome", ""),
            "checked_at": trace.get("checked_at", ""),
            "next_check_at": trace.get("next_check_at", ""),
            "next_check_reason": trace.get("next_check_reason", ""),
        }
