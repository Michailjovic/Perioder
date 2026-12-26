"""Pure contraception pack math for Perioder.

No Home Assistant imports here on purpose - same reasoning as cycle_math.py,
plain Python so it can be unit tested without a running HA instance (see
tests/, M7). `pack_size` + `pause_days` are the actual source of truth for
the math regardless of the `regimen_type` label chosen in Config/Options
Flow - the built-in regimens (21/7, 24/4, continuous) just pre-fill those
two numbers, "custom" lets the admin type them directly (see settings.py).
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta

from .const import (
    CONTRACEPTION_INACTIVE,
    CONTRACEPTION_MISSED,
    CONTRACEPTION_PAUSED,
    CONTRACEPTION_PENDING,
    CONTRACEPTION_TAKEN,
)


def pack_cycle_length(pack_size: int, pause_days: int) -> int:
    """Full length in days of one pack+pause cycle."""
    return max(pack_size + pause_days, 1)


def day_in_pack(pack_start_date: date, today: date, pack_size: int, pause_days: int) -> int:
    """Return the current 1-based day within the pack+pause cycle.

    Day 1 is `pack_start_date` itself. Wraps around automatically once a
    full pack+pause cycle has elapsed, so a new pack doesn't need to be
    started manually on schedule (though `perioder.start_new_pack` exists
    for backdating/correcting it, same spirit as `log_period_start`).
    """
    total = pack_cycle_length(pack_size, pause_days)
    delta = (today - pack_start_date).days
    return (delta % total) + 1


def current_pack_start(pack_start_date: date, today: date, pack_size: int, pause_days: int) -> date:
    """Return the start date of the pack+pause cycle `today` currently falls in.

    `pack_start_date` itself never changes once set - the automatic
    week-to-week/pack-to-pack rhythm comes entirely from `day_in_pack()`
    wrapping via modulo, on purpose (see its docstring), so nothing needs to
    be re-pressed/re-started each cycle. But that means `pack_start_date` is
    NOT a safe "which cycle are we in" identifier for anything that needs to
    reset once per repeating cycle (e.g. the "pack running low" notification
    dedup in __init__.py) - it's always the same original date. This returns
    the *current* cycle's own start date instead, advancing in whole
    `pack_size + pause_days` steps from `pack_start_date`, so per-cycle state
    can key off something that actually changes each time around.
    """
    total = pack_cycle_length(pack_size, pause_days)
    delta = (today - pack_start_date).days
    return pack_start_date + timedelta(days=(delta // total) * total)


def pack_cycles(
    pack_starts: Iterable[date], pack_size: int, pause_days: int, start: date, end: date
) -> list[tuple[date, date, bool]]:
    """Pack+pause cycles overlapping [start, end) as (first day, end exclusive, is_known).

    v0.12.0. A cycle runs until the next *logged* pack start, so a pause that
    was a day shorter or longer than planned stays the way it really was after
    the following pack re-anchors the rhythm. Only a gap of 1.5 cycles or more
    is split up - that is a pack nobody logged. `is_known` is False before the
    first logged pack, where the rhythm is only extrapolated backwards.
    """
    total = timedelta(days=pack_cycle_length(pack_size, pause_days))
    starts = sorted(set(pack_starts))
    if not starts:
        return []
    cycles: list[tuple[date, date, bool]] = []
    first = starts[0]
    while first > start:
        cycles.append((first - total, first, False))
        first -= total
    for index, anchor in enumerate(starts):
        following = starts[index + 1] if index + 1 < len(starts) else None
        while following is None or (following - anchor) >= total * 1.5:
            if anchor >= end:
                break
            cycles.append((anchor, anchor + total, True))
            anchor += total
        else:
            cycles.append((anchor, following, True))
    return sorted(cycle for cycle in cycles if cycle[1] > start and cycle[0] < end)


def unconfirmed_pill_days(
    *,
    pack_starts: Iterable[date],
    pack_size: int,
    pause_days: int,
    pill_log: dict[str, dict[str, str | None]],
    start: date,
    end: date,
    today: date,
    skip_pack_for: str | None = None,
    awaiting_restart_since: date | None = None,
) -> list[date]:
    """Past pill days in [start, end) with nothing logged (v0.12.0).

    A missing record, NOT a missed dose - the caller must not word it as one.
    Left out, because nobody would have been expected to log anything:

    - today, which is still open until the evening;
    - days before the first logged pack;
    - a skipped pack, and a finished pack without a single entry (skipped
      earlier, or tracking was off);
    - everything since the "have you started a new pack?" question opened -
      the modulo rhythm says "pill day" there, but she has not started yet.
    """
    days: list[date] = []
    for first, cycle_end, known in pack_cycles(pack_starts, pack_size, pause_days, start, end):
        if not known or first.isoformat() == skip_pack_for:
            continue
        length = (cycle_end - first).days
        if cycle_end <= today and not any(
            (first + timedelta(days=i)).isoformat() in pill_log for i in range(length)
        ):
            continue
        for i in range(min(pack_size, length)):
            day = first + timedelta(days=i)
            if awaiting_restart_since is not None and day >= awaiting_restart_since:
                break
            if start <= day < min(end, today) and day.isoformat() not in pill_log:
                days.append(day)
    return days


def is_pill_day(day: int, pack_size: int) -> bool:
    """True on an active-pill day; false on a placebo/pause day."""
    return 1 <= day <= pack_size


def days_until_pack_ends(day: int, pack_size: int) -> int:
    """Days remaining in the active-pill part of the pack (0 on the last pill day)."""
    return max(pack_size - day, 0)


def pill_status(
    *,
    active: bool,
    pack_start_date: date | None,
    today: date,
    pack_size: int,
    pause_days: int,
    pill_log: dict[str, dict[str, str | None]],
    now: datetime,
    reminder_time: time,
    grace_minutes: int = 60,
) -> str:
    """Return today's contraception status for the cycle owner.

    One of: inactive, paused, taken, missed, pending.
    - inactive: contraception tracking is turned off (`active=False`) or no
      pack has ever been started.
    - paused: today falls in the pack's placebo/pause window - nothing to take.
    - taken: today already confirmed via `perioder.log_pill_taken` (or the
      button/date entity that calls the same storage method).
    - missed: today is a pill day, not confirmed, and the reminder time plus
      grace period has already passed.
    - pending: today is a pill day, not confirmed yet, still within the
      grace period after `reminder_time` (or before it).

    `pill_log` entries are `{"status": "taken"|"missed", "logged_at": <isoformat datetime or None>}`
    (see storage.py); `logged_at` isn't used for the status itself, only for
    `delay_minutes()` below.
    """
    if not active or pack_start_date is None:
        return CONTRACEPTION_INACTIVE

    day = day_in_pack(pack_start_date, today, pack_size, pause_days)
    if not is_pill_day(day, pack_size):
        return CONTRACEPTION_PAUSED

    logged = pill_log.get(today.isoformat())
    if logged is not None:
        status = logged["status"]
        if status == "taken":
            return CONTRACEPTION_TAKEN
        if status == "missed":
            return CONTRACEPTION_MISSED

    grace_end = datetime.combine(today, reminder_time) + timedelta(minutes=grace_minutes)
    if now >= grace_end:
        return CONTRACEPTION_MISSED
    return CONTRACEPTION_PENDING


def is_ovulation_suppressed(
    *,
    active: bool,
    pack_start_date: date | None,
    today: date,
    pack_size: int,
    pause_days: int,
    pill_log: dict[str, dict[str, str | None]],
) -> bool:
    """True when the calendar fertility estimate should not be reported at all.

    **This is not a contraceptive-efficacy judgement and must never be read
    as one.** It answers a narrower question: should `sensor.*_fertility`
    publish a calendar-derived fertile window right now, or say that the
    question does not apply? Combined hormonal contraception taken as
    prescribed suppresses ovulation, so there is no fertile window to report
    - and worse, `settings.effective_cycle_length()` derives the cycle length
    from the pack rhythm while contraception is active, so the estimate is
    computed from the pack schedule and means nothing at all. See
    `const.FERTILITY_SUPPRESSED`.

    The rule, deliberately simple:

    - Contraception off, or no pack ever started -> not suppressed. There is
      a real cycle to estimate.
    - A dose explicitly recorded `missed` within the last full pack cycle
      (`pack_size + pause_days` days, a rolling window ending today) ->
      not suppressed, so the estimate reappears exactly when it starts to
      matter. The missed-dose notification already warns about backup
      protection separately (see `__init__.py`), and that warning
      deliberately keeps using the raw estimate for the same reason.
    - Otherwise -> suppressed, including through the pause/placebo week: a
      21/7 pause is short by design and the withdrawal bleed is not
      ovulation, so flipping the sensor at the pause boundary would be
      noise, not information.

    Only an explicit `missed` status counts. A day that is simply
    unconfirmed is *not* evidence of a skipped dose - today's dose is
    unconfirmed every day until the evening - and treating it as such would
    make the sensor flip daily. The integration already has the catch-up
    prompt and the watchdog for genuinely unconfirmed runs.

    A rolling window rather than "the current pack" on purpose: keying on the
    pack would make a dose missed on day 20 stop counting the moment the next
    pack starts, which is a cliff with nothing behind it.
    """
    if not active or pack_start_date is None:
        return False

    window_days = pack_cycle_length(pack_size, pause_days)
    earliest = today - timedelta(days=window_days - 1)
    for log_date_str, log_entry in pill_log.items():
        if log_entry.get("status") != "missed":
            continue
        try:
            log_date = date.fromisoformat(log_date_str)
        except ValueError:
            continue
        if earliest <= log_date <= today:
            return False
    return True


def delay_minutes(logged_at: datetime, log_date: date, reminder_time: time) -> int:
    """Minutes between the daily `reminder_time` and the actual confirmation.

    Positive = confirmed after the reminder (late), negative = before it
    (early/on time). Used to show "how delayed" a confirmed dose was, e.g.
    in the calendar (see ANALYZA-A-ROADMAP.md, section 2.1 - added 2026-07-29).
    """
    reminder_dt = datetime.combine(log_date, reminder_time)
    return round((logged_at - reminder_dt).total_seconds() / 60)
