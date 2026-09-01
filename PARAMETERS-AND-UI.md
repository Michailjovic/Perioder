# Perioder - Required Parameters, How to Acquire Them, and Her UI

Companion to `NOTIFICATION-LOGIC-PLAN.md`. That file explains *why*; this one
is the short answer to three questions:

1. Which parameters do the calculations actually need?
2. How do we get each one with the least possible bother, at the right moment?
3. How does she log a dose retroactively?

---

## 1. Parameter inventory

Everything `cycle_math.py`, `pill_math.py` and the notification engine read,
grouped by whether we must ask for it.

### Tier 0 - nothing works without these

| Parameter | Used by | How we get it |
|---|---|---|
| `pack_size` + `pause_days` | every pack calculation | **one setup question**, phrased as the box: "21 tablet + pauza" / "28 tablet" / "24 + 4". Stored as `regimen_type`. Verifiable later (see D1 in the plan). |
| `pack_start_date` | `day_in_pack()`, i.e. everything | **not a date picker.** See 2.1 - ask which tablet she is on. |
| `owner_notify_device` | all notifications | admin, once. Silent failure = invariant I5. |
| `reminder_time` | daily reminder, `pill_status()` | default `21:00`, she can move it (`time.*_reminder_time` already exists). |

### Tier 1 - needed for the cycle, and two of them are derivable

| Parameter | Used by | How we get it |
|---|---|---|
| `last_period_start` | `cycle_day`, `phase`, `fertility`, `next_period_date` | **assumed silently** from the pause while contraception is active; confirmed by her only occasionally, see 2.2. Carries a `confirmed`/`assumed` provenance flag - only confirmed values may feed the drift check. |
| `cycle_length` | same | **derive, never ask.** While `active` and `pause_days > 0`, the withdrawal bleed recurs every `pack_size + pause_days` days by construction, so `cycle_length = pack_size + pause_days`. Fall back to the configured value only when contraception is off. This also removes a whole class of silent inconsistency (`cycle_length = 28` next to a 24/4 regimen). |
| `period_duration` | `phase`, `is_period_active`, calendar | **learn it.** Default 5; once two or more `(last_period_start, last_period_end)` pairs exist, use their rounded mean. Never ask. |
| `last_period_end` | calendar span, feeds `period_duration` | never asked; only if she volunteers it |

### Tier 2 - defaults are fine, never ask

`pms_window_days` (4), `escalation_grace_minutes` (60), `escalation_repeat_minutes`
(30), `escalation_max_count` (3), `restock_days_before` (3),
`low_stock_threshold` (5), `period_heads_up_days` (2),
`notification_intensity` (normal), `shared_calendar_categories`.

`pills_in_stock` sits here too, but note what it is: a hand-maintained number
that drifts on its own (it does not decrement when she takes a pill without
confirming, and does not go up when she buys a pack silently). Treat it as a
hint, never as truth, and never let it gate a reminder.

### Note on `sensor.*_fertility` while on the pill

`fertility()` / `fertile_window()` are pure calendar arithmetic off
`cycle_length`. They do not, and cannot, account for hormonal contraception.
While `active`, that sensor is a calendar artifact rather than a fertility
signal, and the UI should not imply otherwise. Either hide it while `active`,
or label it as an estimate. Product call for Michael - flagging it, not deciding it.

---

## 2. Acquisition: ask when the answer is in front of her

The principle for every question below: **ask at the moment the answer is
physically obvious, and make it one tap.** Never ask at setup for something we
can ask better later, and never ask for a date when we can ask for a count.

### 2.1 `pack_start_date` - ask which tablet, not which date

The incident happened because `pack_start_date` was set to the day the
integration was configured, not the day the pack was opened. Asking "which date
did you start the pack?" invites exactly that error - it is a memory question.

Instead: **`number.*_pill_number_today`** - "Kolikátou tabletu z platíčka dnes
bereš?", range `1..pack_size`. Setting it computes

```
pack_start_date = today - (n - 1)
```

and activates tracking (same call as `async_start_new_pack()`).

This works because the blister is a physical counter she is already holding,
usually numbered or day-marked. It is not a memory question, it is a counting
question, and it is right the first time. Reading the entity back shows the
model's current belief, which makes it self-checking: if it says 25 and the
blister says 3, the mismatch is visible without anyone reasoning about a modulo.

Used at setup, on suspected drift, and any time she wants to correct it.
`date.*_pack_start_date` stays as the admin/backdating route.

Each cycle after that, the pack start re-anchors itself from the day-1
notification ("Začala jsem"), so this control should rarely be needed twice.

### 2.2 One continuous conversation, never two open questions

