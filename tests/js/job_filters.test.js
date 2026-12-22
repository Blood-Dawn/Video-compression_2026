/*
 * tests/js/job_filters.test.js
 *
 * node --test suite for src/surveillance/server/web/static/js/job_filters.js (the pure filter and
 * sort logic behind the Recent Jobs list). Run directly with
 *   node --test tests/js/*.test.js
 * or through pytest (tests/server/test_job_filters_js.py runs it when node exists).
 *
 * Author: Bloodawn (KheivenD), 2026-12-06 (Recent Jobs filter and sort).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const JF = require(path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web', 'static', 'js', 'job_filters.js'));

const MB = 1024 * 1024;
// Fixed "now": local noon on 2026-12-06, so day windows are deterministic.
const NOW = new Date(2026, 11, 6, 12, 0, 0).getTime() / 1000;
const at = (y, m, d, h = 12) => new Date(y, m - 1, d, h, 0, 0).getTime() / 1000;

function job(over) {
  return Object.assign({
    kind: 'pipeline', label: 'clip.mp4', status: 'completed',
    started_at: null, ended_at: NOW - 60, elapsed_s: 30,
    counts: { mode: 'mode0' }, bytes_in: 100 * MB, bytes_out: 10 * MB, files: [],
  }, over);
}

const JOBS = [
  job({ label: 'road.mp4',  counts: { mode: 'mode0', preset: 'highway' }, bytes_in: 200 * MB, bytes_out: 40 * MB, ended_at: at(2026, 12, 6, 9), elapsed_s: 50 }),
  job({ label: 'porch.mp4', counts: { mode: 'mode1' }, bytes_in: 50 * MB, bytes_out: 5 * MB, ended_at: at(2026, 12, 5), elapsed_s: 10 }),
  job({ label: 'yard.mp4',  counts: { mode: 'mode3', preset: 'night' }, bytes_in: 80 * MB, bytes_out: 2 * MB, ended_at: at(2026, 11, 20), status: 'stopped', elapsed_s: 70 }),
  job({ kind: 'autocompress', label: 'C:/watch', counts: { compressed: 3, mode: 'mode2' }, bytes_in: 30 * MB, bytes_out: 27 * MB, ended_at: at(2026, 12, 1), elapsed_s: 20,
        files: [{ name: 'cam_seg1.mp4', exists: true, size: 27 * MB }] }),
  job({ kind: 'retention', label: 'cleanup', counts: { deleted: 4 }, bytes_in: 500 * MB, bytes_out: 0, ended_at: at(2026, 12, 6, 8), elapsed_s: 1 }),
  job({ label: 'broken.mp4', status: 'error', counts: { mode: 'mode0' }, bytes_in: 0, bytes_out: 0, ended_at: at(2026, 12, 4), elapsed_s: 2 }),
];
const labels = (list) => list.map((j) => j.label);
const view = (over) => JF.applyJobView(JOBS, Object.assign(JF.defaultState(), over), NOW);

// ── field readers ───────────────────────────────────────────────────────────

test('jobMode reads "modeN" and bare digits, rejects anything else', () => {
  assert.equal(JF.jobMode(job({ counts: { mode: 'mode2' } })), '2');
  assert.equal(JF.jobMode(job({ counts: { mode: 'MODE3' } })), '3');
  assert.equal(JF.jobMode(job({ counts: { mode: 1 } })), '1');
  assert.equal(JF.jobMode(job({ counts: { mode: 'mode7' } })), null);
  assert.equal(JF.jobMode(job({ counts: {} })), null);
  assert.equal(JF.jobMode(job({ counts: undefined })), null);
});

test('retention jobs have no input or output size (bytes_in is space freed)', () => {
  const r = JOBS[4];
  assert.equal(JF.jobInputBytes(r), null);
  assert.equal(JF.jobOutputBytes(r), null);
  assert.equal(JF.jobSavingsPct(r), null);
});

test('output bytes fall back to the files still on disk', () => {
  const j = job({ bytes_out: 0, files: [{ exists: true, size: 3 }, { exists: false, size: 99 }, { exists: true, size: 4 }] });
  assert.equal(JF.jobOutputBytes(j), 7);
});

test('savings percent is clamped to 0..100 and a grown file counts as 0', () => {
  assert.equal(JF.jobSavingsPct(job({ bytes_in: 100, bytes_out: 25 })), 75);
  assert.equal(JF.jobSavingsPct(job({ bytes_in: 100, bytes_out: 150 })), 0);
  assert.equal(JF.jobSavedBytes(job({ bytes_in: 100, bytes_out: 150 })), 0);
});

// ── sorting ─────────────────────────────────────────────────────────────────

test('default sort is newest first', () => {
  assert.deepEqual(labels(view({})),
    ['road.mp4', 'cleanup', 'porch.mp4', 'broken.mp4', 'C:/watch', 'yard.mp4']);
});

test('smallest output file first, jobs with no output size last', () => {
  assert.deepEqual(labels(view({ sort: 'out_asc' })),
    ['yard.mp4', 'porch.mp4', 'C:/watch', 'road.mp4', 'cleanup', 'broken.mp4']);
});

test('missing values sink to the end in both directions', () => {
  const out = labels(view({ sort: 'out_desc' }));
  assert.deepEqual(out.slice(0, 4), ['road.mp4', 'C:/watch', 'porch.mp4', 'yard.mp4']);
  assert.deepEqual(out.slice(4).sort(), ['broken.mp4', 'cleanup']);
});

test('best savings percent first', () => {
  assert.deepEqual(labels(view({ sort: 'savings_desc' })).slice(0, 4),
    ['yard.mp4', 'porch.mp4', 'road.mp4', 'C:/watch']);
});

test('sort is stable and never mutates the input', () => {
  const twins = [job({ label: 'a', bytes_out: 5 }), job({ label: 'b', bytes_out: 5 }), job({ label: 'c', bytes_out: 1 })];
  const before = labels(twins);
  assert.deepEqual(labels(JF.sortJobs(twins, 'out_asc')), ['c', 'a', 'b']);
  assert.deepEqual(labels(twins), before);
});

test('an unknown sort key falls back to newest first', () => {
  assert.deepEqual(labels(view({ sort: 'nope' })), labels(view({})));
});

test('name sort is case insensitive', () => {
  const list = [job({ label: 'beta' }), job({ label: 'Alpha' }), job({ label: 'gamma' })];
  assert.deepEqual(labels(JF.sortJobs(list, 'label_asc')), ['Alpha', 'beta', 'gamma']);
});

// ── filters ─────────────────────────────────────────────────────────────────

test('mode filter is multi-select', () => {
  assert.deepEqual(labels(view({ mode: ['0'] })), ['road.mp4', 'broken.mp4']);
  assert.deepEqual(labels(view({ mode: ['1', '3'] })), ['porch.mp4', 'yard.mp4']);
});

test('status, type and preset filters', () => {
  assert.deepEqual(labels(view({ status: ['stopped', 'error'] })), ['broken.mp4', 'yard.mp4']);
  assert.deepEqual(labels(view({ kind: ['autocompress'] })), ['C:/watch']);
  assert.deepEqual(labels(view({ preset: 'night' })), ['yard.mp4']);
});

test('search matches the label or an output file name, any case', () => {
  assert.deepEqual(labels(view({ q: 'PORCH' })), ['porch.mp4']);
  assert.deepEqual(labels(view({ q: 'cam_seg' })), ['C:/watch']);
  assert.deepEqual(labels(view({ q: '   ' })), labels(view({})));
});

test('date ranges: today, last 7 days, custom inclusive end day', () => {
  assert.deepEqual(labels(view({ range: 'today' })), ['road.mp4', 'cleanup']);
  assert.deepEqual(labels(view({ range: '7d' })),
    ['road.mp4', 'cleanup', 'porch.mp4', 'broken.mp4', 'C:/watch']);
  assert.deepEqual(labels(view({ range: 'custom', dateFrom: '2026-12-01', dateTo: '2026-12-05' })),
    ['porch.mp4', 'broken.mp4', 'C:/watch']);
  assert.deepEqual(labels(view({ range: 'custom', dateTo: '2026-11-30' })), ['yard.mp4']);
  // Custom with no dates set filters nothing.
  assert.equal(view({ range: 'custom' }).length, JOBS.length);
});

test('size filters are in MB and skip jobs with an unknown size', () => {
  assert.deepEqual(labels(view({ inMinMB: '60' })), ['road.mp4', 'yard.mp4']);
  assert.deepEqual(labels(view({ outMaxMB: '5' })), ['porch.mp4', 'yard.mp4']);
  assert.deepEqual(labels(view({ outMinMB: '5', outMaxMB: '30' })), ['porch.mp4', 'C:/watch']);
});

test('minimum savings percent', () => {
  assert.deepEqual(labels(view({ savingsMin: '85' })), ['porch.mp4', 'yard.mp4']);
});

test('only jobs with files on disk', () => {
  assert.deepEqual(labels(view({ hasFiles: true })), ['C:/watch']);
});

test('filters combine with AND and the sort applies after', () => {
  assert.deepEqual(labels(view({ mode: ['0', '1', '3'], status: ['completed'], sort: 'out_asc' })),
    ['porch.mp4', 'road.mp4']);
});

// ── chips, clearing and persistence ─────────────────────────────────────────

test('no chips for the default state, and sort alone is not a filter', () => {
  assert.deepEqual(JF.activeFilterChips(JF.defaultState()), []);
  assert.deepEqual(JF.activeFilterChips({ sort: 'out_asc' }), []);
});

test('each chip patch removes exactly its own filter', () => {
  let s = Object.assign(JF.defaultState(), { mode: ['0', '3'], status: ['error'], q: 'x', savingsMin: '50' });
  const chips = JF.activeFilterChips(s);
  assert.deepEqual(chips.map((c) => c.id), ['q', 'status:error', 'mode:0', 'mode:3', 'savings']);
  s = Object.assign({}, s, chips.find((c) => c.id === 'mode:0').patch);
  assert.deepEqual(s.mode, ['3']);
  assert.deepEqual(s.status, ['error']);
  assert.equal(chips.find((c) => c.id === 'mode:3').label, 'Mode 3, Object Only');
});

test('chip labels for sizes and dates', () => {
  const chips = JF.activeFilterChips({ outMinMB: '1', outMaxMB: '5', inMaxMB: '20', range: 'custom', dateFrom: '2026-12-01' });
  const byId = Object.fromEntries(chips.map((c) => [c.id, c.label]));
  assert.equal(byId.out, 'Output: 1 to 5 MB');
  assert.equal(byId.in, 'Input: at most 20 MB');
  assert.equal(byId.date, 'Date: from 2026-12-01');
});

test('clearFilters keeps the sort', () => {
  const s = JF.clearFilters(Object.assign(JF.defaultState(), { mode: ['1'], sort: 'out_asc' }));
  assert.deepEqual(s, Object.assign(JF.defaultState(), { sort: 'out_asc' }));
});

test('normalizeState drops junk from an old or edited localStorage value', () => {
  const s = JF.normalizeState({
    q: 42, status: ['completed', 'bogus'], mode: ['0', '9', 3], kind: 'pipeline',
    range: 'forever', dateFrom: 'yesterday', dateTo: '2026-12-01',
    inMinMB: '-4', outMaxMB: 'abc', savingsMin: '70', hasFiles: 'yes',
    sort: 'drop table', extra: 'ignored',
  });
  assert.deepEqual(s, Object.assign(JF.defaultState(), {
    q: '42', status: ['completed'], mode: ['0', '3'], dateTo: '2026-12-01', savingsMin: '70',
  }));
  assert.deepEqual(JF.normalizeState(null), JF.defaultState());
  assert.deepEqual(JF.normalizeState('nope'), JF.defaultState());
});

test('presetOptions lists distinct presets in order', () => {
  assert.deepEqual(JF.presetOptions(JOBS), ['highway', 'night']);
});

test('every sort key has a label, and the exports carry no dashes', () => {
  for (const [k, v] of Object.entries(JF.SORTS)) assert.ok(v.label, k);
  const text = JSON.stringify([JF.SORTS, JF.MODE_NAMES, JF.KINDS, JF.RANGES,
    JF.activeFilterChips({ outMinMB: 1, outMaxMB: 2, range: 'custom', dateFrom: '2026-12-01', dateTo: '2026-12-02' })]);
  assert.ok(!/[\u2013\u2014]/.test(text));
});
