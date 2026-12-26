"""Diagnostics support for Perioder (v0.11.0, M11).

Why this exists: this integration has now needed forensic reconstruction
twice - the 2026-08-08 entity-collision false alarm and the 2026-08-31 pack
drift incident - and both times the recovery path was live `GetLiveContext`
queries plus archaeology in Developer Tools > States, piecing together
`pack_start_date`, the pill log and a pile of dedup keys by hand. The August
incident in particular was *not* a code bug: the code was right and the
stored input was wrong, which is the hardest shape of problem to see from
outside. One button that dumps the stored inputs next to what the engine
currently concludes from them turns that into a single file.

Reachable from Settings > Devices & Services > Perioder > the device >
"Download diagnostics".

**Privacy.** This dump is health-adjacent data about a real person, and
diagnostics files get pasted into GitHub issues. So:

- Names and notification targets are redacted (`REDACTED_KEYS`): the cycle
  owner's title, `owner_notify_device`, every supporter's `target`, and the
  dashboard path. What is left is anonymous.
- The **symptom log is summarised, never dumped**: counts per symptom plus
  the first/last timestamp. Individual symptom entries are the most sensitive
  thing this integration stores and the least useful for debugging a pack or
  notification problem, so they are not worth the exposure.
- The **pill log is included in full**, because it is the actual payload for
  every drift/watchdog question, and it is only dates plus taken/missed.

The `_privacy` key in the output says the same thing to whoever opens the
file, so nobody has to read this docstring to know what they are about to
paste somewhere.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_OWNER_DASHBOARD_PATH,
    CONF_OWNER_NOTIFY_DEVICE,
    DOMAIN,
)
from .sensor import _evaluate_pack_state
from .settings import (
    effective_cycle_length,
    effective_period_duration,
    get_settings,
    get_supporters,
    ovulation_suppressed,
)
from .storage import PerioderData
from .time_util import local_now, local_today

# Anything that names a person or one of their devices. The numbers and dates
# are what make the dump useful; the names add nothing to a bug report.
REDACTED_KEYS = {
    "title",
    "name",
    "target",
    CONF_OWNER_NOTIFY_DEVICE,
    CONF_OWNER_DASHBOARD_PATH,
}


def _summarise_symptoms(data: PerioderData) -> dict[str, Any]:
    """Counts and a date range - deliberately not the entries themselves."""
    log = data.symptom_log
    counts = Counter(row.get("symptom", "?") for row in log)
    timestamps = sorted(row.get("logged_at") or "" for row in log)
    return {
        "entry_count": len(log),
        "counts_by_symptom": dict(counts),
        "first_logged_at": timestamps[0] if timestamps else None,
        "last_logged_at": timestamps[-1] if timestamps else None,
        "note": "Individual entries omitted on purpose - see this module's docstring.",
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return diagnostics for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    settings = get_settings(entry)
    contraception = data.contraception

    # Reuses sensor.py's evaluator rather than re-deriving the ~20 arguments
    # here. A second mapping would be a second chance to disagree with what
    # the entities actually show - and a diagnostics dump that disagrees with
    # the dashboard is worse than no dump at all.
    state = _evaluate_pack_state(entry, data)

    return {
        "_privacy": (
            "Health-adjacent data about a real person. Names and notification "
            "targets are redacted and the symptom log is summarised, but the "
            "pill log, period dates and cycle settings are included in full. "
            "Read it before attaching it to a public issue."
        ),
        "generated_at": local_now().isoformat(),
        "today": local_today().isoformat(),
        "config": {
            "entry": async_redact_data(
                {"title": entry.title, "version": entry.version, "source": entry.source},
                REDACTED_KEYS,
            ),
            "settings": async_redact_data(settings, REDACTED_KEYS),
            "supporters": [async_redact_data(s, REDACTED_KEYS) for s in get_supporters(entry)],
            "supporter_count": len(get_supporters(entry)),
        },
        # What the code actually uses, which is not always what is configured -
        # this pair is the whole point. `effective_cycle_length()` deriving 28
        # from a 21/7 pack while `cycle_length` is configured to something else
        # is invisible anywhere else.
        "effective": {
            "cycle_length": effective_cycle_length(entry, data),
            "cycle_length_configured": settings["cycle_length"],
            "period_duration": effective_period_duration(entry, data),
            "period_duration_configured": settings["period_duration"],
            "period_duration_samples": data.data.get("period_duration_samples", []) if data.data else [],
            "ovulation_suppressed": ovulation_suppressed(entry, data),
        },
        "cycle": {
            "last_period_start": data.data.get("last_period_start") if data.data else None,
            "last_period_start_source": data.data.get("last_period_start_source") if data.data else None,
            "last_confirmed_period_start": (
                data.data.get("last_confirmed_period_start") if data.data else None
            ),
            "last_period_end": data.data.get("last_period_end") if data.data else None,
            "period_history": data.data.get("period_history") if data.data else None,
            "pms_override": data.data.get("pms_override") if data.data else None,
        },
        "contraception": {
            "active": contraception.get("active"),
            "pack_start_date": contraception.get("pack_start_date"),
            "pack_starts": contraception.get("pack_starts"),
            "skip_pack_for": contraception.get("skip_pack_for"),
            "awaiting_restart": contraception.get("awaiting_restart"),
            "awaiting_restart_since": contraception.get("awaiting_restart_since"),
            "last_logged_for_date": contraception.get("last_logged_for_date"),
            "pills_in_stock": data.pills_in_stock,
            "pill_log_count": len(contraception.get("pill_log", {})),
            "pill_log": contraception.get("pill_log", {}),
        },
        # Every dedup key at once. A notification that fired twice, or never
        # fired, is almost always one of these holding a value nobody expected -
        # that was the shape of six of the sixteen defects fixed in v0.10.2.
        "notifications": data.notifications,
        "pack_state": {
            "phase": state.phase,
            "day": state.day,
            "cycle_start": state.cycle_start.isoformat(),
            "pack_start_today": state.pack_start_today,
            "pause_ends_in": state.pause_ends_in,
            "next_pack_start": state.next_pack_start.isoformat() if state.next_pack_start else None,
            "conversation": state.conversation,
            "reminder_suppressed": state.reminder_suppressed,
            "watchdog_days_silent": state.watchdog_days_silent,
            "blockers": [asdict(b) for b in state.blockers],
            "drift": _drift_dict(state),
        },
        "symptoms": _summarise_symptoms(data),
        "storage_version": data.data.get("version") if data.data else None,
    }


def _drift_dict(state: Any) -> dict[str, Any] | None:
    """`DriftAssessment` as plain data, with dates already stringified."""
    if state.drift is None:
        return None
    drift = asdict(state.drift)
    return {
        key: (value.isoformat() if hasattr(value, "isoformat") else value)
        for key, value in drift.items()
    }