Revised 2026-08-31 (third pass, Michael's flow - this is the one to implement).

Today the notification stream **stops**: reminders on pack days 1-21, then seven
days of nothing, then day 1 again. That gap is where the August incident lived,
and it is also the only place we need answers we cannot derive. The fix is not
to push more into the gap - it is to **close it**. The last pill hands off to the
period question, which hands off to the restart question, which hands back to
the ordinary daily reminders. At no point does the system stop accounting for
itself, and at no point is more than one thing being asked.

> **At most one open question at a time.** If an earlier question is still
> unanswered when the next one becomes due, the earlier one is closed (its value
> recorded as `assumed`) and the newer one takes the slot. Never stack.

#### The state machine

| State | When | Message | Actions |
|---|---|---|---|
| `PILL_DAYS` | day `< pack_size`, at `reminder_time` | `Čas na prášek` | [Vzal(a) jsem] [Odložit] |
| `LAST_PILL` | day `== pack_size`, at `reminder_time` | `Čas na prášek. Poslední z platíčka.` | [Vzal(a) jsem] [Odložit] |
| `ASK_PERIOD` | first pause day, at `pack_start_notify_time`, repeated daily until answered | `Začala perioda?` | [Začala dnes] [Ještě ne] |
| `WAIT_RESTART` | day `>= pack_size + pause_days`, at `reminder_time`, repeated daily until answered | `Začínáš nové platíčko?` | [Začala jsem] [Ještě mám periodu] [Nemám balení] |

- `[Ještě ne]` / `[Ještě mám periodu]` -> re-ask tomorrow, same tag, no escalation.
- `[Nemám balení]` -> `pills_in_stock = 0`, notify `contraception_restock`
  supporters, re-ask tomorrow.
- `[Začala jsem]` -> `async_start_new_pack(today)` and straight back to
  `PILL_DAYS`. **The restart question is day 1's pill reminder** - same time,
  same habit, no extra interruption.

`ASK_PERIOD` sits in the morning because by morning she knows; `WAIT_RESTART`
sits at `reminder_time` because starting a pack *is* taking a pill.

#### Why this is the real fix, not just a nicer UI

`[Začala jsem]` writes `pack_start_date = today` **every single cycle**, from a
confirmed act rather than from a modulo running off a date entered once, months
ago. That is what makes the August bug structurally unrepeatable rather than
merely detectable: the model cannot drift six days from reality when reality
re-anchors it every 28 days.

And it hands the drift check confirmed period data every cycle for free, which
was the thing the previous draft had to spend a scheduled question on. Both
problems dissolve into the flow. `period_confirm_every_cycles` and the staleness
notification from the previous draft are **dropped** - no longer needed.

#### Provenance still matters

Keep the flag from the previous draft:

```python
last_period_start_source: str            # "confirmed" | "assumed"
last_confirmed_period_start: str | None  # never overwritten by an assumption
```

An unanswered `ASK_PERIOD` closes as `assumed` (at `pause_start +
bleed_offset_days`) so the calendar and cycle sensors keep working. **Only
`confirmed` values feed drift signal D2** - a prediction must never be allowed
to validate the model it came from. In the normal flow she answers, so D2 has
real data; when she does not, the display degrades gracefully and the check
simply abstains rather than confirming itself.

#### When the pause runs long

`[Ještě mám periodu]` for several days extends the pill-free interval, which is
a real deviation and the system should not pretend otherwise. It also must not
give medical advice (boundary 2 in the plan). The wording that respects both is
a fact plus a pointer, and nothing else - once, after the pause exceeds
`pause_days + 2`:

> `Pauza je delší než obvyklých {pause_days} dní. Co v takovém případě dělat, je v příbalovém letáku.`

No count of days of lost protection, no "you should", no recommendation. Also
raise it as an item in `sensor.*_attention` so Michael can see it without her
being nagged further.

#### Period end

Not asked. If `ASK_PERIOD` was answered, `period_duration` learns from any end
she volunteers via the card; otherwise it keeps its default. Nothing depends on
it beyond the calendar's block width.

#### Resulting interaction budget per cycle

- 21 daily taps she is free to skip
- **one morning question** the day after the last pill
- **one evening question** when the pause is due to end, which is also day 1's
  reminder
- `[Nemám balení]` only if she says so

Nothing else. No standing notification, no staleness check, no period-end
question, no separate stock heads-up.

### 2.3 Optional, later: learn the reminder time

`pill_math.delay_minutes()` is already recorded per confirmed dose. If the
median delay over ~3 weeks is consistently more than 60 minutes, offer once:
`Vypadá to, že si ho bereš spíš ve 22:30. Posunout připomínku?` [Posunout]
[Nechat]. Nice-to-have, phase 4+, and strictly opt-in - never move
`reminder_time` on its own.

---

## 3. Her UI: one card

Everything above is designed so her dashboard can be **one card with one big
button and a status line**, plus a section that is empty on a good day.

```
┌─────────────────────────────────────┐
│  Prášek                             │
│                                     │
│      [  VZALA JSEM  ]               │   <- state-dependent primary action
│                                     │
│  Platíčko, 3. tableta z 21          │   <- status line, always says something
│                                     │
├─ Něco chybí (2) ────────────────────┤   <- conditional, hidden when empty
│  • Nepotvrzeno 29.-31. 8.  [Doplnit]│
│  • Nezapsaný konec periody [Skončila]│
└─────────────────────────────────────┘
```

- **Primary button** changes with `pack_state.phase`: `VZALA JSEM` on a pill
  day, `ZAČALA JSEM NOVÉ PLATÍČKO` on pack day 1, and on a pause day it is
  replaced by the status line alone.
- **Status line is never empty and never just "paused".** During the pause it
  reads `Pauza, nové platíčko 4. 9. (za 3 dny)`. The incident's silence was
  correct behaviour that looked identical to a bug; a state line that always
  says what is happening and what comes next is what makes that distinguishable
  at a glance.
- **"Něco chybí"** is driven by `sensor.*_attention` (state = number of open
  items, attributes = the list). Each item carries its own one-tap fix. Empty on
  a normal day, which is the point - it is the only thing she ever has to react
  to on the dashboard.

Correction controls (`number.*_pill_number_today`, `date.*_pack_start_date`,
`switch.*_skip_current_pack`, the retroactive picker) do **not** live on this
card. They appear inside "Něco chybí" when relevant, and unconditionally on
Michael's admin dashboard. Implement with conditional cards; do not build a
second dashboard for her.

---

## 4. Retroactive dose logging

The "phone battery died" case, and the far more common "took it, dismissed the
notification without tapping".

### 4.1 What counts as needing catch-up

A pill day in the last `pack_size + pause_days` days whose `pill_log` status is
**not `taken`** - both a `missed` entry and no entry at all. Note that `missed`
is the usual case, not the exception: the engine writes `missed` at the first
escalation, so a day she simply did not confirm is already recorded as missed by
~22:00. Gap-only detection would find nothing.

### 4.2 Three routes, in order of how often they will actually be used

**a) On the escalation notification.** Add a third action,
`Vzala jsem, jen nepotvrdila` -> `async_log_pill_taken(today)`. Covers the
same-day case, which is most of them. Watch the three-action Companion limit:
the escalation becomes [Vzal(a) jsem] [Vzala jsem, jen nepotvrdila] [Odložit].

