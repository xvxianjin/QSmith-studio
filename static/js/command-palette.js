/**
 * command-palette.js - Global Ctrl+K command and question jump palette.
 * Classic browser script (no build chain, no ESM, no regex lookbehind).
 */
(function () {
    'use strict';

    const QUESTION_SEARCH_LIMIT = 6;
    const SEARCH_DEBOUNCE_MS = 180;

    let isOpen = false;
    let previousFocus = null;
    let activeIndex = -1;
    let renderedEntries = [];
    let searchTimer = null;
    let searchController = null;
    let searchSequence = 0;

    function getModal() {
        return document.getElementById('commandPaletteModal');
    }

    function getInput() {
        return document.getElementById('commandPaletteInput');
    }

    function getResultsHost() {
        return document.getElementById('commandPaletteResults');
    }

    function escapeHtml(text) {
        if (window.QSmithSafe && typeof window.QSmithSafe.escapeText === 'function') {
            return window.QSmithSafe.escapeText(text);
        }
        return String(text || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function stripPreviewText(markdown) {
        const raw = String(markdown || '');
        return raw
            .replace(/```[\s\S]*?```/g, ' [图形] ')
            .replace(/!\[[^\]]*\]\([^)]*\)/g, ' [图片] ')
            .replace(/<[^>]+>/g, ' ')
            .replace(/\\[a-zA-Z]+\s*/g, ' ')
            .replace(/[\r\n\t]+/g, ' ')
            .replace(/\$+/g, '')
            .replace(/[{}]/g, '')
            .replace(/\s{2,}/g, ' ')
            .trim();
    }

    function typeShortLabel(type) {
        if (type === 'single_choice') return '单选';
        if (type === 'multi_choice') return '多选';
        if (type === 'fill_in_blank') return '填空';
        if (type === 'detailed_answer') return '解答';
        return '题目';
    }

    function normalizeQuestionQuery(rawQuery) {
        const trimmed = String(rawQuery || '').trim();
        const hashOrPlain = trimmed.match(/^#?(\d+)$/);
        if (hashOrPlain) return '#' + hashOrPlain[1];
        const qPrefix = trimmed.match(/^Q-(\d+)$/i);
        if (qPrefix) return '#' + qPrefix[1];
        return trimmed;
    }

    function getCommands() {
        const commands = [
            {
                id: 'cmd-new-question',
                group: '操作',
                label: '新建题目',
                keywords: 'new create add 新建 录题 录入',
                icon: 'fa-solid fa-plus',
                hint: 'N',
                run: () => {
                    window.selectWorkspace?.('bank', '题库管理');
                    window.openNewQuestionEditor?.();
                }
            },
            {
                id: 'cmd-bank',
                group: '导航',
                label: '题库管理',
                keywords: 'bank questions 题库 题目',
                icon: 'fa-solid fa-database',
                hint: '',
                run: () => window.selectWorkspace?.('bank', '题库管理')
            },
            {
                id: 'cmd-dashboard',
                group: '导航',
                label: '工作台',
                keywords: 'dashboard home 工作台 首页',
                icon: 'fa-solid fa-house',
                hint: '',
                run: () => window.selectWorkspace?.('dashboard', '工作台')
            },
            {
                id: 'cmd-import',
                group: '导航',
                label: '导入中心',
                keywords: 'import pdf word ocr 导入',
                icon: 'fa-solid fa-file-import',
                hint: '',
                run: () => window.selectWorkspace?.('import', '导入中心')
            },
            {
                id: 'cmd-paper',
                group: '导航',
                label: '智能组卷',
                keywords: 'paper exam 组卷 试卷',
                icon: 'fa-solid fa-file-lines',
                hint: '',
                run: () => window.selectWorkspace?.('paper', '智能组卷')
            },
            {
                id: 'cmd-records',
                group: '导航',
                label: '试卷记录',
                keywords: 'records history 试卷 记录',
                icon: 'fa-solid fa-clock-rotate-left',
                hint: '',
                run: () => window.openSavedPapersModal?.()
            },
            {
                id: 'cmd-batch',
                group: '操作',
                label: '切换题库批量管理',
                keywords: 'batch select delete 批量 选择 删除',
                icon: 'fa-solid fa-list-check',
                hint: '',
                run: () => {
                    window.selectWorkspace?.('bank', '题库管理');
                    window.toggleBankBatchMode?.();
                }
            },
            {
                id: 'cmd-stats',
                group: '操作',
                label: '数据统计',
                keywords: 'stats analytics 统计',
                icon: 'fa-solid fa-chart-pie',
                hint: '',
                run: () => window.openStatsModal?.()
            },
            {
                id: 'cmd-settings',
                group: '操作',
                label: '系统设置',
                keywords: 'settings config 设置 配置',
                icon: 'fa-solid fa-gear',
                hint: '',
                run: () => window.openSettingsModal?.()
            },
            {
                id: 'cmd-theme',
                group: '操作',
                label: '切换浅色 / 深色模式',
                keywords: 'dark light theme mode 深色 浅色 明暗 夜间',
                icon: 'fa-solid fa-circle-half-stroke',
                hint: '',
                run: () => window.toggleDarkMode?.()
            }
        ];

        if (window.__qaEnabled !== false) {
            commands.splice(6, 0, {
                id: 'cmd-qa',
                group: '导航',
                label: 'QA · 常见问题',
                keywords: 'qa help faq 问答 帮助',
                icon: 'fa-regular fa-circle-question',
                hint: '',
                run: () => window.selectWorkspace?.('qa', 'QA · 常见问题')
            });
        }
        return commands;
    }

    function filterCommands(query) {
        const needle = String(query || '').trim().toLowerCase();
        const list = getCommands();
        if (!needle) return list;
        return list.filter(cmd => {
            const hay = `${cmd.label} ${cmd.keywords}`.toLowerCase();
            return hay.includes(needle);
        });
    }

    function buildQuestionEntries(items) {
        return (Array.isArray(items) ? items : []).map(item => ({
            id: `q-${item.id}`,
            group: '题目',
            questionId: item.id,
            seqNum: item.seq_num,
            typeLabel: typeShortLabel(item.question_type),
            preview: stripPreviewText(item.content) || '[空白题干]',
            source: item.source ? String(item.source).trim() : '',
            run: () => {
                window.selectWorkspace?.('bank', '题库管理');
                if (typeof window.switchSidebarTab === 'function'
                    && document.getElementById('sidebarTab-drafts')?.classList.contains('active-green')) {
                    window.switchSidebarTab('bank');
                }
                if (typeof window.selectQuestionById === 'function') {
                    window.selectQuestionById(item.id);
                } else if (typeof window.selectQuestion === 'function') {
                    window.selectQuestion({ id: item.id });
                }
            }
        }));
    }

    function renderList(commands, questionEntries, statusMessage) {
        const host = getResultsHost();
        if (!host) return;

        renderedEntries = [];
        const fragments = [];

        if (questionEntries.length > 0) {
            fragments.push('<div class="cmdk-group-label">题目</div>');
            questionEntries.forEach(entry => {
                const index = renderedEntries.length;
                renderedEntries.push(entry);
                const numLabel = entry.seqNum != null ? `#${escapeHtml(entry.seqNum)}` : `ID ${escapeHtml(entry.questionId)}`;
                const sourceHtml = entry.source
                    ? `<span class="cmdk-item-meta">${escapeHtml(entry.source)}</span>`
                    : '';
                fragments.push(
                    `<button type="button" class="cmdk-item" role="option" data-cmdk-index="${index}" aria-selected="false">` +
                    `<span class="cmdk-item-id">${numLabel}</span>` +
                    `<span class="ui-tag ui-tag-muted cmdk-item-type">${escapeHtml(entry.typeLabel)}</span>` +
                    `<span class="cmdk-item-title">${escapeHtml(entry.preview)}</span>` +
                    sourceHtml +
                    `</button>`
                );
            });
        } else if (statusMessage) {
            fragments.push(`<div class="cmdk-status">${escapeHtml(statusMessage)}</div>`);
        }

        const groups = {};
        commands.forEach(cmd => {
            if (!groups[cmd.group]) groups[cmd.group] = [];
            groups[cmd.group].push(cmd);
        });

        ['操作', '导航'].forEach(groupName => {
            const list = groups[groupName];
            if (!list || list.length === 0) return;
            fragments.push(`<div class="cmdk-group-label">${escapeHtml(groupName)}</div>`);
            list.forEach(cmd => {
                const index = renderedEntries.length;
                renderedEntries.push(cmd);
                const hintHtml = cmd.hint ? `<kbd class="ui-kbd">${escapeHtml(cmd.hint)}</kbd>` : '';
                fragments.push(
                    `<button type="button" class="cmdk-item" role="option" data-cmdk-index="${index}" aria-selected="false">` +
                    `<i class="${escapeHtml(cmd.icon)} cmdk-item-icon" aria-hidden="true"></i>` +
                    `<span class="cmdk-item-title">${escapeHtml(cmd.label)}</span>` +
                    hintHtml +
                    `</button>`
                );
            });
        });

        if (renderedEntries.length === 0 && !statusMessage) {
            fragments.push('<div class="cmdk-status">没有匹配的命令或题目</div>');
        }

        host.innerHTML = fragments.join('');
        setActiveIndex(renderedEntries.length > 0 ? 0 : -1);
    }

    function setActiveIndex(nextIndex) {
        const host = getResultsHost();
        if (!host) return;
        const buttons = host.querySelectorAll('.cmdk-item');
        if (buttons.length === 0) {
            activeIndex = -1;
            return;
        }
        const bounded = ((nextIndex % buttons.length) + buttons.length) % buttons.length;
        activeIndex = bounded;
        buttons.forEach((btn, idx) => {
            const selected = idx === bounded;
            btn.classList.toggle('is-active', selected);
            btn.setAttribute('aria-selected', selected ? 'true' : 'false');
            if (selected) btn.scrollIntoView({ block: 'nearest' });
        });
    }

    function executeEntry(index) {
        const entry = renderedEntries[index];
        if (!entry || typeof entry.run !== 'function') return;
        closeCommandPalette(false);
        entry.run();
    }

    function scheduleQuestionSearch(rawQuery) {
        if (searchTimer !== null) {
            clearTimeout(searchTimer);
            searchTimer = null;
        }
        if (searchController) {
            searchController.abort();
            searchController = null;
        }

        const trimmed = String(rawQuery || '').trim();
        const commands = filterCommands(trimmed);
        if (!trimmed) {
            ++searchSequence;
            renderList(commands, [], '');
            return;
        }

        const sequence = ++searchSequence;
        renderList(commands, [], '正在搜索题目…');

        searchTimer = setTimeout(async () => {
            searchTimer = null;
            const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
            searchController = controller;
            const params = new URLSearchParams();
            params.set('page', '1');
            params.set('page_size', String(QUESTION_SEARCH_LIMIT));
            params.set('q', normalizeQuestionQuery(trimmed));
            if (window.QSmithCourse && typeof window.QSmithCourse.appendTo === 'function') {
                window.QSmithCourse.appendTo(params);
            }

            try {
                const fetchOpts = controller ? { signal: controller.signal } : undefined;
                const response = await fetch(`/api/questions?${params.toString()}`, fetchOpts);
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const payload = await response.json();
                if (!isOpen || sequence !== searchSequence) return;
                const items = Array.isArray(payload && payload.items) ? payload.items : [];
                const questionEntries = buildQuestionEntries(items);
                const latestCommands = filterCommands(getInput()?.value || '');
                const status = questionEntries.length === 0 ? '未找到匹配题目' : '';
                renderList(latestCommands, questionEntries, status);
            } catch (error) {
                if (error && error.name === 'AbortError') return;
                if (!isOpen || sequence !== searchSequence) return;
                const latestCommands = filterCommands(getInput()?.value || '');
                renderList(latestCommands, [], '搜索题目失败，请重试');
            } finally {
                if (searchController === controller) {
                    searchController = null;
                }
            }
        }, SEARCH_DEBOUNCE_MS);
    }

    function openCommandPalette() {
        const modal = getModal();
        const input = getInput();
        if (!modal || !input || isOpen) return;

        // Avoid overlapping while the full-screen question editor modal is open.
        const editorModal = document.getElementById('editorSection');
        if (editorModal && !editorModal.classList.contains('hidden')) return;

        previousFocus = document.activeElement;
        isOpen = true;
        modal.hidden = false;
        modal.setAttribute('aria-hidden', 'false');
        input.value = '';
        renderList(getCommands(), [], '');
        requestAnimationFrame(() => {
            input.focus({ preventScroll: true });
        });
    }

    function closeCommandPalette(restoreFocus = true) {
        const modal = getModal();
        if (!modal || !isOpen) return;
        isOpen = false;
        if (searchTimer !== null) {
            clearTimeout(searchTimer);
            searchTimer = null;
        }
        if (searchController) {
            searchController.abort();
            searchController = null;
        }
        ++searchSequence;
        modal.hidden = true;
        modal.setAttribute('aria-hidden', 'true');
        if (restoreFocus && previousFocus && previousFocus.isConnected && typeof previousFocus.focus === 'function') {
            previousFocus.focus({ preventScroll: true });
        }
        previousFocus = null;
    }

    function toggleCommandPalette() {
        if (isOpen) closeCommandPalette(true);
        else openCommandPalette();
    }

    document.addEventListener('DOMContentLoaded', () => {
        const modal = getModal();
        const input = getInput();
        const results = getResultsHost();
        if (!modal || !input || !results) return;

        modal.addEventListener('click', (event) => {
            if (event.target === modal) {
                closeCommandPalette(true);
            }
        });

        input.addEventListener('input', () => {
            scheduleQuestionSearch(input.value);
        });

        results.addEventListener('click', (event) => {
            const btn = event.target instanceof Element ? event.target.closest('.cmdk-item') : null;
            if (!btn) return;
            const index = Number(btn.dataset.cmdkIndex);
            if (Number.isInteger(index) && index >= 0) {
                executeEntry(index);
            }
        });

        results.addEventListener('mousemove', (event) => {
            const btn = event.target instanceof Element ? event.target.closest('.cmdk-item') : null;
            if (!btn) return;
            const index = Number(btn.dataset.cmdkIndex);
            if (Number.isInteger(index) && index >= 0 && index !== activeIndex) {
                setActiveIndex(index);
            }
        });
    }, { once: true });

    document.addEventListener('keydown', (event) => {
        if (event.isComposing) return;

        if ((event.ctrlKey || event.metaKey) && !event.altKey && String(event.key).toLowerCase() === 'k') {
            event.preventDefault();
            toggleCommandPalette();
            return;
        }

        if (!isOpen) return;

        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            closeCommandPalette(true);
            return;
        }

        if (event.key === 'ArrowDown') {
            event.preventDefault();
            setActiveIndex(activeIndex + 1);
            return;
        }

        if (event.key === 'ArrowUp') {
            event.preventDefault();
            setActiveIndex(activeIndex - 1);
            return;
        }

        if (event.key === 'Enter') {
            if (activeIndex >= 0 && renderedEntries[activeIndex]) {
                event.preventDefault();
                executeEntry(activeIndex);
            }
            return;
        }

        if (event.key === 'Tab') {
            const modal = getModal();
            const focusable = Array.from(modal.querySelectorAll('input, button:not([disabled])'))
                .filter(el => el.getClientRects().length > 0);
            if (focusable.length === 0) {
                event.preventDefault();
                return;
            }
            const first = focusable[0];
            const last = focusable[focusable.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        }
    });

    window.openCommandPalette = openCommandPalette;
    window.closeCommandPalette = closeCommandPalette;
    window.toggleCommandPalette = toggleCommandPalette;
})();
