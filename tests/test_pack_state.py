"""Unit tests for pack_state.py - pure functions, no Home Assistant needed.

The mandatory case list is NOTIFICATION-LOGIC-PLAN.md section 9 /
IMPLEMENTATION-BRIEF.md A9. The August 2026 incident regression test is the
one that must never silently pass again - see project memory
perioder-pack-drift-incident.md.
"""
from __future__ import annotations

from datetime import date

from custom_components.perioder import pack_state as ps

PACK_SIZE = 21
PAUSE_DAYS = 7


def _base_kwargs(**overrides):
    kwargs = {
        "active": True,
        "pack_start_date": date(2026, 7, 1),
        "today": date(2026, 7, 5),
        "pack_size": PACK_SIZE,
        "pause_days": PAUSE_DAYS,
        "pill_log": {},
        "pills_in_stock": 20,
        "low_stock_threshold": 5,
        "skip_pack_for": None,
        "notifications_paused": False,
        "last_period_start": None,
        "last_confirmed_period_start": None,
    }
    kwargs.update(overrides)
    return kwargs


def test_incident_regression_d2_proposes_normalised_date() -> None:
    """The August 2026 incident, asserted against ground truth.

    Alina confirmed on 2026-09-01 that she took the first pill of the
    current pack on 2026-08-29 - that is the value this must produce, NOT
    the raw back-computed 2026-08-01 (one or more cycles in the past).
    """
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        last_period_start=date(2026, 8, 23),
        # v0.10.2 (#3): D2 reads the CONFIRMED value only. 23 Aug was logged
        # by hand via date.*_last_period_start, so it is confirmed - that is
        # exactly why the incident was detectable at all.
        last_confirmed_period_start=date(2026, 8, 23),
        pack_size=21,
        pause_days=7,
        today=date(2026, 9, 1),
        pill_log={},
    )
    assert result is not None
    assert result.confidence == ps.CONFIDENCE_MEDIUM
    assert result.proposed_pack_start == date(2026, 8, 29)


def test_d2_ignores_an_assumed_period_start() -> None:
    """v0.10.2 (#3) - the fix that matters most.

    An unanswered ASK_PERIOD writes an assumed period start at
    `pause_start + bleed_offset_days`, which is by construction inside D2's
    own tolerance window. Feeding it to D2 meant the detector could never
    disagree with the model it was derived from, and since the assumed
    write also overwrites last cycle's confirmed value, the evidence was
    destroyed once per cycle. For a low-engagement user the safety net was
    permanently off.
    """
    assumed = date(2026, 8, 7) + __import__("datetime").timedelta(days=21 + 2)
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        last_period_start=assumed,
        last_confirmed_period_start=None,  # nothing confirmed this cycle
        pack_size=21,
        pause_days=7,
        today=date(2026, 9, 1),
        pill_log={},
    )
    assert result is None


def test_d1_confirmed_dose_on_modelled_pause_day_is_high_confidence() -> None:
    pack_start = date(2026, 7, 1)
    today = date(2026, 7, 25)  # day 25 -> pause day under 21/7
    pill_log = {today.isoformat(): {"status": "taken", "logged_at": None}}

    result = ps.assess_drift(
        pack_start_date=pack_start,
        last_period_start=None,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        today=today,
        pill_log=pill_log,
    )
    assert result is not None
    assert result.confidence == ps.CONFIDENCE_HIGH
    assert result.proposed_pack_start == today


def test_d2_negative_bleed_inside_pause_window_yields_none() -> None:
    # Correct pack_start_date (2026-08-01): pause runs 22-28 Aug, and the
    # bleed on 23 Aug is pause day 2 - textbook, no drift.
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 1),
        last_period_start=date(2026, 8, 23),
        pack_size=21,
        pause_days=7,
        today=date(2026, 9, 1),
        pill_log={},
    )
    assert result is None


def test_d2_negative_inactive_yields_none_regardless_of_dates() -> None:
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        last_period_start=date(2026, 8, 23),
        pack_size=21,
        pause_days=7,
        today=date(2026, 9, 1),
        pill_log={},
        active=False,
    )
    assert result is None


