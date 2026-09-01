# Perioder M8 - Adherence, Blockers and Manual Correction

**Status:** plan, not yet implemented. Written 2026-08-31 after a live incident.
**Target:** v0.9.38 - v0.10.0, shipped in four phases (see section 8).
**Companion:** `PARAMETERS-AND-UI.md` - the parameter inventory, how each one is
acquired with the least bother, her single-card UI, and retroactive dose logging.
Read that one first if you are implementing; this file is the reasoning behind it.

**Audience:** the implementing agent. Read sections 1-3 before writing any code -
they contain the boundaries that make the rest of the plan safe.

---

## 1. The incident that triggered this

Reported 2026-08-31: "Alina has been in the period where she should be taking
pills for 3 days and got no notification."

Live state at the time of the report (verified via the Home Assistant MCP
connector, so these are facts, not assumptions):

| Entity | Value |
|---|---|
| `date.alina_contraception_pack_start_date` | `2026-08-07` |
| `date.alina_log_period_start` | `2026-08-23` |
| `date.alina_log_period_end` | `unknown` |
| `sensor.alina_contraception_status` | `paused` |
| `sensor.alina_pack_days_remaining` | `0` |
| `sensor.alina_cycle_day` | `10` |
| `binary_sensor.alina_contraception_tracking_active` | `on` |
| `switch.alina_pause_notifications` | `off` |
| `number.alina_pills_in_stock` | `25` |
| `select.alina_notification_intensity` | `critical` |

Regimen is 21/7, so `pack_size = 21`, `pause_days = 7`, `total = 28`.

Working the modulo from the stored `pack_start_date = 2026-08-07`:

- active pill days 1-21 = 7 Aug - 27 Aug
- pause days 22-28 = **28 Aug - 3 Sep**
- next pack day 1 = **4 Sep**

So on 31 Aug the model was on day 25 of 28, i.e. mid-pause, and
`_async_check_contraception_notifications()` correctly returned
`"dnes je pauza balení, není co připomínat"` and sent nothing. **The
notification engine did exactly what it was told. The input was wrong.**

### The stored pack start is off by six days

Reality can be reconstructed from two independent observations:

1. She should have started the new pack ~3 days before 31 Aug, i.e. **29 Aug**.
   With `total = 28` that puts the real pack day 1 at **2026-08-01**.
2. On a combined pill the withdrawal bleed starts inside the pause, typically
   on its second or third day. With a real `pack_start = 2026-08-01`, the pause
   runs 22 Aug - 28 Aug, so a bleed starting **23 Aug** is pause day 2 -
   textbook. The logged `last_period_start = 2026-08-23` matches this exactly.

Both reconstructions independently give **`pack_start_date = 2026-08-01`**, six
days earlier than what is stored. The stored 7 Aug is almost certainly the day
the integration was configured, not the day the pack was actually opened.

### Why nothing caught it

Cross-check the stored model against the logged period: the model says the
pause began 28 Aug, but bleeding was logged on 23 Aug - **five days before the
pause even started**. On a combined pill that is not a variation, it is
impossible. The contradiction sat in the database for over a week and nothing
looked at it, because nothing in the integration ever compares the pack model
against the cycle observations. See section 3.

---

## 2. Root cause: the pack model is open-loop

