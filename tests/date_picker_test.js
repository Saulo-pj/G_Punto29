const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');

// Browser timezone differs from Peru; the page also remains open over midnight.
process.env.TZ = 'Asia/Tokyo';
const dom = new JSDOM(`<form>
  <input id="app-date-input" value="2026-12-13" max="2026-12-14" data-today="2026-12-13" data-block-tomorrow="1">
  <button id="app-date-trigger" type="button"></button><span id="app-date-label"></span>
  <div id="app-date-calendar" hidden><span id="app-date-month"></span>
  <div id="app-date-days"></div><span id="app-date-selection"></span>
  <button id="app-date-today" type="button">Hoy</button></div></form>`, { runScripts: 'outside-only' });
const w = dom.window, d = w.document, NativeDate = w.Date;
let instant = '2026-12-14T04:59:00Z'; // Still December 13 in Lima.
w.Date = class extends NativeDate {
  constructor(...args) { super(...(args.length ? args : [instant])); }
  static now() { return new NativeDate(instant).valueOf(); }
};
let submitted = 0;
d.querySelector('form').requestSubmit = () => submitted++;
w.eval(fs.readFileSync('static/js/date-picker.js', 'utf8'));
d.getElementById('app-date-trigger').click();
assert.equal(d.querySelector('[data-date="2026-12-14"]').disabled, false);
assert.equal(d.querySelector('[data-date="2026-12-15"]').disabled, true);
d.getElementById('app-date-today').click();
assert.equal(d.getElementById('app-date-input').value, '2026-12-13');
instant = '2026-12-14T05:01:00Z';
d.getElementById('app-date-trigger').click();
assert.equal(d.getElementById('app-date-input').max, '2026-12-15');
assert.equal(d.querySelector('[data-date="2026-12-15"]').disabled, false);
d.getElementById('app-date-today').click();
assert.equal(d.getElementById('app-date-input').value, '2026-12-14');
assert.equal(submitted, 2);
dom.window.close();
console.log('Calendar: Lima dates, tomorrow, stale prior-list flag and midnight rollover passed.');
