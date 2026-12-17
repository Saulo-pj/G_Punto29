(function () {
	const rules = [
		{ pattern: /\b(recarg\w*|actualiz\w*|sincroniz\w*|refresc\w*)\b/, icon: 'refresh' },
		{ pattern: /\b(imprim\w*|impresion|ticket)\b/, icon: 'printer' },
		{ pattern: /\b(descarg\w*|export\w*|excel|pdf)\b/, icon: 'download' },
		{ pattern: /\b(import\w*|sub\w*|adjunt\w*|anex\w*|cargar archivo|seleccionar archivo)\b/, icon: 'upload' },
		{ pattern: /\b(camar\w*|fot\w*|captur\w*)\b/, icon: 'camera' },
		{ pattern: /\b(copi\w*|duplic\w*)\b/, icon: 'copy' },
		{ pattern: /\b(guard\w*|grab\w*|registr\w*|salv\w*)\b/, icon: 'save' },
		{ pattern: /\b(confirm\w*|envi\w*|continu\w*|acept\w*|aplic\w*|marc\w*)\b/, icon: 'check' },
		{ pattern: /\b(edit\w*|modific\w*)\b/, icon: 'edit' },
		{ pattern: /\b(elimin\w*|borr\w*|anul\w*)\b/, icon: 'trash' },
		{ pattern: /\b(cre\w*|agreg\w*|anadir|nuev\w*)\b/, icon: 'plus' },
		{ pattern: /\b(cancel\w*|cerr\w*|ocult\w*)\b/, icon: 'close' },
		{ pattern: /\b(cambi\w*)\b/, icon: 'arrows' },
		{ pattern: /\b(busc\w*|consult\w*)\b/, icon: 'search' },
		{ pattern: /\b(filtr\w*)\b/, icon: 'filter' },
		{ pattern: /\b(hoy|fech\w*)\b/, icon: 'calendar' },
	];

	function normalize(value) {
		return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
	}

	function addActionIcon(control) {
		if (!control || control.matches('.mobile-menu-btn, .sidebar-backdrop, [data-no-action-icon]')) return;
		if (control.querySelector('svg, img, i[class*="fa-"]')) return;

		const label = normalize([
			control.getAttribute('aria-label'),
			control.getAttribute('title'),
			control.textContent,
		].filter(Boolean).join(' '));
		const match = rules.find(rule => rule.pattern.test(label));
		if (!match) return;

		const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
		icon.classList.add('ui-icon', 'p29-action-icon');
		icon.setAttribute('aria-hidden', 'true');
		const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
		use.setAttribute('href', '#p29-icon-' + match.icon);
		icon.appendChild(use);
		control.insertBefore(icon, control.firstChild);
		control.classList.add('p29-has-action-icon');
		if (!control.textContent.trim()) icon.classList.add('p29-action-icon-only');
	}

	function enhance(node) {
		if (node.nodeType !== Node.ELEMENT_NODE) return;
		const selector = 'button, a.btn, a.btn-outline, [role="button"]';
		if (node.matches(selector)) addActionIcon(node);
		node.querySelectorAll(selector).forEach(addActionIcon);
	}

	function init() {
		enhance(document.documentElement);
		const observer = new MutationObserver(records => {
			records.forEach(record => record.addedNodes.forEach(enhance));
		});
		observer.observe(document.body, { childList: true, subtree: true });
	}

	if (document.readyState === 'loading') {
		document.addEventListener('DOMContentLoaded', init, { once: true });
	} else {
		init();
	}
})();