def test_continuous_regimen_pause_days_zero_yields_none_from_both_signals() -> None:
    pill_log = {date(2026, 7, 10).isoformat(): {"status": "taken", "logged_at": None}}
    result = ps.assess_drift(
        pack_start_date=date(2026, 7, 1),
        last_period_start=date(2026, 8, 23),
        pack_size=28,
        pause_days=0,
        today=date(2026, 9, 1),
        pill_log=pill_log,
    )
    assert result is None


def test_drift_dismissed_for_current_cycle_suppresses_result() -> None:
    cycle_start = ps.pm.current_pack_start(date(2026, 8, 7), date(2026, 9, 1), 21, 7)
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        last_period_start=date(2026, 8, 23),
        pack_size=21,
        pause_days=7,
        today=date(2026, 9, 1),
        pill_log={},
        drift_dismissed_for=cycle_start.isoformat(),
    )
    assert result is None


def test_evaluate_pill_day_phase_and_no_conversation() -> None:
    state = ps.evaluate(**_base_kwargs())
    assert state.phase == ps.PHASE_PILL
    assert state.day == 5
    assert state.conversation == ps.CONV_NONE
    assert state.pause_ends_in is None
    assert not state.reminder_suppressed


def test_evaluate_pause_phase_sets_pause_ends_in() -> None:
    state = ps.evaluate(**_base_kwargs(today=date(2026, 7, 25)))  # day 25, pause
    assert state.phase == ps.PHASE_PAUSE
    assert state.pause_ends_in == 4  # next pack starts 2026-07-29, 4 days from 2026-07-25
    assert state.next_pack_start == date(2026, 7, 29)


def test_evaluate_ask_period_conversation() -> None:
    # day 22 (first pause day), no confirmed period yet this cycle.
    state = ps.evaluate(**_base_kwargs(today=date(2026, 7, 22)))
    assert state.conversation == ps.CONV_ASK_PERIOD


def test_evaluate_ask_period_not_raised_once_period_confirmed_this_cycle() -> None:
    state = ps.evaluate(
        **_base_kwargs(today=date(2026, 7, 22), last_period_start=date(2026, 7, 23))
    )
    assert state.conversation == ps.CONV_NONE


def test_evaluate_wait_restart_conversation_wins_over_ask_period() -> None:
    # day 28 (last pause day) - WAIT_RESTART must win even though ASK_PERIOD
    # would also technically apply; "at most one open question at a time".
    state = ps.evaluate(**_base_kwargs(today=date(2026, 7, 28)))
    assert state.conversation == ps.CONV_WAIT_RESTART


def test_evaluate_skip_switch_suppresses_and_self_clears_next_cycle() -> None:
    cycle_start = ps.pm.current_pack_start(date(2026, 7, 1), date(2026, 7, 5), PACK_SIZE, PAUSE_DAYS)
    state = ps.evaluate(**_base_kwargs(skip_pack_for=cycle_start.isoformat()))
    assert state.phase == ps.PHASE_SKIPPED
    assert state.reminder_suppressed

    # Advance past the cycle boundary - the OLD skip_pack_for value no
    # longer matches the new cycle's key, so it un-suppresses automatically.
    next_cycle_today = date(2026, 7, 5) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS)
    state_next_cycle = ps.evaluate(**_base_kwargs(today=next_cycle_today, skip_pack_for=cycle_start.isoformat()))
    assert state_next_cycle.phase != ps.PHASE_SKIPPED
    assert not state_next_cycle.reminder_suppressed


def test_evaluate_inactive_suppresses_reminder() -> None:
    state = ps.evaluate(**_base_kwargs(active=False, pack_start_date=None))
    assert state.phase == ps.PHASE_INACTIVE
    assert state.reminder_suppressed


def test_evaluate_notifications_paused_suppresses_reminder() -> None:
    state = ps.evaluate(**_base_kwargs(notifications_paused=True))
    assert state.reminder_suppressed


def test_evaluate_no_pills_blocks_but_does_not_suppress() -> None:
    state = ps.evaluate(**_base_kwargs(pills_in_stock=0))
    ids = {b.id for b in state.blockers}
    assert "no_pills" in ids
    assert not state.reminder_suppressed


def test_evaluate_missed_yesterday_blocker() -> None:
    # today = day 5, yesterday (day 4) was a pill day with no log entry.
    state = ps.evaluate(**_base_kwargs(today=date(2026, 7, 5)))
    ids = {b.id for b in state.blockers}
    assert "missed_yesterday" in ids


