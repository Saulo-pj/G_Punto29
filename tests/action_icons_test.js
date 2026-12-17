const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('../.codex-test-deps/node/node_modules/jsdom');

const dom = new JSDOM(`<main>
  <button id="save">Guardar cambios</button>
  <button id="camera" aria-label="Tomar foto"></button>
  <button id="custom"><svg aria-hidden="true"></svg>Imprimir</button>
  <button id="step" aria-label="Sumar una unidad">+</button>
</main>`, {runScripts: 'outside-only'});
const {document} = dom.window;
dom.window.eval(fs.readFileSync('static/js/action-icons.js', 'utf8'));

setTimeout(() => {
  const save = document.getElementById('save');
  assert.equal(save.textContent, 'Guardar cambios');
  assert.equal(save.querySelector('use').getAttribute('href'), '#p29-icon-save');
  assert.equal(save.querySelector('svg').getAttribute('aria-hidden'), 'true');
  assert.equal(document.getElementById('camera').querySelector('use').getAttribute('href'), '#p29-icon-camera');
  assert.equal(document.getElementById('custom').querySelectorAll('svg').length, 1, 'Existing icons are preserved');
  assert.equal(document.getElementById('step').querySelector('svg'), null, 'Quantity controls keep their existing plus sign');

  const dynamicButton = document.createElement('button');
  dynamicButton.textContent = 'Descargar reporte';
  document.querySelector('main').appendChild(dynamicButton);
  const dynamicLink = document.createElement('a');
  dynamicLink.className = 'btn-outline';
  dynamicLink.textContent = 'Editar sede';
  document.querySelector('main').appendChild(dynamicLink);
  setTimeout(() => {
    assert.equal(dynamicButton.querySelector('use').getAttribute('href'), '#p29-icon-download');
    assert.equal(dynamicLink.querySelector('use').getAttribute('href'), '#p29-icon-edit');
    dom.window.close();
    console.log('Shared action icons: semantic mapping, existing icons, labels, and dynamic buttons passed.');
  }, 0);
}, 0);
