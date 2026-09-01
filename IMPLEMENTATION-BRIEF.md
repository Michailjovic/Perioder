# Perioder M8 - Implementation Brief

**This is the executable brief.** Work through it top to bottom.

Two design documents sit behind it and carry the reasoning:

- `PARAMETERS-AND-UI.md` - **the spec.** Section 2.2 is the core of the whole
  milestone. When this brief and that file disagree, that file wins.
- `NOTIFICATION-LOGIC-PLAN.md` - why any of this exists. Read sections 1-3
  before writing code; skim the rest.

Ship in four increments (A-D below). Each gets its own `manifest.json` version
bump and `CHANGELOG.md` entry, Keep a Changelog format, English. **Do not batch
them into one commit** - each is independently useful and independently
revertable, and increment A is meant to be verified against the live instance
before B lands.

---

## 0. Non-negotiables

Repeated here so you never have to go looking. Violating any of these is a
defect even if the tests pass.

1. **`__init__.py` must not bind a bare `date` or `time` at module level.** The
   aliases `dt_date` / `dt_time` are load-bearing: this package has `date.py`
   and `time.py` submodules that clobber those names the moment the platforms
   are set up. Read the comment above the imports.
2. **Use `time_util.local_now()` / `local_today()` everywhere.** Never bare
   `datetime.now()` / `date.today()` - that was the v0.9.16 bug that stopped the
   reminder firing at all.
3. **Every `notify.mobile_app_*` call carries a `tag`, and normally
   `group: NOTIFICATION_GROUP`.** See `notifications.py`'s module note (v0.9.37).
4. **At most three actions per notification.** Extra ones are silently dropped by
   some Android versions.
5. **Every dedup key is keyed to a value that moves forward on its own each
   cycle** - `pill_math.current_pack_start()` for pack-related keys,
   `last_period_start` for cycle-related ones. Never to the raw
   `pack_start_date`, which never changes. See that function's docstring.
6. **Every handler that changes state the scheduler depends on ends with
   `await data.async_request_reschedule()`.**
7. **Keep each check wrapped in its own `try/except`** in
   `_async_run_and_reschedule()`. An exception in new logic must never kill the
   reschedule chain or take the other check down with it.
8. **Never auto-change the contraception schedule.** Drift detection proposes;
   a human taps to confirm.
9. **Never assess whether contraceptive protection still holds.** No counting
   missed pills against the 7-day rule, no "you are/aren't protected", no advice
   after a missed dose. State observed facts and point at the leaflet.
10. **Only an explicit user switch may suppress a reminder.** Low stock,
    suspected drift, unknown period end - all change the *message*, never
    silence it.
11. **Repo text is English; Czech user-facing strings stay Czech and verbatim.**
12. **Never put real `alina` entity IDs in a tracked file.** Public examples use
    the `test` slug. `*alina*` is gitignored.

---

## Increment A - v0.9.38: make the state visible (no behaviour change)

Nothing new is sent to anyone in this increment. The point is that the August
incident would have been *visible on the dashboard* without a single extra
notification, and that you can verify the new state machine against the live
instance before it starts acting on it.

### A1. New pure module `custom_components/perioder/pack_state.py`

No Home Assistant imports - same rule as `cycle_math.py` / `pill_math.py`, so it
is unit-testable without a running instance.

Implement exactly the dataclasses and `evaluate()` signature in
`PARAMETERS-AND-UI.md`'s companion, `NOTIFICATION-LOGIC-PLAN.md` section 6.1,
plus the blocker set from 6.2. `evaluate()` is the single entry point; both the
notification engine and the sensors must call it so they can never disagree
about what state the pack is in.

Add the conversation state to `PackState`:

```python
CONV_NONE = "none"
CONV_ASK_PERIOD = "ask_period"
CONV_WAIT_RESTART = "wait_restart"
```

with a `conversation: str` field, derived per `PARAMETERS-AND-UI.md` 2.2:

- `CONV_ASK_PERIOD` when `day > pack_size`, this cycle's period is not yet
  `confirmed`, and `day < pack_size + pause_days`
- `CONV_WAIT_RESTART` when `day >= pack_size + pause_days`
- `CONV_WAIT_RESTART` wins if both would apply - **at most one open question at
  a time**, and the older one closes as `assumed`

### A2. `assess_drift()` in the same module

Three signals per `NOTIFICATION-LOGIC-PLAN.md` 6.3, D1 > D2 > D3, first match
wins. Two things that section calls out and are easy to get wrong:

- **D1's scan window stays bounded to the current `pack_size + pause_days`
  days.** Do not widen it to the whole log - historical noise (see increment C)
  would otherwise generate endless false positives.
- **D2 must normalise its proposal.**
  `raw = last_period_start - (pack_size + bleed_offset_days - 1)` is the start of
  the pack that *contained* the bleed, one or more cycles back. Run it through
  `pill_math.current_pack_start(raw, today, pack_size, pause_days)` before
  returning it.

