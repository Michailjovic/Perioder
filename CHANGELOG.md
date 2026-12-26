# Changelog

All notable changes to this project are documented here.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/); see `ANALYZA-A-ROADMAP.md`
section 8 for what the pre-1.0.0 range means for this project specifically.

## [0.12.0] - 2026-12-26

The calendar stops presenting guesses as facts, removing the integration removes
its data, and releases go out through GitHub Actions. Also a full review of
`perioder-calendar-card`.

**Upgrading:** the calendars show one logged period and one pack start at first -
that is all older versions kept. The history fills up from here on.

### Security

- **Removing a cycle owner deletes their stored data.** The file in `.storage`
  (periods, pill log, symptoms) used to stay on disk and in every backup, although
  nothing could read it any more: a new entry always gets a new id. Files left by
  entries removed *before* this version are not touched - look for
  `.storage/perioder_*` and delete those that belong to no current entry.

### Added

- **Logged periods and pack starts are remembered.** Only the most recent one was
  kept, so last month's real period turned back into arithmetic as soon as the
  next one was logged. Logging a start within 14 days of an existing one corrects
  it instead of adding another.
- **Estimates look like estimates.** Projected periods, the fertile window, PMS
  and pauses before the first logged pack carry "(odhad)" in the event summary, and
  the card draws them hatched. A planned pause is not marked.
- **Past pill days without a record are shown** as "💊 Nepotvrzeno" in the pill and
  detailed calendars, with their own badge on the card - before, such a day looked
  like a pause day. It means a missing record, not a missed dose. Skipped packs,
  packs without a single entry, today, and days after an unanswered "have you
  started a new pack?" are left out.
- `perioder.remove_period_record` deletes a period start logged by mistake.
- The card explains its signs below the grid, only while they are on screen.
- **Release workflow** (`.github/workflows/release.yml`, `tools/release.py`):
  Actions > Release > Run workflow checks the version, runs hassfest, the HACS check,
  ruff and the tests, then creates the tag and the release with this file's section
  as its text.

### Changed

- Calendar event summaries: "Plodné dny", "PMS" and projected "Perioda" now end with
  "(odhad)". **Adjust automations that compare these texts exactly.**
- A past pause ends where the next pack was really started, not after a fixed number
  of days.

### Fixed - calendars

- PMS days at the end of the shown range were missing when the period itself started
  after it.

### Fixed - integration

- `sensor.*_notification_debug` turned "unknown" on the busiest runs, because Home
  Assistant refuses states over 255 characters. It is shortened now, with the full
  text in the `outcome` attribute.
- **Removing the last Perioder entry removes the card's Lovelace resource.** It
  used to stay behind and return 404 on every dashboard load after a restart.

### Fixed - what the card claims

The card defects below were reproduced on the 0.11.0 file in headless Chromium
first and re-checked after the fix, except the time zone one, which comes from
reading the code.

- **A missed pill no longer looks like a taken one.** The day badge only asked
  whether the pill calendar had *any* entry that day, so "💊 Vynecháno" drew the
  same icon as "💊 Vzato". A missed dose is now a crossed-out pill in the error
  color, in the grid and in the day detail.
- **The calendar updates by itself.** Events were fetched on load and on month
  change, never again: a pill confirmed from the notification or from the tile
  above the card did not appear until a page reload. The card now re-fetches
  when a listed calendar changes state, every 5 minutes, and when the page
  becomes visible again. A correction that leaves the calendar's current event
  alone (backfilling a past day) changes no state, so it can take those 5 minutes.
- **A failed fetch no longer looks like an empty month.** Errors were swallowed
  into "no events". The card now names the calendars it could not load, offers a
  retry and keeps the last known data; an entity that does not exist is reported
  as such.
- **"Today" moves at midnight** on a dashboard that stays open, and the card
  follows into the next month if it was showing the current one.
- **Timed events are drawn.** An appointment from a non-Perioder calendar was
  reduced to a range covering zero days.
- One spare day is fetched on each side of the grid, so a browser in a different
  time zone than Home Assistant no longer loses events on the last visible day.

### Fixed - colors and configuration

- Default colors follow the category (period red, fertile blue, PMS orange,
  pause purple), as CALENDAR-CARD-ADR.md specifies. They followed list position,
  so the pause turned orange without PMS on the card, and the editor
  "recommended" a color based on alphabetical order. Explicit `color:` values are
  unaffected.
- The day detail uses the same color as the bar when no `color:` is set.
- `color:` accepts short hex, CSS names and Home Assistant color names; anything
  but `#rrggbb` used to lose its background.
- `entities:` accepts plain entity ID strings.
- The card picker starts from one owner's period, fertile, pause and pill
  calendars instead of the first four calendars in the system.

### Fixed - editor and interaction

- **The editor no longer rebuilds itself on every `hass` push** - the v0.9.36
  bug, fixed only in the card back then. It wiped half-typed text and closed the
  color picker.
- Quotes in the card title no longer break the editor's title field.
- Marking a calendar as "tabletka" removes it from the bars, and only one can be
  marked. Unchecking the last calendar shows a hint instead of an error.
- Grid lines, the selection frame and the hover background no longer paint over
  the bars and their labels.
- The day detail uses the correct Czech case ("14. prosince", not "14. prosinec").
- The month label changes immediately on click, not after the data arrives.
- Legend chips and month arrows keep keyboard focus.
- Loading the module twice no longer throws.

## [0.11.0] - 2026-09-03

First milestone from `EXTENSIONS-ANALYSIS.md` (M11 - "integrity and privacy
fixes"). Two of these are defects rather than enhancements: the CSV export was
publishing health data to an unauthenticated URL, and the fertility sensor was
making a false statement about the quantity it is named after. Neither was
introduced by M8; both predate it by many versions.

### Security

- **The symptom and pill-log exports no longer write to `www/`, which Home
  Assistant serves publicly with no authentication.** `perioder.export_symptom_log`
  and `perioder.export_pill_log` wrote a CSV into `config/www/`, which HA serves
  at `/local/<filename>` to anyone who asks - no token, no login. That is the
  documented purpose of that folder; it exists for public assets like dashboard
  images. The filename was deterministic (`perioder_<slugified name>_symptoms.csv`),
  so on any instance reachable from outside - Nabu Casa, a reverse proxy, a
  forwarded port - a complete symptom history or contraception log could be
  fetched by anyone who guessed the cycle owner's name, and the persistent
  notification printed the path as though it were private. This directly
  contradicted the project's own stated principles (`ANALYZA-A-ROADMAP.md`
  sections 1 and 6).

  Both services now return the data as a **service response** instead
  (`SupportsResponse.ONLY`), so it travels over the authenticated WebSocket
  connection and **nothing is written to disk**: no URL to leak, no stale files
  accumulating in `www/`, no new HTTP surface. The response has a `csv` field
  (flat text, ready to paste into a file for a gynaecologist) and a `rows` field
  (structured, for templates), plus `count`.

  **Breaking:** call these with "Return response data" ticked in Developer
  Tools > Actions, or with `response_variable` in a script - calling them
  without capturing the response now fails loudly rather than silently doing
  nothing. The `filename` parameter is gone; it no longer means anything.
  **Existing CSVs already written into `config/www/` are not deleted by this
  upgrade - delete them by hand if the instance is reachable from outside.**

### Fixed

- **`sensor.*_fertility` no longer reports a fertile window while
  contraception is suppressing ovulation.** The sensor called
  `cycle_math.fertility()` unconditionally - and because
  `settings.effective_cycle_length()` deliberately derives the cycle length
  from the *pack rhythm* whenever contraception is active (28 for 21/7), the
  "fertile window" it published was days 10-17 of the **pack schedule**: a
  number with no referent at all, presented as fertility, for someone whose
  ovulation is suppressed. On a 21/7 regimen that was **eight days of every
  cycle** labelled `fertile`. Not a conservative error - a false statement
  about the thing the sensor is named after, and one a user could act on.

  New state `suppressed`, decided by the pure, unit-tested
  `pill_math.is_ovulation_suppressed()`: contraception active, a pack started,
  and no dose recorded `missed` in the last full pack cycle (a rolling
  `pack_size + pause_days` window). Only an explicit `missed` counts - a
  merely unconfirmed day is not evidence of a skipped dose, or the sensor
  would flip every afternoon. The pause week stays `suppressed`, since a
  withdrawal bleed is not ovulation. The moment a dose is missed, or
  contraception is switched off, the calendar estimate returns.

  The same rule now also governs the **fertile calendar blocks** (all three
  calendar entities) and the **"Začíná plodné okno" supporter notification**,
  so the sensor, the calendar and the push can never disagree. Two things
  deliberately keep the raw estimate: the `extra_state_attributes`
  `calendar_estimate` field, so the old value stays inspectable; and the
  missed-dose warning ("Dnes je navíc plodné okno - zvaž zálohovou ochranu"),
  which fires precisely when the suppression claim stops holding.

  This is not a contraceptive-efficacy judgement and must not be read as one -
  it decides whether a calendar estimate is worth publishing, nothing more.

### Added

- **Diagnostics platform.** Settings > Devices & Services > Perioder > the
  device > "Download diagnostics" now produces one JSON file with the stored
  inputs next to what the engine currently concludes from them: effective vs.
  configured cycle length and period duration, the full contraception block and
  pill log, every notification dedup key, and live `pack_state.evaluate()`
  output including blockers and the drift assessment. This integration has
  needed forensic reconstruction twice (2026-08-08 and 2026-08-31) and both
  times it meant piecing state together by hand in Developer Tools; the August
  incident especially, where the code was right and the stored input was wrong.

  Names and notification targets are redacted, and the symptom log is
  **summarised rather than dumped** (counts per symptom plus a date range) -
  individual symptom entries are the most sensitive thing stored here and the
  least useful for debugging. The payload leads with a `_privacy` note saying
  so, since diagnostics files get pasted into public issues.

- **Ruff runs in CI** (`.github/workflows/test.yaml`, configured in
  `ruff.toml`). v0.10.3 was a `NameError` that reached a tagged release, and
  its changelog answered that with "added pyflakes as a mandatory pre-release
  check going forward" - but a check that depends on remembering to run it has
  exactly the same failure mode as the bug. F821 now fails the build. The rule
  selection is about correctness, not style: no line-length or formatting
  rules, nothing that turns a release into a reformatting diff. It earned its
  place immediately by catching an undefined name in this very release's own
  new code.

- `EXTENSIONS-ANALYSIS.md` - forward analysis of where the project goes after
  M10, grouped into M11-M13. This release is M11.

### Changed

- **Corrected the supporter permission claims in `README.md` and
  `ANALYZA-A-ROADMAP.md`.** Both said supporters "see only what they've been
  granted permission to see - never more", which reads as access control. Only
  half of it is true: the per-pair *notification* subscription is genuinely
  enforced in `notifications.py`, but Perioder's entities are ordinary Home
  Assistant entities and HA has no per-entity permission model for non-admin
  users, so any logged-in user who can reach a dashboard or the entity search
  can read them. The `dashboard_*.yaml` split is a convention, not a boundary.
  No code change - the documentation was the thing that was wrong, and for a
  health tool that is the more important fix.

- Three mechanical lint fixes surfaced by the new ruff config: a redundant
  if/else in `pack_state.assess_drift()` (a no-op wrapper around a single
  assignment), two `startswith` calls merged into one tuple call in the action
  dispatcher, and a `dict()` call in the tests. Import blocks sorted.

- 76 unit tests, up from 65: 9 for `is_ovulation_suppressed()` (including the
  rolling-window boundary and "unconfirmed is not missed") and 2 pinning that
  the new `ovulation_suppressed=` keyword leaves every existing
  `cycle_math.fertility()` call site unchanged.

## [0.10.3] - 2026-09-01

### Fixed

- **`NameError: name 'effective_period_duration' is not defined`, crashing the
  contraception check and schedule computation on every run.** M8 phase D
  added `effective_period_duration()` calls to `__init__.py` (the engine's own
  `pack_state.evaluate()` call sites) but the corresponding
  `from .settings import ...` line was only updated in `sensor.py`,
  `calendar.py` and `binary_sensor.py` - never in `__init__.py` itself, where
  it matters most. `ast.parse()` and the pytest suite both passed throughout
  M8 because neither checks name resolution across a real Home Assistant
  import; this is exactly the review gap called out at the time. Added
  `pyflakes` as a mandatory pre-release check going forward so this class of
  bug (a used-but-not-imported name) cannot reach a release again.

## [0.10.2] - 2026-09-01

Every defect found by the v0.10.1 review (`REVIEW-0.10.1.md`). All of these
were introduced by M8; none predate it. Verified by re-running the day-by-day
cycle simulation against the fixed code - see that document's closing section
for the method.

### Fixed - notifications Alina actually receives

- **The watchdog no longer fires on day 1 of every new pack, and can no longer
  swallow the daily reminder.** `assess_watchdog()` counted the seven
  legitimately empty pause days as silence, so seconds after confirming a new
  pack she got "🐕 Už 8 dní se nepotvrdil žádný prášek" - and because the
  engine's watchdog branch `return`s, she got it *instead of* the reminder to
  take the first tablet. The one day of the cycle the reminder matters most.
  Silence is now counted over modelled pill days only; pause days are skipped,
  not counted. The over-long-pause branch stays, unchanged in intent.
- **"Začala jsem" now logs the dose.** Confirming a pack start means tablet one
  was taken; the handler only moved `pack_start_date`, so she was still
  reminded that evening, escalated at, and told "Včera zůstal nevzatý prášek"
  the next morning.
- **Drift, watchdog, catch-up, long-pause and skip-ended no longer arrive at
  midnight.** None had a time condition or a scheduler candidate, so the only
  scheduled moment their condition could be observed was
  `_next_local_midnight()` - at `critical` intensity, which bypasses silent
  mode. All are now gated on `pack_start_notify_time`, and
  `_compute_next_check_at()` gained one unconditional daily morning candidate.
  Gating them in the morning is also what stops them competing with the 21:00
  reminder: by evening each one's dedup key is already set for the day.
