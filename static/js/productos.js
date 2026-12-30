/* Interacciones de Catálogo Maestro: Productos, Categorías, Unidades y Excel .xlsx */
document.addEventListener('DOMContentLoaded', () => {
	const UX = window.P29CatalogUX;
	if (!UX) return;

	const table = document.getElementById('productos-table');
	const searchInput = document.getElementById('productos-search');
	const catFilter = document.getElementById('productos-filter-cat');
	const unitFilter = document.getElementById('productos-filter-unit');
	const statusFilter = document.getElementById('productos-filter-status');
	const visibleCounter = document.getElementById('productos-visible-count');
	const productModal = document.getElementById('producto-modal');
	const productForm = document.getElementById('producto-form');
	const importModal = document.getElementById('productos-import-modal');
	const importForm = document.getElementById('productos-import-form');
	const importErrorsBox = document.getElementById('productos-import-errors');

	// Tabs principales (Catálogo | Categorías y Unidades)
	document.querySelectorAll('[data-hd-tab]').forEach(btn => {
		btn.addEventListener('click', () => {
			const target = btn.dataset.hdTab;
			document.querySelectorAll('[data-hd-tab]').forEach(b => b.classList.toggle('is-active', b === btn));
			document.querySelectorAll('[data-hd-panel]').forEach(p => { p.hidden = p.dataset.hdPanel !== target; });
		});
	});

	function openEditProduct(row) {
		if (!productForm || !productModal) return;
		productForm.reset();
		document.getElementById('producto-modal-title').textContent = row ? `Editar ${row.dataset.id}` : 'Nuevo producto maestro';
		productForm.elements.id_producto.value = row?.dataset.id || '';
		productForm.elements.id_producto.readOnly = Boolean(row);
		productForm.elements.nombre_producto.value = row?.dataset.nombre || '';
		productForm.elements.categoria.value = row?.dataset.categoria || '';
		productForm.elements.unidad.value = row?.dataset.unidad || '';
		productForm.elements.estado.value = row?.dataset.estado || 'Activo';
		UX.openModal(productModal);
	}

	UX.attachFuzzyTableSearch({
		input: searchInput,
		table,
		counterEl: visibleCounter,
		onEnterRow: row => {
			if (window.PRODUCTOS_CAN_EDIT) openEditProduct(row);
		},
	});

	function applySelectFilters() {
		if (!table) return;
		const qTokens = UX.fuzzyNormalize(searchInput?.value || '').split(' ').filter(Boolean);
		const cat = catFilter?.value || '';
		const unit = unitFilter?.value || '';
		const status = statusFilter?.value || '';
		let count = 0;
		for (const row of table.querySelectorAll('tbody tr[data-search]')) {
			const hay = UX.fuzzyNormalize(row.dataset.search || '');
			const ok = qTokens.every(t => hay.includes(t))
				&& (!cat || row.dataset.categoria === cat)
				&& (!unit || row.dataset.unidad === unit)
				&& (!status || row.dataset.estado === status);
			row.hidden = !ok;
			if (ok) count += 1;
		}
		if (visibleCounter) visibleCounter.textContent = String(count);
	}

	[searchInput, catFilter, unitFilter, statusFilter].forEach(el => {
		el?.addEventListener('change', applySelectFilters);
		if (el === searchInput) el?.addEventListener('input', applySelectFilters);
	});

	document.getElementById('btn-new-producto')?.addEventListener('click', () => openEditProduct(null));
	document.getElementById('btn-open-productos-import')?.addEventListener('click', () => {
		if (importErrorsBox) { importErrorsBox.hidden = true; importErrorsBox.innerHTML = ''; }
		importForm?.reset();
		UX.openModal(importModal);
	});

	table?.addEventListener('click', async event => {
		const editBtn = event.target.closest('[data-edit-product]');
		if (editBtn) {
			openEditProduct(editBtn.closest('tr'));
			return;
		}
		const toggleBtn = event.target.closest('[data-toggle-state]');
		if (toggleBtn) {
			const row = toggleBtn.closest('tr');
			const nextState = row.dataset.estado === 'Activo' ? 'Inactivo' : 'Activo';
			const ok = await UX.confirmDialog({
				title: nextState === 'Inactivo' ? 'Desactivar producto' : 'Activar producto',
				message: `¿Marcar "${row.dataset.nombre}" (${row.dataset.id}) como ${nextState}?`,
				confirmText: nextState === 'Inactivo' ? 'Desactivar' : 'Activar',
				danger: nextState === 'Inactivo',
			});
			if (!ok) return;
			try {
				const res = await UX.postJson('/api/productos/estado', { id_producto: row.dataset.id, estado: nextState });
				UX.toast(res.message, 'ok');
				window.setTimeout(() => window.location.reload(), 320);
			} catch (err) {
				UX.toast(err.message, 'error');
			}
		}
	});

	productForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const submitBtn = productForm.querySelector('[type="submit"]');
		if (submitBtn) submitBtn.disabled = true;
		try {
			const payload = {
				id_producto: productForm.elements.id_producto.value.trim(),
				nombre_producto: productForm.elements.nombre_producto.value.trim(),
				categoria: productForm.elements.categoria.value,
				unidad: productForm.elements.unidad.value,
				estado: productForm.elements.estado.value,
			};
			const res = await UX.postJson('/api/productos/save', payload);
			UX.closeModal(productModal);
			UX.toast(res.message, 'ok');
			window.setTimeout(() => window.location.reload(), 300);
		} catch (err) {
			UX.toast(err.message, 'error');
		} finally {
			if (submitBtn) submitBtn.disabled = false;
		}
	});

	// Importación masiva .xlsx de Productos
	importForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const submitBtn = importForm.querySelector('[type="submit"]');
		const prevHtml = submitBtn?.innerHTML;
		if (submitBtn) {
			submitBtn.disabled = true;
			submitBtn.innerHTML = '<span class="hd-spinner"></span> Importando...';
		}
		if (importErrorsBox) { importErrorsBox.hidden = true; importErrorsBox.innerHTML = ''; }
		try {
			const fd = new FormData(importForm);
			const { ok, data } = await UX.postForm('/productos/import', fd);
			if (!ok || !data.ok) {
				if (importErrorsBox && Array.isArray(data.errors) && data.errors.length) {
					importErrorsBox.innerHTML = data.errors.map(err => `<li>${err}</li>`).join('');
					importErrorsBox.hidden = false;
				}
				UX.toast(data.message || 'Errores al importar Excel.', 'error', 5000);
				return;
			}
			UX.closeModal(importModal);
			UX.toast(data.message, 'ok', 4200);
			window.setTimeout(() => window.location.reload(), 500);
		} catch (err) {
			UX.toast(err.message || 'Error al importar.', 'error');
		} finally {
			if (submitBtn) {
				submitBtn.disabled = false;
				submitBtn.innerHTML = prevHtml;
			}
		}
	});

	// Configurador de Categorías y Unidades con propagación automática
	function wireCatalogConfig(kind, endpoint, listId, formId) {
		const form = document.getElementById(formId);
		const list = document.getElementById(listId);
		const idField = kind === 'categorias' ? 'id_categoria' : 'id_unidad';
		const label = kind === 'categorias' ? 'categoría' : 'unidad';

		function refreshList(items) {
			if (!list) return;
			list.innerHTML = '';
			items.forEach(item => {
				const row = document.createElement('div');
				row.className = 'hd-chip-row';
				row.dataset.id = item.id;
				row.dataset.name = item.nombre;
				row.innerHTML = `
					<div style="min-width:0;overflow:hidden;text-overflow:ellipsis;">
						<span class="hd-chip-name"></span>
						<span class="hd-chip-meta">(${item.count} prod.)</span>
					</div>
					<div class="hd-row-actions">
						<button type="button" class="hd-btn hd-btn-icon" data-rename title="Renombrar ${label}" aria-label="Renombrar ${label}">
							<svg class="ui-icon" aria-hidden="true"><use href="#p29-icon-edit"></use></svg>
						</button>
						<button type="button" class="hd-btn hd-btn-icon hd-btn-danger" data-delete ${item.count > 0 ? 'disabled title="En uso por productos"' : `title="Eliminar ${label}"`} aria-label="Eliminar ${label}">
							<svg class="ui-icon" aria-hidden="true"><use href="#p29-icon-trash"></use></svg>
						</button>
					</div>`;
				row.querySelector('.hd-chip-name').textContent = item.nombre;
				list.appendChild(row);
			});
		}

		form?.addEventListener('submit', async event => {
			event.preventDefault();
			const input = form.querySelector('input[name="nombre"]');
			const nombre = (input?.value || '').trim();
			if (!nombre) return;
			try {
				const res = await UX.postJson(endpoint, { action: 'create', nombre });
				UX.toast(res.message, 'ok');
				if (input) input.value = '';
				refreshList(res.items || []);
			} catch (err) {
				UX.toast(err.message, 'error');
			}
		});

		list?.addEventListener('click', async event => {
			const row = event.target.closest('.hd-chip-row');
			if (!row) return;
			const id = row.dataset.id;
			const currentName = row.dataset.name;

			if (event.target.closest('[data-rename]')) {
				const modal = document.getElementById('rename-catalog-modal');
				const rForm = document.getElementById('rename-catalog-form');
				if (!modal || !rForm) return;
				document.getElementById('rename-catalog-title').textContent = `Renombrar ${label}`;
				rForm.elements.nombre.value = currentName;
				rForm.dataset.endpoint = endpoint;
				rForm.dataset.idField = idField;
				rForm.dataset.idValue = id;
				rForm.dataset.kind = kind;
				UX.openModal(modal);
				return;
			}
			if (event.target.closest('[data-delete]')) {
				const ok = await UX.confirmDialog({
					title: `Eliminar ${label}`,
					message: `¿Eliminar "${currentName}" del catálogo maestro?`,
					confirmText: 'Eliminar',
					danger: true,
				});
				if (!ok) return;
				try {
					const res = await UX.postJson(endpoint, { action: 'delete', [idField]: id });
					UX.toast(res.message, 'ok');
					refreshList(res.items || []);
				} catch (err) {
					UX.toast(err.message, 'error');
				}
			}
		});
	}

	wireCatalogConfig('categorias', '/api/productos/categorias', 'categorias-list', 'form-create-categoria');
	wireCatalogConfig('unidades', '/api/productos/unidades', 'unidades-list', 'form-create-unidad');

	const renameForm = document.getElementById('rename-catalog-form');
	renameForm?.addEventListener('submit', async event => {
		event.preventDefault();
		const nuevo = renameForm.elements.nombre.value.trim();
		if (!nuevo) return;
		try {
			const res = await UX.postJson(renameForm.dataset.endpoint, {
				action: 'rename',
				[renameForm.dataset.idField]: renameForm.dataset.idValue,
				nombre: nuevo,
			});
			UX.closeModal(document.getElementById('rename-catalog-modal'));
			UX.toast(res.message, 'ok', 4200);
			window.setTimeout(() => window.location.reload(), 450);
		} catch (err) {
			UX.toast(err.message, 'error');
		}
	});
});