Return `None` when `not active`, when `pause_days == 0`, when drift detection is
disabled, or when `drift_dismissed_for == current cycle key`.

### A3. Storage fields

Add to `NotificationState` and `ContraceptionState` in `storage.py`. All are
backfilled by the existing `setdefault` loop in `async_load()`, so there is no
schema migration - **verify that, do not assume it.**

```python
# ContraceptionState
skip_pack_for: str | None                    # cycle key the skip applies to

# top-level PerioderStorageData
last_period_start_source: str                # "confirmed" | "assumed"
last_confirmed_period_start: str | None      # never overwritten by an assumption

# NotificationState
pack_start_notified_for: str | None
ask_period_notified_on: str | None           # ISO date, re-asked daily
wait_restart_notified_on: str | None         # ISO date, re-asked daily
stock_check_notified_for: str | None
drift_notified_for: str | None
drift_dismissed_for: str | None
long_pause_notified_for: str | None
watchdog_notified_on: str | None
notify_failures: int
```

`async_set_last_period_start()` gains a `source: str = "confirmed"` parameter,
and only writes `last_confirmed_period_start` when `source == "confirmed"`.
Existing callers (the service, `date.py`) keep the default and so keep writing
confirmed values - check every call site.

### A4. Derive `cycle_length`

In `settings.py`, add `effective_cycle_length(entry, data) -> int`: returns
`pack_size + pause_days` when contraception is active and `pause_days > 0`,
otherwise the configured `CONF_CYCLE_LENGTH`. Use it in `sensor.py`,
`calendar.py`, `binary_sensor.py` and both notification checks in `__init__.py`
everywhere `settings[CONF_CYCLE_LENGTH]` is read today. Leave the setting itself
in place - it is still the fallback.

### A5. `sensor.*_attention`

State = number of open items (an integer, so a dashboard can compare it).
Attributes: `items` (list of `{id, severity, message, fix_hint}`), `most_severe`,
`drift` (the `DriftAssessment` as a dict, or `None`). **Not**
`EntityCategory.DIAGNOSTIC` - it belongs on the main card.

Items come from `PackState.blockers` plus:
- drift suspected
- `last_period_start` older than ~1.5 cycle lengths with no assumption possible
- `notify_failures >= 2`
- pause running longer than `pause_days + 2`

### A6. Status-line data

Add `next_pack_start` and `pause_ends_in` attributes to
`sensor.*_pack_days_remaining`, so the dashboard can render
`Pauza, nové platíčko 4. 9. (za 3 dny)` instead of a bare `paused`.

### A7. Notify-failure counter (invariant I5)

In `notifications.async_send_to_device()`, when `_legacy_notify_service()`
returns `None`, increment `notify_failures`; reset to 0 on a successful call.
At `>= 2`, raise a `persistent_notification` (admin-facing, stable
`notification_id`, so it replaces rather than stacks). This is the failure mode
where everything else in this milestone becomes invisible - a send that silently
no-ops while the debug trace happily reports success.

### A8. Debug trace

Extend `_async_update_debug_trace()`'s `outcome` to name the matched rule, the
conversation state, and every active blocker:

```
pravidlo 1 (pauza, nové platíčko 26.9., za 3 dny) | konverzace: ask_period | blockery: - | drift: ne
```

`"dnes je pauza balení, není co připomínat"` was true and useless. The trace must
answer *is this silence correct?*, not *is the code quiet?*.

### A10. Missing reschedule on the date entities

Found while writing this brief. `time.py`, `select.py`, `switch.py` and
`button.py` all call `data.async_request_reschedule()` after writing, for the
reason `time.py`'s docstring spells out at length. **`date.py` does not** - so
setting `date.*_pack_start_date`, the single most consequential change anyone can
make, does not nudge the scheduler and only takes effect at whatever wake was
already pending (up to the 6h heartbeat).

Add the call to all three `date.py` entities, and audit `number.py` for the same
omission. See non-negotiable 6.

### A9. Tests

Register `pack_state` in `tests/conftest.py` alongside the other pure modules
(same by-file-path loading - do not import the package). New
`tests/test_pack_state.py`, and the full list in
`NOTIFICATION-LOGIC-PLAN.md` section 9 is mandatory, in particular:

```python
# The August 2026 incident, asserted against ground truth.
# Alina confirmed she took the first pill of the current pack on 2026-08-29.
assess_drift(
    pack_start_date=date(2026, 8, 7),
    last_period_start=date(2026, 8, 23),
    pack_size=21, pause_days=7,
    today=date(2026, 9, 1),
    ...
).proposed_pack_start == date(2026, 8, 29)   # normalised, NOT the raw 2026-08-01
```

