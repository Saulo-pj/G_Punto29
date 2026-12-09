const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('templates/login.html', 'utf8');
const script = template.match(/<script>([\s\S]*?)<\/script>/)[1];
const listeners = {};
const attributes = {};

function makeIcon(hidden) {
  const classes = new Set();
  let reflows = 0;
  return {
    hidden,
    classList: {
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
    },
    get offsetWidth() { reflows += 1; return 24; },
    get reflows() { return reflows; },
  };
}

const passwordInput = {type: 'password'};
const eyeOpen = makeIcon(false);
const eyeClosed = makeIcon(true);
const toggleButton = {
  querySelector(selector) {
    return selector === '[data-eye-open]' ? eyeOpen : eyeClosed;
  },
  addEventListener(name, callback) { listeners[name] = callback; },
  setAttribute(name, value) { attributes[name] = value; },
};
const document = {
  getElementById(id) {
    return id === 'login-password' ? passwordInput : toggleButton;
  },
};

vm.runInNewContext(script, {document});
listeners.click();
assert.equal(passwordInput.type, 'text');
assert.equal(eyeOpen.hidden, true);
assert.equal(eyeClosed.hidden, false);
assert.equal(eyeClosed.classList.contains('password-toggle-eye-enter'), true);
assert.equal(eyeClosed.reflows, 1);
assert.equal(attributes['aria-label'], 'Ocultar contraseña');

listeners.click();
assert.equal(passwordInput.type, 'password');
assert.equal(eyeOpen.hidden, false);
assert.equal(eyeOpen.classList.contains('password-toggle-eye-enter'), true);
assert.equal(eyeOpen.reflows, 1);
assert.equal(attributes['aria-label'], 'Mostrar contraseña');
