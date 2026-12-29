// Shared vocabulary and per-card controls for import, editing and retrieval.
window.ClassificationReview = (() => {
    const tiers = ['保底基础', '常规通法', '综合变式', '压轴拔高'];
    const goals = {concept: '概念认知', basic: '基本功应用', combined: '综合强化'};
    const goalHints = {
        concept: '理解概念、规律与适用条件',
        basic: '公式、常见方法与基本技能的典型应用',
        combined: '组合多项基本功的中上难度常规强化'
    };
    const styles = {standard: '常规', variation: '变式', unconventional: '非常规'};
    const styleHints = {
        standard: '标准常规解法',
        variation: '常规方法上的结构变式或情境迁移',
        unconventional: '偏难怪或依赖特殊巧招的非常规路径'
    };
    const axes = {reasoning_depth: '推理深度', calc_load: '运算负荷', synthesis_span: '综合跨度', condition_opacity: '条件隐蔽度'};
    const facets = {core: '核心考点', condition: '关键条件', method: '解题方法', pitfall: '易错点'};
    const states = {failed: '分类失败', pending: '待复核', missing: '分类不全', ready: '已分类', confirmed: '已确认'};
    const PANEL_WIDTH_KEY = 'qsmith_v4_cr_panel_width';
    const FOCUS_MODE_KEY = 'qsmith_v4_cr_focus_mode';
    const MIN_PANEL_WIDTH = 260;
    const MAX_PANEL_WIDTH = 620;
    const MIN_PREVIEW_WIDTH = 320;

    function node(tag, text, className) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (className) el.className = className;
        return el;
    }

    function button(text, action, className) {
        const el = node('button', text, className);
        el.type = 'button';
        el.onclick = action;
        return el;
    }

    function readStoredWidth() {
        try {
            if (typeof localStorage === 'undefined' || typeof localStorage.getItem !== 'function') return null;
            const parsed = Number(localStorage.getItem(PANEL_WIDTH_KEY));
            return Number.isFinite(parsed) && parsed >= MIN_PANEL_WIDTH && parsed <= MAX_PANEL_WIDTH ? parsed : null;
        } catch {
            return null;
        }
    }

    function writeStoredWidth(width) {
        try {
            if (typeof localStorage === 'undefined') return;
            if (width == null) {
                if (typeof localStorage.removeItem === 'function') localStorage.removeItem(PANEL_WIDTH_KEY);
            } else if (typeof localStorage.setItem === 'function') {
                localStorage.setItem(PANEL_WIDTH_KEY, String(Math.round(width)));
            }
        } catch {
            // Storage may be unavailable in restricted contexts or unit tests.
        }
    }

    function readStoredFocusMode() {
        try {
            if (typeof localStorage === 'undefined' || typeof localStorage.getItem !== 'function') return false;
            return localStorage.getItem(FOCUS_MODE_KEY) === '1';
        } catch {
            return false;
        }
    }

    function writeStoredFocusMode(enabled) {
        try {
            if (typeof localStorage === 'undefined' || typeof localStorage.setItem !== 'function') return;
            localStorage.setItem(FOCUS_MODE_KEY, enabled ? '1' : '0');
        } catch {
            // Storage may be unavailable in restricted contexts or unit tests.
        }
    }

    function applyFocusMode(enabled, persist = false) {
        const activeFocus = Boolean(enabled);
        document.body?.classList?.toggle('is-review-focus', activeFocus);
        if (focusBtn) {
            focusBtn.textContent = activeFocus ? '退出专注' : '专注';
            focusBtn.setAttribute('aria-pressed', String(activeFocus));
        }
        if (persist) writeStoredFocusMode(activeFocus);
    }

    function applyPanelWidth(width) {
        if (!container?.style?.setProperty) return null;
        if (width == null) {
            container.style.removeProperty?.('--cr-panel-width');
            return null;
        }
        const clamped = Math.round(Math.min(MAX_PANEL_WIDTH, Math.max(MIN_PANEL_WIDTH, width)));
        container.style.setProperty('--cr-panel-width', clamped + 'px');
        container.querySelectorAll('.cr-splitter').forEach(el => el.setAttribute('aria-valuenow', String(clamped)));
        return clamped;
    }

    function normalizeGoals(value) {
        const items = Array.isArray(value) ? value : [];
        return Object.keys(goals).filter(key => items.includes(key));
    }

    function normalizeStyle(value) {
        return typeof value === 'string' && Object.prototype.hasOwnProperty.call(styles, value) ? value : '';
    }

    function tierOf(item) {
        const value = Number(item.effective_complexity?.tier ?? item.effective_complexity_tier ?? item.complexity_tier);
        return tiers[value - 1] ? value : null;
    }

    function badge(item) {
        const tier = tierOf(item);
        return tier ? `<span class="cr-badge cr-t${tier}">T${tier} · ${tiers[tier - 1]}</span>` : '<span class="cr-badge">待定级</span>';
    }

    function initFilters() {
        for (const id of ['filterDifficulty', 'editDifficulty', 'teachingSearchDifficulty']) {
            const select = document.getElementById(id);
            if (!select) continue;
            const value = select.value;
            select.replaceChildren(new Option(id === 'editDifficulty' ? '请选择复杂度' : '全部复杂度', ''));
            tiers.forEach((label, i) => select.add(new Option(`T${i + 1} · ${label}`, i + 1)));
            select.value = tiers[Number(value) - 1] ? value : '';
        }
        const goalFilter = document.getElementById('filterTrainingGoal');
        if (goalFilter) {
            const previous = goalFilter.value;
            goalFilter.replaceChildren(new Option('全部训练目标', ''));
            Object.entries(goals).forEach(([key, label]) => goalFilter.add(new Option(label, key)));
            goalFilter.value = Object.prototype.hasOwnProperty.call(goals, previous) ? previous : '';
        }
        const styleFilter = document.getElementById('filterSolutionStyle');
        if (styleFilter) {
            const previous = styleFilter.value;
            styleFilter.replaceChildren(new Option('全部解法常规性', ''));
            Object.entries(styles).forEach(([key, label]) => styleFilter.add(new Option(label, key)));
            styleFilter.value = normalizeStyle(previous);
        }
    }

    function goalButtons(host, selected, change) {
        host.replaceChildren();
        for (const [key, label] of Object.entries(goals)) {
            const toggle = button(label, () => {
                if (selected.has(key)) selected.delete(key);
                else selected.add(key);
                toggle.setAttribute('aria-pressed', String(selected.has(key)));
                change(normalizeGoals([...selected]));
            });
            toggle.dataset.goal = key;
            toggle.title = goalHints[key] || '';
            toggle.setAttribute('aria-pressed', String(selected.has(key)));
            host.append(toggle);
        }
    }

    function styleButtons(host, current, change) {
        host.replaceChildren();
        let activeStyle = normalizeStyle(current);
        for (const [key, label] of Object.entries(styles)) {
            const toggle = button(label, () => {
                activeStyle = activeStyle === key ? '' : key;
                Array.from(host.children).forEach(child => {
                    child.setAttribute('aria-pressed', String(child.dataset.style === activeStyle));
                });
                change(activeStyle);
            });
            toggle.dataset.style = key;
            toggle.title = styleHints[key] || '';
            toggle.setAttribute('aria-pressed', String(activeStyle === key));
            host.append(toggle);
        }
    }

    function setEditor(item = {}) {
        const select = document.getElementById('editDifficulty');
        if (select) {
            select.value = item.complexity_tier || '';
            select.dataset.origin = item.complexity_source || 'unknown';
        }
        const goalHost = document.getElementById('editTrainingGoals');
        if (goalHost) {
            goalHost.dataset.touched = '';
            goalButtons(goalHost, new Set(normalizeGoals(item.training_goals)), () => {
                goalHost.dataset.touched = 'yes';
                goalHost.dispatchEvent(new Event('change', {bubbles: true}));
            });
        }
        const styleHost = document.getElementById('editSolutionStyle');
        if (styleHost) {
            styleHost.dataset.touched = '';
            styleButtons(styleHost, normalizeStyle(item.solution_style), () => {
                styleHost.dataset.touched = 'yes';
                styleHost.dispatchEvent(new Event('change', {bubbles: true}));
            });
        }
    }

    function editorRoles() {
        return [];
    }

    function editorTrainingGoals() {
        const host = document.getElementById('editTrainingGoals');
        if (!host) return [];
        return normalizeGoals(Array.from(host.children)
            .filter(child => child.getAttribute?.('aria-pressed') === 'true')
            .map(child => child.dataset?.goal));
    }

    function editorSolutionStyle() {
        const host = document.getElementById('editSolutionStyle');
        if (!host) return '';
        const selected = Array.from(host.children)
            .find(child => child.getAttribute?.('aria-pressed') === 'true');
        return normalizeStyle(selected?.dataset?.style || '');
    }

    function snapshot(q) {
        return {
            complexity_tier: q.complexity_tier || null,
            complexity_source: q.complexity_source || 'unknown',
            complexity_rubric_json: q.complexity_rubric_json || {},
            pedagogical_roles: q.pedagogical_roles || [],
            training_goals: normalizeGoals(q.training_goals),
            solution_style: normalizeStyle(q.solution_style),
            tags: q.tags || '',
            facets: q.facets || []
        };
    }

    function append(form, q) {
        for (const [key, value] of Object.entries(snapshot(q))) {
            if (key === 'complexity_rubric_json' && q.complexity_source !== 'rubric_ai') continue;
            form.set(key, typeof value === 'object' ? JSON.stringify(value) : String(value));
        }
    }

    function mark(card, key) {
        const q = card.__sourceQuestion;
        q.review_edits ||= {};
        q.review_edits[key] = true;
        q.review_failed = false;
        q.review_confirmed = false;
        if (!card.dataset.index) return;
        updateParsedSavedState(Number(card.dataset.index));
        window.QSmithDocumentImportSession?.saveSoon();
        if (card === active && filter?.value && status(card) !== filter.value) filter.value = '';
        refresh();
    }

    function renderPanel(card) {
        const q = card.__sourceQuestion;
        const host = card.querySelector('.cr-fields');
        host.replaceChildren();
        const heading = node('div', '结构复杂度', 'cr-heading');
        heading.append(node('span', q.complexity_source === 'manual' ? '人工指定' : q.complexity_tier ? 'AI 建议' : '待选择'));
        const choices = node('div', '', 'cr-tiers');
        tiers.forEach((title, i) => {
            const choice = button('T' + (i + 1), () => {
                q.complexity_tier = i + 1;
                q.complexity_source = 'manual';
                delete q.complexity_rubric_json;
                renderPanel(card);
                mark(card, 'tier');
                card.querySelector('.cr-tiers [aria-pressed=true]')?.focus?.();
            }, 'cr-t' + (i + 1));
            choice.append(node('small', title));
            choice.setAttribute('aria-pressed', String(q.complexity_tier === i + 1));
            choices.append(choice);
        });
        host.append(heading, choices);
        if (q.complexity_rubric_json && q.complexity_source === 'rubric_ai') {
            const details = node('details', '', 'cr-axes');
            details.append(node('summary', '查看 AI 评级依据'));
            for (const [key, label] of Object.entries(axes)) {
                const row = node('div', label);
                const meter = node('meter');
                meter.max = 2;
                meter.value = q.complexity_rubric_json[key];
                row.append(meter, node('span', meter.value + ' / 2'));
                details.append(row);
            }
            host.append(details);
        }
        const goalHost = node('div', '', 'cr-roles cr-goals');
        goalButtons(goalHost, new Set(normalizeGoals(q.training_goals)), values => {
            q.training_goals = values;
            mark(card, 'goals');
        });
        host.append(node('div', '训练目标', 'cr-heading'), goalHost);

        const styleHost = node('div', '', 'cr-roles cr-styles');
        styleButtons(styleHost, normalizeStyle(q.solution_style), value => {
            q.solution_style = value;
            mark(card, 'style');
        });
        host.append(node('div', '解法常规性', 'cr-heading'), styleHost);

        const tags = node('input', '', 'glass-input');
        tags.value = q.tags || '';
        tags.placeholder = '添加专题，用逗号分隔';
        tags.setAttribute('list', 'questionTopicSuggestions');
        tags.oninput = () => {
            q.tags = tags.value;
            mark(card, 'tags');
        };
        const label = node('label', '专题标签');
        label.append(tags);
        const details = node('details', '', 'cr-facets');
        details.append(node('summary', '教学标注'));
        for (const [kind, name] of Object.entries(facets)) {
            const field = node('label', name);
            const input = node('textarea', '', 'glass-input');
            input.rows = 2;
            input.placeholder = '每行一条';
            input.value = (q.facets || []).filter(row => row.facet_type === kind).map(row => row.content).join('\n');
            input.oninput = () => {
                const old = q.facets || [];
                const lines = new Set(input.value.split('\n').map(text => text.trim()).filter(Boolean));
                q.facets = old.filter(row => row.facet_type !== kind);
                for (const content of lines) {
                    q.facets.push(old.find(row => row.facet_type === kind && row.content === content) ||
                        {facet_type: kind, content, evidence_source: 'inferred', evidence_quote: '', confidence: null});
                }
                mark(card, 'facets');
            };
            field.append(input);
            details.append(field);
        }
        host.append(label, details);
    }

    function preview(data) {
        const card = document.getElementById('classifyTeaching');
        if (!card) return;
        const tier = document.getElementById('editDifficulty');
        const goalHost = document.getElementById('editTrainingGoals');
        const styleHost = document.getElementById('editSolutionStyle');
        if (tier?.dataset?.origin === 'manual' && tier.value) {
            data.complexity_tier = Number(tier.value);
            data.complexity_source = 'manual';
            delete data.complexity_rubric_json;
        }
        if (goalHost?.dataset?.touched || !Array.isArray(data.training_goals)) {
            data.training_goals = editorTrainingGoals();
        } else {
            data.training_goals = normalizeGoals(data.training_goals);
        }
        if (styleHost?.dataset?.touched || !normalizeStyle(data.solution_style)) {
            data.solution_style = editorSolutionStyle();
        } else {
            data.solution_style = normalizeStyle(data.solution_style);
        }
        data.tags = document.getElementById('editTags')?.value || data.tags || '';
        card.__sourceQuestion = data;
        renderPanel(card);
    }

    function adopt(card, data) {
        const q = card.__sourceQuestion;
        const edits = q.review_edits || {};
        if (q.review_confirmed) return;
        if (data.complexity_tier && !edits.tier && q.complexity_source !== 'manual') {
            q.complexity_tier = data.complexity_tier;
            q.complexity_source = data.complexity_source;
            q.complexity_rubric_json = data.complexity_rubric_json;
        }
        if (!edits.roles && Array.isArray(data.pedagogical_roles)) q.pedagogical_roles = data.pedagogical_roles;
        if (!edits.goals && Array.isArray(data.training_goals)) q.training_goals = normalizeGoals(data.training_goals);
        if (!edits.style && typeof data.solution_style === 'string') q.solution_style = normalizeStyle(data.solution_style);
        if (!edits.facets && Array.isArray(data.facets)) q.facets = data.facets;
        if (!edits.tags && typeof data.tags === 'string') q.tags = data.tags;
        q.review_failed = false;
        if (q.review_edits) delete q.review_edits.body;
        renderPanel(card);
        refresh();
    }

    function setupPanelSplitter(card, splitter, panel) {
        const saved = readStoredWidth();
        if (saved !== null) splitter.setAttribute('aria-valuenow', String(saved));
        let dragging = false;
        let startX = 0;
        let startWidth = saved || 340;
        let maxWidth = MAX_PANEL_WIDTH;
        const currentWidth = () => {
            const stored = container?.style?.getPropertyValue?.('--cr-panel-width');
            const parsed = stored ? parseFloat(stored) : NaN;
            if (Number.isFinite(parsed)) return parsed;
            const rect = panel.getBoundingClientRect?.();
            return rect?.width || readStoredWidth() || 340;
        };
        const reset = () => {
            applyPanelWidth(null);
            splitter.setAttribute('aria-valuenow', '340');
            writeStoredWidth(null);
        };
        const finishDrag = () => {
            if (!dragging) return;
            dragging = false;
            splitter.classList?.remove('is-dragging');
            document.body?.classList?.remove('is-resizing-parsed-card');
            writeStoredWidth(currentWidth());
        };
        splitter.addEventListener('pointerdown', event => {
            if (event.button !== undefined && event.button !== 0) return;
            dragging = true;
            startX = event.clientX || 0;
            startWidth = currentWidth();
            const cardWidth = card.getBoundingClientRect?.()?.width || 0;
            maxWidth = cardWidth > 0
                ? Math.max(MIN_PANEL_WIDTH, Math.min(MAX_PANEL_WIDTH, Math.round(cardWidth - MIN_PREVIEW_WIDTH)))
                : MAX_PANEL_WIDTH;
            splitter.classList?.add('is-dragging');
            document.body?.classList?.add('is-resizing-parsed-card');
            splitter.setPointerCapture?.(event.pointerId);
            event.preventDefault?.();
        });
        splitter.addEventListener('pointermove', event => {
            if (!dragging) return;
            const next = Math.min(maxWidth, Math.max(MIN_PANEL_WIDTH, startWidth + (startX - (event.clientX || 0))));
            applyPanelWidth(next);
        });
        splitter.addEventListener('pointerup', finishDrag);
        splitter.addEventListener('pointercancel', finishDrag);
        splitter.addEventListener('lostpointercapture', finishDrag);
        splitter.addEventListener('dblclick', reset);
        splitter.addEventListener('keydown', event => {
            if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                event.preventDefault?.();
                const delta = event.key === 'ArrowLeft' ? 24 : -24;
                const applied = applyPanelWidth(currentWidth() + delta);
                if (applied !== null) writeStoredWidth(applied);
            } else if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault?.();
                reset();
            }
        });
    }

    function mount(card, index) {
        const q = card.__sourceQuestion;
        card.dataset.index = index;
        if (q.classification_annotation && q.classification_annotation.sourceSnapshot === mathClassificationSource(q.content, q.answer_markdown, q.review)
                && !q.complexity_tier) {
            const old = q.classification_annotation;
            q.facets = old.facets || [];
            q.complexity_source = old.complexity_source;
            q.complexity_tier = old.complexity_tier;
            q.complexity_rubric_json = old.complexity_rubric_json;
            delete q.classification_annotation;
        }
        q.training_goals = normalizeGoals(q.training_goals);
        q.solution_style = normalizeStyle(q.solution_style);
        const panel = node('aside', '', 'cr-panel');
        card.classList.add('parsed-card-reading');
        const toggle = card.querySelector('.parsed-card-expand');
        toggle.setAttribute('aria-expanded', 'true');
        toggle.textContent = '编辑题文';
        for (const selector of ['.cr-location', '.card-sub-knowledge-picker', '.card-knowledge-points']) {
            panel.append(card.querySelector(selector));
        }
        panel.append(node('div', '', 'cr-fields'));
        const splitter = node('div', '', 'cr-splitter');
        splitter.setAttribute('role', 'separator');
        splitter.setAttribute('aria-label', '调整题目预览与分类面板宽度');
        splitter.setAttribute('aria-orientation', 'vertical');
        splitter.setAttribute('aria-valuemin', String(MIN_PANEL_WIDTH));
        splitter.setAttribute('aria-valuemax', String(MAX_PANEL_WIDTH));
        splitter.setAttribute('aria-valuenow', String(readStoredWidth() || 340));
        splitter.setAttribute('tabindex', '0');
        splitter.setAttribute('title', '拖动调整宽度，双击恢复默认');
        const grip = node('span', '', 'cr-splitter-grip');
        grip.setAttribute('aria-hidden', 'true');
        splitter.append(grip);
        const body = card.querySelector('.parsed-card-body');
        body.after(splitter);
        splitter.after(panel);
        setupPanelSplitter(card, splitter, panel);
        renderPanel(card);
        card.addEventListener('change', event => {
            const target = event.target;
            if (target.matches('.card-compulsory,.card-chapter,.card-knowledge')) mark(card, 'path');
            if (target.closest('.card-sub-knowledge-picker') && target.type === 'checkbox') mark(card, 'sub');
            if (target.matches('.card-qtype,.card-source,.card-exam-type')) mark(card, 'metadata');
        });
        card.addEventListener('input', event => {
            if (!event.target.matches('.card-content-textarea,.card-answer-textarea')) return;
            if (q.complexity_source === 'rubric_ai') {
                delete q.complexity_tier;
                delete q.complexity_source;
                delete q.complexity_rubric_json;
            }
            q.facets = (q.facets || []).filter(item => item.evidence_source === 'inferred');
            renderPanel(card);
            mark(card, 'body');
        });
    }

    function addPointPicker(host, change) {
        const picker = node('details', '', 'cr-point-picker');
        picker.append(node('summary', '＋ 添加'));
        const input = node('input', '', 'glass-input');
        input.placeholder = '搜索名称或编码';
        input.setAttribute('aria-label', '查找知识点');
        const results = node('div');
        picker.append(input, results);
        host.append(picker);
        let catalog = [];
        function search() {
            const query = input.value.trim().toLowerCase();
            results.replaceChildren();
            for (const point of catalog.filter(item => knowledgePointMatchesQuery(item, query)).slice(0, 15)) {
                results.append(button(point.name, () => change(items => items.some(item => item.code === point.code)
                    ? items : [...items, {code: point.code, name: point.name, role: 'main', status: 'confirmed'}])));
            }
            if (!results.childElementCount) results.textContent = '没有匹配的知识点';
        }
        input.oninput = search;
        picker.ontoggle = async () => {
            if (!picker.open) return;
            input.focus();
            try {
                catalog = await loadKnowledgePointCatalog();
                search();
            } catch {
                results.textContent = '目录加载失败，请重新展开';
            }
        };
    }

    let container, rail, filter, progress, active, focusBtn;
    function cards() {
        return container ? Array.from(container.querySelectorAll('.glass-card')).filter(card => card.dataset?.index !== undefined && card.dataset.index !== '' && !card.__sourceQuestion?.saved) : [];
    }

    function status(card) {
        const q = card.__sourceQuestion;
        if (q.review_failed) return 'failed';
        if (!tierOf(q) || !card.querySelector('.card-qtype').value || !card.querySelector('.card-content-textarea').value.trim()) return 'missing';
        if (parsedClassificationProblem(parsedClassificationValues(card, q)) || q.classification_review?.required) return 'pending';
        if (q.review_confirmed) return 'confirmed';
        if (!q.knowledge_points?.length || q.review_edits?.body || q.knowledge_point_warnings?.length) return 'pending';
        return 'ready';
    }

    function syncActions() {
        if (!container) return;
        const batchBtn = container.querySelector('.cr-batch-confirm');
        if (!batchBtn) return;
        const hasReady = selected().some(card => status(card) === 'ready');
        batchBtn.disabled = !hasReady;
    }

    function show(card) {
        if (!card || !rail?.isConnected) return;
        active = card;
        card.scrollTop = 0;
        if (filter.value && status(card) !== filter.value) filter.value = '';
        refresh();
        container.scrollTop = 0;
        rail.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest', inline:'nearest'});
    }

    function refresh() {
        if (!rail?.isConnected) { syncActions(); return; }
        const all = cards();
        const visible = new Set(all.filter(card => !filter.value || status(card) === filter.value));
        const scrollTop = rail.scrollTop;
        const scrollLeft = rail.scrollLeft;
        if (!visible.has(active)) active = visible.values().next().value;
        rail.replaceChildren();
        let done = 0;
        for (const card of all) {
            card.classList.toggle('cr-off', card !== active);
            const state = status(card);
            if (state === 'confirmed') done++;
            if (!visible.has(card)) continue;
            const q = card.__sourceQuestion;
            const item = button(String(Number(card.dataset.index) + 1).padStart(2, '0'), () => show(card));
            item.append(node('span', tierOf(q) ? 'T' + tierOf(q) : '—'), node('small', states[state]));
            item.dataset.state = state;
            item.setAttribute('aria-current', String(card === active));
            rail.append(item);
        }
        progress.textContent = `已确认 ${done} / ${all.length}`;
        if (!visible.size) rail.append(node('span', '暂无匹配题目'));
        rail.scrollTop = scrollTop;
        rail.scrollLeft = scrollLeft;
        container.querySelector('.cr-tools').hidden = !all.length;
        rail.hidden = !all.length;
        syncActions();
    }

    function confirmCard(card) {
        const q = card.__sourceQuestion;
        q.review_confirmed = true;
        q.review_failed = false;
        q.knowledge_points = KnowledgePointState.normalize(q.knowledge_points).map(point => ({...point, status:'confirmed'}));
        renderParsedKnowledgePoints(card, q, Number(card.dataset.index));
    }

    function selected() {
        return cards().filter(card => card.querySelector('.card-select-checkbox')?.checked);
    }

    function applyBatch() {
        const targets = selected();
        if (!targets.length) return showToast('请先勾选题目', 'info');
        const dialog = node('dialog', '', 'cr-batch');
        const label = node('h3', `修改选中的 ${targets.length} 道题`);
        const source = node('input', '', 'glass-input');
        const tags = node('input', '', 'glass-input');
        source.placeholder = '统一来源（留空保留原值）';
        tags.placeholder = '追加专题标签，逗号分隔';
        const book = node('select', '', 'glass-select');
        const chapter = node('select', '', 'glass-select');
        const catalog = parsedClassificationCatalog();
        book.add(new Option('保留教材位置', ''));
        Object.keys(catalog).forEach(value => book.add(new Option(value, value)));
        book.onchange = () => {
            chapter.replaceChildren(new Option('选择章节，按整章归类', ''));
            Object.keys(catalog[book.value] || {}).forEach(value => chapter.add(new Option(value, value)));
        };
        book.onchange();
        const apply = button('应用修改', () => {
            if (book.value && !chapter.value) return chapter.focus();
            if (!chapter.value && !source.value.trim() && !tags.value.trim()) return source.focus();
            for (const card of targets) {
                if (!card.isConnected || card.__sourceQuestion.saved) continue;
                const q = card.__sourceQuestion;
                if (source.value.trim()) {
                    q.source = source.value.trim();
                    card.querySelector('.card-source').value = q.source;
                }
                if (chapter.value) {
                    Object.assign(q, {category_compulsory:book.value, category_chapter:chapter.value, category_knowledge:''});
                    card.__applyClassification(q);
                    mark(card, 'path');
                }
                if (tags.value.trim()) {
                    q.tags = [...new Set([q.tags, tags.value].join(',').split(/[,，、;；]/).map(v => v.trim()).filter(Boolean))].join(',');
                    renderPanel(card);
                    mark(card, 'tags');
                }
                mark(card, 'metadata');
            }
            dialog.close();
        }, 'cr-primary');
        dialog.append(label, source, tags, book, chapter, button('取消', () => dialog.close()), apply);
        dialog.onclose = () => dialog.remove();
        document.body.append(dialog);
        dialog.showModal();
    }

    function reviewShortcut(event) {
        if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.defaultPrevented) return;
        if (!['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key) || !rail?.isConnected) return;
        if (!container.getClientRects().length) return;
        const dialogs = document.querySelectorAll('dialog[open], [aria-modal=true]');
        if (Array.from(dialogs).some(dialog => dialog.getClientRects().length && !dialog.contains(container))) return;
        event.preventDefault();
        const action = {ArrowUp:'previous', ArrowDown:'next', Enter:'confirm'}[event.key];
        container.querySelector('[data-review-action="' + action + '"]')?.click();
    }

    function start(root) {
        container = root;
        active = null;
        const savedWidth = readStoredWidth();
        if (savedWidth !== null) applyPanelWidth(savedWidth);
        const tools = node('div', '', 'cr-tools');
        rail = node('nav', '', 'cr-rail');
        rail.setAttribute('aria-label', '题目导航');
        filter = node('select', '', 'glass-select');
        filter.setAttribute('aria-label', '按复核状态筛选');
        filter.add(new Option('全部题目', ''));
        for (const [key, label] of Object.entries(states)) filter.add(new Option(label, key));
        filter.onchange = refresh;
        progress = node('strong');
        const step = offset => {
            const list = cards().filter(card => !filter.value || status(card) === filter.value);
            show(list[list.indexOf(active) + offset]);
        };
        const batchConfirmBtn = button('批量确认已分类', () => {
            const ready = selected().filter(card => status(card) === 'ready');
            if (!ready.length) return showToast('选中题目中没有可批量确认的已分类题目', 'info');
            ready.forEach(confirmCard);
            window.QSmithDocumentImportSession?.saveSoon();
            refresh();
        }, 'cr-batch-confirm');
        batchConfirmBtn.dataset.reviewAction = 'batch-confirm';
        focusBtn = button('专注', () => {
            const next = focusBtn.getAttribute('aria-pressed') !== 'true';
            applyFocusMode(next, true);
        }, 'cr-focus-toggle');
        focusBtn.title = '隐藏侧栏与顶栏，扩大复核区';
        focusBtn.setAttribute('aria-pressed', 'false');
        tools.append(progress, filter, button('批量修改', applyBatch),
            button('重分选中题', () => classifyAllParsedQuestions(selected().map(card => Number(card.dataset.index)))),
            batchConfirmBtn,
            focusBtn,
            button('上一题', () => step(-1)), button('下一题', () => step(1)),
            button('确认并下一题', () => {
                if (!active) return;
                const index = Number(active.dataset.index);
                if (active.__sourceQuestion.classification_review?.required) confirmParsedClassificationReview(index);
                if (!validateParsedQuestionBeforeImport(index)) return;
                const next = cards().find(card => Number(card.dataset.index) > index &&
                    (!filter.value || status(card) === filter.value));
                confirmCard(active);
                window.QSmithDocumentImportSession?.saveSoon();
                if (next) show(next);
                else refresh();
            }, 'cr-primary'));
        container.prepend(tools, rail);
        applyFocusMode(readStoredFocusMode(), false);
        const shortcuts = [['previous', '↑'], ['next', '↓'], ['confirm', 'Enter']];
        shortcuts.forEach(([action, key], index) => {
            const control = tools.children[tools.children.length - 3 + index];
            control.dataset.reviewAction = action;
            control.title = 'Alt + ' + key;
        });
        document.addEventListener('keydown', reviewShortcut);
        setImportInputPaneCollapsed(true, {focusToggle: false});
        setImportTopCollapsed(true);
        refresh();
    }
    return {
        preview, initFilters, tierOf, badge, editorRoles,
        editorTrainingGoals, editorSolutionStyle,
        goalLabels: goals, styleLabels: styles,
        setEditor, snapshot, append, mark, adopt, mount,
        addPointPicker, start, show, refresh, syncActions, status
    };
})();