Also assert structurally that **no blocker other than the three user-initiated
ones sets `suppresses_reminder`**, over the whole blocker set - so a later edit
cannot quietly reintroduce a silent failure mode.

### A - acceptance

Deploy, restart, and check the live instance: `sensor.*_attention` and the debug
trace should describe the current state correctly, and **nothing new should have
been sent to anybody**. Do not start increment B until that is confirmed.

---

## Increment B - v0.9.39: the conversation

This is the highest-value increment in the milestone. Implement
`PARAMETERS-AND-UI.md` section 2.2 exactly; it supersedes rules 2 and 3 of the
decision table in `NOTIFICATION-LOGIC-PLAN.md` 6.6.

### B1. Settings

`const.py`, `settings.py`, `config_flow.py`, `strings.json`,
`translations/cs.json`, `translations/en.json`:

| key | default |
|---|---|
| `CONF_PACK_START_NOTIFY_TIME` | `"09:00:00"` |
| `CONF_DRIFT_DETECTION_ENABLED` | `True` |
| `CONF_WATCHDOG_DAYS` | `3` |
| `CONF_BLEED_OFFSET_DAYS` | `2` |

(`CONF_PACK_START_HEADS_UP_DAYS` from the earlier draft is **not** needed - the
heads-up became the conditional stock check.)

### B2. Actions

Add to `const.py`, each suffixed with `entry_id` exactly like the two existing
prefixes, and handle all of them in `_async_handle_notification_action()`:

| constant | title | effect |
|---|---|---|
| `ACTION_PERIOD_STARTED_TODAY_PREFIX` | `Začala dnes` | `async_set_last_period_start(today, source="confirmed")` |
| `ACTION_PERIOD_NOT_YET_PREFIX` | `Ještě ne` | re-arm for tomorrow, nothing written |
| `ACTION_PACK_STARTED_PREFIX` | `Začala jsem` | `async_start_new_pack(today)` |
| `ACTION_STILL_PERIOD_PREFIX` | `Ještě mám periodu` | re-arm for tomorrow |
| `ACTION_NO_PILLS_PREFIX` | `Nemám balení` | `async_set_pills_in_stock(0)`, notify `CATEGORY_CONTRACEPTION_RESTOCK`, re-arm |
| `ACTION_CONFIRM_PILL_LATE_PREFIX` | `Vzala jsem, jen nepotvrdila` | `async_log_pill_taken(today)` |
| `ACTION_STOCK_OK_PREFIX` | `Mám` | clears the stock question for this cycle |

Every one ends with `await data.async_request_reschedule()`.

### B3. The state machine in the engine

Restructure `_async_check_contraception_notifications()` to read `PackState`
from `pack_state.evaluate()` and dispatch on `conversation` before falling
through to today's reminder/escalation logic. Message and action sets exactly as
`PARAMETERS-AND-UI.md` 2.2 specifies.

- `ASK_PERIOD` fires at `pack_start_notify_time`, dedup on
  `ask_period_notified_on == today`
- `WAIT_RESTART` fires at `reminder_time`, dedup on
  `wait_restart_notified_on == today`
- `LAST_PILL`: on day `== pack_size`, append
  `Poslední tableta z platíčka, zítra začíná pauza.` to the ordinary reminder.
  Text only - actions stay `[Vzal(a) jsem] [Odložit]`.
- Escalation gains the third action `Vzala jsem, jen nepotvrdila`, giving
  `[Vzal(a) jsem] [Vzala jsem, jen nepotvrdila] [Odložit]` - still three.

### B4. Silent assumption

When `ASK_PERIOD` closes unanswered (because `WAIT_RESTART` becomes due), write
`last_period_start` for `pause_start + bleed_offset_days` with
`source="assumed"`. Calendar and cycle sensors keep working; **D2 ignores it.**

### B5. Conditional stock check

Day before `pack_size + pause_days`, at `pack_start_notify_time`, **only if
`pills_in_stock < pack_size`**: `Zítra začíná nové platíčko. Máš ho doma?` with
`[Mám] [Nemám]`. Dedup on the cycle key. With a healthy stock this never fires -
that is the intent.

### B6. Long pause

Once, when the pause exceeds `pause_days + 2`, dedup on the cycle key:

> `Pauza je delší než obvyklých {pause_days} dní. Co v takovém případě dělat, je v příbalovém letáku.`

Nothing more - no day count of lost protection, no recommendation. Also raise it
as an `attention` item.

### B7. Scheduler

Add candidates to `_compute_next_check_at()` for `pack_start_notify_time` on days
where `ASK_PERIOD` or the stock check could fire, and for `reminder_time` on
`WAIT_RESTART` days. Same contract as today: approximately right is enough - a
mistimed wake re-runs, finds nothing, and reschedules correctly.

---