- **The stock check is no longer a day early.** `day_before_restart` used
  `pack_cycle_length - 1`, but `day_in_pack()` is 1-based, so "Zítra začíná
  nové platíčko" arrived two days before it was true and disagreed with
  `pack_state`'s own `low_pills_for_pack` blocker. Fixed in the engine and in
  the scheduler's mirror of it.
- **"Nové balení začíná, vynechání skončilo." no longer repeats forever, and
  now carries a tag.** `skip_pack_for` is never nulled (the switch self-clears
  by comparing keys), so `!= current_cycle_start` was true for every future
  cycle - the notice fired on day 1 of every pack, indefinitely, and was the
  one send in the package with no `tag` at all, so it stacked in the shade.
  It now fires only for the cycle the skip actually applied to.
- **The catch-up prompt no longer repeats daily.** Its dedup key was the newest
  unconfirmed date, which moves every day a run grows, so it was re-sent on top
  of the reminder and up to three escalations. It now keys on the earliest
  unconfirmed day, which is stable for the whole run.
- **The long-pause message is actually sent.** `long_pause_notified_for` was
  declared and defaulted but read and written by nobody, so the text existed
  only as an attention blocker. Now a real push, once per cycle, still just a
  fact plus a pointer to the leaflet.
- **A fresh install no longer announces "Doma zbývá jen 0 tablet(y)".**
  `pills_in_stock` defaults to 0, so the very first engine run pushed a
  low-stock warning to the owner and every supporter before anyone could enter
  a count.

### Fixed - the safety net

- **Drift signal D2 works again.** The provenance flag from
  `PARAMETERS-AND-UI.md` 2.2 was implemented in storage but `pack_state` had no
  provenance parameter and nothing ever read `last_confirmed_period_start`. An
  unanswered ASK_PERIOD writes an assumed period start at
  `pause_start + bleed_offset_days`, which is by construction inside D2's own
  tolerance window - so D2 could never disagree with the model it was derived
  from, and the one detector that would have caught the 2026-08-31 incident was
  permanently dead. It now reads confirmed observations only.
- **The silent assumed write no longer destroys user data.**
  `async_set_last_period_start()` cleared `last_period_end` and `pms_override`
  unconditionally, including for the assumption the user never sees - so a
  hand-logged period end and a hand-set PMS override vanished once a cycle with
  no signal. Only a confirmed new cycle clears them.
- **A stale "Začala jsem" tap can no longer shift the whole schedule.** The
  action writes `pack_start_date = today`, so a notification tapped three days
  late moved everything by three days - re-creating the exact class of error M8
  exists to prevent. It is now accepted only while `awaiting_restart` is set,
  which also makes a double tap idempotent. (`ACTION_PACK_STARTED_YESTERDAY`
  from spec 6.7 stays unimplemented on purpose: WAIT_RESTART already carries
  three actions, and the Companion app drops the fourth.)
- **The long-pause threshold was off by `pause_days`.**
  `awaiting_restart_since` latches on the last day of the normal pause, so
  `pause_days` pill-free days have already elapsed by then; comparing it
  against `pause_days + 2` double-counted the pause and only tripped after a
  17-day pill-free interval instead of the intended 9. Both the blocker and
  `assess_watchdog()`'s second branch now go through one
  `LONG_PAUSE_GRACE_DAYS` constant so they cannot drift apart again.
- **`period_end_unknown` no longer fires while the period is still running**,
  and a `last_period_end` from an earlier cycle no longer counts as this
  cycle's answer.
- **Active with no `pack_start_date` now produces a suppressing blocker**
  (`no_pack_started`). It reported "0 items" and `reminder_suppressed = False`
  for a configuration that cannot work.

### Fixed - scheduler and state

- **Scheduled-timer leak.** `_schedule["cancel"]` was overwritten without ever
  being called, so every manual `async_request_reschedule()` - every
  notification action, entity write and service call - added a permanently live
  parallel scheduler chain, and unload cancelled only the last. After an entry
  reload (`OptionsFlowWithReload` does one on every settings save) the orphans
  kept running the old closure against the old `PerioderData`, which holds the
  same `Store` key: two instances writing one file, lost writes, and
  notifications sent from pre-reload settings. **This one was missed by the
  written review and caught on the second pass.**
- **Five services now reschedule after writing**: `log_period_start`,
  `log_period_end`, `log_pill_taken`, `start_new_pack`,
  `set_contraception_active` - all write state the scheduler builds candidates
  from, and their entity equivalents already did this. So does the "Odložit"
  action, the only handler that skipped it, where a snooze shorter than the
  pending wake was a silent no-op.

### Changed

- `pack_state.evaluate()` is memoised on `(storage version, day, entry
  identity)`. `AttentionSensor` calls it in both `native_value` and
  `extra_state_attributes`, `PackDaysRemainingSensor` calls it again, and
  `async_save()` re-renders every listener - so a single engine run that wrote
  three times triggered about a dozen full evaluations, each walking up to 28
  days twice for D1/D3 plus up to 60 iterations in `assess_watchdog()`.
  `PerioderData.version` (bumped on every save) makes invalidation exact.
  `get_settings()` is deliberately left uncached: `time.py` and `select.py`
  write straight to `entry.options` without a reload, so there is no reliable
  invalidation signal and a stale settings dict would be a correctness bug.

### Tests

- Watchdog: day 1 of a new pack must not fire; genuinely unconfirmed pill days
  still must, even with a pause between them and today.
- D2 must ignore an assumed period start and still fire on a confirmed one.
- The `pill_log={}` fixture in the watchdog tests was replaced with a realistic
  one - an empty log also means every pill day before the pause was
  unconfirmed, which is a real thing to fire about, so the fixture was hiding
  the day-1 bug rather than exercising the case its docstring described.

## [0.10.1] - 2026-09-01

### Fixed

- **`pack_state.assess_drift()` D1 now uses the most recent *contiguous run*
  of doses confirmed on modelled pause days, not the earliest such day
  anywhere in the scan window.** The spec (`NOTIFICATION-LOGIC-PLAN.md`
  6.3) always said "the earliest day in the most recent contiguous run";
  the contiguity half was lost in implementation, and the forward
  "keep the earliest hit" scan let a single stray confirmation decide the
  entire proposal.

  Found live 2026-09-01 on real data: with the (wrong) `pack_start_date` of
  2026-08-07, doses confirmed on 29/30/31 Aug correctly imply a 29 Aug pack
  start - but one isolated entry on 6 Aug, a day that model happens to call
  day 28 (the last day of the *previous* modelled pause), won the scan and
  D1 proposed **2026-08-06**, more than three weeks off.

  This is not an edge case. An isolated hit near the far edge of the window
  is the normal state right after any pack-start correction and after any
  historical backfill via `perioder.set_pill_log_range` - which is exactly
  when drift detection is supposed to be trustworthy. D1 now walks
  backwards from today, takes the first hit, and extends backwards through
  the contiguous run. Regression tests added in `tests/test_pack_state.py`.

- **The restock and low-stock notifications are now taken back down when the
  condition behind them goes away.** They were the only two notification
  kinds with no proactive clear at all: `async_clear_owner_notification()`
  was wired up for the pill reminder, the conversation prompts and the
  drift notice, but never for `TAG_RESTOCK` / `TAG_LOW_STOCK`. A tag makes
  the next push of the same kind *replace* the previous one - it never
  makes a stale one disappear on its own.

  Hit live 2026-09-01: a wrong pack model pinned `pack_days_remaining` at 0,
  so "Antikoncepční balení brzy dojde" fired and was still sitting in the
  shade long after the model had been corrected, reading as a live warning.
  Exactly the confusion the v0.9.37 tag work was meant to end, just never
  applied to these two kinds. Restock clears once the pack is no longer
  running out; low stock clears once the count is back above
  `low_stock_threshold`.

  Includes the same **self-heal for notifications sent before this version**
  that v0.9.37 used - a fix that only helps future notifications leaves the
  actual stale ones on the phone forever. Pre-0.10.1 pushes have no "is it
  showing" flag, so the existing dedup state (`restock_notified_for` /
  `low_stock_notified`) is taken as evidence one went out, and it is
  cleared once on the first run after upgrading.

### Added

- `notifications.async_clear_supporter_notifications()` - the counterpart to
  `async_clear_owner_notification()` for notification kinds that only ever
  reach supporters.
- `NotificationState.restock_notification_active` /
  `low_stock_notification_active` - "is a push of this kind currently
  showing", deliberately separate from the existing dedup flags.
  `async_set_pills_in_stock()` re-arms `low_stock_notified` the moment an
  admin confirms a new count, while the old push is still on the phone, so
  one flag cannot answer both "may I send again?" and "is there something
  to clear?". Both are backfilled by `async_load()`'s existing `setdefault`
  pass - no migration.

## [0.10.0] - 2026-09-01

### Added

- M8 phase D (see `IMPLEMENTATION-BRIEF.md` section "Increment D", and
  `NOTIFICATION-LOGIC-PLAN.md` sections 6.4/6.6) - the safety net itself,
  closing out the 2026-08-31 pack-drift incident's design work.
  - **Drift notification.** Once `pack_state.assess_drift()` proposes a
    corrected `pack_start_date` (D1/D2), the owner is told directly:
    "Rozvrh nesedí: {evidence}. Navrhuji posunout začátek balení na
    {date}." with `[Posunout]` / `[Je to správně]`. Applying re-runs
    `assess_drift()` fresh first - the notification may be days old by the
    time it's tapped - and does nothing (rather than shifting to a stale
    date) if the re-assessment no longer agrees. "Je to správně" records
    `drift_dismissed_for` for that cycle so the same signal doesn't nag
    again until a genuinely new one appears. A D3 (low-confidence, no
    proposed date) signal stays on `sensor.*_attention` only - there's
    nothing actionable to offer without a date.
  - **Watchdog.** `pack_state.assess_watchdog()` (new pure function, unit
    tested) fires when NO `pill_log` entry of any status exists for
    `watchdog_days` consecutive days (not just "missed", which the
    escalation already writes - this is a much larger failure than one
    unconfirmed dose) AND either at least one of those days was a modelled
    pill day, or all were modelled pause days and the pause has run
    implausibly long (see "long pause" below) - the branch that would have
    actually caught the August incident, since a plain "days since last
    pill-day confirmation" check is blind to a silent pause that's
    internally consistent with a wrong model. "Už {n} dní se nepotvrdil
    žádný prášek. Je všechno v pořádku?" with `[Beru dál]` /
    `[Neberu toto balení]` (turns on `switch.*_skip_current_pack` for the
    current cycle) / `[Něco nesedí]` (raises an admin `persistent_notification`
    rather than guessing).
  - **"Long pause" blocker**, deferred as a documented gap since increment
    A: `pause_days + 2` can never be exceeded by `day_in_pack()`'s own
    count (it wraps at exactly `pack_size + pause_days` by construction),
    so this needed a real elapsed-time anchor instead. New sticky
    `awaiting_restart_since` (the calendar date `awaiting_restart` first
    became true this cycle, cleared alongside it) makes `today -
    awaiting_restart_since` a genuine, non-wrapping measurement. Message is
    a fact plus a pointer only, per PARAMETERS-AND-UI.md 2.2: "Pauza je
    delší než obvyklých {pause_days} dní. Co v takovém případě dělat, je v
    příbalovém letáku." - no day count, no recommendation.
  - **Learned `period_duration`.** `storage.py`'s
    `async_set_last_period_end()` now records one duration sample per
    volunteered start/end pair (rolling window of the most recent 6). New
    `settings.effective_period_duration()` averages them once at least 3
    exist, replacing every direct `settings["period_duration"]` read
    (`sensor.py`, `binary_sensor.py`, `calendar.py` x3) - same
    "derive it, replace every call site" pattern as increment A's
    `effective_cycle_length()`. Falls back to the configured default below
    that sample threshold.
  - While contraception isn't actually protecting (off, or this cycle is
    being skipped) and `goal == "avoid"`, the fertile-window supporter
    notification now carries " (bez antikoncepce)" - states the fact,
    recommends nothing (NOTIFICATION-LOGIC-PLAN.md 6.5).
  - `ANALYZA-A-ROADMAP.md` gained a new M10 milestone section and
    `README.md` documents the full new surface from increments A-D.

## [0.9.40] - 2026-09-01

### Added

