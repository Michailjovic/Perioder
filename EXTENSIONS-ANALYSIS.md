# Perioder — Extension Analysis

**Date:** 2026-09-02 · **Baseline:** v0.10.3 · **Scope:** what to build next, and why

This document is a *forward* analysis: it looks at the code as it stands after
M10 and asks where the next unit of effort buys the most. It complements
`ANALYZA-A-ROADMAP.md` (which is the product specification and the record of
M0–M10) rather than replacing it — proposals that survive review here should
graduate into that document as numbered milestones.

Every claim below is grounded in the code at v0.10.3, with file and symbol
references. Where something is a **defect** rather than an enhancement it says
so explicitly.

---

## 1. Where the project actually stands

| | |
|---|---|
| Version | v0.10.3, working tree clean, all M10 increments committed |
| Python | ~7,350 lines across 20 modules in `custom_components/perioder/` |
| Frontend | one bundled Web Component (`perioder-calendar-card.js`), auto-registered |
| Tests | 65, across **three** modules (`pack_state`, `pill_math`, `cycle_math`) |
| Entities | 41 per cycle owner: 10 sensors, 7 calendars, 8 buttons, 4 binary sensors, 4 dates, 3 switches, 2 numbers, 2 selects, 1 time |
| Services | 14 |
| Milestones | M1–M10 code-complete |

Two things follow from that table and shape everything below.

**First: the tested fraction is the small one.** The three unit-tested modules
total roughly 880 lines. The other ~6,500 — the notification engine, the
scheduler, storage, every entity platform, all 14 service handlers, the config
flow, the action dispatcher — have no automated coverage at all. That is not a
theoretical concern: **all 16 defects found in the v0.10.2 review lived in that
untested region, and v0.10.3 was a `NameError` that reached a tagged release**
because `ast.parse()` and pytest between them never resolve a name across a
real Home Assistant import.

**Second: nothing has ever been verified live.** Every milestone from M4
onward carries an unchecked "live verification" box — M4 notifications, M6
blueprints, M8 actionable buttons, M9 calendar rendering, M10 the entire safety
net. The roadmap defines v1.0.0 as the moment of agreement that the scope is
"complete and usable". **The blocker to v1.0.0 is not missing features; it is
that the feature set has never met a real phone.** No proposal in this document
changes that, and none should be allowed to displace it.

---

## 2. Track A — Hardening what already shipped

### A1. A real Home Assistant test harness

**Problem.** `tests/conftest.py` loads pure modules by file path specifically to
avoid importing Home Assistant. That trick is what makes the existing 65 tests
fast and dependency-free — and it is also a ceiling: nothing that touches
`hass`, a config entry, an entity or a service can ever be tested. The
day-by-day cycle simulation described in the v0.10.2 review is the right idea,
but it is rebuilt by hand each time and asserts nothing permanently.

**Proposal.** Add `pytest-homeassistant-custom-component` as a dev dependency.
It supplies the `hass` fixture, `MockConfigEntry`, and the entity-registry
plumbing. The four tests worth writing first, in order of value:

1. **The notification timeline test.** Freeze time, set up an entry, and walk a
   full pack cycle day by day at each relevant hour, capturing every
   `hass.services.async_call("notify", ...)`. Assert *which* notification fires
   on *which* day at *which* local time. This single test would have caught,
   permanently: the day-1 watchdog swallowing the reminder, the five branches
   arriving at 00:00 at `critical` intensity, the stock-check off-by-one, the
   catch-up prompt repeating daily,
   the "skip ended" notice firing forever, and the long-pause message that
   was never sent at all. That is six of the sixteen v0.10.2 defects retired
   by a single test.
2. **Scheduler invariant.** After N calls to `async_request_reschedule()`,
   exactly one `async_track_point_in_time` unsub is live. This is the
   timer-leak bug, which the first review pass missed entirely.
3. **Setup / unload / reload round-trip.** Asserts no orphaned closure survives
   a reload holding a stale `PerioderData` against the same `Store` key.
4. **Entity inventory.** Every expected entity appears with the expected
   `unique_id`. Catches the whole "silently suffixed `_2`" class described in
   the README, and it fails loudly on an import that does not resolve.

**Cost/benefit.** The harness is a few hours. Test 1 is the real work — call it
a day — and it retires the manual simulation as a recurring task. Everything
else in this document is safer to attempt afterwards.

### A2. Static analysis in CI, not on a checklist

**Problem.** The v0.10.3 changelog says pyflakes was "added as a mandatory
pre-release check going forward". A check that depends on remembering to run it
has the same failure mode as the bug it is meant to catch.