`pill_math.day_in_pack()` is a pure modulo from a single origin date. That was
a deliberate and good decision - it is what makes the pack rhythm advance
without anything being pressed each cycle (see the design principle in the
project memory, and `pill_math.py`'s docstrings). The problem is not the
modulo. The problem is that **nothing closes the loop**:

- `pill_log` records what was actually taken - **nothing ever reads it back**
  to question the model.
- `last_period_start` records when bleeding actually began - **nothing ever
  compares it** to the pause window the model predicts.
- `pills_in_stock` records the physical supply - it gates one warning and
  otherwise does not participate.

So the model predicts forever and reality never corrects it. A wrong origin
date, a shortened pause, a skipped pack, or a week of non-adherence all
produce the same outcome: the model marches on, and the divergence is
invisible.

And the failure mode is the worst possible one: **when the model is wrong, the
system goes quiet.** A pause day produces silence, and silence is
indistinguishable from correct operation. The engine's most confident state is
the one that hides the bug.

### The two design inversions this plan makes

> **P1. Silence is a state that must be earned, not a default.**
> If contraception is active and has not been deliberately switched off or
> skipped, the system must be able to say *why* it is quiet. A quiet day that
> nothing can explain is itself an event worth notifying about.

> **P2. The model predicts; reality corrects.**
> The modulo stays as the prediction. On top of it goes a reconciliation layer
> that compares the prediction against the pill log and the logged cycle, and
> when they disagree, says so and offers a concrete correction. It never
> applies a correction on its own (see section 3).

---

## 3. Non-goals and hard boundaries

These are not preferences. Do not implement around them.

1. **The integration never auto-changes the contraception schedule.**
   Drift detection proposes; a human confirms with an explicit tap. A heuristic
   that silently shifts `pack_start_date` would be changing a medication
   schedule without consent, and a wrong shift is worse than a stale one.
2. **The integration never assesses whether contraceptive protection still
   holds.** No "you are still protected" / "you are not protected" logic, no
   counting of consecutive missed pills against the 7-day rule, no advice on
   what to do after a missed dose. It may state observed facts ("yesterday's
   dose was not confirmed") and point at the patient information leaflet or a
   doctor. Nothing more.
3. **No blocker except a deliberate user switch may silence a reminder.**
   `pills_in_stock == 0`, suspected drift, an unresolved period end - all of
   these change the *message*, never suppress it. Only
   `switch.*_pause_notifications` and `switch.*_skip_current_pack` (both
   explicit user acts) suppress. This follows directly from P1.
4. **Manual correction must always be possible and must always be reversible.**
   Every derived state has an entity or a notification action that overrides
   it, and nothing is a one-way door. A confirmed dose can be un-confirmed, a
   pack start can be moved in both directions, a skipped pack can be un-skipped.
5. **Assume low-engagement, error-prone input.** The primary user will not open
   Developer Tools, will not call a service, and will not reason about a modulo.
   She will, at most, tap one button on a notification she was already going to
   dismiss. Every correction path must be reachable in one tap from a push
   notification; the entity/service surface exists for the admin, as a fallback,
   not as the main route. **Design the notification actions first and the
   entities second.**

---

## 4. Operating invariants

These are the conditions that must hold for the reminder engine to be correct.
Each row is something the system currently assumes silently. The point of M8 is
to make each one *observable*, *explained when violated*, and *fixable in one
tap*.

| # | Invariant | Today's failure mode | Detection | One-tap fix |
|---|---|---|---|---|
| I1 | `contraception.active = true` when she is on the pill | Returns early with a debug string only; no user-visible signal | already known | new `switch.*_contraception_active` |
| I2 | `pack_start_date` is the real day 1 of the current pack | **silent drift - this is the incident** | drift assessment (5.3) | "Začala jsem nové balení" action; `date.*_pack_start_date` |
| I3 | `pack_size` / `pause_days` match the actual product | wrong rhythm forever | drift assessment (weak signal only) | admin-only, Options Flow |
| I4 | `reminder_time` is a time she can act on | reminder lands when she cannot take the pill | not detectable; high `delay_minutes` is a hint | existing `time.*_reminder_time` |
| I5 | `owner_notify_device` resolves to a live `notify.mobile_app_*` service | **fails silently** by design (`notifications.async_send_to_device()` warns and returns) | send-failure counter (5.4) | admin-only; surfaced as a repair notice |
| I6 | `notifications.paused = false` | correct and visible today | existing | existing switch |
| I7 | Physical pills exist at home | one warning, then silence | `pills_in_stock` (soft signal only) | new `button.*_bought_pack` |
| I8 | `last_period_start` is roughly accurate | feeds cycle sensors and the I2 cross-check | drift assessment | existing `date.*_log_period_start` |

Note on I7: `pills_in_stock` is a hand-maintained number and **will** drift -
it does not decrement when she takes a pill without confirming (scenario S1),
and does not increase when she buys a pack without saying so. Treat it as a
hint, never as truth, and never let it gate a reminder (boundary 3).

Note on I5: this is the one invariant whose violation makes *every other part
of this plan invisible*. A notification that cannot be delivered is worse than
no notification, because the debug trace will happily report "odeslána denní
připomínka ownerovi". Phase 1 must address it.

---

## 5. Behavioural scenario map

The engine has to stay correct across all of these. Each scenario lists what
actually happens in the world, the state it leaves behind, what the system does
today, and what it must do instead.

### S1. Took the pill, did not confirm in the app
The most common deviation by far. The notification arrives, she takes the pill,
swipes the notification away without tapping "Vzal(a) jsem".

- **State:** no `pill_log` entry, `pills_in_stock` not decremented.
- **Today:** escalates up to 3x, writes `missed`, notifies the supporter. A
  false alarm that also teaches her to ignore the escalations.
- **Needed:** retroactive confirmation. `perioder.log_pill_taken(date)` already
  exists but is a *service* - unreachable in practice. Add
  `date.*_log_pill_for_date`, and add a third action to the escalation
  notification: **"Vzala jsem, jen nepotvrdila"**, which logs the dose for
  today and ends the escalation.

### S2. Genuinely forgot the pill
- **State:** `pill_log[today] = missed`. Model still correct.
- **Today:** generic escalation, then silence until tomorrow's reminder, which
  says nothing about yesterday.
- **Needed:** tomorrow's reminder must carry the context -
  `"Včera zůstal nevzatý prášek."` plus a pointer to the leaflet. Facts and a
  pointer only, no advice (boundary 2).

### S3. Took the pill late
Already handled correctly via `pill_math.delay_minutes()`. No change.

### S4. Started a new pack on a different day than the model expects
Causes: shortened the pause deliberately (to move the period before a holiday),
lengthened it by forgetting, ran two packs back to back (long-cycling), or the
origin date was wrong from the start - **the incident case**.

- **State:** model and reality diverge permanently; the modulo never recovers.
- **Today:** undetected.
- **Needed:** the pack-start notification (5.2) with a one-tap
  **"Začala jsem"** that re-anchors `pack_start_date` to the confirmed day, and
  drift assessment (5.3) as the safety net for when she does not answer it.

### S5. Skipping one whole pack on purpose
- **Needed:** `switch.*_skip_current_pack`, scoped to the current pack cycle and
  self-clearing (5.5). Cycle, period, PMS and fertility monitoring continue
  unchanged.

### S6. Stopped taking the pill indefinitely
- **Today:** `perioder.set_contraception_active(false)` handles it correctly and
  cycle tracking already continues (`_async_check_cycle_notifications()`
  deliberately does not gate on `active`). But it is service-only.
- **Needed:** `switch.*_contraception_active` so she can do it herself, and a
  clear dashboard state rather than an unexplained `inactive`.

### S7. Ran out of pills at home
- **Today:** one low-stock warning, then silence. If stock is 0 the reminder
  still fires as if nothing were wrong.
- **Needed:** on a pill day with `pills_in_stock == 0`, the reminder text
  changes to say there are none at home, and a `contraception_restock`
  notification goes to supporters - this is the one problem a partner can
  actually solve. It must **not** suppress the reminder (boundary 3), because
  the stock number may simply be stale.

### S8. Period arrived at an unexpected time
While `active`, a bleed starting outside the predicted pause window is a drift
signal (5.3). While inactive, it is ordinary variation and must not be flagged.

### S9. Never logged the period end
The current live state (`last_period_end = unknown`). Low impact on its own -
the calendar falls back to the `period_duration` estimate - but it removes one
corroborating signal.

- **Needed:** a prompt on the estimated last day: `"Skončila perioda?"` with
  **[Ano, dnes] [Ještě ne]**. Once per cycle, dedup-keyed to
  `last_period_start`.

### S10. Entered a wrong date
Everything must be overwritable in both directions. Mostly true today; keep it
true for every new field.

### S11. Travel across time zones
`reminder_time` is Home Assistant's local time. Known limitation, explicitly
out of scope. Do not attempt to solve it.

### S12. Phone off, no signal, Companion app logged out
Invariant I5. The send silently no-ops and the debug trace still claims success.

- **Needed:** when `_legacy_notify_service()` returns `None`, record it, and
  raise a `persistent_notification` (admin-facing) after two consecutive
  failures. Do not spam.

### S13. Ignores notifications entirely
The behaviour the whole plan has to survive. After `escalation_max_count` the
system goes quiet until the next day, and a push notification that has been
dismissed leaves no trace.

- **Needed:** (a) the watchdog (5.4) - N consecutive days with no confirmation
  and no explanation triggers a distinct, harder-to-ignore notice; (b) a
  **persistent visual state** on the dashboard that stays red until resolved,
  because a notification is ephemeral and a dashboard card is not.

### S14. Confirmed by mistake, or confirmed but did not take it
- **Today:** once `taken` is written there is no way back without a service call,
  and `pills_in_stock` has already been decremented.
- **Needed:** `button.*_undo_pill_today` - removes today's `pill_log` entry and
  gives the stock decrement back. Boundary 4.

---

## 6. Target architecture

### 6.1 New pure module: `pack_state.py`

`__init__.py` is already 1165 lines and
`_async_check_contraception_notifications()` is a long linear branch chain.
Everything below is decision logic with no I/O, so it goes in a new pure module
next to `cycle_math.py` and `pill_math.py` - **no Home Assistant imports**, so
it is unit-testable without a running instance. This is the same reasoning
those two modules already document.

```python
# custom_components/perioder/pack_state.py
from dataclasses import dataclass, field

SEVERITY_INFO = "info"
SEVERITY_WARN = "warn"
SEVERITY_BLOCK = "block"

PHASE_PILL = "pill"
PHASE_PAUSE = "pause"
PHASE_SKIPPED = "skipped"
PHASE_INACTIVE = "inactive"

@dataclass(frozen=True)
class Blocker:
    id: str
    severity: str
    suppresses_reminder: bool   # True ONLY for user-initiated switches
    message: str                # Czech, user-facing
    fix_hint: str               # Czech, what to tap

@dataclass(frozen=True)
class DriftAssessment:
    confidence: str             # "high" | "medium" | "low"
    evidence: str               # Czech, which signal fired
    offset_days: int            # signed; negative = model is running late
    proposed_pack_start: date | None   # None when only "something is off"

@dataclass(frozen=True)
class PackState:
    phase: str
    day: int
    cycle_start: date           # pill_math.current_pack_start()
    pack_start_today: bool      # day == 1
    pause_ends_in: int | None   # days until the next pack day 1
    blockers: list[Blocker] = field(default_factory=list)
    drift: DriftAssessment | None = None

    @property
    def reminder_suppressed(self) -> bool:
        return any(b.suppresses_reminder for b in self.blockers)
```

One entry point, called from both the notification engine and the sensors so
they can never disagree:

```python
def evaluate(*, active, pack_start_date, today, pack_size, pause_days,
             pill_log, pills_in_stock, low_stock_threshold,
             skip_pack_for, notifications_paused,
             last_period_start, drift_dismissed_for,
             drift_enabled=True, bleed_offset_days=2,
             tolerance_days=2) -> PackState: ...
```

### 6.2 Blockers

| id | condition | severity | suppresses | message (cs) |
|---|---|---|---|---|
| `notifications_paused` | `notifications.paused` | info | **yes** | `Notifikace jsou pozastavené.` |
| `pack_skipped` | `skip_pack_for == current cycle key` | info | **yes** | `Toto balení se vynechává.` |
| `contraception_inactive` | `not active` | info | **yes** | `Antikoncepce se momentálně nesleduje.` |
| `no_pills` | `pills_in_stock == 0` | block | no | `Doma nejsou žádné tablety.` |
| `low_pills_for_pack` | `pills_in_stock < pack_size`, evaluated at the pack-start heads-up only | warn | no | `Doma zbývá jen {n} tablet, na celé balení jich je potřeba {pack_size}.` |
| `missed_yesterday` | yesterday was a pill day and is not `taken` | warn | no | `Včera zůstal nevzatý prášek.` |
| `pack_drift` | `drift is not None` | warn | no | `Rozvrh balení možná nesedí se skutečností.` |
| `period_end_unknown` | `active` and `last_period_end is None` and the estimated end has passed | info | no | `Není zapsaný konec periody.` |

The three suppressing blockers are all direct results of a user action. Nothing
else suppresses (boundary 3).

### 6.3 Drift assessment

```python
def assess_drift(*, pack_start_date, today, pack_size, pause_days,
                 pill_log, last_period_start,
                 bleed_offset_days=2, tolerance_days=2) -> DriftAssessment | None
```

Three signals, checked in this order; the first that fires wins.

**D1 - a dose confirmed on a pause day (confidence `high`).**
Scan `pill_log` over the last `pack_size + pause_days` days for an entry with
status `taken` on a day the model calls pause. On a 21/7 regimen no pill is
taken during the pause, so this is direct proof the model is wrong. Take the
earliest such day in the most recent contiguous run of confirmed doses and
propose `pack_start = that day`, normalised into the current cycle.

**D2 - bleeding began outside the pause window (confidence `medium`).**
Let `pause_start` / `pause_end` be the pause of the cycle `last_period_start`
falls into. If `last_period_start` is outside
`[pause_start - tolerance_days, pause_end + tolerance_days]`, propose

```
raw      = last_period_start - (pack_size + bleed_offset_days - 1)
proposed = pill_math.current_pack_start(raw, today, pack_size, pause_days)
```

**The normalisation step is not optional.** `raw` is the start of the pack that
*contained the bleed*, which is one or more cycles in the past; proposing it
verbatim would show her a date from last month. `current_pack_start()` already
walks it forward in whole `pack_size + pause_days` steps to the cycle `today`
falls in - that is exactly what it exists for.

For the incident: `raw = 2026-08-23 - (21 + 2 - 1) = 2026-08-01`, normalised to
`2026-08-29` for `today = 2026-09-01`. **Confirmed by Alina on 2026-09-01: she
took the first pill of the current pack on 29 Aug.** The two dates are congruent
mod 28 so the maths is identical either way, but 29 Aug is the one to show.

**Do not phrase the difference as "±N days" in the message.** Model day 26 vs.
real day 4 is +22 or -6 depending on which way you count it, and both readings
are defensible, which means the sentence will be wrong for half of the people
who read it. Show the date and the two day numbers instead:

> `Rozvrh nesedí: model tvrdí 26. den balení, podle periody je to 4. Navrhuji posunout začátek na 29. 8.`

Keep a raw signed `offset_days` on `sensor.*_attention` for automations, but keep
it out of the user-facing text.

**D3 - unexplained silence (confidence `low`, no proposal).**
`>= 5` consecutive model pill days with no `pill_log` entry at all, while the
`pack_size + pause_days` window before them had good adherence. Returns a
`DriftAssessment` with `proposed_pack_start = None` - "something is off, check
it" and nothing more. This overlaps with the watchdog; the watchdog is the one
that notifies, D3 only colours the message.

Guards:
- return `None` when `not active`, or when `drift_enabled` is off, or when
  `drift_dismissed_for == current cycle key`
- return `None` when `pause_days == 0` (continuous regimen - D1 and D2 are both
  meaningless there)
- **never apply anything**; `assess_drift` is pure and returns a proposal

### 6.4 Watchdog

The last line of defence against every cause at once, including causes not
foreseen here. Conditions, all required:

- `active`, not paused, not skipped
- no `pill_log` entry of any status for `watchdog_days` consecutive days
  (default 3, `0` disables)
- and the model says at least one of those days was a pill day, **or** the model
  says all of them were pause days but the pause has run longer than
  `pause_days + 2` (which cannot happen with correct data, so it means the data
  is wrong)

Fires at most once per `watchdog_days` window, dedup-keyed to the date it fired.
Message: `"Už {n} dní se nepotvrdil žádný prášek. Je všechno v pořádku?"`
Actions: **[Beru dál] [Neberu toto balení] [Něco nesedí]**.

Note the second condition. That branch is what would have caught the incident on
about 25 Aug regardless of whether drift detection existed, because the pause
would have been in its 4th day with no activity while a bleed had already been
logged. **A watchdog that only checks pill days would have stayed silent for the
same six days the engine did.** It has to be able to fire *during* a pause.

### 6.5 The skip switch

`switch.*_skip_current_pack`, backed by `notifications.skip_pack_for: str | None`
holding the cycle key it applies to - **not a plain bool**. Turning it on stores
`pill_math.current_pack_start(...).isoformat()`; `is_on` is
`skip_pack_for == current cycle key`, so it clears itself the moment the pack
cycle rolls over. No state to remember to reset, which is what the project's
"nothing gets pressed every cycle" principle demands.

Semantics while on:
- no pill reminders, no escalations, no pack-start notice
- **no `missed` entries written to `pill_log`** - a skipped pack must not
  produce a month of false missed doses in the history or the calendar
- no restock / low-stock nagging tied to the pack
- cycle, period, PMS and fertility notifications **continue unchanged**
- when the cycle rolls over, send `"Nové balení začíná, vynechání skončilo."`
  before the ordinary pack-start notice

Relationship to the existing off-switch, which is the two-level model to keep:

- **this one pack only** -> `switch.*_skip_current_pack` (self-clearing)
- **indefinitely** -> `contraception.active = false`, which already keeps cycle
  tracking running

Do not add a third mode.

While skipped or inactive, `sensor.*_fertility` stops being decorative. When
`goal == "avoid"`, the fertile-window supporter notification should carry
`" (bez antikoncepce)"`. State the fact; do not recommend anything (boundary 2).

### 6.6 Daily notification decision table

Replaces the linear branch chain in
`_async_check_contraception_notifications()`. Evaluated at every scheduled wake;
first matching rule wins for the owner-facing message. Dedup keys in brackets.

| # | Condition | Message | Actions |
|---|---|---|---|
| 0 | any suppressing blocker | *nothing sent*; debug trace states which blocker | - |
| 1 | `phase == pause`, `pause_ends_in > 1` | *nothing sent* - legitimate silence, but the dashboard shows `Pauza, nové balení {date} (za {n} dní)` | - |
| 2 | `phase == pause`, `pause_ends_in == 1`, at `pack_start_notify_time` [`pack_start_heads_up_notified_for`] | `Zítra končí pauza a začíná nové balení. Máš ho doma?` | [Mám] [Nemám] |
| 3 | `pack_start_today`, at `pack_start_notify_time` [`pack_start_notified_for`] | `Dnes začíná nové balení.` | [Začala jsem] [Začala jsem včera] [Vynechávám] |
| 4 | drift assessment present [`drift_notified_for`] | `Rozvrh nesedí: {evidence}. Navrhuji posunout začátek balení na {date} ({n} dní).` | [Posunout] [Je to správně] |
| 5 | watchdog fired [`watchdog_notified_on`] | `Už {n} dní se nepotvrdil žádný prášek. Je všechno v pořádku?` | [Beru dál] [Neberu] [Něco nesedí] |
| 6 | pill day, not confirmed, `now >= reminder_time`, first send today | `Čas na prášek` + `missed_yesterday` / `no_pills` sentence if present | [Vzal(a) jsem] [Odložit] |
| 7 | pill day, grace elapsed, escalation `< max` | `Stále nepotvrzeno` | [Vzal(a) jsem] [Vzala jsem, jen nepotvrdila] [Odložit] |
| 8 | pill day, confirmed | clear the reminder tag (existing v0.9.37 behaviour) | - |

Rules 2-5 are new. Rules 6-8 are today's behaviour with richer text.

> **Superseded 2026-08-31:** rules 2 and 3 were revised. The pause is now
> **silent** in the normal case - the expected bleed is written silently with an
> `assumed` provenance flag rather than asked about - and pack day 1 carries one
> consolidated question. The stock check fires only when stock is actually
> short. Implement `PARAMETERS-AND-UI.md` section 2.2 instead of rules 2 and 3
> as written below. The rest of the table stands.

> **Watchdog limitation, important.** Section 6.4's "consecutive days with no
> entry" branch **would not have caught the August incident**: the model's pause
> was internally consistent, so the empty days were indistinguishable from a
> correct pause. No signal derived from the pack model can catch a wrong pack
> model. D2 - a *confirmed* period start falling outside the modelled pause - is
> the only detector that would have fired. In the final design the
> `ASK_PERIOD` / `WAIT_RESTART` conversation (`PARAMETERS-AND-UI.md` 2.2)
> supplies confirmed period data every cycle as a by-product, so D2 always has
> fuel - but that also means **the conversation is load-bearing, not a UX
> nicety**. Do not remove either question as part of reducing notifications.

Rules 2 and 3 fire at a **new, separate morning time**
(`pack_start_notify_time`, default `09:00:00`), not at the evening
`reminder_time`. Starting a pack is a *preparation* task - is the pack in the
drawer, is it in her bag - and 21:00 is too late to fix "there isn't one".
Taking today's pill stays on `reminder_time`.

**Companion app constraint: at most three actions per notification.** Do not
exceed it - extra actions are dropped silently on some Android versions.

### 6.7 Notification actions

Add to `const.py`, all suffixed with `entry_id` exactly like the two existing
ones, and all handled in `_async_handle_notification_action()`:

| constant | title | effect |
|---|---|---|
| `ACTION_PACK_STARTED_PREFIX` | `Začala jsem` | `async_start_new_pack(today)` |
| `ACTION_PACK_STARTED_YESTERDAY_PREFIX` | `Začala jsem včera` | `async_start_new_pack(today - 1)` |
| `ACTION_SKIP_PACK_PREFIX` | `Vynechávám` | set `skip_pack_for` to the current cycle key |
| `ACTION_APPLY_DRIFT_PREFIX` | `Posunout` | `async_start_new_pack(proposed_pack_start)` |
| `ACTION_DISMISS_DRIFT_PREFIX` | `Je to správně` | set `drift_dismissed_for` to the current cycle key |
| `ACTION_CONFIRM_PILL_LATE_PREFIX` | `Vzala jsem, jen nepotvrdila` | `async_log_pill_taken(today)` |
| `ACTION_NO_PILLS_PREFIX` | `Nemám` | `async_set_pills_in_stock(0)` + notify restock supporters |
| `ACTION_PERIOD_ENDED_PREFIX` | `Ano, dnes` | `async_set_last_period_end(today)` |

`ACTION_APPLY_DRIFT_PREFIX` needs the proposed date. The action identifier is
the only thing that survives the round trip, so encode it:
`PERIODER_APPLY_DRIFT_{iso_date}_{entry_id}`. Parse it back in the handler and
**re-run `assess_drift()` before applying** - the notification may be days old
and the state may have moved on. If the re-assessment no longer proposes that
date, do nothing and send a short "už to nesedí, zkontroluj ručně" instead of
applying a stale shift.

Every action handler must end with `await data.async_request_reschedule()` -
this is the v0.9.37 lesson, and every one of these changes something the
scheduler's next wake depends on.

### 6.8 New entities

Phase them (section 8); the full target set:

| entity | purpose | scenario |
|---|---|---|
| `switch.*_skip_current_pack` | skip this one pack | S5 |
| `switch.*_contraception_active` | mirror of the existing service | S6 |
| `sensor.*_attention` | **state = number of open items**, attributes `items` (id, severity, message, fix_hint), `most_severe`, `drift` | S13 |
| `button.*_undo_pill_today` | un-confirm today | S14 |
| `button.*_bought_pack` | `pills_in_stock += pack_size` | S7 |
| `button.*_started_new_pack_today` | one-tap re-anchor | S4 |
| `date.*_log_pill_for_date` | retroactive confirmation | S1 |

`sensor.*_attention` is the "is everything OK?" answer and the anchor for the
persistent dashboard state S13 needs. Not `EntityCategory.DIAGNOSTIC` - it
belongs on the main card. Also extend `sensor.*_pack_days_remaining` with
`next_pack_start` and `pause_ends_in` attributes so rule 1's silence is visible.

### 6.9 New settings

In `const.py` / `settings.py` / `config_flow.py` / `strings.json` /
`translations/{cs,en}.json`:

| key | default | meaning |
|---|---|---|
| `CONF_PACK_START_NOTIFY_TIME` | `"09:00:00"` | morning time for rules 2 and 3 |
| `CONF_PACK_START_HEADS_UP_DAYS` | `1` | days before the new pack for rule 2; `0` disables |
| `CONF_DRIFT_DETECTION_ENABLED` | `True` | rule 4 |
| `CONF_WATCHDOG_DAYS` | `3` | rule 5; `0` disables |
| `CONF_BLEED_OFFSET_DAYS` | `2` | D2's assumed bleed delay into the pause; advanced |

### 6.10 New storage fields

`NotificationState` in `storage.py` (all backfilled by the existing
`setdefault` loop in `async_load()`, so no schema migration is needed):

```python
skip_pack_for: str | None                    # cycle key the skip applies to
pack_start_notified_for: str | None
pack_start_heads_up_notified_for: str | None
drift_notified_for: str | None
drift_dismissed_for: str | None
period_end_prompt_for: str | None
watchdog_notified_on: str | None             # ISO date
notify_failures: int                         # consecutive send failures, I5
```

Every one is dedup-keyed to a value that **moves forward on its own each cycle**
(`current_pack_start()` for pack-related keys, `last_period_start` for
cycle-related ones) - the pattern `restock_notified_for` already establishes,
and for the reason `pill_math.current_pack_start()`'s docstring spells out. Do
not key any of them to the raw `pack_start_date`.

### 6.11 Scheduler

Add candidates to `_compute_next_check_at()` mirroring the new rules:

- `pack_start_notify_time` on the heads-up day (rule 2) and on day 1 (rule 3),
  when the matching dedup key has not been set
- midnight already covers the day rollover for the watchdog and drift

Keep the existing contract: this function only needs to be approximately right.
A mistimed wake re-runs, finds nothing, and reschedules correctly.

### 6.12 Debug trace

`_async_update_debug_trace()` is the thing that made every past notification bug
diagnosable. Extend `outcome` to name the matched rule number and every active
blocker, e.g.

```
pravidlo 1 (pauza, nové balení 4.9., za 3 dny) | blockery: period_end_unknown | drift: ne
```

The incident's `"dnes je pauza balení, není co připomínat"` was *true* and
still useless, because it did not say which pause, until when, or whether
anything corroborated it. Make the trace answer "is this silence correct?", not
just "is the code quiet?".

---

## 7. Dashboard

Scenario S13 needs a state that does not disappear when a notification is
swiped away. Add to `dashboard_test.yaml` / `dashboard_test_admin.yaml` (and,
untracked, the `alina` copies - never commit those, see the personal-data
convention in the project memory):

- A **conditional card at the top**, visible only when
  `sensor.*_attention > 0`, listing `state_attr('sensor.*_attention', 'items')`
  with the matching one-tap fix button next to each. This is the "what needs
  doing" surface, and it is empty on a good day.
- The **pause state made explicit**: when `contraception_status == paused`,
  show `Pauza, nové balení {next_pack_start} (za {pause_ends_in} dní)` rather
  than an unexplained "paused".
- Conditional visibility for the correction controls, so `date.*_pack_start_date`
  and friends are not permanently in her face - the admin dashboard keeps them
  all visible unconditionally.

---

## 8. Implementation phases

Ship each phase separately with its own `manifest.json` version bump and
`CHANGELOG.md` entry (Keep a Changelog format, English - see the language
convention). Do not batch them; each phase is independently useful and
independently revertable.

### Phase 1 - v0.9.38: see the problem (no behaviour change yet)
1. `pack_state.py` with `evaluate()`, the `Blocker` set from 6.2, and
   `assess_drift()` from 6.3. Pure module, full unit tests.
2. `sensor.*_attention` reading it.
3. Extend `sensor.*_pack_days_remaining` with `next_pack_start` /
   `pause_ends_in` attributes.
4. Richer debug trace (6.12).
5. I5: count consecutive failures from `notifications.async_send_to_device()`
   when `_legacy_notify_service()` returns `None`; raise a
   `persistent_notification` at 2, reset on success.

After phase 1 the incident state would be plainly visible on the dashboard
without a single new notification being sent. Verify against the live instance
before continuing.

### Phase 2 - v0.9.39: the missing notifications
6. Settings from 6.9; Options Flow, `strings.json`, both translation files.
7. Rules 2 and 3 (heads-up + pack start) with their dedup keys.
8. Actions `ACTION_PACK_STARTED_*`, `ACTION_SKIP_PACK_*`, `ACTION_NO_PILLS_*`.
9. Rule 6/7 message enrichment: `missed_yesterday`, `no_pills`.
10. `ACTION_CONFIRM_PILL_LATE_PREFIX` on the escalation (S1).

### Phase 3 - v0.9.40: skip switch and manual correction
11. `switch.*_skip_current_pack` + `skip_pack_for` storage + auto-clear notice.
12. `switch.*_contraception_active`.
13. `button.*_undo_pill_today`, `button.*_bought_pack`,
    `button.*_started_new_pack_today`, `date.*_log_pill_for_date`.
14. `perioder.undo_pill_taken` service + `services.yaml` entries for anything new.
15. Dashboard changes (section 7).

### Phase 4 - v0.10.0: reconciliation
16. Rule 4 (drift notification) + apply/dismiss actions with the re-assessment
    guard from 6.7.
17. Rule 5 (watchdog), including the pause-too-long branch.
18. Rule S9 period-end prompt.
19. Update `ANALYZA-A-ROADMAP.md` with M8 and `README.md` with the new entities.

---

## 9. Tests

`tests/` already covers `cycle_math` and `pill_math` without a running Home
Assistant. `pack_state.py` must reach the same bar - it is pure by design
precisely so this is cheap.

Mandatory cases:

- **The incident, as a regression test.** `pack_start=2026-08-07`,
  `last_period_start=2026-08-23`, `pack_size=21`, `pause_days=7`,
  `today=2026-09-01` must produce a `DriftAssessment` with
  `proposed_pack_start == date(2026, 8, 29)` - the **normalised** value, not the
  raw `2026-08-01`. Alina independently confirmed 29 Aug as the real first pill
  of the current pack, so this test asserts against ground truth, not against the
  formula's own output. This exact case must never silently pass again.
- D1: a `taken` entry on a modelled pause day yields `confidence == "high"`.
- D2 negative: a bleed inside the pause window yields `None`.
- D2 negative: `active=False` yields `None` regardless of the dates.
- `pause_days == 0` (continuous regimen) yields `None` from both D1 and D2.
- Skip switch: `skip_pack_for` set to the current cycle key suppresses;
  advancing `today` past the cycle boundary un-suppresses automatically.
- No blocker other than the three user-initiated ones ever sets
  `suppresses_reminder` - assert this over the whole blocker set, so a future
  edit cannot quietly reintroduce a silent failure mode.
- Watchdog fires during an over-long pause, not only on pill days.
- Every notification in the decision table carries a `tag` and at most three
  actions. Assert it structurally rather than by reading the code - this is the
  v0.9.37 lesson and the module-level note in `notifications.py`.

Frontend is untouched by this plan, so the Playwright harness from the
calendar-card work is not needed.

---

## 10. Immediate manual fix for the live instance

Independent of all of the above, and worth doing before any code ships.

**Resolved 2026-09-01: Alina confirmed she took the first pill of the current
pack on 29 Aug**, which matches the reconstruction exactly (29 Aug is 1 Aug + 28,
i.e. the same pack phase one cycle later).

1. Set `date.alina_contraception_pack_start_date` to **`2026-08-29`** - the
   observed fact, rather than the back-computed `2026-08-01`. Identical maths,
   but it is the date somebody can actually vouch for.
2. The model then reads day 4 of 21 on 1 Sep, `contraception_status` flips from
   `paused` to `pending`, and the 21:00 reminder resumes that evening. Active
   days run 29 Aug - 18 Sep, pause 19 - 25 Sep, next pack 26 Sep.
3. Backfill 29-31 Aug once she confirms she took them - those three days have no
   `pill_log` entry at all (the engine believed it was a pause, so it never even
   wrote `missed`), so the history is currently blank rather than wrong.
4. Re-count the tablets at home and set `number.alina_pills_in_stock`. Any dose
   taken since 29 Aug was never decremented, so the stored 25 is high by however
   many she has actually taken.
5. Optionally set `date.alina_log_period_end` for the August period, so the
   calendar shows the real span.

Sanity check that the corrected model is self-consistent: with pack start
29 Aug, the previous pack ran 1 - 21 Aug and its pause 22 - 28 Aug, putting the
logged bleed of 23 Aug on pause day 2. D2 evaluates that as **no drift**, which
is the right answer and a useful end-to-end check of the whole chain.

Note that the three days already missed (29-31 Aug) will not appear in
`pill_log` at all, since nothing was logged either way. If she did take them,
`perioder.log_pill_taken` for each date backfills the history and the stock
count; if she did not, leaving them empty is the honest record.

---

## 11. Notes for the implementing agent

- **Read the module docstrings before editing.** `__init__.py`, `pill_math.py`,
  `notifications.py` and `storage.py` all carry incident write-ups explaining
  why the current shape is what it is. Several of them describe bugs that were
  reintroduced once already.
- **`__init__.py` must never bind a bare `date` or `time` at module level.**
  The aliases `dt_date` / `dt_time` are load-bearing, not cosmetic - the package
  has `date.py` and `time.py` submodules that clobber those names at platform
  setup. The comment above the import explains it.
- **Use `time_util.local_now()` / `local_today()` everywhere.** Never bare
  `datetime.now()` / `date.today()` - that was the v0.9.16 bug that stopped the
  21:00 reminder firing at all.
- **Every new `notify.mobile_app_*` call carries a `tag` and normally
  `group: NOTIFICATION_GROUP`** - v0.9.37, see `notifications.py`'s module note.
- Every new dedup key is keyed to something that moves each cycle, never to the
  raw `pack_start_date`.
- Every handler that changes state the scheduler depends on ends with
  `await data.async_request_reschedule()`.
- Keep each notification check wrapped in its own `try/except` in
  `_async_run_and_reschedule()`. An exception in the new logic must never kill
  the reschedule chain or take the cycle check down with it.
- Repo-facing text (CHANGELOG, this file, docstrings) is **English**; Czech
  strings that are literal user-facing UI stay Czech and unchanged.
- Personal data: `*alina*` files are gitignored. Public examples use the `test`
  slug. Never move real entity IDs into a tracked file.