- M8 phase C (see `IMPLEMENTATION-BRIEF.md` section "Increment C", and
  `PARAMETERS-AND-UI.md` sections 4-5) - correction and repair tooling, so
  a wrong `pack_start_date`/`pill_log` is never something only a service
  call from Developer Tools can fix.
  - `number.*_pill_number_today` - "Kolikátou tabletu z platíčka dnes
    bereš?" (range `1..pack_size`). Setting it computes
    `pack_start_date = today - (n - 1)` and activates tracking - asks a
    counting question about the blister she's physically holding instead
    of a memory question about which date the pack started, the exact
    mistake that caused the 2026-08-31 incident. Reads back the model's
    current belief (self-checking).
  - `date.*_log_pill_for_date` - retroactive single-day confirmation, any
    day up to one full pack+pause cycle back. Deliberately does not reject
    a date the model calls a pause day - a confirmed dose there is drift
    signal D1, the strongest evidence the model itself is wrong.
  - `button.*_undo_pill_today` / `perioder.undo_pill_taken` - deletes a
    day's `pill_log` entry and gives the stock decrement back; "confirmed
    by mistake" had no route back at all before this.
  - `button.*_bought_pack` - `pills_in_stock += pack_size` in one tap.
  - `switch.*_skip_current_pack` - backed by `contraception.skip_pack_for`
    holding the cycle's own key, not a plain bool, so it self-clears the
    moment the cycle rolls over. While on: no reminders/escalation/restock/
    stock-check, and (already true since `pack_state.py`'s `PHASE_SKIPPED`
    blocker) no `missed` entries written - cycle/period/PMS/fertility
    tracking continue unchanged. The cycle rolling over out of a skip now
    sends "Nové balení začíná, vynechání skončilo." once, before the
    ordinary pack-start reminder.
  - `switch.*_contraception_active` - the existing
    `perioder.set_contraception_active` service, now also reachable as a
    switch from her own dashboard.
  - Catch-up prompt: once two or more pill days in the current
    `pack_size + pause_days` window are not `taken` and the most recent is
    yesterday or earlier, ask once ("Chybí potvrzení za {dates}. Vzala jsi
    je?", `[Ano, všechny]` / `[Ne, žádný]`) - re-derived fresh at tap time,
    not from whatever the notification said when it was sent. New optional
    setting `owner_dashboard_path` lets the notification's tap-to-open
    (`clickAction`) reach her dashboard directly, for the mixed yes/no case
    the two buttons can't express.
  - Three admin repair services: `perioder.set_pill_log_range` (bulk
    taken/missed/cleared over a date range, `logged_at: null` on every
    backfilled entry, `adjust_stock` defaulting to `false`),
    `perioder.export_pill_log` (CSV with the modelled day-in-pack/is-pill-
    day columns computed at export time, so a wrong pack model shows up as
    a column mismatch), and `perioder.undo_pill_taken`.
  - `dashboard_test.yaml` gained a conditional "Něco chybí" section (hidden
    unless `sensor.*_attention` is non-zero) listing every open item plus
    the correction controls above; `dashboard_test_admin.yaml` shows all of
    it unconditionally, plus a pointer to the three repair services.

## [0.9.39] - 2026-09-01

### Added

- M8 phase B (see `IMPLEMENTATION-BRIEF.md`, `NOTIFICATION-LOGIC-PLAN.md`,
  `PARAMETERS-AND-UI.md`) - the engine now actually asks, instead of
  silently assuming or going quiet, at the two moments the 2026-08-31
  incident showed it couldn't tell what was really happening.
  - New `ask_period` conversation: once a pack runs past its expected
    active days without a confirmed period this cycle, the owner is
    asked directly ("🩸 Perioda? Začala perioda?", `[Začala dnes]` /
    `[Ještě ne]`) at the configured `pack_start_notify_time`, once per
    day, instead of the engine quietly waiting for a `pack_start_date`
    that only a person manually correcting it would ever move.
  - New `wait_restart` conversation, fired once per cycle and repeated
    daily until answered: "💊 Nové platíčko? Začínáš nové platíčko?"
    with `[Začala jsem]` / `[Ještě mám periodu]` / `[Nemám balení]`.
    Because `pack_state.day_in_pack()` wraps on modulo (by design - see
    `pack_state.py`), the moment this must trigger can only ever be true
    for one calendar day; a new sticky `awaiting_restart` storage flag
    (`ContraceptionState`, cleared only by `async_start_new_pack()`)
    latches it so the conversation actually persists instead of
    vanishing again the next check. If `ask_period` was never answered
    by the time this fires, the period start is silently recorded as
    *assumed* (`bleed_offset_days` after the cycle's expected pack end,
    provenance `"assumed"`) rather than left blank - visible in the
    debug trace, and never able to validate drift signal D2 against
    itself.
  - New conditional stock check: the day before a new pack is due, if
    `pills_in_stock` is actually short of a full pack, "💊 Zítra nové
    platíčko... Máš ho doma?" with `[Mám]` / `[Nemám]` - silent whenever
    stock is healthy, per `PARAMETERS-AND-UI.md` 2.2/B5.
  - The daily escalation gains a third action, `[Vzala jsem, jen
    nepotvrdila]`, alongside the existing `[Vzal(a) jsem]` / `[Odložit]`
    - still exactly 3, the Companion app's per-notification hard cap.
    The ordinary "Čas na prášek" reminder now also folds in a
    "Poslední tableta z platíčka, zítra začíná pauza." note on the
    pack's last active day instead of staying silent about it.
  - Four new settings (`update_settings` service + Options flow):
    `pack_start_notify_time` (when `ask_period`/`wait_restart`/the stock
    check may fire), `drift_detection_enabled`, `watchdog_days`, and
    `bleed_offset_days` (used for the silent assumed-period-start
    estimate above; the D2 drift proposal in phase A already used its
    own hardcoded default of the same value).
  - `pack_state.evaluate()` gained the `awaiting_restart` parameter and
    `ContraceptionState`/notification-state storage gained the matching
    fields (`awaiting_restart`, `ask_period_notified_on`,
    `wait_restart_notified_on`, `stock_check_notified_for`) plus the
    dedup-marking methods for each.

### Known gap

- The design docs' "long pause" blocker (an active pause running well
  past `pause_days`, e.g. because the owner is deliberately skipping a
  cycle without using the skip switch) is still not implemented. It
  can't be derived from `pack_start_date`/`day_in_pack()` alone for the
  same modulo-wraparound reason `wait_restart` needed a sticky flag for;
  a correct version needs its own persisted state and is left for a
  later increment. Not a regression - phase A already didn't have it.

## [0.9.38] - 2026-09-01

### Added

- M8 phase A (see `IMPLEMENTATION-BRIEF.md`, `NOTIFICATION-LOGIC-PLAN.md`,
  `PARAMETERS-AND-UI.md`) - visibility only, **no behaviour change**: the
  reminder/escalation/restock/missed-dose logic sends exactly what it did
  in 0.9.37. Written after the 2026-08-31 incident where
  `pack_start_date` drifted six days off reality and the engine went
  silent for a week without anything being able to say so.
  - New pure module `pack_state.py` (`evaluate()` / `assess_drift()`, no
    Home Assistant imports, fully unit tested - `tests/test_pack_state.py`)
    - the single place deciding pack phase, the `ask_period`/`wait_restart`
    conversation state, blockers, and drift signals D1 (a confirmed dose on
    a modelled pause day) / D2 (bleeding outside the modelled pause window,
    normalised through `pill_math.current_pack_start()`) / D3 (unexplained
    silence). Includes the incident itself as a permanent regression test,
    asserted against Alina's confirmed ground truth (pack start 2026-08-29).
  - `sensor.*_attention` - state = number of open items, attributes carry
    each item's message/fix hint plus the raw drift assessment. On the
    main device card, not diagnostic.
  - `sensor.*_pack_days_remaining` gained `next_pack_start` /
    `pause_ends_in` attributes, so a dashboard can show
    "Pauza, nové platíčko 4. 9. (za 3 dny)" instead of a bare "paused" -
    the incident's silence was *correct* and looked identical to a bug.
  - `sensor.*_phase` / `sensor.*_fertility` / `sensor.*_next_period` and
    both calendar entities now derive the cycle length from the active
    contraception regimen (`pack_size + pause_days`) instead of the
    separately configured `cycle_length` setting, whenever contraception
    is active and `pause_days > 0` - removes a whole class of silent
    inconsistency (e.g. `cycle_length: 28` next to a 24/4 regimen). See
    `settings.effective_cycle_length()`.
  - The notification-engine debug trace (`sensor.*_notification_debug`)
    now names the pack's phase, the open conversation, every active
    blocker, and whether drift is suspected on every run - the incident's
    own `"dnes je pauza balení, není co připomínat"` was true and still
    useless, because it didn't say which pause, until when, or whether
    anything corroborated it.
  - Invariant I5: `notifications.async_notify_owner()` now tracks
    consecutive failed sends to the owner's device and raises a stable-id
    admin `persistent_notification` at 2+ in a row - a send that silently
    no-ops is worse than no notification, because everything else in the
    debug trace still happily reports success.

### Fixed

- `date.*_last_period_start` / `date.*_last_period_end` /
  `date.*_pack_start_date` never called `data.async_request_reschedule()`
  after writing, unlike `time.py`/`select.py`/`switch.py`/`button.py`.
  `pack_start_date` is the single most consequential value in the whole
  integration, and setting it only took effect at whatever wake was
  already pending (up to the 6h heartbeat) instead of immediately. Found
  while writing `IMPLEMENTATION-BRIEF.md`.

## [0.9.37] - 2026-08-29

### Fixed

- Contraception reminder/escalation notifications (and every supporter
  notice - missed dose, restock, low stock, period/PMS/fertility
  heads-up) had no `tag`, so each one created a brand new, separate
  notification on the phone instead of replacing the last one of the same
  kind. Confirmed live 2026-08-29: this made it look like Alina kept
  getting told to take the pill during her period, when in fact
  `_async_check_contraception_notifications()` had already correctly
  stopped sending anything new the moment the pack entered its pause
  week (`pill_math.is_pill_day()` false) - the old "Čas na prášek" /
  "Stále nepotvrzeno" notifications from the last active pill days just
  never got cleared out of the notification shade. Fixed by giving every
  notification a stable per-entry, per-kind `tag` (+ a shared `group`) via
  `notifications.notification_tag()`, and by actively clearing the
  pill-reminder tag (`notifications.async_clear_owner_notification()`) the
  moment a dose is confirmed taken or the pack reaches a pause day - so
  the fix self-heals notifications that piled up before this version, not
  just new ones going forward. Also: tapping "Vzal(a) jsem" directly on
  the notification now triggers an immediate reschedule (same as the
  dashboard "Confirm pill taken" button already did), instead of leaving
  the just-confirmed notification sitting there un-cleared until the next
  scheduled check (up to 6h later).

## [0.9.36] - 2026-08-22

### Fixed

- `perioder-calendar-card`: legend chip toggles and day-cell expand/collapse
  were unreliable in live use - usually needing two or three clicks to
  register. Root cause: the card's `hass` setter called a full `_render()`
  (which tears down and rebuilds the entire shadow DOM from scratch) on
  *every* push of a new `hass` object, and Home Assistant pushes a new
  `hass` object on every state-changed event system-wide - often several
  times a second on a live instance, regardless of whether anything this
  card actually shows changed (its calendar events come from a separate
  REST fetch, never from `hass.states`). A push landing between the user's
  pointerdown and click - routine given that frequency - replaced the
  button/day-cell element out from under the in-flight click, and the
  click was silently dropped. Fixed by only re-rendering from the `hass`
  setter when the `friendly_name` of a listed entity actually changed;
  every other push now just updates the stored `hass` reference without
  touching the DOM. Verified with a headless-Chromium test asserting the
  clicked DOM node survives 20 unrelated `hass` pushes (fails against the
  pre-fix code, passes after).

## [0.9.35] - 2026-08-19

### Fixed

- `perioder-calendar-card`: a block spanning a week boundary now repeats
  its label on every week row it covers. Previously only the week the
  block *started* in was labeled (`seg.isStart`), so a period/fertile
  window/pack pause running into the next week showed up there as an
  unlabeled colored stripe - the reader had to look up to the previous
  row to work out what it was. Same convention as Google Calendar's month
  view. A continued segment is marked by a `‹` chevron in place of the
  category icon and drops the colored left cap, so that cap now
  unambiguously means "this is where the block starts"; it also drops the
  cap's 3px and uses a tighter icon gap, because a continuation is very
  often only one column wide (a block ending on a Monday) and that is
  exactly where label space is scarcest.

### Changed

- `perioder-calendar-card`: labels on the legend chips and the event bars
  are auto-shortened by stripping the prefix that all calendars on the
  card share - `"Alina Calendar - period"` renders as `"period"`. That
  prefix is identical for every entity on the card, so it carries no
  information for the reader while eating horizontal space, which is the
  scarcest resource in a month grid (one bar is one seventh of the card
  wide). The prefix is only cut back to a separator (` - `, ` – `, `: `,
  ` | `, ` / `), never mid-word, so a set like "Cycle A"/"Cycle B" keeps
  its full names; with fewer than two calendars nothing is stripped. The
  full `friendly_name` is still available as the legend chip's tooltip.
- `perioder-calendar-card`: new optional `name:` (per entity) and
  `pill_name:` config options override that automatic label. The visual
  editor gained a text field per calendar whose placeholder shows the
  automatic label, so leaving it empty keeps the auto-shortening.
- `perioder-calendar-card`: entity names, event summaries and the card
  title are now HTML-escaped before being inserted into the card's
  markup (`esc()`), instead of being concatenated in raw.

## [0.9.34] - 2026-08-19

### Changed

- Notification engine's `_HEARTBEAT` safety-net poll: 5 minutes -> 6
  hours. It was justified as "the pack-running-low / stock-low checks
  aren't otherwise time-anchored to anything", which turned out to be
  wrong: pack-running-low only depends on today's date, already covered
  by the existing midnight wake candidate, and stock-low only changes on
  two explicit writes (a confirmed dose, or retyping
  `number.*_pills_in_stock`) - see below. With those write paths now
  rescheduling themselves immediately, nothing genuinely needs
  5-minute polling; `_HEARTBEAT` is now purely a coarse fallback in case
  a future write path forgets to call `async_request_reschedule()`, not
  something that fires as routine operation. This also means the debug
  `persistent_notification` (when `debug_notifications_enabled` is on)
  stops refreshing every 5 minutes with "nic nového k odeslání".
- `number.*_pills_in_stock` (`PillsInStockNumber.async_set_native_value`),
  `button.*_confirm_pill_taken` (`ConfirmPillTakenButton.async_press`),
  and the `perioder.set_pills_in_stock` service handler now call
  `data.async_request_reschedule()` right after writing, same as
  switch.py/select.py/time.py already did for their own settings. Before
  this, a confirmed dose or a manual restock only got picked up by the
  next heartbeat - harmless while that was 5 minutes, but would have
  meant the stock-low warning could lag by up to 6 hours after this
  change without this fix.

## [0.9.33] - 2026-08-19

### Changed

- `perioder-calendar-card`: visual and interaction rebuild following
  feedback from the first live trial ("visually falling apart",
  missing clickability). Reworked around the idea that people with no
  connection to Perioder might also want to use this card as a
  general-purpose calendar:
  - **One continuous grid instead of two.** Day numbers and event bars
    used to live in two separate CSS grids with a gap between them,
    which looked like two unrelated pieces. Now it's a single grid per
    week - a day is a real bordered cell (spanning the full height of
    the week, including the bar rows), plus visible grid lines
    (vertical between columns, horizontal between weeks, a rounded
    border around the whole month) - it looks like a "real" calendar,
    not numbers with colored stripes nearby.
  - **Smarter bar packing.** Previously every category had a fixed row
    for the whole month, even in weeks where it didn't overlap with
    anything - wasting space (2-3 empty rows in weeks with only one
    active bar). Now bars are packed per week (classic greedy interval
    scheduling - the same approach Google Calendar uses), so a week
    only gets as many rows as it actually needs to cover its real
    overlaps.
  - **The legend at the top is now clickable.** Clicking a "chip" in
    the legend hides/shows that category (including the pill) across
    the whole calendar - the same idea as the checkboxes on the
    built-in HA card, just one level up (the admin controls in the
    card editor whether an entity is even offered at all; the runtime
    legend then just toggles visibility within that). A hidden
    category becomes translucent and gets struck through in the
    legend. This is purely a display preference (held in the card's
    memory), it isn't written back to the YAML configuration.
  - **Clicking a day now visibly works, and it's clear where.** The
    whole day cell (not just the number) is clickable and highlights
    with a border on click; the day detail now renders directly below
    the week the day belongs to (previously it was tacked onto the
    very end of the whole card, visually disconnected from the
    clicked day).
  - Verified visually via headless Chromium (Playwright) with fixture
    data mimicking a real dashboard - see the screenshots in the
    2026-08-19 conversation, not just `node --check`.