def test_evaluate_missed_yesterday_absent_when_confirmed() -> None:
    yesterday = date(2026, 7, 4)
    state = ps.evaluate(
        **_base_kwargs(pill_log={yesterday.isoformat(): {"status": "taken", "logged_at": None}})
    )
    ids = {b.id for b in state.blockers}
    assert "missed_yesterday" not in ids


def test_evaluate_carries_drift_assessment_into_blockers() -> None:
    state = ps.evaluate(
        **_base_kwargs(
            pack_start_date=date(2026, 8, 7),
            today=date(2026, 9, 1),
            last_period_start=date(2026, 8, 23),
            last_confirmed_period_start=date(2026, 8, 23),
        )
    )
    ids = {b.id for b in state.blockers}
    assert "pack_drift" in ids
    assert state.drift is not None
    assert state.drift.proposed_pack_start == date(2026, 8, 29)


def test_awaiting_restart_pins_wait_restart_even_after_day_wraps() -> None:
    """M8, v0.9.39 - day_in_pack() wraps back to day 1 the day after
    WAIT_RESTART's one natural trigger day, regardless of whether a new
    pack was actually confirmed. `awaiting_restart=True` must keep the
    conversation pinned to WAIT_RESTART past that wrap, or the incident's
    exact failure mode (silence mistaken for correct operation) recurs one
    level up.
    """
    # today is 3 days past the natural wrap point (day 28 -> wraps to day 1,
    # 2, 3 over the next three days) - without the override this would
    # look like an ordinary early pill day with no open question at all.
    today = date(2026, 7, 1) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS + 2)
    state = ps.evaluate(**_base_kwargs(today=today, awaiting_restart=True))
    assert state.conversation == ps.CONV_WAIT_RESTART


def test_awaiting_restart_false_leaves_normal_logic_on_a_wrapped_pill_day() -> None:
    today = date(2026, 7, 1) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS + 2)
    state = ps.evaluate(**_base_kwargs(today=today, awaiting_restart=False))
    assert state.conversation != ps.CONV_WAIT_RESTART


def test_no_blocker_other_than_the_three_user_initiated_suppresses_reminder() -> None:
    """Structural guard (mandatory, IMPLEMENTATION-BRIEF.md A9): a future
    edit must not be able to quietly reintroduce a silent failure mode by
    adding a new suppressing blocker. Only these three id's may ever set
    suppresses_reminder=True.
    """
    allowed = {"notifications_paused", "contraception_inactive", "pack_skipped"}

    scenarios = [
        _base_kwargs(),
        _base_kwargs(today=date(2026, 7, 22)),
        _base_kwargs(today=date(2026, 7, 25)),
        _base_kwargs(today=date(2026, 7, 28)),
        _base_kwargs(today=date(2026, 7, 31)),
        _base_kwargs(pills_in_stock=0),
        _base_kwargs(notifications_paused=True),
        _base_kwargs(active=False, pack_start_date=None),
        _base_kwargs(
            skip_pack_for=ps.pm.current_pack_start(
                date(2026, 7, 1), date(2026, 7, 5), PACK_SIZE, PAUSE_DAYS
            ).isoformat()
        ),
        _base_kwargs(
            pack_start_date=date(2026, 8, 7),
            today=date(2026, 9, 1),
            last_period_start=date(2026, 8, 23),
        ),
    ]
    for kwargs in scenarios:
        state = ps.evaluate(**kwargs)
        for blocker in state.blockers:
            if blocker.suppresses_reminder:
                assert blocker.id in allowed, (
                    f"unexpected suppressing blocker '{blocker.id}' - "
                    "silence must only ever come from an explicit user switch"
                )


def test_long_pause_blocker_fires_once_awaiting_restart_runs_past_grace() -> None:
    """M8, v0.10.0 - closes the gap left open since increment A:
    `awaiting_restart_since` is a real elapsed-time measurement, unlike
    day_in_pack()'s own wrapping count, so this CAN exceed pause_days+2.
    """
    since = date(2026, 7, 1) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS)
    today = since + __import__("datetime").timedelta(days=PAUSE_DAYS + 3)
    state = ps.evaluate(
        **_base_kwargs(today=today, awaiting_restart=True, awaiting_restart_since=since)
    )
    ids = {b.id for b in state.blockers}
    assert "long_pause" in ids
    # never suppresses the reminder - silence is what caused the incident
    long_pause_blocker = next(b for b in state.blockers if b.id == "long_pause")
    assert long_pause_blocker.suppresses_reminder is False


