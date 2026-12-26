"""Unit tests for pill_math.py - pure functions, no Home Assistant needed.

Covers the M7 edge cases from ANALYZA-A-ROADMAP.md: changing regimen_type
(pack_size/pause_days) mid-pack, deactivating and reactivating, and
backdating a confirmation. "Reject a future date" isn't tested here because
pill_math.py itself has no such guard by design - that validation lives at
the entity/service layer (date.py's async_set_value, and __init__.py's
log_period_start/log_pill_taken/start_new_pack handlers all raise
ValueError for a future date before ever calling into storage.py).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from custom_components.perioder import pill_math as pm

PACK_SIZE = 21
PAUSE_DAYS = 7


def test_day_in_pack_first_and_last_pill_day() -> None:
    start = date(2026, 7, 1)
    assert pm.day_in_pack(start, date(2026, 7, 1), PACK_SIZE, PAUSE_DAYS) == 1
    assert pm.day_in_pack(start, date(2026, 7, 21), PACK_SIZE, PAUSE_DAYS) == 21


def test_day_in_pack_pause_days() -> None:
    start = date(2026, 7, 1)
    assert pm.day_in_pack(start, date(2026, 7, 22), PACK_SIZE, PAUSE_DAYS) == 22
    assert pm.day_in_pack(start, date(2026, 7, 28), PACK_SIZE, PAUSE_DAYS) == 28


def test_day_in_pack_wraps_to_next_cycle() -> None:
    start = date(2026, 7, 1)
    # 21 + 7 = 28-day full cycle - day 29 should wrap back to day 1.
    assert pm.day_in_pack(start, date(2026, 7, 29), PACK_SIZE, PAUSE_DAYS) == 1


def test_current_pack_start_same_pack() -> None:
    start = date(2026, 7, 1)
    assert pm.current_pack_start(start, date(2026, 7, 1), PACK_SIZE, PAUSE_DAYS) == start
    assert pm.current_pack_start(start, date(2026, 7, 28), PACK_SIZE, PAUSE_DAYS) == start


def test_current_pack_start_advances_once_per_automatic_cycle() -> None:
    """The whole point of day_in_pack() wrapping via modulo is that nobody
    re-presses "start new pack" every cycle - but anything keying a
    once-per-pack dedup off the raw (unchanging) pack_start_date would only
    ever fire for the very first pack. current_pack_start() is what such
    code should key off instead - it advances by a full pack+pause_days
    every time day_in_pack() wraps.
    """
    start = date(2026, 7, 1)
    total = PACK_SIZE + PAUSE_DAYS  # 28

    assert pm.current_pack_start(start, date(2026, 7, total), PACK_SIZE, PAUSE_DAYS) == start
    second_cycle_start = start + timedelta(days=total)
    assert pm.current_pack_start(start, date(2026, 7, total) + timedelta(days=1), PACK_SIZE, PAUSE_DAYS) == (
        second_cycle_start
    )
    third_cycle_start = start + timedelta(days=2 * total)
    assert (
        pm.current_pack_start(start, third_cycle_start + timedelta(days=5), PACK_SIZE, PAUSE_DAYS)
        == third_cycle_start
    )


def test_is_pill_day() -> None:
    assert pm.is_pill_day(1, PACK_SIZE) is True
    assert pm.is_pill_day(21, PACK_SIZE) is True
    assert pm.is_pill_day(22, PACK_SIZE) is False


def test_days_until_pack_ends() -> None:
    assert pm.days_until_pack_ends(1, PACK_SIZE) == 20
    assert pm.days_until_pack_ends(21, PACK_SIZE) == 0
    assert pm.days_until_pack_ends(22, PACK_SIZE) == 0  # already past the pack, never negative


def test_regimen_change_mid_pack_reinterprets_same_pack_start() -> None:
    """Edge case from M7: changing regimen_type (pack_size/pause_days) mid-pack.

    pack_start_date is the only thing stored per pack - pack_size/pause_days
    always come live from current settings (see settings.py), so switching
    from 21/7 to 24/4 immediately reinterprets the *same* pack_start_date
    under the new numbers. This is intentional, not a bug - documented here
    as a regression test so a future change to day_in_pack() can't silently
    break it without a test failing.
    """
    start = date(2026, 7, 1)
    today = date(2026, 7, 22)  # day 22 under 21/7 (a pause day)

    day_under_21_7 = pm.day_in_pack(start, today, 21, 7)
    assert day_under_21_7 == 22
    assert pm.is_pill_day(day_under_21_7, 21) is False  # pause day under the old regimen

    day_under_24_4 = pm.day_in_pack(start, today, 24, 4)
    assert day_under_24_4 == 22
    assert pm.is_pill_day(day_under_24_4, 24) is True  # active pill day under the new regimen


def test_pill_status_inactive_without_pack_start() -> None:
    status = pm.pill_status(
        active=True,
        pack_start_date=None,
        today=date(2026, 7, 5),
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime(2026, 7, 5, 22, 0),
        reminder_time=time(21, 0),
    )
    assert status == "inactive"


def test_pill_status_inactive_when_deactivated() -> None:
    """Edge case from M7: deactivate, then reactivate later.

    Deactivating (active=False) always reports "inactive" regardless of
    pack_start_date or pill_log - reactivating with the *same* pack_start_date
    (storage.py never clears it) resumes counting exactly where the pack
    left off, it doesn't restart the pack.
    """
    start = date(2026, 7, 1)
    today = date(2026, 7, 10)

    deactivated = pm.pill_status(
        active=False,
        pack_start_date=start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime.combine(today, time(22, 0)),
        reminder_time=time(21, 0),
    )
    assert deactivated == "inactive"

    reactivated = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime.combine(today, time(20, 0)),  # before reminder_time
        reminder_time=time(21, 0),
    )
    assert reactivated == "pending"
    assert pm.day_in_pack(start, today, PACK_SIZE, PAUSE_DAYS) == 10  # unchanged by the pause


def test_pill_status_paused_on_pause_day() -> None:
    start = date(2026, 7, 1)
    status = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=date(2026, 7, 25),
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime(2026, 7, 25, 23, 0),
        reminder_time=time(21, 0),
    )
    assert status == "paused"


def test_pill_status_pending_then_missed_after_grace() -> None:
    start = date(2026, 7, 1)
    today = date(2026, 7, 5)

    pending = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime.combine(today, time(21, 30)),
        reminder_time=time(21, 0),
        grace_minutes=60,
    )
    assert pending == "pending"

    missed = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        now=datetime.combine(today, time(22, 30)),
        reminder_time=time(21, 0),
        grace_minutes=60,
    )
    assert missed == "missed"


def test_pill_status_backdated_confirmation() -> None:
    """Edge case from M7: backdating - confirming a *past* day, not today."""
    start = date(2026, 7, 1)
    yesterday = date(2026, 7, 4)
    pill_log = {yesterday.isoformat(): {"status": "taken", "logged_at": None}}

    status = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=yesterday,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=pill_log,
        now=datetime.combine(yesterday, time(23, 0)),
        reminder_time=time(21, 0),
    )
    assert status == "taken"


def test_pill_status_explicit_missed_entry() -> None:
    start = date(2026, 7, 1)
    today = date(2026, 7, 5)
    pill_log = {today.isoformat(): {"status": "missed", "logged_at": None}}

    status = pm.pill_status(
        active=True,
        pack_start_date=start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=pill_log,
        now=datetime.combine(today, time(10, 0)),  # even before reminder_time
        reminder_time=time(21, 0),
    )
    assert status == "missed"


def test_delay_minutes_late_early_and_on_time() -> None:
    log_date = date(2026, 7, 5)
    reminder_time = time(21, 0)

    late = datetime.combine(log_date, time(21, 10))
    assert pm.delay_minutes(late, log_date, reminder_time) == 10

    early = datetime.combine(log_date, time(20, 45))
    assert pm.delay_minutes(early, log_date, reminder_time) == -15

    on_time = datetime.combine(log_date, time(21, 0))
    assert pm.delay_minutes(on_time, log_date, reminder_time) == 0


# ---------------------------------------------------------------------------
# is_ovulation_suppressed (v0.11.0, M11 / EXTENSIONS-ANALYSIS.md C1)
#
# The bug being fixed: FertilitySensor called cm.fertility() unconditionally,
# while effective_cycle_length() derives the cycle length from the pack rhythm
# whenever contraception is active - so the sensor computed days 10-17 of the
# *pack schedule* and labelled them "fertile" for someone whose ovulation is
# suppressed. These tests pin the decision function that stops it.
# ---------------------------------------------------------------------------

def _log(*entries: tuple[str, str]) -> dict[str, dict[str, str | None]]:
    """Build a pill_log from (iso date, status) pairs."""
    return {day: {"status": status, "logged_at": None} for day, status in entries}


def _suppressed(**overrides) -> bool:
    kwargs = {
        "active": True,
        "pack_start_date": date(2026, 8, 29),
        "today": date(2026, 9, 3),
        "pack_size": PACK_SIZE,
        "pause_days": PAUSE_DAYS,
        "pill_log": {},
    }
    kwargs.update(overrides)
    return pm.is_ovulation_suppressed(**kwargs)


def test_suppressed_while_contraception_active_and_nothing_missed() -> None:
    assert _suppressed() is True


def test_not_suppressed_when_contraception_inactive() -> None:
    """Contraception off means there is a real cycle to estimate again."""
    assert _suppressed(active=False) is False


def test_not_suppressed_when_no_pack_ever_started() -> None:
    assert _suppressed(pack_start_date=None) is False


def test_not_suppressed_after_a_missed_dose_in_the_window() -> None:
    """A recorded miss is exactly when the estimate starts to matter again."""
    assert _suppressed(pill_log=_log(("2026-09-01", "missed"))) is False


def test_missed_dose_older_than_one_pack_cycle_no_longer_counts() -> None:
    """The window is a rolling pack_size + pause_days ending today (28 here)."""
    # 2026-08-07 is 27 days before 2026-09-03 - still inside the window.
    assert _suppressed(pill_log=_log(("2026-08-07", "missed"))) is False
    # 2026-08-06 is 28 days before - the first day that has rolled out of it.
    assert _suppressed(pill_log=_log(("2026-08-06", "missed"))) is True


def test_unconfirmed_days_are_not_missed_doses() -> None:
    """Today's dose is unconfirmed every day until the evening.

    Treating that as evidence of a skipped dose would make the sensor flip
    daily; only an explicit `missed` status counts.
    """
    assert _suppressed(pill_log={}) is True
    assert _suppressed(pill_log=_log(("2026-09-02", "taken"))) is True


def test_still_suppressed_during_the_pause_week() -> None:
    """A 21/7 pause is short by design; a withdrawal bleed is not ovulation.

    Pack started 2026-08-01, so 2026-08-25 is day 25 - inside the pause.
    """
    assert _suppressed(pack_start_date=date(2026, 8, 1), today=date(2026, 8, 25)) is True


def test_malformed_log_key_does_not_crash() -> None:
    """Storage is JSON on disk and has been hand-edited during incidents."""
    assert _suppressed(pill_log=_log(("not-a-date", "missed"))) is True


def test_continuous_regimen_is_suppressed() -> None:
    assert _suppressed(pack_size=28, pause_days=0) is True


# -- pack_cycles / unconfirmed_pill_days (v0.12.0) ---------------------------

PACK = date(2026, 11, 2)


def test_pack_cycles_end_where_the_next_logged_pack_starts():
    # The second pack was started two days late: a 9-day pause, not 7 + 2 pill days.
    later = PACK + timedelta(days=30)
    cycles = pm.pack_cycles([PACK, later], 21, 7, PACK, later + timedelta(days=28))
    assert cycles == [(PACK, later, True), (later, later + timedelta(days=28), True)]


def test_pack_cycles_split_a_gap_nobody_logged_and_mark_the_past_as_unknown():
    cycles = pm.pack_cycles(
        [PACK, PACK + timedelta(days=56)], 21, 7, PACK - timedelta(days=1), PACK + timedelta(days=56)
    )
    assert cycles == [
        (PACK - timedelta(days=28), PACK, False),
        (PACK, PACK + timedelta(days=28), True),
        (PACK + timedelta(days=28), PACK + timedelta(days=56), True),
    ]


def test_pack_cycles_without_a_pack():
    assert pm.pack_cycles([], 21, 7, PACK, PACK + timedelta(days=60)) == []


def _unconfirmed(today, logged=(), starts=(PACK,), **kwargs):
    return pm.unconfirmed_pill_days(
        pack_starts=starts,
        pack_size=21,
        pause_days=7,
        pill_log={
            (PACK + timedelta(days=i)).isoformat(): {"status": "taken", "logged_at": None} for i in logged
        },
        start=PACK - timedelta(days=60),
        end=PACK + timedelta(days=90),
        today=today,
        **kwargs,
    )


def test_unconfirmed_lists_only_past_pill_days_without_a_record():
    logged = [i for i in range(21) if i not in (3, 10)]
    assert _unconfirmed(PACK + timedelta(days=26), logged) == [
        PACK + timedelta(days=3),
        PACK + timedelta(days=10),
    ]


def test_unconfirmed_leaves_today_open():
    assert _unconfirmed(PACK + timedelta(days=2), [0]) == [PACK + timedelta(days=1)]


def test_unconfirmed_ignores_a_finished_pack_without_any_record():
    assert _unconfirmed(PACK + timedelta(days=28)) == []


def test_unconfirmed_ignores_a_skipped_pack():
    assert _unconfirmed(PACK + timedelta(days=5), [0], skip_pack_for=PACK.isoformat()) == []


def test_unconfirmed_ignores_days_after_an_unanswered_restart_question():
    # Modulo says day 1-3 of a new pack; she has not started it yet.
    today = PACK + timedelta(days=31)
    asked = PACK + timedelta(days=27)
    assert _unconfirmed(today, range(21), awaiting_restart_since=asked) == []
    assert len(_unconfirmed(today, range(21))) == 3


def test_unconfirmed_keeps_the_previous_pack_after_a_new_one_starts():
    second = PACK + timedelta(days=28)
    logged = [i for i in range(21) if i != 4]
    assert _unconfirmed(second, logged, starts=(PACK, second)) == [PACK + timedelta(days=4)]
