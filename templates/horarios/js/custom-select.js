/* Punto 29 CustomSelect: reemplaza todos los <select> nativos dentro de
 * Gestión de Personal y Horarios (vistas y modales) manteniendo el <select>
 * nativo sincronizado para no romper filtros, formularios ni cascadas. */
(function () {
    const SCOPE_SELECTOR = [
        '#mermasPage select',
        '#incidenciasPage select',
        '.agenda-integrated select',
        '#managementFormModal select',
        '.horarios-dialog select',
        '.p29-rc-dialog select',
        '.p29-sd-dialog select',
        '#workerProfileModal select',
        '#permanentChangeModal select',
        '.modal-overlay select',
    ].join(', ');

    const instances = new WeakMap();
    const nativeValueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
    const nativeIndexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
    let openInstance = null;
    let instanceCounter = 0;

    const CHEVRON_SVG =
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';

    function isEligible(select) {
        if (!select || select.tagName !== 'SELECT') return false;
        if (select.multiple) return false;
        if (Number(select.getAttribute('size') || 0) > 1) return false;
        if (select.dataset.nativeSelect === 'true') return false;
        return select.matches(SCOPE_SELECTOR);
    }

    function getPortalHost(select) {
        const dialog = select.closest('dialog');
        return dialog || document.body;
    }

    function positionPanel(inst) {
        if (!inst.isOpen) return;
        const rect = inst.trigger.getBoundingClientRect();
        const panel = inst.panel;
        const host = getPortalHost(inst.select);
        if (panel.parentNode !== host) host.appendChild(panel);

        const viewportW = window.innerWidth || document.documentElement.clientWidth || 1024;
        const viewportH = window.innerHeight || document.documentElement.clientHeight || 768;
        const minWidth = Math.max(rect.width, 140);
        const maxWidth = Math.min(Math.max(minWidth, 320), viewportW - 16);

        panel.style.minWidth = `${Math.round(minWidth)}px`;
        panel.style.maxWidth = `${Math.round(maxWidth)}px`;
        panel.style.width = `${Math.round(Math.min(rect.width, maxWidth))}px`;

        const spaceBelow = viewportH - rect.bottom - 10;
        const spaceAbove = rect.top - 10;
        const maxPanelH = 260;
        const contentH = Math.min(panel.scrollHeight || 160, maxPanelH);
        const openAbove = spaceBelow < Math.min(contentH, 160) && spaceAbove > spaceBelow;

        const appliedMaxH = Math.max(96, Math.min(maxPanelH, openAbove ? spaceAbove : spaceBelow));
        panel.style.maxHeight = `${Math.round(appliedMaxH)}px`;
        panel.classList.toggle('is-above', openAbove);

        const left = Math.max(8, Math.min(rect.left, viewportW - Math.max(panel.offsetWidth, minWidth) - 8));
        panel.style.left = `${Math.round(left)}px`;

        if (openAbove) {
            const top = Math.max(8, rect.top - Math.min(panel.scrollHeight, appliedMaxH) - 6);
            panel.style.top = `${Math.round(top)}px`;
        } else {
            panel.style.top = `${Math.round(rect.bottom + 6)}px`;
        }
    }

    function syncLabelAndState(inst) {
        const select = inst.select;
        const selectedOption = select.options[select.selectedIndex] || null;
        const text = selectedOption ? selectedOption.textContent : '';
        const isPlaceholder = !selectedOption || selectedOption.value === '';

        inst.valueEl.textContent = text || 'Seleccionar';
        inst.valueEl.classList.toggle('is-placeholder', isPlaceholder);
        inst.trigger.disabled = Boolean(select.disabled);
        inst.wrapper.classList.toggle('is-disabled', Boolean(select.disabled));

        // Sincronizar ocultamiento directo si algún script usa select.hidden
        inst.wrapper.hidden = Boolean(select.hidden);

        const labelText = select.getAttribute('aria-label');
        if (labelText) inst.trigger.setAttribute('aria-label', labelText);
        if (select.title) inst.trigger.title = select.title;

        // Actualizar marca de seleccionado en el panel si está abierto
        if (inst.isOpen) {
            const currentVal = nativeValueDesc ? nativeValueDesc.get.call(select) : select.value;
            inst.panel.querySelectorAll('.p29-cs-option').forEach(optEl => {
                const isSel = optEl.dataset.value === String(currentVal);
                optEl.classList.toggle('is-selected', isSel);
                optEl.setAttribute('aria-selected', String(isSel));
            });
        }
    }

    function buildOptions(inst) {
        const select = inst.select;
        const panel = inst.panel;
        const options = Array.from(select.options);
        const currentVal = nativeValueDesc ? nativeValueDesc.get.call(select) : select.value;
        panel.innerHTML = '';

        if (!options.length) {
            const empty = document.createElement('li');
            empty.className = 'p29-cs-empty';
            empty.textContent = 'Sin opciones disponibles';
            panel.appendChild(empty);
            return;
        }

        let renderedCount = 0;
        options.forEach((opt, index) => {
            if (opt.hidden || (opt.value === '' && opt.disabled)) return;
            renderedCount++;
            const item = document.createElement('li');
            item.className = 'p29-cs-option';
            item.setAttribute('role', 'option');
            item.dataset.index = String(index);
            item.dataset.value = opt.value;

            const isSelected = opt.selected || (index === select.selectedIndex && opt.value === String(currentVal));
            if (isSelected) item.classList.add('is-selected');
            if (opt.disabled) item.classList.add('is-disabled');
            item.setAttribute('aria-selected', String(Boolean(isSelected)));
            if (opt.disabled) item.setAttribute('aria-disabled', 'true');

            const label = document.createElement('span');
            label.className = 'p29-cs-option-label';
            label.textContent = opt.textContent;

            const check = document.createElement('span');
            check.className = 'p29-cs-option-check';
            check.setAttribute('aria-hidden', 'true');
            check.textContent = '✓';

            item.append(label, check);

            item.addEventListener('pointerenter', () => {
                if (opt.disabled) return;
                setActiveOption(inst, item);
            });
            item.addEventListener('mousedown', event => {
                // Evita blur prematuro del trigger antes de registrar la selección
                event.preventDefault();
            });
            item.addEventListener('click', event => {
                event.preventDefault();
                event.stopPropagation();
                if (opt.disabled) return;
                selectOptionByIndex(inst, index);
            });

            panel.appendChild(item);
        });

        if (!renderedCount) {
            const empty = document.createElement('li');
            empty.className = 'p29-cs-empty';
            empty.textContent = 'Sin opciones disponibles';
            panel.appendChild(empty);
        }
    }

    function setActiveOption(inst, optEl) {
        inst.panel.querySelectorAll('.p29-cs-option.is-active').forEach(el => el.classList.remove('is-active'));
        if (optEl) {
            optEl.classList.add('is-active');
            if (typeof optEl.scrollIntoView === 'function') {
                optEl.scrollIntoView({ block: 'nearest' });
            }
        }
    }

    function selectOptionByIndex(inst, index) {
        const select = inst.select;
        const opt = select.options[index];
        if (!opt || opt.disabled) return;
        const previousValue = nativeValueDesc ? nativeValueDesc.get.call(select) : select.value;
        if (nativeIndexDesc) nativeIndexDesc.set.call(select, index);
        else select.selectedIndex = index;
        if (nativeValueDesc) nativeValueDesc.set.call(select, opt.value);
        else select.value = opt.value;

        syncLabelAndState(inst);
        closePanel(inst, true);

        if (opt.value !== previousValue) {
            select.dispatchEvent(new Event('input', { bubbles: true }));
            select.dispatchEvent(new Event('change', { bubbles: true }));
        }
    }

    function openPanel(inst) {
        if (inst.select.disabled) return;
        if (openInstance && openInstance !== inst) closePanel(openInstance, false);
        buildOptions(inst);
        inst.panel.hidden = false;
        inst.isOpen = true;
        inst.wrapper.classList.add('is-open');
        inst.trigger.setAttribute('aria-expanded', 'true');
        openInstance = inst;
        positionPanel(inst);

        const activeEl =
            inst.panel.querySelector('.p29-cs-option.is-selected:not(.is-disabled)') ||
            inst.panel.querySelector('.p29-cs-option:not(.is-disabled)');
        setActiveOption(inst, activeEl);
    }

    function closePanel(inst, restoreFocus = false) {
        if (!inst || !inst.isOpen) return;
        inst.isOpen = false;
        inst.panel.hidden = true;
        inst.wrapper.classList.remove('is-open');
        inst.trigger.setAttribute('aria-expanded', 'false');
        if (openInstance === inst) openInstance = null;
        if (restoreFocus && !inst.select.disabled) {
            inst.trigger.focus({ preventScroll: true });
        }
    }

    function enhanceSelect(select) {
        if (!isEligible(select)) return null;
        const existing = instances.get(select);
        if (existing) {
            syncLabelAndState(existing);
            return existing;
        }

        const panelId = `p29-cs-panel-${++instanceCounter}`;
        const wrapper = document.createElement('span');
        wrapper.className = 'p29-cs';

        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'p29-cs-trigger';
        trigger.setAttribute('role', 'combobox');
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');
        trigger.setAttribute('aria-controls', panelId);

        const valueEl = document.createElement('span');
        valueEl.className = 'p29-cs-value';

        const arrow = document.createElement('span');
        arrow.className = 'p29-cs-arrow';
        arrow.innerHTML = CHEVRON_SVG;

        trigger.append(valueEl, arrow);

        const panel = document.createElement('ul');
        panel.id = panelId;
        panel.className = 'p29-cs-panel';
        panel.setAttribute('role', 'listbox');
        panel.hidden = true;

        select.classList.add('p29-cs-native');
        select.setAttribute('tabindex', '-1');
        select.setAttribute('aria-hidden', 'true');
        select.parentNode.insertBefore(wrapper, select);
        wrapper.append(select, trigger);

        const inst = { select, wrapper, trigger, valueEl, panel, isOpen: false, observer: null, typeBuffer: '', typeTimer: null };
        instances.set(select, inst);

        // Sincronizar asignaciones programáticas (select.value = ..., select.selectedIndex = ...)
        if (nativeValueDesc && nativeValueDesc.configurable) {
            Object.defineProperty(select, 'value', {
                configurable: true,
                enumerable: true,
                get() {
                    return nativeValueDesc.get.call(select);
                },
                set(val) {
                    nativeValueDesc.set.call(select, val);
                    syncLabelAndState(inst);
                },
            });
        }
        if (nativeIndexDesc && nativeIndexDesc.configurable) {
            Object.defineProperty(select, 'selectedIndex', {
                configurable: true,
                enumerable: true,
                get() {
                    return nativeIndexDesc.get.call(select);
                },
                set(val) {
                    nativeIndexDesc.set.call(select, val);
                    syncLabelAndState(inst);
                },
            });
        }

        // Redirigir foco/clic al botón custom para que nunca se abra el menú nativo
        select.addEventListener('focus', () => {
            if (!select.disabled) trigger.focus({ preventScroll: true });
        });
        select.addEventListener('mousedown', event => event.preventDefault());
        select.addEventListener('change', () => syncLabelAndState(inst));
        select.addEventListener('invalid', () => {
            trigger.focus();
            openPanel(inst);
        });

        trigger.addEventListener('click', event => {
            event.preventDefault();
            event.stopPropagation();
            if (inst.isOpen) closePanel(inst, false);
            else openPanel(inst);
        });

        trigger.addEventListener('keydown', event => {
            const key = event.key;
            if (key === 'Escape') {
                if (inst.isOpen) {
                    event.preventDefault();
                    event.stopPropagation();
                    closePanel(inst, true);
                }
                return;
            }
            if (key === 'ArrowDown' || key === 'ArrowUp') {
                event.preventDefault();
                if (!inst.isOpen) {
                    openPanel(inst);
                    return;
                }
                const items = Array.from(inst.panel.querySelectorAll('.p29-cs-option:not(.is-disabled)'));
                if (!items.length) return;
                const current = items.findIndex(el => el.classList.contains('is-active'));
                const next = key === 'ArrowDown'
                    ? (current < items.length - 1 ? current + 1 : 0)
                    : (current > 0 ? current - 1 : items.length - 1);
                setActiveOption(inst, items[next]);
                return;
            }
            if (key === 'Home' && inst.isOpen) {
                event.preventDefault();
                setActiveOption(inst, inst.panel.querySelector('.p29-cs-option:not(.is-disabled)'));
                return;
            }
            if (key === 'End' && inst.isOpen) {
                event.preventDefault();
                const items = inst.panel.querySelectorAll('.p29-cs-option:not(.is-disabled)');
                setActiveOption(inst, items[items.length - 1]);
                return;
            }
            if (key === 'Enter' || key === ' ') {
                event.preventDefault();
                if (!inst.isOpen) {
                    openPanel(inst);
                } else {
                    const active = inst.panel.querySelector('.p29-cs-option.is-active:not(.is-disabled)');
                    if (active) selectOptionByIndex(inst, Number(active.dataset.index));
                }
                return;
            }
            if (key === 'Tab' && inst.isOpen) {
                closePanel(inst, false);
                return;
            }
            if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
                inst.typeBuffer += key.toLowerCase();
                clearTimeout(inst.typeTimer);
                inst.typeTimer = setTimeout(() => { inst.typeBuffer = ''; }, 550);
                if (!inst.isOpen) openPanel(inst);
                const match = Array.from(inst.panel.querySelectorAll('.p29-cs-option:not(.is-disabled)'))
                    .find(el => el.textContent.trim().toLowerCase().startsWith(inst.typeBuffer));
                if (match) setActiveOption(inst, match);
            }
        });

        // Observar cambios en opciones (cascadas innerHTML/replaceChildren) y atributos (disabled/hidden)
        const observer = new MutationObserver(() => {
            syncLabelAndState(inst);
            if (inst.isOpen) {
                buildOptions(inst);
                positionPanel(inst);
            }
        });
        observer.observe(select, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ['disabled', 'hidden', 'selected', 'aria-label', 'title'],
        });
        inst.observer = observer;

        if (select.form) {
            select.form.addEventListener('reset', () => setTimeout(() => syncLabelAndState(inst), 0));
        }

        syncLabelAndState(inst);
        return inst;
    }

    function initAll(root = document) {
        if (!root || typeof root.querySelectorAll !== 'function') return;
        if (root.tagName === 'SELECT') enhanceSelect(root);
        root.querySelectorAll(SCOPE_SELECTOR).forEach(enhanceSelect);
    }

    function refreshAll() {
        document.querySelectorAll(SCOPE_SELECTOR).forEach(select => {
            const inst = instances.get(select);
            if (inst) {
                syncLabelAndState(inst);
                if (inst.isOpen) {
                    buildOptions(inst);
                    positionPanel(inst);
                }
            } else {
                enhanceSelect(select);
            }
        });
    }

    // Cerrar al hacer clic fuera o al hacer scroll/resize fuera del panel
    document.addEventListener('mousedown', event => {
        if (!openInstance) return;
        if (openInstance.wrapper.contains(event.target) || openInstance.panel.contains(event.target)) return;
        closePanel(openInstance, false);
    }, true);

    window.addEventListener('resize', () => {
        if (openInstance) positionPanel(openInstance);
    });

    document.addEventListener('scroll', event => {
        if (!openInstance) return;
        if (openInstance.panel.contains(event.target)) return;
        positionPanel(openInstance);
    }, true);

    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && openInstance) {
            event.preventDefault();
            event.stopPropagation();
            closePanel(openInstance, true);
        }
    }, true);

    let domObserverStarted = false;
    function startObserver() {
        if (domObserverStarted || !document.body) return;
        domObserverStarted = true;
        const domObserver = new MutationObserver(mutations => {
            let needsScan = false;
            for (const m of mutations) {
                for (const node of m.addedNodes) {
                    if (node.nodeType !== 1) continue;
                    if (node.classList?.contains('p29-cs-panel') || node.classList?.contains('p29-cs')) continue;
                    if (node.tagName === 'SELECT' || node.querySelector?.('select')) {
                        needsScan = true;
                        break;
                    }
                }
                if (needsScan) break;
            }
            if (needsScan) initAll(document);
        });
        domObserver.observe(document.body, { childList: true, subtree: true });
    }

    function boot() {
        initAll(document);
        startObserver();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }

    window.Punto29CustomSelect = {
        init: initAll,
        refresh: refreshAll,
        enhance: enhanceSelect,
        closeAll: () => { if (openInstance) closePanel(openInstance, false); },
    };
})();