def test_long_pause_blocker_absent_just_after_awaiting_restart_starts() -> None:
    today = date(2026, 7, 1) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS + 1)
    since = date(2026, 7, 1) + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS)
    state = ps.evaluate(
        **_base_kwargs(today=today, awaiting_restart=True, awaiting_restart_since=since)
    )
    assert "long_pause" not in {b.id for b in state.blockers}


def test_assess_watchdog_none_when_pill_log_active() -> None:
    today = date(2026, 7, 10)
    pill_log = {(today - __import__("datetime").timedelta(days=1)).isoformat(): {"status": "missed"}}
    assert (
        ps.assess_watchdog(
            pack_start_date=date(2026, 7, 1),
            today=today,
            pack_size=PACK_SIZE,
            pause_days=PAUSE_DAYS,
            pill_log=pill_log,
            skipped=False,
            watchdog_days=3,
            awaiting_restart_since=None,
        )
        is None
    )


def test_assess_watchdog_fires_on_silent_pill_days() -> None:
    today = date(2026, 7, 10)
    n = ps.assess_watchdog(
        pack_start_date=date(2026, 7, 1),
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        skipped=False,
        watchdog_days=3,
        awaiting_restart_since=None,
    )
    assert n is not None and n >= 3


def _pack_taken(pack_start: date, count: int = PACK_SIZE) -> dict:
    """A pill log for someone who took the whole active part of a pack.

    v0.10.2: the watchdog tests used `pill_log={}` to mean "the pause is
    silent", but an empty log also means every pill day before the pause was
    unconfirmed - which is a real thing to fire about. The fixture was
    hiding the day-1 bug below rather than exercising the case its own
    docstring described.
    """
    from datetime import timedelta as _td

    return {
        (pack_start + _td(days=i)).isoformat(): {"status": "taken", "logged_at": None}
        for i in range(count)
    }


def test_assess_watchdog_silent_pause_days_alone_do_not_fire_without_long_pause() -> None:
    """The August incident's exact shape: a silent pause that is internally
    consistent with the model must NOT trip the watchdog by itself - only
    the over-long-pause branch (awaiting_restart_since) may.
    """
    pack_start = date(2026, 7, 1)
    today = pack_start + __import__("datetime").timedelta(days=PACK_SIZE + 3)  # 3rd pause day, no restart yet
    assert (
        ps.assess_watchdog(
            pack_start_date=pack_start,
            today=today,
            pack_size=PACK_SIZE,
            pause_days=PAUSE_DAYS,
            pill_log=_pack_taken(pack_start),
            skipped=False,
            watchdog_days=3,
            awaiting_restart_since=None,
        )
        is None
    )


def test_assess_watchdog_does_not_fire_on_day_one_of_a_new_pack() -> None:
    """v0.10.2 (#1). The pause's seven legitimately empty days were counted
    as silence, so the watchdog fired seconds after the user confirmed
    starting a new pack - and, because the engine's watchdog branch returns,
    it fired *instead of* the reminder to take the first tablet. The one day
    of the cycle the reminder matters most.
    """
    previous = date(2026, 8, 29)
    new_pack = previous + __import__("datetime").timedelta(days=PACK_SIZE + PAUSE_DAYS)
    assert (
        ps.assess_watchdog(
            pack_start_date=new_pack,
            today=new_pack,
            pack_size=PACK_SIZE,
            pause_days=PAUSE_DAYS,
            pill_log=_pack_taken(previous),
            skipped=False,
            watchdog_days=3,
            awaiting_restart_since=None,
        )
        is None
    )


def test_assess_watchdog_still_fires_on_genuinely_unconfirmed_pill_days() -> None:
    """The counterpart: skipping pause days must not make the watchdog blind.
    Four unconfirmed pill days at the end of a pack still fire, even with a
    pause sitting between them and today.
    """
    pack_start = date(2026, 8, 29)
    td = __import__("datetime").timedelta
    log = _pack_taken(pack_start, count=PACK_SIZE - 4)  # last 4 pill days unconfirmed
    today = pack_start + td(days=PACK_SIZE + PAUSE_DAYS)  # day 1 of the next pack
    n = ps.assess_watchdog(
        pack_start_date=today,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=log,
        skipped=False,
        watchdog_days=3,
        awaiting_restart_since=None,
    )
    assert n is not None and n >= 3