## [0.9.32] - 2026-08-19

### Fixed

- After the v0.9.31 fix, `perioder-calendar-card` finally showed up
  on the dashboard (resource registration worked), but only showed an
  empty grid with today's date - no colored event bars. Two separate
  bugs in `frontend/perioder-calendar-card.js`:
  - `_fetchEvents()` called `hass.callWS({type: 'calendar/event/list',
    ...})` - a websocket command that **doesn't exist in HA core at
    all** (confirmed against `calendar/__init__.py` on the `dev`
    branch - the only registered `calendar/event/*` WS commands are
    `create`/`update`/`delete`/`subscribe`, no `list`). Every call
    therefore threw an error, silently swallowed by `try/catch`, and
    an empty event list was substituted for every entity - the card
    looked functional but had nothing to draw. Fixed by switching to
    `hass.callApi('GET', 'calendars/{entity_id}?start=..&end=..')` -
    the same REST endpoint the built-in HA calendar card/dialog uses
    (`fetchCalendarEvents` in `home-assistant/frontend`).
  - The card's visual editor (`PerioderCalendarCardEditor._entryFor()`
    and three other methods) read `this._config.entities`/
    `.pill_entity` without guarding against `this._config` itself
    possibly being `undefined` - HA doesn't guarantee the order in
    which the dashboard editor sets `hass` and calls `setConfig()`.
    This showed up as "Configuration error: Cannot read properties of
    undefined (reading 'entities')" in the card editor. Fixed by
    adding `this._config && ...` guards everywhere `_config` is
    accessed directly.

## [0.9.31] - 2026-08-18

### Fixed

- `perioder-calendar-card` didn't show up live at all after the
  v0.9.30 deployment - "Custom element doesn't exist:
  perioder-calendar-card" even after a full HA restart. Two bugs in
  `frontend/__init__.py` (`JSModuleRegistration`), both in the logic
  around automatic Lovelace resource registration:
  - `hass.data["lovelace"]` is the `LovelaceData` dataclass, whose
    field is called `resource_mode`, not `mode` - `mode` doesn't exist
    on it at all. The old code read `getattr(self.lovelace, "mode",
    None)`, which was always `None`, so it always evaluated as "YAML
    mode" and the automatic registration was skipped (just a debug
    log) - even on an instance that's actually in storage mode. Fixed
    by reading `resource_mode`.
  - `ResourceStorageCollection.loaded` only becomes `True` after
    something explicitly calls `resources.async_load()` - typically
    only once the admin opens Settings > Dashboards > Resources for
    the first time after a restart. The old code just passively waited
    on `.loaded` (checked after 5s) without forcing the load itself -
    on an instance where nobody ever opened the Resources page, the
    wait never ends and the resource never gets created. Fixed by
    calling `resources.async_get_info()`, which has its own "lazy-load
    guard" in HA core (`if not self.loaded: await self.async_load()`)
    and forces the load immediately.
  - Incidentally: an unguarded call to
    `async_items()`/`async_create_item()` on a not-yet-loaded
    `ResourceStorageCollection` is a real HA core bug elsewhere - it
    silently overwrote and deleted the entire
    `.storage/lovelace_resources` (home-assistant/core#165767, fixed in
    home-assistant/core#165773). Forcing the load via
    `async_get_info()` before any write means this integration can't
    be exposed to that even on an older HA version that doesn't yet
    have the core fix.

## [0.9.30] - 2026-08-13

### Added

- `custom:perioder-calendar-card` - a custom Lovelace calendar card
  bundled directly into the repository
  (`custom_components/perioder/frontend/`), designed and approved in
  `CALENDAR-CARD-ADR.md`. Solves two long-standing, otherwise
  unsolvable limitations of the built-in HA `type: calendar` card:
  - **Fixed per-category colors** - the admin sets them via the card's
    visual editor (`getConfigElement()`, color pickers each with a
    "restore suggested color" button) instead of automatic assignment
    by entity order. Colors are only a suggestion, not enforced.
  - **The pill no longer disappears behind "+n more"** - the optional
    `pill_entity` in the configuration renders as a small icon directly
    on the day, outside the usual "how many events fit in the cell"
    counting, unlike FullCalendar (which powers the built-in card),
    which on a crowded day always prioritizes a multi-day block over a
    single-day event.
  - The editor also controls which categories/entities the card even
    offers (two-level control - the admin decides in the editor "what
    this card is allowed to show"; the runtime legend below the
    calendar just toggles visibility within what the admin allowed -
    the same principle Perioder already uses for PMS visibility).
  - Multi-day blocks carry their own text label directly in the bar
    (e.g. "Perioda"), not just a color.
  - No build step - plain JS Web Component (no Lit/React/webpack).
  - Visually inspired by `calendar-card-pro` (weekend distinction, a
    circular "today" badge, pastel-toned bars) - see the ADR for
    sources.
- `manifest.json`: `dependencies: ["frontend", "http"]` (needed to
  register the frontend resource) and a new `async_setup()` in
  `__init__.py`, which registers the card once per HA instance (not
  per config entry) at HA startup - see `frontend/__init__.py`
  (`JSModuleRegistration`).

### Changed

- `dashboard_alina.yaml`/`dashboard_test.yaml`: the overview calendar
  now uses the new card instead of the built-in one (4 entities +
  `pill_entity`), with no need for `card-mod` to set the card's
  height.
- `dashboard_alina_admin.yaml`/`dashboard_test_admin.yaml`: the
  overview calendar (period/fertile days/PMS/pause/pill) on the new
  card; the detailed (`cycle_calendar`) and shared (`shared_calendar`)
  calendars stay on the built-in card - they're single entities with
  no color conflict between categories, which is the problem the new
  card solves.

## [0.9.29] - 2026-08-12

### Added

- Closes the M4 scope note (see `__init__.py`'s module docstring and
  ANALYZA-A-ROADMAP.md section M4): `pms`/`period`/`fertility` now fire as
  real transition-triggered supporter notifications, not just the
  fertility-window mention folded into the missed-dose message.
  - `period` ("blížící se perioda"): a heads-up `period_heads_up_days`
    before the predicted period start (new setting, Options Flow > Edit
    settings and `perioder.update_settings`; default 2, 0 disables it).
  - `pms`: fires the moment `today` reaches the automatic PMS window's own
    start date (`pms_window_days` before the predicted period - existing
    setting, no new config). The manual PMS override
    (`select.*_pms_override`) is a display-only concept for
    `binary_sensor.*_pms_active` and isn't consulted here - it has no
    "start date" of its own to trigger from.
  - `fertility`: fires the moment `today` reaches the current cycle's
    fertile window start (`cycle_math.fertile_window_dates()`, new pure
    helper - converts the existing cycle-day-based `fertile_window()` into
    real calendar dates for the logged `last_period_start`).
  - All three are independent of `contraception.active` (the cycle is
    tracked whether or not the owner is also on contraception) but still
    respect `pause_notifications`, same as every other supporter
    notification. Each is a dedup-by-cycle one-shot - same
    `restock_notified_for` pattern the contraception-restock notice
    already used - via three new `NotificationState` keys
    (`period_notified_for`/`pms_notified_for`/`fertility_notified_for`,
    storage.py) so nothing needs to be re-armed by hand each cycle.
  - `_compute_next_check_at()` schedules the engine's next wake right at
    each of these instants too, same as the contraception checks - not a
    fixed polling interval.

## [0.9.28] - 2026-08-12

### Added

- New `calendar.*_pill_calendar` entity - the same *logged* pill_log
  entries (taken/missed) `cycle_calendar` already showed, but on their
  own entity with no period/fertile/pms/pause blocks mixed in. Reason:
  the built-in HA calendar card (FullCalendar) sorts a day's events
  longest-duration-first by default, so a single-day pill entry sharing a
  day with a multi-day period/fertile block always lost and collapsed
  into the "+n more" popover - no amount of reordering the list this
  integration returns can fix that, since FullCalendar re-sorts it
  anyway. Toggling the block calendars off via the card's own per-entity
  checkboxes and leaving just "potvrzené tabletky" on now gives a pill
  view with nothing left to collapse behind it.

### Changed

- Admin dashboard's three separate calendar cards (overview/detailed/
  shared) merged into one card listing all seven calendar entities -
  the built-in calendar card already shows a colored checkbox per
  listed entity, so which calendars are visible is now a GUI toggle,
  not something that needs a YAML edit per view. Same one-card change
  applied to `dashboard_test_admin.yaml`. The owner-facing dashboards
  (`dashboard_alina.yaml` / `dashboard_test.yaml`) keep their existing
  restricted entity list (no PMS/detailed/shared) and just gained the
  new `pill_calendar` entity in their one calendar card.

## [0.9.27] - 2026-08-09

### Added

- On/off toggle for the debug `persistent_notification` that
  `_async_update_debug_trace()` writes after every notification-engine
  check (0.9.22) - Options Flow > Edit settings, last field
  ("debug_notifications_enabled", default on). It was useful precisely
  because it made every bug this session diagnosable without guessing, but
  once things are working it's a standing bell-icon notification, so it
  needed a real GUI way to quiet it - not just deleting it by hand each
  time. Turning it off also dismisses whatever debug notification is
  currently showing, instead of leaving a stale one behind.
  `sensor.*_notification_debug` (the diagnostic entity) is unaffected by
  this toggle and keeps updating either way - it's not user-facing noise,
  just an entity state. Also settable via `perioder.update_settings`
  (`debug_notifications_enabled: true/false`).

## [0.9.26] - 2026-08-09

### Fixed

- The real explanation behind the "no legacy notify.mobile_app_* service
  found" failure that 0.9.25's fix didn't actually reach: confirmed live
  2026-08-09 that pressing "Test notification" *after* the device that had
  just failed the real reminder succeeded immediately, using the exact same
  device_id and the exact same (0.9.24) lookup code - impossible if the
  slug itself were wrong, since both calls resolve it identically. The
  actual cause is a startup race: `async_setup_entry()` ran the notification
  engine's first check *synchronously*, before returning - which, on a full
  HA restart (as opposed to a plain entry reload from Options Flow), can
  finish before the `mobile_app` integration has registered its
  `notify.mobile_app_*` services, since Perioder has no formal dependency on
  it (deliberately - it's optional). The manual test minutes later
  succeeded simply because HA had finished starting by then. Fixed by
  deferring that first run to `homeassistant.helpers.start.async_at_started()`,
  which runs it immediately if HA has already finished starting (the normal
  entry-reload case) or waits for `EVENT_HOMEASSISTANT_STARTED` (the full
  restart case) - so the very first check no longer races other
  integrations' own startup. 0.9.25's slug-resolution fix (trying the
  `mobile_app` config entry's registered `device_name` before
  `device.name`/`device.name_by_user`) is still correct and stays - it's a
  real, independent hardening for actual device renames, it just wasn't
  what caused this particular failure.

## [0.9.25] - 2026-08-09

### Fixed

- `_legacy_notify_service()` (0.9.24) slugified the device registry's
  `device.name` to guess the legacy `notify.mobile_app_<slug>` service
  name. Confirmed live 2026-08-09 that this is the wrong source: with
  `owner_notify_device` correctly set to a device renamed to "1plus" in
  Settings > Devices, the reminder still failed with "no legacy
  notify.mobile_app_* service found for device ... - notification not
  sent". The legacy service's slug is fixed at `mobile_app` registration
  time from `config_entry.data["device_name"]` (the push-registration
  name) and never changes when the device is later renamed in the UI -
  `device.name`/`device.name_by_user` can legitimately be a different
  string by then. `_legacy_notify_service()` now tries, in order: every
  `mobile_app` config entry attached to the device (its stored
  `device_name` - the actual source the slug was built from), then
  `device.name_by_user`, then `device.name`, and uses the first one that
  resolves to a service HA actually has registered. Also logs every slug
  it tried (debug level) when none match, so a future case like this shows
  up directly in the log instead of a bare "not found".

## [0.9.24] - 2026-08-09

### Fixed

- The real, final root cause behind essentially every "the reminder never
  arrives" report tonight (and quite possibly ever, for this integration -
  see below): `notifications.py` sent the owner's reminder/escalation via
  `notify.send_message` (the HA 2024.10+ notify-entity action) with a
  `data=` payload for actionable buttons (`pill_actions()`) and, since
  v0.9.20, notification intensity (`INTENSITY_DATA`). `notify.send_message`
  rejects that outright - `voluptuous.Invalid: extra keys not allowed @
  data['data']` - caught immediately by 0.9.22's debug trace. This is a
  confirmed, currently open Home Assistant limitation (as of 2026.8):
  `notify.send_message` only supports plain `title`/`message`, not
  actionable buttons, Android channel/importance, iOS interruption-level/
  critical sound, or any other companion-app-specific field - see
  https://github.com/orgs/home-assistant/discussions/3684. The
  test-notification button never caught this because it sends without a
  `data=` argument at all, so a "it works!" test never actually exercised
  the code path the real reminder always used.
  - `notifications.async_send_to_device()` now resolves and calls the
    legacy per-device `notify.mobile_app_<slug>` service instead (via the
    device registry, not the entity registry) - the one HA integration this
    still works through today. If HA ever adds real `data` support to
    `notify.send_message`, this is the only place that would need to
    change back.

## [0.9.23] - 2026-08-09

### Fixed

