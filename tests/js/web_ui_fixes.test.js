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

const WEB = path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web');
const JS = path.join(WEB, 'static', 'js');
// Only ids that really exist in the page resolve, so a script that drives an
// element the template no longer has fails here instead of passing on a stub.
const TEMPLATE_IDS = new Set(
  [...fs.readFileSync(path.join(WEB, 'templates', 'index.html'), 'utf8')
    .matchAll(/\bid\s*=\s*"([^"{]+)"/g)].map((m) => m[1]));

function el(id) {
  return {
    id, innerHTML: '', textContent: '', value: '', checked: false, disabled: false,
    style: {}, children: [], dispatchEvent() {}, appendChild(c) { this.children.push(c); },
  };
}

function load(file, extra = {}) {
  const els = {};
  const document = {
    getElementById(id) {
      if (!TEMPLATE_IDS.has(id) && !(extra.extraIds || []).includes(id)) return null;
      return (els[id] = els[id] || el(id));
    },
    createElement(tag) { return Object.assign(el(''), { tagName: tag, addEventListener() {} }); },
    addEventListener() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
  const ctx = Object.assign({
    document, console: { error() {}, log() {}, warn() {} },
    window: { addEventListener() {} },
    escHtml: (s) => String(s).replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';'),
    svcsOn: () => '',
    formatTimestamp: (t) => 'T' + t,
    _segCamLabel: (s) => s.camera_id,
    Event: function Event(type) { this.type = type; },
  }, extra);
  ctx.window = Object.assign(ctx.window, ctx);
  vm.createContext(ctx);
  for (const name of [].concat(file)) {
    vm.runInContext(fs.readFileSync(path.join(JS, name), 'utf8'), ctx, { filename: name });
  }
  return { ctx, els };
}

// files.js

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

// autocompress.js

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

// folder_browser.js

test('browse falls back to the in-app browser when no dialog was shown (S13-038)', async () => {
  const shown = [];
  const fetch = async () => ({ ok: true, json: async () => ({ path: '', error: 'no_dialog' }) });
  const { ctx } = load(['library.js', 'folder_browser.js'], { fetch });
  ctx._showBrowseModal = (v) => shown.push(v);
  ctx._lbNavigate = async () => {};
  await ctx.browseFolderInto('library-folder');
  assert.deepEqual(shown, [true]);
});

test('a cancelled native dialog does nothing (S13-038)', async () => {
  const shown = [];
  const fetch = async () => ({ ok: true, json: async () => ({ path: '' }) });
  const { ctx } = load(['library.js', 'folder_browser.js'], { fetch });
  ctx._showBrowseModal = (v) => shown.push(v);
  await ctx.browseFolderInto('library-folder');
  assert.deepEqual(shown, []);
});

test('folder rows are buttons (S13-040)', async () => {
  const fetch = async () => ({ ok: true, json: async () => ({
    path: '/videos', is_root: false, dirs: [{ name: 'cam1', path: '/videos/cam1' }] }) });
  const { ctx, els } = load(['library.js', 'folder_browser.js'], { fetch });
  await ctx._lbNavigate('/videos');
  const list = Object.values(els).find((e) => e.children.length);
  assert.ok(list, 'a folder list was filled');
  assert.equal(list.children[0].tagName, 'button');
  assert.equal(list.children[0].type, 'button');
});

// profile.js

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

// Audit 2 (A11)

const _SEG = {
  timestamp: '20261219T100000Z', camera_id: 'cam1', file_path: '/v/a.mp4', playable_url: '/play/a',
  file_size_kb: 2048, roi_count: 3, duration_s: 10, vehicle_count: 1, person_count: 0,
  object_type: 'vehicle', time_of_day: 'day',
};

function loadSegmentsEnv(segments) {
  const { ctx, els } = load('files.js', {
    fetch: async () => ({ ok: true, status: 200, json: async () => ({ segments }) }),
    numText: (v) => String(Number(v) || 0), _segMode: () => 'mode1', _segCodec: () => ' - ', _segModeColor: () => 'red', _colorSwatch: () => '#000',
    _updateCompressionRatio() {}, _updateLibrarySummary() {},
  });
  const tbody = ctx.document.getElementById('segments-tbody');
  let writes = 0;
  let html = '';
  Object.defineProperty(tbody, 'innerHTML', { get: () => html, set: (v) => { writes++; html = v; } });
  return { ctx, tbody, writes: () => writes };
}

test('identical segment data does not rebuild the table (A11-004)', async () => {
  const env = loadSegmentsEnv([_SEG]);
  await env.ctx.loadSegments();
  await env.ctx.loadSegments();
  assert.equal(env.writes(), 1);
});

test('segment rows escape the timestamp and ignore inherited tag names (A11-008)', async () => {
  const env = loadSegmentsEnv([{ ..._SEG, time_of_day: 'constructor' }]);
  env.ctx.formatTimestamp = () => '<img src=x onerror=1>';
  await env.ctx.loadSegments();
  assert.equal(env.tbody.innerHTML.includes('<img'), false);
  assert.equal(env.tbody.innerHTML.includes('function'), false);
});

test('hidden tabs skip every poll (A11-004)', () => {
  const timers = [];
  let fetches = 0;
  const { ctx } = load('status.js', {
    setInterval: (fn) => { timers.push(fn); return timers.length; }, clearInterval() {},
    statusInterval: null, storageInterval: null, segmentsInterval: null, jobsInterval: null,
    savingsInterval: null,
    loadSegments() { fetches++; }, loadRecentJobs() {},
    fetch: async () => { fetches++; return { ok: true, json: async () => ({}) }; },
  });
  ctx.document.hidden = true;
  ctx.startPolling();
  fetches = 0; // startPolling primes two panels once; only the timers are under test
  timers.forEach((fn) => fn());
  assert.equal(fetches, 0);
  ctx.document.hidden = false;
  timers.forEach((fn) => fn());
  assert.ok(fetches > 0);
});

test('a password with edge spaces is sent unchanged (A11-009)', async () => {
  let body = null;
  const { ctx, els } = load('encryption.js', {
    fetch: async (url, opts) => { body = JSON.parse(opts.body); return { ok: false, json: async () => ({}) }; },
  });
  ctx.document.querySelector = () => ({ value: 'password' });
  ctx.document.getElementById('enc-src-path').value = '/v/a.mp4';
  ctx.document.getElementById('enc-password').value = ' a ';
  await ctx.doEncryptFile();
  assert.equal(body.password, ' a ');
});

test('no id looked up by a script is missing from the page (A11-001)', () => {
  // Elements that are created at run time, or are null-guarded leftovers.
  const allowed = new Set([
    'phone-toasts', 'theme-toggle', 'usage-consent-banner', 'jobs-summary', 'library-filter-toggle',
    'demo-src-display', 'demo-src-status', 'metrics-enc-badge', 'resize-divider-v',
    'home-log-section', 'home-vsplit', 'home-recordings', 'home-rec-scroll',
  ]);
  const missing = [];
  for (const f of fs.readdirSync(JS).filter((n) => n.endsWith('.js'))) {
    const text = fs.readFileSync(path.join(JS, f), 'utf8');
    for (const m of text.matchAll(/getElementById\(\s*['"]([^'"]+)['"]\s*\)/g)) {
      const inMarkup = new RegExp(`id=\\\\?["']${m[1]}\\\\?["']`).test(text);
      if (!TEMPLATE_IDS.has(m[1]) && !allowed.has(m[1]) && !inMarkup) missing.push(`${f}: ${m[1]}`);
    }
  }
  assert.deepEqual(missing, []);
});

test('scripts share one scope without redeclaring a global (A11-005)', () => {
  const html = fs.readFileSync(path.join(WEB, 'templates', 'index.html'), 'utf8');
  const files = [...html.matchAll(/filename='(js\/[^']+\.js)'/g)].map((m) => m[1])
    .filter((f) => !f.startsWith('js/vendor/'));
  const seen = new Map();
  const dups = [];
  for (const f of files) {
    const text = fs.readFileSync(path.join(WEB, 'static', f), 'utf8');
    for (const m of text.matchAll(/^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:const|let|var)\s+([A-Za-z_$][\w$]*)/gm)) {
      const name = m[1] || m[2];
      if (seen.has(name) && seen.get(name) !== f) dups.push(`${name}: ${seen.get(name)} and ${f}`);
      seen.set(name, seen.get(name) || f);
    }
  }
  assert.deepEqual(dups, []);
});

// visual_search.js

for (const [kind, indexes] of [['download', true], ['index', false]]) {
  test(`picture search after a ${kind} job ${indexes ? 'indexes first' : 'searches'}`, async () => {
    const calls = [];
    const timers = [];
    const status = {
      installed: true, clips: 3, indexed: 0, job: { kind, running: false, error: null },
    };
    const { ctx, els } = load('visual_search.js', {
      setTimeout: (fn) => timers.push(fn),
      clearTimeout() {},
      fetch: async (url) => {
        calls.push(url.split('?')[0]);
        const body = url.endsWith('/status') ? status
          : url.endsWith('/index') ? { started: true }
            : { count: 0, segments: [] };
        return { ok: true, status: 200, json: async () => body };
      },
    });
    els['nl-search-q'] = ctx.document.getElementById('nl-search-q');
    els['nl-search-q'].value = 'red truck';
    ctx._vsWait();
    await timers[0]();
    await new Promise((done) => setImmediate(done));
    assert.equal(calls.includes('/api/visual_search/index'), indexes);
    assert.equal(calls.includes('/api/visual_search'), !indexes);
  });
}