**b) Catch-up prompt.** When two or more unconfirmed pill days accumulate and
the most recent is yesterday or earlier, send once (dedup on the newest
unconfirmed date):

```
Chybí potvrzení za 29., 30. a 31. 8. Vzala jsi je?
[Ano, všechny]  [Ne, žádný]
```

- `Ano, všechny` -> `async_log_pill_taken()` per date
- `Ne, žádný` -> `async_log_pill_missed()` per date
- neither -> the item stays in `sensor.*_attention` until resolved

Set `data.clickAction` to her dashboard path so tapping the notification body
(rather than a button) opens the card, where individual days can be resolved
one by one. That is the "some yes, some no" case, which does not fit in two
buttons.

**c) `date.*_log_pill_for_date`.** Pick any day, it logs that day as taken.
The manual fallback and the admin route. Reading it back shows the last date
logged this way.

### 4.3 Storage semantics

`storage.async_log_pill_taken()` already does the right thing and needs no
change for this: it overwrites a `missed` entry with `taken`, and decrements
`pills_in_stock` only on the first `taken` for a given date, so re-confirming is
idempotent. Verify both with a test rather than assuming.

Guards on any retroactive write:

- reject future dates
- reject dates more than `pack_size + pause_days` days back (a stale
  notification tapped weeks later must not rewrite history)
- **do not reject a date the model calls a pause day.** It is tempting, but a
  confirmed dose on a modelled pause day is drift signal D1 - the single
  strongest evidence that `pack_start_date` is wrong. Rejecting it throws away
  the best data the system will ever get about its own error. Accept it and let
  the drift assessment read it.

### 4.4 Undo

`button.*_undo_pill_today` and `perioder.undo_pill_taken(date)`: delete the
`pill_log` entry and give the stock decrement back. Needed because
"confirmed by mistake" currently has no route back at all, and because boundary
4 in the plan requires every state to be reversible.

