/* High-Density UX para Inventario de Productos por Sede */
document.addEventListener('DOMContentLoaded', () => {
	const table = document.getElementById('inventario-table');
	if (!table || table.dataset.hdBound) return; // Evita interferir o duplicar listeners
	table.dataset.hdBound = '1';

	const UX = window.P29CatalogUX;
	if (!UX) return;

	const lucidePaths = {
		'edit-3': '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L8 18l-4 1 1-4Z"/>',
		'lock-keyhole': '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/><circle cx="12" cy="16" r="1"/>',
		'file-spreadsheet': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h8M12 13v4"/>',
		upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5M12 3v12"/>',
		download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
		plus: '<path d="M12 5v14M5 12h14"/>',
		'pen-line': '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L8 18l-4 1 1-4Z"/>',
		'trash-2': '<path d="M3 6h18M8 6V4h8v2m3 0-1 14H6L5 6m4 4v6m6-6v6"/>'
	};
	function renderLucideIcons(scope = document) {
		scope.querySelectorAll('i[data-lucide]').forEach(node => {
			const name = node.dataset.lucide;
			const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
			svg.setAttribute('data-lucide', name);
			svg.setAttribute('viewBox', '0 0 24 24');
			svg.setAttribute('fill', 'none');
			svg.setAttribute('stroke', 'currentColor');
			svg.setAttribute('stroke-width', '1.75');
			svg.setAttribute('stroke-linecap', 'round');
			svg.setAttribute('stroke-linejoin', 'round');
			svg.setAttribute('aria-hidden', 'true');
			svg.classList.add('ui-icon');
			svg.innerHTML = lucidePaths[name] || lucidePaths.plus;
			node.replaceWith(svg);
		});
	}
	renderLucideIcons();

	const sedeTree = window.INVENTORY_SEDE_TREE || {};
	const pageEl = document.querySelector('.hd-page');
	const selectedSede = pageEl?.dataset.selectedSede || '';
	const searchInput = document.getElementById('inv-search-input');
	const catFilter = document.getElementById('inv-filter-cat');
	const unitFilter = document.getElementById('inv-filter-unit');
	const visibleCounter = document.getElementById('inv-visible-count');
	const toggleEditBtn = document.getElementById('btn-toggle-table-edit');

	const editModal = document.getElementById('inv-edit-modal');
	const editForm = document.getElementById('inv-edit-form');
	const addModal = document.getElementById('inv-add-modal');
	const addForm = document.getElementById('inv-add-form');
	const addSearchInput = document.getElementById('iaf-search');
	const addProductSelect = document.getElementById('iaf-product');
	const importModal = document.getElementById('inv-import-modal');
	const previewForm = document.getElementById('inv-preview-form');
	const previewResults = document.getElementById('inv-preview-results');
	const previewSummary = document.getElementById('inv-preview-summary');
	const previewErrors = document.getElementById('inv-preview-errors');
	const previewTableBody = document.querySelector('#inv-preview-table tbody');
	const confirmImportBtn = document.getElementById('btn-inv-confirm-import');
	let pendingToken = '';
	let availableProductsCache = [];
	let tableEditMode = false;

	// --- Botón Lápiz global de protección (Modo Lectura ↔ Modo Edición) ---
	function setTableEditMode(active) {
		tableEditMode = Boolean(active && window.INVENTORY_CAN_EDIT);
		if (pageEl) {
			pageEl.classList.toggle('is-editing-table', tableEditMode);
			pageEl.dataset.editMode = tableEditMode ? 'true' : 'false';
		}
		if (toggleEditBtn) {
			toggleEditBtn.classList.toggle('is-active', tableEditMode);
			toggleEditBtn.setAttribute('aria-pressed', tableEditMode ? 'true' : 'false');
			const modeIcon = toggleEditBtn.querySelector('svg[data-lucide]');
			if (modeIcon) {
				const name = tableEditMode ? 'lock-keyhole' : 'edit-3';
				modeIcon.dataset.lucide = name;
				modeIcon.innerHTML = lucidePaths[name];
			}
			const labelText = tableEditMode ? 'Finalizar edición (bloquear tabla)' : 'Editar tabla';
			toggleEditBtn.title = labelText;
			toggleEditBtn.setAttribute('aria-label', labelText);
			const labelSpan = toggleEditBtn.querySelector('span');
			if (labelSpan) labelSpan.textContent = tableEditMode ? 'Finalizar' : 'Editar';
		}
		table.querySelectorAll('.hd-edit-only button, .hd-edit-only input').forEach(control => {
			control.disabled = !tableEditMode;
		});
		if (tableEditMode) {
			UX.toast('Modo edición activado. Enter guarda y pasa a la siguiente fila.', 'warn', 2400);
		} else {
			UX.toast('Tabla bloqueada en modo lectura.', 'ok', 1800);
		}
	}

	toggleEditBtn?.addEventListener('click', () => setTableEditMode(!tableEditMode));


	function applyFilters() {
		const qTokens = UX.fuzzyNormalize(searchInput?.value || '').split(' ').filter(Boolean);
		const cat = catFilter?.value || '';
		const unit = unitFilter?.value || '';
		let visible = 0;
		for (const row of table.querySelectorAll('tbody tr[data-search]')) {
			const hay = UX.fuzzyNormalize(row.dataset.search || '');
			const ok = qTokens.every(t => hay.includes(t))
				&& (!cat || row.dataset.categoria === cat)
				&& (!unit || row.dataset.unidad === unit);
			row.hidden = !ok;
			if (ok) visible += 1;
		}
		if (visibleCounter) visibleCounter.textContent = String(visible);
	}

	UX.attachFuzzyTableSearch({
		input: searchInput,
		table,
		counterEl: visibleCounter,
		onEnterRow: row => { if (tableEditMode && window.INVENTORY_CAN_EDIT) openEditRow(row); },
	});
	[catFilter, unitFilter].forEach(el => el?.addEventListener('change', applyFilters));
	searchInput?.addEventListener('input', applyFilters);
	applyFilters();

	function openEditRow(row) {
		if (!tableEditMode || !editModal || !editForm || !row) return;
		const sedeId = row.dataset.sede || selectedSede;
		editForm.elements.id_producto.value = row.dataset.id;
		editForm.elements.id_sede.value = sedeId;
		editForm.elements.display_id.value = row.dataset.id;
		editForm.elements.display_nombre.value = row.dataset.nombre;
		editForm.elements.display_categoria.value = row.dataset.categoria;
		editForm.elements.display_unidad.value = row.dataset.unidad;
		editForm.elements.punto_minimo.value = row.dataset.min;
		editForm.elements.stock_actual.value = row.dataset.stock;

		UX.openModal(editModal);
	}

	function updateRowUi(row, item) {
		if (!row) return;
		if (item.punto_minimo !== undefined) {
			row.dataset.min = String(item.punto_minimo);
			const cell = row.querySelector('[data-cell-min]');
			if (cell) cell.textContent = String(item.punto_minimo);
		}
		if (item.stock_actual !== undefined) {
			const valStr = String(item.stock_actual);
			row.dataset.stock = valStr;
			const textCell = row.querySelector('[data-cell-stock-text]');
			if (textCell) textCell.textContent = valStr;
			const inputCell = row.querySelector('[data-stock-input]');
			if (inputCell && document.activeElement !== inputCell) inputCell.value = valStr;
			else if (inputCell) inputCell.value = valStr;
		}
		if (item.status_label) {
			const pill = row.querySelector('[data-cell-status]');
			if (pill) {
				pill.textContent = item.status_label;
				pill.className = `hd-pill ${item.status_class}`;
			}
		}
		row.dataset.search = `${row.dataset.id} ${row.dataset.nombre} ${row.dataset.categoria} ${row.dataset.unidad}`;
	}

	async function saveInlineStockInput(input) {
		const row = input?.closest('tr');
		if (!row || !tableEditMode) return;
		const rawVal = input.value.trim();
		const nextNum = parseFloat(rawVal);
		const prevNum = parseFloat(row.dataset.stock || '0');
		if (Number.isNaN(nextNum) || nextNum < 0) {
			input.value = row.dataset.stock || '0';
			UX.toast('Ingresa un valor de stock válido (0 o mayor).', 'error');
			return;
		}
		if (Math.abs(nextNum - prevNum) < 1e-6) return;
		if (input.dataset.savingValue !== undefined && Math.abs(nextNum - parseFloat(input.dataset.savingValue)) < 1e-6) return;
		input.dataset.savingValue = String(nextNum);
		try {
			const res = await UX.postJson('/api/inventario/stock-set', {
				id_producto: row.dataset.id,
				id_sede: row.dataset.sede || selectedSede,
				stock_actual: nextNum,
			});
			updateRowUi(row, res);
			input.classList.remove('is-saved');
			void input.offsetWidth;
			input.classList.add('is-saved');
			window.setTimeout(() => input.classList.remove('is-saved'), 900);
			UX.toast(res.message, 'ok', 1600);
		} catch (err) {
			input.value = row.dataset.stock || '0';
			UX.toast(err.message, 'error');
		} finally {
			delete input.dataset.savingValue;
		}
	}

	// Captura rápida con Enter -> guarda y salta al input de la siguiente fila visible
	table.addEventListener('keydown', event => {
		const input = event.target.closest('[data-stock-input]');
		if (!input) return;
		if (event.key === 'Enter') {
			event.preventDefault();
			const visibleInputs = Array.from(table.querySelectorAll('tbody tr[data-search]:not([hidden]) [data-stock-input]'));
			const currentIndex = visibleInputs.indexOf(input);
			const nextInput = currentIndex >= 0 ? visibleInputs[currentIndex + 1] : null;
			saveInlineStockInput(input);
			if (nextInput) {
				nextInput.focus();
				nextInput.select();
				nextInput.scrollIntoView?.({ block: 'nearest' });
			}
		} else if (event.key === 'Escape') {
			const row = input.closest('tr');
			if (row) input.value = row.dataset.stock || '0';
			input.blur();
		}
	});

	table.addEventListener('blur', event => {
		const input = event.target.closest('[data-stock-input]');
		if (input && tableEditMode) saveInlineStockInput(input);
	}, true);

	// Stepper rápido + / - inline y botón editar (solo en Modo Edición)
	table.addEventListener('click', async event => {
		if (!tableEditMode) return;
		const stepBtn = event.target.closest('[data-stock-step]');
		if (stepBtn) {
			const row = stepBtn.closest('tr');
			const delta = Number(stepBtn.dataset.stockStep || 0);
			stepBtn.disabled = true;
			try {
				const res = await UX.postJson('/api/inventario/stock-step', {
					id_producto: row.dataset.id,
					id_sede: row.dataset.sede || selectedSede,
					delta,
				});
				updateRowUi(row, res);
				UX.toast(res.message, 'ok', 1600);
			} catch (err) {
				UX.toast(err.message, 'error');
			} finally {
				stepBtn.disabled = !tableEditMode;
			}
			return;
		}
		const editBtn = event.target.closest('[data-edit-inv]');
		if (editBtn) openEditRow(editBtn.closest('tr'));
	});

	// Confirmación propia al retirar del catálogo (solo en Modo Edición)
	table.addEventListener('submit', async event => {
		const form = event.target.closest('.inv-retire-form');
		if (!form) return;
		event.preventDefault();
		if (!tableEditMode) return;
		const row = form.closest('tr');
		const ok = await UX.confirmDialog({
			title: 'Retirar del catálogo',
			message: `¿Marcar "${row?.dataset.nombre}" (${row?.dataset.id}) como Inactivo en todas las sedes? El historial se conserva.`,
			confirmText: 'Retirar',
			danger: true,
		});
		if (ok) form.submit();
	});

	// Guardar edición de inventario por sede
	editForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const submitBtn = editForm.querySelector('[type="submit"]');
		if (submitBtn) submitBtn.disabled = true;
		try {
			const payload = {
				id_producto: editForm.elements.id_producto.value,
				id_sede: editForm.elements.id_sede.value,
				punto_minimo: editForm.elements.punto_minimo.value,
				stock_actual: editForm.elements.stock_actual.value,
			};
			const res = await UX.postJson('/api/inventario/item', payload);
			const row = table.querySelector(`tbody tr[data-id="${CSS.escape(payload.id_producto)}"]`);
			updateRowUi(row, res.item);
			UX.closeModal(editModal);
			UX.toast(res.message, 'ok');
			applyFilters();
		} catch (err) {
			UX.toast(err.message, 'error');
		} finally {
			if (submitBtn) submitBtn.disabled = false;
		}
	});

	// --- Modal Agregar Producto existente de `Productos` a esta sede ---
	function renderAvailableProducts(filterText = '') {
		if (!addProductSelect) return;
		const tokens = UX.fuzzyNormalize(filterText).split(' ').filter(Boolean);
		const matches = availableProductsCache.filter(item => {
			const hay = UX.fuzzyNormalize(`${item.id_producto} ${item.nombre_producto} ${item.categoria} ${item.unidad}`);
			return tokens.every(t => hay.includes(t));
		});
		addProductSelect.innerHTML = '';
		if (!matches.length) {
			addProductSelect.add(new Option(availableProductsCache.length ? 'Sin coincidencias' : 'Todos los productos activos ya están en esta sede', ''));
			return;
		}
		matches.forEach(item => {
			const label = `${item.id_producto} — ${item.nombre_producto} (${item.categoria || 'Sin cat.'} · ${item.unidad || 'unid.'})`;
			addProductSelect.add(new Option(label, item.id_producto));
		});
	}

	async function openAddModal() {
		if (!addModal || !addForm) return;
		addForm.reset();
		if (addSearchInput) addSearchInput.value = '';
		if (addProductSelect) addProductSelect.innerHTML = '<option value="">Cargando productos disponibles…</option>';
		UX.openModal(addModal);
		try {
			const response = await fetch(`/api/inventario/productos-disponibles?id_sede=${encodeURIComponent(selectedSede)}`, {
				credentials: 'same-origin',
				headers: { 'X-Requested-With': 'XMLHttpRequest' },
			});
			const data = await response.json();
			availableProductsCache = Array.isArray(data.items) ? data.items : [];
			renderAvailableProducts('');
		} catch (err) {
			UX.toast('No se pudieron cargar los productos disponibles.', 'error');
		}
	}

	document.getElementById('btn-open-inv-add')?.addEventListener('click', openAddModal);
	document.querySelectorAll('[data-trigger-inv-add]').forEach(btn => btn.addEventListener('click', openAddModal));
	addSearchInput?.addEventListener('input', () => renderAvailableProducts(addSearchInput.value));

	addForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const pid = addForm.elements.id_producto.value;
		if (!pid) {
			UX.toast('Selecciona un producto del catálogo maestro.', 'error');
			return;
		}
		const submitBtn = addForm.querySelector('[type="submit"]');
		if (submitBtn) submitBtn.disabled = true;
		try {
			const res = await UX.postJson('/api/inventario/agregar', {
				id_sede: selectedSede,
				id_producto: pid,
				punto_minimo: addForm.elements.punto_minimo.value,
				stock_actual: addForm.elements.stock_actual.value,
			});
			UX.closeModal(addModal);
			UX.toast(res.message, 'ok');
			window.setTimeout(() => window.location.reload(), 380);
		} catch (err) {
			UX.toast(err.message, 'error');
		} finally {
			if (submitBtn) submitBtn.disabled = false;
		}
	});

	// --- Modal Importar Excel con VISTA PREVIA y VALIDACIÓN ESTRICTA ---
	function openImportModal() {
		pendingToken = '';
		previewForm?.reset();
		if (previewResults) previewResults.hidden = true;
		if (confirmImportBtn) confirmImportBtn.disabled = true;
		UX.openModal(importModal);
	}

	document.getElementById('btn-open-inv-import')?.addEventListener('click', openImportModal);
	document.querySelectorAll('[data-trigger-inv-import]').forEach(btn => btn.addEventListener('click', openImportModal));

	previewForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const valBtn = document.getElementById('btn-inv-validate');
		const prevHtml = valBtn?.innerHTML;
		if (valBtn) {
			valBtn.disabled = true;
			valBtn.innerHTML = '<span class="hd-spinner"></span> Validando...';
		}
		if (confirmImportBtn) confirmImportBtn.disabled = true;
		try {
			const fd = new FormData(previewForm);
			const { ok, data } = await UX.postForm('/inventario/import/preview', fd);
			pendingToken = data.token || '';
			if (!previewResults) return;
			previewResults.hidden = false;

			previewSummary.innerHTML = `
				<span class="hd-kpi-chip">Total filas: <strong>${data.total_rows ?? 0}</strong></span>
				<span class="hd-kpi-chip is-ok">Válidas: <strong>${data.valid_count ?? 0}</strong></span>
				<span class="hd-kpi-chip ${(data.error_count || 0) > 0 ? 'is-danger' : 'is-ok'}">Errores: <strong>${data.error_count ?? 0}</strong></span>`;

			if (Array.isArray(data.errors) && data.errors.length) {
				previewErrors.hidden = false;
				previewErrors.innerHTML = data.errors.map(err => {
					const li = document.createElement('li');
					li.textContent = `Fila ${err.row} · ${err.field}: ${err.message}`;
					return li.outerHTML;
				}).join('');
			} else {
				previewErrors.hidden = true;
				previewErrors.innerHTML = '';
			}

			previewTableBody.innerHTML = '';
			(data.error_rows || []).forEach(r => {
				const tr = document.createElement('tr');
				tr.style.background = '#feeceb';
				tr.innerHTML = `<td>${r.row}</td><td><span class="hd-id-code"></span></td><td></td><td></td><td></td><td class="hd-num">—</td><td class="hd-num">—</td><td><span class="hd-pill danger">Bloqueada</span></td>`;
				tr.children[1].querySelector('span').textContent = r.id_producto || '—';
				tr.children[2].textContent = r.producto || '—';
				tr.children[3].textContent = r.categoria || '—';
				tr.children[4].textContent = r.unidad || '—';
				previewTableBody.appendChild(tr);
			});
			(data.valid_rows || []).forEach(r => {
				const tr = document.createElement('tr');
				const label = r.is_new_in_sede ? 'Nueva en sede' : 'Lista';
				tr.innerHTML = `<td>${r.row}</td><td><span class="hd-id-code"></span></td><td></td><td></td><td></td><td class="hd-num"></td><td class="hd-num"></td><td><span class="hd-pill ok">${label}</span></td>`;
				tr.children[1].querySelector('span').textContent = r.id_producto;
				tr.children[2].textContent = r.producto;
				tr.children[3].textContent = r.categoria;
				tr.children[4].textContent = r.unidad;
				tr.children[5].textContent = String(r.punto_minimo);
				tr.children[6].textContent = String(r.stock_actual);
				previewTableBody.appendChild(tr);
			});

			const canConfirm = Boolean(ok && data.ok && (data.valid_count || 0) > 0);
			if (confirmImportBtn) confirmImportBtn.disabled = !canConfirm;
			if (!canConfirm && (data.error_count || 0) > 0) {
				UX.toast('Importación bloqueada por inconsistencias con Productos.', 'error', 4800);
			} else if (canConfirm) {
				UX.toast('Validación exitosa. Revisa y confirma la importación.', 'ok');
			}
		} catch (err) {
			UX.toast(err.message || 'No se pudo validar el archivo.', 'error');
		} finally {
			if (valBtn) {
				valBtn.disabled = false;
				valBtn.innerHTML = prevHtml;
			}
		}
	});

	confirmImportBtn?.addEventListener('click', async () => {
		if (!pendingToken) return;
		confirmImportBtn.disabled = true;
		const prevHtml = confirmImportBtn.innerHTML;
		confirmImportBtn.innerHTML = '<span class="hd-spinner"></span> Guardando...';
		try {
			const res = await UX.postJson('/inventario/import/confirm', { token: pendingToken });
			UX.closeModal(importModal);
			UX.toast(res.message, 'ok', 4200);
			window.setTimeout(() => window.location.reload(), 500);
		} catch (err) {
			UX.toast(err.message, 'error', 5000);
			confirmImportBtn.disabled = false;
		} finally {
			confirmImportBtn.innerHTML = prevHtml;
		}
	});
});
