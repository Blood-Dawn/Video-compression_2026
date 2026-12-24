'use strict';
// Holds svcs_numbers.js to the same answers as telemetry/result_numbers.py.
const test = require('node:test');
const assert = require('node:assert');
const numbers = require('../../src/surveillance/server/web/static/js/svcs_numbers.js');
const cases = require('../data/result_number_cases.json');

test('result summaries and their text match Python', () => {
  for (const c of cases.results) {
    const summary = numbers.summarizeResult(c.pairs);
    assert.deepStrictEqual(summary, c.summary);
    assert.deepStrictEqual(numbers.formatResult(summary), c.text);
  }
});

test('segment plans match Python', () => {
  for (const c of cases.plans) {
    assert.deepStrictEqual(numbers.planSegments(c.duration_s), c.plan);
  }
});
