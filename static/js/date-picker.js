(() => {
	'use strict';

	const input = document.getElementById('app-date-input');
	const trigger = document.getElementById('app-date-trigger');
	const popover = document.getElementById('app-date-calendar');
	const monthLabel = document.getElementById('app-date-month');
	const daysContainer = document.getElementById('app-date-days');
	const selectionLabel = document.getElementById('app-date-selection');
	const todayButton = document.getElementById('app-date-today');

	if (!input || !trigger || !popover || !monthLabel || !daysContainer || !selectionLabel || !todayButton) {
		return;
	}

	const form = input.form;
	const monthFormatter = new Intl.DateTimeFormat('es-PE', { month: 'long', year: 'numeric' });
	const dateFormatter = new Intl.DateTimeFormat('es-PE', { day: '2-digit', month: '2-digit', year: 'numeric' });
	const accessibleDateFormatter = new Intl.DateTimeFormat('es-PE', { dateStyle: 'full' });
	function limaToday() {
		const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Lima', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
		const values = Object.fromEntries(parts.map(part => [part.type, part.value]));
		return parseDate(`${values.year}-${values.month}-${values.day}`);
	}
	let today = limaToday();
	let limit = input.max;
	function refreshToday() {
		today = limaToday();
		if (limit) {
			limit = dateValue(new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1));
			input.max = limit;
		}
	}
	refreshToday();
	const unavailable = value => Boolean(limit && value > limit);
	let selectedDate = parseDate(input.value) || new Date(today.getFullYear(), today.getMonth(), today.getDate());
	let viewDate = new Date(selectedDate.getFullYear(), selectedDate.getMonth(), 1);

	function parseDate(value) {
		const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
		return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
	}

	function dateValue(date) {
		const year = date.getFullYear();
		const month = String(date.getMonth() + 1).padStart(2, '0');
		const day = String(date.getDate()).padStart(2, '0');
		return `${year}-${month}-${day}`;
	}

	function sameDay(first, second) {
		return first.getFullYear() === second.getFullYear()
			&& first.getMonth() === second.getMonth()
			&& first.getDate() === second.getDate();
	}

	function updateTrigger() {
		document.getElementById('app-date-label').textContent = dateFormatter.format(selectedDate);
		selectionLabel.textContent = `Seleccionada: ${dateFormatter.format(selectedDate)}`;
	}

	function renderCalendar(focusDate) {
		monthLabel.textContent = monthFormatter.format(viewDate);
		const fragment = document.createDocumentFragment();
		const monthStart = new Date(viewDate.getFullYear(), viewDate.getMonth(), 1);
		const mondayOffset = (monthStart.getDay() + 6) % 7;
		const daysInMonth = new Date(viewDate.getFullYear(), viewDate.getMonth() + 1, 0).getDate();
		const rowCount = Math.ceil((mondayOffset + daysInMonth) / 7);
		const firstDate = new Date(viewDate.getFullYear(), viewDate.getMonth(), 1 - mondayOffset);
		let focusTarget = focusDate || selectedDate;
		if (focusTarget.getMonth() !== viewDate.getMonth() || focusTarget.getFullYear() !== viewDate.getFullYear()) {
			focusTarget = monthStart;
		}

		for (let index = 0; index < rowCount * 7; index += 1) {
			const date = new Date(firstDate.getFullYear(), firstDate.getMonth(), firstDate.getDate() + index);
			const button = document.createElement('button');
			button.type = 'button';
			button.textContent = String(date.getDate());
			button.dataset.date = dateValue(date);
			button.disabled = unavailable(button.dataset.date);
			button.setAttribute('aria-label', accessibleDateFormatter.format(date));
			button.setAttribute('aria-pressed', String(sameDay(date, selectedDate)));
			if (date.getMonth() !== viewDate.getMonth()) {
				button.classList.add('is-outside-month');
			}
			if (sameDay(date, today)) {
				button.setAttribute('aria-current', 'date');
			}
			button.addEventListener('click', () => selectDate(date));
			fragment.appendChild(button);
		}

		daysContainer.replaceChildren(fragment);
		if (popover.hidden === false && focusDate) {
			const target = daysContainer.querySelector(`[data-date="${dateValue(focusTarget)}"]`);
			if (target) target.focus();
		}
	}

	function openCalendar() {
		refreshToday();
		viewDate = new Date(selectedDate.getFullYear(), selectedDate.getMonth(), 1);
		popover.hidden = false;
		trigger.setAttribute('aria-expanded', 'true');
		renderCalendar(selectedDate);
		const selected = daysContainer.querySelector(`[data-date="${dateValue(selectedDate)}"]`);
		if (selected) selected.focus();
	}

	function closeCalendar(returnFocus) {
		popover.hidden = true;
		trigger.setAttribute('aria-expanded', 'false');
		if (returnFocus) trigger.focus();
	}

	function selectDate(date) {
		if (unavailable(dateValue(date))) return;
		selectedDate = new Date(date.getFullYear(), date.getMonth(), date.getDate());
		input.value = dateValue(selectedDate);
		updateTrigger();
		closeCalendar(false);
		if (form.requestSubmit) {
			form.requestSubmit();
		} else {
			form.submit();
		}
	}

	trigger.addEventListener('click', () => {
		if (popover.hidden) openCalendar();
		else closeCalendar(false);
	});

	popover.querySelectorAll('[data-calendar-step]').forEach(button => {
		button.addEventListener('click', () => {
			const step = Number(button.dataset.calendarStep);
			viewDate = new Date(viewDate.getFullYear(), viewDate.getMonth() + step, 1);
			renderCalendar(new Date(viewDate.getFullYear(), viewDate.getMonth(), 1));
		});
	});

	todayButton.addEventListener('click', () => { refreshToday(); selectDate(today); });

	daysContainer.addEventListener('keydown', event => {
		const currentButton = event.target.closest('button[data-date]');
		if (!currentButton) return;
		const offsets = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
		const offset = offsets[event.key];
		if (!offset) return;
		event.preventDefault();
		const currentDate = parseDate(currentButton.dataset.date);
		const nextDate = new Date(currentDate.getFullYear(), currentDate.getMonth(), currentDate.getDate() + offset);
		viewDate = new Date(nextDate.getFullYear(), nextDate.getMonth(), 1);
		renderCalendar(nextDate);
	});

	popover.addEventListener('keydown', event => {
		if (event.key === 'Escape') {
			event.preventDefault();
			closeCalendar(true);
		}
	});

	document.addEventListener('pointerdown', event => {
		if (!popover.hidden && !event.target.closest('.date-box-form')) {
			closeCalendar(false);
		}
	});

	updateTrigger();
	input.hidden = true;
	trigger.hidden = false;
})();
