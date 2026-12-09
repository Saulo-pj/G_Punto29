const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {File} = require('node:buffer');

const source = fs.readFileSync('static/js/profile.js', 'utf8');

function createProfileForm(compress) {
  const formEvents = {};
  const inputEvents = {};
  const previewEvents = {};
  const clearEvents = {};
  let submitCount = 0;
  const form = {
    dataset: {},
    addEventListener: (name, callback) => { formEvents[name] = callback; },
    requestSubmit: () => { submitCount += 1; },
    submit: () => { submitCount += 1; }
  };
  const input = {
    form,
    files: [],
    addEventListener: (name, callback) => { inputEvents[name] = callback; },
    set value(value) {
      if (value === '') this.files = [];
    }
  };
  const preview = {
    hidden: true,
    src: '',
    getAttribute: () => '',
    addEventListener: (name, callback) => { previewEvents[name] = callback; }
  };
  const placeholder = {hidden: false};
  const status = {textContent: ''};
  const clearButton = {
    hidden: true,
    addEventListener: (name, callback) => { clearEvents[name] = callback; }
  };
  const nodes = {
    foto_perfil: input,
    'profile-photo-preview': preview,
    'profile-photo-placeholder': placeholder,
    'profile-photo-status': status,
    'profile-photo-clear': clearButton
  };
  let objectUrlIndex = 0;
  const urlApi = {
    createObjectURL: () => `blob:profile-${++objectUrlIndex}`,
    revokeObjectURL: () => {}
  };
  class MockDataTransfer {
    constructor() {
      this.files = [];
      this.items = {add: file => this.files.push(file)};
    }
  }
  const window = {
    URL: urlApi,
    DataTransfer: MockDataTransfer,
    comprimirImagen: compress
  };
  vm.runInNewContext(source, {
    URL: urlApi,
    Set,
    Promise,
    window,
    document: {getElementById: id => nodes[id] || null}
  });
  return {
    form, formEvents, input, inputEvents, preview, placeholder, status, clearButton,
    clearEvents, getSubmitCount: () => submitCount
  };
}

async function flush() {
  await new Promise(resolve => setImmediate(resolve));
}

async function main() {
  const original = new File(['large-original-photo'], 'profile.png', {type: 'image/png'});
  const optimized = new File(['small'], 'profile.jpg', {type: 'image/jpeg'});
  const calls = [];
  const ui = createProfileForm(async (file, options) => {
    calls.push({file, options});
    return optimized;
  });
  ui.input.files = [original];
  ui.inputEvents.change();
  await flush();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].file, original);
  assert.deepEqual({...calls[0].options}, {maxSide: 1600, quality: 0.8});
  assert.equal(ui.input.files[0], optimized);
  assert.equal(ui.preview.src, 'blob:profile-2');
  assert.match(ui.status.textContent, /menos/);

  let prevented = false;
  ui.formEvents.submit({
    preventDefault: () => { prevented = true; },
    submitter: null
  });
  assert.equal(prevented, false, 'A finished optimization must allow normal form submission');

  ui.clearEvents.click();
  assert.equal(ui.input.files.length, 0);
  assert.equal(ui.preview.hidden, true);
  assert.equal(ui.placeholder.hidden, false);

  let finishCompression;
  const pending = createProfileForm(() => new Promise(resolve => {
    finishCompression = resolve;
  }));
  pending.input.files = [original];
  pending.inputEvents.change();
  await Promise.resolve();
  let pendingSubmitPrevented = false;
  pending.formEvents.submit({
    preventDefault: () => { pendingSubmitPrevented = true; },
    submitter: null
  });
  assert.equal(pendingSubmitPrevented, true);
  finishCompression(optimized);
  await flush();
  assert.equal(pending.getSubmitCount(), 1, 'Submission should resume after the optimized file is ready');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