**Proposal.** `ruff check` in `.github/workflows/test.yaml`, next to hassfest
and HACS validation. Ruff supersedes pyflakes, and F821 (undefined name) is
exactly the v0.10.3 bug. Roughly ten lines of YAML; permanently closes that
class.

### A3. Split `__init__.py`

**Problem.** 2,218 lines, 36 functions, 30% of the package. It holds setup and
teardown, the scheduler and `_compute_next_check_at()`, the entire notification
engine, the `mobile_app_notification_action` dispatcher, all 14 service
handlers and the debug trace. The v0.10.3 bug is a structural consequence: a
symbol added at the engine's call sites had its import updated in `sensor.py`,
`calendar.py` and `binary_sensor.py` but not in the one file where it actually
mattered — and a 2,200-line file's import block is hard to audit by eye.

**Proposal** (no behaviour change):

- `engine.py` — the check branches (contraception, cycle, drift, watchdog, catch-up)
- `scheduler.py` — `_compute_next_check_at()`, `_async_run_and_reschedule()`, the single-unsub discipline
- `actions.py` — the dispatcher and every `ACTION_*` handler. Concentrating these also makes an exhaustive prefix-collision test trivial, which is the bug that silently swallowed the "Vzala jsem, jen nepotvrdila" button
- `services.py` — the 14 handlers
- `__init__.py` — setup and unload wiring only

**Sequencing matters: do this after A1, never before.** A refactor of this size
with no test net is precisely the pattern that produced the last three
incidents.

### A4. Diagnostics platform

**Problem.** Reconstructing the August 2026 incident took live `GetLiveContext`
queries and Developer Tools archaeology, and the reconstruction is what
identified the wrong stored input.

**Proposal.** `diagnostics.py` — the HA-standard "Download diagnostics" button
on the device page, returning redacted JSON: effective settings, the full
`contraception` block including `pill_log`, every `notifications` dedup key,
`period_duration_samples`, and the current `pack_state.evaluate()` /
`assess_drift()` / `assess_watchdog()` output. Perhaps 80 lines.

**This is the best value-per-line item in the analysis** for a project that has
now needed forensic reconstruction twice.

### A5. Repairs platform for `sensor.*_attention`

**Problem.** `AttentionSensor` already computes severity-ordered blockers, but
its only surfaces are a sensor state and push notifications to a phone. The
debug trace meanwhile uses `persistent_notification` in 8 places — a standing
bell-icon badge noisy enough that `CONF_DEBUG_NOTIFICATIONS` exists to switch
it off.

**Proposal.** Map blockers onto HA's issue registry so they appear in
Settings > Repairs with a proper title and description. The drift blocker in
particular deserves a `RepairsFlow`: "pack start looks 6 days off — apply the
correction?" is the same two-button decision the push notification offers,
except reachable from an admin laptop rather than only from Alina's
notification shade. It also gives the debug trace a native home that does not
compete with real notifications.

### A6. A real storage migration path

**Problem.** `STORAGE_VERSION` has been `1` since M1 while the schema gained
roughly fifteen keys (`awaiting_restart_since`, `period_duration_samples`,
`last_period_start_source`, and the whole family of dedup keys). It works
because every read is `.get(key, default)` plus one-off backfills in
`async_load()`. But the version number now carries no information, there is
nowhere to put a transformation that is not expressible as a default, and the
defaults-everywhere pattern is exactly how `long_pause_notified_for` managed to
be declared, defaulted and read by nobody for an entire version.

**Proposal.** Bump to version 2 with an explicit `migrate_func` on the `Store`.
Add a schema test asserting the keys in `_default_contraception()` /
`_default_notifications()` match the set the code actually reads — that test
alone would have flagged the dead key. This is a prerequisite for B1.

---

## 3. Track B — Data model and privacy

### B1. Period history — the cycle side is still open-loop

**This is the largest structural item in the analysis, and it is the exact
counterpart of the work M10 already did for contraception.**

M10 fixed the pack model: it no longer trusts one date entered months ago, it
re-anchors from a confirmed act every cycle, and it has a drift detector plus a
watchdog. The cycle model has none of that. `last_period_start` is a **single
value, overwritten** on every `log_period_start` — the previous value is
destroyed. There is no `period_history`, no `cycle_length_samples`, nothing.
`cycle_length` is a configured constant, or, while contraception is active, is
derived from the pack rhythm by `effective_cycle_length()`. **Nothing ever
compares a prediction against what actually happened.**

What that costs today:

