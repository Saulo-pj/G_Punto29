(function () {
	'use strict';
	var valuesNode = document.getElementById('user-form-values');
	var savedValues = valuesNode ? JSON.parse(valuesNode.textContent) : {};
	if (savedValues.tipo_form) {
		document.querySelectorAll('form').forEach(function (form) {
			var action = form.querySelector('[name="tipo_form"]');
			var oldId = form.querySelector('[name="old_id_usuario"]');
			if (!action || action.value !== savedValues.tipo_form || (oldId && oldId.value !== savedValues.old_id_usuario)) return;
			form.querySelectorAll('input[type="checkbox"]').forEach(function (input) { input.checked = false; });
			Object.keys(savedValues).forEach(function (name) {
				var input = form.elements.namedItem(name);
				if (input) { if (input.type === 'checkbox') input.checked = savedValues[name] === 'on'; else input.value = savedValues[name]; }
			});
			var modal = form.closest('dialog');
			if (modal) modal.showModal();
			var row = form.closest('[data-user-edit-row]');
			if (row) location.hash = row.id;
		});
	}

	document.querySelectorAll('form').forEach(function (form) {
		var role = form.querySelector('select[name="id_rol"]');
		if (!role && !form.querySelector('[name="nueva_password"]')) return;
		var rotations = form.querySelectorAll('[name="puede_cambiar_sede"], [name="puede_cambiar_turno"]');
		var subarea = form.querySelector('[name="subarea"]');
		function updateRole() {
			if (!role) return;
			var name = role.options[role.selectedIndex].dataset.role;
			rotations.forEach(function (rotation) {
				rotation.disabled = !['admin_sala', 'cajera'].includes(name);
				if (rotation.disabled) rotation.checked = false;
			});
			subarea.disabled = name !== 'cocinero';
			subarea.required = name === 'cocinero';
		}
		if (role) role.addEventListener('change', updateRole);
		updateRole();
		['id_usuario', 'username', 'email', 'password'].forEach(function (name) {
			var input = form.querySelector('input[name="' + name + '"]') || (name === 'password' && form.querySelector('[name="nueva_password"]'));
			if (!input) return;
			var message = document.createElement('small');
			message.className = 'user-field-error';
			message.setAttribute('aria-live', 'polite');
			input.after(message);
			var meter, strength;
			if (name === 'password') {
				var hint = document.createElement('small');
				hint.textContent = 'Mínimo 8 caracteres, con letras y números. No se exigen mayúsculas ni símbolos.';
				meter = document.createElement('meter');
				meter.className = 'password-strength';
				meter.min = 0; meter.max = 4; meter.low = 2; meter.high = 3; meter.optimum = 4;
				meter.setAttribute('aria-label', 'Seguridad de contraseña');
				strength = document.createElement('small');
				strength.setAttribute('aria-live', 'polite');
				message.after(hint, meter, strength);
			}
			function validate() {
				var value = input.value, error = '';
				if (name === 'id_usuario' && !/^[0-9]{8}$/.test(value)) error = 'El DNI debe contener exactamente 8 números';
				if (name === 'username' && !value.trim()) error = 'El nombre de usuario es obligatorio';
				if (!error && (name === 'id_usuario' || name === 'username')) {
					var oldId = form.querySelector('[name="old_id_usuario"]');
					var duplicate = Array.from(document.querySelectorAll('[data-user-row]')).some(function (row) {
						if (oldId && row.dataset.userId === oldId.value) return false;
						return name === 'username' ? row.dataset.username.toLowerCase() === value.trim().toLowerCase() : row.dataset.userId === value || row.dataset.dni === value;
					});
					if (duplicate) error = name === 'username' ? 'El nombre de usuario ya está registrado' : 'El DNI ya está registrado';
				}
				if (name === 'email' && value && !/^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/.test(value)) error = 'Escribe un correo válido, con @ y un dominio con punto';
				if (name === 'password') {
					var valid = value.length >= 8 && /[a-zA-Z]/.test(value) && /[0-9]/.test(value);
					if ((input.required || value) && !valid) error = 'La contraseña debe tener al menos 8 caracteres e incluir letras y números';
					meter.value = !value ? 0 : !valid ? 1 : value.length < 12 ? 2 : value.length < 16 ? 3 : 4;
					strength.textContent = ['Sin contraseña', 'Débil', 'Aceptable', 'Buena', 'Fuerte'][meter.value];
				}
				input.setCustomValidity(error);
				input.setAttribute('aria-invalid', error ? 'true' : 'false');
				message.textContent = error;
				return !error;
			}
			input.addEventListener('input', validate);
			input.addEventListener('blur', function () { if (!validate()) input.reportValidity(); });
			input.addEventListener('invalid', validate);
			form.addEventListener('submit', function (event) { if (!validate()) { event.preventDefault(); input.reportValidity(); } });
		});
	});

	var dialog = document.getElementById('create-user-dialog');
	var openButton = document.getElementById('open-create-user');
	var userSearch = document.getElementById('user-search');
	var filterContainer = document.getElementById('user-active-filters');
	var count = document.getElementById('user-filter-count');
	var emptyRow = document.getElementById('user-no-filter-results');
	if (!userSearch || !filterContainer || !count || !emptyRow) return;

	var filters = [
		{key: 'search', label: 'Buscar', element: userSearch},
		{key: 'role', label: 'Rol', element: document.getElementById('user-role-filter')},
		{key: 'site', label: 'Sede', element: document.getElementById('user-site-filter')},
		{key: 'shift', label: 'Turno', element: document.getElementById('user-shift-filter')},
		{key: 'state', label: 'Estado', element: document.getElementById('user-state-filter')}
	];
	var rows = Array.from(document.querySelectorAll('[data-user-row]'));

	function normalize(value) {
		return String(value || '').toLocaleLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();
	}

	function filterValue(filter) {
		if (!filter.element) return '';
		return filter.key === 'search' ? filter.element.value.trim() : filter.element.value;
	}

	function filterLabel(filter) {
		if (filter.key === 'search') return filterValue(filter);
		var option = filter.element.options[filter.element.selectedIndex];
		return option ? option.textContent.trim() : filterValue(filter);
	}

	function renderChips() {
		filterContainer.replaceChildren();
		filters.forEach(function (filter) {
			var value = filterValue(filter);
			if (!value) return;
			var chip = document.createElement('span');
			chip.className = 'settings-filter-chip';
			var text = document.createElement('span');
			text.textContent = filter.label + ': ' + filterLabel(filter);
			var clear = document.createElement('button');
			clear.type = 'button';
			clear.textContent = '×';
			clear.setAttribute('aria-label', 'Quitar filtro ' + filter.label);
			clear.addEventListener('click', function () {
				filter.element.value = '';
				filter.element.dispatchEvent(new Event(filter.key === 'search' ? 'input' : 'change', {bubbles: true}));
				filter.element.focus();
			});
			chip.append(text, clear);
			filterContainer.appendChild(chip);
		});
	}

	function applyFilters() {
		var query = normalize(filterValue(filters[0]));
		var selected = {};
		filters.slice(1).forEach(function (filter) {
			selected[filter.key] = filterValue(filter);
		});
		var visibleCount = 0;
		rows.forEach(function (row) {
			var matches = (!query || normalize(row.dataset.search).includes(query))
				&& (!selected.role || row.dataset.role === selected.role)
				&& (!selected.site || row.dataset.site === selected.site)
				&& (!selected.shift || row.dataset.shift === selected.shift)
				&& (!selected.state || row.dataset.state === selected.state);
			row.hidden = !matches;
			var editRow = Array.from(document.querySelectorAll('[data-user-edit-row]')).find(function (candidate) {
				return candidate.dataset.userEditRow === row.dataset.userId;
			});
			if (editRow) editRow.classList.toggle('is-filtered-out', !matches);
			if (matches) visibleCount += 1;
		});
		emptyRow.hidden = visibleCount > 0;
		count.textContent = 'Mostrando ' + visibleCount + ' de ' + rows.length + ' usuarios.';
		renderChips();
	}

	filters.forEach(function (filter) {
		if (!filter.element) return;
		filter.element.addEventListener(filter.key === 'search' ? 'input' : 'change', applyFilters);
	});

	if (dialog && openButton) {
		function closeDialog() {
			if (typeof dialog.close === 'function') dialog.close();
			else dialog.removeAttribute('open');
		}
		openButton.addEventListener('click', function () {
			if (typeof dialog.showModal === 'function') dialog.showModal();
			else dialog.setAttribute('open', '');
			var firstField = dialog.querySelector('input[name="id_usuario"]');
			if (firstField) firstField.focus();
		});
		dialog.querySelectorAll('[data-close-create-user]').forEach(function (button) {
			button.addEventListener('click', closeDialog);
		});
		dialog.addEventListener('click', function (event) {
			if (event.target === dialog) closeDialog();
		});
	}

	applyFilters();
})();
