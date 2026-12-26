/**
 * perioder-calendar-card.js
 *
 * Vanilla Web Component (no Lit, no build step - see CALENDAR-CARD-ADR.md
 * "Zvažované varianty", option A vs B) month-grid calendar for Perioder.
 * Reads events from any `calendar.*` entity via the same REST endpoint the
 * built-in HA calendar card/dialog uses (`GET /api/calendars/{entity_id}
 * ?start=..&end=..`, called via `hass.callApi('GET', ...)` - see
 * home-assistant/frontend's `src/data/calendar.ts`, `fetchCalendarEvents`),
 * so it works with Perioder's own calendar entities without any backend
 * changes.
 *
 * v0.9.32 fix (2026-08-19): the first live test rendered the header/legend/
 * grid fine but showed zero events on any day. Root cause - this card used
 * to call `hass.callWS({type: 'calendar/event/list', ...})`, a websocket
 * command that **does not exist** in HA core (confirmed against
 * home-assistant/core's `calendar/__init__.py` on the `dev` branch - the
 * only registered `calendar/event/*` WS commands are `create`/`update`/
 * `delete`/`subscribe`, none named `list`). Every call therefore threw,
 * was swallowed by the per-entity `try/catch` here, and silently resolved
 * to an empty event list for every entity - card looked "connected" but
 * never had anything to draw. Fixed by switching to the REST endpoint
 * above, which is what HA's own calendar card/dialog actually use.
 *
 * v0.9.35 (2026-08-19): two label fixes from live use. (1) A block that
 * spans a week boundary now repeats its label on every week it covers -
 * before, only the starting week was labeled and the continuation rows were
 * anonymous colored stripes. (2) Labels are auto-shortened by stripping the
 * prefix all calendars on the card share ("Alina Calendar - period" ->
 * "period"), because that prefix is identical for every entity here and only
 * eats space; `name:` per entity (and `pill_name:`) overrides it.
 *
 * v0.9.36 fix (2026-08-22): live feedback - toggling a legend chip or
 * expanding a day "didn't work reliably", usually needing ~3 clicks to
 * register. Root cause: the `hass` setter called `_render()` on *every*
 * single push, and Home Assistant's frontend pushes a new `hass` object on
 * every state-changed event system-wide - often several times a second on a
 * live instance, completely unrelated to anything this card shows (this
 * card's own calendar *events* come from a separate REST fetch, never from
 * `hass.states`). `_render()` tears down and rebuilds the entire shadow DOM
 * from a fresh `innerHTML` string, so any push landing between the user's
 * pointerdown and click - which, given that push frequency, was routinely
 * the case - replaced the button/day-cell element out from under the
 * in-flight click, and the browser silently dropped it. Fixed by only
 * calling `_render()` from the `hass` setter when something the card
 * actually reads off `hass.states` (the `friendly_name` of a listed entity)
 * has actually changed; every other push now just updates `this._hass`
 * (so the next real render still sees fresh state) without touching the DOM.
 *
 * v0.12.0 (2026-12-26): review of the whole card, see CHANGELOG.md. The
 * ones that shape the code below: a *missed* pill no longer gets the same
 * badge as a taken one; events are re-fetched when a listed calendar's
 * state changes, every `REFRESH_MS` and when the page becomes visible
 * (before, only a month change or a reload ever re-fetched); a failed fetch
 * is shown instead of drawing an empty - and therefore reassuring - month;
 * the editor updates its inputs in place instead of rebuilding itself on
 * every `hass` push (the v0.9.36 bug, which had only been fixed in the card).
 * Also new: estimates are hatched, and a past pill day without a record gets
 * its own badge instead of looking like a pause day.
 *
 * Two problems this exists to solve (see calendar.py's own docstring +
 * CALENDAR-CARD-ADR.md for the full history):
 *   1. The built-in card can't pin a fixed color per calendar entity -
 *      colors are auto-assigned by list order. This card takes an explicit
 *      `color` per entity in its config (admin-editable, defaults supplied,
 *      never forced).
 *   2. The built-in card (FullCalendar) sorts a day's events
 *      longest-duration-first, so a single-day "pill taken" event sharing a
 *      day with a multi-day period/fertile block always lost and collapsed
 *      into a "+n more" popover. This card renders one optional
 *      `pill_entity` as a small badge icon on the day cell, completely
 *      outside the multi-day event lanes - it can never be hidden by
 *      anything else on that day.
 *
 * Config shape:
 *   type: custom:perioder-calendar-card
 *   title: Kalendář cyklu
 *   entities:
 *     - entity: calendar.alina_period_calendar
 *       color: "#E24B4A"      # optional; any CSS or HA color name works too
 *       icon: mdi:water        # optional, guessed from entity_id otherwise
 *       name: Menstruace       # optional, overrides the auto-shortened label
 *   pill_entity: calendar.alina_pill_calendar   # optional
 *   pill_name: Tabletky                         # optional
 *
 * All-day event date semantics follow the same convention calendar.py
 * already uses throughout (end date is EXCLUSIVE - "start <= day < end"),
 * which is also what Home Assistant's `/api/calendars/{entity_id}` REST
 * endpoint returns for all-day CalendarEvents (`{"date": "YYYY-MM-DD"}`
 * per event's `start`/`end` - see `_api_event_dict_factory` in
 * home-assistant/core's `calendar/__init__.py`).
 */

const DEFAULT_COLORS = ['#E24B4A', '#378ADD', '#BA7517', '#7F77DD', '#1D9E75', '#D4537E'];

// Suggested icon + color per Perioder category (CALENDAR-CARD-ADR.md, "Colors
// are a suggestion"). Keyed by what the calendar *is*, not by its position in
// a list, so the default never depends on which other calendars are shown.
const CATEGORY_GUESS = [
  [/period_calendar$/, 'mdi:water', '#E24B4A'],
  [/fertile_calendar$/, 'mdi:flower', '#378ADD'],
  [/pms_calendar$/, 'mdi:weather-cloudy', '#BA7517'],
  [/pause_calendar$/, 'mdi:moon-waning-crescent', '#7F77DD'],
  [/pill_calendar$/, 'mdi:pill', null],
  [/cycle_calendar$/, 'mdi:calendar-heart', null],
  [/shared_calendar$/, 'mdi:calendar-account', null],
];

const REFRESH_MS = 5 * 60 * 1000;
const TICK_MS = 60 * 1000;
// Several entities usually change together (confirming a pill touches a
// handful), so wait for the burst to end and fetch once.
const REFETCH_DEBOUNCE_MS = 300;

