/*
 * tests/js/inline_events.test.js
 *
 * node --test suite for static/js/inline_events.js, the delegated dispatcher
 * that replaced the inline on* attributes. Runs the script in a vm context
 * with a small DOM stand-in. Run through pytest
 * (tests/security/test_no_inline_handlers.py).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const FILE = path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web',
  'static', 'js', 'inline_events.js');

function node(attrs = {}, parent = null, props = {}) {
  return Object.assign({
    nodeType: 1, parentElement: parent, style: {}, value: '', checked: false, open: false,
    hasAttribute(k) { return k in attrs; },
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    getBoundingClientRect() { return {}; },
  }, props);
}

function boot(calls) {
  const listeners = {};
  const byId = {};
  const document = {
    addEventListener(type, fn, capture) { (listeners[type] = listeners[type] || []).push({ fn, capture: !!capture }); },
    getElementById(id) { return (byId[id] = byId[id] || { id, textContent: '', value: '' }); },
  };
  const ctx = {
    document, console: { error(...a) { calls.errors.push(a); } },
    Proxy, JSON, Object, Array, String,
    record: (name) => (...args) => calls.log.push([name, ...args]),
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(FILE, 'utf8'), ctx);
  return {
    ctx, byId,
    fire(type, target, extra = {}) {
      const ev = Object.assign({ type, target, preventDefault() { calls.log.push(['prevented']); } }, extra);
      for (const l of listeners[type] || []) l.fn(ev);
    },
    listeners,
  };
}

test('click calls a global function with JSON arguments and tokens', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.openThing = (...a) => calls.log.push(['openThing', ...a.map((x) => (x && x.tag) || x)]);
  const btn = node({ 'data-on-click': 'openThing', 'data-args-click': '["a", 2, "$this"]' }, null, { tag: 'BTN' });
  page.fire('click', btn);
  assert.deepEqual(calls.log, [['openThing', 'a', 2, 'BTN']]);
});

test('an argument with quotes and backslashes arrives unchanged', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.take = (v) => calls.log.push(v);
  const evil = "C:\\Users\\k\\x';alert(1);'.mp4";
  const btn = node({ 'data-on-click': 'take', 'data-args-click': JSON.stringify([evil]) });
  page.fire('click', btn);
  assert.deepEqual(calls.log, [evil]);
});

test('a click on a child reaches the ancestor handler unless stop is set', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.row = () => calls.log.push('row');
  page.ctx.btn = () => calls.log.push('btn');
  const row = node({ 'data-on-click': 'row' });
  const stopper = node({ 'data-on-click': 'btn', 'data-stop-click': '' }, row);
  const plain = node({ 'data-on-click': 'btn' }, row);
  page.fire('click', stopper);
  assert.deepEqual(calls.log, ['btn']);
  calls.log.length = 0;
  page.fire('click', plain);
  assert.deepEqual(calls.log, ['btn', 'row']);
});

test('data-prevent calls preventDefault and several names run in order', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.one = () => calls.log.push('one');
  page.ctx.two = () => calls.log.push('two');
  page.fire('click', node({ 'data-on-click': 'one two', 'data-prevent-click': '' }));
  assert.deepEqual(calls.log, [['prevented'], 'one', 'two']);
});

test('dotted paths call the method on its owner', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.Obj = { v: 7, go() { calls.log.push(this.v); } };
  page.fire('click', node({ 'data-on-click': 'Obj.go' }));
  assert.deepEqual(calls.log, [7]);
});

test('$event reports the element that carries the handler as currentTarget', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  const row = node({ 'data-on-keydown': 'onKey', 'data-args-keydown': '["$event", 3]' });
  const child = node({}, row);
  page.ctx.onKey = (ev, i) => calls.log.push([ev.currentTarget === row, ev.target === child, ev.key, i]);
  page.fire('keydown', child, { key: 'x' });
  assert.deepEqual(calls.log, [[true, true, 'x', 3]]);
});

test('non-bubbling events are caught in capture and only match the target', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.h = () => calls.log.push('h');
  assert.ok(page.listeners.focus.every((l) => l.capture));
  const row = node({ 'data-on-focus': 'h' });
  page.fire('focus', node({}, row));
  assert.deepEqual(calls.log, []);
  page.fire('focus', row);
  assert.deepEqual(calls.log, ['h']);
});

test('built-ins: enter key, ifopen, mirror, set-value, style', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.ctx.go = () => calls.log.push('go');
  page.fire('keydown', node({ 'data-on-keydown': '@enter', 'data-args-keydown': '["go"]' }), { key: 'a' });
  page.fire('keydown', node({ 'data-on-keydown': '@enter', 'data-args-keydown': '["go"]' }), { key: 'Enter' });
  assert.deepEqual(calls.log, ['go']);

  calls.log.length = 0;
  page.ctx.refresh = () => calls.log.push('refresh');
  page.fire('toggle', node({ 'data-on-toggle': '@ifopen', 'data-args-toggle': '["refresh","missing"]' }, null, { open: false }));
  page.fire('toggle', node({ 'data-on-toggle': '@ifopen', 'data-args-toggle': '["refresh","missing"]' }, null, { open: true }));
  assert.deepEqual(calls.log, ['refresh']);

  page.fire('input', node({ 'data-on-input': '@mirror', 'data-args-input': '["out", 2]' }, null, { value: '0.5' }));
  assert.equal(page.byId.out.textContent, '0.50');
  page.fire('input', node({ 'data-on-input': '@mirror', 'data-args-input': '["raw"]' }, null, { value: '4' }));
  assert.equal(page.byId.raw.textContent, '4');

  page.fire('click', node({ 'data-on-click': '@set-value', 'data-args-click': '["box","https://x/y"]' }));
  assert.equal(page.byId.box.value, 'https://x/y');

  const el = node({ 'data-on-mouseover': '@style', 'data-args-mouseover': '[{"color":"red"}]' });
  page.fire('mouseover', el);
  assert.equal(el.style.color, 'red');
});

test('an unknown function logs an error instead of throwing', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  page.fire('click', node({ 'data-on-click': 'nope' }));
  assert.equal(calls.errors.length, 1);
});

test('svcsOn builds escaped attributes that round-trip through the dispatcher', () => {
  const calls = { log: [], errors: [] };
  const page = boot(calls);
  const attrs = page.ctx.svcsOn('click', 'take', ['a"b<c>&d', 5], { stop: true });
  assert.ok(attrs.includes('data-stop-click'));
  assert.ok(!attrs.includes('<c>'));
  assert.ok(attrs.includes('&quot;'));
});
