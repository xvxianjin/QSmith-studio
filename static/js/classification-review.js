// Shared vocabulary and per-card controls for import, editing and retrieval.
window.ClassificationReview = (() => {
    const tiers = ['保底基础', '常规通法', '综合变式', '压轴拔高'];
    const roles = {routine: '常规通法', pitfall: '易错辨析', synthesis: '综合融合',
        novel_extension: '新情境 / 拓展', experiment: '实验探究'};
    const axes = {reasoning_depth: '推理深度', calc_load: '运算负荷', synthesis_span: '综合跨度', condition_opacity: '条件隐蔽度'};
    const facets = {core: '核心考点', condition: '关键条件', method: '解题方法', pitfall: '易错点'};
    const states = {failed: '分类失败', pending: '待复核', missing: '分类不全', ready: '已分类', confirmed: '已确认'};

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

    function availableRoles() {
        const course = window.QSmithCourse?.params?.().course_id || 'cn_hs_math';
        return Object.keys(roles).filter(key => key !== 'experiment' || course !== 'cn_hs_math');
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
        const filter = document.getElementById('filterRole');
        if (filter) {
            const previous = filter.value;
            filter.replaceChildren(new Option('全部角色', ''));
            availableRoles().forEach(key => filter.add(new Option(roles[key], key)));
            filter.value = availableRoles().includes(previous) ? previous : '';
        }
    }

    function roleButtons(host, selected, change) {
        host.replaceChildren();
        for (const key of availableRoles()) {
            const toggle = button(roles[key], () => {
                if (selected.has(key)) selected.delete(key);
                else selected.add(key);
                toggle.setAttribute('aria-pressed', String(selected.has(key)));
                change([...selected]);
            });
            toggle.setAttribute('aria-pressed', String(selected.has(key)));
            host.append(toggle);
        }
    }

    function setEditor(item = {}) {
        const select = document.getElementById('editDifficulty');
        const host = document.getElementById('editRoles');
        if (!host || !select) return;
        select.value = item.complexity_tier || '';
        select.dataset.origin = item.complexity_source || 'unknown';
        host.dataset.touched = '';
        roleButtons(host, new Set(item.pedagogical_roles || []), () => {
            host.dataset.touched = 'yes';
            host.dispatchEvent(new Event('change', {bubbles: true}));
        });
    }

    function editorRoles() {
        return availableRoles().filter((key, i) =>
            document.getElementById('editRoles')?.children[i]?.getAttribute('aria-pressed') === 'true');
    }

    function snapshot(q) {
        return {
            complexity_tier: q.complexity_tier || null, complexity_source: q.complexity_source || 'unknown',
            complexity_rubric_json: q.complexity_rubric_json || {}, pedagogical_roles: q.pedagogical_roles || [],
            tags: q.tags || '', facets: q.facets || []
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
                card.querySelector('.cr-tiers [aria-pressed=true]').focus();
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
        const buttons = node('div', '', 'cr-roles');
        roleButtons(buttons, new Set(Array.isArray(q.pedagogical_roles) ? q.pedagogical_roles : []), values => {
            q.pedagogical_roles = values;
            mark(card, 'roles');
        });
        host.append(node('div', '教学角色', 'cr-heading'), buttons);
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
        const selected = document.getElementById('editRoles');
        if (tier.dataset.origin === 'manual' && tier.value) {
            data.complexity_tier = Number(tier.value);
            data.complexity_source = 'manual';
            delete data.complexity_rubric_json;
        }
        if (selected.dataset.touched || !data.pedagogical_roles?.length) data.pedagogical_roles = editorRoles();
        data.tags = document.getElementById('editTags').value || data.tags || '';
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
        if (!edits.facets && Array.isArray(data.facets)) q.facets = data.facets;
        if (!edits.tags && typeof data.tags === 'string') q.tags = data.tags;
        q.review_failed = false;
        if (q.review_edits) delete q.review_edits.body;
        renderPanel(card);
        refresh();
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
        if (Array.isArray(q.pedagogical_roles)) {
            q.pedagogical_roles = availableRoles().filter(key => q.pedagogical_roles.includes(key));
        }
        const panel = node('aside', '', 'cr-panel');
        card.classList.add('parsed-card-reading');
        const toggle = card.querySelector('.parsed-card-expand');
        toggle.setAttribute('aria-expanded', 'true');
        toggle.textContent = '编辑题文';
        panel.append(node('div', '分类与标注', 'cr-title'));
        for (const selector of ['.cr-location', '.card-sub-knowledge-picker', '.card-knowledge-points']) {
            panel.append(card.querySelector(selector));
        }
        panel.append(node('div', '', 'cr-fields'));
        card.querySelector('.parsed-card-body').after(panel);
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
        picker.append(node('summary', '＋ 添加知识点'));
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

    let container, rail, filter, progress, active;
    function cards() {
        return Array.from(container.querySelectorAll('.glass-card[data-index]')).filter(card => !card.__sourceQuestion.saved);
    }

    function status(card) {
        const q = card.__sourceQuestion;
        if (q.review_failed) return 'failed';
        if (!tierOf(q) || !card.querySelector('.card-qtype').value || !card.querySelector('.card-content-textarea').value.trim()) return 'missing';
        if (parsedClassificationProblem(parsedClassificationValues(card, q)) || q.classification_review?.required) return 'pending';
        if (q.review_confirmed) return 'confirmed';
        if (!q.knowledge_points?.length || !q.pedagogical_roles?.length || q.review_edits?.body || q.knowledge_point_warnings?.length) return 'pending';
        return 'ready';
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
        if (!rail?.isConnected) return;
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
    }

    function confirmCard(card) {
        const q = card.__sourceQuestion;
        q.review_confirmed = true;
        q.review_failed = false;
        q.knowledge_points = KnowledgePointState.normalize(q.knowledge_points).map(point => ({...point, status:'confirmed'}));
        renderParsedKnowledgePoints(card, q, Number(card.dataset.index));
    }

    function selected() {
        return cards().filter(card => card.querySelector('.card-select-checkbox').checked);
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
        tools.append(progress, filter, button('批量修改', applyBatch),
            button('重分选中题', () => classifyAllParsedQuestions(selected().map(card => Number(card.dataset.index)))),
            button('接受有效建议', () => {
                const ready = selected().filter(card => status(card) === 'ready');
                if (!ready.length) return showToast('选中题目中没有可直接接受的建议', 'info');
                ready.forEach(confirmCard);
                window.QSmithDocumentImportSession?.saveSoon();
                refresh();
            }),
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
    return {preview, initFilters, tierOf, badge, editorRoles, setEditor, snapshot, append, mark, adopt, mount,
        addPointPicker, start, show, refresh};
})();