- The actual root cause of every failed reminder tonight, caught within
  seconds of turning on 0.9.22's debug trace: `custom_components/perioder/__init__.py`
  imported the stdlib `datetime.time` as a bare `time` - exactly the same
  submodule-name-clobbering trap already documented (and fixed) for `date`
  back in v0.9.9, just never applied to `time` because `time.py` (the new
  Platform.TIME entity file) didn't exist until v0.9.19. The moment
  `async_forward_entry_setups()` imports `time.py`, Python's import
  machinery binds that submodule as the `time` attribute on the `perioder`
  package itself, silently overwriting the `datetime.time` import - so
  every scheduled check *after* the first (i.e. every one following
  platform setup) crashed with `AttributeError: module
  '...perioder.time' has no attribute 'fromisoformat'/'min'`, killing that
  run (though no longer the whole chain, thanks to 0.9.21's try/except -
  this is exactly the failure it was built to catch and report).
  - `from datetime import time` -> `from datetime import time as dt_time`,
    every call site updated, same treatment `date`/`dt_date` already got.

## [0.9.22] - 2026-08-09

### Added

- Full debug trace for the notification engine, so "why didn't it fire" is
  answerable from inside Home Assistant instead of by pasting logs into a
  chat: `_async_check_contraception_notifications()` and
  `_compute_next_check_at()` now both return a short Czech explanation of
  what they did/decided (which branch, which value tipped it) instead of
  silently returning `None`. Surfaced two ways after every single run,
  successful or not:
  - `sensor.*_notification_debug` (new, diagnostic category): state = last
    outcome, attributes = `checked_at`, `next_check_at`, `next_check_reason`.
  - A `persistent_notification` with a fixed `notification_id` per entry
    (updates in place, doesn't spam the bell icon) showing the same thing.
  Both added to `dashboard_alina_admin.yaml` / `dashboard_test_admin.yaml`
  (a markdown card unpacks the attributes into readable text). The daily
  reminder/notification-intensity entities were also added to the admin
  dashboard's "Ovládání" section - they'd only been on the day-to-day one
  so far.

## [0.9.21] - 2026-08-09

### Fixed

- Root cause of "I set a new reminder time / notification intensity and
  nothing happened" persisting even after 0.9.19's point-in-time scheduler:
  `time.py`'s reminder-time entity and `select.py`'s notification-intensity
  entity (both new in 0.9.19/0.9.20) write straight to `entry.options`,
  deliberately *without* triggering Options Flow's usual full entry reload
  (see their docstrings) - but nothing told the already-running scheduler
  to recompute. It kept sleeping until whatever instant it had *previously*
  computed, which could be long after (or entirely unrelated to) the value
  someone had just changed - silently dropping the change. The existing
  `perioder.update_settings` service (writes `entry.options` the same way,
  pre-dates this notification engine) and the pause-notifications
  switch/service (unpausing skips straight back to whatever stale schedule
  was computed while paused) had the identical gap.
  - New `PerioderData.async_request_reschedule` hook (set by
    `__init__.py`'s `async_setup_entry`): a zero-arg async callable that
    forces an immediate re-check + reschedule. Wired into `time.py`,
    `select.py`, `switch.py`'s pause toggle, and the `update_settings` /
    `pause_notifications` services.
- Defensive hardening: `_async_run_and_reschedule()` now wraps both the
  check itself and computing the next wake in their own try/except. Before
  this, *any* unhandled exception on any single run (a bug, a partially
  deployed version with mismatched files across settings.py/__init__.py,
  ...) would have silently killed the entire reschedule chain forever -
  nothing would fire again until the next full HA restart, with no
  indication why. Now it logs the traceback and falls back to a plain
  `_HEARTBEAT` retry instead, so a bug in one check costs at most one
  missed check, never every future one.

## [0.9.20] - 2026-08-09

### Added

- `select.*_notification_intensity` (four levels: quiet / normal / urgent /
  critical) - how pushy the daily reminder + its escalation should be on
  the owner's phone. Only those two notifications; not supporters, not the
  one-shot restock/low-stock notices. Settable both from admin Configure
  (`notification_intensity` in the settings form) and from the cycle
  owner's own dashboard (same `entry.options`-direct-write pattern as
  `time.py`'s reminder-time entity, added to `dashboard_alina.yaml` /
  `dashboard_test.yaml`). Levels map to real mobile_app `data` payloads in
  `notifications.INTENSITY_DATA` - Android notification channel + importance
  (`quiet`→low, `normal`→default, `urgent`→high with `priority: high`/
  `ttl: 0`), iOS `push.interruption-level` (passive/active/time-sensitive),
  and for `critical` specifically: iOS `push.sound.critical: 1` (true
  critical alert, bypasses silent/Do Not Disturb) and Android's reserved
  `alarm_stream` channel (bypasses silent/vibrate mode) - see the Home
  Assistant Companion docs linked in `notifications.py`.

## [0.9.19] - 2026-08-09

### Fixed

- 0.9.18's 1-minute polling interval was a stopgap, not the real fix - still
  not "exactly at the configured time" as expected, just close to it. The
  notification engine no longer polls on any fixed interval: `__init__.py`
  now schedules exactly one `async_track_point_in_time` call for the next
  instant that actually matters (`reminder_time`, the grace deadline, the
  next escalation, a live snooze, or local midnight for the plain cycle
  sensors), and reschedules itself from scratch every time it runs, from
  the fresh state that run just produced. See `_compute_next_check_at()`
  and `_async_run_and_reschedule()`. A settings change (which reloads the
  entry) now also takes effect on its very next wake instead of up to a
  polling-interval's worth of delay later.
- Options Flow navigation was backwards: the base menu (Edit settings /
  Manage supporters) had no "Done" of its own - the only step that actually
  saved (`async_create_entry`) lived inside "Manage supporters", so editing
  just the settings meant detouring through an unrelated submenu to find
  the save button. "Done" now lives directly in the base menu; "Manage
  supporters" instead gets a "Back to menu" option, matching how "Edit
  settings" already returned to the base menu after its own submit.

### Added

- `time.*_reminder_time` (`time.py`): the daily contraception reminder time
  is now also settable as a plain entity, not just via the admin-only
  Options Flow - so the cycle owner can pick her own reminder time from her
  own dashboard. Writes straight to `entry.options` (the same place Options
  Flow writes to, so whichever UI was used last simply wins - no separate
  "two sources of truth"), without triggering Options Flow's usual full
  entry reload, since the notification scheduler already reads settings
  fresh on every run. Added to `dashboard_alina.yaml` / `dashboard_test.yaml`
  next to the pills-in-stock tile.

## [0.9.18] - 2026-08-09

### Fixed

- Even after 0.9.17's deadlock fix, a freshly-set `reminder_time` (e.g.
  21:25, tested live 2026-08-09) still didn't arrive by a minute past -
  because `async_track_time_interval(REFRESH_INTERVAL)` fires relative to
  whenever the config entry last (re)loaded (HA restart, or any Options Flow
  save via `OptionsFlowWithReload` - including the very save that changed
  `reminder_time`), not aligned to wall-clock boundaries. With
  `REFRESH_INTERVAL` at 15 minutes, the next check after a given
  `reminder_time` could legitimately land anywhere up to ~15 minutes later
  depending on that reload phase - not a bug in the notification logic
  itself, just very poor perceived timing precision for something users set
  to an exact minute.
  - `REFRESH_INTERVAL`: 15 minutes -> 1 minute. Caps the worst case at under
    a minute, cheap enough to run every minute (in-memory checks + at most
    one notify call).

## [0.9.17] - 2026-08-09

### Fixed

- The daily contraception reminder could get permanently stuck and stop
  firing entirely - confirmed live 2026-08-09, still happening even with
  0.9.16 (the clock fix) deployed and the notify pipeline itself verified
  working ("Test notification" button). Root cause: in
  `_async_check_contraception_notifications()`, the `snoozed_until` check
  (from tapping "Odložit" on a reminder/escalation push) ran *before* the
  check that sends today's initial reminder and clears `snoozed_until`
  (`async_mark_reminder_sent()`). If `snoozed_until` was ever left sitting
  in the future for any reason (a value computed before the 0.9.16 clock
  fix, an unusually long `escalation_repeat_minutes`, ...), every future
  reminder was blocked forever - the only code path that clears
  `snoozed_until` was itself unreachable while snoozed, a deadlock.
  - Reordered the checks: today's initial reminder now always sends once
    `last_reminder_date != today`, regardless of any leftover snooze -
    "Odložit" is only meant to postpone the *escalation* nag after a
    reminder already went out, not block the next day's fresh one. This
    also self-heals any snooze stuck in the future, since sending today's
    reminder always clears it.

## [0.9.16] - 2026-08-08

### Fixed

- The daily contraception reminder (and every other time-of-day-sensitive
  check: escalation, grace period, snooze, restock/low-stock dedup, the
  09:00-style `reminder_time` comparison itself) used Python's bare
  `datetime.now()` / `date.today()` throughout the integration. Those read
  the underlying OS/container clock, not Home Assistant's own configured
  time zone (Settings > General > Time zone) - a very common mismatch when
  HA runs in a Docker container whose OS clock is UTC regardless of what
  time zone HA is actually set to. Confirmed live 2026-08-08: the 09:00
  reminder never fired because the code's "now" didn't match the intended
  wall-clock 09:00.
  - New `time_util.py`: `local_now()`/`local_today()`, both backed by
    `homeassistant.util.dt.now()` (HA's own timezone-correct "now"), with
    the tzinfo stripped back off so they stay drop-in compatible with
    every existing naive-datetime call site (`datetime.combine(...)`,
    stored `.isoformat()` timestamps, etc.) - no aware/naive comparison
    changes needed anywhere else.
  - Every `datetime.now()`/`date.today()` call across `__init__.py`,
    `sensor.py`, `binary_sensor.py`, `button.py`, `calendar.py`, `date.py`,
    and `storage.py` now goes through `time_util` instead.

## [0.9.15] - 2026-08-08

### Fixed

- The four dashboard files' calendar cards used `entities: [{entity: ...,
  color: '#...'}]` to force a custom color per category calendar. That
  object form isn't part of the built-in `type: calendar` card's schema
  (confirmed against the official docs - `entities` is a plain list of
  entity ID strings, nothing more; per-entity custom colors are a
  long-standing open feature request, not implemented). The invalid
  config made the card hang in a permanent loading spinner client-side -
  no error shown, and a hard refresh didn't help because the config
  itself, not cached state, was the problem. Reverted `entities:` back to
  plain entity ID lists on all four dashboards. The four category
  calendars from 0.9.14 (`period_calendar`/`fertile_calendar`/
  `pms_calendar`/`pause_calendar`) are still split out and each still
  gets *a* distinct color from the built-in card's own auto-assignment
  (by entity list order) - just not the specific red/green/purple/grey
  chosen in 0.9.14, since the built-in card has no way to pin that down.
  A third-party card (e.g. `calendar-card-pro` via HACS) would be needed
  for exact, chosen-by-us colors; not added here - ask if that's wanted.

## [0.9.14] - 2026-08-08

### Added

- `calendar.py`: four new lightweight per-category calendar entities -
  `period_calendar`, `fertile_calendar`, `pms_calendar`, `pause_calendar` -
  each showing only its own block kind. The built-in Lovelace `calendar`
  card can only color events per-*entity*, not per-event-type within one
  entity, so this is what makes real color-coding possible (period/fertile
  window/PMS/pack pause each in their own color) without pulling in a
  third-party calendar card again.

### Changed

- `dashboard_test.yaml` / `dashboard_alina.yaml` (the day-to-day view):
  - The whole card list is now wrapped in one `vertical-stack`. Lovelace's
    default masonry view auto-distributes top-level cards into multiple
    columns based on screen width, which on a wide screen was splitting
    the symptom tiles and calendar into a seemingly random second/third
    column instead of following reading order. A `vertical-stack` counts
    as a single card for masonry's purposes, so the layout is now always
    one predictable top-to-bottom column regardless of screen width.
  - The bottom calendar no longer points at `cycle_calendar` (which always
    includes PMS) - it now lists `period_calendar` (red), `fertile_calendar`
    (green) and `pause_calendar` (grey) with per-entity colors. PMS is
    admin-only info about the cycle owner, not something to surface to her
    about herself on her own dashboard - same convention already
    documented on `binary_sensor.pms_active`, just not actually followed
    on the calendar card until now.
- `dashboard_test_admin.yaml` / `dashboard_alina_admin.yaml`: same
  vertical-stack wrap, plus a new "Kalendář cyklu (barevně)" card listing
  all four category calendars including `pms_calendar` (purple), colored
  the same way as the owner dashboard. The existing detailed single-color
  `cycle_calendar` card (pill-log confirmation history) is kept alongside
  it, retitled to make clear it's specifically for that.
- Colors used: period `#e5484d` (red), fertile window `#30a46c` (green),
  PMS `#8e4ec6` (purple), pack pause `#8b8d98` (grey) - a fairly standard
  palette in period-tracking apps (red/coral for bleeding, green for the
  fertile window, purple for PMS/mood-related symptoms, neutral grey for
  "nothing to track" days).

## [0.9.13] - 2026-08-08

### Changed

- `dashboard_test.yaml` / `dashboard_alina.yaml` (the day-to-day view)
  redesigned per feedback that the previous version, while less cluttered
  than the original single flat list, still wasn't comfortable to use:
  - Every button (confirm pill, log symptom) now requires a **hold**
    instead of a tap (`tap_action: none` + `hold_action` calling
    `button.press`) - a plain tap or a scroll gesture over the tile no
    longer does anything, which was the actual bug: scrolling past
    "Potvrdit prášek" or a symptom tile could register as a press.
  - Warmer, less clinical look: pink/purple/amber/red tile colors instead
    of blue, warmer icons (`mdi:water-outline`, `mdi:moon-waning-crescent`,
    `mdi:heart-pulse`-style symptom icons), a friendly Czech greeting.
  - Contraception status and last symptom are now full Czech sentences via
    a templated markdown card (`{{ map.get(state, state) }}`) instead of
    the entity's raw translated state - which was leaking English
    ("Pending", "Mood change") whenever the viewing profile's HA frontend
    language wasn't Czech; the template sidesteps frontend locale
    entirely.

## [0.9.12] - 2026-08-08