---

## 5. Repairing historical data (admin tooling)

August 2026 is a mess: she was learning the controls, and the integration had
real bugs at the same time (the v0.9.16 timezone bug, the v0.9.37 tag pile-up,
and the six-day `pack_start_date` error). The `pill_log` from that period cannot
be trusted, and nothing currently exists to straighten it out. This is **admin
tooling for Michael**, not part of her UI - he works with YAML and services
directly, so services callable from Developer Tools > Actions are the right
shape, not a bespoke editor.

### 5.1 `perioder.set_pill_log_range`

```yaml
action: perioder.set_pill_log_range
data:
  config_entry_id: <entry_id>
  start_date: "2026-08-01"
  end_date: "2026-08-21"
  status: taken          # taken | missed | cleared
  adjust_stock: false    # default false - see below
```

- `cleared` removes the entries entirely, which is the honest record for days
  nobody actually knows about. Prefer it over guessing `missed`.
- **`adjust_stock` defaults to `false` for bulk edits.** Decrementing 21 tablets
  because of one historical correction is almost never what is meant. Straighten
  the log first, then set `number.*_pills_in_stock` once to the real count on the
  shelf. Trying to make bulk edits arithmetically consistent is how a second mess
  gets created on top of the first.
- Guard: refuse a range longer than ~120 days, and refuse future dates.
- Writes `logged_at: null` for backfilled entries - they are reconstructions, not
  observations, and `pill_math.delay_minutes()` must not invent a delay for them.
  Verify that a `null` `logged_at` is handled everywhere it is read
  (`sensor.contraception_status`'s attributes and `calendar.py` both read it).

### 5.2 `perioder.export_pill_log`

Same shape as the existing `perioder.export_symptom_log` - CSV of
`date, status, logged_at, modelled_day_in_pack, modelled_is_pill_day`. The last
two columns are computed at export time from the *current* `pack_start_date`,
which makes a wrong pack model visible as a column mismatch rather than
something to be reasoned out by hand. This is the "look at what is actually in
there" step before any repair.

### 5.3 `perioder.undo_pill_taken(date)`

Single-day removal with the stock decrement given back. Also backs
`button.*_undo_pill_today` for her (section 4.4).

### 5.4 Order of operations for the August cleanup

1. `export_pill_log` and look at it.
2. Confirm with Alina the real `pack_start_date` for the current pack
   (expected `2026-08-01`) and set it - either via
   `number.*_pill_number_today` or `date.*_pack_start_date`.
3. `set_pill_log_range` with `status: cleared` over the range that is pure noise.
4. `set_pill_log_range` with `status: taken` over any range she is confident about.
5. Set `number.*_pills_in_stock` once, to the real count.
6. Re-export and check the modelled columns line up.

### 5.5 Historical noise must not poison the safety net

Drift signal D1 looks for a confirmed dose on a modelled pause day. A messy
August plus a corrected `pack_start_date` would generate a lot of those
retroactively. **D1's scan window is already bounded to the current
`pack_size + pause_days` days** (plan, 6.3) - keep it that way, and it never sees
the historical data at all. Do not "improve" D1 by widening its window to the
whole log.

Note also that `pill_log` entries are facts about calendar dates, not about
positions in a pack. Correcting `pack_start_date` afterwards re-interprets them
without moving them, which is what we want - repair the log and the pack start in
either order.

---

## 6. What this changes in the phase plan

Fold into `NOTIFICATION-LOGIC-PLAN.md` section 8:

- **Phase 1** additionally: derive `cycle_length` while `active`; add
  `next_pack_start` / `pause_ends_in` so the status line can never be empty.
- **Phase 2** is now the whole of section 2.2 - the `ASK_PERIOD` /
  `WAIT_RESTART` state machine and the `confirmed`/`assumed` provenance flag.
  This supersedes rules 2 and 3 of the decision table in
  `NOTIFICATION-LOGIC-PLAN.md` 6.6; implement section 2.2 here, not those.
  It is the highest-value phase in the plan: it re-anchors `pack_start_date`
  every cycle, which prevents the incident rather than detecting it.
- **Phase 3** additionally: `number.*_pill_number_today`,
  `date.*_log_pill_for_date`, `button.*_undo_pill_today`, the catch-up prompt,
  and the single-card dashboard. **Plus all of section 5** - the historical
  repair services are needed before the August data can be trusted, and every
  later phase reasons about that data.
- **Phase 4** unchanged (drift, watchdog), plus learned `period_duration` and
  the optional reminder-time suggestion.
