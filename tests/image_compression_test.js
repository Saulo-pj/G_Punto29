const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {File} = require('node:buffer');

const source = fs.readFileSync('static/js/image-compression.js', 'utf8');
const workerMessages = [];

class MockWorker {
  constructor(url) {
    this.url = String(url);
    this.listeners = {};
  }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  postMessage(message) {
    workerMessages.push(message);
    queueMicrotask(() => this.listeners.message({data: {
      id: message.id,
      blob: new Blob(['optimized'], {type: 'image/jpeg'}),
      useOriginal: false
    }}));
  }
  terminate() {}
}

async function main() {
  const context = {
    Blob,
    File,
    Map,
    Promise,
    URL,
    document: {currentScript: {src: 'https://app.example/static/js/image-compression.js'}},
    window: {Worker: MockWorker}
  };
  vm.runInNewContext(source, context);
  const sourceFile = new File(['original'], 'receipt.png', {type: 'image/png', lastModified: 123});
  const optimized = await context.window.comprimirImagen(sourceFile, {maxSide: 1200, quality: 0.7});
  assert.equal(workerMessages.length, 1);
  assert.equal(workerMessages[0].maxSide, 1200);
  assert.equal(workerMessages[0].quality, 0.7);
  assert.equal(workerMessages[0].file, sourceFile);
  assert.equal(optimized.name, 'receipt.jpg');
  assert.equal(optimized.type, 'image/jpeg');
  assert.equal(optimized.size, 9);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
