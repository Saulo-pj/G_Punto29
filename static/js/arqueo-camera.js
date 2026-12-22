(() => {
  'use strict';
  const page = document.getElementById('arqueo-camera');
  const status = document.getElementById('camera-status');
  const connection = document.getElementById('camera-connection');
  let lastConnection, photoURL, feedbackUntil = 0, wasConnected = false;
  const idle = document.getElementById('camera-idle');
  const photo = document.getElementById('camera-photo');
  const progress = document.getElementById('camera-upload-progress');
  const success = document.getElementById('camera-success');
  function feedback(state, message) {
    page.dataset.captureState = state;
    progress.hidden = state !== 'uploading';
    success.hidden = state !== 'success';
    status.textContent = message;
  }
  function showConnection(data) {
    if (data) lastConnection = data;
    page.dataset.state = data?.conectado ? 'connected' : (data && !wasConnected ? 'waiting' : 'disconnected');
    if (data?.conectado) wasConnected = true;
    connection.textContent = data?.conectado ? 'Conectado con PC' : (page.dataset.state === 'waiting' ? 'Esperando conexión' : 'Desconectado');
    if (lastConnection) {
      document.getElementById('camera-account').textContent = [lastConnection.usuario, lastConnection.sede].filter(Boolean).join(' · ');
      document.getElementById('camera-pc-name').textContent = lastConnection.pc || 'PC';
      document.getElementById('camera-mobile-name').textContent = lastConnection.movil || 'Celular';
    }
  }
  const video = document.getElementById('camera-preview');
  const capture = document.getElementById('camera-capture');
  const input = document.getElementById('camera-file');
  const fallback = document.getElementById('camera-file-label');
  const storageKey = 'p29-arqueo-mobile-pairing';
  const suppliedInvite = location.hash.slice(1);
  let invite = localStorage.getItem(storageKey + ':invite');
  let token = localStorage.getItem(storageKey);
  if (/^[A-Za-z0-9_-]{43}$/.test(suppliedInvite)) {
    const bytes = crypto.getRandomValues(new Uint8Array(32));
    token = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    invite = suppliedInvite;
    localStorage.setItem(storageKey, token);
    localStorage.setItem(storageKey + ':invite', invite);
    history.replaceState(null, '', location.pathname);
  }
  if (!token) {
    document.getElementById('camera-account').textContent = 'Sin vincular';
    status.textContent = 'Abre el enlace de vinculación que aparece en la PC.';
    return;
  }

  let active, stream, running = false, takingPhoto = false, encodingPhoto = false;
  const database = new Promise((resolve, reject) => {
    const request = indexedDB.open('p29-mobile-camera', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('photos', {keyPath: 'id'});
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  database.catch(() => { status.textContent = 'Este navegador no permite guardar fotos pendientes.'; });

  async function storage(mode, operation) {
    const db = await database;
    return new Promise((resolve, reject) => {
      const transaction = db.transaction('photos', mode);
      const request = operation(transaction.objectStore('photos'));
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = () => reject(transaction.error);
      transaction.onerror = () => reject(transaction.error);
    });
  }

  function closeCamera() {
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = capture.hidden = fallback.hidden = true;
  }

  async function openCamera(job) {
    closeCamera();
    if (photoURL) URL.revokeObjectURL(photoURL);
    photoURL = null; photo.hidden = true; idle.hidden = false;
    feedback('ready', 'La PC solicitó una foto. Enfoca el comprobante.');
    idle.querySelector('strong').textContent = 'Preparando la cámara…';
    fallback.hidden = false;
    try {
      const camera = await navigator.mediaDevices.getUserMedia({video: {facingMode: {ideal: 'environment'}}});
      if (active !== job || document.hidden) {
        camera.getTracks().forEach(track => track.stop());
        return;
      }
      stream = camera;
      video.srcObject = camera;
      video.hidden = capture.hidden = false;
      idle.hidden = true;
      await video.play();
    } catch (_) {
      if (active !== job || document.hidden) return;
      closeCamera();
      fallback.hidden = false;
      idle.hidden = false;
      idle.querySelector('strong').textContent = 'Solicitud lista para capturar';
      feedback('error', 'No se pudo abrir el visor. Permite el acceso a la cámara o usa la opción de abajo.');
    }
  }

  async function bufferPhoto(file) {
    if (!active || !file || takingPhoto) return;
    const id = active;
    takingPhoto = true;
    capture.disabled = true;
    try {
      await storage('readwrite', store => store.put({id, token, file}));
      active = null;
      closeCamera();
      if (photoURL) URL.revokeObjectURL(photoURL);
      photoURL = URL.createObjectURL(file);
      photo.src = photoURL; photo.hidden = false; idle.hidden = true;
      feedback('queued', navigator.onLine ? 'Preparando comprobante…' : 'Foto guardada. Se enviará al recuperar conexión.');
    } catch (_) {
      status.textContent = 'No se pudo guardar la foto en el celular. Intenta otra vez.';
    } finally {
      takingPhoto = false;
      capture.disabled = false;
    }
    void sync();
  }

  capture.addEventListener('click', async () => {
    if (!video.videoWidth || takingPhoto || encodingPhoto) return;
    encodingPhoto = true;
    capture.disabled = true;
    try {
      const ratio = Math.min(1, 1600 / Math.max(video.videoWidth, video.videoHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(video.videoWidth * ratio);
      canvas.height = Math.round(video.videoHeight * ratio);
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.8));
      if (!blob) throw new Error('empty capture');
      await bufferPhoto(new File([blob], 'comprobante.jpg', {type: blob.type}));
    } catch (_) {
      feedback('error', 'No se pudo capturar la foto. Inténtalo nuevamente.');
    } finally {
      encodingPhoto = false;
      capture.disabled = false;
    }
  });
  input.addEventListener('change', () => {
    const file = input.files[0];
    input.value = '';
    void bufferPhoto(file);
  });

  async function sync() {
    if (running || !navigator.onLine || !token || document.hidden) return;
    running = true;
    try {
      if (invite) {
        const pairing = await fetch(page.dataset.pair, {
          method: 'POST', headers: {'X-Camera-Token': invite, 'Content-Type': 'application/json'},
          body: JSON.stringify({dispositivo: token}),
        });
        if (pairing.status === 410) {
          showConnection(null);
          localStorage.removeItem(storageKey);
          localStorage.removeItem(storageKey + ':invite');
          token = null;
          feedback('error', 'El enlace venció o ya se usó. Genera otro desde la PC.');
          return;
        }
        if (!pairing.ok) {
          showConnection(null);
          feedback('error', 'No se pudo vincular. Reintentaremos automáticamente.');
          return;
        }
        localStorage.removeItem(storageKey + ':invite');
        invite = null;
      }
      const items = await storage('readonly', store => store.getAll());
      const headers = {'X-Camera-Token': token};
      for (const item of items.filter(photo => photo.token === token)) {
        feedback('uploading', 'Subiendo comprobante…');
        const payload = new FormData();
        payload.set('captura_id', item.id);
        let file = item.file;
        if (window.comprimirImagen && /^image\/(jpeg|png|webp)$/.test(file.type)) {
          file = await window.comprimirImagen(file, {maxSide: 1600, quality: 0.8}).catch(() => file);
        }
        payload.set('foto', file);
        const response = await fetch(page.dataset.upload, {method: 'POST', headers, body: payload});
        if (response.ok || [400, 403, 409, 410].includes(response.status)) {
          await storage('readwrite', store => store.delete(item.id));
          if (response.ok) {
            feedbackUntil = Date.now() + 2500;
            feedback('success', 'Foto enviada correctamente');
          }
          if (!response.ok) {
            feedback('error', 'La captura ya no está disponible. Pide una nueva desde la PC.');
            feedbackUntil = Date.now() + 5000;
            if ([403, 410].includes(response.status)) break;
          }
        } else {
          feedback('error', 'No se pudo enviar. Reintentaremos automáticamente.');
          return;
        }
      }
      if (document.hidden) return;
      const response = await fetch(page.dataset.poll, {headers, cache: 'no-store'});
      if ([403, 410].includes(response.status)) {
        showConnection(null);
        localStorage.removeItem(storageKey);
        token = null;
        closeCamera();
        feedback('error', 'El vínculo terminó. Abre un nuevo enlace desde la PC.');
        return;
      }
      if (!response.ok) {
        showConnection(null);
        feedback('error', 'No se pudo consultar la PC. Reintentaremos automáticamente.');
        return;
      }
      const {captura_id: job, conexion} = await response.json();
      showConnection(conexion);
      if (job && (job !== active || (!stream && fallback.hidden)) && !takingPhoto && !encodingPhoto) {
        active = job;
        void openCamera(job);
      } else if (!job && !takingPhoto && !encodingPhoto) {
        active = null;
        closeCamera();
        if (Date.now() >= feedbackUntil) {
          photo.hidden = true; idle.hidden = false;
          idle.querySelector('strong').textContent = 'Esperando solicitud desde la PC…';
          feedback('waiting', 'Todo listo para el siguiente comprobante.');
        }
      }
    } catch (_) {
      showConnection(null);
      feedback('error', 'Conexión interrumpida. Las fotos pendientes se enviarán al reconectar.');
    } finally {
      running = false;
    }
  }

  window.addEventListener('online', sync);
  window.addEventListener('offline', () => showConnection(null));
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      closeCamera();
    } else {
      void sync();
    }
  });
  window.addEventListener('pagehide', closeCamera);
  window.setInterval(sync, 5000);
  void sync();
})();
