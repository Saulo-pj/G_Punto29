(function () {
	'use strict';

	var input = document.getElementById('foto_perfil');
	var preview = document.getElementById('profile-photo-preview');
	var placeholder = document.getElementById('profile-photo-placeholder');
	var status = document.getElementById('profile-photo-status');
	if (!input || !preview || !placeholder || !status) return;

	var previewUrl = null;
	var allowedTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);

	input.addEventListener('change', function () {
		var file = input.files && input.files[0];
		if (!file) return;
		if (!allowedTypes.has(file.type)) {
			input.value = '';
			status.textContent = 'Selecciona una imagen JPG, PNG o WEBP.';
			return;
		}
		if (file.size > 8 * 1024 * 1024) {
			input.value = '';
			status.textContent = 'La imagen supera el máximo de 8 MB.';
			return;
		}
		if (previewUrl) URL.revokeObjectURL(previewUrl);
		previewUrl = URL.createObjectURL(file);
		preview.src = previewUrl;
		preview.hidden = false;
		placeholder.hidden = true;
		status.textContent = file.name + ' · lista para guardar.';
	});

	preview.addEventListener('error', function () {
		if (previewUrl) return;
		preview.hidden = true;
		placeholder.hidden = false;
	});
})();