- `sensor.*_next_period` is a point estimate with no error bar, computed from a
  number that has never been validated against a single real cycle.
- The PMS window, the "period approaching" supporter heads-up, and the entire
  `fertile_window()` calculation all hang off that same unvalidated number.
- "Have her cycles been getting shorter?" and "was that period late?" are
  unanswerable — the data was overwritten.
- `assess_drift()`'s D2 signal has exactly one confirmed observation to work
  with (`last_confirmed_period_start`). With history it could compare against a
  distribution instead of a single point.

**Proposal.**

1. Add `period_history: list[{start, end?, source}]`, appended on every
   `log_period_start`. The existing `last_period_start` / `last_period_end` /
   `last_confirmed_period_start` become derived views over the head of the
   list, so nothing downstream changes on day one.
2. Backfill from the current fields during the A6 migration, so existing
   installs do not restart from zero.
3. Give `settings.effective_cycle_length()` a learned branch symmetric with the
   existing `effective_period_duration()` — mean of the last N observed
   start-to-start gaps, gated at ≥3 samples. **Only when contraception is off**:
   the pack-derived branch is correct and strictly better while it is on.
4. New attributes on `sensor.*_next_period`: observed min / max / mean gap and
   sample count, plus a predicted *range* rather than one date when variability
   is high.

**Honest limitation, stated up front.** While Alina is on 21/7 combined
contraception the "cycle" is a withdrawal bleed on the pack's schedule, so a
learned cycle length is near-constant by construction and adds little. The
value lands if contraception ever stops, and for other users of the integration
who are not on it. It is still worth building, because the history itself has
standalone value — the roadmap's own section 2.4 already promises an
exportable log for gynaecologist consultations, and that promise is currently
unkeepable for cycle data.

### B2. `symptom_log` is write-only

**Problem.** Symptoms are logged with timestamps and stored forever, and
**nothing ever reads them back** except the CSV export and a bare count in
`LastSymptomSensor`'s attributes. Roadmap 2.4 promises pattern-within-a-cycle
review, a dashboard graph, and eventually a PMS window learned from real data.
None of it exists. Meanwhile every entry already carries a timestamp, and
`last_period_start` (plus history from B1) is enough to place each one on a
cycle day.

**Proposal.** A new pure module `symptom_stats.py` — HA-free and unit-tested,
matching the existing `*_math.py` discipline — computing, per symptom, the
distribution of cycle days on which it was logged. Then:

- `sensor.*_symptom_pattern` exposing per-symptom sample counts and modal
  cycle-day windows, which finally makes the history/statistics graph card from
  M5 worth adding to the dashboard.
- **An empirical PMS window suggestion** — the closing open question in roadmap
  section 9. Offered exactly the way the drift correction is: a repair or
  notification saying "logged symptoms suggest 6 days rather than the
  configured 4 — use it?" with `[Použít]` / `[Nechat]`, **never applied
  silently**. That is the M10 principle generalised, and it is the right
  pattern for anything derived from noisy self-reported data.
- Gate the suggestion behind a real sample size (two full cycles minimum) and
  say so in the UI, rather than presenting a confident window built on four
  data points.

### B3. The CSV export writes health data to a public URL — **defect**

**This is a bug, not an enhancement, and it is the one item I would fix before
anything else in this document.**

Both `handle_export_symptom_log()` and `handle_export_pill_log()` write into
`Path(hass.config.path("www"))`. Home Assistant serves that directory at
`/local/<filename>` **with no authentication whatsoever** — that is the
documented, intended behaviour of `www/`, which exists for public assets like
dashboard images. The filename is deterministic:
`perioder_<slugified entry title>_symptoms.csv`. The persistent notification
then prints the path as though it were private.

So on any instance reachable from outside — Nabu Casa, a reverse proxy, a
forwarded port — a complete symptom history or pill log can be fetched by
anyone who guesses the cycle owner's name. No token, no login, no rate limit.

This directly contradicts roadmap section 6 ("No data leaves the HA instance")
and section 1 ("Local and private"). For a menstrual-health tool it is the
worst-shaped hole the project could have.

**Fix, in order of preference:**

1. **Return the CSV as a service response** (`SupportsResponse.ONLY`,
   HA 2023.7+). The data comes back through the authenticated WebSocket into
   Developer Tools > Actions, and **no file is written to disk at all**. This is
   the cleanest option and adds no new HTTP surface.
2. Write outside `www/` — e.g. `hass.config.path("perioder_exports")` — and
   serve it through a `HomeAssistantView` that requires auth.