// calendar.py says these things only in the event summary - keep in step with
// its `ESTIMATE`, `_pill_log_events()` and `_pill_events()`.
const ESTIMATE = /\(odhad\)/i;
const PILL_STATES = [
  { key: 'missed', pattern: /vynech/i, icon: 'mdi:pill-off', color: 'var(--error-color)', label: 'Tabletka vynechána' },
  { key: 'unconfirmed', pattern: /nepotvrzen/i, icon: 'mdi:help-circle-outline', color: 'var(--warning-color)', label: 'Chybí záznam o tabletce' },
  { key: 'taken', pattern: /./, icon: 'mdi:pill', color: 'var(--primary-color)', label: 'Tabletka vzata' },
];

/** The state of a day's pill events, the most noteworthy one first. */
function pillState(events) {
  return PILL_STATES.find((state) => events.some((ev) => state.pattern.test(ev.summary || '-')));
}

function guessIcon(entityId) {
  const hit = CATEGORY_GUESS.find(([pattern]) => pattern.test(entityId));
  return hit ? hit[1] : 'mdi:calendar-blank';
}

function guessColor(entityId, index) {
  const hit = CATEGORY_GUESS.find(([pattern]) => pattern.test(entityId));
  return (hit && hit[2]) || DEFAULT_COLORS[index % DEFAULT_COLORS.length];
}

// `entities:` accepts both `- entity: calendar.x` and the plain-string
// `- calendar.x` form every built-in HA card takes.
function entityEntries(config) {
  return ((config && config.entities) || [])
    .map((e) => (typeof e === 'string' ? { entity: e } : e))
    .filter((e) => e && e.entity);
}

function fmtDate(date) {
  return date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0') + '-' + String(date.getDate()).padStart(2, '0');
}

function addDays(dateStr, delta) {
  const d = new Date(dateStr + 'T00:00:00');
  d.setDate(d.getDate() + delta);
  return fmtDate(d);
}

/**
 * HA event -> {start, end, summary} with plain date strings, `end` EXCLUSIVE.
 *
 * All-day events already are that. Timed ones (any non-Perioder calendar the
 * admin mixes in) are mapped to the local days they touch: cutting both ends
 * to their date used to give start === end, i.e. an event covering no day at
 * all, so an appointment never showed up.
 */
function normalizeEvent(ev) {
  if (!ev || !ev.start || !ev.end) return null;
  let start = ev.start.date;
  let end = ev.end.date;
  if (!start) {
    const from = new Date(ev.start.dateTime);
    const to = new Date(ev.end.dateTime);
    if (isNaN(from) || isNaN(to)) return null;
    start = fmtDate(from);
    // Minus 1 ms: an event ending at 00:00 does not touch the next day.
    end = addDays(fmtDate(new Date(Math.max(from.getTime(), to.getTime() - 1))), 1);
  }
  if (!end || end <= start) end = addDays(start, 1);
  return { start, end, summary: ev.summary };
}

function buildWeeks(year, monthIndex) {
  const first = new Date(year, monthIndex, 1);
  const startOffset = (first.getDay() + 6) % 7;
  const gridStart = new Date(year, monthIndex, 1 - startOffset);
  const weeks = [];
  let cursor = new Date(gridStart);
  for (let w = 0; w < 6; w++) {
    const week = [];
    let inMonth = false;
    for (let d = 0; d < 7; d++) {
      const day = new Date(cursor);
      if (day.getMonth() === monthIndex) inMonth = true;
      week.push(day);
      cursor.setDate(cursor.getDate() + 1);
    }
    if (inMonth) weeks.push(week);
  }
  return weeks;
}

// A bare word may be a Home Assistant color name ("deep-purple"), which only
// exists as a theme variable, or a CSS one ("tomato") - try them in that order.
function cssColor(color) {
  const c = String(color).trim();
  return /^[a-z-]+$/i.test(c) ? 'var(--' + c + '-color, ' + c + ')' : c;
}

