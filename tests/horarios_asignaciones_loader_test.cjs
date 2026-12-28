const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');
const source = fs.readFileSync('templates/horarios/js/app.js', 'utf8');
async function check(fail) {
    const dom = new JSDOM('<button>Configurar</button>', {runScripts:'outside-only'});
    const w = dom.window, button = w.document.querySelector('button');
    let opened = 0, errors = 0;
    w.mostrarNotificacionHorarios = () => errors++;
    w.eval(source.slice(source.indexOf('let recursosAsignacionesPendientes'), source.indexOf('function renderizarCatalogoCargosAreas()')));
    const append = w.document.head.append.bind(w.document.head);
    w.document.head.append = element => {
        append(element);
        queueMicrotask(() => {
            if (fail) element.onerror();
            else {
                if (element.tagName === 'SCRIPT') w.abrirAsignacionesHorarios = async () => opened++;
                element.onload();
            }
        });
    };
    const first = w.abrirConfiguracionAsignaciones(button);
    assert.ok(button.disabled);
    await w.abrirConfiguracionAsignaciones(button);
    await first;
    assert.equal(button.disabled, false);
    assert.equal(opened, fail ? 0 : 1);
    assert.equal(errors, fail ? 1 : 0);
    if (!fail) {
        assert.equal(w.document.querySelectorAll('script').length, 1);
        assert.equal(w.document.querySelectorAll('link[rel=stylesheet]').length, 1);
    }
    dom.window.close();
}
(async () => {
    await check(false); await check(true);
    console.log('Carga del modal con plantilla antigua, doble clic y fallo de recursos: OK');
})().catch(e => {console.error(e);process.exitCode=1;});
