"""Pure pack-state and drift-assessment logic for Perioder (M8).

No Home Assistant imports here on purpose - same reasoning as cycle_math.py
and pill_math.py, so this is unit-testable without a running instance (see
tests/test_pack_state.py). This is the single place that decides "what is
the pack doing right now" and "does the stored pack_start_date still match
reality" - both the notification engine (__init__.py) and sensor.*_attention
(sensor.py) call evaluate() so they can never disagree about the pack's
state. See NOTIFICATION-LOGIC-PLAN.md sections 6.1-6.4 and
PARAMETERS-AND-UI.md section 2.2 for the reasoning; this module is the
executable form of both, written after the 2026-08-31 pack_start_date drift
incident (project memory: perioder-pack-drift-incident.md).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from . import pill_math as pm

SEVERITY_INFO = "info"
SEVERITY_WARN = "warn"
SEVERITY_BLOCK = "block"

PHASE_PILL = "pill"
PHASE_PAUSE = "pause"
PHASE_SKIPPED = "skipped"
PHASE_INACTIVE = "inactive"

# Conversation states - PARAMETERS-AND-UI.md 2.2. At most one open question
# at a time: CONV_WAIT_RESTART wins over CONV_ASK_PERIOD if both would
# apply (the older question closes as "assumed" - see __init__.py B4, not
# yet implemented in increment A).
# How many days past the end of a normal pause counts as "running long"
# (PARAMETERS-AND-UI.md 2.2). Used by both assess_watchdog()'s second branch
# and the long_pause blocker, so the two can never drift apart.
LONG_PAUSE_GRACE_DAYS = 2

CONV_NONE = "none"
CONV_ASK_PERIOD = "ask_period"
CONV_WAIT_RESTART = "wait_restart"

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"


@dataclass(frozen=True)
class Blocker:
    id: str
    severity: str
    suppresses_reminder: bool  # True ONLY for the three user-initiated switches
    message: str  # Czech, user-facing
    fix_hint: str  # Czech, what to tap


@dataclass(frozen=True)
class DriftAssessment:
    confidence: str  # "high" | "medium" | "low"
    evidence: str  # Czech, which signal fired
    offset_days: int  # signed; see assess_drift()'s docstring
    proposed_pack_start: date | None  # None when only "something is off" (D3)


@dataclass(frozen=True)
class PackState:
    phase: str
    day: int
    cycle_start: date  # pill_math.current_pack_start() - the CURRENT cycle's start
    pack_start_today: bool  # day == 1
    pause_ends_in: int | None  # days until next_pack_start, only set during pause/skipped
    next_pack_start: date | None  # None while phase == "pill" (not imminent/relevant)
    conversation: str = CONV_NONE
    blockers: list[Blocker] = field(default_factory=list)
    drift: DriftAssessment | None = None
    watchdog_days_silent: int | None = None  # M8, v0.10.0 - see assess_watchdog()

    @property
    def reminder_suppressed(self) -> bool:
        return any(b.suppresses_reminder for b in self.blockers)


def evaluate(
    *,
    active: bool,
    pack_start_date: date | None,
    today: date,
    pack_size: int,
    pause_days: int,
    pill_log: dict,
    pills_in_stock: int,
    low_stock_threshold: int,
    skip_pack_for: str | None,
    notifications_paused: bool,
    last_period_start: date | None,
    last_period_end: date | None = None,
    last_confirmed_period_start: date | None = None,
    period_duration: int = 5,
    drift_dismissed_for: str | None = None,
    drift_enabled: bool = True,
    bleed_offset_days: int = 2,
    tolerance_days: int = 2,
    awaiting_restart: bool = False,
    awaiting_restart_since: date | None = None,
    watchdog_days: int = 3,
) -> PackState:
    """Single entry point deciding what the pack is doing right now.

    `awaiting_restart` (M8, v0.9.39) - sticky "the WAIT_RESTART question is
    still open" flag from storage.py's `ContraceptionState.awaiting_restart`.
    NOT derivable from `pack_start_date`/`day_in_pack()` alone:
    `day_in_pack()` wraps back to day 1 the day after WAIT_RESTART's natural
    trigger condition (`day == pack_size + pause_days`, which can only ever
    be true for exactly one day, since `day` never exceeds that value by
    construction) - regardless of whether she actually confirmed a new
    pack. Passing `awaiting_restart=True` keeps `conversation` pinned to
    `CONV_WAIT_RESTART` past that one day, for as many days as it takes,
    overriding whatever the raw day count would otherwise say. Cleared only
    by `PerioderData.async_start_new_pack()` - i.e. by "Začala jsem".

    `awaiting_restart_since` (M8, v0.10.0) - the calendar date
    `awaiting_restart` first became true this cycle (storage.py's
    `ContraceptionState.awaiting_restart_since`), cleared alongside
    `awaiting_restart` itself by `async_start_new_pack()`. This is what
    finally makes the "long pause" blocker computable (increments A/B/C all
    left it as a documented gap): `today - awaiting_restart_since` is a
    real, monotonically-advancing elapsed-time measurement, unlike
    `day_in_pack()`'s own count, which wraps at exactly `pack_size +
    pause_days` by construction and can therefore never itself exceed
    `pause_days` no matter how long the pause has actually run.

    Both the notification engine and sensor.*_attention call this so they
    can never disagree about the pack's state - see the module docstring.
    """
    blockers: list[Blocker] = []

    if notifications_paused:
        blockers.append(
            Blocker(
                id="notifications_paused",
                severity=SEVERITY_INFO,
                suppresses_reminder=True,
                message="Notifikace jsou pozastavené.",
                fix_hint="Vypnout switch.*_pause_notifications",
            )
        )

    if not active or pack_start_date is None:
        if not active:
            blockers.append(
                Blocker(
                    id="contraception_inactive",
                    severity=SEVERITY_INFO,
                    suppresses_reminder=True,
                    message="Antikoncepce se momentálně nesleduje.",
                    fix_hint="Zapnout switch.*_contraception_active",
                )
            )
        else:
            # v0.10.2 (#18): active but no pack start is a real, actionable
            # state, not an empty one. Without a blocker here
            # sensor.*_attention reported "0 items" and reminder_suppressed
            # was False for a setup that cannot possibly work.
            blockers.append(
                Blocker(
                    id="no_pack_started",
                    severity=SEVERITY_WARN,
                    suppresses_reminder=True,
                    message="Není zadaný začátek platíčka, nedá se nic počítat.",
                    fix_hint="number.*_pill_number_today (kolikátou tabletu dnes bereš)",
                )
            )
        return PackState(
            phase=PHASE_INACTIVE,
            day=0,
            cycle_start=today,
            pack_start_today=False,
            pause_ends_in=None,
            next_pack_start=None,
            conversation=CONV_NONE,
            blockers=blockers,
            drift=None,
        )

    cycle_start = pm.current_pack_start(pack_start_date, today, pack_size, pause_days)
    cycle_key = cycle_start.isoformat()
    day = pm.day_in_pack(pack_start_date, today, pack_size, pause_days)
    total = pm.pack_cycle_length(pack_size, pause_days)
    next_pack_start = cycle_start + timedelta(days=total)
    is_pill_day = pm.is_pill_day(day, pack_size)

    skipped = skip_pack_for == cycle_key
    if skipped:
        blockers.append(
            Blocker(
                id="pack_skipped",
                severity=SEVERITY_INFO,
                suppresses_reminder=True,
                message="Toto balení se vynechává.",
                fix_hint="Vypnout switch.*_skip_current_pack",
            )
        )

    if skipped:
        phase = PHASE_SKIPPED
    elif is_pill_day:
        phase = PHASE_PILL
    else:
        phase = PHASE_PAUSE

    pause_ends_in = (next_pack_start - today).days if phase in (PHASE_PAUSE, PHASE_SKIPPED) else None

    # -- the ASK_PERIOD / WAIT_RESTART conversation (PARAMETERS-AND-UI.md 2.2) --
    conversation = CONV_NONE
    if not skipped:
        period_confirmed_this_cycle = last_period_start is not None and last_period_start >= cycle_start
        if awaiting_restart or day >= pack_size + pause_days:
            conversation = CONV_WAIT_RESTART
        elif day > pack_size and not period_confirmed_this_cycle:
            conversation = CONV_ASK_PERIOD

    # -- stock blockers ------------------------------------------------------
    if pills_in_stock <= 0:
        blockers.append(
            Blocker(
                id="no_pills",
                severity=SEVERITY_BLOCK,
                suppresses_reminder=False,
                message="Doma nejsou žádné tablety.",
                fix_hint="button.*_bought_pack nebo doplnit number.*_pills_in_stock",
            )
        )
    elif phase == PHASE_PAUSE and pause_ends_in == 1 and pills_in_stock < pack_size:
        blockers.append(
            Blocker(
                id="low_pills_for_pack",
                severity=SEVERITY_WARN,
                suppresses_reminder=False,
                message=(
                    f"Doma zbývá jen {pills_in_stock} tablet, na celé balení jich je potřeba {pack_size}."
                ),
                fix_hint="Doplnit number.*_pills_in_stock",
            )
        )

    # -- yesterday's pill day left unconfirmed -------------------------------
    if not skipped:
        yesterday = today - timedelta(days=1)
        yesterday_day = pm.day_in_pack(pack_start_date, yesterday, pack_size, pause_days)
        if pm.is_pill_day(yesterday_day, pack_size):
            yesterday_entry = pill_log.get(yesterday.isoformat())
            if yesterday_entry is None or yesterday_entry.get("status") != "taken":
                blockers.append(
                    Blocker(
                        id="missed_yesterday",
                        severity=SEVERITY_WARN,
                        suppresses_reminder=False,
                        message="Včera zůstal nevzatý prášek.",
                        fix_hint="date.*_log_pill_for_date",
                    )
                )

    # -- period end not logged ------------------------------------------------
    # v0.10.2 (#13): only once the estimated end has actually passed - it
    # used to fire on the day the period started, i.e. while it was still
    # running - and a `last_period_end` from an EARLIER cycle no longer
    # counts as this cycle's answer.
    period_end_missing = last_period_end is None or last_period_end < last_period_start if (
        last_period_start is not None
    ) else False
    if (
        active
        and last_period_start is not None
        and period_end_missing
        and today >= last_period_start + timedelta(days=period_duration)
    ):
        blockers.append(
            Blocker(
                id="period_end_unknown",
                severity=SEVERITY_INFO,
                suppresses_reminder=False,
                message="Není zapsaný konec periody.",
                fix_hint="date.*_last_period_end",
            )
        )

    # -- long pause (M8, v0.10.0 - closes the gap left open since increment A) --
    # `awaiting_restart_since` is a real calendar date, not derived from
    # day_in_pack()'s wrapping count, so this can actually exceed
    # `pause_days` - see evaluate()'s docstring. PARAMETERS-AND-UI.md 2.2
    # "when the pause runs long": a fact plus a pointer, nothing else - no
    # day count, no "you should", no recommendation (boundary 2).
    # v0.10.2 (#9): same correction as assess_watchdog()'s second branch -
    # `awaiting_restart_since` already sits `pause_days` days into the
    # pill-free interval, so the grace period is counted from there, not
    # from zero. Both now go through LONG_PAUSE_GRACE_DAYS.
    long_pause = (
        awaiting_restart
        and awaiting_restart_since is not None
        and (today - awaiting_restart_since).days > LONG_PAUSE_GRACE_DAYS
    )
    if long_pause:
        blockers.append(
            Blocker(
                id="long_pause",
                severity=SEVERITY_INFO,
                suppresses_reminder=False,
                message=(
                    f"Pauza je delší než obvyklých {pause_days} dní. Co v takovém "
                    "případě dělat, je v příbalovém letáku."
                ),
                fix_hint="switch.*_skip_current_pack, nebo Začala jsem na dotaz o novém platíčku",
            )
        )

    # -- drift ------------------------------------------------------------
    drift = assess_drift(
        pack_start_date=pack_start_date,
        today=today,
        pack_size=pack_size,
        pause_days=pause_days,
        pill_log=pill_log,
        last_period_start=last_period_start,
        last_confirmed_period_start=last_confirmed_period_start,
        active=active,
        bleed_offset_days=bleed_offset_days,
        tolerance_days=tolerance_days,
        drift_enabled=drift_enabled,
        drift_dismissed_for=drift_dismissed_for,
    )
    if drift is not None:
        blockers.append(
            Blocker(
                id="pack_drift",
                severity=SEVERITY_WARN,
                suppresses_reminder=False,
                message="Rozvrh balení možná nesedí se skutečností.",
                fix_hint="Zkontrolovat navrhované datum a potvrdit/opravit",
            )
        )

    # -- watchdog (M8, v0.10.0) ---------------------------------------------
    watchdog_days_silent = assess_watchdog(
        pack_start_date=pack_start_date,
        today=today,
        pack_size=pack_size,
        pause_days=pause_days,
        pill_log=pill_log,
        skipped=skipped,
        watchdog_days=watchdog_days,
        awaiting_restart_since=awaiting_restart_since,
    )
    if watchdog_days_silent is not None:
        blockers.append(
            Blocker(
                id="watchdog_silence",
                severity=SEVERITY_WARN,
                suppresses_reminder=False,
                message=f"Už {watchdog_days_silent} dní se nepotvrdil žádný prášek.",
                fix_hint="Potvrdit tabletu, nebo zkontrolovat jestli notifikace fungují",
            )
        )

    return PackState(
        phase=phase,
        day=day,
        cycle_start=cycle_start,
        pack_start_today=(day == 1),
        pause_ends_in=pause_ends_in,
        next_pack_start=None if phase == PHASE_PILL else next_pack_start,
        conversation=conversation,
        blockers=blockers,
        drift=drift,
        watchdog_days_silent=watchdog_days_silent,
    )


def assess_drift(
    *,
    pack_start_date: date,
    today: date,
    pack_size: int,
    pause_days: int,
    pill_log: dict,
    last_period_start: date | None,
    last_confirmed_period_start: date | None = None,
    active: bool = True,
    bleed_offset_days: int = 2,
    tolerance_days: int = 2,
    drift_enabled: bool = True,
    drift_dismissed_for: str | None = None,
) -> DriftAssessment | None:
    """Three signals, D1 > D2 > D3, first match wins - NOTIFICATION-LOGIC-PLAN.md 6.3.

    Pure and never applies anything - returns a proposal only. `offset_days`
    is `(proposed_pack_start - current_pack_start(...)).days`: positive means
    the proposed start is later than what the model currently believes,
    negative means earlier. Never phrase this as "+/-N days" in a
    user-facing message (see NOTIFICATION-LOGIC-PLAN.md 6.3) - show the two
    day-in-pack numbers and the proposed date instead.
    """
    if not active or pause_days == 0 or not drift_enabled:
        return None

    cycle_start = pm.current_pack_start(pack_start_date, today, pack_size, pause_days)
    if drift_dismissed_for is not None and drift_dismissed_for == cycle_start.isoformat():
        return None

    total = pm.pack_cycle_length(pack_size, pause_days)

    # -- D1: a dose confirmed on a modelled pause day (confidence high) -----
    # Scan bounded to the current pack_size+pause_days window - NEVER widen
    # this past the current cycle, or historical noise (see increment C's
    # repair tooling) generates endless false positives (landmine 4).
    window_start = today - timedelta(days=total - 1)

    def _taken_on_pause(day: date) -> bool:
        entry = pill_log.get(day.isoformat())
        if entry is None or entry.get("status") != "taken":
            return False
        return not pm.is_pill_day(
            pm.day_in_pack(pack_start_date, day, pack_size, pause_days), pack_size
        )

    # v0.10.1: walk BACKWARDS from today and take the start of the most
    # recent CONTIGUOUS run - not the globally earliest hit in the window.
    # Confirmed live 2026-09-01: the forward "keep the earliest" scan let a
    # single stray confirmation hijack the whole proposal. With
    # pack_start_date=2026-08-07 and real hits on 29/30/31 Aug (which
    # correctly imply 29 Aug), an isolated entry on 6 Aug - a day the model
    # happens to call day 28, the last day of the *previous* modelled pause -
    # won, and D1 proposed 2026-08-06: more than three weeks off. That is
    # not an edge case: it is the normal state right after any pack-start
    # correction, and after any historical backfill (increment C's repair
    # tooling), which is exactly when drift detection matters most.
    earliest_taken_on_pause: date | None = None
    scan_day = today
    while scan_day >= window_start:
        if _taken_on_pause(scan_day):
            earliest_taken_on_pause = scan_day
            previous = scan_day - timedelta(days=1)
            while previous >= window_start and _taken_on_pause(previous):
                earliest_taken_on_pause = previous
                previous -= timedelta(days=1)
            break
        scan_day -= timedelta(days=1)

    if earliest_taken_on_pause is not None:
        proposed = pm.current_pack_start(earliest_taken_on_pause, today, pack_size, pause_days)
        return DriftAssessment(
            confidence=CONFIDENCE_HIGH,
            evidence=f"potvrzená dávka {earliest_taken_on_pause.strftime('%d.%m.')} v modelované pauze",
            offset_days=(proposed - cycle_start).days,
            proposed_pack_start=proposed,
        )

    # -- D2: bleeding began outside the modelled pause window (medium) ------
    # v0.10.2 (#3): D2 reads ONLY a *confirmed* period start. The engine
    # writes an assumed one at `pause_start + bleed_offset_days` whenever
    # ASK_PERIOD goes unanswered, and that value is by construction inside
    # the tolerance window below - so feeding it here meant D2 could never
    # disagree with the model it was derived from, and the one detector
    # that would have caught the 2026-08-31 incident was permanently dead.
    # PARAMETERS-AND-UI.md 2.2: "a prediction must never be allowed to
    # validate the model it came from."
    #
    # Callers that have no provenance information may pass
    # `last_confirmed_period_start` only; `last_period_start` stays in the
    # signature because D1/D3 and the caller's own bookkeeping still use it.
    # Deliberately shadows the parameter: everything below this line must see
    # the confirmed observation or nothing at all, never the assumed value the
    # caller may have passed in `last_period_start`.
    last_period_start = last_confirmed_period_start
    if last_period_start is not None:
        # Which cycle does the MODEL say last_period_start falls into -
        # never last_period_start's own value as the origin, that would be
        # self-referential and could never disagree with itself.
        bleed_cycle_start = pm.current_pack_start(pack_start_date, last_period_start, pack_size, pause_days)
        pause_start = bleed_cycle_start + timedelta(days=pack_size)
        pause_end = bleed_cycle_start + timedelta(days=total - 1)
        window_lo = pause_start - timedelta(days=tolerance_days)
        window_hi = pause_end + timedelta(days=tolerance_days)
        if not (window_lo <= last_period_start <= window_hi):
            # raw is the start of the pack that CONTAINED the bleed, one or
            # more cycles back - normalising through current_pack_start() is
            # not optional (landmine 5), or this proposes a date from last
            # month/cycle.
            raw = last_period_start - timedelta(days=pack_size + bleed_offset_days - 1)
            proposed = pm.current_pack_start(raw, today, pack_size, pause_days)
            model_day = pm.day_in_pack(pack_start_date, today, pack_size, pause_days)
            proposed_day = pm.day_in_pack(proposed, today, pack_size, pause_days)
            return DriftAssessment(
                confidence=CONFIDENCE_MEDIUM,
                evidence=f"model tvrdí {model_day}. den balení, podle periody je to {proposed_day}. den",
                offset_days=(proposed - cycle_start).days,
                proposed_pack_start=proposed,
            )

    # -- D3: unexplained silence (confidence low, no proposal) ---------------
    consecutive_empty = 0
    scan_day = today
    while True:
        scan_day_in_pack = pm.day_in_pack(pack_start_date, scan_day, pack_size, pause_days)
        if not pm.is_pill_day(scan_day_in_pack, pack_size):
            break
        if pill_log.get(scan_day.isoformat()) is not None:
            break
        consecutive_empty += 1
        scan_day -= timedelta(days=1)
        if consecutive_empty >= total:
            break

    if consecutive_empty >= 5:
        window_end = scan_day
        window_start = window_end - timedelta(days=total) + timedelta(days=1)
        had_prior_adherence = False
        check_day = window_start
        while check_day <= window_end:
            entry = pill_log.get(check_day.isoformat())
            if entry is not None and entry.get("status") == "taken":
                had_prior_adherence = True
                break
            check_day += timedelta(days=1)
        if had_prior_adherence:
            return DriftAssessment(
                confidence=CONFIDENCE_LOW,
                evidence=f"{consecutive_empty} dní bez záznamu o vzetí tablety",
                offset_days=0,
                proposed_pack_start=None,
            )

    return None


def assess_watchdog(
    *,
    pack_start_date: date | None,
    today: date,
    pack_size: int,
    pause_days: int,
    pill_log: dict,
    skipped: bool,
    watchdog_days: int,
    awaiting_restart_since: date | None,
) -> int | None:
    """The last line of defence against every cause at once, including
    causes not foreseen here - NOTIFICATION-LOGIC-PLAN.md 6.4.

    Returns the number of consecutive silent days (>= `watchdog_days`) if
    the watchdog condition holds, else `None`. Silence here means NO
    `pill_log` entry of any status - not just "missed", which the
    escalation already writes at first crossing (see
    `_unconfirmed_pill_days()` in `__init__.py` for that, separate,
    concern) - so this only fires when something well beyond a single
    unconfirmed dose has gone wrong (e.g. the whole notification pipeline
    stopped, or the integration itself stopped ticking).

    Two ways to qualify, deliberately including the pause:
    - at least one of the `watchdog_days` most recent days was a modelled
      pill day (the ordinary "the reminder/escalation pipeline went dark"
      case), OR
    - all of them were modelled pause days AND the pause has been running
      longer than `pause_days + 2` per `awaiting_restart_since` (the
      over-long-pause branch - NOTIFICATION-LOGIC-PLAN.md 6.4's note that a
      plain "consecutive empty days" check on pill days alone would NOT
      have caught the 2026-08-31 incident, because the empty pause days
      were internally consistent with the model, not evidence against it).

    `watchdog_days <= 0` disables the watchdog entirely (`DEFAULT_WATCHDOG_DAYS`
    default 3). Deliberately does NOT take `notifications_paused`/`active`/
    `drift_enabled` - the caller (`evaluate()`) only calls this while
    already past those checks; kept as a free function so it stays
    independently unit-testable (see tests/test_pack_state.py).
    """
    if pack_start_date is None or skipped or watchdog_days <= 0:
        return None

    # v0.10.2 (#1): count only modelled PILL days as silence, and skip
    # pause days rather than counting them. The previous version counted
    # every empty day, so on day 1 of every new pack the seven legitimately
    # empty pause days were counted as silence and the watchdog fired
    # seconds after the user confirmed starting the pack - on the one day
    # of the cycle the ordinary reminder matters most, and (because the
    # engine's watchdog branch returns) instead of it. A pause day is not
    # evidence of anything; only an unconfirmed pill day is.
    n = 0
    day = today
    scanned = 0
    while scanned <= 60:  # safety cap - never scan unboundedly into the past
        if pm.is_pill_day(pm.day_in_pack(pack_start_date, day, pack_size, pause_days), pack_size):
            if pill_log.get(day.isoformat()) is not None:
                break
            n += 1
        day -= timedelta(days=1)
        scanned += 1

    if n >= watchdog_days:
        return n

    # Second branch: the pill-free interval itself has run long. Kept
    # separate and independent of `n` - NOTIFICATION-LOGIC-PLAN.md 6.4's
    # whole point is that a pill-day-only check would NOT have caught the
    # 2026-08-31 incident.
    #
    # v0.10.2 (#9): `awaiting_restart_since` latches on the LAST day of the
    # normal pause (WAIT_RESTART's first day), i.e. `pause_days` pill-free
    # days have already elapsed by then. Comparing it against
    # `pause_days + 2` therefore double-counted the pause and only tripped
    # after roughly 2 * pause_days + 2 days - a 17-day pill-free interval
    # on a 21/7 regimen instead of the intended 9.
    if awaiting_restart_since is not None:
        pill_free_days = pause_days + (today - awaiting_restart_since).days
        if pill_free_days > pause_days + LONG_PAUSE_GRACE_DAYS:
            return pill_free_days

    return None