function tint(color) {
  const c = cssColor(color);
  if (/^#[0-9a-f]{6}$/i.test(c)) return c + '26';
  if (/^#[0-9a-f]{3}$/i.test(c)) return '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3] + '26';
  return 'color-mix(in srgb, ' + c + ' 15%, transparent)';
}

function esc(text) {
  return String(text === undefined || text === null ? '' : text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// v0.9.35: every calendar entity shown on one card practically always
// shares a prefix from the device/config-entry it belongs to ("Alina
// Calendar - period", "Alina Calendar - fertile window", ...). That prefix
// is identical for everything on the card, so it carries zero information
// here while eating a lot of horizontal space - and horizontal space is
// exactly what a month grid has least of (an event bar is one seventh of
// the card wide). So: strip the longest prefix ALL displayed names share.
// Only cut back to a separator, never mid-word, so a pair like
// "Cycle A"/"Cycle B" keeps its full name instead of collapsing to "A"/"B".
const NAME_SEPARATORS = [' - ', ' – ', ' — ', ': ', ' | ', ' / ', ' · '];

function sharedNamePrefix(names) {
  const list = names.filter((n) => typeof n === 'string' && n.length > 0);
  if (list.length < 2) return '';
  let prefix = list[0];
  for (let i = 1; i < list.length; i++) {
    const other = list[i];
    let j = 0;
    while (j < prefix.length && j < other.length && prefix[j] === other[j]) j++;
    prefix = prefix.slice(0, j);
    if (!prefix) return '';
  }
  let cut = 0;
  NAME_SEPARATORS.forEach((sep) => {
    const idx = prefix.lastIndexOf(sep);
    if (idx >= 0) cut = Math.max(cut, idx + sep.length);
  });
  return prefix.slice(0, cut);
}

function stripPrefix(name, prefix) {
  if (!prefix || !name) return name;
  if (name.length <= prefix.length) return name;
  return name.slice(0, prefix.length) === prefix ? name.slice(prefix.length) : name;
}

const MONTH_NAMES = ['Leden', 'Únor', 'Březen', 'Duben', 'Květen', 'Červen', 'Červenec', 'Srpen', 'Září', 'Říjen', 'Listopad', 'Prosinec'];
const MONTH_NAMES_GENITIVE = ['ledna', 'února', 'března', 'dubna', 'května', 'června', 'července', 'srpna', 'září', 'října', 'listopadu', 'prosince'];
const WEEKDAY_NAMES = ['Po', 'Út', 'St', 'Čt', 'Pá', 'So', 'Ne'];

class PerioderCalendarCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    const now = new Date();
    this._viewYear = now.getFullYear();
    this._viewMonth = now.getMonth();
    this._events = {};
    this._errors = {};
    this._loading = false;
    this._expandedDay = null;
    this._fetchToken = 0;
    this._fetchKey = '';
    this._lastFetch = 0;
    this._renderedToday = fmtDate(now);
    this._onVisible = () => this._tick(TICK_MS);
    // v0.9.33: runtime-only legend toggle state (which entities are
    // hidden right now) - like the built-in calendar card's per-entity
    // checkboxes, this is a view preference, not something written back
    // to the dashboard config, so it resets on page reload. Keyed by
    // entity_id (works for both category entities and pill_entity).
    this._hiddenEntities = new Set();
  }

  setConfig(config) {
    if (!config || !Array.isArray(config.entities)) {
      throw new Error('perioder-calendar-card: chybí seznam kalendářů v "entities"');
    }
    // The pill calendar is drawn as a badge, so it is never also a bar - and
    // the legend is keyed by entity, which has to be unique.
    this._config = Object.assign({}, config, {
      entities: entityEntries(config).filter((e) => e.entity !== config.pill_entity),
    });
    this._render();
    // Dragging the editor's color picker calls this many times a second;
    // only a different set of calendars needs different data.
    if (this._entityIds().join() !== this._fetchKey) this._fetchEvents();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._tick(REFRESH_MS), TICK_MS);
    document.addEventListener('visibilitychange', this._onVisible);
    // HA keeps views alive and re-attaches them on navigation.
    if (this._lastFetch) this._tick(TICK_MS);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    clearTimeout(this._refetchTimer);
    document.removeEventListener('visibilitychange', this._onVisible);
  }

  _entityIds() {
    const ids = this._config.entities.map((e) => e.entity);
    if (this._config.pill_entity) ids.push(this._config.pill_entity);
    return ids;
  }

  /** Move "today" after midnight and re-fetch data older than `maxAge`. */
  _tick(maxAge) {
    if (!this._config || !this._hass || document.hidden) return;
    const now = new Date();
    const dayChanged = fmtDate(now) !== this._renderedToday;
    if (dayChanged) {
      // A wall tablet left on the current month should follow into the next.
      const shown = new Date(this._renderedToday + 'T00:00:00');
      if (shown.getFullYear() === this._viewYear && shown.getMonth() === this._viewMonth) {
        this._viewYear = now.getFullYear();
        this._viewMonth = now.getMonth();
      }
      this._render();
    }
    if (dayChanged || Date.now() - this._lastFetch >= maxAge) this._fetchEvents();
  }

  set hass(hass) {
    const prevHass = this._hass;
    this._hass = hass;
    if (!this._config) return;
    if (!prevHass) {
      this._render();
      this._fetchEvents();
      return;
    }
    // v0.9.36: see module docstring "v0.9.36 fix" - only re-render on a
    // hass push if it actually changed something this card draws, instead
    // of tearing down/rebuilding the whole shadow DOM on every push (which
    // was eating in-flight clicks on the legend chips / day cells).
    if (this._relevantHassChanged(prevHass, hass)) this._render();
    // HA replaces a state object only when that entity changed, so identity
    // is enough. A write that leaves the calendar's current event alone (a
    // backfilled past pill) changes no state - `_tick()` picks that one up.
    if (this._entityIds().some((id) => prevHass.states[id] !== hass.states[id])) {
      clearTimeout(this._refetchTimer);
      this._refetchTimer = setTimeout(() => this._fetchEvents(), REFETCH_DEBOUNCE_MS);
    }
  }

  /**
   * v0.9.36: true only if the `friendly_name` of an entity this card
   * actually lists (categories + pill_entity) changed between two `hass`
   * pushes, or the entity appeared/disappeared. That is the *only* thing
   * this card draws off `hass.states` - calendar events themselves come from
   * `_fetchEvents()`'s REST call, not from `hass` - so this correctly
   * filters out the vast majority of hass pushes (every other entity's state changing anywhere in the system),
   * which previously forced a full, click-eating re-render for no visible
   * change at all.
   */
  _relevantHassChanged(prevHass, hass) {
    if (!prevHass) return true;
    return this._entityIds().some((id) => {
      const before = prevHass.states[id];
      const after = hass.states[id];
      const beforeName = before && before.attributes.friendly_name;
      const afterName = after && after.attributes.friendly_name;
      return beforeName !== afterName || !before !== !after;
    });
  }

  getCardSize() {
    return 8;
  }

  static getStubConfig(hass) {
    const calendars = Object.keys((hass && hass.states) || {}).filter((e) => e.startsWith('calendar.'));
    const config = { type: 'custom:perioder-calendar-card', title: 'Kalendář cyklu' };
    // Prefer one cycle owner's Perioder calendars over whatever sorts first.
    // PMS is left out on purpose: admin-only by convention (calendar.py).
    const period = calendars.find((e) => /_period_calendar$/.test(e));
    if (!period) return Object.assign(config, { entities: calendars.slice(0, 4).map((entity) => ({ entity })) });
    const sibling = (key) => period.replace(/period_calendar$/, key + '_calendar');
    config.entities = ['period', 'fertile', 'pause']
      .map(sibling)
      .filter((e) => calendars.includes(e))
      .map((entity) => ({ entity }));
    if (calendars.includes(sibling('pill'))) config.pill_entity = sibling('pill');
    return config;
  }

  static getConfigElement() {
    return document.createElement('perioder-calendar-card-editor');
  }

  async _fetchEvents() {
    if (!this._hass || !this._config) return;
    const token = ++this._fetchToken;

    const monthStart = new Date(this._viewYear, this._viewMonth, 1);
    const monthEnd = new Date(this._viewYear, this._viewMonth + 1, 0);
    const gridStart = new Date(monthStart);
    gridStart.setDate(gridStart.getDate() - ((gridStart.getDay() + 6) % 7) - 1);
    const gridEnd = new Date(monthEnd);
    gridEnd.setDate(gridEnd.getDate() + (6 - ((gridEnd.getDay() + 6) % 7)));
    // One spare day on each side (above and here): the backend cuts these
    // instants to dates in *its* time zone, which may not be the browser's.
    gridEnd.setDate(gridEnd.getDate() + 2);

    const entityIds = this._entityIds();
    this._fetchKey = entityIds.join();
    this._lastFetch = Date.now();
    clearTimeout(this._refetchTimer);

    const results = {};
    const errors = {};
    const qs =
      '?start=' + encodeURIComponent(gridStart.toISOString()) + '&end=' + encodeURIComponent(gridEnd.toISOString());
    await Promise.all(
      entityIds.map(async (entityId) => {
        try {
          // REST, not WS - see module docstring "v0.9.32 fix". Response is
          // a bare array of events (not wrapped in `{events: [...]}` the
          // way the old, nonexistent WS call would have been).
          const res = await this._hass.callApi('GET', 'calendars/' + encodeURIComponent(entityId) + qs);
          results[entityId] = (Array.isArray(res) ? res : []).map(normalizeEvent).filter(Boolean);
        } catch (err) {
          // Keep the last known events, but say so (`_renderProblems`) - an
          // empty month must never be how a failure looks.
          results[entityId] = this._events[entityId] || [];
          errors[entityId] = true;
        }
      })
    );

    if (token !== this._fetchToken) return;
    // Background refreshes mostly return what is already drawn; not touching
    // the DOM then keeps v0.9.36's guarantee about in-flight clicks.
    const unchanged =
      !this._loading && JSON.stringify([results, errors]) === JSON.stringify([this._events, this._errors]);
    this._events = results;
    this._errors = errors;
    this._loading = false;
    if (!unchanged) this._render();
  }

  _changeMonth(delta) {
    this._viewMonth += delta;
    if (this._viewMonth < 0) {
      this._viewMonth = 11;
      this._viewYear -= 1;
    } else if (this._viewMonth > 11) {
      this._viewMonth = 0;
      this._viewYear += 1;
    }
    this._expandedDay = null;
    this._loading = true;
    this._render();
    this._fetchEvents();
  }

  _entityName(entityId) {
    const state = this._hass && this._hass.states[entityId];
    return (state && state.attributes.friendly_name) || entityId;
  }

  /**
   * v0.9.35: entity_id -> the short label actually drawn on chips and bars.
   * Auto-shortened by dropping the prefix all entities on this card share
   * (see `sharedNamePrefix`), unless the config sets an explicit `name` for
   * that entity (or `pill_name` for the pill entity), which always wins.
   */
  _labelMap() {
    const cfg = this._config || {};
    const entries = cfg.entities || [];
    const ids = this._entityIds();
    const prefix = sharedNamePrefix(ids.map((id) => this._entityName(id)));
    const map = {};
    ids.forEach((id) => {
      map[id] = stripPrefix(this._entityName(id), prefix);
    });
    entries.forEach((entCfg) => {
      if (entCfg.name) map[entCfg.entity] = entCfg.name;
    });
    if (cfg.pill_entity && cfg.pill_name) map[cfg.pill_entity] = cfg.pill_name;
    return map;
  }

  _eventsOn(entityId, dateStr) {
    return (this._events[entityId] || []).filter((ev) => ev.start <= dateStr && dateStr < ev.end);
  }

  _renderProblems() {
    const missing = this._entityIds().filter((id) => this._hass && !this._hass.states[id]);
    const failed = Object.keys(this._errors).filter((id) => !missing.includes(id));
    const labels = this._labelMap();
    const lines = [];
    if (missing.length) lines.push('Kalendář neexistuje: ' + missing.join(', ') + '.');
    if (failed.length) {
      lines.push('Nepodařilo se načíst: ' + failed.map((id) => labels[id] || id).join(', ') + '. Údaje nemusí být úplné.');
    }
    if (!lines.length) return '';
    return (
      '<div class="problems" role="status"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><span>' +
      esc(lines.join(' ')) +
      '</span>' +
      (failed.length ? '<button type="button" data-retry>Zkusit znovu</button>' : '') +
      '</div>'
    );
  }

  _segmentsForWeek(entityId, week) {
    const events = this._events[entityId] || [];
    const weekStartStr = fmtDate(week[0]);
    const weekEndStr = fmtDate(week[6]);
    const segments = [];

    events.forEach((ev) => {
      const startStr = ev.start;
      const endInclusiveStr = addDays(ev.end, -1);
      if (endInclusiveStr < weekStartStr || startStr > weekEndStr) return;

      let startCol = null;
      let endCol = null;
      week.forEach((d, i) => {
        const dStr = fmtDate(d);
        if (dStr >= startStr && dStr <= endInclusiveStr) {
          if (startCol === null) startCol = i;
          endCol = i;
        }
      });
      if (startCol === null) return;

      segments.push({
        startCol,
        endCol,
        isStart: fmtDate(week[startCol]) === startStr,
        isEnd: fmtDate(week[endCol]) === endInclusiveStr,
        estimate: ESTIMATE.test(ev.summary || ''),
      });
    });

    return segments;
  }

  _renderDetail(dateStr) {
    const rows = [];
    const labels = this._labelMap();
    this._config.entities.forEach((entCfg, i) => {
      if (this._hiddenEntities.has(entCfg.entity)) return;
      this._eventsOn(entCfg.entity, dateStr).forEach((ev) => {
        rows.push({
          color: cssColor(entCfg.color || guessColor(entCfg.entity, i)),
          icon: entCfg.icon || guessIcon(entCfg.entity),
          text: ev.summary || labels[entCfg.entity] || this._entityName(entCfg.entity),
        });
      });
    });
    const pillEntity = this._config.pill_entity;
    if (pillEntity && !this._hiddenEntities.has(pillEntity)) {
      this._eventsOn(pillEntity, dateStr).forEach((ev) => {
        const state = pillState([ev]);
        rows.push({
          color: state.color,
          icon: state.icon,
          // The row already has a pill icon, no need for the summary's emoji.
          text: (ev.summary || 'Tabletka').replace(/^💊\s*/u, ''),
        });
      });
    }
    const dateLabel = (() => {
      const d = new Date(dateStr + 'T00:00:00');
      return d.getDate() + '. ' + MONTH_NAMES_GENITIVE[d.getMonth()] + ' ' + d.getFullYear();
    })();
    const rowsHtml =
      rows.length === 0
        ? '<span class="empty">Žádné události</span>'
        : rows
            .map(
              (r) =>
                '<div class="detail-row"><ha-icon icon="' +
                esc(r.icon) +
                '" style="color:' +
                esc(r.color) +
                ';"></ha-icon><span>' +
                esc(r.text) +
                '</span></div>'
            )
            .join('');
    return '<div class="detail"><div class="detail-date">' + dateLabel + '</div>' + rowsHtml + '</div>';
  }

  _toggleHidden(entityId) {
    if (this._hiddenEntities.has(entityId)) this._hiddenEntities.delete(entityId);
    else this._hiddenEntities.add(entityId);
    this._render();
  }

  _render() {
    if (!this._config) return;
    const cfg = this._config;
    const weeks = buildWeeks(this._viewYear, this._viewMonth);
    const todayStr = fmtDate(new Date());
    this._renderedToday = todayStr;
    const catEntities = cfg.entities || [];
    const pillEntity = cfg.pill_entity;
    const hidden = this._hiddenEntities;
    const labels = this._labelMap();
    // v0.9.33: only entities the legend hasn't toggled off actually get a
    // lane row - keeps bars packed with no gap left behind by a hidden
    // category, same "hide via legend" UX as the built-in calendar card's
    // per-entity checkboxes (default colors/lane-count still key off the
    // *full* list below so toggling one entity off doesn't reflow colors).
    const visibleCat = catEntities.filter((e) => !hidden.has(e.entity));

    // v0.9.33 grid rewrite: day numbers and event bars used to be two
    // separate CSS grids stacked with a margin between them, which read as
    // two disconnected pieces (day numbers "floating" above bars that
    // visually belonged to no particular row). Both now live in ONE grid
    // per week: row 1 = day cells (which span every row via `grid-row:1/-1`
    // in CSS so their border/background reaches down behind that day's
    // bars, like a real calendar cell), rows 2+ = event bars. Clicking
    // anywhere in a day's column (not just the number) expands that day.
    let gridHtml = '';
    const shown = new Set(); // which signs the key below the grid has to explain
    weeks.forEach((week) => {
      let dayCellsHtml = '';
      week.forEach((date, i) => {
        const dateStr = fmtDate(date);
        const inMonth = date.getMonth() === this._viewMonth;
        const isToday = dateStr === todayStr;
        const isWeekend = i >= 5;
        const isSelected = this._expandedDay === dateStr;
        const pills = pillEntity && !hidden.has(pillEntity) ? this._eventsOn(pillEntity, dateStr) : [];
        const pill = pillState(pills);
        if (pill) shown.add(pill.key);
        dayCellsHtml +=
          '<div class="day' +
          (inMonth ? '' : ' outside') +
          (isSelected ? ' selected' : '') +
          '" style="grid-column:' +
          (i + 1) +
          ';" data-date="' +
          dateStr +
          '"><span class="daynum' +
          (isToday ? ' today' : '') +
          (isWeekend && !isToday ? ' weekend' : '') +
          '">' +
          date.getDate() +
          '</span>' +
          (pill
            ? '<ha-icon class="pill-badge" icon="' + pill.icon + '" style="color:' + pill.color + ';" title="' + pill.label + '"></ha-icon>'
            : '') +
          '</div>';
      });

      // v0.9.33: pack bars into as few lane rows as possible *for this
      // specific week*, instead of giving every category a permanently
      // reserved row across the whole month. Period/fertile window/pause
      // rarely overlap each other on the same days, so a fixed per-category
      // lane wasted a lot of vertical space on weeks with only one active
      // bar (2-3 empty reserved rows every week). Classic greedy interval
      // scheduling: sort segments left-to-right, drop each into the first
      // lane whose last-placed segment ends before this one starts.
      const weekSegments = [];
      visibleCat.forEach((entCfg) => {
        const fullIdx = catEntities.indexOf(entCfg);
        const color = cssColor(entCfg.color || guessColor(entCfg.entity, fullIdx));
        const icon = entCfg.icon || guessIcon(entCfg.entity);
        this._segmentsForWeek(entCfg.entity, week).forEach((seg) => {
          weekSegments.push(
            Object.assign({ color, icon, name: labels[entCfg.entity] || this._entityName(entCfg.entity) }, seg)
          );
        });
      });
      weekSegments.sort((a, b) => a.startCol - b.startCol || b.endCol - b.startCol - (a.endCol - a.startCol));
      const laneEnds = [];
      weekSegments.forEach((seg) => {
        let lane = laneEnds.findIndex((endCol) => endCol < seg.startCol);
        if (lane === -1) {
          lane = laneEnds.length;
          laneEnds.push(seg.endCol);
        } else {
          laneEnds[lane] = seg.endCol;
        }
        seg.lane = lane;
      });
      const weekLaneCount = laneEnds.length;

      let lanesHtml = '';
      weekSegments.forEach((seg) => {
        if (seg.estimate) shown.add('estimate');
        let radius = '0';
        if (seg.isStart && seg.isEnd) radius = '8px';
        else if (seg.isStart) radius = '8px 0 0 8px';
        else if (seg.isEnd) radius = '0 8px 8px 0';
        // v0.9.35: a block running across a week boundary used to render its
        // icon + name ONLY on the week where it starts (`seg.isStart`), so
        // every following week showed an unlabeled colored stripe - the user
        // had to look up to the previous row to find out what it even was.
        // Now every segment is labeled, the way Google Calendar's month view
        // repeats the title on each week a multi-day event spans. A
        // continued segment is marked instead by a chevron-left in place of
        // the category icon, plus no colored left cap (the cap now means
        // "this is where the block actually starts") and a square left edge.
        lanesHtml +=
          '<div class="bar' +
          (seg.isStart ? '' : ' cont') +
          (seg.estimate ? ' estimate' : '') +
          '" style="grid-column:' +
          (seg.startCol + 1) +
          ' / ' +
          (seg.endCol + 2) +
          '; grid-row:' +
          (seg.lane + 2) +
          '; background-color:' +
          esc(tint(seg.color)) +
          '; border-left-color:' +
          (seg.isStart ? esc(seg.color) : 'transparent') +
          '; border-radius:' +
          radius +
          ';"><ha-icon icon="' +
          (seg.isStart ? esc(seg.icon) : 'mdi:chevron-left') +
          '" style="color:' +
          esc(seg.color) +
          ';"></ha-icon><span>' +
          esc(seg.name) +
          '</span></div>';
      });

      gridHtml +=
        '<div class="week" style="grid-template-rows:26px repeat(' +
        Math.max(weekLaneCount, 1) +
        ',18px);">' +
        dayCellsHtml +
        lanesHtml +
        '</div>';

      if (this._expandedDay && week.some((d) => fmtDate(d) === this._expandedDay)) {
        gridHtml += this._renderDetail(this._expandedDay);
      }
    });

    // Only the signs that need explaining, and only while they are on screen.
    const keyHtml =
      (shown.has('estimate') ? '<span><i class="estimate"></i>odhad</span>' : '') +
      PILL_STATES.filter((state) => state.key !== 'taken' && shown.has(state.key))
        .map((state) => '<span><ha-icon icon="' + state.icon + '" style="color:' + state.color + ';"></ha-icon>' + state.label.toLowerCase() + '</span>')
        .join('');

    const legendHtml =
      catEntities
        .map((entCfg, i) => {
          const color = cssColor(entCfg.color || guessColor(entCfg.entity, i));
          const icon = entCfg.icon || guessIcon(entCfg.entity);
          const isOff = hidden.has(entCfg.entity);
          return (
            '<button type="button" class="chip' +
            (isOff ? ' chip-off' : '') +
            '" data-toggle="' +
            esc(entCfg.entity) +
            '" style="background:' +
            esc(tint(color)) +
            ';" aria-pressed="' +
            (!isOff) +
            '" title="' +
            esc(this._entityName(entCfg.entity)) +
            '"><ha-icon icon="' +
            esc(icon) +
            '" style="color:' +
            esc(color) +
            ';"></ha-icon>' +
            esc(labels[entCfg.entity] || this._entityName(entCfg.entity)) +
            '</button>'
          );
        })
        .join('') +
      (pillEntity
        ? '<button type="button" class="chip pill-chip' +
          (hidden.has(pillEntity) ? ' chip-off' : '') +
          '" data-toggle="' +
          esc(pillEntity) +
          '" aria-pressed="' +
          !hidden.has(pillEntity) +
          '" title="' +
          esc(this._entityName(pillEntity)) +
          '"><ha-icon icon="mdi:pill"></ha-icon>' +
          esc(labels[pillEntity] || this._entityName(pillEntity)) +
          '</button>'
        : '');

    // Rebuilding the DOM drops keyboard focus; put it back on the same button.
    const active = this.shadowRoot.activeElement;
    const focusSelector =
      active && active.dataset.toggle
        ? '[data-toggle="' + active.dataset.toggle + '"]'
        : active && active.dataset.nav
          ? '[data-nav="' + active.dataset.nav + '"]'
          : null;

    this.shadowRoot.innerHTML =
      '<style>' +
      'ha-card{padding:16px;}' +
      '.header{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;}' +
      '.header .title{font-size:16px;font-weight:500;color:var(--primary-text-color);}' +
      '.header .nav{display:flex;align-items:center;gap:2px;font-size:13px;color:var(--primary-text-color);}' +
      '.header button{background:none;border:none;cursor:pointer;color:var(--primary-text-color);padding:4px;display:flex;border-radius:6px;}' +
      '.header button:hover{background:var(--secondary-background-color);}' +
      '.legend{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px;}' +
      '.legend .hint{font-size:13px;color:var(--secondary-text-color);}' +
      '.chip{display:inline-flex;align-items:center;gap:6px;font-size:13px;padding:4px 10px 4px 8px;border-radius:999px;color:var(--primary-text-color);border:none;font-family:inherit;cursor:pointer;opacity:1;transition:opacity .15s ease;}' +
      '.chip:hover{opacity:0.8;}' +
      '.chip:focus-visible{outline:2px solid var(--primary-color);outline-offset:1px;}' +
      '.chip.chip-off{opacity:0.4;}' +
      '.chip.pill-chip{background:rgba(var(--rgb-primary-color,3,169,244),0.15);}' +
      '.chip ha-icon,.bar ha-icon,.pill-badge{--mdc-icon-size:14px;}' +
      '.month-grid{border:1px solid var(--divider-color);border-radius:10px;overflow:hidden;}' +
      '.weekdays{display:grid;grid-template-columns:repeat(7,1fr);background:var(--secondary-background-color);border-bottom:1px solid var(--divider-color);}' +
      '.weekdays span{font-size:11px;text-transform:uppercase;letter-spacing:.02em;text-align:center;color:var(--secondary-text-color);padding:6px 0;}' +
      '.week{position:relative;display:grid;grid-template-columns:repeat(7,1fr);column-gap:2px;row-gap:3px;padding-top:2px;border-bottom:1px solid var(--divider-color);}' +
      '.week:last-of-type{border-bottom:none;}' +
      '.day{position:relative;grid-row:1 / -1;padding:4px;cursor:pointer;border-right:1px solid var(--divider-color);transition:background .1s ease;}' +
      '.day:hover{background:var(--secondary-background-color);}' +
      '.day.selected{background:rgba(var(--rgb-primary-color,3,169,244),0.12);box-shadow:inset 0 0 0 1px var(--primary-color);border-radius:4px;}' +
      '.day:nth-child(7n){border-right:none;}' +
      '.day.outside{opacity:0.35;}' +
      '.daynum{font-size:12px;color:var(--primary-text-color);}' +
      '.daynum.weekend{color:var(--secondary-text-color);}' +
      '.daynum.today{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:999px;background:var(--primary-color);color:var(--text-primary-color);}' +
      '.pill-badge{position:absolute;top:4px;right:4px;}' +
      '.problems{display:flex;align-items:center;gap:8px;margin-bottom:12px;padding:8px 10px;border-radius:8px;font-size:13px;color:var(--primary-text-color);background:var(--secondary-background-color);border-left:3px solid var(--warning-color);}' +
      '.problems ha-icon{--mdc-icon-size:18px;color:var(--warning-color);flex:none;}' +
      '.problems span{flex:1;min-width:0;overflow-wrap:anywhere;}' +
      '.problems button{flex:none;background:none;border:none;padding:4px;font:inherit;font-weight:500;color:var(--primary-color);cursor:pointer;}' +
      '.month-grid.loading .bar,.month-grid.loading .pill-badge{opacity:0.4;}' +
      // Positioned, so it paints above the day cells (which are too): their
      // borders and hover background used to cut through the labels.
      '.bar{position:relative;z-index:1;display:flex;align-items:center;gap:4px;height:18px;font-size:10px;font-weight:500;padding-left:5px;border-left:3px solid;overflow:hidden;white-space:nowrap;color:var(--primary-text-color);pointer-events:none;}' +
      // Hatched = nobody confirmed it. Cut out of the tint in the card's own
      // background, so it works with any category color and either theme.
      '.estimate{background-image:repeating-linear-gradient(135deg,transparent 0 4px,var(--card-background-color,#fff) 4px 7px);}' +
      '.key{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:10px;font-size:12px;color:var(--secondary-text-color);}' +
      '.key span{display:inline-flex;align-items:center;gap:5px;}' +
      '.key ha-icon{--mdc-icon-size:14px;}' +
      '.key i{width:20px;height:12px;border-radius:3px;background-color:var(--divider-color);}' +
      '.bar span{overflow:hidden;text-overflow:ellipsis;}' +
      // A continued segment often gets only one column of width (a block
      // ending on a Monday), so it is exactly where label space is scarcest:
      // no colored left cap, smaller chevron and tighter gap buy back ~10px
      // of text before the ellipsis kicks in.
      '.bar.cont{border-left-width:0;padding-left:2px;gap:2px;}' +
      '.bar.cont ha-icon{--mdc-icon-size:12px;opacity:0.8;}' +
      '.bar.cont span{opacity:0.9;}' +
      '.detail{margin:2px 2px 6px;padding:8px 10px;border-radius:8px;background:var(--secondary-background-color);font-size:13px;}' +
      '.detail-date{font-weight:500;color:var(--primary-text-color);margin-bottom:4px;}' +
      '.detail-row{display:flex;align-items:center;gap:6px;padding:2px 0;color:var(--primary-text-color);}' +
      '.detail-row ha-icon{--mdc-icon-size:16px;}' +
      '.detail .empty{color:var(--secondary-text-color);}' +
      '</style>' +
      '<ha-card>' +
      '<div class="header">' +
      '<span class="title">' +
      esc(cfg.title || '') +
      '</span>' +
      '<div class="nav">' +
      '<button aria-label="Předchozí měsíc" data-nav="-1"><ha-icon icon="mdi:chevron-left"></ha-icon></button>' +
      '<span>' +
      MONTH_NAMES[this._viewMonth] +
      ' ' +
      this._viewYear +
      '</span>' +
      '<button aria-label="Další měsíc" data-nav="1"><ha-icon icon="mdi:chevron-right"></ha-icon></button>' +
      '</div>' +
      '</div>' +
      '<div class="legend">' +
      (legendHtml || '<span class="hint">Vyber aspoň jeden kalendář v editoru karty.</span>') +
      '</div>' +
      this._renderProblems() +
      '<div class="month-grid' +
      (this._loading ? ' loading' : '') +
      '">' +
      '<div class="weekdays">' +
      WEEKDAY_NAMES.map((w) => '<span>' + w + '</span>').join('') +
      '</div>' +
      gridHtml +
      '</div>' +
      (keyHtml ? '<div class="key">' + keyHtml + '</div>' : '') +
      '</ha-card>';

    this.shadowRoot.querySelectorAll('button[data-nav]').forEach((btn) => {
      btn.addEventListener('click', () => this._changeMonth(parseInt(btn.dataset.nav, 10)));
    });
    this.shadowRoot.querySelectorAll('.chip[data-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => this._toggleHidden(btn.dataset.toggle));
    });
    const retry = this.shadowRoot.querySelector('[data-retry]');
    if (retry) retry.addEventListener('click', () => this._fetchEvents());
    const refocus = focusSelector && this.shadowRoot.querySelector(focusSelector);
    if (refocus) refocus.focus({ preventScroll: true });
    this.shadowRoot.querySelectorAll('.day').forEach((el) => {
      el.addEventListener('click', () => {
        this._expandedDay = this._expandedDay === el.dataset.date ? null : el.dataset.date;
        this._render();
      });
    });
  }
}

class PerioderCalendarCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
  }

  setConfig(config) {
    const next = config || { entities: [] };
    // HA echoes every `config-changed` straight back here. Rebuilding on our
    // own echo would close an open color picker and drop focus.
    const isEcho = this._config && JSON.stringify(next) === JSON.stringify(this._config);
    this._config = next;
    if (!isEcho) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    // Same trap as the card's v0.9.36 fix: `hass` arrives several times a
    // second, and a rebuild wipes whatever is being typed. The editor only
    // draws the list of calendars and their names.
    const signature = JSON.stringify(this._calendarEntities().map((id) => [id, this._friendlyName(id)]));
    if (signature === this._signature) return;
    this._signature = signature;
    this._render();
  }

  _friendlyName(entityId) {
    const state = this._hass && this._hass.states[entityId];
    return (state && state.attributes.friendly_name) || entityId;
  }

  _calendarEntities() {
    if (!this._hass) return [];
    return Object.keys(this._hass.states)
      .filter((e) => e.startsWith('calendar.'))
      .sort();
  }

  _entryFor(entityId) {
    // v0.9.32 fix: `hass` can be set on the editor element before
    // `setConfig()` ever runs (HA's dashboard editor doesn't guarantee
    // ordering), which used to throw "Cannot read properties of
    // undefined (reading 'entities')" here - `this._config` itself was
    // undefined at that point, not just `.entities`. Guard both.
    return entityEntries(this._config).find((e) => e.entity === entityId);
  }

  _updateConfig(newConfig) {
    this._config = newConfig;
    this._sync();
    this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: newConfig }, bubbles: true, composed: true }));
  }

  _toggleEntity(entityId, checked, defaultColor) {
    // v0.9.32 fix: same `this._config` may-be-undefined race as
    // `_entryFor` - guard before reading `.entities` off it.
    let entities = entityEntries(this._config);
    if (checked) {
      if (!entities.some((e) => e.entity === entityId)) {
        entities.push({ entity: entityId, color: defaultColor });
      }
    } else {
      entities = entities.filter((e) => e.entity !== entityId);
    }
    const next = Object.assign({}, this._config, { entities });
    if (checked && next.pill_entity === entityId) delete next.pill_entity;
    this._updateConfig(next);
  }

  _setColor(entityId, color) {
    const entities = entityEntries(this._config).map((e) =>
      e.entity === entityId ? Object.assign({}, e, { color }) : e
    );
    this._updateConfig(Object.assign({}, this._config, { entities }));
  }

  // v0.9.35: optional per-entity display label. Empty input = fall back to
  // the card's automatic "strip the shared prefix" shortening, so the
  // placeholder shows exactly what the card would draw on its own.
  _setName(entityId, name) {
    const trimmed = (name || '').trim();
    const entities = entityEntries(this._config).map((e) => {
      if (e.entity !== entityId) return e;
      const next = Object.assign({}, e);
      if (trimmed) next.name = trimmed;
      else delete next.name;
      return next;
    });
    this._updateConfig(Object.assign({}, this._config, { entities }));
  }

  _setPill(entityId, checked) {
    const currentPill = this._config && this._config.pill_entity;
    const nextPill = checked ? entityId : currentPill === entityId ? undefined : currentPill;
    // Drawn as a badge *instead of* a bar, so it leaves the bar list.
    const entities = entityEntries(this._config).filter((e) => e.entity !== nextPill);
    const next = Object.assign({}, this._config, { entities, pill_entity: nextPill });
    if (nextPill === undefined) delete next.pill_entity;
    this._updateConfig(next);
  }

  _setTitle(title) {
    this._updateConfig(Object.assign({}, this._config, { title }));
  }

  // Same shortening the card itself applies, computed over the entities
  // actually on the card - shown as each row's placeholder so the admin
  // can see what the automatic label will be before overriding it.
  _prefix() {
    const shownIds = entityEntries(this._config).map((e) => e.entity);
    if (this._config && this._config.pill_entity) shownIds.push(this._config.pill_entity);
    return sharedNamePrefix(shownIds.map((id) => this._friendlyName(id)));
  }

  // `<input type="color">` only takes #rrggbb; a color name from YAML shows
  // the suggested swatch and stays untouched until the admin picks another.
  _swatch(entry, defaultColor) {
    const color = entry && entry.color;
    return /^#[0-9a-f]{6}$/i.test(color || '') ? color : defaultColor;
  }

  /** Bring the existing inputs in line with the config, without a rebuild. */
  _sync() {
    const prefix = this._prefix();
    const focused = this.shadowRoot.activeElement;
    this.shadowRoot.querySelectorAll('.row').forEach((row) => {
      const entityId = row.dataset.entity;
      const entry = this._entryFor(entityId);
      const color = row.querySelector('.color');
      const label = row.querySelector('.label');
      row.querySelector('.incl').checked = !!entry;
      row.querySelector('.pill').checked = !!this._config && this._config.pill_entity === entityId;
      color.disabled = label.disabled = !entry;
      row.querySelector('.reset').disabled = !entry;
      if (color !== focused) color.value = this._swatch(entry, row.dataset.defaultColor);
      if (label !== focused) label.value = (entry && entry.name) || '';
      label.placeholder = stripPrefix(this._friendlyName(entityId), prefix);
    });
  }

  _render() {
    if (!this._hass) return;
    const entities = this._calendarEntities();
    const cfg = this._config || {};
    const prefix = this._prefix();
    const rowsHtml = entities
      .map((entityId, i) => {
        const entry = this._entryFor(entityId);
        const included = !!entry;
        const isPill = cfg.pill_entity === entityId;
        const defaultColor = guessColor(entityId, i);
        const color = this._swatch(entry, defaultColor);
        const name = this._friendlyName(entityId);
        return (
          '<div class="row" data-entity="' +
          esc(entityId) +
          '" data-default-color="' +
          esc(defaultColor) +
          '">' +
          '<input type="checkbox" class="incl" ' +
          (included ? 'checked' : '') +
          '>' +
          '<input type="color" class="color" value="' +
          esc(color) +
          '" ' +
          (included ? '' : 'disabled') +
          '>' +
          '<button class="reset" type="button" ' +
          (included ? '' : 'disabled') +
          ' title="Vrátit doporučenou barvu" aria-label="Vrátit doporučenou barvu">↺</button>' +
          '<span class="name" title="' +
          esc(name) +
          '">' +
          esc(name) +
          '</span>' +
          '<input type="text" class="label" value="' +
          esc((entry && entry.name) || '') +
          '" placeholder="' +
          esc(stripPrefix(name, prefix)) +
          '" title="Vlastní popisek na kartě (prázdné = automaticky zkrácený název)" ' +
          (included ? '' : 'disabled') +
          '>' +
          '<label class="pill-toggle"><input type="checkbox" class="pill" ' +
          (isPill ? 'checked' : '') +
          '>tabletka</label>' +
          '</div>'
        );
      })
      .join('');

    this.shadowRoot.innerHTML =
      '<style>' +
      '.field{margin-bottom:12px;}' +
      '.field label{display:block;font-size:13px;color:var(--secondary-text-color);margin-bottom:4px;}' +
      '.field input[type=text]{width:100%;box-sizing:border-box;padding:8px;border-radius:8px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);}' +
      '.hint{font-size:12px;color:var(--secondary-text-color);margin-bottom:8px;}' +
      '.row{display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--divider-color);}' +
      '.row .name{flex:1;min-width:0;font-size:13px;color:var(--primary-text-color);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}' +
      '.row .label{width:110px;flex:none;font-size:12px;padding:4px 6px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);}' +
      '.row .label:disabled{opacity:0.4;}' +
      '.row .color{width:24px;height:24px;padding:0;border:none;border-radius:4px;cursor:pointer;}' +
      '.row .reset{background:none;border:none;cursor:pointer;color:var(--secondary-text-color);}' +
      '.row .reset:disabled{opacity:0.4;cursor:default;}' +
      '.pill-toggle{display:flex;align-items:center;gap:4px;font-size:12px;color:var(--secondary-text-color);}' +
      '</style>' +
      '<div class="field"><label>Titulek karty</label><input type="text" class="title" value="' +
      esc(cfg.title || '') +
      '"></div>' +
      '<div class="hint">Barvy jsou jen doporučení, klidně je přebij. Popisek nech prázdný a karta si název zkrátí sama (odřízne prefix společný všem vybraným kalendářům). "tabletka" smí být zaškrtnutá jen u jedné entity - vykreslí se jako ikonka na dni místo pruhu.</div>' +
      '<div class="rows">' +
      rowsHtml +
      '</div>';

    this.shadowRoot.querySelector('.title').addEventListener('change', (e) => this._setTitle(e.target.value));
    this.shadowRoot.querySelectorAll('.row').forEach((row) => {
      const entityId = row.dataset.entity;
      const defaultColor = row.dataset.defaultColor;
      row.querySelector('.incl').addEventListener('change', (e) => this._toggleEntity(entityId, e.target.checked, defaultColor));
      row.querySelector('.color').addEventListener('input', (e) => this._setColor(entityId, e.target.value));
      row.querySelector('.reset').addEventListener('click', () => {
        this._setColor(entityId, defaultColor);
        row.querySelector('.color').value = defaultColor;
      });
      row.querySelector('.label').addEventListener('change', (e) => this._setName(entityId, e.target.value));
      row.querySelector('.pill').addEventListener('change', (e) => this._setPill(entityId, e.target.checked));
    });
  }
}

// Guarded: the module can load twice (a leftover manual resource next to the
// automatic one), and a second `define()` throws.
if (!customElements.get('perioder-calendar-card')) {
  customElements.define('perioder-calendar-card', PerioderCalendarCard);
  customElements.define('perioder-calendar-card-editor', PerioderCalendarCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === 'perioder-calendar-card')) {
  window.customCards.push({
    type: 'perioder-calendar-card',
    name: 'Perioder – kalendář cyklu',
    description: 'Měsíční kalendář s pevnými barvami po kategoriích a vždy viditelnou ikonkou tabletky.',
    preview: true,
  });
}
