(function (global) {
	'use strict';

	var input = document.getElementById('foto_perfil');
	var preview = document.getElementById('profile-photo-preview');
	var placeholder = document.getElementById('profile-photo-placeholder');
	var status = document.getElementById('profile-photo-status');
	if (!input || !preview || !placeholder || !status) return;

	var form = input.form;
	var previewUrl = null;
	var allowedTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);
	var selectionVersion = 0;
	var compressionState = 'idle';
	var compressionTask = Promise.resolve();
	var currentPhotoSrc = preview.getAttribute('src');
	var hadCurrentPhoto = !preview.hidden;
	var clearButton = document.getElementById('profile-photo-clear');

	function showPreview(file) {
		if (previewUrl) URL.revokeObjectURL(previewUrl);
		previewUrl = URL.createObjectURL(file);
		preview.src = previewUrl;
		preview.hidden = false;
		placeholder.hidden = true;
	}

	function clearSelection() {
		selectionVersion += 1;
		input.value = '';
		compressionState = 'idle';
		compressionTask = Promise.resolve();
		if (previewUrl) {
			URL.revokeObjectURL(previewUrl);
			previewUrl = null;
		}
		preview.src = currentPhotoSrc || '';
		preview.hidden = !hadCurrentPhoto;
		placeholder.hidden = hadCurrentPhoto;
		status.textContent = 'Selección quitada; se conservará la foto actual.';
		if (clearButton) clearButton.hidden = true;
	}

	input.addEventListener('change', function () {
		var file = input.files && input.files[0];
		selectionVersion += 1;
		var version = selectionVersion;
		compressionState = 'idle';
		if (!file) {
			clearSelection();
			return;
		}
		if (!allowedTypes.has(file.type)) {
			clearSelection();
			status.textContent = 'Selecciona una imagen JPG, PNG o WEBP.';
			return;
		}
		if (file.size > 8 * 1024 * 1024) {
			clearSelection();
			status.textContent = 'La imagen supera el máximo de 8 MB.';
			return;
		}
		showPreview(file);
		if (clearButton) clearButton.hidden = false;
		compressionState = 'processing';
		status.textContent = 'Optimizando la foto para reducir el consumo de datos…';
		compressionTask = Promise.resolve().then(function () {
			if (typeof global.comprimirImagen !== 'function') {
				throw new Error('No está disponible el optimizador de imágenes.');
			}
			return global.comprimirImagen(file, {maxSide: 1600, quality: 0.8});
		}).then(function (optimized) {
			if (version !== selectionVersion) return;
			if (optimized !== file) {
				if (typeof global.DataTransfer !== 'function') {
					throw new Error('Este navegador no permite preparar la foto optimizada para subir.');
				}
				var transfer = new global.DataTransfer();
				transfer.items.add(optimized);
				input.files = transfer.files;
				showPreview(optimized);
			}
			compressionState = 'ready';
			var savedBytes = Math.max(0, file.size - optimized.size);
			var savedLabel = savedBytes
				? ' · ' + Math.round(savedBytes / 1024) + ' KB menos'
				: ' · ya tiene un tamaño optimizado';
			status.textContent = optimized.name + savedLabel + ' · lista para guardar.';
		}).catch(function (error) {
			if (version !== selectionVersion) return;
			compressionState = 'error';
			status.textContent = (error && error.message ? error.message : 'No se pudo optimizar la foto.')
				+ ' Puedes quitar la selección o elegir otra imagen.';
		});
	});

	if (clearButton) clearButton.addEventListener('click', clearSelection);

	if (form) form.addEventListener('submit', function (event) {
		if (!(input.files && input.files.length)) return;
		if (compressionState === 'ready') return;
		event.preventDefault();
		if (compressionState === 'error') return;
		if (form.dataset.profileCompressionWaiting === 'true') return;
		form.dataset.profileCompressionWaiting = 'true';
		var submitter = event.submitter;
		compressionTask.then(function () {
			form.dataset.profileCompressionWaiting = 'false';
			if (compressionState !== 'ready') return;
			if (typeof form.requestSubmit === 'function') {
				if (submitter) form.requestSubmit(submitter);
				else form.requestSubmit();
			} else {
				form.submit();
			}
		});
	});

	preview.addEventListener('error', function () {
		if (previewUrl) return;
		preview.hidden = true;
		placeholder.hidden = false;
	});
})(window);
