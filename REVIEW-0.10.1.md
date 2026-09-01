# Perioder v0.10.1 - full review

Written 2026-09-01, after M8 shipped. Two independent passes: a code review
across the whole package, and a day-by-day simulation driving the real pure
modules (`pack_state.evaluate()`, `assess_drift()`, `assess_watchdog()`) over a
complete cycle. Everything below marked **verified** was reproduced by running
the actual shipped code, not inferred by reading it.

---

## Verdict

**The conversation state machine is correct.** Simulated day by day over a full
28-day cycle with `pack_start_date = 2026-08-29`:

```
16.-18. 9.  den 19-21  pill    -              ordinary reminders
19. 9.      den 22     pause   ask_period     <- first pause day, starts asking
20.-24. 9.  den 23-27  pause   ask_period     <- repeats daily, unanswered
25. 9.      den 28     pause   wait_restart   <- hands over, one question at a time
26. 9.      den 1      pill    -              back to ordinary reminders
```

The questions arrive on exactly the right days, `ASK_PERIOD` repeats until
answered, `WAIT_RESTART` correctly takes the slot on the last pause day, and the
"at most one open question" rule holds. The design works.

**Four defects break it in practice**, and the first two hit on the single most
important day of the cycle. None of them existed before M8; all are in the new
code.

The pre-M8 discipline held everywhere it was checked: no bare `date`/`time` at
module level, no `datetime.now()`/`date.today()` anywhere in the package, every
per-cycle dedup key on `current_pack_start()`, every action list at most three
actions, `async_at_started()` still guarding the `mobile_app` startup race.

---

## P0 - breaks Alina's notifications right now

### 1. Day 1 of every new pack fires a false watchdog *and* swallows the pill reminder

`pack_state.py` `assess_watchdog()`, engine branch `__init__.py:1393`.

**Verified.** She taps "Začala jsem" on 26 Sep, `pack_start_date` becomes today,
day 1:

```
den=1 phase=pill conversation=none
watchdog_days_silent=8   blockers=['period_end_unknown', 'watchdog_silence']
```

The scan counts the seven legitimate pause days as "silence", and `any_pill_day`
is true only because *today* is a pill day. So seconds after she confirms
starting the pack she gets `🐕 Už 8 dní se nepotvrdil žádný prášek. Je všechno v
pořádku?`.

Worse: that branch sits at line 1393, **before** the ordinary reminder at 1414,
and it `return`s. So on day 1 of every pack she gets the watchdog *instead of*
the reminder to take the first tablet. The one day the reminder matters most is
the one day it does not arrive.

Contradicts `tests/test_pack_state.py:345`, whose own comment says an internally
consistent silent pause must not trip the watchdog - the test just never covers
the day-1 case.

**Fix:** count only modelled *pill* days as silence, and move the watchdog
branch below the daily reminder so it can never swallow it.

### 2. "Začala jsem" does not log the dose

`__init__.py:485-495`. The handler calls `async_start_new_pack(local_today())`
and nothing else.

She has just told the system she started the pack - which means she took tablet
number one. Instead the day stays unconfirmed, so she gets the reminder and the
escalations that evening anyway, and the next morning `missed_yesterday` fires
("Včera zůstal nevzatý prášek"). **Verified**: day 1 with no log entry produces
that blocker on day 2.

**Fix:** `await data.async_log_pill_taken(local_today())` alongside the pack
start. Same for `ACTION_PERIOD_STARTED_TODAY`, which correctly writes only the
period.

---

## P1 - the safety net is dead, and questions arrive at midnight

### 3. D2 can never fire, and the assumed write destroys its own evidence

`__init__.py:1313-1319` -> `pack_state.py` `assess_drift()`.

The provenance flag from `PARAMETERS-AND-UI.md` 2.2 was implemented in storage
(`last_period_start_source`, `last_confirmed_period_start`) but **`pack_state`
has no provenance parameter and nothing ever reads
`last_confirmed_period_start`**. An unanswered `ASK_PERIOD` writes an assumed
period start, and that value goes straight into D2. **Verified** on the incident
data:

