"""Reading Perioder settings and supporters from a config entry.

Settings (cycle length, goal, contraception regimen, reminder time, ...) and
the supporters list are "declarative config" set by an administrator via
Config Flow / Options Flow - the same values shown in Settings > Devices &
Services > Perioder > Configure. They live in the config entry's data/options,
not in the runtime Store (see storage.py). `entry.options` wins once
anything has been changed via Options Flow; `entry.data` (from the initial
setup) is the fallback before that.
"""
from __future__ import annotations

from datetime import date as dt_date
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry

from . import pill_math as pm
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
    REGIMEN_PACK_DEFAULTS,
)
from .time_util import local_today

if TYPE_CHECKING:
    from .storage import PerioderData


def get_settings(entry: ConfigEntry) -> dict[str, Any]:
    """Return the effective settings for a cycle owner's config entry."""

    def _get(key: str, default: Any) -> Any:
        return entry.options.get(key, entry.data.get(key, default))

    default_pack_size, default_pause_days = REGIMEN_PACK_DEFAULTS[DEFAULT_REGIMEN_TYPE]
    return {
        CONF_CYCLE_LENGTH: _get(CONF_CYCLE_LENGTH, DEFAULT_CYCLE_LENGTH),
        CONF_PERIOD_DURATION: _get(CONF_PERIOD_DURATION, DEFAULT_PERIOD_DURATION),
        CONF_GOAL: _get(CONF_GOAL, DEFAULT_GOAL),
        CONF_PMS_WINDOW_DAYS: _get(CONF_PMS_WINDOW_DAYS, DEFAULT_PMS_WINDOW_DAYS),
        CONF_REGIMEN_TYPE: _get(CONF_REGIMEN_TYPE, DEFAULT_REGIMEN_TYPE),
        CONF_PACK_SIZE: _get(CONF_PACK_SIZE, default_pack_size),
        CONF_PAUSE_DAYS: _get(CONF_PAUSE_DAYS, default_pause_days),
        CONF_REMINDER_TIME: _get(CONF_REMINDER_TIME, DEFAULT_REMINDER_TIME),
        CONF_OWNER_NOTIFY_DEVICE: _get(CONF_OWNER_NOTIFY_DEVICE, None),
        CONF_ESCALATION_GRACE_MINUTES: _get(CONF_ESCALATION_GRACE_MINUTES, DEFAULT_ESCALATION_GRACE_MINUTES),
        CONF_ESCALATION_REPEAT_MINUTES: _get(CONF_ESCALATION_REPEAT_MINUTES, DEFAULT_ESCALATION_REPEAT_MINUTES),
        CONF_ESCALATION_MAX_COUNT: _get(CONF_ESCALATION_MAX_COUNT, DEFAULT_ESCALATION_MAX_COUNT),
        CONF_RESTOCK_DAYS_BEFORE: _get(CONF_RESTOCK_DAYS_BEFORE, DEFAULT_RESTOCK_DAYS_BEFORE),
        CONF_PERIOD_HEADS_UP_DAYS: _get(CONF_PERIOD_HEADS_UP_DAYS, DEFAULT_PERIOD_HEADS_UP_DAYS),
        CONF_SHARED_CALENDAR_CATEGORIES: _get(
            CONF_SHARED_CALENDAR_CATEGORIES, DEFAULT_SHARED_CALENDAR_CATEGORIES
        ),
        CONF_LOW_STOCK_THRESHOLD: _get(CONF_LOW_STOCK_THRESHOLD, DEFAULT_LOW_STOCK_THRESHOLD),
        CONF_NOTIFICATION_INTENSITY: _get(CONF_NOTIFICATION_INTENSITY, DEFAULT_NOTIFICATION_INTENSITY),
        CONF_DEBUG_NOTIFICATIONS: _get(CONF_DEBUG_NOTIFICATIONS, DEFAULT_DEBUG_NOTIFICATIONS),
        CONF_PACK_START_NOTIFY_TIME: _get(CONF_PACK_START_NOTIFY_TIME, DEFAULT_PACK_START_NOTIFY_TIME),
        CONF_DRIFT_DETECTION_ENABLED: _get(CONF_DRIFT_DETECTION_ENABLED, DEFAULT_DRIFT_DETECTION_ENABLED),
        CONF_WATCHDOG_DAYS: _get(CONF_WATCHDOG_DAYS, DEFAULT_WATCHDOG_DAYS),
        CONF_BLEED_OFFSET_DAYS: _get(CONF_BLEED_OFFSET_DAYS, DEFAULT_BLEED_OFFSET_DAYS),
        CONF_OWNER_DASHBOARD_PATH: _get(CONF_OWNER_DASHBOARD_PATH, DEFAULT_OWNER_DASHBOARD_PATH),
    }


