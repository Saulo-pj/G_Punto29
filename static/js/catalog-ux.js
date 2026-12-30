/* Utilidades compartidas High-Density UX — Punto 29 (sin alert/confirm nativos) */
(function () {
	function fuzzyNormalize(value) {
		return String(value || '')
			.normalize('NFD')
			.replace(/[\u0300-\u036f]/g, '')
			.toLowerCase()
			.replace(/[^a-z0-9]+/g, ' ')
			.trim();
	}

	function slugKey(value) {
		return fuzzyNormalize(value).replace(/\s+/g, '_');
	}

	function getCsrfToken() {
		return window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || '';
	}

	function ensureToastStack() {
		let stack = document.getElementById('hd-toast-stack');
		if (!stack) {
			stack = document.createElement('div');
			stack.id = 'hd-toast-stack';
			stack.className = 'hd-toast-stack';
			stack.setAttribute('role', 'status');
			stack.setAttribute('aria-live', 'polite');
			document.body.appendChild(stack);
		}
		return stack;
	}

	function toast(message, type = 'ok', duration = 3600) {
		const stack = ensureToastStack();
		const el = document.createElement('div');
		el.className = `hd-toast is-${type}`;
		const iconId = type === 'error' ? 'p29-icon-x-circle' : (type === 'warn' ? 'p29-icon-alert-triangle' : 'p29-icon-check-circle');
		el.innerHTML = `<svg class="ui-icon" aria-hidden="true"><use href="#${iconId}"></use></svg><span></span>`;
		el.querySelector('span').textContent = String(message || '');
		stack.appendChild(el);
		window.setTimeout(() => {
			el.style.opacity = '0';
			el.style.transition = 'opacity 180ms ease';
			window.setTimeout(() => el.remove(), 200);
		}, duration);
	}

	function confirmDialog({ title = 'Confirmar acción', message = '¿Deseas continuar?', confirmText = 'Confirmar', danger = false } = {}) {
		return new Promise(resolve => {
			const backdrop = document.createElement('div');
			backdrop.className = 'hd-modal-backdrop';
			backdrop.innerHTML = `
				<div class="hd-modal" role="alertdialog" aria-modal="true" style="max-width:420px;">
					<div class="hd-modal-head">
						<h2>${title}</h2>
						<button type="button" class="hd-modal-close" data-cancel aria-label="Cerrar">
							<svg class="ui-icon" aria-hidden="true"><use href="#p29-icon-close"></use></svg>
						</button>
					</div>
					<div class="hd-modal-body"><p style="margin:0;font-size:0.84rem;"></p></div>
					<div class="hd-modal-foot">
						<button type="button" class="hd-btn" data-cancel>Cancelar</button>
						<button type="button" class="hd-btn ${danger ? 'hd-btn-danger' : 'hd-btn-primary'}" data-confirm></button>
					</div>
				</div>`;
			backdrop.querySelector('p').textContent = message;
			backdrop.querySelector('[data-confirm]').textContent = confirmText;
			const close = result => {
				document.removeEventListener('keydown', onKey);
				backdrop.remove();
				resolve(result);
			};
			const onKey = ev => {
				if (ev.key === 'Escape') close(false);
			};
			document.addEventListener('keydown', onKey);
			backdrop.querySelectorAll('[data-cancel]').forEach(btn => btn.addEventListener('click', () => close(false)));
			backdrop.querySelector('[data-confirm]').addEventListener('click', () => close(true));
			backdrop.addEventListener('click', ev => { if (ev.target === backdrop) close(false); });
			document.body.appendChild(backdrop);
			backdrop.querySelector('[data-confirm]').focus();
		});
	}

	function openModal(modal) {
		if (!modal) return;
		modal.hidden = false;
		const focusTarget = modal.querySelector('[data-autofocus], input:not([type="hidden"]):not([readonly]), select, textarea');
		if (focusTarget) window.requestAnimationFrame(() => focusTarget.focus());
	}

	function closeModal(modal) {
		if (!modal) return;
		modal.hidden = true;
	}

	function bindModalEscAndBackdrop() {
		document.addEventListener('keydown', event => {
			if (event.key !== 'Escape') return;
			const openModals = Array.from(document.querySelectorAll('.hd-modal-backdrop:not([hidden])'));
			const last = openModals[openModals.length - 1];
			if (last && !last.dataset.ephemeral) closeModal(last);
		});
		document.addEventListener('click', event => {
			const closeBtn = event.target.closest('[data-modal-close]');
			if (closeBtn) {
				closeModal(closeBtn.closest('.hd-modal-backdrop'));
				return;
			}
			if (event.target.classList?.contains('hd-modal-backdrop') && !event.target.dataset.ephemeral) {
				closeModal(event.target);
			}
		});
	}

	async function postJson(url, payload) {
		const response = await fetch(url, {
			method: 'POST',
			headers: {
				'Content-Type': 'application/json',
				'X-CSRFToken': getCsrfToken(),
				'X-Requested-With': 'XMLHttpRequest',
			},
			credentials: 'same-origin',
			body: JSON.stringify(payload || {}),
		});
		const data = await response.json().catch(() => ({ ok: false, message: 'Respuesta inválida del servidor.' }));
		if (!response.ok || data.ok === false) {
			const err = new Error(data.message || 'No se pudo completar la operación.');
			err.data = data;
			err.status = response.status;
			throw err;
		}
		return data;
	}

	async function postForm(url, formData) {
		const response = await fetch(url, {
			method: 'POST',
			headers: {
				'X-CSRFToken': getCsrfToken(),
				'X-Requested-With': 'XMLHttpRequest',
			},
			credentials: 'same-origin',
			body: formData,
		});
		const data = await response.json().catch(() => ({ ok: false, message: 'Respuesta inválida del servidor.' }));
		return { status: response.status, ok: response.ok, data };
	}

	function attachFuzzyTableSearch({ input, table, counterEl = null, onEnterRow = null }) {
		if (!input || !table) return;
		const tbody = table.querySelector('tbody');
		if (!tbody) return;
		let activeIdx = -1;

		function getRows() {
			return Array.from(tbody.querySelectorAll('tr[data-search]'));
		}

		function getVisibleRows() {
			return getRows().filter(row => !row.hidden);
		}

		function clearActive() {
			getRows().forEach(r => r.classList.remove('is-kb-active'));
		}

		function applyFilter() {
			const q = fuzzyNormalize(input.value);
			const tokens = q ? q.split(' ') : [];
			const rows = getRows();
			let visible = 0;
			for (const row of rows) {
				const haystack = fuzzyNormalize(row.dataset.search || row.textContent);
				const match = tokens.every(tok => haystack.includes(tok));
				row.hidden = !match;
				if (match) visible += 1;
			}
			activeIdx = -1;
			clearActive();
			if (counterEl) counterEl.textContent = `${visible}`;
		}

		input.addEventListener('input', applyFilter);
		input.addEventListener('keydown', event => {
			const visible = getVisibleRows();
			if (event.key === 'ArrowDown') {
				event.preventDefault();
				if (!visible.length) return;
				activeIdx = (activeIdx + 1) % visible.length;
				clearActive();
				visible[activeIdx].classList.add('is-kb-active');
				visible[activeIdx].scrollIntoView({ block: 'nearest' });
			} else if (event.key === 'ArrowUp') {
				event.preventDefault();
				if (!visible.length) return;
				activeIdx = (activeIdx - 1 + visible.length) % visible.length;
				clearActive();
				visible[activeIdx].classList.add('is-kb-active');
				visible[activeIdx].scrollIntoView({ block: 'nearest' });
			} else if (event.key === 'Enter') {
				if (activeIdx >= 0 && visible[activeIdx] && typeof onEnterRow === 'function') {
					event.preventDefault();
					onEnterRow(visible[activeIdx]);
				}
			} else if (event.key === 'Escape' && input.value) {
				event.stopPropagation();
				input.value = '';
				applyFilter();
			}
		});
		applyFilter();
	}

	function populateCascadeSubareas(sedeTree, sedeId, areaName, subareaSelect, currentValue = '') {
		if (!subareaSelect) return;
		const sedeEntry = sedeTree?.[String(sedeId)] || null;
		const areaMap = sedeEntry?.areas || {};
		const matchedAreaKey = Object.keys(areaMap).find(k => slugKey(k) === slugKey(areaName));
		const subs = matchedAreaKey ? (areaMap[matchedAreaKey] || []) : [];
		subareaSelect.innerHTML = '';
		if (!subs.length) {
			const opt = document.createElement('option');
			opt.value = '';
			opt.textContent = areaName ? 'Sin subáreas habilitadas' : 'Elige un área primero';
			subareaSelect.appendChild(opt);
			return;
		}
		subs.forEach(sub => {
			const opt = document.createElement('option');
			opt.value = sub;
			opt.textContent = sub;
			if (slugKey(sub) === slugKey(currentValue)) opt.selected = true;
			subareaSelect.appendChild(opt);
		});
	}

	function populateCascadeAreas(sedeTree, sedeId, areaSelect, currentValue = '') {
		if (!areaSelect) return;
		const sedeEntry = sedeTree?.[String(sedeId)] || null;
		const areas = sedeEntry?.area_names || Object.keys(sedeEntry?.areas || {});
		areaSelect.innerHTML = '';
		if (!areas.length) {
			const opt = document.createElement('option');
			opt.value = '';
			opt.textContent = 'Sin áreas habilitadas';
			areaSelect.appendChild(opt);
			return;
		}
		areas.forEach(area => {
			const opt = document.createElement('option');
			opt.value = area;
			opt.textContent = area;
			if (slugKey(area) === slugKey(currentValue)) opt.selected = true;
			areaSelect.appendChild(opt);
		});
	}

	bindModalEscAndBackdrop();

	window.P29CatalogUX = {
		fuzzyNormalize,
		slugKey,
		getCsrfToken,
		toast,
		confirmDialog,
		openModal,
		closeModal,
		postJson,
		postForm,
		attachFuzzyTableSearch,
		populateCascadeAreas,
		populateCascadeSubareas,
	};
})();