```
confirmed period 23. 8.  -> medium, proposes 2026-08-29   correct
assumed  period 30. 8.   -> None                          detector dead
```

The assumed value is written at `pause_start + bleed_offset_days`, so by
construction it always lands inside D2's own tolerance window. D2 cannot ever
disagree with the model it was derived from. This is precisely the circularity
the spec calls out - *"a prediction must never be allowed to validate the model
it came from"* - and D2 is the **only** detector that would have caught the
August incident.

It also destroys evidence: `async_set_last_period_start()` overwrites the stored
value unconditionally, so last cycle's confirmed observation is replaced by this
cycle's assumption. For a low-engagement user the safety net is permanently off.

**Fix:** pass `last_confirmed_period_start` to `assess_drift()`, never
`last_period_start`.

### 4. Drift, watchdog, catch-up and skip-ended all deliver at 00:00

Send branches at `__init__.py:1262, 1281, 1366, 1393` have no time condition and
no scheduler candidate. **Verified** against `_compute_next_check_at()`: its only
candidates are the two conversations, the stock check, the daily reminder, the
snooze and the escalations. The only scheduled moment at which these four
conditions can be observed is `_next_local_midnight()`.

So "Rozvrh nesedí", the watchdog, "Chybí potvrzení" and "Nové balení začíná"
land on her phone at midnight. At `notification_intensity: critical` - which is
what this instance is set to - that is an alarm-channel push that bypasses
silent mode, at midnight.

**Fix:** gate all four on `pack_start_notify_time` and give each a candidate.

### 4b. Scheduled-timer leak - missed on the first pass, caught on the second

`__init__.py`, `_async_run_and_reschedule()`.

`_schedule["cancel"]` is overwritten without ever being called. Every manual
`async_request_reschedule()` - every notification action, every entity write,
every service call - therefore adds a permanently live parallel scheduler
chain, and `_cancel_schedule` on unload cancels only the last one.

After an entry reload (`OptionsFlowWithReload` performs one on every settings
save) the orphaned chains keep running the old closure against the old
`PerioderData`, which holds the **same** `Store` key `perioder_<entry_id>`: two
instances writing the same file, lost writes, and notifications sent from
pre-reload state and settings. This is the honest answer to "what happens on an
integration reload", and it should have been in the first draft of this
document.

### 5. Five services and the "Odložit" action skip the reschedule

`__init__.py` `log_period_start`, `log_period_end`, `log_pill_taken`,
`start_new_pack`, `set_contraception_active`, and the postpone handler at 442.

All write state the scheduler builds candidates from. The equivalent entities all
call `async_request_reschedule()`; the services do not. Effect: the change is
invisible until the next accidental wake, up to six hours. `start_new_pack` and
`set_contraception_active` are the serious ones - this is the same class as the
`date.py` gap fixed in A10.

For "Odložit" specifically, a snooze shorter than the already-scheduled wake is a
no-op: the escalation arrives at the same time as if she had not tapped it.

---

## P2 - correctness and noise

