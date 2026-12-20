/* Durable, user-scoped outbox. Never claim a queued write is server-confirmed. */
(() => {
  'use strict';
  const nativeFetch = window.fetch.bind(window);
  const owner = window.CURRENT_USER;
  const clientId = crypto.randomUUID();
  let nextCreated = Date.now() * 1000;
  const operationalPaths = new Set(['/pedidos', '/checklist', '/arqueo']);
  const channel = 'BroadcastChannel' in window ? new BroadcastChannel('p29-sync') : null;
  let database, running = false, onlineWrites = 0, pending = 0, blocked = false, blockedNotified = false, dirty = false;
  const receiptPath = '/api/arqueo/comprobantes';
  const cashPaths = new Set(['/arqueo', receiptPath]);
  const quantityActions = new Set(['qty_set', 'qty_plus', 'qty_minus', 'qty_clear', 'confirm_item']);
  let drainTimer, sendingAttachments = false;
  let drainNetworkFailed = false;
  let onlineTail = Promise.resolve();
  const catalogKey = `p29-offline-catalog:${owner}`;
  function sameOperationScope(candidate, operation) {
    if (candidate.attachmentOnly || candidate.date !== operation.date) return false;
    const candidateUrl = new URL(candidate.url, location.href);
    const operationUrl = new URL(operation.url, location.href);
    const candidatePath = candidateUrl.pathname;
    const operationPath = operationUrl.pathname;
    const isCashOperation = cashPaths.has(candidatePath) && cashPaths.has(operationPath);
    if (!isCashOperation && candidatePath !== operationPath) return false;
    const scopeValue = (row, url, key) => {
      const property = key === 'site' ? 'site' : 'shift';
      const parameter = key === 'site' ? 'sede' : 'turno';
      return row[property] == null ? url.searchParams.get(parameter) : String(row[property]);
    };
    return ['site', 'shift'].every(key =>
      scopeValue(candidate, candidateUrl, key) === scopeValue(operation, operationUrl, key));
  }
  function catalog() {
    try { return JSON.parse(localStorage.getItem(catalogKey) || 'null'); } catch (_) { return null; }
  }
  const ready = new Promise((resolve, reject) => {
    const request = indexedDB.open('p29-local-v1', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('outbox', { keyPath: 'id' });
    request.onsuccess = () => { database = request.result; resolve(); };
    request.onerror = () => reject(request.error);
  });
  // Surface storage failures only when a user attempts to save.
  ready.catch(() => {});
  async function store(mode, work) {
    await ready;
    return new Promise((resolve, reject) => {
      const tx = database.transaction('outbox', mode);
      const result = work(tx.objectStore('outbox'));
      tx.oncomplete = () => resolve(result.result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  }
  async function rows() {
    return (await store('readonly', s => s.getAll())).filter(r => r.owner === owner).sort((a,b) => a.created - b.created);
  }
  // Read and change the outbox in one IDB transaction, including across tabs.
  async function mutateRows(change) {
    await ready;
    return new Promise((resolve, reject) => {
      const tx = database.transaction('outbox', 'readwrite');
      const objectStore = tx.objectStore('outbox');
      const request = objectStore.getAll();
      let result;
      request.onsuccess = () => { result = change(request.result, objectStore); };
      tx.oncomplete = () => resolve(result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  }
  let checklistNetworkFailures = 0;
  function checklistNetworkHealth(failed) {
    checklistNetworkFailures = failed ? checklistNetworkFailures + 1 : 0;
    const indicator = document.getElementById('checklist-sync-health');
    if (indicator) {
      indicator.hidden = checklistNetworkFailures < 3;
      indicator.textContent = indicator.hidden ? '' : 'Conexión inestable. Los cambios están guardados; seguimos reintentando.';
    }
  }
  function toast(text, action) {
    let region = document.getElementById('sync-validation');
    if (!region) {
      region = document.createElement('div');
      region.id = 'sync-validation';
      region.setAttribute('role', 'alert');
      (document.querySelector?.('main') || document.body).prepend(region);
    }
    region.replaceChildren();
    const item = document.createElement('div');
    item.className = 'form-error';
    const message = document.createElement('span');
    message.textContent = text;
    item.append(message);
    if (action) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'app-toast-more';
      button.textContent = action.label;
      button.addEventListener('click', () => {
        item.remove();
        action.run();
      });
      item.append(button);
    }
    region.append(item);

  }
  function describeChange(row) {
    const path = new URL(row.url, location.href).pathname;
    if (row.receipt) return 'Arqueo · Egreso';
    if (row.attachmentOnly) return 'Arqueo · Adjunto de egreso';
    const moduleName = path === '/arqueo' ? 'Arqueo' : path === '/pedidos' ? 'Pedidos' : path === '/checklist' ? 'Checklist' : 'Aplicación';
    const fieldLabels = {
      monto_inicial: 'Monto de apertura',
      gastos: 'Gastos',
      pos_tarjetas: 'Tarjeta',
      yape: 'Yape',
      plin: 'Plin',
      efectivo: 'Efectivo contado',
      venta_sistema: 'Venta del Sistema',
      efectivo_entregado: 'Efectivo entregado',
      efectivo_dejado_caja_real: 'Efectivo en caja',
      observaciones: 'Observaciones',
      cantidad_pedida: 'Cantidad pedida',
      cantidad_entregada: 'Cantidad entregada',
      enviar_linea: 'Despacho',
      id_detalle: 'Producto',
    };
    const labelField = name => fieldLabels[name] || name.replace(/[_\[\]]+/g, ' ');
    if (row.json) {
      let payload;
      try { payload = JSON.parse(row.body); } catch (_) { return `${moduleName} · Cambio guardado`; }
      if (path !== '/arqueo') return `${moduleName} · Cambio guardado`;
      const section = payload.section || 'partial';
      const fields = payload.fields && typeof payload.fields === 'object' ? Object.keys(payload.fields).map(labelField) : [];
      if (section === 'partial') {
        const stage = payload.stage ? ` · Etapa ${payload.stage}` : '';
        return `${moduleName}${stage}: ${fields.length ? fields.join(', ') : 'cambios guardados'}`;
      }
      if (section === 'confirmar_detallado') {
        return `${moduleName} · Confirmó cierre de ${payload.fields && payload.fields.tipo_movimiento === 'ingreso' ? 'ingresos' : 'egresos'} detallados`;
      }
      const sectionLabels = {
        apertura: 'Confirmó apertura de caja',
        confirmar_operacion: 'Confirmó operación',
        confirmar_auditoria: 'Confirmó auditoría',
        confirmar_cierre: 'Confirmó cierre de caja',
        editar_etapa: `Abrió etapa ${payload.stage || ''} para edición`,
        confirmar_edicion_etapa: `Confirmó cambios de etapa ${payload.stage || ''}`,
      };
      return `${moduleName} · ${sectionLabels[section] || 'Actualizó el arqueo'}${fields.length ? ` · ${fields.join(', ')}` : ''}`;
    }
    const values = new Map(Array.isArray(row.body) ? row.body : []);
    const actionLabels = {
      qty_set: 'Actualizó cantidades',
      save_dispatch_line: 'Actualizó despacho',
      send_checklist: 'Envió checklist',
    };
    const fields = Array.from(values.keys())
      .filter(name => !['action', 'csrf_token', '_client_id'].includes(name))
      .map(labelField);
    const action = actionLabels[values.get('action')] || 'Guardó cambios';
    return `${moduleName} · ${action}${fields.length ? ` · ${[...new Set(fields)].join(', ')}` : ''}`;
  }
  async function status() {
    const current = await rows();
    pending = current.length;
    if (!current.some(row => row.checklistBatch)) checklistNetworkHealth(false);
  }
  async function reviewPending() {
    const dialog = document.createElement('dialog');
    const title = document.createElement('h2'); title.textContent = 'Cambios pendientes'; dialog.append(title);
    for (const row of await rows()) {
      const line = document.createElement('p');
      const details = row.blockedMessage ? ` · ${row.blockedMessage}` : '';
      line.textContent = `${row.blocked ? 'Rechazado' : 'Pendiente'} · ${row.date} · ${new URL(row.url).pathname} · ${row.receipt || row.attachmentOnly || row.json ? describeChange(row) : new Map(row.body).get('action')}${details}`;
      const discard = document.createElement('button'); discard.textContent = 'Descartar cambio local';
      discard.onclick = async () => {
        if (running) return;
        if (!confirm('¿Descartar este cambio local? Los datos confirmados en el servidor se conservan.')) return;
        await store('readwrite', s => s.delete(row.id)); line.remove(); await status();
        window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
      };
      line.append(discard); dialog.append(line);
    }
    const retry = document.createElement('button'); retry.textContent = 'Reintentar sincronización';
    retry.onclick = async () => {
      blocked = false;
      blockedNotified = false;
      for (const row of await rows()) {
        if (row.blocked) {
          delete row.blocked;
          delete row.blockedMessage;
          await store('readwrite', s => s.put(row));
        }
      }
      dialog.close();
      void drain();
    };
    const discardRejected = document.createElement('button');
    discardRejected.textContent = 'Descartar rechazados en lote';
    discardRejected.onclick = async () => {
      if (running || !confirm('¿Descartar todos los cambios rechazados? Se eliminarán sus borradores locales.')) return;
      await mutateRows((all, objectStore) => all.filter(row => row.owner === owner && row.blocked).forEach(row => objectStore.delete(row.id)));
      await status();
      window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
      dialog.close();
    };
    dialog.append(discardRejected);
    const close = document.createElement('button'); close.textContent = 'Cerrar'; close.onclick = () => dialog.close();
    dialog.append(retry, close); document.body.append(dialog); dialog.addEventListener('close', () => dialog.remove()); dialog.showModal();
  }
  async function freshToken() {
    const response = await networkFetch('/api/session/csrf', { credentials: 'same-origin', cache: 'no-store' });
    if (!response.ok || response.redirected) throw new Error('Inicia sesión para sincronizar los cambios.');
    const data = await response.json();
    if (data.user !== owner) throw new Error('Los cambios pertenecen a otro usuario.');
    window.CSRF_TOKEN = data.token;
    document.querySelectorAll('[name="csrf_token"]').forEach(el => { el.value = data.token; });
    return data.token;
  }
  async function networkFetch(url, options) {
    try { return await nativeFetch(url, options); }
    catch (error) {
      // Only transport failures may turn an online write into an offline draft.
      if (error.name === 'TypeError') error.networkFailure = true;
      throw error;
    }
  }
  async function send(row, token) {
    const headers = { 'X-CSRFToken': token, 'X-Requested-With': 'XMLHttpRequest', 'X-Operation-ID': row.id, 'X-Operation-Date': row.date, 'X-Client-ID': row.source || clientId };
    if (row.site !== undefined) headers['X-Operation-Site'] = String(row.site || '');
    if (row.shift !== undefined) headers['X-Operation-Shift'] = String(row.shift || '');
    let body;
    if (row.json) { headers['Content-Type'] = 'application/json'; body = row.body; }
    else { body = new FormData(); row.body.forEach(([k,v]) => body.append(k,v)); body.set('csrf_token', token); }
    const sendRequest = () => networkFetch(row.url, { method: 'POST', headers, body, credentials: 'same-origin' });
    let response = await sendRequest();
    if (response.status === 403) {
      let rejection; try { rejection = await response.clone().json(); } catch (_) {}
      if (rejection?.error === 'csrf_error') {
        headers['X-CSRFToken'] = await freshToken();
        if (!row.json) body.set('csrf_token', headers['X-CSRFToken']);
        response = await sendRequest();
      }
    }
    return response;
  }
  async function validateResponse(response, row) {
    if (response.redirected || !response.ok || (!row.json && !row.jsonResponse && response.status !== 204)) {
      let message = 'No se pudo confirmar el guardado. Revisa los cambios pendientes.';
      try { const data = await response.json(); message = data.message || message; } catch (_) {}
      const error = new Error(message);
      error.response = response.status < 500;
      error.status = response.status;
      throw error;
    }
    if (row.json || row.jsonResponse) {
      const data = await response.clone().json();
      if (data.ok === false || (row.receipt && (!data.item || !data.item.id))) {
        const error = new Error(data.message || (row.receipt
          ? 'El servidor no confirmó el comprobante guardado.'
          : 'El servidor no pudo guardar los cambios.'));
        error.response = true;
        error.status = response.status;
        throw error;
      }
    }
  }
  async function replay(row, token) {
    const response = await send(row, token);
    await validateResponse(response, row);
    return response;
  }
  function correctKnownArqueoStage(row) {
    if (!row.json || new URL(row.url).pathname !== '/arqueo') return false;
    let payload;
    try { payload = JSON.parse(row.body); } catch (_) { return false; }
    const fields = payload.fields && typeof payload.fields === 'object' ? Object.keys(payload.fields) : [];
    const stageTwoFields = new Set(['pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema', 'observaciones', 'gastos']);
    if (payload.section !== 'partial' || payload.stage !== 4 || !fields.length || !fields.every(field => stageTwoFields.has(field))) return false;
    payload.stage = 2;
    row.body = JSON.stringify(payload);
    return true;
  }
  async function queue(row) {
    if (row.checklistBatch && new Map(row.body).get('action') === 'qty_set') {
      await mutateRows((all, s) => {
        const values = new Map(row.body);
        let previous;
        const ordered = all.filter(item => item.owner === owner).sort((a, b) => b.created - a.created);
        for (const candidate of ordered) {
          if (!candidate.checklistBatch || candidate.attempted || candidate.blocked ||
              candidate.source !== row.source || candidate.date !== row.date || candidate.url !== row.url) break;
          const fields = new Map(candidate.body);
          if (fields.get('action') !== 'qty_set') break;
          if (fields.get('id_detalle') === values.get('id_detalle') && fields.get('pedido_id') === values.get('pedido_id')) {
            previous = candidate; break;
          }
        }
        const old = previous && !previous.json ? new Map(previous.body) : null;
        if (previous && previous.checklistBatch && !previous.attempted && !previous.blocked &&
            previous.source === row.source && previous.date === row.date && previous.url === row.url &&
            old.get('action') === 'qty_set' && old.get('id_detalle') === values.get('id_detalle') &&
            old.get('pedido_id') === values.get('pedido_id') && old.has('expected_qty') && values.has('expected_qty') &&
            Number(old.get('cantidad_pedida')) === Number(values.get('expected_qty'))) {
          values.set('expected_qty', old.get('expected_qty'));
          row.body = [...values];
          s.delete(previous.id);
        }
        if (!values.has('expected_qty') || Number(values.get('cantidad_pedida')) !== Number(values.get('expected_qty'))) s.put(row);
      });
    } else await store('readwrite', s => s.put(row));
    void status().catch(() => {});
    window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
    if (navigator.onLine && !drainTimer) drainTimer = setTimeout(() => {
      drainTimer = null;
      void drain();
    }, 350);
    return { queued: true, ok: true, status: 202, id: row.id };
  }
  async function sendChecklistBatch(batch, token) {
    if (batch.some(row => row.site !== undefined && (String(row.site) !== String(window.CURRENT_SITE) || row.shift !== window.CURRENT_SHIFT))) {
      throw new Error('Vuelve a la sede y turno originales para sincronizar estas operaciones.');
    }
    // Claim immutable operation IDs before the network request. Never compact an
    // attempted operation: its acknowledgment may be lost after a server commit.
    batch = await mutateRows((all, s) => {
      const live = new Map(all.map(row => [row.id, row]));
      return batch.filter(row => live.has(row.id)).map(row => {
        const current = live.get(row.id);
        current.attempted = true;
        s.put(current);
        return current;
      });
    });
    if (!batch.length) return { applied: [], superseded: true };
    const response = await networkFetch('/api/checklist/batch', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json', 'X-CSRFToken': token,
        'X-Operation-Date': batch[0].date, 'X-Client-ID': batch[0].source || clientId,
        ...(batch[0].site !== undefined ? { 'X-Operation-Site': String(batch[0].site || ''), 'X-Operation-Shift': String(batch[0].shift || '') } : {}),
      },
      body: JSON.stringify({ changes: batch.map(row => ({
        client_uuid: row.id,
        fields: { ...Object.fromEntries(new URL(row.url).searchParams), ...Object.fromEntries(row.body) },
      })) }),
    });
    await validateResponse(response, { json: true });
    checklistNetworkHealth(false);
    const result = await response.json();
    return { ...result, submittedIds: batch.map(row => row.id) };
  }
  async function processAttachments(token) {
    for (const row of await rows()) {
      if (!row.attachmentOnly || row.blocked || !navigator.onLine) continue;
      try {
        if (!row.body) {
          const image = ['image/jpeg', 'image/png', 'image/webp'].includes(row.file.type);
          const file = image && window.comprimirImagen
            ? await window.comprimirImagen(row.file, { maxSide: 1600, quality: 0.8 }) : row.file;
          row.body = [['accion', 'adjuntar_pendiente'], ['egreso_uuid', row.origin],
            ['client_uuid', row.id], ['adjunto', file]];
          delete row.file;
          await store('readwrite', s => s.put(row));
        }
        const response = await replay(row, token);
        const data = await response.json();
        await store('readwrite', s => s.delete(row.id));
        channel?.postMessage({ owner, type: 'receipt-updated' });
        window.dispatchEvent(new CustomEvent('p29-receipt-confirmed', { detail: { row, data } }));
      } catch (error) {
        if (error.response) {
          row.blocked = true;
          row.blockedMessage = error.message;
          await store('readwrite', s => s.put(row));
          toast(error.message, { label: 'Revisar', run: reviewPending });
        }
      }
    }
  }
  let drainPromise = null;
  function drain(scope) {
    if (drainPromise) return drainPromise.then(() => scope ? drain(scope) : undefined);
    drainPromise = drainWork(scope).finally(() => { drainPromise = null; });
    return drainPromise;
  }
  async function drainWork(scope) {
    if (running || onlineWrites || !navigator.onLine) return;
    drainNetworkFailed = false;
    running = true;
    const syncedRows = [];
    try {
      const work = async () => {
        let batch = await rows();
        if (!batch.length) return;
        // Revalidate once per drain, rather than adding a round trip per tap.
        let token;
        try {
          token = await freshToken();
        } catch (error) {
          drainNetworkFailed = Boolean(error.networkFailure);
          if (error instanceof TypeError || error.name === 'TypeError') {
            if (batch.some(row => row.checklistBatch)) checklistNetworkHealth(true);
            return;
          }
          blocked = true;
          toast(error.message || 'Inicia sesión para sincronizar los cambios.');
          return;
        }
        batch = batch.filter(row => !row.attachmentOnly && (!scope || scope(row)));
        for (const row of batch) {
          if (row.blocked && correctKnownArqueoStage(row)) {
            delete row.blocked;
            delete row.blockedMessage;
            await store('readwrite', s => s.put(row));
            blocked = blockedNotified = false;
          }
        }
        while (batch.length) {
          const row = batch[0];
          if (!navigator.onLine) break;
          if (row.blocked) {
            if (!blockedNotified) {
              blockedNotified = true;
              toast(row.blockedMessage || 'Hay cambios rechazados.', { label: 'Revisar', run: reviewPending });
            }
            batch.shift();
            continue;
          }
          try {
            if (row.checklistBatch) {
              const group = [];
              for (const candidate of batch) {
                if (!candidate.checklistBatch || candidate.blocked || candidate.date !== row.date || group.length === 50) break;
                group.push(candidate);
              }
              const result = await sendChecklistBatch(group, token);
              if (result.superseded) { batch = (await rows()).filter(candidate => !candidate.attachmentOnly && (!scope || scope(candidate))); continue; }
              group.splice(0, group.length, ...group.filter(candidate => result.submittedIds.includes(candidate.id)));
              if (!Array.isArray(result.applied) || (!result.message && result.applied.length !== group.length)) {
                throw new Error('No se pudo verificar el resultado del lote de checklist.');
              }
              const applied = new Set(result.applied);
              for (const confirmed of group) {
                if (!applied.has(confirmed.id)) break;
                await store('readwrite', s => s.delete(confirmed.id));
                syncedRows.push(confirmed);
              }
              if (result.message) {
                const error = new Error(result.message);
                error.response = true;
                const rejected = group.find(candidate => !applied.has(candidate.id));
                rejected.blocked = true;
                rejected.blockedMessage = error.message;
                await store('readwrite', s => s.put(rejected));
                toast(error.message, { label: 'Revisar', run: reviewPending });
                batch = (await rows()).filter(candidate => !candidate.attachmentOnly && (!scope || scope(candidate)));
                continue;
              }
              batch = (await rows()).filter(candidate => !candidate.attachmentOnly && (!scope || scope(candidate)));
              continue;
            }
            let response;
            try {
              response = await replay(row, token);
            } catch (error) {
              if (error.status === 409 &&
                  (error.message === 'La etapa solicitada no está habilitada para los campos enviados.' ||
                   error.message === 'La etapa confirmada está en solo lectura o no es la etapa habilitada.') &&
                  correctKnownArqueoStage(row)) {
                await store('readwrite', s => s.put(row));
                response = await replay(row, token);
              } else {
                throw error;
              }
            }
            if (row.receipt) {
              const data = await response.json();
              const attachment = row.file && {
                id: row.attachmentId, owner, date: row.date, source: row.source, url: row.url,
                created: row.created, json: false, attachmentOnly: true, jsonResponse: true,
                origin: row.id, receiptId: data.item.id, file: row.file,
              };
              await store('readwrite', s => {
                if (attachment) s.put(attachment);
                return s.delete(row.id);
              });
              window.dispatchEvent(new CustomEvent('p29-receipt-confirmed', { detail: { row, data } }));
              syncedRows.push(row);
              batch = (await rows()).filter(candidate => !candidate.attachmentOnly && (!scope || scope(candidate)));
              continue;
            }
            if (row.json) window.dispatchEvent(new CustomEvent('p29-arqueo-confirmed', { detail: { row, data: await response.json() } }));
          }
          catch (error) {
            drainNetworkFailed = Boolean(error.networkFailure);
            if (row.checklistBatch && (error.status >= 500 || error instanceof TypeError || error.name === 'TypeError')) checklistNetworkHealth(true);
            if (error.response) {
              row.blocked = true;
              row.blockedMessage = error.message;
              await store('readwrite', s => s.put(row));
              window.dispatchEvent(new CustomEvent('p29-operation-rejected', { detail: { row } }));
              toast(error.message, { label: 'Revisar', run: reviewPending });
              batch.shift();
              continue;
            } else if (error.status >= 500 && !row.checklistBatch) {
              if (!row.serverErrorNotified) {
                row.serverErrorNotified = true;
                await store('readwrite', s => s.put(row));
                toast('No se pudo sincronizar; se volverá a intentar automáticamente.');
              }
            } else if (!(error instanceof TypeError) && error.name !== 'TypeError' && !(row.checklistBatch && error.status >= 500)) {
              blocked = true;
              toast(error.message || 'No se pudieron sincronizar los cambios.');
            }
            break;
          }
          await store('readwrite', s => s.delete(row.id));
          window.dispatchEvent(new CustomEvent('p29-operation-confirmed', { detail: { row } }));
          syncedRows.push(row);
          batch = (await rows()).filter(candidate => !candidate.attachmentOnly && (!scope || scope(candidate)));
        }
        if (!scope) await processAttachments(token, syncedRows);
      };
      if (navigator.locks) await navigator.locks.request('p29-outbox', work); else await work();
      if (syncedRows.length) {
        window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
        const changes = syncedRows.map(row => ({
          id: row.id, date: row.date, description: describeChange(row), status: 'synced',
        }));
        channel?.postMessage({ owner, type: 'synced', changes });
        window.dispatchEvent(new CustomEvent('p29-synced', { detail: { changes } }));
      }
    } finally { running = false; await status(); }
  }
  async function saveOnline(row, allowPending = false) {
    if (!navigator.onLine) return queue(row);
    const sameScope = candidate => !candidate.blocked && sameOperationScope(candidate, row);
    if (!allowPending && (await rows()).some(sameScope)) {
      await drain(sameScope);
      if ((await rows()).some(sameScope)) {
        if (!navigator.onLine || drainNetworkFailed) return queue(row);
        throw new Error('Hay cambios anteriores sin confirmar. Reintenta cuando termine la sincronización.');
      }
    }
    if (!navigator.onLine) return queue(row);
    onlineWrites++;
    try {
      const token = window.CSRF_TOKEN || await freshToken();
      const response = await send(row, token);
      await validateResponse(response, row);
      window.dispatchEvent(new CustomEvent('p29-operation-confirmed', { detail: { row } }));
      if (row.receipt) {
        const data = await response.clone().json();
        if (!data.item || !data.item.id) throw new Error('El servidor no confirmó el comprobante guardado.');
        if (row.file) {
          await store('readwrite', s => s.put({
            id: row.attachmentId, owner, date: row.date, source: row.source, url: row.url,
            created: row.created, json: false, attachmentOnly: true, jsonResponse: true,
            origin: row.id, receiptId: data.item.id, file: row.file,
          }));
        }
        window.dispatchEvent(new CustomEvent('p29-receipt-confirmed', { detail: { row, data } }));
        return data;
      }
      if (row.json) {
        window.dispatchEvent(new CustomEvent('p29-arqueo-confirmed', { detail: { row, data: await response.clone().json() } }));
      }
      return response;
    } catch (error) {
      if (error.networkFailure) return queue(row);
      throw error;
    } finally {
      onlineWrites--;
      if (navigator.onLine) void drain();
    }
  }
  async function save(url, init) {
    const target = new URL(url, location.href);
    if (target.origin !== location.origin || !operationalPaths.has(target.pathname)) throw new Error('Ruta de guardado no válida.');
    const json = typeof init.body === 'string';
    const body = json ? init.body : [...init.body.entries()].filter(([k]) => k !== 'csrf_token');
    if (!json && body.some(([,v]) => typeof v !== 'string')) throw new Error('Las importaciones requieren conexión.');
    nextCreated = Math.max(nextCreated + 1, Date.now() * 1000);
    const row = { id: crypto.randomUUID(), owner, source: clientId, url: target.href, date: window.OPERATION_DATE, body, json, created: nextCreated };
    row.site = window.CURRENT_SITE;
    row.shift = window.CURRENT_SHIFT;
    if (target.pathname === '/pedidos' && !json && new Map(body).get('action') === 'mark_sent' && new Map(body).has('dispatch_lines')) {
      const operation = onlineTail.then(() => saveDispatchSnapshot(row));
      onlineTail = operation.catch(() => {});
      return operation;
    }
    if (target.pathname === '/checklist' && !json) {
      row.checklistBatch = quantityActions.has(new Map(body).get('action'));
      if (!navigator.onLine) return queue(row);
    }
    if (!navigator.onLine) return queue(row);
    const operation = onlineTail.then(() => saveOnline(row));
    onlineTail = operation.catch(() => {});
    return operation;
  }
  async function saveDispatchSnapshot(row) {
    const fields = new Map(row.body);
    const ids = new Set(JSON.parse(fields.get('dispatch_lines')).map(line => String(line.id_detalle)));
    const persist = async () => {
      const superseded = (await rows()).filter(previous => {
        if (previous.json || previous.date !== row.date || new URL(previous.url).pathname !== '/pedidos') return false;
        const old = new Map(previous.body);
        return (old.get('action') === 'save_dispatch_line' && ids.has(old.get('id_detalle'))) ||
          (previous.blocked && old.get('action') === 'mark_sent' && old.get('id_pedido') === fields.get('id_pedido'));
      });
      // Replacement and removals commit together: a reload cannot lose the snapshot.
      await store('readwrite', s => {
        superseded.forEach(previous => s.delete(previous.id));
        return s.put(row);
      });
    };
    if (navigator.locks) await navigator.locks.request('p29-outbox', persist);
    else { if (drainPromise) await drainPromise; await persist(); }
    await status();
    window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
    if (navigator.onLine) await drain(candidate => candidate.id === row.id);
    const remaining = (await rows()).find(candidate => candidate.id === row.id);
    if (!remaining) return { ok: true, status: 204 };
    if (remaining.blocked) throw new Error(remaining.blockedMessage);
    return { ok: true, queued: true, status: 202, id: row.id };
  }
  async function saveExpense(url, form, file, preview) {
    const target = new URL(url, location.href);
    if (target.origin !== location.origin || target.pathname !== receiptPath) throw new Error('Ruta de egreso inválida.');
    const id = crypto.randomUUID();
    const fields = Object.fromEntries([...form.entries()].filter(([key, value]) =>
      !['csrf_token', '_client_id'].includes(key) && typeof value === 'string'));
    nextCreated = Math.max(nextCreated + 1, Date.now() * 1000);
    const row = {
      id, owner, date: window.OPERATION_DATE, source: clientId, url: target.href,
      site: window.CURRENT_SITE, shift: window.CURRENT_SHIFT,
      created: nextCreated, json: true, receipt: true, file, attachmentId: file && crypto.randomUUID(),
      body: JSON.stringify({ client_uuid: id, fields }), preview: { ...preview, id: 'pending-' + id },
    };
    if (!navigator.onLine) return queue(row);
    const operation = onlineTail.then(() => saveOnline(row, true));
    onlineTail = operation.catch(() => {});
    return operation;
  }
  async function flush(scope) {
    if (!navigator.onLine) throw new Error("Sin conexión de red. Conéctate para sincronizar e imprimir.");
    const until = Date.now() + 15000;
    while ((running || onlineWrites) && Date.now() < until) await new Promise(resolve => setTimeout(resolve, 100));
    if (running || onlineWrites) throw new Error('Espera a que termine el guardado antes de imprimir.');
    let onlineSavesFinished = false;
    await Promise.race([
      onlineTail.then(() => { onlineSavesFinished = true; }),
      new Promise(resolve => setTimeout(resolve, Math.max(until - Date.now(), 0))),
    ]);
    if (!onlineSavesFinished) throw new Error('Espera a que termine el guardado antes de imprimir.');
    await drain(scope);
    const remaining = (await rows()).filter(row => !row.attachmentOnly && (!scope || scope(row)));
    if (remaining.length) throw new Error(remaining.find(row => row.blockedMessage)?.blockedMessage || 'No se pudo conectar con el servidor para sincronizar e imprimir. Tus cambios siguen guardados localmente.');
  }
  window.LocalFirst = {
    save, saveExpense, catalog, drain, rows, toast, status, flush, refreshToken: freshToken,
    retry: async () => {
      blocked = false;
      blockedNotified = false;
      for (const row of await rows()) {
        if (row.blocked) {
          delete row.blocked;
          delete row.blockedMessage;
          await store('readwrite', s => s.put(row));
        }
      }
      return drain();
    }
  };
  // Ordinary uploads refresh the session token and retry only an explicit CSRF rejection.
  window.fetch = async (url, init = {}) => {
    const target = new URL(typeof url === 'string' ? url : url.url, location.href);
    const method = (init.method || (url instanceof Request ? url.method : 'GET')).toUpperCase();
    if (target.origin === location.origin && target.pathname === '/arqueo' && method === 'POST' && typeof init.body === 'string') {
      if (JSON.parse(init.body).section === 'partial') return save(target.href, init);
    }
    if (target.origin !== location.origin || !['POST','PUT','PATCH','DELETE'].includes(method)) return nativeFetch(url, init);
    const headers = new Headers(init.headers || {});
    headers.set('X-CSRFToken', window.CSRF_TOKEN);
    headers.set('X-Client-ID', clientId);
    if (window.CURRENT_SITE !== undefined) headers.set('X-Operation-Site', String(window.CURRENT_SITE || ''));
    if (window.CURRENT_SHIFT !== undefined) headers.set('X-Operation-Shift', String(window.CURRENT_SHIFT || ''));
    const response = await nativeFetch(url, { ...init, headers });
    if (response.status === 403) {
      let data; try { data = await response.clone().json(); } catch (_) {}
      if (data?.error === 'csrf_error') { headers.set('X-CSRFToken', await freshToken()); return nativeFetch(url, { ...init, headers }); }
    }
    return response;
  };
  document.addEventListener('submit', event => {
    const form = event.target;
    if (form.method?.toUpperCase() === 'POST') {
      let field = form.querySelector('[name="csrf_token"]');
      if (!field) { field = document.createElement('input'); field.type = 'hidden'; field.name = 'csrf_token'; form.append(field); }
      field.value = window.CSRF_TOKEN;
      let source = form.querySelector('[name="_client_id"]');
      if (!source) { source = document.createElement('input'); source.type = 'hidden'; source.name = '_client_id'; form.append(source); }
      source.value = clientId;
      [['site', window.CURRENT_SITE], ['shift', window.CURRENT_SHIFT]].forEach(([key, value]) => {
        if (value === undefined) return;
        let scope = form.querySelector(`[name="_operation_${key}"]`);
        if (!scope) { scope = document.createElement('input'); scope.type = 'hidden'; scope.name = `_operation_${key}`; form.append(scope); }
        scope.value = String(value || '');
      });
    }
  }, true);
  window.addEventListener('online', () => { blocked = false; void drain(); });
  window.addEventListener('offline', () => { void status(); });
  setInterval(() => { if (pending && navigator.onLine) void drain(); }, 15000);
  channel?.addEventListener('message', event => {
    if (event.data.owner !== owner) return;
    void status();
    window.dispatchEvent(new CustomEvent('p29-outbox-changed'));
    if (event.data.type === 'receipt-updated') {
      window.dispatchEvent(new CustomEvent('p29-receipts-refresh'));
      return;
    }

  });
  document.addEventListener('DOMContentLoaded', async () => {
    document.querySelectorAll('.session-scope-form').forEach(form => form.addEventListener('submit', async event => {
      event.preventDefault();
      try {
        if (dirty) throw new Error('Guarda los cambios de esta página antes de cambiar de sede o turno.');
        await flush();
        form.submit();
      } catch (error) { toast(error.message); }
    }));
    window.addEventListener('p29-synced', async () => {
      if (location.pathname === '/pedidos') return;
      if (!(await rows()).some(row => !row.attachmentOnly) && document.querySelector('.send-wrap button[data-queued]')) location.reload();
    });
    if ('serviceWorker' in navigator) {
      const identify = () => {
        const urls = [...document.querySelectorAll('.menu-link, .btn-go-list, .btn-edit-list, .btn-check, .pedido-item')]
          .map(link => link.href).filter(Boolean);
        navigator.serviceWorker.controller?.postMessage({ type: 'OWNER', owner, date: window.OPERATION_DATE, urls });
      };
      navigator.serviceWorker.addEventListener('message', event => {
        const data = event.data;
        if (data?.type === 'OFFLINE_CATALOG' && data.catalog?.user.id === owner) {
          try { localStorage.setItem(catalogKey, JSON.stringify(data.catalog)); } catch (_) {}
        }
      });
      identify();
      navigator.serviceWorker.addEventListener('controllerchange', identify);
      window.addEventListener('online', identify);
    }
    await status();
    const savedRows = await rows();
    // Restore queued quantities/dispatch after reload, before sending new changes.
    for (const row of savedRows) {
      if (row.date !== window.OPERATION_DATE || row.receipt || row.attachmentOnly) continue;
      if (!row.json && new Map(row.body).get('action') === 'mark_sent') {
        window.dispatchEvent(new CustomEvent('p29-pending-dispatch', { detail: { row } }));
      }
      if (row.json) {
        window.dispatchEvent(new CustomEvent('p29-restore-arqueo', { detail: row }));
        continue;
      }
      const data = new Map(row.body);
      const id = data.get('id_detalle');
      if (new URL(row.url).pathname === '/checklist' && data.has('id_producto')) {
        document.querySelectorAll('.quick-add-form').forEach(form => {
          if (form.querySelector('[name="id_producto"]')?.value !== data.get('id_producto')) return;
          const action = form.querySelector('[name="action"]');
          const button = form.querySelector('button[type="submit"]');
          const added = data.get('action') === 'add_item';
          action.value = added ? 'remove_selected' : 'add_item';
          button.classList.toggle('btn-add', !added);
          button.classList.toggle('btn-selected', added);
          button.textContent = added ? 'ok' : '+';
          button.setAttribute('aria-pressed', String(added));
        });
      }
      if (!id) continue;
      document.querySelectorAll(`input[name="id_detalle"]`).forEach(input => {
        if (input.value !== id) return;
        const form = input.form;
        if (data.get('action') === 'qty_set') {
          const qty = Number(data.get('cantidad_pedida'));
          if (form.classList.contains('qty-counter-form') && typeof updateQtyVisualInCounterForm === 'function') updateQtyVisualInCounterForm(form, qty);
          const field = form.querySelector('[name="cantidad_pedida"]'); if (field) field.value = qty;
        }
        if (data.get('action') === 'confirm_item' && form.classList.contains('receive-form')) {
          const check = form.querySelector('[data-auto-submit]');
          check.checked = true;
          check.disabled = true;
          form.querySelector('.receive-item')?.classList.add('done');
        }
        if (data.get('action') === 'save_dispatch_line') {
          if (form.dataset.localEdited === '1') return;
          const check = form.querySelector('[name="enviar_linea"]'); if (check) check.checked = data.has('enviar_linea');
          const qty = form.querySelector('[name="cantidad_entregada"]'); if (qty) qty.value = data.get('cantidad_entregada');
          if (typeof applyLineOptimisticState === 'function') applyLineOptimisticState(form);
        }
      });
    }
    void drain();
    document.querySelectorAll('.pedidos-detail-actions').forEach(form => form.addEventListener('submit', async event => {
      event.preventDefault();
      // Open immediately to keep the browser's popup permission tied to the click.
      const preview = window.open('about:blank', '_blank');
      try {
        const detailIds = new Set(Array.from(document.querySelectorAll('.pedido-line-form')).map(line => line.elements.id_detalle.value));
        await flush(row => {
          if (new URL(row.url, location.href).pathname !== '/pedidos' || row.date !== window.OPERATION_DATE) return false;
          const values = new Map(row.body);
          return detailIds.has(values.get('id_detalle'));
        });
        const target = new URL(form.action, location.href);
        target.searchParams.set('formato', form.elements.formato.value);
        document.querySelectorAll('.pedido-line-form').forEach(line => {
          if (line.querySelector('.pedidos-line-check')?.checked) target.searchParams.append('selected', line.elements.id_detalle.value);
        });
        if (preview) preview.location.href = target.href; else location.href = target.href;
      } catch (error) { preview?.close(); toast(error.message); }
    }));
    const draftKey = `p29-draft:${owner}:${window.CURRENT_SITE}:${window.CURRENT_SHIFT}:${window.OPERATION_DATE}:${location.pathname}${location.search}`;
    if (location.pathname === '/arqueo') {
      let draft = {};
      try { draft = JSON.parse(localStorage.getItem(draftKey) || '{}'); } catch (_) {}
      document.querySelectorAll('.cierre-caja-form input[name],.cierre-caja-form select[name]').forEach((input, index) => {
        if (input.type === 'hidden' || input.disabled) return;
        const key = `${input.name}:${index}`;
        if (key in draft) { input.value = draft[key]; input.dispatchEvent(new Event('input', { bubbles: true })); }
        input.addEventListener('input', () => {
          draft[key] = input.value; dirty = true;
          try { localStorage.setItem(draftKey, JSON.stringify(draft)); } catch (_) { toast('No hay espacio para guardar el borrador local.'); }
        });
      });
      window.addEventListener('p29-cash-clean', () => { localStorage.removeItem(draftKey); dirty = false; });
    }
    let stream, cursor = null;
    function connectEvents() {
      if (!('EventSource' in window) || !navigator.onLine || stream || document.hidden) return;
      stream = new EventSource(cursor === null ? '/api/events' : `/api/events?after=${encodeURIComponent(cursor)}`);
      stream.addEventListener('cursor', event => { cursor = event.lastEventId; });
      stream.onmessage = async event => {
        cursor = event.lastEventId;
        const data = JSON.parse(event.data);
        if (data.source === clientId) return;
        if ((await rows()).length) return;
        const active = location.pathname.split('/')[1];
        if (data.module === active || data.module === 'ajustes') {
          if (active === 'pedidos') return;
          const editing = document.activeElement?.matches('input,select,textarea');
          if (!editing && !dirty) location.reload(); else toast('Hay cambios nuevos. Se mostrarán al recargar.');
        }
      };
    }
    connectEvents();
    window.addEventListener('online', connectEvents);
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) { stream?.close(); stream = null; }
      else connectEvents();
    });
  });
})();
