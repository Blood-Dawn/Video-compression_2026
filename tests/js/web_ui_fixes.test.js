/*
 * tests/js/web_ui_fixes.test.js
 *
 * node --test suite for the S12 to S14 dashboard fixes. Each script runs in a
 * vm context with a small DOM stand-in, the way the browser loads it as a
 * classic script. Run through pytest (tests/server/test_web_ui_correctness.py).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const JS = path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web', 'static', 'js');

function el(id) {
  return {
    id, innerHTML: '', textContent: '', value: '', checked: false, disabled: false,
    style: {}, children: [], dispatchEvent() {}, appendChild(c) { this.children.push(c); },
  };
}

function load(file, extra = {}) {
  const els = {};
  const document = {
    getElementById(id) { return (els[id] = els[id] || el(id)); },
    createElement(tag) { return Object.assign(el(''), { tagName: tag, addEventListener() {} }); },
    addEventListener() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
  const ctx = Object.assign({
    document, console: { error() {}, log() {}, warn() {} },
    window: { addEventListener() {} },
    escHtml: (s) => String(s).replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';'),
    jsAttr: (s) => String(s),
    formatTimestamp: (t) => 'T' + t,
    _segCamLabel: (s) => s.camera_id,
    Event: function Event(type) { this.type = type; },
  }, extra);
  ctx.window = Object.assign(ctx.window, ctx);
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(JS, file), 'utf8'), ctx, { filename: file });
  return { ctx, els };
}

// ── files.js ─────────────────────────────────────────────────────────────────

test('home recent list renders a playable row (S12-091)', () => {
  const { ctx, els } = load('files.js');
  ctx._updateHomeRecent([{ timestamp: '20261219T100000Z', camera_id: 'cam1',
    file_path: '/v/a.mp4', playable_url: '/play/a', file_size_kb: 2048 }]);
  assert.match(els['home-rec-tbody'].innerHTML, /Play clip from T20261219T100000Z/);
});

test('loadSegments shows an error row instead of failing silently (S12-092)', async () => {
  const { ctx, els } = load('files.js', {
    fetch: async () => ({ ok: false, status: 500, json: async () => ({}) }),
  });
  await ctx.loadSegments();
  assert.match(els['segments-tbody'].innerHTML, /Could not load recordings/);
  assert.match(els['segments-tbody'].innerHTML, /500/);
});

test('files.js has no emoji (S12-093)', () => {
  const src = fs.readFileSync(path.join(JS, 'files.js'), 'utf8');
  assert.equal(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(src), false);
});

test('metrics rows open details from the keyboard (S12-094)', () => {
  const opened = [];
  const { ctx } = load('files.js');
  ctx._metricsRowClick = (i) => opened.push(i);
  const row = {};
  let prevented = false;
  ctx._onSegRowKey({ key: 'Enter', target: row, currentTarget: row, preventDefault() { prevented = true; } }, 3);
  ctx._onSegRowKey({ key: ' ', target: row, currentTarget: row, preventDefault() {} }, 4);
  ctx._onSegRowKey({ key: 'Enter', target: {}, currentTarget: row, preventDefault() {} }, 5);
  assert.deepEqual(opened, [3, 4]);
  assert.equal(prevented, true);
});

// ── autocompress.js ──────────────────────────────────────────────────────────

test('a failed retention save reverts the form to the stored policy (S12-001)', async () => {
  const calls = [];
  const fetch = async (url, opts) => {
    calls.push(opts && opts.method ? 'POST' : 'GET');
    if (opts && opts.method === 'POST') {
      return { ok: false, status: 401, json: async () => ({ error: 'login required' }) };
    }
    return { ok: true, json: async () => ({ policy: { enabled: true }, estimate: null }) };
  };
  const { ctx, els } = load('autocompress.js', { fetch });
  ctx._retRenderEstimate = () => {};
  els['ret-enabled'] = el('ret-enabled');
  els['ret-enabled'].checked = false;   // the user just switched it off
  await ctx.retentionSave();
  assert.deepEqual(calls, ['POST', 'GET']);
  assert.equal(els['ret-enabled'].checked, true, 'switch must show the stored policy');
  assert.match(els['ret-save-status'].textContent, /Not saved \(login required\)/);
});

// ── library.js ───────────────────────────────────────────────────────────────

test('browse falls back to the in-app browser when no dialog was shown (S13-038)', async () => {
  const shown = [];
  const fetch = async () => ({ ok: true, json: async () => ({ path: '', error: 'no_dialog' }) });
  const { ctx } = load('library.js', { fetch });
  ctx._showBrowseModal = (v) => shown.push(v);
  ctx._lbNavigate = async () => {};
  await ctx.browseFolderInto('library-folder');
  assert.deepEqual(shown, [true]);
});

test('a cancelled native dialog does nothing (S13-038)', async () => {
  const shown = [];
  const fetch = async () => ({ ok: true, json: async () => ({ path: '' }) });
  const { ctx } = load('library.js', { fetch });
  ctx._showBrowseModal = (v) => shown.push(v);
  await ctx.browseFolderInto('library-folder');
  assert.deepEqual(shown, []);
});

test('folder rows are buttons (S13-040)', async () => {
  const fetch = async () => ({ ok: true, json: async () => ({
    path: '/videos', is_root: false, dirs: [{ name: 'cam1', path: '/videos/cam1' }] }) });
  const { ctx, els } = load('library.js', { fetch });
  await ctx._lbNavigate('/videos');
  const list = Object.values(els).find((e) => e.children.length);
  assert.ok(list, 'a folder list was filled');
  assert.equal(list.children[0].tagName, 'button');
  assert.equal(list.children[0].type, 'button');
});

// ── profile.js ───────────────────────────────────────────────────────────────

test('a profile without background_crf does not pin it (S14-004)', () => {
  const { ctx } = load('profile.js');
  ctx.window._svcsPreset = undefined;
  // The server always fills background_crf (45) even when the file had none.
  ctx.window.SvcsProfile.apply({ mode: 'mode1', background_crf: 45 }, { mode: 'mode1' });
  assert.equal(ctx.window._svcsPreset, undefined);
  ctx.window.SvcsProfile.apply({ mode: 'mode1', background_crf: 45 }, { mode: 'mode1', background_crf: null });
  assert.equal(ctx.window._svcsPreset, undefined);
});

test('a profile that sets background_crf still applies it (S14-004)', () => {
  const { ctx } = load('profile.js');
  ctx.window.SvcsProfile.apply({ mode: 'mode1', background_crf: 40 }, { mode: 'mode1', background_crf: 40 });
  assert.equal(ctx.window._svcsPreset.background_crf, 40);
});