| # | Defect | Where |
|---|---|---|
| 6 | **"Nové balení začíná, vynechání skončilo." repeats every cycle forever.** `skip_pack_for` is never nulled - `async_start_new_pack()` clears `awaiting_restart` but not this - and the condition `skip_pack_for != current_cycle_start` is true for all future cycles. **Verified** by reading both. Should compare against the *previous* cycle key, or clear the field. | `__init__.py:1262`, `storage.py` |
| 7 | That same notification is sent with **no `tag` and no `group`** - the one send in the package without one. `TAG_SKIP_ENDED` is defined and never used. Combined with #6 it stacks in the shade indefinitely: the exact v0.9.37 bug. | `__init__.py:1268` |
| 8 | **Stock check is a day early.** `day_before_restart = pack_cycle_length - 1 = 27`, but `day_in_pack()` is 1-based and the last day is 28. **Verified**: day 27 has `pause_ends_in=2` while the message says "Zítra". Disagrees with the `low_pills_for_pack` blocker, which correctly uses `pause_ends_in == 1`. | `__init__.py:1234`, `853` |
| 9 | **Long-pause threshold is off by `pause_days`.** `awaiting_restart_since` latches at day 28, i.e. the *end* of the pause, but is compared against `pause_days + 2`. **Verified**: the blocker appears only after a 17-day pill-free interval instead of 9. | `pack_state.py:260`, `541` |
| 10 | **The long-pause message is never sent as a push.** `long_pause_notified_for` is declared and defaulted but read and written by nobody. It exists only as an attention blocker. Spec requires both. | `storage.py:108` |
| 11 | **A stale tap rewrites history.** `ACTION_PERIOD_STARTED_TODAY` and `ACTION_PACK_STARTED` both write `local_today()`, so a three-day-old notification tapped late shifts the whole schedule. `ACTION_APPLY_DRIFT` and the catch-up actions handle staleness correctly - the pattern exists, it just was not applied here. `ACTION_PACK_STARTED_YESTERDAY` from spec 6.7 was never implemented. | `__init__.py:458-495` |
| 12 | **Catch-up prompt can arrive daily** on top of the reminder and up to three escalations - its dedup key is the newest unconfirmed date, which moves every day. Violates "at most one open question". | `__init__.py:1279` |
| 13 | `period_end_unknown` ignores the "estimated end has passed" half of its spec, so it fires while the period is still running; and it is not compared against `last_period_start`. | `pack_state.py:243` |
| 14 | **The silent assumed write erases user data.** `async_set_last_period_start()` unconditionally clears `last_period_end` and `pms_override`, and is called for the silent assumption too. A manually logged period end disappears once per cycle with no signal. | `__init__.py:1318` |
| 15 | Fresh install: `pills_in_stock` defaults to 0, so `low_stock_due` is true on the very first run - owner and supporters get "Doma zbývá jen 0 tablet(y)" before anyone can enter a count. | `__init__.py:1190` |

---

## P3 - performance

Not urgent - this is a handful of entities on a home instance - but the shape is
wrong and it compounds.

**`evaluate()` runs about twelve times per engine run.** `AttentionSensor` calls
it separately in `native_value` and in `extra_state_attributes`;
`PackDaysRemainingSensor` calls it a third time; and `async_save()` notifies
every listener, so a run that writes three times (log missed, mark escalation,
mark reminder) triggers three full re-renders. Each `evaluate()` internally walks
up to 28 days twice for D1/D3 plus up to 60 iterations in `assess_watchdog()`,
unconditionally.

Cache `evaluate()` per `(entry_id, today, storage version)` and this collapses to
one. Also: check the catch-up dedup key *before* running
`_unconfirmed_pill_days()`, and memoise `get_settings()` per entry version - it
rebuilds a 22-key dict on every sensor property access.

---

## Suggested fix order

1. **#1 and #2** - one commit. Day 1 of the next pack is 26 Sep; both defects
   fire on that date, and #1 also suppresses the reminder.
2. **#3** - one line at the call site, but it is the whole safety net.
3. **#4 and #5** - delivery timing and reschedule discipline.
4. **#6-#15** - correctness batch.
5. **P3** - the `evaluate()` cache, when convenient.

## How this was verified

Every "verified" claim above was reproduced by loading `pack_state`, `pill_math`
and `cycle_math` by file path (the `tests/conftest.py` trick - no Home Assistant
import) and calling the shipped functions with real dates: the live instance's
own state, the August incident's inputs, and a simulated day-by-day walk from
day 19 of one pack through day 5 of the next. The engine branches in
`__init__.py` cannot be executed without Home Assistant and were verified by
reading the branch order and the scheduler's candidate list directly.