## Increment C - v0.9.40: correction and repair tooling

Everything in `PARAMETERS-AND-UI.md` sections 4 and 5.

### C1. Her controls

- `number.*_pill_number_today` - range `1..pack_size`; setting `n` writes
  `pack_start_date = today - (n - 1)` and activates tracking. Reading it back
  shows the model's current belief, which makes it self-checking. See
  `PARAMETERS-AND-UI.md` 2.1 for why this replaces asking for a date.
- `button.*_undo_pill_today`
- `date.*_log_pill_for_date` - retroactive single-day confirmation
- `button.*_bought_pack` - `pills_in_stock += pack_size`
- `switch.*_skip_current_pack` - backed by `skip_pack_for` holding the cycle key,
  **not a bool**, so it self-clears at the cycle boundary. Semantics in
  `NOTIFICATION-LOGIC-PLAN.md` 6.5; note especially that it must write **no
  `missed` entries** while on.
- `switch.*_contraception_active`

### C2. Catch-up prompt

Per `PARAMETERS-AND-UI.md` 4.1-4.2. Note the subtlety: the target is pill days
whose status is **not `taken`**, which is mostly `missed` entries rather than
gaps - the engine writes `missed` at first escalation, so a day she simply did
not confirm is already recorded. Gap-only detection would find almost nothing.

Set `data.clickAction` to her dashboard path so tapping the notification body
opens the card for the mixed yes/no case that two buttons cannot express.

### C3. Repair services (admin)

`perioder.set_pill_log_range`, `perioder.export_pill_log`,
`perioder.undo_pill_taken` exactly as `PARAMETERS-AND-UI.md` section 5 specifies.
Add all three to `services.yaml` with proper selectors.

Two details that matter more than they look:

- **`adjust_stock` defaults to `false`.** Bulk-decrementing 21 tablets because of
  one historical correction is almost never intended.
- **Backfilled entries get `logged_at: null`** - they are reconstructions, not
  observations, and `pill_math.delay_minutes()` must not invent a delay for them.
  **Audit every reader of `logged_at`** before shipping this:
  `sensor.ContraceptionStatusSensor.extra_state_attributes` and `calendar.py`
  both read it, and `storage.async_load()`'s v0.2.0 migration path also touches
  it.

### C4. Dashboard

`dashboard_test.yaml` / `dashboard_test_admin.yaml` per
`PARAMETERS-AND-UI.md` section 3: one card, one state-dependent primary button, a
status line that is never empty and never just `paused`, and a conditional
"Něco chybí" section driven by `sensor.*_attention`. Correction controls appear
inside that section, not permanently. Admin dashboard shows everything
unconditionally.

Do not touch the `*alina*` copies - they are gitignored and Michael maintains
them.

---

## Increment D - v0.10.0: the safety net

- Drift notification (rule 4) with `[Posunout] [Je to správně]`. The apply
  action encodes the proposed date in the action id
  (`PERIODER_APPLY_DRIFT_{iso_date}_{entry_id}`); **re-run `assess_drift()`
  before applying**, since the notification may be days old. If the
  re-assessment no longer proposes that date, do nothing and say so rather than
  applying a stale shift.
- **Message wording:** show the proposed date and both day numbers, never a
  "±N days" phrasing - model day 26 vs. real day 4 is +22 or -6 depending how you
  count, and both are defensible, so the sentence would be wrong for half its
  readers:
  > `Rozvrh nesedí: model tvrdí 26. den balení, podle periody je to 4. Navrhuji posunout začátek na 29. 8.`
- Watchdog (rule 5), including the over-long-pause branch. **Read the watchdog
  limitation note in `NOTIFICATION-LOGIC-PLAN.md` 6.6 first** - the plain
  "consecutive empty days" branch provably would not have caught the August
  incident, and understanding why is the point.
- Learned `period_duration` from volunteered start/end pairs.
- Update `ANALYZA-A-ROADMAP.md` with M8 and `README.md` with the new entities.

---

## Landmines

Things that have already broken this codebase once, or that this design makes
newly easy to break:

1. Bare `date` / `time` at module level in `__init__.py` - see non-negotiable 1.
2. Dedup keyed to `pack_start_date` instead of `current_pack_start()` - already
   caused the restock notice to fire once, ever.
3. A notification without a `tag` - already caused the v0.9.37 pile-up that
   looked exactly like a logic bug.
4. Widening D1's scan window past the current cycle.
5. Returning D2's raw proposal without normalising it - it points at last month.
6. Letting an `assumed` period value feed D2. A prediction validating the model
   it came from will confirm that model no matter how wrong it is; this is the
   single subtlest way to make the whole safety net useless while every test
   still passes.
7. Adding a blocker that suppresses reminders. Silence is what caused the
   incident.
8. `logged_at: null` on backfilled entries reaching a reader that assumes a
   string.