def test_assess_watchdog_fires_on_over_long_pause() -> None:
    pack_start = date(2026, 7, 1)
    total = PACK_SIZE + PAUSE_DAYS
    today = pack_start + __import__("datetime").timedelta(days=total + 5)
    since = pack_start + __import__("datetime").timedelta(days=total - 1)
    n = ps.assess_watchdog(
        pack_start_date=pack_start,
        today=today,
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log={},
        skipped=False,
        watchdog_days=3,
        awaiting_restart_since=since,
    )
    assert n is not None


def test_assess_watchdog_disabled_when_zero() -> None:
    assert (
        ps.assess_watchdog(
            pack_start_date=date(2026, 7, 1),
            today=date(2026, 7, 10),
            pack_size=PACK_SIZE,
            pause_days=PAUSE_DAYS,
            pill_log={},
            skipped=False,
            watchdog_days=0,
            awaiting_restart_since=None,
        )
        is None
    )


def test_assess_watchdog_silent_while_skipped_does_not_fire() -> None:
    assert (
        ps.assess_watchdog(
            pack_start_date=date(2026, 7, 1),
            today=date(2026, 7, 10),
            pack_size=PACK_SIZE,
            pause_days=PAUSE_DAYS,
            pill_log={},
            skipped=True,
            watchdog_days=3,
            awaiting_restart_since=None,
        )
        is None
    )


# ---------------------------------------------------------------------------
# v0.10.1 - D1 must use the most recent CONTIGUOUS run, not the earliest hit
# ---------------------------------------------------------------------------


def _taken(*days: date) -> dict:
    return {d.isoformat(): {"status": "taken", "logged_at": None} for d in days}


def test_d1_isolated_old_hit_does_not_hijack_the_proposal() -> None:
    """Found live 2026-09-01, on Michael's real instance.

    The forward "keep the earliest hit in the window" scan let one stray
    confirmation decide the whole proposal. Real data: pack_start_date was
    the wrong 2026-08-07, doses were confirmed on 29/30/31 Aug (correctly
    implying a 29 Aug pack start), and a single isolated entry sat on
    6 Aug - a day the wrong model happens to call day 28, the last day of
    the *previous* modelled pause. D1 returned 2026-08-06, more than three
    weeks off.

    This is not an edge case: an isolated hit near the far edge of the
    window is the normal state right after a pack-start correction and
    after any historical backfill, which is exactly when drift detection
    is load-bearing.
    """
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        today=date(2026, 9, 1),
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=_taken(
            date(2026, 8, 6),  # isolated, near the window's far edge
            date(2026, 8, 29),
            date(2026, 8, 30),
            date(2026, 8, 31),  # the real, contiguous run
        ),
        last_period_start=date(2026, 8, 23),
    )
    assert result is not None
    assert result.confidence == ps.CONFIDENCE_HIGH
    assert result.proposed_pack_start == date(2026, 8, 29)


def test_d1_takes_the_start_of_the_run_not_its_end() -> None:
    """The run itself still resolves to its earliest day, so a pack started
    three days ago is proposed as three days ago, not as today.
    """
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 7),
        today=date(2026, 9, 1),
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=_taken(date(2026, 8, 29), date(2026, 8, 30), date(2026, 8, 31)),
        last_period_start=None,
    )
    assert result is not None
    assert result.proposed_pack_start == date(2026, 8, 29)


def test_d1_silent_once_the_pack_start_is_corrected() -> None:
    """The end state of the live cleanup: with pack_start_date corrected to
    29 Aug and the previous pack's pause (22-28 Aug) cleared of the
    over-broad backfill, nothing should be flagged any more.
    """
    taken = _taken(*(date(2026, 8, d) for d in list(range(6, 22)) + [29, 30, 31]))
    result = ps.assess_drift(
        pack_start_date=date(2026, 8, 29),
        today=date(2026, 9, 1),
        pack_size=PACK_SIZE,
        pause_days=PAUSE_DAYS,
        pill_log=taken,
        last_period_start=date(2026, 8, 23),
    )
    assert result is None
