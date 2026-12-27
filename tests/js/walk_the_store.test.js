/*
 * tests/js/walk_the_store.test.js
 *
 * node --test suite for the wording fixes from the user-journey walk-through:
 * speed and size summaries, and the plain language search results.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const JS = path.join(__dirname, '..', '..', 'src', 'surveillance', 'server', 'web', 'static', 'js');

// Pull named top-level functions out of a dashboard script and run them alone,
// so the test needs no DOM for scripts that wire one up when they load.
function pick(file, names, globals = {}) {
  const src = fs.readFileSync(path.join(JS, file), 'utf8');
  const code = names.map((name) => {
    const found = src.match(new RegExp(`^function ${name}\\(.*?^}`, 'ms'));
    assert.ok(found, `${name} is in ${file}`);
    return found[0];
  }).join('\n');
  const context = vm.createContext({ ...globals });
  vm.runInContext(code, context);
  return context;
}

const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');

test('a run slower than the video is said the slow way round', () => {
  const { _speedWords } = pick('ui.js', ['_speedWords']);
  assert.equal(_speedWords(2), '2.0x faster than playback');
  assert.equal(_speedWords(0.2), '5.0x slower than playback');
});

test('an output larger than the source is not called "saved 0 B"', () => {
  const { _sizeChangeText } = pick('jobs_panel.js', ['_sizeChangeText'], { fmtBytes: (b) => `${b} B` });
  assert.equal(_sizeChangeText(100, 40), ', saved 60 B');
  assert.match(_sizeChangeText(100, 130), /30 B larger than the original/);
  assert.equal(_sizeChangeText(100, 100), ', same size as the original');
  assert.equal(_sizeChangeText(0, 100), '');
});

test('search results show words and a way to watch, not stored values', () => {
  const ctx = pick('encryption.js',
    ['_nlMomentCell', '_nlWhen', '_nlSeen', '_nlPlain', '_nlResultRow', '_nlExplainBits'],
    { escHtml: esc, _nlClock: (s) => `0:0${s}` });
  const row = ctx._nlResultRow({
    timestamp: '20261227T074038Z', camera_id: 'front_door', file_path: '/v/a.mp4',
    object_classes: '["car", "person"]', scene_type: 'parking_lot',
    time_of_day: 'dusk_dawn', dominant_color: 'unknown', seek_seconds: 3,
    person_count: 2, vehicle_count: 1,
  });
  assert.match(row, /Watch at 0:03<\/a>/);
  assert.match(row, /car, person/);
  assert.match(row, /parking lot, dawn or dusk/);
  assert.doesNotMatch(row, /\["|_dawn|20261227T|unknown/);
  assert.deepEqual([...ctx._nlExplainBits({ classes: ['person'], time_of_day: ['night'], camera: '1' })],
    ['person', 'night', 'camera 1']);
});