def get_supporters(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return the supporters configured for a cycle owner's config entry."""
    return entry.options.get("supporters", entry.data.get("supporters", []))


def effective_period_duration(entry: ConfigEntry, data: PerioderData) -> int:
    """The period duration to actually use right now (M8, v0.10.0).

    Learns from volunteered start/end pairs (`storage.py`'s
    `async_set_last_period_end()`, which records one sample per pair) once
    at least 3 samples exist - trusting one or two volunteered pairs as
    "the" duration would swing wildly on the first slightly-unusual cycle.
    Below that threshold, or with no samples at all, falls back to the
    configured `CONF_PERIOD_DURATION` exactly as before this feature
    existed. Rounds the mean of the most recent samples (capped to 6, see
    `async_set_last_period_end()`) to the nearest whole day - every caller
    here already expects an int day count (`cycle_math.phase()`,
    `is_period_active()`, the calendar's block width).
    """
    settings = get_settings(entry)
    samples = data.data.get("period_duration_samples", []) if data.data else []
    if len(samples) < 3:
        return settings[CONF_PERIOD_DURATION]
    return round(sum(samples) / len(samples))


def effective_cycle_length(entry: ConfigEntry, data: PerioderData) -> int:
    """The cycle length to actually use right now (M8, A4).

    While contraception is `active` and `pause_days > 0`, the withdrawal
    bleed recurs every `pack_size + pause_days` days *by construction* - the
    pack rhythm IS the cycle in that case, so deriving it removes a whole
    class of silent inconsistency (e.g. a configured `cycle_length: 28` next
    to a 24/4 regimen, which used to just be wrong and nobody would notice).
    Falls back to the configured `CONF_CYCLE_LENGTH` when contraception is
    off, or for a continuous regimen (`pause_days == 0`, where there is no
    withdrawal bleed to derive anything from). See
    PARAMETERS-AND-UI.md section 1 (Tier 1) for the full reasoning.

    Every sensor/calendar/notification-check call site that used to read
    `settings[CONF_CYCLE_LENGTH]` directly now calls this instead - see
    IMPLEMENTATION-BRIEF.md A4 for the full list of call sites.
    """
    settings = get_settings(entry)
    contraception = data.contraception
    if contraception.get("active") and settings[CONF_PAUSE_DAYS] > 0:
        return settings[CONF_PACK_SIZE] + settings[CONF_PAUSE_DAYS]
    return settings[CONF_CYCLE_LENGTH]


def ovulation_suppressed(entry: ConfigEntry, data: PerioderData) -> bool:
    """Whether the calendar fertility estimate applies at all (v0.11.0, M11).

    Thin adapter over the pure `pill_math.is_ovulation_suppressed()`, which
    holds the rule and the reasoning. It lives here, next to
    `effective_cycle_length()`, because the two are the same kind of thing -
    "what should we actually use right now", derived from settings plus
    storage - and because `sensor.py`, `calendar.py` and `__init__.py` all
    need the identical answer. Three separate copies of this adapter would be
    three chances for the sensor, the calendar and the supporter notification
    to disagree about whether a fertile window exists.
    """
    settings = get_settings(entry)
    contraception = data.contraception
    pack_start_raw = contraception.get("pack_start_date")
    return pm.is_ovulation_suppressed(
        active=bool(contraception.get("active")),
        pack_start_date=dt_date.fromisoformat(pack_start_raw) if pack_start_raw else None,
        today=local_today(),
        pack_size=settings[CONF_PACK_SIZE],
        pause_days=settings[CONF_PAUSE_DAYS],
        pill_log=contraception.get("pill_log", {}),
    )
