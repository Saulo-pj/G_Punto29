const assert = require('node:assert/strict');
const fs = require('node:fs');
let JSDOM;
try { ({JSDOM} = require('jsdom')); }
catch (_) { ({JSDOM} = require('../.codex-test-deps/node/node_modules/jsdom')); }

const dom = new JSDOM(`
  <form class="quick-add-form" method="POST" action="/checklist">
    <input type="hidden" name="action" value="add_item">
    <button type="submit" class="btn-add" aria-pressed="false">+</button>
  </form>
  <form class="quick-add-form" method="POST" action="/checklist">
    <input type="hidden" name="action" value="remove_selected">
    <button type="submit" class="btn-selected" aria-pressed="true">ok</button>
  </form>
`, {url: 'http://127.0.0.1:5000/checklist', runScripts: 'outside-only'});
const {window: w} = dom;
const domReady = new Promise(resolve => w.document.addEventListener('DOMContentLoaded', resolve, {once: true}));
let resolveAdd, rejectRemove;
w.LocalFirst = {
  save: (_url, {body}) => {
    return body.get('action') === 'add_item'
      ? new Promise(resolve => { resolveAdd = resolve; })
      : new Promise((_resolve, reject) => { rejectRemove = reject; });
  },
  toast() {}
};
w.eval(fs.readFileSync('static/js/checklist.js', 'utf8'));

const tick = () => new Promise(resolve => setImmediate(resolve));
const submit = (form, button) => {
  const event = new w.Event('submit', {bubbles: true, cancelable: true});
  Object.defineProperty(event, 'submitter', {value: button});
  form.dispatchEvent(event);
};
const click = button => {
  button.addEventListener('click', event => event.preventDefault(), {once: true});
  button.dispatchEvent(new w.MouseEvent('click', {bubbles: true, cancelable: true}));
};
(async () => {
  await domReady;
  const forms = w.document.querySelectorAll('.quick-add-form');
  const addForm = forms[0], addButton = addForm.querySelector('button');
  click(addButton);
  submit(addForm, addButton);
  assert(addButton.classList.contains('btn-selected'), 'Add should select immediately');
  assert.equal(addButton.getAttribute('aria-pressed'), 'true');
  assert(addButton.classList.contains('jelly-wobble'), 'Click should start the jelly animation');
  assert.equal(addForm.querySelector('[name="action"]').value, 'remove_selected');
  resolveAdd({queued: false});

  await tick();
  const animationEnd = new w.Event('animationend', {bubbles: true});
  Object.defineProperty(animationEnd, 'animationName', {value: 'jellyWobble'});
  addButton.dispatchEvent(animationEnd);
  assert(!addButton.classList.contains('jelly-wobble'), 'Animation class should be removed when it ends');
  const removeForm = forms[1], removeButton = removeForm.querySelector('button');
  click(removeButton);
  submit(removeForm, removeButton);
  assert(removeButton.classList.contains('btn-add'), 'Remove should deselect immediately');
  assert.equal(removeButton.getAttribute('aria-pressed'), 'false');
  rejectRemove(new Error('offline'));
  await tick();
  assert(removeButton.classList.contains('btn-selected'), 'Failed remove should restore selection');
  assert.equal(removeButton.getAttribute('aria-pressed'), 'true');
  assert.equal(removeForm.querySelector('[name="action"]').value, 'remove_selected');

  const css = fs.readFileSync('static/css/style.css', 'utf8');
  assert.match(css, /\.quick-add-form button\.btn-selected[\s\S]*?background:\s*#333333;/);
  assert.match(css, /@keyframes jellyWobble/);
  assert.match(css, /@media \(max-width: 900px\)[\s\S]*?\.quick-add-form\s*\{\s*grid-template-columns:\s*44px 1fr;/);
  dom.window.close();
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