### Diagnosed (no code change - environment issue)

- Root cause of the "cycle day: 98 / next period: -69 days" reports finally
  found: the user also runs the `cyclist` integration for the same person,
  named "Alina" in both. Home Assistant's entity registry gave the
  second-loaded integration's `sensor.alina_cycle_day` a silent `_2` suffix
  to avoid the collision - the dashboard's unsuffixed `sensor.alina_cycle_day`
  was actually `cyclist`'s entity (unrelated data, coincidentally
  same-shaped state), not Perioder's. Every live check via the Home
  Assistant MCP connector had actually been reading the *correct* (`_2`)
  Perioder entity the whole time, which is why the numbers always looked
  right from that angle - the disconnect was entirely about which entity
  the dashboard YAML pointed at. Resolved by uninstalling `cyclist` and
  recreating the affected entity IDs; no Perioder code was at fault. See
  the new README "Known gaps" entry for how to avoid this with any other
  same-purpose integration.

### Changed

- Reverted the v0.9.11 two-tab single-dashboard (`views:` + "Raw
  configuration editor") back to **two separate single-view dashboards**
  per the user's explicit preference: `dashboard_test.yaml` (day-to-day)
  and `dashboard_test_admin.yaml` (everything else), each pasted the
  original, simpler way (per-view "Edit in YAML"). Same split for the
  personal `dashboard_alina*.yaml` copies.

### Investigating

- "Cycle day"/"next period" still shown wrong on the dashboard (98 /
  -69 days) after a hard refresh, despite `sensor.*_cycle_day` /
  `sensor.*_next_period` reading correctly (12 / 17, matching the logged
  dates) via three separate live queries through the Home Assistant MCP
  connector across ~40 minutes. Since that path reads Home Assistant's
  in-memory state directly (not the browser), the backend computation
  itself is very likely fine; a plain browser hard-refresh not fixing it
  points at something below the browser cache layer for however the
  dashboard is actually being viewed (frontend service worker/PWA cache,
  a Companion App WebView on a tablet - "Ctrl+Shift+R" doesn't apply
  there at all, or a caching reverse proxy) - unresolved, needs to know
  which device/app is showing the stale value to pin down further.

## [0.9.11] - 2026-08-08

### Changed

- `dashboard_test.yaml` / `dashboard_alina.yaml` restructured into a whole
  dashboard with **two views/tabs** instead of one flat card list: a simple
  day-to-day tab (confirm pill, log period, cycle day/next period,
  symptoms, calendar) and an "Admin" tab with everything else (PMS window,
  supporters, pack start date correction, test notification, pause switch,
  both calendars) - the single flat list had grown to ~20 cards/rows and
  was reported as genuinely hard for a non-technical cycle owner to use.
  PMS stays off the simple tab on purpose (see binary_sensor.py - it's a
  supporter-facing signal, not something to surface to the cycle owner
  about themselves). Setup changed accordingly: this now needs the
  dashboard-level **"Raw configuration editor"** (handles multiple
  `views:`), not the single-view YAML editor used by older versions of
  this file.

### Fixed nothing, but investigated

- Reported "cycle day shows 98 / next period shows -69" while phase/
  fertility looked correct: live-queried the actual entity states via the
  Home Assistant MCP connector (bypasses any dashboard/frontend caching)
  and got `cycle_day: 12`, `next_period: 17` - matching what the code
  computes from the logged dates. `next_period` in particular can
  structurally never be negative (`days_until_next_period()`'s loop only
  ever advances `candidate` until it's `>= today`), which rules out a
  current backend bug outright - the dashboard was showing a stale
  browser-cached value, not a live one. No code change needed; a hard
  refresh (Ctrl+Shift+R) should clear it.

## [0.9.10] - 2026-08-08

### Added

- `button.*_test_notification` - fires `notifications.async_notify_owner()`
  directly, bypassing every bit of the reminder/escalation timing logic
  (reminder_time, grace period, pause state, the 15-minute tick). Isolates
  "the notify pipeline itself is broken" from "it's just not the right
  moment yet" - both look identical from "nothing arrived on my phone",
  which is exactly the report that prompted this (owner confirmed
  `owner_notify_device` is set, no notification the previous evening).
  Also drops a `persistent_notification` reporting whether
  `owner_notify_device` was even configured, since a bad/missing notify
  target otherwise fails silently on the push side by design (one
  supporter's bad target shouldn't block anything else - see
  notifications.py).

## [0.9.9] - 2026-08-07

### Changed

- Replaced `button.*_start_new_pack` (v0.9.5, today-only) with
  `date.*_pack_start_date` (date.py) - a settable date entity, same pattern
  as `date.*_last_period_start`: picking a date *is* the action (activates
  tracking + sets `pack_start_date`, via the same `async_start_new_pack()`),
  backdating included, no separate button needed for "today" vs. a service
  call for "any other day". This is meant to make the one-time setup step
  clearer: set this once (or press `button.*_confirm_pill_taken`, which
  auto-activates with today, v0.9.7) and the rest - pill day vs. pause day,
  restock timing, calendar pause blocks, daily reminders - already computes
  itself every cycle from that single date, nothing here needs repeating.
  `perioder.start_new_pack` (the service) is unchanged.

## [0.9.8] - 2026-08-07

### Fixed

- **Critical**: every service/button that relied on `date.today()` as a
  default (`log_period_start`, `log_pill_taken`, `start_new_pack`, and the
  `>` future-date guards in `log_period_end`) failed with
  `AttributeError: module 'custom_components.perioder.date' has no
  attribute 'today'` as soon as the integration's own `date` platform
  (`date.py`) got loaded. Root cause: `__init__.py` IS the package's own
  module namespace, and Python's import machinery binds any submodule it
  imports (`custom_components.perioder.date`, the Platform.DATE entity
  file) as an attribute of that same name on the parent package - silently
  overwriting the `date` name `__init__.py` had bound to `datetime.date` at
  import time via `from datetime import date`. Fixed by aliasing the import
  (`from datetime import date as dt_date, ...`) and updating every call
  site - `__init__.py` no longer keeps a `date` name around for the
  platform import to clobber. Only `__init__.py` was affected; every other
  module (`calendar.py`, `sensor.py`, `storage.py`, etc.) has its own
  separate namespace and was never at risk.

### Changed

- Dashboards (`dashboard_test.yaml`, and the personal, gitignored
  `dashboard_*.yaml` copies) swap the third-party `atomic-calendar-revive`
  card (v0.9.3) for the built-in `type: calendar` card with
  `initial_view: dayGridMonth` plus a `card_mod` style setting `min-height`
  on `ha-card` - confirmed live 2026-08-07 that this combination (unlike
  the plain `card_mod` attempt in v0.9.2) actually fixes the month-grid
  clipping, so the integration needs only the common `card-mod` HACS
  frontend module instead of a whole extra calendar card.

## [0.9.7] - 2026-08-07

### Fixed

- `button.*_confirm_pill_taken` (and `perioder.log_pill_taken`) only ever
  wrote to `pill_log` and never touched `active`/`pack_start_date` - so
  confirming doses while contraception tracking had never been started left
  `binary_sensor.*_contraception_active` stuck `off` next to real, logged
  pill confirmations, with no obvious reason why. `storage.py`'s
  `async_log_pill_taken()` now auto-activates on first confirmation
  (`pack_start_date` = that day, if none was ever set), or just resumes in
  place if a pack already existed but tracking was paused.
  `button.*_start_new_pack` (v0.9.5) stays around for explicitly
  (re)setting/backdating the pack start date.

### Changed

- `dashboard_test.yaml` / `lovelace_example.yaml`: entity IDs switched from
  the `test_*` slug to `alina_*` (cycle owner named "Alina"), and
  `dashboard_test.yaml` now includes `button.alina_start_new_pack` (added in
  v0.9.5, wasn't on the dashboard until now) plus a PMS shared-calendar
  category mention.

## [0.9.6] - 2026-08-07

### Fixed

- The "pack running low" restock notification's once-per-pack dedup key was
  the stored `contraception.pack_start_date`, which never changes once set -
  `day_in_pack()` wraps to the next pack automatically via modulo, on
  purpose, precisely so nobody has to press anything each cycle. That meant
  the restock notice only ever fired once, ever, for the very first pack,
  and silently never again for any later automatic cycle. Added
  `pill_math.current_pack_start()` - the start date of the cycle `today`
  actually falls in - and switched the dedup key to that instead, so the
  notification now re-arms every cycle exactly like the pill day/pause day
  math already does. `button.*_start_new_pack` (v0.9.5) remains a one-time
  activation / manual-correction action, not something meant to be pressed
  every cycle.

## [0.9.5] - 2026-08-07

### Added

- `button.*_start_new_pack` - one tap activates contraception tracking with
  today as `pack_start_date` (`storage.py`'s `async_start_new_pack()`, same
  as `perioder.start_new_pack` with no `date`). Root cause for
  `binary_sensor.*_contraception_active` sitting "off with no obvious
  reason": tracking is `inactive` by default and, before this button,
  turning it on required calling `perioder.start_new_pack` via Developer
  Tools > Actions - `dashboard_test.yaml` even calls this out in its own
  instructions, but there was no button for it, only the service.

## [0.9.4] - 2026-08-07

### Fixed

- `mobile_app_notification_action` listener in `__init__.py` is now decorated
  with `@callback` instead of being a bare lambda. An undecorated listener is
  dispatched by the event bus via a worker thread, and calling
  `hass.async_create_task()` from there triggered HA's
  "calls hass.async_create_task from a thread other than the event loop"
  frame-helper warning every time a reminder/escalation notification action
  button ("Vzal(a) jsem" / "Odložit") was tapped.
- Both calendar entities (`cycle_calendar` and `shared_calendar`) never
  generated a PMS block - `_period_and_fertile_blocks()` only ever emitted
  "period"/"fertile", even though `pms_window_days` and
  `binary_sensor.*_pms_active` already existed. In the shared calendar this
  meant the generic "Citlivé období" block was always exactly the period
  dates (the "PMS window" category in `shared_calendar_categories` had no
  block type behind it at all). Added a `pms` block - `cm.pms_window()`
  applied per-cycle, same window the binary sensor uses - to both calendar
  entities. **Existing entries keep their current `shared_calendar_categories`
  selection - add "PMS okno" via Options Flow > Upravit nastavení if you want
  it to actually show up.**

## [0.9.3] - 2026-07-29

Second attempt at the calendar-card fix - `card-mod` (v0.9.2) didn't work
for the user, so this replaces the built-in calendar card with a
third-party one instead of fighting the built-in one's CSS.

### Changed

- `dashboard_test.yaml`'s two calendar cards are now
  `custom:atomic-calendar-revive` (HACS, actively maintained -
  [totaldebug/atomic-calendar-revive](https://github.com/totaldebug/atomic-calendar-revive),
  654 stars, latest release v10.3.1) instead of the built-in `type:
  calendar`. It takes any `calendar.*` entity the same way the built-in
  card does (`entities: [{entity: calendar.test_cycle_calendar}]`) - it's
  documented around Google Calendar/CalDav but the config just points at a
  standard HA calendar-domain entity, same API either way. Configured with
  `defaultMode: Calendar` (month grid, not the event-list mode) and an
  explicit `cardHeight` (700px / 500px) - this card has a real height
  option, unlike the built-in one, which was the actual missing piece.
  Requires installing it via HACS > Frontend first (documented in the new
  setup step 2). This is the one non-native-HA piece of the whole test
  dashboard; everything else stays plain HA cards/entities.

### Notes

- Not yet verified live - confirmed via the project's GitHub page and docs
  that it's maintained and takes a plain entity_id, but the actual
  clipping fix (`cardHeight`) hasn't been checked against a running
  instance.

## [0.9.2] - 2026-07-29

Reverts the v0.9.1 fix - user rejected `listWeek` as unusable, wants the
month grid kept.

### Changed

- `dashboard_test.yaml` calendar cards back to the default month grid
  (removed `initial_view: listWeek`), now paired with a `card_mod` block
  (`ha-full-calendar { min-height: ...px; }`) to force taller rows instead
  of switching views. Requires the **card-mod** HACS frontend resource to
  have any effect - if it's not installed, the `card_mod` key is just
  silently ignored (no error, but no fix either). Not verified live - the
  exact internal element/class HA's calendar card exposes can differ by
  frontend version; if `min-height` has no visible effect, inspect the
  card in the browser's DevTools to find the right selector for that HA
  version.

## [0.9.1] - 2026-07-29

Dashboard-only fix, found live: no integration code changed.

### Fixed

- **`dashboard_test.yaml` calendar cards clipped multi-day event bars.**
  HA's built-in calendar card's default month grid (`dayGridMonth`) has a
  fixed row height with no config option to make it taller; in a narrower
  dashboard column, a multi-day block's label/bar can render below the
  visible area of its cell - so a real, correctly-computed period could be
  sitting right there in the data and still be invisible on screen. Not a
  data/logic bug (verified: `_period_and_fertile_blocks()` generates the
  right dates) - a Lovelace layout limitation. Both `cycle_calendar` and
  `shared_calendar` cards now set `initial_view: listWeek` (events as a
  list, no grid cells to clip). A commented-out `card-mod` snippet is left
  in the file for anyone who'd rather keep the month grid and just force it
  taller instead (requires the card-mod HACS frontend addon).

## [0.9.0] - 2026-07-29

Second user-requested feature after live testing: the calendar's period
block can now reflect the real, confirmed span of a period instead of only
the `period_duration` estimate.

### Added

- **`date.*_last_period_end`** - optional, settable date entity: the real
  last day of bleeding for the current period, inclusive. `perioder.log_period_end`
  is the matching service. Validated the same way as `last_period_start`
  (can't be in the future) plus one more rule: can't be before the logged
  start. Automatically reset back to unset every time a new
  `log_period_start` happens - it's a per-cycle fact, same reasoning as the
  M7 `pms_override` reset.
- **`cycle_calendar` / `shared_calendar`**: the period block for the
  *current* cycle now uses the real start-to-end span (labeled "Perioda
  (potvrzený konec)" on the detailed calendar) once `last_period_end` is
  logged, instead of always assuming exactly `period_duration` days. Every
  other period block - past or future, still only predicted - is
  unaffected; only the one cycle matching `last_period_start` exactly can
  be overridden, and only if the confirmed end date isn't before its start
  (a stale/bad value is silently ignored rather than corrupting the block).

### Notes

- Verified via a standalone re-implementation of `_period_and_fertile_blocks()`'s
  date arithmetic (same method used for the M3 calendar logic and the M4
  notification engine) - covers: no real end (unchanged predicted
  behavior), real end shorter than `period_duration`, real end longer,
  other cycles staying untouched, and a bad (pre-start) real end being
  ignored. Not yet checked against a real Home Assistant calendar view.

## [0.8.0] - 2026-07-29

First user-requested feature batch after live testing began: a real pill
stock count, and actionable buttons on the contraception notifications.

### Added

- **`number.*_pills_in_stock`** - a settable count of how many tablets are
  physically at home. `perioder.log_pill_taken` (and the "Confirm pill
  taken" button) now decrements it by one automatically the first time a
  given date is confirmed - re-confirming the same date again (e.g. a
  double tap), or confirming a date already logged as "taken", does not
  decrement a second time; a date previously logged "missed" and then
  confirmed late still decrements once, since that tablet genuinely came out
  of stock. `perioder.set_pills_in_stock` sets it directly (after a
  purchase, or to correct drift) and re-arms the low-stock warning below.
  Never goes negative - clamped at 0.
- **Low-stock warning**, driven by the real count above: once
  `pills_in_stock` drops to or below `low_stock_threshold` (new setting,
  default 5), the owner and supporters subscribed to
  `contraception_restock` are notified once, and not again until the count
  is set back above the threshold via `perioder.set_pills_in_stock` /
  the number entity. This is a deliberately separate signal from the
  existing "pack running low" notification (M4): that one is about the
  *current pack*'s active days running out (time to open the next one);
  this one is about the *physical supply at home* (is there actually a next
  pack, or is it time to go buy more) - the two can and do fire
  independently.
- **Actionable push notification buttons**: the owner's daily reminder and
  every escalation nag now carry two buttons - "Vzal(a) jsem" (confirms
  today's dose, same as the button/service) and "Odložit" (postpones the
  nag by `escalation_repeat_minutes`, without marking anything taken or
  missed). Implemented via `notify.send_message`'s `data.actions` field and
  a single shared `mobile_app_notification_action` event listener
  (registered once per Home Assistant instance, not per cycle owner - the
  event itself carries no config_entry_id, so the action identifiers are
  suffixed with it instead, see `notifications.pill_actions()`). Supporter
  notifications are unchanged - a supporter still can't confirm someone
  else's dose, only the cycle owner's own reminder gets action buttons.
- `perioder.set_pills_in_stock` service, and `low_stock_threshold` added to
  `perioder.update_settings` / Config+Options Flow.

### Notes

- Verification for this release is standalone logic simulation only (see
  `/tmp/sim_stock.py` during development, not committed) - the stock
  decrement guard, the notify-once/re-arm low-stock logic, and the snooze
  window were all checked against a plain-Python re-implementation of the
  real logic, the same way the M4 escalation engine was. None of this has
  been exercised against a real Home Assistant instance or an actual mobile
  app push notification yet - please report back once you've tried the
  "Vzal(a) jsem"/"Odložit" buttons live, especially whether the actions show
  up at all (this depends on your Home Assistant Companion app version).
- `storage.py`/`__init__.py` import Home Assistant, so (like the rest of the
  notification engine) none of this new logic is covered by the automated
  `pytest` suite - only `cycle_math.py`/`pill_math.py` are.

## [0.7.0] - 2026-07-29

M7 (partial) - tests, a real bug found while reviewing edge cases, and
documentation. Screenshots and a couple of other M7 items are still open -
see Notes.

### Fixed

- **PMS override didn't reset between cycles.** `perioder.set_pms_override`
  (and the matching `select` entity) is documented as a *per-cycle* manual
  override (ANALYZA-A-ROADMAP.md section 2.2 - "protože to nemusí platit
  každý měsíc stejně"), but `storage.async_set_last_period_start()` never
  actually cleared it: forcing the PMS window on/off for one cycle would
  silently carry over into every future cycle until someone remembered to
  set it back to "auto" by hand. Logging a new period start now resets
  `pms_override` to `None` (automatic) - found while writing the "PMS
  override across cycles" edge case from the M7 checklist, not reported by
  a user.

### Added

- `tests/test_cycle_math.py`, `tests/test_pill_math.py` - 26 unit tests
  covering both pure math modules: every cycle day maps to exactly one
  phase (no gaps), fertility/PMS window boundaries, the manual PMS
  override, and the M7 edge cases specifically - changing regimen_type
  (pack_size/pause_days) mid-pack, deactivating and reactivating
  contraception tracking, and backdating a confirmation.
  `tests/conftest.py` loads `cycle_math.py`/`pill_math.py`/`const.py`
  directly by file path rather than importing the integration package
  normally, since the normal path runs `__init__.py`, which needs Home
  Assistant - these two modules are pure Python by design specifically so
  they don't need it for testing.
- `.github/workflows/test.yaml`: runs `pytest tests/` on every push/PR.
- README: a "The model: cycle owner, supporter, administrator" section
  explaining the three roles and how they relate (was previously only in
  `ANALYZA-A-ROADMAP.md`), a "Running the tests" section, and a "Known
  gaps" section consolidating what's honestly still missing.

### Notes

- **Not done in this release, from the M7 checklist**: dashboard
  screenshots in the README (nothing to capture from - no running Home
  Assistant instance available while developing this), and the "reject a
  future date" edge case is enforced at the entity/service layer
  (`date.py`, `__init__.py`'s three date-accepting services all raise
  `ValueError`) rather than in `pill_math.py` itself, so it's verified by
  code inspection here, not a new automated test.
- Given the PMS-override bug above, this is a good moment to say plainly:
  this project's tests cover the pure math modules only. Config flow,
  entities, services, and the notification engine are still verified by
  standalone logic simulations and manual testing, not automated tests -
  if you find something else that doesn't match its documentation, that's
  exactly the kind of gap this release's process was meant to start
  closing.

## [0.6.0] - 2026-07-29

M6 - blueprints. These are optional automation blueprints on top of the
integration, not code inside `custom_components/perioder/` - nothing in the
integration itself changed in this release.

### Added

- `blueprints/automation/perioder/period_pms_lighting_scene.yaml`:
  activates a chosen scene while a period or PMS window is active, restores
  a normal scene once both end.
- `blueprints/automation/perioder/contraception_period_shopping_list.yaml`:
  adds an item to a to-do list when the contraception pack is running low
  and/or the next period is coming up soon.
- `blueprints/automation/perioder/heating_pad_reminder.yaml`: notifies (and
  optionally switches on a heating pad) when a period starts.
- `BLUEPRINTS.md`: import instructions (Settings > Automations & Scenes >
  Blueprints > Import Blueprint with each file's GitHub URL) and what each
  one does - same mechanism as `BLUEPRINTS.md` in the
  [cyclist](https://github.com/ringleader/cyclist) integration this
  project took inspiration from.

### Notes

- All three blueprints were checked for internal consistency (every
  `!input` reference in the automation body matches a declared blueprint
  input, and vice versa) via a small script parsing the YAML with a stub
  `!input` tag handler - not by importing them into a running Home
  Assistant instance. Please report back after testing tonight if an
  import or an automation built from one doesn't behave as described.

## [0.5.0] - 2026-07-29

M5 - symptoms, shared calendar, dashboard. Closes out every M1-M5 milestone
on the roadmap; M6 (blueprints) and M7 (tests/docs/polish) remain before v1.0.0.

### Added

- `perioder.log_symptom` service (finally registered - `storage.py` has had
  `async_log_symptom`/`symptoms`/`symptom_log` since v0.1.0, but nothing
  ever called the service in `__init__.py` until now) and one
  `button.log_symptom_<symptom>` per entry in `const.SYMPTOMS` (cramps,
  headache, low_energy, mood_change) for one-tap logging from the dashboard
  - the "rychlé akce ... log symptomu" item from
  ANALYZA-A-ROADMAP.md section 2.9.
- `sensor.last_symptom`: which symptom was logged most recently and when
  (`logged_at`, `log_entry_count` attributes) - enough for a history graph
  card or just a glance at the dashboard.
- `perioder.export_symptom_log` service: writes the full symptom history to
  a CSV file under Home Assistant's `www/` folder (downloadable at
  `/local/<filename>`) and creates a persistent notification with the
  resulting path - for a gynecologist consultation, per section 2.4.
- `calendar.shared_calendar`: a second calendar entity per cycle owner with
  generic "Citlivé období" blocks and no detail (no period/fertile/pause
  distinction, no pill data at all) - for exporting into a shared family
  calendar (ANALYZA-A-ROADMAP.md section 2.7). New `shared_calendar_categories`
  setting controls which block *types* (period/fertile/pause) show up at
  all; defaults to just `period`. `calendar.py`'s block-generation functions
  were refactored to module-level pure functions so both calendars (and the
  detailed one from v0.3.0) share the exact same date math.
- `sensor.supporters`: supporter count, with each supporter's device/categories/
  detail_level as an attribute - since supporters are config entry options,
  not entities themselves, this is what lets a dashboard markdown card show
  a "supporters overview" (section 2.9) via `state_attr(...)`.
- `dashboard_test.yaml`: symptom quick-action buttons, a supporters overview
  markdown card, and the shared calendar card.

### Fixed

- `perioder.update_settings` (added in v0.3.0) and its Options Flow
  equivalent (extended in v0.4.0) had drifted apart: the four M4 notification
  settings (`owner_notify_device`, `escalation_grace_minutes`,
  `escalation_repeat_minutes`, `escalation_max_count`, `restock_days_before`)
  were only ever addable via Options Flow, not via the service - an oversight
  from v0.4.0, caught while adding `shared_calendar_categories` to both
  places for this release. `update_settings` now covers every setting
  Options Flow does.

## [0.4.0] - 2026-07-29

M4 - notification engine. This is the original motivating problem for the
whole project: a real daily contraception reminder with escalation,
replacing a dumb daily alarm, plus the supporter side of the notification
model designed all the way back in section 2.5 of `ANALYZA-A-ROADMAP.md`.

### Added

- `notifications.py`: dispatch helpers that resolve a `device_id` (picked
  via `DeviceSelector(integration="mobile_app")`, same as supporters
  already used) to that device's `notify` entity and call the generic
  `notify.send_message` action - the modern (2024.10+) notify-entity
  pattern. `async_notify_owner()` targets the new `owner_notify_device`
  setting; `async_notify_supporters()` targets every supporter subscribed
  to a given category, at their own `detail_level`. A device that can't be
  resolved to a notify entity logs a warning instead of failing anything
  else.
- New settings: `owner_notify_device` (optional - the cycle owner's own
  device for the daily reminder), `escalation_grace_minutes` (default 60,
  replaces the value that was hardcoded in v0.2.0/v0.3.0),
  `escalation_repeat_minutes` (default 30), `escalation_max_count` (default
  3), `restock_days_before` (default 3). All editable via Options Flow or
  `perioder.update_settings`.
- The 15-minute tick (already used for `request_refresh()`) now also runs
  `_async_check_contraception_notifications()`:
  - Sends the daily reminder to `owner_notify_device` once `reminder_time`
    has passed for a still-unconfirmed pill day.
  - After `escalation_grace_minutes` with no confirmation, calls
    `perioder.log_pill_missed` for real (this existed in storage.py since
    v0.2.0 but nothing ever called it), notifies the owner, and notifies
    every supporter subscribed to the `missed_dose` category - with a note
    appended if today is also in the fertile window (the "vynechaná dávka
    → propojení s fertilním oknem" item from the roadmap's M2/M3 section
    2.3).
  - Keeps re-notifying the owner only (not supporters again) every
    `escalation_repeat_minutes`, up to `escalation_max_count` times.
  - Confirming the dose (taken) at any point stops all of the above for
    that day - only an actual "taken" status ends it, not just any pill_log
    entry (see Fixed below).
  - Separately, once the pack has `restock_days_before` or fewer active
    pill days left, notifies supporters subscribed to
    `contraception_restock` once per pack.
  - Tick granularity is 15 minutes, so this isn't exact-time - fine for a
    daily reminder, but `escalation_repeat_minutes` shorter than ~15 has no
    extra effect.
- `switch.pause_notifications` + `perioder.pause_notifications` service:
  mute everything above (owner reminder/escalation and all supporter
  categories) without losing any cycle/contraception data.

### Fixed

- Caught during testing of the tick logic (standalone simulation, not live
  HA - see Notes): the first draft stopped the reminder/escalation flow
  entirely as soon as *any* `pill_log` entry existed for today, including
  one just created by the "missed" branch itself - so escalation fired
  once and then silently never repeated, no matter how long it went
  unconfirmed. Fixed to only stop on a `"taken"` status; a `"missed"` entry
  now correctly keeps escalating up to `escalation_max_count`.

### Changed

- `sensor.contraception_status` now uses the configurable
  `escalation_grace_minutes` setting instead of a hardcoded 60-minute grace
  period, so the sensor and the notification engine always agree on what
  "missed" means.
- `hacs.json`'s minimum Home Assistant version raised from `2024.6.0` to
  `2024.10.0` - the notify-entity platform (`notify.send_message`) this
  release's dispatch relies on landed around then. This is a reasonable
  estimate, not something verified against Home Assistant's own release
  notes for the exact version.

### Notes

- **Scope, deliberately**: only `missed_dose` and `contraception_restock`
  fire as supporter notifications in this release. `pms`, `period`, and
  `fertility` as their own *transition-triggered* supporter notifications
  (e.g. "PMS window just started", "period starting in 2 days") are not
  wired up yet - the category subscriptions have existed since v0.1.1 and
  the dispatch engine now exists to support them, but building all five at
  once risked doing each one less carefully. Left as an explicit follow-up
  on the roadmap.
- **Not independently verified against a live Home Assistant instance or a
  real mobile_app device** - only the pure decision logic (when to remind,
  when to escalate, when to stop, restock timing) was verified via a
  standalone simulation outside Home Assistant (same approach used for
  `cycle_math.py`/`pill_math.py`/`calendar.py`'s date arithmetic). The
  device_id → notify entity resolution and the actual `notify.send_message`
  call are new, HA-coupled code paths that haven't been exercised against
  a running instance - please report if a configured `owner_notify_device`
  or supporter doesn't actually receive anything.

## [0.3.0] - 2026-07-29

M3 completed (except the notification-facing pieces, deferred to M4) -
`calendar.py` and `perioder.update_settings`.

### Added

- `calendar.cycle_calendar` (one per cycle owner): predicted period blocks
  and fertile-window blocks projected both forward and backward from
  `last_period_start` to cover whatever range Home Assistant queries, plus
  predicted pack-pause blocks when the regimen has pause days. On top of the
  predictions, every *logged* `pill_log` entry (taken/missed) shows up as
  its own single-day event, with the confirmation delay vs. `reminder_time`
  in the description - directly the "see which dates the pill was actually
  taken, and how delayed" idea noted in `ANALYZA-A-ROADMAP.md` section 2.1
  on 2026-07-29. Deliberately does not invent an event for every
  future/unlogged pill day, to avoid a wall of one-event-per-day noise.
- `perioder.update_settings` service: change one or more settings
  (cycle_length, period_duration, goal, pms_window_days, regimen_type,
  pack_size, pause_days, reminder_time) for a cycle owner without going
  through Options Flow - only the fields provided are changed. Applies
  immediately without a reload: sensors already read settings straight from
  the config entry on every access (see settings.py), and
  `async_update_entry` mutates that same entry object in place.
- `dashboard_test.yaml` now includes a calendar card.

### Changed

- **Storage schema**: `pill_log` entries changed from a plain
  `"taken"`/`"missed"` string to `{"status": ..., "logged_at": <isoformat
  datetime or None>}`, so the actual confirmation time is available (needed
  for the calendar's delay display). Existing v0.2.0 data is normalized to
  the new shape automatically on load - no manual migration needed, no data
  lost (old entries just get `logged_at: None`, so they won't show a delay
  figure, only the taken/missed marker).
- `pill_math.pill_status()` updated for the new `pill_log` shape; added
  `pill_math.delay_minutes()`.
- `sensor.contraception_status` now exposes `logged_at`/`delay_minutes` as
  extra state attributes when today's dose has been confirmed.

## [0.2.0] - 2026-07-29

M2 - contraception core. First release that does something with contraception
data beyond storing it: pack-day status, a one-tap "confirm taken" button,
and the matching services. This was the original motivating problem for the
whole project (replacing a dumb daily alarm) - see `ANALYZA-A-ROADMAP.md`.

### Added

- `pill_math.py` - pure pack-day math, no Home Assistant dependencies (same
  pattern as `cycle_math.py`): `day_in_pack`, `is_pill_day`,
  `days_until_pack_ends`, and `pill_status` (today's status: `inactive` /
  `paused` / `pending` / `taken` / `missed`, the last one based on
  `reminder_time` + a grace period, default 60 minutes). Verified standalone
  against a 21/7 regimen: pill days, pause days, cycle wraparound, and all
  five statuses.
- `sensor.contraception_status` and `sensor.pack_days_remaining`.
- `binary_sensor.contraception_active` and `binary_sensor.pill_taken_today`.
- `button.confirm_pill_taken` - one tap logs today's dose as taken; calls
  the same storage method as the new service below.
- Services: `perioder.log_pill_taken` (optional date, for backdating),
  `perioder.start_new_pack` (optional date), `perioder.set_contraception_active`.
- `dashboard_test.yaml` and `lovelace_example.yaml`/README updated with the
  new entities and a one-time `start_new_pack` call to begin testing.

### Notes

- The daily reminder + escalation notification (also listed under M2 on the
  roadmap) is deferred to M4, where it's built together with the supporter
  notification engine - both need the same "send + track an actionable
  notification" plumbing, and there's no owner-facing notify target
  configured yet to build it against. Today's status is fully computable
  and visible on the dashboard/Developer Tools without it; only the *push
  notification* is still manual for now.
- `pack_size`/`pause_days` are the actual source of truth for the math
  regardless of which `regimen_type` label is picked in Config/Options Flow
  - all three built-in regimens just pre-fill those two numbers in the form.
  Not a new issue introduced here, just documented while implementing
  `pill_math.py` against the existing `settings.py`.

## [0.1.5] - 2026-07-29

Bugfix release: v0.1.4 fixed the *object ID* part but dropped the device
name prefix - entities came back as `binary_sensor.pms_active` instead of
`binary_sensor.test_pms_active` (confirmed live).

### Fixed

- v0.1.4 pinned `self.entity_id` to a fixed string like
  `"binary_sensor.pms_active"`, with no reference to the device/entry name.
  That value becomes `internal_integration_suggested_object_id` and is used
  *as-is* by the entity registry - unlike the normal `has_entity_name`
  auto-naming path, it does **not** get the device name prepended. Since
  every cycle owner is a separate config entry/device, this would also have
  caused an ID collision the moment a second owner was added (both wanting
  plain `pms_active`).
- All 4 platforms now build the entity_id from the device name themselves:
  `self.entity_id = f"{domain}.{slugify(entry.title)}_{key}"` (e.g. entry
  titled "Test" -> `binary_sensor.test_pms_active`,
  `date.test_last_period_start`). This restores the per-owner prefix
  `dashboard_test.yaml` already expects, and keeps IDs distinct when
  multiple cycle owners exist.
- `dashboard_test.yaml` version references updated to v0.1.5.

### Notes

- As with v0.1.4, existing wrongly-named entities from a live instance
  won't rename themselves - delete and recreate the integration to pick up
  the corrected IDs.

## [0.1.4] - 2026-07-29

Bugfix release: v0.1.3 did not actually fix anything. Confirmed live - after
upgrading to v0.1.3, restarting HA, and deleting/recreating the integration,
Developer Tools > States still showed `binary_sensor.test_pms_window`
instead of `binary_sensor.test_pms_active` (and the date entity was still
wrong too).

### Fixed

- v0.1.3's fix (`self._attr_suggested_object_id = key`) set an attribute
  that doesn't exist on Home Assistant's `Entity` class - `suggested_object_id`
  is a **read-only property**, not a settable `_attr_*` field. HA silently
  ignored it; nothing changed. Verified directly against Home Assistant core
  source (`homeassistant/helpers/entity.py`,
  `homeassistant/helpers/entity_platform.py`, `dev` branch).
- Real mechanism, now confirmed by tracing `entity_platform.py`'s
  registration code (`_async_derive_object_ids`, lines ~1273-1306): an
  entity can pin its object ID by setting `self.entity_id` directly to a
  full `"<domain>.<object_id>"` string *before* it's added. The platform
  parses it with `split_entity_id()` into
  `internal_integration_suggested_object_id`, which takes priority over the
  (display-name-derived) `suggested_object_id` property when the entity
  registry picks the final ID. All 4 platforms now do this:
  `sensor.py`/`binary_sensor.py` set `self.entity_id = f"{domain}.{key}"` in
  the shared base class `__init__`; `date.py` and `select.py` set it
  directly (`"date.last_period_start"`, `"select.pms_override"`). The
  fabricated `_attr_suggested_object_id` lines are removed everywhere.
- `dashboard_test.yaml` version references updated to v0.1.4.

### Notes

- This is now verified against actual HA core source, not inferred from
  behavior - the fix should hold going forward without another round of
  guessing.
- Existing wrongly-named entities in a live instance (e.g.
  `binary_sensor.test_pms_window`) won't rename themselves - delete and
  recreate the integration (or manually rename the entity ID in its entity
  settings) to get the corrected IDs.

## [0.1.3] - 2026-07-29

Bugfix release: two entities got the wrong `entity_id`.

### Fixed

- `binary_sensor.<name>_pms_active` and `date.<name>_last_period_start`
  didn't exist under the IDs `dashboard_test.yaml` expected - confirmed live
  ("Entity not found") after the v0.1.2 dashboard fix started actually
  rendering. Root cause: with `has_entity_name = True` and no explicit
  object ID, Home Assistant derives `entity_id` from the entity's
  *translated display name*, not from its internal key/translation_key. Two
  entities had a display name that didn't slug-match their key (`pms_active`
  displayed as "PMS window" -> `..._pms_window`; `last_period_start`
  displayed as "Log period start" -> `..._log_period_start`); the other four
  happened to match by coincidence.
- Every entity in `sensor.py`, `binary_sensor.py`, `date.py`, and `select.py`
  now sets `_attr_suggested_object_id` explicitly to its internal key, so
  `entity_id` is pinned regardless of display name or future translation
  changes - not just a fix for these two, but a fix for this whole class of
  bug going forward.
- `dashboard_test.yaml`'s markdown card text updated to reference this
  version.

## [0.1.2] - 2026-07-29

Bugfix release for `dashboard_test.yaml` - the file didn't render.

### Fixed

- `dashboard_test.yaml` was wrapped in a top-level `title:`/`views:` structure,
  which is the format for a whole-dashboard raw editor. Home Assistant's
  per-view "Edit in YAML" editor (the one these setup instructions actually
  point to) expects a single view's own keys (`title`, `path`, `cards`) at
  the root instead - pasting the old file left `views:` unrecognized and HA
  silently defaulted the view to an empty `cards: []`, producing a blank
  page. The file now matches the per-view editor's expected structure.
- Documented a simpler zero-YAML alternative in the file's header: Settings
  > Devices & Services > Perioder > (device) > "Add to dashboard" builds an
  entities card from every entity on the device automatically. A Perioder
  entry showing up directly in the generic "Add Card" search dialog would
  need a custom Lovelace card/strategy (frontend JS) - out of scope until
  v2.0.0 (see `ANALYZA-A-ROADMAP.md`).

### Notes

- GitHub repository "description" and "topics" (HACS Action's repository
  check) are GitHub metadata, not files in this repo - set them under the
  repository's "About" section on GitHub. No code change can fix this.

## [0.1.1] - 2026-07-29

Bugfix release. v0.1.0 never actually reached a working state - installing it
and opening "Configure" would crash, and settings could silently desync - so
none of this is a behavior change from a user's point of view, just v0.1.0
becoming what it was meant to be.

### Fixed

- Options Flow ("Configure" on the integration) crashed with
  `AttributeError: property 'config_entry' of 'PerioderOptionsFlow' object has
  no setter`. Home Assistant made `self.config_entry = config_entry` in
  `OptionsFlow.__init__` a hard error as of 2025.12 (previously just a
  deprecation warning) - confirmed against a live HA 2026.7.3 instance.
  `config_flow.py` now uses `OptionsFlowWithReload` with no manual assignment;
  `async_get_options_flow` returns `PerioderOptionsFlow()` with no arguments,
  matching the current Home Assistant developer docs.
- Settings and supporters were stored in two places at once - the config
  entry's `data`/`options` *and* the runtime `Store` - with nothing keeping
  them in sync, so an edit made via Options Flow could silently diverge from
  what the sensors actually read. New `settings.py` reads settings and
  supporters straight from the config entry (the single source of truth);
  `storage.py` now only holds runtime state that changes between config
  edits: `last_period_start`, `pms_override`, `contraception`, `symptoms`.
- The HACS Action's brand check failed (repository not listed in
  home-assistant/brands, no local brand assets either). Added
  `custom_components/perioder/brand/icon.png` (and a copy at `brand/icon.png`)
  so the check passes locally.

### Added

- Date entity (`date.<name>_last_period_start`): setting it logs/backdates
  the period start directly from the dashboard - no external
  `input_datetime` helper needed. Reads and writes the same storage as
  `perioder.log_period_start`.
- Select entity (`select.<name>_pms_override`): auto / active / inactive,
  applies immediately - no external helper/script needed. Reads and writes
  the same storage as `perioder.set_pms_override`.
- `dashboard_test.yaml` now includes both entities directly, so the test
  dashboard needs nothing beyond the integration itself and this one file.

### Changed

- `lovelace_example.yaml` and `dashboard_test.yaml` entity IDs standardized
  on the "Test" naming convention used throughout the docs (previously
  inconsistently referenced "Alina" in one draft).

## [0.1.0] - 2026-07-28

First installable release. Covers the M1 foundation plus just enough of the
cycle/PMS logic (pulled forward from later milestones) to see real numbers
on a dashboard with test data - contraception, the calendar, symptoms, and
the supporter notification engine are intentionally not in yet.

### Added

- Project skeleton: `manifest.json`, `hacs.json`, GitHub Actions for `hassfest`
  and HACS validation.
- Config flow for setting up a cycle owner: cycle length, period duration, goal
  (track / avoid / plan), PMS window length, contraception regimen type
  (21/7, 24/4, continuous, custom), daily reminder time.
- Options flow: edit all settings after setup, plus supporter management - add
  or remove a supporter, choose which notification categories they receive
  (PMS window, upcoming period, contraception restock, missed dose, fertility
  window) and at what detail level (general / detailed). Reachable only by a
  Home Assistant administrator, by design.
- Storage layer (Home Assistant `Store`) covering cycle, contraception,
  symptoms, and supporters/settings, isolated per config entry so any number
  of independent cycle owners can be tracked in one instance.
- Pure cycle/fertility/PMS math module (`cycle_math.py`), with no Home
  Assistant dependencies - verified against a 28-day reference cycle covering
  every day 1-28 with no unassigned "gap" days between phases.
- Sensors: `cycle_day`, `phase`, `fertility`, `next_period` (days until).
- Binary sensors: `period_active`, `pms_active` (honors a manual per-cycle
  override).
- Services: `perioder.log_period_start` (with optional backdating) and
  `perioder.set_pms_override` (auto / force active / force inactive) - both
  target a specific cycle owner via a config entry selector, since one HA
  instance may track several independent people.
- `lovelace_example.yaml` - a single card to paste into an existing dashboard.
- Entities refresh immediately on service calls and on a 15-minute tick, so
  the cycle day rolls over without waiting for another action.

### Notes

- Contraception logic, the calendar, symptom logging, and the supporter
  notification engine are not implemented yet - the storage fields they'll
  need already exist, ready for a future release to build on.
- `manifest.json` codeowners/documentation/issue_tracker point at
  `github.com/Michailjovic/Perioder`.
