(function () {
	'use strict';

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
