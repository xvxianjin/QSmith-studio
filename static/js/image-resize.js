/* Per-image physical width, shared by import cards and the question editor. */
(() => {
    const PLACEMENT_LABELS = Object.freeze({
        above: '题干上方居中',
        below: '题干下方居中',
        inline: '保持正文原位'
    });

    function closePlacementMenu() {
        document.getElementById('qsmithImagePlacementMenu')?.remove();
    }

    function showPlacementMenu(event, image, layouts, commit) {
        event.preventDefault();
        event.stopPropagation();
        closePlacementMenu();
        const path = window.QSmithSafe.safeImageUrl(image.getAttribute('src'));
        const key = window.ImageLayoutTools.key(path);
        if (!key) return;
        const current = layouts[key]?.placement || 'inline';
        const popover = document.createElement('div');
        popover.id = 'qsmithImagePlacementMenu';
        popover.setAttribute('role', 'dialog');
        popover.setAttribute('aria-label', '调整题目配图位置');
        popover.className = 'fixed z-50 w-56 rounded-2xl border border-slate-200 bg-white/95 p-2 font-sans text-xs text-slate-700 shadow-xl backdrop-blur-md dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100';
        popover.innerHTML = `
            <div class="mb-2 flex items-center justify-between border-b border-slate-100 px-1 pb-1.5 font-bold dark:border-slate-700">
                <span><i class="fa-solid fa-arrows-up-down mr-1 text-brand-500"></i>题目配图位置</span>
                <button type="button" data-close aria-label="关闭配图位置菜单" class="text-slate-400 hover:text-slate-600"><i class="fa-solid fa-xmark"></i></button>
            </div>
            ${Object.entries(PLACEMENT_LABELS).map(([value, label]) => `
                <button type="button" data-placement="${value}" aria-pressed="${current === value ? 'true' : 'false'}"
                    class="mb-1 flex w-full items-center justify-between rounded-xl px-3 py-2 text-left transition-colors ${current === value ? 'bg-brand-50 font-bold text-brand-700' : 'hover:bg-brand-50 hover:text-brand-600'}">
                    <span><i class="fa-solid ${value === 'above' ? 'fa-arrow-up' : value === 'below' ? 'fa-arrow-down' : 'fa-rotate-left'} mr-2 text-[11px] text-brand-500"></i>${label}</span>
                    ${current === value ? '<i class="fa-solid fa-check text-[11px]"></i>' : ''}
                </button>
            `).join('')}
            <div class="px-2 pt-1 text-xs leading-relaxed text-slate-400">仅调整题目配图，选项中的图片保持原位</div>
        `;
        const bounds = event.currentTarget?.getBoundingClientRect?.() || image.getBoundingClientRect();
        popover.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - 232))}px`;
        popover.style.top = `${Math.max(8, Math.min(bounds.bottom + 6, window.innerHeight - 190))}px`;
        document.body.appendChild(popover);
        const close = () => {
            popover.remove();
            document.removeEventListener('click', outside);
            document.removeEventListener('keydown', onKey);
        };
        const outside = closeEvent => {
            if (!popover.contains(closeEvent.target)) close();
        };
        const onKey = keyEvent => {
            if (keyEvent.key === 'Escape') close();
        };
        popover.querySelector('[data-close]').addEventListener('click', close);
        popover.querySelectorAll('[data-placement]').forEach(button => {
            button.addEventListener('click', () => {
                const placement = button.dataset.placement;
                const next = {...(layouts[key] || {align: 'center', size: 'auto'})};
                if (placement === 'inline') delete next.placement;
                else {
                    next.placement = placement;
                    next.align = 'center';
                }
                close();
                commit(key, next, image);
            });
        });
        setTimeout(() => {
            if (!popover.isConnected) return;
            document.addEventListener('click', outside);
            document.addEventListener('keydown', onKey);
        }, 0);
    }

    function mount(container, layouts, commit, options = {}) {
        if (!container) return;
        const resizeEnabled = options.resize !== false;
        const placementEnabled = options.placement === true;
        container.querySelectorAll('img').forEach(image => {
            const path = window.QSmithSafe.safeImageUrl(image.getAttribute('src'));
            if (!path || image.closest('.mb-image-resizer')) return;
            const key = window.ImageLayoutTools.key(path);
            const placementSkipSelector = options.placementSkipSelector || options.skipSelector;
            const skipPlacement = Boolean(placementSkipSelector && image.closest(placementSkipSelector));
            const wrapper = document.createElement('span');
            wrapper.className = 'mb-image-resizer' + (resizeEnabled ? '' : ' mb-image-resizer-static');
            image.before(wrapper);
            wrapper.append(image);
            if (placementEnabled && !skipPlacement
                    && !image.closest('.choices-item, .choices-content, table, .mb-markdown-table-preview')
                    && !image.closest('[data-figure-align-qid]')) {
                const placementHandle = document.createElement('button');
                placementHandle.type = 'button';
                placementHandle.className = 'mb-image-layout-handle';
                placementHandle.setAttribute('aria-label', '调整题目配图位置');
                placementHandle.title = '题目配图：放到题干上方或下方';
                placementHandle.innerHTML = '<i class="fa-solid fa-arrows-up-down" aria-hidden="true"></i>';
                wrapper.append(placementHandle);
                placementHandle.addEventListener('click', event => {
                    showPlacementMenu(event, image, layouts, commit);
                });
            }
            if (!resizeEnabled) return;
            const handle = document.createElement('button');
            handle.type = 'button';
            handle.className = 'mb-image-resize-handle';
            handle.setAttribute('aria-label', '拖拽调整配图大小');
            handle.title = '拖拽缩放；方向键微调；双击恢复默认大小';
            wrapper.append(handle);
            const label = document.createElement('span');
            label.className = 'mb-image-resize-label';
            label.setAttribute('aria-live', 'polite');
            wrapper.append(label);
            let drag = null;
            const scale = () => {
                const value = typeof options.getScale === 'function' ? Number(options.getScale()) : 1;
                return Number.isFinite(value) && value > 0 ? value : 1;
            };
            const pxPerCm = () => window.ImageLayoutTools.pxPerCm * scale();
            const maxWidthCm = () => {
                // Detached paper figures sit in a shrink-wrapped flex row, so
                // measure the question box there. Inline and table images stay
                // bounded by their own layout container.
                const container = options.containerSelector
                    && image.matches('[data-figure-align-qid]')
                    ? wrapper.closest(options.containerSelector) : wrapper.parentElement;
                const width = container ? container.getBoundingClientRect().width : 0;
                return width > 0 ? Math.max(1, Math.min(18, width / pxPerCm())) : 18;
            };
            const apply = width => {
                image.classList.add('mb-image-custom-width');
                image.style.width = `${width}cm`;
                image.setAttribute('data-image-width-cm', String(width));
                label.textContent = `${width.toFixed(1)} cm`;
            };
            const bounded = pixels => Math.round(Math.max(1, Math.min(
                maxWidthCm(), pixels / pxPerCm()
            )) * 100) / 100;
            const save = (width, focusHandle = false) => {
                const next = {...(layouts[key] || {align: 'center', size: 'auto'})};
                if (width === null) delete next.width_cm;
                else next.width_cm = width;
                commit(key, next, image, {focusHandle});
            };
            if (layouts[key]?.width_cm) apply(layouts[key].width_cm);
            handle.addEventListener('click', event => {
                event.preventDefault();
                event.stopPropagation();
            });
            handle.addEventListener('dragstart', event => event.preventDefault());
            handle.addEventListener('pointerdown', event => {
                if (event.button !== 0) return;
                event.preventDefault();
                event.stopPropagation();
                const box = image.getBoundingClientRect();
                drag = {x: event.clientX, y: event.clientY, width: box.width,
                    ratio: box.width / Math.max(1, box.height),
                    style: image.getAttribute('style'), value: image.getAttribute('data-image-width-cm'),
                    custom: image.classList.contains('mb-image-custom-width')};
                wrapper.classList.add('is-resizing');
                handle.setPointerCapture(event.pointerId);
            });
            handle.addEventListener('pointermove', event => {
                if (!drag) return;
                const dx = event.clientX - drag.x;
                const dy = (event.clientY - drag.y) * drag.ratio;
                drag.moved = true;
                apply(bounded(drag.width + (Math.abs(dx) >= Math.abs(dy) ? dx : dy)));
            });
            const finish = (event, cancelled) => {
                if (!drag) return;
                const previous = drag;
                drag = null;
                wrapper.classList.remove('is-resizing');
                if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
                if (cancelled) {
                    if (previous.style === null) image.removeAttribute('style');
                    else image.setAttribute('style', previous.style);
                    if (previous.value === null) image.removeAttribute('data-image-width-cm');
                    else image.setAttribute('data-image-width-cm', previous.value);
                    image.classList.toggle('mb-image-custom-width', previous.custom);
                } else if (previous.moved) {
                    save(bounded(parseFloat(image.style.width) * pxPerCm() || previous.width));
                }
            };
            handle.addEventListener('pointerup', event => finish(event, false));
            handle.addEventListener('pointercancel', event => finish(event, true));
            handle.addEventListener('lostpointercapture', event => finish(event, true));
            handle.addEventListener('keydown', event => {
                if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
                event.preventDefault();
                event.stopPropagation();
                const delta = ['ArrowRight', 'ArrowDown'].includes(event.key) ? 0.25 : -0.25;
                const width = bounded(image.getBoundingClientRect().width + delta * pxPerCm());
                apply(width);
                save(width, true);
            });
            handle.addEventListener('dblclick', event => {
                event.preventDefault();
                event.stopPropagation();
                save(null);
            });
        });
    }
    window.QSmithImageResize = {mount, closePlacementMenu};
})();
