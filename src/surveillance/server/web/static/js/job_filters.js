/*
 * src/surveillance/server/web/static/js/job_filters.js
 *
 * Filter and sort logic for the Home tab's Recent Jobs list.
 *
 * This file is the pure half: plain functions of (jobs, state) with no DOM,
 * no fetch and no globals, so the same code runs in the browser and under
 * `node --test` (tests/js/job_filters.test.js). ui.js owns the DOM half: it
 * reads the toolbar inputs into a state object, calls applyJobView(), and
 * renders whatever comes back.
 *
 * Pattern notes (see the PR for sources):
 *   - Sort is its own control, separate from the filters, with a sensible
 *     default (newest first) that is not shown as an "active filter".
 *   - Every active filter is listed as a removable chip, plus Clear all, and
 *     the header says "Showing N of M" so a filtered list never looks empty
 *     by accident.
 *   - Filters apply live; there is no Apply button for a list this small.
 *   - Sorting never mutates the input array, and jobs missing the sorted
 *     value (a retention purge has no output size) always sink to the end.
 *
 * Author: Bloodawn (KheivenD), 2026-12-06 (Recent Jobs filter and sort).
 */
(function (root) {
  'use strict';

  const MB = 1024 * 1024;
  const DAY = 86400;

  const MODES = ['0', '1', '2', '3'];
  const MODE_NAMES = {
    '0': 'Live Surveillance',
    '1': 'Event Recording',
    '2': 'Smart Compress',
    '3': 'Object Only',
  };
  const STATUSES = ['completed', 'stopped', 'error'];
  const KINDS = { pipeline: 'Manual run', autocompress: 'Auto-compress', retention: 'Cleanup', cap: 'Size cap' };
  const RANGES = { today: 'Today', '7d': 'Last 7 days', '30d': 'Last 30 days', custom: 'Custom dates' };

  const SORTS = {
    newest:        { label: 'Newest first',          value: (j) => jobEnded(j),      dir: -1 },
    oldest:        { label: 'Oldest first',          value: (j) => jobEnded(j),      dir: 1 },
    out_asc:       { label: 'Smallest output file',  value: (j) => jobOutputBytes(j), dir: 1 },
    out_desc:      { label: 'Largest output file',   value: (j) => jobOutputBytes(j), dir: -1 },
    in_asc:        { label: 'Smallest input',        value: (j) => jobInputBytes(j),  dir: 1 },
    in_desc:       { label: 'Largest input',         value: (j) => jobInputBytes(j),  dir: -1 },
    savings_desc:  { label: 'Best savings (%)',      value: (j) => jobSavingsPct(j),  dir: -1 },
    saved_desc:    { label: 'Most space saved',      value: (j) => jobSavedBytes(j),  dir: -1 },
    duration_asc:  { label: 'Fastest run',           value: (j) => jobElapsed(j),     dir: 1 },
    duration_desc: { label: 'Slowest run',           value: (j) => jobElapsed(j),     dir: -1 },
    label_asc:     { label: 'Name A to Z',           value: (j) => String(j.label || '').toLowerCase(), dir: 1 },
  };

  const DEFAULT_SORT = 'newest';

  function defaultState() {
    return {
      q: '',
      status: [],
      kind: [],
      mode: [],
      preset: '',
      range: '',
      dateFrom: '',
      dateTo: '',
      inMinMB: '',
      inMaxMB: '',
      outMinMB: '',
      outMaxMB: '',
      savingsMin: '',
      hasFiles: false,
      sort: DEFAULT_SORT,
    };
  }

  // ── Field readers: every one returns a number, a string, or null ─────────

  function _num(v) {
    if (v === null || v === undefined || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function jobEnded(j) { return _num(j && j.ended_at); }

  function jobElapsed(j) { return _num(j && j.elapsed_s); }

  /** "0".."3", or null when the job did not record a mode. */
  function jobMode(j) {
    const raw = j && j.counts ? j.counts.mode : null;
    if (raw === null || raw === undefined || raw === '') return null;
    const m = /^\s*(?:mode)?\s*([0-3])\s*$/i.exec(String(raw));
    return m ? m[1] : null;
  }

  function jobPreset(j) {
    const p = j && j.counts ? j.counts.preset : null;
    return p ? String(p) : null;
  }

  /** Source bytes. A retention purge stores space freed in bytes_in, so it has none. */
  function jobInputBytes(j) {
    if (!j || j.kind === 'retention') return null;
    const n = _num(j.bytes_in);
    return n && n > 0 ? n : null;
  }

  /** Output bytes: the recorded total, else the sum of output files still on disk. */
  function jobOutputBytes(j) {
    if (!j || j.kind === 'retention') return null;
    const n = _num(j.bytes_out);
    if (n && n > 0) return n;
    const total = (j.files || []).reduce((s, f) => s + (f && f.exists ? (_num(f.size) || 0) : 0), 0);
    return total > 0 ? total : null;
  }

  function jobSavedBytes(j) {
    const a = jobInputBytes(j), b = jobOutputBytes(j);
    return a !== null && b !== null ? Math.max(0, a - b) : null;
  }

  /** Percent of the input saved, 0 to 100 (a file that grew counts as 0). */
  function jobSavingsPct(j) {
    const a = jobInputBytes(j), b = jobOutputBytes(j);
    if (a === null || b === null) return null;
    return Math.max(0, Math.min(100, (1 - b / a) * 100));
  }

  // ── Dates ────────────────────────────────────────────────────────────────

  /** "2026-12-06" to local-midnight epoch seconds, or null. */
  function _dayStart(ymd) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(ymd || ''));
    if (!m) return null;
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return Number.isNaN(d.getTime()) ? null : d.getTime() / 1000;
  }

  /** [fromSec, toSecExclusive] for the state's date filter; either may be null. */
  function dateWindow(state, nowSec) {
    const now = nowSec !== undefined ? nowSec : Date.now() / 1000;
    const midnight = new Date(now * 1000); midnight.setHours(0, 0, 0, 0);
    const today = midnight.getTime() / 1000;
    switch (state.range) {
      case 'today': return [today, null];
      case '7d':    return [today - 6 * DAY, null];
      case '30d':   return [today - 29 * DAY, null];
      case 'custom': {
        const from = _dayStart(state.dateFrom);
        const toDay = _dayStart(state.dateTo);
        // dateTo is inclusive: keep the whole day. DST-safe via Date math.
        let to = null;
        if (toDay !== null) {
          const d = new Date(toDay * 1000); d.setDate(d.getDate() + 1);
          to = d.getTime() / 1000;
        }
        return [from, to];
      }
      default: return [null, null];
    }
  }

  // ── Filtering ────────────────────────────────────────────────────────────

  function _inRange(value, minMB, maxMB, scale) {
    const lo = _num(minMB), hi = _num(maxMB);
    if (lo === null && hi === null) return true;
    if (value === null) return false;          // unknown size never matches a size filter
    if (lo !== null && value < lo * scale) return false;
    if (hi !== null && value > hi * scale) return false;
    return true;
  }

  function _matchesText(j, q) {
    if (!q) return true;
    const needle = q.toLowerCase();
    if (String(j.label || '').toLowerCase().includes(needle)) return true;
    return (j.files || []).some((f) => String((f && f.name) || '').toLowerCase().includes(needle));
  }

  function matchesJob(j, state, nowSec) {
    const s = state || defaultState();
    if (!j) return false;
    if (s.status && s.status.length && !s.status.includes(String(j.status || 'completed'))) return false;
    if (s.kind && s.kind.length && !s.kind.includes(String(j.kind || ''))) return false;
    if (s.mode && s.mode.length && !s.mode.includes(jobMode(j))) return false;
    if (s.preset && jobPreset(j) !== s.preset) return false;
    if (s.hasFiles && !(j.files || []).some((f) => f && f.exists)) return false;
    if (!_matchesText(j, String(s.q || '').trim())) return false;

    const [from, to] = dateWindow(s, nowSec);
    const ended = jobEnded(j);
    if ((from !== null || to !== null) && ended === null) return false;
    if (from !== null && ended < from) return false;
    if (to !== null && ended >= to) return false;

    if (!_inRange(jobInputBytes(j), s.inMinMB, s.inMaxMB, MB)) return false;
    if (!_inRange(jobOutputBytes(j), s.outMinMB, s.outMaxMB, MB)) return false;

    const minPct = _num(s.savingsMin);
    if (minPct !== null) {
      const pct = jobSavingsPct(j);
      if (pct === null || pct < minPct) return false;
    }
    return true;
  }

  function filterJobs(jobs, state, nowSec) {
    return (jobs || []).filter((j) => matchesJob(j, state, nowSec));
  }

  // ── Sorting ──────────────────────────────────────────────────────────────

  // Own keys only: a state value such as "constructor" must not reach the
  // prototype's members.
  function own(table, key) {
    return Object.prototype.hasOwnProperty.call(table, key);
  }

  /** Stable, non-mutating sort. Missing values always go last. */
  function sortJobs(jobs, sortKey) {
    const spec = own(SORTS, sortKey) ? SORTS[sortKey] : SORTS[DEFAULT_SORT];
    return (jobs || [])
      .map((j, i) => ({ j, i, v: spec.value(j) }))
      .sort((a, b) => {
        const an = a.v === null || a.v === undefined, bn = b.v === null || b.v === undefined;
        if (an !== bn) return an ? 1 : -1;
        if (!an && a.v !== b.v) {
          if (typeof a.v === 'string') return a.v.localeCompare(b.v) * spec.dir;
          return (a.v < b.v ? -1 : 1) * spec.dir;
        }
        return a.i - b.i;
      })
      .map((x) => x.j);
  }

  /** Filter then sort: what the list should show. */
  function applyJobView(jobs, state, nowSec) {
    const s = state || defaultState();
    return sortJobs(filterJobs(jobs, s, nowSec), s.sort);
  }

  // ── Active filter chips ──────────────────────────────────────────────────

  function _mbText(lo, hi) {
    const a = _num(lo), b = _num(hi);
    if (a !== null && b !== null) return a + ' to ' + b + ' MB';
    if (a !== null) return 'at least ' + a + ' MB';
    return 'at most ' + b + ' MB';
  }

  /**
   * One chip per active filter: {id, label, patch}. Applying ``patch`` to the
   * state removes just that filter. The sort is not a filter, so it never
   * shows up here.
   */
  function activeFilterChips(state) {
    const s = Object.assign(defaultState(), state || {});
    const chips = [];
    const q = String(s.q || '').trim();
    if (q) chips.push({ id: 'q', label: 'Name: "' + q + '"', patch: { q: '' } });
    s.status.forEach((v) => chips.push({
      id: 'status:' + v, label: 'Status: ' + v,
      patch: { status: s.status.filter((x) => x !== v) },
    }));
    s.kind.forEach((v) => chips.push({
      id: 'kind:' + v, label: 'Type: ' + (own(KINDS, v) ? KINDS[v] : v),
      patch: { kind: s.kind.filter((x) => x !== v) },
    }));
    s.mode.forEach((v) => chips.push({
      id: 'mode:' + v, label: 'Mode ' + v + (own(MODE_NAMES, v) ? ', ' + MODE_NAMES[v] : ''),
      patch: { mode: s.mode.filter((x) => x !== v) },
    }));
    if (s.preset) chips.push({ id: 'preset', label: 'Preset: ' + s.preset, patch: { preset: '' } });
    if (s.range === 'custom') {
      if (s.dateFrom || s.dateTo) {
        const label = s.dateFrom && s.dateTo ? s.dateFrom + ' to ' + s.dateTo
          : s.dateFrom ? 'from ' + s.dateFrom : 'until ' + s.dateTo;
        chips.push({ id: 'date', label: 'Date: ' + label, patch: { range: '', dateFrom: '', dateTo: '' } });
      }
    } else if (s.range && own(RANGES, s.range)) {
      chips.push({ id: 'date', label: 'Date: ' + RANGES[s.range], patch: { range: '' } });
    }
    if (_num(s.inMinMB) !== null || _num(s.inMaxMB) !== null) {
      chips.push({ id: 'in', label: 'Input: ' + _mbText(s.inMinMB, s.inMaxMB), patch: { inMinMB: '', inMaxMB: '' } });
    }
    if (_num(s.outMinMB) !== null || _num(s.outMaxMB) !== null) {
      chips.push({ id: 'out', label: 'Output: ' + _mbText(s.outMinMB, s.outMaxMB), patch: { outMinMB: '', outMaxMB: '' } });
    }
    if (_num(s.savingsMin) !== null) {
      chips.push({ id: 'savings', label: 'Saved at least ' + _num(s.savingsMin) + '%', patch: { savingsMin: '' } });
    }
    if (s.hasFiles) chips.push({ id: 'hasFiles', label: 'Has files on disk', patch: { hasFiles: false } });
    return chips;
  }

  /** Reset every filter, keep the chosen sort. */
  function clearFilters(state) {
    return Object.assign(defaultState(), { sort: (state && state.sort) || DEFAULT_SORT });
  }

  /** Distinct presets present in the jobs, sorted, for the Preset dropdown. */
  function presetOptions(jobs) {
    const seen = new Set();
    (jobs || []).forEach((j) => { const p = jobPreset(j); if (p) seen.add(p); });
    return Array.from(seen).sort((a, b) => a.localeCompare(b));
  }

  // ── Persistence (localStorage JSON) ──────────────────────────────────────

  /**
   * Rebuild a state from untrusted JSON (an old or hand-edited localStorage
   * value). Unknown keys are dropped and every field is coerced to the type
   * the filters expect, so a bad value can never break the list.
   */
  function normalizeState(raw) {
    const s = defaultState();
    if (!raw || typeof raw !== 'object') return s;
    const str = (v) => (typeof v === 'string' || typeof v === 'number' ? String(v) : '');
    const list = (v, allowed) => (Array.isArray(v) ? v.map(String).filter((x) => allowed.includes(x)) : []);
    s.q = str(raw.q).slice(0, 200);
    s.status = list(raw.status, STATUSES);
    s.kind = list(raw.kind, Object.keys(KINDS));
    s.mode = list(raw.mode, MODES);
    s.preset = str(raw.preset).slice(0, 100);
    s.range = Object.prototype.hasOwnProperty.call(RANGES, raw.range) ? raw.range : '';
    s.dateFrom = _dayStart(raw.dateFrom) !== null ? String(raw.dateFrom) : '';
    s.dateTo = _dayStart(raw.dateTo) !== null ? String(raw.dateTo) : '';
    ['inMinMB', 'inMaxMB', 'outMinMB', 'outMaxMB', 'savingsMin'].forEach((k) => {
      const n = _num(raw[k]);
      s[k] = n !== null && n >= 0 ? String(n) : '';
    });
    s.hasFiles = raw.hasFiles === true;
    s.sort = Object.prototype.hasOwnProperty.call(SORTS, raw.sort) ? raw.sort : DEFAULT_SORT;
    return s;
  }

  const api = {
    MODES, MODE_NAMES, STATUSES, KINDS, RANGES, SORTS, DEFAULT_SORT,
    defaultState, normalizeState, clearFilters,
    jobMode, jobPreset, jobInputBytes, jobOutputBytes, jobSavedBytes, jobSavingsPct,
    dateWindow, matchesJob, filterJobs, sortJobs, applyJobView,
    activeFilterChips, presetOptions,
  };

  if (typeof module === 'object' && module.exports) module.exports = api;
  root.JobFilters = api;
})(typeof window !== 'undefined' ? window : globalThis);