3. If a file in `www/` is genuinely wanted, require an explicit opt-in
   parameter, add a random suffix to the filename, and state plainly in the
   notification that the link is public.

Regardless of which is chosen: exports currently persist indefinitely and
should be rotated or cleaned up.

### B4. The supporter permission model is advisory, not enforced

**Problem.** README and roadmap 2.5/6 state that supporters "see only what they
have been granted permission to see — never more". In the code, a supporter is
a `{target, categories, detail}` dict in the config entry's options, consumed by
`notifications.py` when deciding whom to push to. That is genuinely enforced
**for notifications**. For the dashboard it is enforced by nothing: every
`sensor.*` is an ordinary Home Assistant entity visible to any logged-in user
who can reach a dashboard containing it, and `dashboard_alina.yaml` versus
`dashboard_alina_admin.yaml` is a convention about which YAML you show to whom.

**Proposal.** Home Assistant has no per-entity ACL for non-admin users, so full
enforcement is not achievable — and that is itself the useful conclusion. The
right fix is documentary: **soften the README and roadmap claims to describe
what is actually true** (per-pair notification subscriptions are enforced;
dashboard visibility is a convention backed by per-user dashboards) rather than
wording that reads as access control. For a health tool, truth in labelling
matters more here than any code change.

If stronger separation is wanted later, the available mechanisms are per-user
dashboards with `visible:` on views, and linking supporters to HA `person` /
user IDs so at least the dashboard assignment is explicit rather than manual.

---

## 4. Track C — New capability

### C1. Fertility while on contraception is misleading — **correctness issue**

`FertilitySensor.native_value` calls
`cm.fertility(day, effective_cycle_length(self._entry, self._data))`
unconditionally. Two problems compound:

- With correctly-taken combined contraception, ovulation is suppressed. There is
  no fertile window to report. Returning `fertile` is not a conservative error;
  it is a false statement about the quantity the sensor is named after.
- `effective_cycle_length()` deliberately derives the cycle length **from the
  pack rhythm** while contraception is active (28 for 21/7 — and correctly so,
  for its own purposes). `fertile_window()` then computes days 10–17 of the
  *pack schedule* and labels them fertile. That number has no referent at all.

M10 D already added a "Bez antikoncepce" note when `goal=avoid` and currently
unprotected, so the axis is recognised — this proposal finishes the thought.

**Proposal.** Give `sensor.*_fertility` a distinct `suppressed` state while
contraception is active with no missed doses in the relevant window, with
attributes explaining why. Fall back to the real calendar estimate when
contraception is off, **or when doses have been missed** — which is precisely
when it matters and when the integration already warns. Apply the same
treatment to the fertile calendar block.

Small change, outsized honesty payoff. It ranks above most features here
because the current behaviour is something a user could act on.

### C2. Voice and NFC logging

Roadmap section 9 has asked since M0 whether an NFC tag in the bathroom belongs
in M2 or later. It is available *today* and merely undocumented: `log_pill_taken`
is a service, so an NFC tag plus an automation already works. Two cheap wins:

- A blueprint and `BLUEPRINTS.md` entry for "NFC tag → confirm today's pill".
  Tapping the box you are already holding is the lowest-friction logging path
  that exists, and it needs no code.
- Register HA **intents** (`async_register_intent`) so "vzala jsem prášek" and
  "začala mi menstruace" work through Assist in Czech. The handler is a thin
  wrapper over the existing service. Per the connector notes, most Perioder
  entities are not exposed to Assist anyway, so intents are the more reliable
  route than entity exposure.

### C3. Symptothermal input — park it explicitly

Roadmap 2.1 has carried "optionally BBT/CM/LH for symptothermal refinement" as
a deferred line since M0. The honest framing is not "add BBT tracking" but "let
any HA entity be a data source": a `bbt_source_entity` option accepting any
temperature sensor (smart thermometer, wearable integration, or a manual
`input_number`), a daily read at a configured time, and a thermal-shift
detector — three consecutive readings ≥0.2 °C above the prior six-day mean.

**Retrospective is the operative word.** It confirms ovulation happened; it does
not predict it. And it is close to useless while on hormonal contraception,
which suppresses the shift it looks for. So the value only materialises under
conditions that do not currently hold. **Recommendation: state that condition in
the roadmap and park it**, rather than leaving an open line that reads like a
plan.

### C4. Aggregated supporter view

Roadmap 2.9 promises a card showing several cycle owners side by side. It only
matters with more than one config entry, and there is currently one. Low
priority — but the cheap half is worth knowing about: a single integration-level
`sensor.perioder_overview` whose attributes list each entry's name, phase and
attention state is roughly 50 lines and makes any future multi-entry dashboard
trivial, without touching the card.

