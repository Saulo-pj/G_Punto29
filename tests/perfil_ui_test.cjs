const assert = require('node:assert/strict');
const fs = require('fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');

let panel = fs.readFileSync('templates/horarios/_mi_cuenta_panel.html', 'utf8');
panel = panel
    .replace(/\{#[\s\S]*?#\}/g, '')
    .replace(/\{% if current_user\.foto_perfil_url %\}[\s\S]*?\{% else %\}([\s\S]*?)\{% endif %\}/g, '$1')
    .replace(/\{\{[\s\S]*?\}\}/g, 'A')
    .replace(/\{%[\s\S]*?%\}/g, '');

const dom = new JSDOM(`<!doctype html><html><head><meta name="csrf-token" content="csrf-perfil"></head><body>
    <aside class="sidebar"><a class="profile-card-link" title="Ver mi perfil" href="/perfil"><div class="avatar">A</div></a></aside>
    <section class="panel">${panel}</section>
</body></html>`, { runScripts: 'outside-only', url: 'http://localhost/perfil' });
const w = dom.window;
const doc = w.document;
Object.defineProperty(doc, 'readyState', { value: 'complete', configurable: true });
w.Headers = Headers;

const calls = [];
let avatarUrl = '/media/profile/old.png';
const officialPhoto = '/horarios-media/trabajador/' + 'b'.repeat(32) + '.png';
const json = data => ({ ok: true, redirected: false, headers: { get: () => 'application/json' }, json: async () => data });
w.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (url === '/api/horarios/mi-cuenta') {
        return json({
            cuenta: { id_usuario: 'admin', username: 'admin', nombre_completo: 'Rosa Admin', iniciales: 'RA', foto_perfil_url: avatarUrl },
            perfil_real: {
                nombreCompleto: 'Rosa Admin', dni: '40123456', sede: 'Uno', area: 'administracion',
                puesto: 'administracion_general', cargo: 'Admin General', turno: 'Manana',
                diaDescansoLabel: 'Lunes', fechaIngreso: '2024-03-01', fotoOficial: officialPhoto, iniciales: 'RA'
            },
            kpis: { asistencias: 12, tardanzas: 2, descansos: 4 }, solo_lectura: true, hoy: '2026-12-28'
        });
    }
    if (url.startsWith('/api/horarios/mi-cuenta/calendario?')) {
        return json({
            dias: [{ fecha: '2026-12-28', temporal: 'hoy', estado: 'En curso', plan: 'trabaja', horas: '08:00–17:00', turno: 'Manana', tardanza: 0 }],
            solo_lectura: true
        });
    }
    if (url === '/api/horarios/mi-cuenta/avatar') {
        avatarUrl = '/media/profile/new.png';
        return json({ ok: true, foto_perfil_url: avatarUrl, message: 'Foto de perfil de usuario actualizada. Tu foto real de RR. HH. no fue modificada.' });
    }
    if (url === '/api/horarios/mi-cuenta/password') return json({ ok: true, message: 'Contraseña actualizada correctamente.' });
    return json({ ok: true });
};

const tick = () => new Promise(resolve => setImmediate(resolve));
const timeout = setTimeout(() => { console.error('Perfil UI test timed out'); process.exit(1); }, 10000);

(async () => {
    w.eval(fs.readFileSync('templates/horarios/js/mi-cuenta.js', 'utf8'));
    await tick(); await tick();
    assert.equal(calls[0].url, '/api/horarios/mi-cuenta');
    assert.equal(calls[0].options.headers.get('X-CSRFToken'), 'csrf-perfil');
    assert.ok(doc.querySelector('.mi-cuenta-grid'));
    assert.ok(doc.querySelector('.mi-cuenta-left .mi-cuenta-avatar-editor'));
    assert.ok(doc.querySelector('.mi-cuenta-left [data-mi-password-form]'));
    assert.match(doc.querySelector('.mi-cuenta-left').textContent, /Foto de perfil de usuario/);
    assert.match(doc.querySelector('.mi-cuenta-right').textContent, /Perfil real/);
    assert.equal(doc.querySelectorAll('.mi-cuenta-right .mi-cuenta-kpi').length, 3);
    assert.equal(doc.querySelector('[data-mi-field="nombre"]').textContent, 'Rosa Admin');
    assert.equal(doc.querySelector('[data-mi-field="dni"]').textContent, '40123456');
    assert.equal(doc.querySelector('[data-mi-field="sede"]').textContent, 'Uno');
    assert.equal(doc.querySelector('[data-mi-field="area"]').textContent, 'administracion');
    assert.equal(doc.querySelector('[data-mi-field="cargo"]').textContent, 'Admin General');
    assert.equal(doc.querySelector('[data-mi-field="turno"]').textContent, 'Manana');
    assert.equal(doc.querySelector('[data-mi-field="diaDescanso"]').textContent, 'Lunes');
    assert.equal(doc.querySelector('[data-mi-field="fechaIngreso"]').textContent, '2024-03-01');
    assert.equal(doc.querySelector('[data-mi-kpi="asistencias"]').textContent, '12');
    assert.equal(doc.querySelector('[data-mi-kpi="tardanzas"]').textContent, '2');
    assert.equal(doc.querySelector('[data-mi-kpi="descansos"]').textContent, '4');
    assert.equal(doc.querySelector('[data-mi-official-avatar] img').getAttribute('src'), officialPhoto);
    assert.equal(doc.querySelector('.profile-card-link .avatar img').getAttribute('src'), avatarUrl);
    const schedule = doc.querySelector('[data-mi-schedule]');
    assert.equal(schedule.disabled, false);
    assert.equal(doc.querySelector('[data-mi-calendar-panel]').hidden, true);
    schedule.click(); await tick(); await tick();
    assert.equal(doc.querySelector('[data-mi-calendar-panel]').hidden, false);
    assert.equal(schedule.getAttribute('aria-expanded'), 'true');
    assert.ok(calls.some(call => call.url.startsWith('/api/horarios/mi-cuenta/calendario?')));
    assert.ok(doc.querySelector('.mi-cuenta-calendar-day.hoy'));
    schedule.click();

    const form = doc.querySelector('[data-mi-password-form]');
    const status = doc.querySelector('[data-mi-password-status]');
    form.elements.actual.value = 'mal';
    form.elements.nueva.value = 'NuevaClave123';
    form.elements.confirmacion.value = 'NuevaClave123';
    form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
    await tick(); await tick();
    assert.ok(calls.some(call => call.url === '/api/horarios/mi-cuenta/password'));
    assert.match(status.textContent, /Contraseña actualizada correctamente/);
    assert.equal(form.elements.actual.value, '');
    assert.equal(doc.querySelector('[data-mi-field="cargo"]').textContent, 'Admin General');
    clearTimeout(timeout);
    console.log('Perfil UI: vista unificada en 2 columnas, Perfil real, KPIs, horario y contraseña: OK');
})().catch(error => { clearTimeout(timeout); console.error(error); process.exit(1); });
