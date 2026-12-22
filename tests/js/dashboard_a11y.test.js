/*
 * tests/js/dashboard_a11y.test.js
 *
 * node --test suite for the S15 and S16 dashboard fixes: the zone editor
 * works without a mouse, the section tabs report the current page, and the
 * activity drawer button reports whether it is open. Each script runs in a
 * vm context with a small DOM stand-in, the way the browser loads it.
 * Run through pytest (tests/server/test_dashboard_a11y.py).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const JS = path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web', 'static', 'js');

function el(id, extra = {}) {
  const attrs = {};
  const listeners = {};
  return Object.assign({
    id, textContent: '', value: '', style: {}, children: [], dataset: {},
    classList: {
      _s: new Set(),
      toggle(c, on) { if (on === undefined ? !this._s.has(c) : on) this._s.add(c); else this._s.delete(c); },
      contains(c) { return this._s.has(c); },
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    fire(type, evt = {}) { (listeners[type] || []).forEach((fn) => fn(evt)); },
    appendChild(c) { this.children.push(c); },
    append(...cs) { this.children.push(...cs); },
    replaceChildren() { this.children = []; },
  }, extra);
}

function load(file, extra = {}) {
  const els = {};
  const document = {
    getElementById(id) { return els[id] || null; },
    createElement(tag) { return el('', { tagName: tag }); },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    addEventListener() {},
    body: el('body'),
  };
  const ctx = Object.assign({
    document, console, window: { addEventListener() {} },
    getComputedStyle: () => ({ display: 'none' }),
  }, extra);
  ctx.window = Object.assign(ctx.window, ctx);
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(JS, file), 'utf8'), ctx, { filename: file });
  return { ctx, els, document };
}

function canvas() {
  const ctx2d = new Proxy({}, { get: () => () => {}, set: () => true });
  return el('zone-canvas', {
    width: 640, height: 360,
    getContext: () => ctx2d,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 640, height: 360 }),
    captured: null,
    setPointerCapture(id) { this.captured = id; },
  });
}

function zoneSetup(values = {}) {
  const loaded = load('zone_editor.js');
  const { els } = loaded;
  els['zone-canvas'] = canvas();
  els['zone-shape-list'] = el('zone-shape-list');
  els['zone-editor-status'] = el('zone-editor-status');
  for (const [id, v] of Object.entries(Object.assign({ 'zone-draw-mode': 'exclude' }, values))) {
    els[id] = el(id, { value: v });
  }
  return loaded;
}

test('a shape can be added by typing coordinates (S15-055, S16-017)', () => {
  const { ctx, els } = zoneSetup({ 'zone-x1': '10', 'zone-y1': '20', 'zone-x2': '50', 'zone-y2': '60' });
  ctx.zoneEditorAddFromInputs();
  const list = els['zone-shape-list'].children;
  assert.equal(list.length, 1);
  assert.match(list[0].children[0].textContent, /Exclude region from 10%, 20% to 50%, 60%/);
  assert.match(els['zone-canvas'].getAttribute('aria-label'), /1 exclude regions/);
});

test('typed coordinates outside 0 to 100 are refused with a message', () => {
  const { ctx, els } = zoneSetup({ 'zone-x1': '10', 'zone-y1': '20', 'zone-x2': '150', 'zone-y2': '60' });
  ctx.zoneEditorAddFromInputs();
  assert.equal(els['zone-shape-list'].children.length, 0);
  assert.match(els['zone-editor-status'].textContent, /0 to 100/);
});

test('each shape in the list has a named Delete button that removes it', () => {
  const { ctx, els } = zoneSetup({
    'zone-draw-mode': 'line', 'zone-shape-id': 'gate',
    'zone-x1': '0', 'zone-y1': '50', 'zone-x2': '100', 'zone-y2': '50',
  });
  ctx.zoneEditorAddFromInputs();
  const del = els['zone-shape-list'].children[0].children[1];
  assert.equal(del.textContent, 'Delete');
  assert.match(del.getAttribute('aria-label'), /Delete Crossing line gate/);
  del.fire('click');
  assert.equal(els['zone-shape-list'].children.length, 0);
  assert.match(els['zone-canvas'].getAttribute('aria-label'), /No shapes yet/);
});

test('drawing uses pointer events, so touch and pen work', async () => {
  const fetch = async () => ({ json: async () => ({}) });
  class Img { set src(v) { this._src = v; } }
  const loaded = zoneSetup({ 'zone-camera-id': 'cam_00' });
  Object.assign(loaded.ctx, { fetch, Image: Img });
  await loaded.ctx.zoneEditorLoad();
  const c = loaded.els['zone-canvas'];
  c.fire('pointerdown', { pointerId: 7, clientX: 64, clientY: 36, preventDefault() {} });
  c.fire('pointermove', { pointerId: 7, clientX: 320, clientY: 180 });
  c.fire('pointerup', { pointerId: 7 });
  assert.equal(c.captured, 7);
  assert.equal(loaded.els['zone-shape-list'].children.length, 1);
});

test('switchTab marks the current section with aria-current (S16-015)', () => {
  const btns = ['home', 'library'].map((t) => el('', { dataset: { tab: t } }));
  btns[0].setAttribute('aria-current', 'page');
  const loaded = load('metrics.js');
  loaded.document.querySelectorAll = (sel) => (sel === '.tab-btn' ? btns : []);
  loaded.ctx.switchTab('library');
  assert.equal(btns[0].getAttribute('aria-current'), null);
  assert.equal(btns[1].getAttribute('aria-current'), 'page');
});

test('the activity button reports whether the drawer is open (S16-015)', () => {
  const loaded = load('global_status.js');
  loaded.els['global-drawer'] = el('global-drawer');
  loaded.els['global-activity-toggle'] = el('global-activity-toggle');
  loaded.ctx.toggleGlobalStatus();
  assert.equal(loaded.els['global-activity-toggle'].getAttribute('aria-expanded'), 'true');
  loaded.ctx.toggleGlobalStatus();
  assert.equal(loaded.els['global-activity-toggle'].getAttribute('aria-expanded'), 'false');
});