### C5. Close the todo loop

`contraception_period_shopping_list.yaml` adds an item when supplies run low.
Nothing ever removes it. A first-class `todo` entity that self-manages — created
when `pills_in_stock` crosses `low_stock_threshold`, completed when
`BoughtPackButton` is pressed — closes that loop. Small, and it reuses state
that already exists.

---

## 5. Prioritisation

Ordered by (value ÷ cost), with dependencies respected.

| # | Item | Kind | Cost | Why here |
|---|---|---|---|---|
| 1 | **B3** CSV export off `www/` | defect | S | Live privacy hole in a health tool. Fix before anything else. |
| 2 | **A4** Diagnostics platform | hardening | S | ~80 lines; pays for itself the next time anything breaks. |
| 3 | **A2** ruff in CI | hardening | XS | ~10 lines; permanently closes the v0.10.3 class. |
| 4 | **C1** Fertility `suppressed` state | correctness | S | Current output is a false statement a user could act on. |
| 5 | **B4** Correct the README claim | docs | XS | Truth in labelling about what is enforced. |
| 6 | **A1** HA test harness + timeline test | hardening | L | The big one. Everything after this is safer. |
| 7 | **A6** Storage migration path | enabler | M | Prerequisite for B1. |
| 8 | **A5** Repairs platform | hardening | M | Native surface for blockers; de-noises the debug trace. |
| 9 | **A3** Split `__init__.py` | hardening | M | **Only after A1.** |
| 10 | **B1** Period history | feature | L | The structural counterpart of M10, for the cycle side. |
| 11 | **B2** Symptom statistics | feature | M | Needs B1. Answers roadmap section 9's open question. |
| 12 | **C2** NFC blueprint + intents | feature | S | Cheap, high daily-use value, anytime. |
| 13 | **C5** Todo entity | feature | S | Anytime. |
| 14 | **C4** Overview sensor | feature | S | Only once a second entry exists. |
| 15 | **C3** Symptothermal | feature | XL | Park with stated preconditions. |

Suggested milestone grouping for `ANALYZA-A-ROADMAP.md`:

- **M11 — Integrity and privacy fixes** (1–5). Small, independent, shippable as
  one patch release. Nothing here needs new infrastructure.
- **M12 — Verification infrastructure** (6–9). The investment that changes the
  defect rate. A3 lands last, inside its own net.
- **M13 — Closing the cycle loop** (10–11). The feature milestone, and the
  natural M10 sequel.
- **Ongoing** (12–14) as convenient; **15** parked with conditions written down.

---

## 6. Deliberately out of scope

**Public distribution — HACS default repository, HA quality scale, brand icons,
further translations.** Excluded by choice for this round. Worth noting that
A1, A4, A5 and A6 are *also* the bronze/silver quality-scale requirements, so
none of that work is wasted if the goal ever changes; it just should not be the
reason for doing it now.

**A second custom Lovelace card.** The roadmap's v2.0.0 line mentions a
purpose-built gauge. The calendar card took v0.9.30 through v0.9.36 to
stabilise, and the standard cards are adequate for the remaining views. Not
until the backend items above are done.

---

## 7. The item none of this replaces

M4, M6, M8, M9 and M10 all carry an unchecked "live verification" box, and
`RUNBOOK-alina-2026-09-01.md` still describes a manual fix that has not been
applied to the running instance. The safety net built in M10 has never caught
anything in production because it has never *been* in production.

**Deploy v0.10.3, apply the runbook, and let one full pack cycle run** before
starting M11. Every proposal above is written against code whose real-world
behaviour is still unmeasured, and a single lived cycle will reorder this list
more accurately than any amount of further reading.

---

## 8. Open questions

1. **B1 while on contraception** — is learned cycle length worth building now,
   knowing it stays near-constant until contraception stops? (Position taken
   above: yes, for the history itself; but it is a real judgement call.)
2. **B3 export shape** — service response only, or is a file on disk actually
   wanted for the gynaecologist use case?
3. **C1** — is `suppressed` the right state name, or should the sensor become
   `unknown` with an explanatory attribute? `suppressed` is more informative;
   `unknown` is more conventional for HA.
4. **B2 sample threshold** — two full cycles before suggesting a PMS window, or
   more? Too low and the suggestion is noise; too high and it never appears.
5. **A3 boundaries** — is a four-way split right, or does `engine.py` +
   `scheduler.py` want to be one module given how tightly
   `_compute_next_check_at()` mirrors the engine's branch conditions?
