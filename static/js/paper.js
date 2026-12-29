/**
 * paper.js - QSmith Studio 组卷系统 (Paper Studio)
 * 纯 Vanilla JS + 渐进式级联架构
 * 严禁使用 JavaScript 正则后行断言（lookbehind，旧浏览器不支持）。
 */

(function () {
    'use strict';

    // Local Storage Keys
    const STORAGE_KEY_CART = 'qsmith_v4_paper_cart';
    const STORAGE_KEY_META = 'qsmith_v4_paper_meta';
    const STORAGE_KEY_AGENT_CONVERSATION = 'qsmith_v4_paper_agent_conversation';
    const PAPER_AGENT_HISTORY_LIMIT = 30;
    const PAPER_AGENT_MESSAGE_LIMIT = 80;
    const PAPER_STREAM_PAGE_SIZE = 15;
    const PAPER_QUESTION_CACHE_LIMIT = 120;
    const PHYSICS_PAPER_TYPES = Object.freeze([
        {value: 'physics_exam', label: '物理考试卷（100分标准卷）'},
        {value: 'exam', label: '物理常规试卷（自定义题量）'},
        {value: 'quiz', label: '物理日常小练（自定义题量）'},
        {value: 'physics_custom', label: '物理日常小练（按知识点分组）'},
    ]);
    const AP_PAPER_TYPES = Object.freeze([
        {value: 'ap_exam', label: 'AP 2027 仿真卷（42 选择 + 4 自由作答）'},
        {value: 'ap_practice', label: 'AP 专题练习（不限题数）'},
    ]);
    const A4_PAGE = Object.freeze({ width: 794, height: 1123, margin: 96 });
    const paperQuestionCacheAccess = new Map();

    // Global Store State
    window.PaperStore = {
        cart: [], // Array of { id: number, score: number }
        meta: {
            title: '2026年高中数学模拟考试试卷',
            subtitle: '',
            subject_label: null,
            paper_type: 'exam_19',
            section_order: [],
            custom_sections: [],
            solution_space_default: '7.0',
            show_notice: true,
            show_secret: true
        },
        filters: {
            compulsory: '',
            chapter: '',
            knowledge: '',
            sub_knowledge: [],
            sub_knowledge_mode: 'any',
            question_type: '',
            difficulty: '',
            exam_type: '',
            topic: '',
            keyword: '',
            knowledge_point_codes: [],
            knowledge_point_mode: 'any',
            knowledge_point_role: 'main',
            knowledge_point_status: 'all',
            knowledge_point_unlabeled: false,
            complexity_tiers: [],
            roles: [],
            roles_mode: 'any',
            training_goals: [],
            training_goals_mode: 'any',
            solution_style: '',
            tab: 'all' // 'all' or 'selected'
        },
        isFilterCollapsed: true,
        keywordRules: [],
        aiSelectionPrompt: '',
        aiSelectionLimit: 10,
        aiReferenceMode: 'recent_gaokao',
        aiReferenceKey: '',
        aiSelectionBusy: false,
        aiBlueprintId: '',
        aiBlueprints: [],
        aiBlueprintLoaded: false,
        aiBlueprintLoading: false,
        aiBlueprintError: '',
        aiBlueprintCourseId: '',
        aiBlueprintLoadingCourseId: '',
        aiBlueprintRequestSeq: 0,
        aiReferenceExams: [],
        aiReferenceLoaded: false,
        aiReferenceLoading: false,
        aiReferenceError: '',
        agentMessages: [],
        agentScopeKey: '',
        agentBusy: false,
        bankQuestions: [], // Current server-paginated question bank page
        streamPagination: {
            all: { page: 1, total: null, totalPages: 1, loading: false, error: '', retryPage: 1 },
            selected: { page: 1 }
        },
        cartQuestionLoad: {
            loading: false,
            error: '',
            missingIds: [],
            confirmedMissingIds: [],
            failedIds: []
        },
        questionsMap: {}, // qid -> Question Object
        answerCache: Object.create(null), // qid -> full answer_markdown, loaded on demand
        expandedAnswerIds: new Set(),
        answerLoadingIds: new Set(),
        answerErrors: Object.create(null),
        get activeWorkspace() { return document.body.dataset.workspace || 'dashboard'; }
    };

    // Bound complete off-cart questions and answer objects across long paging sessions.
    // The visible page, selected paper and in-flight edits always retain their objects.
    window.prunePaperQuestionCache = function () {
        const store = window.PaperStore;
        const cartIds = new Set(store.cart.map(item => Number(item.id)));
        const protectedIds = new Set(store.bankQuestions.map(question => Number(question.id)));
        store.answerLoadingIds.forEach(qid => protectedIds.add(Number(qid)));
        if (window.EditorState && window.EditorState.questionId) protectedIds.add(Number(window.EditorState.questionId));
        Object.keys(store.questionsMap).forEach(key => {
            const qid = Number(key);
            if (typeof window.hasPendingFigureLayoutWrite === 'function' && window.hasPendingFigureLayoutWrite(qid)) {
                protectedIds.add(qid);
            }
            if (!paperQuestionCacheAccess.has(qid)) paperQuestionCacheAccess.set(qid, true);
        });
        store.bankQuestions.forEach(question => {
            const qid = Number(question.id);
            paperQuestionCacheAccess.delete(qid);
            paperQuestionCacheAccess.set(qid, true);
        });
        let count = Object.keys(store.questionsMap).filter(key => !cartIds.has(Number(key))).length;
        for (const qid of paperQuestionCacheAccess.keys()) {
            if (!store.questionsMap[qid]) {
                paperQuestionCacheAccess.delete(qid);
                continue;
            }
            if (count <= PAPER_QUESTION_CACHE_LIMIT) continue;
            if (cartIds.has(qid) || protectedIds.has(qid)) continue;
            delete store.questionsMap[qid];
            delete store.answerCache[qid];
            delete store.answerErrors[qid];
            store.expandedAnswerIds.delete(qid);
            paperQuestionCacheAccess.delete(qid);
            count -= 1;
        }
    };

    window.applyPaperPreviewZoom = applyPaperPreviewZoom;

    function courseSubject() {
        const active = window.QSmithCourse && window.QSmithCourse.active;
        return active ? active.subject : 'math';
    }

    function isApPaper(meta) {
        return Boolean(meta && (meta.paper_type === 'ap_exam' || meta.paper_type === 'ap_practice'));
    }

    function defaultPaperSubject(meta = window.PaperStore.meta) {
        if (isApPaper(meta)) return 'Physics';
        return courseSubject() === 'math' ? '数 学' : '物 理';
    }

    function paperSubjectLabel(meta = window.PaperStore.meta) {
        const value = meta && meta.subject_label;
        return (value === null || value === undefined) ? defaultPaperSubject(meta) : String(value);
    }

    function paperPageFooter(meta, pageIndex, totalPages) {
        const label = paperSubjectLabel(meta);
        if (isApPaper(meta)) {
            return `${label ? escapeHtml(label) + ' &nbsp; ' : ''}Page ${pageIndex + 1} of ${totalPages}`;
        }
        return `${label ? escapeHtml(label) + ' &nbsp; ' : ''}第 ${pageIndex + 1} 页 (共 ${totalPages} 页)`;
    }

    function paperPageFooterText(meta, pageIndex, totalPages) {
        const label = paperSubjectLabel(meta);
        if (isApPaper(meta)) {
            return `${label ? label + '　 ' : ''}Page ${pageIndex + 1} of ${totalPages}`;
        }
        return `${label ? label + '　 ' : ''}第 ${pageIndex + 1} 页 (共 ${totalPages} 页)`;
    }

    function paperTypeChoices() {
        const active = window.QSmithCourse && window.QSmithCourse.active;
        if (active && active.courseId && active.courseId.indexOf('ap_physics_c_') === 0) {
            return AP_PAPER_TYPES;
        }
        if (active && active.subject === 'physics') return PHYSICS_PAPER_TYPES;
        return [
            {value: 'exam_19', label: '19题高考卷（150分，含答题卡）'},
            {value: 'exam', label: '常规试卷（自定义题量）'},
            {value: 'quiz', label: '日常小练（自定义题量）'},
        ];
    }

    function ensurePaperTypeForCourse() {
        const choices = paperTypeChoices();
        if (!choices.some(item => item.value === window.PaperStore.meta.paper_type)) {
            window.PaperStore.meta.paper_type = choices[0].value;
            window.PaperStore.meta.solution_space_default =
                window.PaperStore.meta.paper_type === 'exam_19' ? '0.0' : '7.0';
        }
        const active = window.QSmithCourse && window.QSmithCourse.active;
        if (active && active.subject !== 'math'
                && window.PaperStore.meta.title === '2026年高中数学模拟考试试卷') {
            window.PaperStore.meta.title = `${active.courseName}模拟试卷`;
        }
        if (!isCnPhysicsCourse()) {
            window.PaperStore.meta.province_group_id = '';
        }
    }

    function paperTypeSelectHtml(meta) {
        return paperTypeChoices().map(item =>
            `<option value="${escapeHtml(item.value)}" ${meta.paper_type === item.value ? 'selected' : ''}>${escapeHtml(item.label)}</option>`
        ).join('');
    }

    function isCnPhysicsCourse() {
        const active = window.QSmithCourse && window.QSmithCourse.active;
        return Boolean(active && active.courseId === 'cn_hs_physics');
    }

    function paperMetadataPayload() {
        const meta = window.PaperStore.meta;
        const payload = {};
        if (meta.province_group_id) payload.province_group_id = meta.province_group_id;
        if (meta.subject_label !== null && meta.subject_label !== undefined) {
            payload.subject_label = String(meta.subject_label);
        }
        if (meta.paper_type === 'physics_custom') {
            payload.custom_sections = normalizeCustomSections(meta.custom_sections, window.PaperStore.cart);
        }
        return payload;
    }

    function normalizeCustomSections(value, cart = window.PaperStore.cart) {
        const validIds = new Set((cart || []).map(item => Number(item.id)).filter(id => id > 0));
        const seen = new Set();
        const seenSectionIds = new Set();
        const sections = Array.isArray(value) ? value : [];
        return sections.map((section, index) => {
            const rawId = typeof section?.id === 'string' ? section.id.trim() : '';
            let id = /^[A-Za-z0-9_-]{1,64}$/.test(rawId) ? rawId : `section-${index + 1}`;
            if (seenSectionIds.has(id)) {
                let suffix = 2;
                while (seenSectionIds.has(`${id}-${suffix}`)) suffix += 1;
                id = `${id}-${suffix}`;
            }
            seenSectionIds.add(id);
            const questionIds = Array.isArray(section?.question_ids)
                ? section.question_ids.map(Number).filter(qid => validIds.has(qid) && !seen.has(qid))
                : [];
            questionIds.forEach(qid => seen.add(qid));
            return {
                id,
                title: String(section?.title || '知识点分组').trim() || '知识点分组',
                question_ids: questionIds,
                collapsed: section?.collapsed === true
            };
        });
    }

    window.normalizeCustomSections = normalizeCustomSections;

    function ensureCustomSection() {
        const store = window.PaperStore;
        store.meta.custom_sections = normalizeCustomSections(store.meta.custom_sections);
        if (store.meta.paper_type === 'physics_custom' && store.meta.custom_sections.length === 0) {
            store.meta.custom_sections.push({id: `section-${Date.now()}`, title: '知识点分组', question_ids: []});
        }
    }

    function customSectionEditorHtml() {
        if (window.PaperStore.meta.paper_type !== 'physics_custom') return '';
        ensureCustomSection();
        const sections = window.PaperStore.meta.custom_sections;
        return `<div class="custom-section-list">${sections.map((section, index) => `<article class="custom-section-card ${section.collapsed ? 'is-collapsed' : ''}" data-custom-section="${escapeHtml(section.id)}"
                ondragover="event.preventDefault(); this.classList.add('is-over')"
                ondragleave="this.classList.remove('is-over')"
                ondrop="window.dropCustomPaperSection(event, '${escapeHtml(section.id)}')">
                <div class="custom-section-card-head">
                    <span class="custom-section-grip" draggable="true" title="拖动调整分组顺序"
                        ondragstart="event.dataTransfer.setData('application/x-qsmith-section', '${escapeHtml(section.id)}'); event.dataTransfer.effectAllowed='move'"><i class="fa-solid fa-grip-vertical" aria-hidden="true"></i></span>
                    <input class="glass-input custom-section-title-input" value="${escapeHtml(section.title)}" aria-label="分组标题 ${index + 1}" onchange="window.renameCustomPaperSection('${escapeHtml(section.id)}', this.value)">
                    <span class="custom-section-count" title="本组 ${section.question_ids.length} 题">${section.question_ids.length}</span>
                    <button type="button" class="custom-section-toggle" onclick="window.toggleCustomPaperSection('${escapeHtml(section.id)}')"
                        aria-expanded="${section.collapsed ? 'false' : 'true'}" aria-label="${section.collapsed ? '展开' : '折叠'}${escapeHtml(section.title)}">
                        <i class="fa-solid fa-chevron-${section.collapsed ? 'down' : 'up'}" aria-hidden="true"></i>
                    </button>
                    <button type="button" class="custom-section-icon-btn custom-section-delete" onclick="window.deleteCustomPaperSection('${escapeHtml(section.id)}')"
                        aria-label="删除分组${escapeHtml(section.title)}" title="删除分组" ${sections.length <= 1 ? 'disabled' : ''}>
                        <i class="fa-solid fa-trash-can" aria-hidden="true"></i>
                    </button>
                </div>
                <div class="custom-section-drop" ${section.collapsed ? 'hidden' : ''} ondragover="event.preventDefault(); this.classList.add('is-over')" ondragleave="this.classList.remove('is-over')" ondrop="window.dropCustomPaperSection(event, '${escapeHtml(section.id)}')">
                    ${section.question_ids.length ? section.question_ids.map((qid, qIndex) => {
                        const question = window.PaperStore.questionsMap[qid];
                        const type = question ? (question.question_type || 'single_choice') : 'single_choice';
                        return `<div class="custom-section-question">
                            <span class="custom-section-question-type">${escapeHtml(getQuestionTypeCn(type))}</span>
                            <span class="custom-section-question-title">#${escapeHtml(question && question.seq_num !== undefined ? question.seq_num : qid)}</span>
                            <button type="button" onclick="window.moveCustomPaperQuestion('${escapeHtml(section.id)}', ${qid}, -1)" ${qIndex === 0 ? 'disabled' : ''} aria-label="上移题目">↑</button>
                            <button type="button" onclick="window.moveCustomPaperQuestion('${escapeHtml(section.id)}', ${qid}, 1)" ${qIndex === section.question_ids.length - 1 ? 'disabled' : ''} aria-label="下移题目">↓</button>
                            <button type="button" onclick="window.removeCustomPaperQuestion(${qid})" aria-label="移出分组">×</button>
                        </div>`;
                    }).join('') : '<p class="custom-section-empty">拖题到这里，或用题卡上的“分组”菜单。</p>'}
                </div>
            </article>`).join('')}</div>`;
    }

    function renderPaperGroupsColumn() {
        const body = document.querySelector('.paper-studio-body');
        const column = document.getElementById('paperGroupsColumn');
        const resizer = document.getElementById('paperGroupSplitResizer');
        const editor = document.getElementById('paperGroupEditor');
        const count = document.getElementById('paperGroupCount');
        if (!body || !column || !resizer || !editor) return;
        const isCustom = window.PaperStore.meta.paper_type === 'physics_custom';
        body.classList.toggle('has-paper-groups', isCustom);
        column.hidden = !isCustom;
        resizer.hidden = !isCustom;
        if (isCustom) {
            ensureCustomSection();
            const sections = window.PaperStore.meta.custom_sections || [];
            editor.innerHTML = customSectionEditorHtml();
            if (count) {
                const questionCount = sections.reduce((sum, section) => sum + section.question_ids.length, 0);
                count.textContent = `${sections.length} 组${questionCount ? ` · ${questionCount} 题` : ''}`;
                count.hidden = false;
            }
        } else {
            editor.replaceChildren();
            if (count) count.hidden = true;
        }
        if (typeof window.syncPaperSplitLayout === 'function') window.syncPaperSplitLayout();
    }

    function customSectionSelectHtml(qid) {
        if (!window.PaperStore.meta || window.PaperStore.meta.paper_type !== 'physics_custom') return '';
        const sections = normalizeCustomSections(window.PaperStore.meta.custom_sections);
        if (!sections.length) return '';
        const section = sections.find(item => item.question_ids.includes(Number(qid)));
        return `<label class="paper-custom-group-pick"><span>分组</span><select aria-label="题目归入知识点分组" onchange="window.assignCustomPaperQuestion(${Number(qid)}, this.value)">
            <option value="">未分组</option>
            ${sections.map(item => `<option value="${escapeHtml(item.id)}" ${section && section.id === item.id ? 'selected' : ''}>${escapeHtml(item.title)}</option>`).join('')}
        </select></label>`;
    }

    window.addCustomPaperSection = function () {
        ensureCustomSection();
        window.PaperStore.meta.custom_sections.push({id: `section-${Date.now()}`, title: '知识点分组', question_ids: []});
        saveMetaToStorage();
        renderPart2FilterSection();
    };
    window.renameCustomPaperSection = function (id, title) {
        ensureCustomSection();
        const section = window.PaperStore.meta.custom_sections.find(item => item.id === id);
        if (section) section.title = String(title || '').trim() || '知识点分组';
        saveMetaToStorage();
        window.renderPaperCanvas();
    };
    window.deleteCustomPaperSection = function (id) {
        const sections = window.PaperStore.meta.custom_sections || [];
        if (sections.length <= 1) return;
        window.PaperStore.meta.custom_sections = sections.filter(section => section.id !== id);
        saveMetaToStorage();
        renderPart2FilterSection();
        window.renderPaperCanvas();
    };
    window.toggleCustomPaperSection = function (id) {
        const section = (window.PaperStore.meta.custom_sections || []).find(item => item.id === id);
        if (!section) return;
        section.collapsed = !section.collapsed;
        saveMetaToStorage();
        renderPart2FilterSection();
    };
    window.assignCustomPaperQuestion = function (qid, sectionId) {
        ensureCustomSection();
        const id = Number(qid);
        window.PaperStore.meta.custom_sections = window.PaperStore.meta.custom_sections.map(section => ({
            ...section,
            question_ids: section.question_ids.filter(value => Number(value) !== id)
        }));
        const target = window.PaperStore.meta.custom_sections.find(section => section.id === sectionId);
        if (target) target.question_ids.push(id);
        saveMetaToStorage();
        renderPart2FilterSection();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };
    window.removeCustomPaperQuestion = function (qid) {
        window.assignCustomPaperQuestion(qid, '');
    };
    window.moveCustomPaperQuestion = function (sectionId, qid, direction) {
        const section = (window.PaperStore.meta.custom_sections || []).find(item => item.id === sectionId);
        if (!section) return;
        const index = section.question_ids.findIndex(value => Number(value) === Number(qid));
        const target = index + direction;
        if (index < 0 || target < 0 || target >= section.question_ids.length) return;
        [section.question_ids[index], section.question_ids[target]] = [section.question_ids[target], section.question_ids[index]];
        saveMetaToStorage();
        renderPart2FilterSection();
        window.renderPaperCanvas();
    };
    window.dropCustomPaperSection = function (event, sectionId) {
        event.preventDefault();
        event.currentTarget.classList.remove('is-over');
        const draggedSectionId = event.dataTransfer.getData('application/x-qsmith-section');
        if (draggedSectionId && draggedSectionId !== sectionId) {
            const sections = window.PaperStore.meta.custom_sections || [];
            const from = sections.findIndex(section => section.id === draggedSectionId);
            const to = sections.findIndex(section => section.id === sectionId);
            if (from >= 0 && to >= 0) {
                const [moved] = sections.splice(from, 1);
                sections.splice(to, 0, moved);
                saveMetaToStorage();
                renderPart2FilterSection();
                window.renderPaperCanvas();
            }
            return;
        }
        const qid = event.dataTransfer.getData('application/x-qsmith-question')
            || event.dataTransfer.getData('text/plain');
        if (qid) window.assignCustomPaperQuestion(parseInt(qid, 10), sectionId);
    };

    let customQuestionDrag = null;

    function finishCustomQuestionDrag(event) {
        const drag = customQuestionDrag;
        if (!drag) return;
        customQuestionDrag = null;
        window.removeEventListener('pointermove', moveCustomQuestionDrag);
        window.removeEventListener('pointerup', finishCustomQuestionDrag);
        window.removeEventListener('pointercancel', finishCustomQuestionDrag);
        drag.ghost.remove();
        document.querySelectorAll('[data-custom-section].is-over').forEach(node => node.classList.remove('is-over'));
        if (!drag.moved) return;
        const target = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-custom-section]');
        if (target) {
            window.assignCustomPaperQuestion(drag.qid, target.dataset.customSection);
            if (window.showToast) window.showToast('题目已放入知识点分组。', 'success');
        }
    }

    function moveCustomQuestionDrag(event) {
        const drag = customQuestionDrag;
        if (!drag) return;
        if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 6) return;
        drag.moved = true;
        event.preventDefault();
        drag.ghost.style.left = `${event.clientX + 12}px`;
        drag.ghost.style.top = `${event.clientY + 12}px`;
        const target = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-custom-section]');
        document.querySelectorAll('[data-custom-section].is-over').forEach(node => {
            if (node !== target) node.classList.remove('is-over');
        });
        if (target) target.classList.add('is-over');
        const editor = document.querySelector('.custom-section-editor');
        let scroller = editor && editor.parentElement;
        while (scroller && scroller !== document.body) {
            const style = window.getComputedStyle(scroller);
            if (/(auto|scroll)/.test(style.overflowY || '')) break;
            scroller = scroller.parentElement;
        }
        if (scroller && scroller !== document.body) {
            if (event.clientY < 72) scroller.scrollTop -= 16;
            else if (event.clientY > window.innerHeight - 72) scroller.scrollTop += 16;
        }
    }

    window.beginCustomQuestionDrag = function (event, qid) {
        if (event.pointerType === 'mouse' && event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        if (customQuestionDrag) finishCustomQuestionDrag(event);
        const question = window.PaperStore.questionsMap[Number(qid)];
        const ghost = document.createElement('div');
        ghost.className = 'custom-question-drag-ghost';
        ghost.textContent = `#${question && question.seq_num !== undefined ? question.seq_num : qid}  拖到知识点分组`;
        document.body.appendChild(ghost);
        ghost.style.left = `${event.clientX + 12}px`;
        ghost.style.top = `${event.clientY + 12}px`;
        customQuestionDrag = {
            qid: Number(qid),
            startX: event.clientX,
            startY: event.clientY,
            moved: false,
            ghost,
        };
        window.addEventListener('pointermove', moveCustomQuestionDrag, { passive: false });
        window.addEventListener('pointerup', finishCustomQuestionDrag);
        window.addEventListener('pointercancel', finishCustomQuestionDrag);
    };

    async function ensureProvinceGroups() {
        if (!isCnPhysicsCourse()) return;
        if (window.PaperStore.provinceGroupsLoaded) return;
        window.PaperStore.provinceGroupsLoaded = true;
        try {
            const response = await fetch('/api/courses/cn_hs_physics/groups', { cache: 'no-store' });
            const data = await response.json();
            if (!response.ok || !Array.isArray(data.groups)) {
                throw new Error(data.detail || data.message || '省份组加载失败');
            }
            window.PaperStore.provinceGroups = data.groups;
        } catch (error) {
            window.PaperStore.provinceGroupsLoaded = false;
            window.PaperStore.provinceGroupsError = error.message || '省份组加载失败';
        }
        renderPart2FilterSection();
    }

    function provinceGroupSelectHtml(meta) {
        if (!isCnPhysicsCourse()) return '';
        const groups = window.PaperStore.provinceGroups || [];
        const error = window.PaperStore.provinceGroupsError;
        const options = ['<option value="">不指定省份组（仅按课程目录）</option>'].concat(
            groups.map(group => `<option value="${escapeHtml(group.id)}" ${meta.province_group_id === group.id ? 'selected' : ''}>${escapeHtml(group.name)}${group.status === 'provisional' ? '（临时基线）' : ''}</option>`)
        ).join('');
        return `<label>物理省份组<select id="paperProvinceGroup" onchange="updatePaperMeta('province_group_id', this.value)" class="glass-select">${options}</select>${error ? `<span class="text-xs text-rose-500">${escapeHtml(error)}</span>` : ''}</label>`;
    }

    // Load State from LocalStorage
    function loadStateFromStorage() {
        try {
            const rawCart = localStorage.getItem(STORAGE_KEY_CART);
            if (rawCart) {
                window.PaperStore.cart = JSON.parse(rawCart);
            }
        } catch (e) {
            window.PaperStore.cart = [];
        }

        try {
            const rawMeta = localStorage.getItem(STORAGE_KEY_META);
            if (rawMeta) {
                window.PaperStore.meta = Object.assign({}, window.PaperStore.meta, JSON.parse(rawMeta));
            }
        } catch (e) { }

    }

    function saveCartToStorage() {
        try {
            if (window.PaperStore.cart.length === 0) {
                localStorage.removeItem(STORAGE_KEY_CART);
            } else {
                localStorage.setItem(STORAGE_KEY_CART, JSON.stringify(window.PaperStore.cart));
            }
        } catch (e) { }
        const loadState = window.PaperStore.cartQuestionLoad;
        if (loadState) {
            const cartIds = new Set(window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0));
            const missingIds = getMissingCartQuestionIds();
            loadState.missingIds = missingIds;
            loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            loadState.failedIds = (loadState.failedIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            if (missingIds.length === 0
                    && loadState.confirmedMissingIds.length === 0
                    && loadState.failedIds.length === 0) {
                loadState.error = '';
                if (!cartQuestionsLoadPromise) loadState.loading = false;
            } else if (loadState.confirmedMissingIds.length > 0
                    || loadState.failedIds.length > 0) {
                loadState.error = buildCartQuestionLoadError(
                    loadState.confirmedMissingIds,
                    loadState.failedIds
                );
            }
        }
        updateCartBadges();
        if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
    }

    function saveMetaToStorage() {
        try {
            localStorage.setItem(STORAGE_KEY_META, JSON.stringify(window.PaperStore.meta));
        } catch (e) { }
    }

    function paperAgentScopeKey() {
        const active = window.QSmithCourse && window.QSmithCourse.active;
        const courseId = (active && active.courseId) || document.body.dataset.courseId || '';
        const curriculumId = (active && active.curriculumId) || window.activeCurriculumVersion || '';
        return courseId && curriculumId ? `${courseId}:${curriculumId}` : '';
    }

    function clearPaperAiMetadata() {
        const meta = window.PaperStore.meta;
        delete meta.ai_analysis;
        delete meta.ai_model_used;
        delete meta.ai_selection_summary;
        delete meta.ai_reference_profile;
    }

    function normalizePaperAgentMessages(value) {
        if (!Array.isArray(value)) return [];
        return value.filter(message => message && typeof message === 'object'
            && (message.role === 'user' || message.role === 'assistant')
            && typeof message.content === 'string'
            && message.content.trim()
            && !message.pending)
            .slice(-PAPER_AGENT_MESSAGE_LIMIT)
            .map(message => ({
                id: String(message.id || ''),
                role: message.role,
                content: message.content.trim().slice(0, 8000),
                at: typeof message.at === 'number' ? message.at : Date.now(),
                error: Boolean(message.error),
                retryText: typeof message.retryText === 'string' ? message.retryText.slice(0, 4000) : '',
                plan: message.plan && typeof message.plan === 'object' ? message.plan : null,
                warnings: Array.isArray(message.warnings)
                    ? message.warnings.filter(item => typeof item === 'string').slice(0, 20)
                    : []
            }));
    }

    function loadPaperAgentConversation() {
        try {
            const raw = JSON.parse(localStorage.getItem(STORAGE_KEY_AGENT_CONVERSATION) || 'null');
            if (!raw || typeof raw !== 'object') return;
            const scopeKey = paperAgentScopeKey();
            if (raw.scopeKey && scopeKey && raw.scopeKey !== scopeKey) return;
            window.PaperStore.agentMessages = normalizePaperAgentMessages(raw.messages);
            window.PaperStore.agentScopeKey = typeof raw.scopeKey === 'string'
                ? raw.scopeKey : scopeKey;
        } catch (error) {
            window.PaperStore.agentMessages = [];
        }
    }

    function savePaperAgentConversation() {
        try {
            const store = window.PaperStore;
            const messages = normalizePaperAgentMessages(store.agentMessages)
                .slice(-PAPER_AGENT_MESSAGE_LIMIT);
            store.agentMessages = messages;
            store.agentScopeKey = store.agentScopeKey || paperAgentScopeKey();
            if (!messages.length) {
                localStorage.removeItem(STORAGE_KEY_AGENT_CONVERSATION);
                return;
            }
            localStorage.setItem(STORAGE_KEY_AGENT_CONVERSATION, JSON.stringify({
                scopeKey: store.agentScopeKey,
                messages
            }));
        } catch (error) { }
    }

    function resetPaperAgentConversation() {
        cancelPaperAgentRequest();
        const store = window.PaperStore;
        store.agentMessages = [];
        store.agentScopeKey = paperAgentScopeKey();
        clearPaperAiMetadata();
        saveMetaToStorage();
        savePaperAgentConversation();
        if (typeof window.renderPaperAgentConversation === 'function') {
            window.renderPaperAgentConversation();
        }
    }

    function ensurePaperAgentConversationScope() {
        const scopeKey = paperAgentScopeKey();
        const store = window.PaperStore;
        if (scopeKey && store.agentScopeKey && store.agentScopeKey !== scopeKey) {
            cancelPaperAgentRequest();
            store.agentMessages = [];
            clearPaperAiMetadata();
            saveMetaToStorage();
            savePaperAgentConversation();
        }
        if (scopeKey) store.agentScopeKey = scopeKey;
    }

    function getQuestionFigAlign(q) {
        const defaultAlign = (window.PaperStore.meta.paper_type === 'quiz') ? 'bottom_right' : 'right';
        if (!q) return defaultAlign;
        if (q.custom_figure_align) return q.custom_figure_align;
        if (q.figure_align_custom && ['right', 'bottom_left', 'center', 'bottom_right'].includes(q.figure_align)) {
            return q.figure_align;
        }
        if (q.figure_align && q.figure_align !== 'right') return q.figure_align;
        return defaultAlign;
    }

    function hasCachedPaperAnswer(qid) {
        return Object.prototype.hasOwnProperty.call(window.PaperStore.answerCache, qid);
    }

    function seedPaperAnswerCache(q) {
        if (!q || !q.id || typeof q.answer_markdown !== 'string') return;
        window.PaperStore.answerCache[q.id] = q.answer_markdown;
        q.has_answer = Boolean(q.answer_markdown.trim());
    }

    let paperAnswerRevision = 0;
    function getPaperReferenceRefreshIds() {
        const ids = new Set(window.PaperStore.expandedAnswerIds);
        if (window.PaperStore.activeWorkspace === 'paper') {
            const visible = window.PaperStore.bankQuestions.concat(window.PaperStore.cart
                .map(item => window.PaperStore.questionsMap[item.id]).filter(Boolean));
            visible.forEach(question => {
                if ((question.question_references || []).some(item => item.field === 'content')) ids.add(question.id);
            });
        }
        return ids;
    }
    function refreshExpandedPaperReferences() {
        paperAnswerRevision += 1;
        Array.from(getPaperReferenceRefreshIds()).forEach(qid => loadPaperQuestionAnswer(qid, true));
    }
    window.addEventListener('focus', refreshExpandedPaperReferences);
    window.addEventListener('qsmith-question-mutated', refreshExpandedPaperReferences);

    async function loadPaperQuestionAnswer(qid, refresh = false) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        if (window.PaperStore.answerLoadingIds.has(qid)) {
            updatePaperQuestionAnswer(qid);
            return;
        }

        const q = window.PaperStore.questionsMap[qid];
        if (q) seedPaperAnswerCache(q);
        if (hasCachedPaperAnswer(qid) && !refresh) {
            updatePaperQuestionAnswer(qid);
            return;
        }

        window.PaperStore.answerLoadingIds.add(qid);
        const requestRevision = paperAnswerRevision;
        delete window.PaperStore.answerErrors[qid];
        updatePaperQuestionAnswer(qid);

        try {
            const response = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery(`/api/questions/${qid}`)
                : `/api/questions/${qid}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const detail = await response.json();
            if (requestRevision !== paperAnswerRevision
                    || (detail.id != null && Number(detail.id) !== qid)) return;
            const answer = typeof detail.answer_markdown === 'string'
                ? detail.answer_markdown
                : '';
            window.PaperStore.answerCache[qid] = answer;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            if (currentQuestion) {
                const oldContentReferences = JSON.stringify((currentQuestion.question_references || [])
                    .filter(item => item.field === 'content'));
                currentQuestion.answer_markdown = answer;
                currentQuestion.question_references = Array.isArray(detail.question_references)
                    ? detail.question_references : [];
                if (typeof detail.content === 'string' && detail.content !== currentQuestion.content) {
                    // A reference refresh cannot overwrite the visible stem.
                    currentQuestion.question_references = currentQuestion.question_references
                        .filter(item => item.field !== 'content');
                }
                currentQuestion.has_answer = Boolean(answer.trim());
                if (oldContentReferences !== JSON.stringify(currentQuestion.question_references.filter(item => item.field === 'content'))) {
                    refreshPaperQuestionReferenceStem(currentQuestion);
                }
            }
        } catch (error) {
            console.error('Load paper question answer error:', error);
            window.PaperStore.answerErrors[qid] = '答案加载失败，请重试。';
        } finally {
            window.PaperStore.answerLoadingIds.delete(qid);
            updatePaperQuestionAnswer(qid);
            if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
            if (requestRevision !== paperAnswerRevision && getPaperReferenceRefreshIds().has(qid)) {
                loadPaperQuestionAnswer(qid, true);
            }
        }
    }

    window.togglePaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        if (window.PaperStore.expandedAnswerIds.has(qid)) {
            window.PaperStore.expandedAnswerIds.delete(qid);
            updatePaperQuestionAnswer(qid);
            return;
        }

        window.PaperStore.expandedAnswerIds.add(qid);
        const question = window.PaperStore.questionsMap[qid];
        const references = question && question.question_references;
        loadPaperQuestionAnswer(qid, !Array.isArray(references) || references.length > 0);
    };

    window.retryPaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        delete window.PaperStore.answerErrors[qid];
        delete window.PaperStore.answerCache[qid];
        loadPaperQuestionAnswer(qid);
    };

    window.collapseAllPaperAnswers = function () {
        const expandedIds = Array.from(window.PaperStore.expandedAnswerIds);
        window.PaperStore.expandedAnswerIds.clear();
        expandedIds.forEach(updatePaperQuestionAnswer);
    };

    // Public Cart Helper Functions
    window.isInCart = function (qid) {
        qid = parseInt(qid, 10);
        return window.PaperStore.cart.some(item => item.id === qid);
    };

    function defaultQuestionScore(question) {
        return question?.question_type === 'detailed_answer' ? 12 : 5;
    }

    window.addToCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (!window.isInCart(qid)) {
            const q = window.PaperStore.questionsMap[qid];
            if (!score) score = defaultQuestionScore(q);
            window.PaperStore.cart.push({ id: qid, score: parseInt(score, 10) || 5 });
            saveCartToStorage();
            const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
            if (window.showToast) window.showToast(`已将题目 #${seqNum} 加入试卷`, 'success');
            
            if (window.PaperStore.activeWorkspace === 'paper') {
                renderPart3QuestionStream();
                window.renderPaperCanvas();
            }
        }
    };

    window.removeFromCart = function (qid) {
        qid = parseInt(qid, 10);
        window.PaperStore.cart = window.PaperStore.cart.filter(item => item.id !== qid);
        saveCartToStorage();
        if (window.PaperStore.activeWorkspace === 'paper') {
            renderPart3QuestionStream();
            window.renderPaperCanvas();
        }
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`已将题目 #${seqNum} 移出试卷`, 'info');
    };

    window.toggleCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (window.isInCart(qid)) {
            window.removeFromCart(qid);
        } else {
            window.addToCart(qid, score);
        }
    };

    window.clearCart = function () {
        if (confirm('确定要清空已加入试卷的所有题目吗？')) {
            window.PaperStore.cart = [];
            saveCartToStorage();
            resetPaperAgentConversation();
            if (window.PaperStore.activeWorkspace === 'paper') {
                renderPart3QuestionStream();
                window.renderPaperCanvas();
            }
            if (window.showToast) window.showToast('已清空试卷题目', 'info');
        }
    };

    function updateCartBadges() {
        renderBankBasket();
        const count = window.PaperStore.cart.length;
        const badges = document.querySelectorAll('.paper-cart-badge');
        badges.forEach(b => {
            b.textContent = `${count}题`;
            b.setAttribute('aria-label', `当前试卷已选 ${count} 道题`);
            b.setAttribute('data-tooltip', `当前正在编排的试卷已选 ${count} 道题`);
            if (count > 0) {
                b.classList.remove('hidden');
            } else {
                b.classList.add('hidden');
            }
        });
    }

    function cartStatistics(cart, unavailable = new Set()) {
        const valid = cart.filter(item => !unavailable.has(item.id)
            && window.PaperStore.questionsMap[item.id]?.content?.trim());
        const counts = [0, 0, 0, 0];
        let totalScore = 0;
        for (const item of valid) {
            const tier = ClassificationReview.tierOf(window.PaperStore.questionsMap[item.id]);
            if (tier) counts[tier - 1]++;
            totalScore += cartScore(item);
        }
        return {totalScore, totalCount: valid.length, counts};
    }

    function cartScore(item) {
        const score = parseInt(item.score, 10);
        return Number.isFinite(score) ? score : 5;
    }

    window.syncBankCartButtons = function () {
        const selected = new Set(window.PaperStore.cart.map(item => item.id));
        document.querySelectorAll('.bank-cart-toggle').forEach(button => {
            const active = selected.has(Number(button.dataset.questionId));
            button.setAttribute('aria-pressed', String(active));
            button.textContent = active ? '✓ 已选入' : '＋ 加入选题篮';
            button.title = active ? '移出选题篮' : '加入选题篮';
        });
    };

    function renderBankBasket() {
        const list = document.getElementById('bankBasketList');
        if (!list || document.body.dataset.workspace !== 'bank') return;
        window.syncBankCartButtons();
        const { cart, questionsMap, cartQuestionLoad } = window.PaperStore;
        const unavailable = new Set([...cartQuestionLoad.confirmedMissingIds, ...cartQuestionLoad.failedIds]);
        const {totalScore, totalCount, counts} = cartStatistics(cart, unavailable);
        document.getElementById('bankBasketCount').textContent = cart.length;
        document.getElementById('bankBasketScore').textContent = totalScore;
        document.getElementById('bankBasketClear').disabled = !cart.length;
        document.querySelectorAll('#bankBasket .basket-legend b').forEach((label, index) => {
            label.textContent = counts[index];
        });
        document.querySelectorAll('#bankBasket .basket-distribution span').forEach((bar, index) => {
            bar.style.flex = counts[index];
            bar.hidden = !counts[index];
        });
        list.innerHTML = cart.map((item, index) => {
            const question = unavailable.has(item.id) ? null : questionsMap[item.id];
            const label = question ? `#${question.seq_num ?? item.id} ${question.category_knowledge || question.category_chapter || getTypeText(question.question_type)}`
                : `#${item.id} ${unavailable.has(item.id) ? '暂不可用' : '加载中'}`;
            return `<li><span class="basket-number">${String(index + 1).padStart(2, '0')}</span>
                <span class="basket-question-title">${escapeHtml(label)}</span>
                <span class="basket-question-score">${cartScore(item)} 分</span>
                <button type="button" class="basket-remove" data-id="${Number(item.id)}" aria-label="移出第 ${index + 1} 题">×</button></li>`;
        }).join('');
        document.getElementById('bankBasketStatus').textContent = !cart.length ? '点击题卡上的「加入选题篮」开始选题'
            : unavailable.size ? '暂不可用的题目已保留，未计入总分和复杂度。'
            : totalCount < cart.length ? '分值和复杂度仅统计已载入且有题干的题目。' : '';
    }

    window.toggleBankCartItem = async function (question) {
        window.toggleCart(question.id, defaultQuestionScore(question));
        if (window.isInCart(question.id)) {
            await ensureCartQuestionsLoaded();
            renderBankBasket();
        }
    };

    window.refreshBankBasket = async function () {
        renderBankBasket();
        if (!window.PaperStore.cart.length) return;
        await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderBankBasket();
    };

    document.addEventListener('qsmith:course-changed', () => {
        if (document.body.dataset.workspace === 'bank') window.refreshBankBasket();
    });
    document.getElementById('bankBasketList')?.addEventListener('click', event => {
        const remove = event.target.closest('.basket-remove');
        if (remove) window.removeFromCart(remove.dataset.id);
    });
    document.getElementById('bankBasketToggle')?.addEventListener('click', event => {
        const expanded = document.getElementById('bankBasket').classList.toggle('is-expanded');
        event.currentTarget.setAttribute('aria-expanded', String(expanded));
        event.currentTarget.textContent = expanded ? '收起 ↓' : '展开 ↑';
    });

    window.setPaperMobilePane = function (pane) {
        const target = pane === 'preview' ? 'preview' : 'questions';
        if (target === 'preview' && window.matchMedia('(max-width: 960px)').matches) {
            setPaperFiltersOpen(false);
        }
        const body = document.querySelector('.paper-studio-body');
        body.dataset.mobilePane = target;
        body.closest('.paper-studio-frame').dataset.mobilePane = target;
        document.querySelectorAll('[data-paper-pane]').forEach(button => button.setAttribute('aria-selected', String(button.dataset.paperPane === target)));
        window.dispatchEvent(new Event('resize'));
    };

    function initPaperSplitResizer() {
        const workspaceBody = document.querySelector('.paper-studio-body');
        const library = document.querySelector('.paper-library-column');
        const groups = document.querySelector('.paper-groups-column');
        const preview = document.querySelector('.paper-preview-column');
        const resizer = document.getElementById('paperSplitResizer');
        const groupResizer = document.getElementById('paperGroupSplitResizer');
        if (!workspaceBody || !library || !groups || !preview || !resizer || !groupResizer) return;

        const minLibraryWidth = 260;
        const minGroupWidth = 210;
        const minPreviewWidth = 300;
        const defaultRatios = {library: 42, groups: 26, preview: 32};
        const defaultTwoColumnRatios = {library: 45, groups: 0, preview: 55};
        let ratios = {...defaultTwoColumnRatios};
        let layoutHasGroups = null;
        let isDragging = false;
        let activeResizer = null;

        function hasGroupColumn() {
            return workspaceBody.classList.contains('has-paper-groups') && !groups.hidden;
        }

        function availableWidth() {
            const splitterWidth = resizer.getBoundingClientRect().width
                + (hasGroupColumn() ? groupResizer.getBoundingClientRect().width : 0);
            return Math.max(1, workspaceBody.getBoundingClientRect().width - splitterWidth);
        }

        function clamp(value, min, max) {
            return Math.min(max, Math.max(min, value));
        }

        function applyRatios({ notify = false } = {}) {
            const total = ratios.library + ratios.groups + ratios.preview || 100;
            ratios = {
                library: ratios.library / total * 100,
                groups: ratios.groups / total * 100,
                preview: ratios.preview / total * 100
            };
            workspaceBody.style.setProperty('--paper-library-track', `${ratios.library}fr`);
            workspaceBody.style.setProperty('--paper-group-track', `${ratios.groups}fr`);
            workspaceBody.style.setProperty('--paper-preview-track', `${ratios.preview}fr`);
            resizer.setAttribute('aria-valuenow', String(Math.round(ratios.library)));
            const sideTotal = ratios.groups + ratios.preview;
            if (hasGroupColumn() && sideTotal > 0) {
                groupResizer.setAttribute('aria-valuenow', String(Math.round(ratios.groups / sideTotal * 100)));
                groupResizer.setAttribute('aria-valuetext',
                    `题目资源 ${Math.round(ratios.library)}%，分组编排 ${Math.round(ratios.groups)}%，试卷预览 ${Math.round(ratios.preview)}%`);
            }
            resizer.setAttribute('aria-valuetext', hasGroupColumn()
                ? `题目资源 ${Math.round(ratios.library)}%，分组编排 ${Math.round(ratios.groups)}%，试卷预览 ${Math.round(ratios.preview)}%`
                : `题目资源 ${Math.round(ratios.library)}%，试卷预览 ${Math.round(ratios.preview)}%`);
            if (notify) window.dispatchEvent(new Event('resize'));
        }

        function applyWidths(libraryWidth, groupWidth, previewWidth) {
            const available = availableWidth();
            ratios = {
                library: libraryWidth / available * 100,
                groups: groupWidth / available * 100,
                preview: previewWidth / available * 100
            };
            applyRatios();
        }

        function setPaperSplitRatio(value, { notify = false } = {}) {
            const available = availableWidth();
            const ratio = clamp(Number(value) || defaultTwoColumnRatios.library, 20, 70);
            const libraryWidth = clamp(
                available * ratio / 100,
                minLibraryWidth,
                Math.max(minLibraryWidth, available - minGroupWidth - minPreviewWidth)
            );
            if (!hasGroupColumn()) {
                ratios = {
                    library: libraryWidth / available * 100,
                    groups: 0,
                    preview: (available - libraryWidth) / available * 100
                };
            } else {
                const sideWidth = available - libraryWidth;
                const currentSide = ratios.groups + ratios.preview || (defaultRatios.groups + defaultRatios.preview);
                const groupShare = currentSide > 0 ? ratios.groups / currentSide : defaultRatios.groups / (defaultRatios.groups + defaultRatios.preview);
                const groupWidth = clamp(
                    sideWidth * groupShare,
                    Math.min(minGroupWidth, sideWidth),
                    Math.max(Math.min(minGroupWidth, sideWidth), sideWidth - minPreviewWidth)
                );
                ratios = {
                    library: libraryWidth / available * 100,
                    groups: groupWidth / available * 100,
                    preview: (sideWidth - groupWidth) / available * 100
                };
            }
            applyRatios({ notify });
            return ratios.library;
        }

        function updateFromPointer(clientX) {
            if (!activeResizer) return;
            const bodyRect = workspaceBody.getBoundingClientRect();
            const available = availableWidth();
            if (activeResizer === resizer) {
                const maxLibraryWidth = Math.max(
                    minLibraryWidth,
                    available - (hasGroupColumn() ? minGroupWidth + minPreviewWidth : minPreviewWidth)
                );
                const libraryWidth = clamp(clientX - bodyRect.left, minLibraryWidth, maxLibraryWidth);
                if (!hasGroupColumn()) {
                    applyWidths(libraryWidth, 0, available - libraryWidth);
                    return;
                }
                const sideWidth = available - libraryWidth;
                const currentSide = ratios.groups + ratios.preview || 1;
                const groupShare = ratios.groups / currentSide;
                const groupWidth = clamp(
                    sideWidth * groupShare,
                    Math.min(minGroupWidth, sideWidth),
                    Math.max(Math.min(minGroupWidth, sideWidth), sideWidth - minPreviewWidth)
                );
                applyWidths(libraryWidth, groupWidth, sideWidth - groupWidth);
                return;
            }
            if (!hasGroupColumn()) return;
            const libraryWidth = available * ratios.library / 100;
            const sideStart = bodyRect.left + libraryWidth + resizer.getBoundingClientRect().width;
            const sideWidth = available - libraryWidth;
            const groupWidth = clamp(
                clientX - sideStart,
                Math.min(minGroupWidth, sideWidth),
                Math.max(Math.min(minGroupWidth, sideWidth), sideWidth - minPreviewWidth)
            );
            applyWidths(libraryWidth, groupWidth, sideWidth - groupWidth);
        }

        function finishDragging(event) {
            if (!isDragging) return;
            isDragging = false;
            const dragged = activeResizer;
            activeResizer = null;
            if (dragged) dragged.classList.remove('is-dragging');
            document.body.style.cursor = '';
            document.body.classList.remove('select-none');
            if (event && dragged && dragged.hasPointerCapture && dragged.hasPointerCapture(event.pointerId)) {
                dragged.releasePointerCapture(event.pointerId);
            }
            window.dispatchEvent(new Event('resize'));
        }

        function beginDragging(dragged, event) {
            if (window.matchMedia('(max-width: 960px)').matches) return;
            event.preventDefault();
            isDragging = true;
            activeResizer = dragged;
            dragged.classList.add('is-dragging');
            document.body.style.cursor = 'col-resize';
            document.body.classList.add('select-none');
            if (dragged.setPointerCapture) dragged.setPointerCapture(event.pointerId);
            updateFromPointer(event.clientX);
        }

        function handleKeydown(dragged, event) {
            if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
            event.preventDefault();
            if (event.key === 'Home') {
                resetSplitLayout();
                return;
            }
            const delta = event.key === 'ArrowLeft' ? -2 : 2;
            if (dragged === resizer) {
                setPaperSplitRatio(ratios.library + delta, { notify: true });
                return;
            }
            if (!hasGroupColumn()) return;
            const available = availableWidth();
            const sideWidth = available - available * ratios.library / 100;
            const groupWidth = clamp(
                available * (ratios.groups + delta) / 100,
                Math.min(minGroupWidth, sideWidth),
                Math.max(Math.min(minGroupWidth, sideWidth), sideWidth - minPreviewWidth)
            );
            applyWidths(available * ratios.library / 100, groupWidth, sideWidth - groupWidth);
            window.dispatchEvent(new Event('resize'));
        }

        function handlePointerMove(event) {
            if (!isDragging) return;
            event.preventDefault();
            updateFromPointer(event.clientX);
        }

        function resetSplitLayout() {
            layoutHasGroups = hasGroupColumn();
            ratios = layoutHasGroups ? {...defaultRatios} : {...defaultTwoColumnRatios};
            applyRatios({ notify: true });
        }

        [resizer, groupResizer].forEach(dragged => {
            dragged.addEventListener('pointerdown', event => beginDragging(dragged, event));
            dragged.addEventListener('pointermove', handlePointerMove);
            dragged.addEventListener('pointerup', finishDragging);
            dragged.addEventListener('pointercancel', finishDragging);
            dragged.addEventListener('keydown', event => handleKeydown(dragged, event));
            dragged.addEventListener('dblclick', resetSplitLayout);
        });

        window.syncPaperSplitLayout = function () {
            const nextHasGroups = hasGroupColumn();
            if (nextHasGroups === layoutHasGroups) {
                applyRatios();
                return;
            }
            layoutHasGroups = nextHasGroups;
            ratios = nextHasGroups ? {...defaultRatios} : {...defaultTwoColumnRatios};
            applyRatios({ notify: true });
        };

        window.resetPaperSplitLayout = resetSplitLayout;
        window.setPaperSplitRatio = setPaperSplitRatio;
        window.syncPaperSplitLayout();
    }

    function paperFilterCount() {
        const f = window.PaperStore.filters;
        const points = KnowledgePointState.filter('paper');
        return ['compulsory', 'chapter', 'knowledge', 'question_type', 'difficulty', 'exam_type', 'topic'].filter(key => f[key]).length
            + activePaperSearchRules().length + (f.sub_knowledge?.length ? 1 : 0)
            + (f.complexity_tiers?.length || 0) + (f.roles?.length || 0)
            + (points.knowledge_point_codes?.length || points.knowledge_point_unlabeled ? 1 : 0);
    }

    function refreshPaperFilterSummary() {
        const count = paperFilterCount();
        const collapsed = window.PaperStore.isFilterCollapsed;
        const label = document.getElementById('paperFilterToggleTxt');
        const button = document.getElementById('togglePaperFilterBtn');
        if (label) label.textContent = count ? `筛选 (${count})` : '筛选';
        if (button) button.setAttribute('aria-expanded', String(!collapsed));
        const summary = document.getElementById('paperFilterConditions');
        if (!summary) return;
        const rules = activePaperSearchRules();
        const f = window.PaperStore.filters;
        summary.hidden = !rules.length && !f.complexity_tiers?.length && !f.roles?.length;
        summary.replaceChildren();
        if (rules.length) {
            readQuestionSearchRows(document.getElementById('paperSearchRules')).forEach(({row, label, operator, keyword}) => {
                if (!keyword.trim()) return;
                const exclude = operator === 'exclude';
                const title = `${label}${exclude ? '排除' : '包含'}「${keyword.trim()}」`;
                summary.append(createQuestionFilterChip(title, () => row.querySelector('button').click(), exclude));
            });
        }
        const tierLabels = {1:'T1 保底基础', 2:'T2 常规通法', 3:'T3 综合变式', 4:'T4 压轴拔高', unknown:'复杂度未判定'};
        (f.complexity_tiers || []).forEach(value => summary.append(createQuestionFilterChip(
            tierLabels[value] || `复杂度 ${value}`,
            () => { f.complexity_tiers = f.complexity_tiers.filter(item => item !== value);
                const select = document.getElementById('paperFilterComplexity');
                if (select) Array.from(select.options).forEach(option => { if (option.value === value) option.selected = false; });
                reloadPaperFilterResults(true); }
        )));
        const goalLabels = {concept:'概念认知', basic:'基本功应用', combined:'综合强化'};
        (f.training_goals || []).forEach(value => summary.append(createQuestionFilterChip(
            goalLabels[value] || `训练目标 ${value}`,
            () => { f.training_goals = f.training_goals.filter(item => item !== value);
                const select = document.getElementById('paperFilterTrainingGoals');
                if (select) Array.from(select.options).forEach(option => { if (option.value === value) option.selected = false; });
                reloadPaperFilterResults(true); }
        )));
        const styleLabels = {standard:'常规', variation:'变式', unconventional:'非常规'};
        if (f.solution_style) {
            summary.append(createQuestionFilterChip(
                `解法：${styleLabels[f.solution_style] || f.solution_style}`,
                () => { f.solution_style = '';
                    const select = document.getElementById('paperFilterSolutionStyle');
                    if (select) select.value = '';
                    reloadPaperFilterResults(true); }
            ));
        }
        fitPaperFilterPopover();
    }

    function fitPaperFilterPopover() {
        fitQuestionFilterPopover('paperAdvancedFilters', 'paperWorkspaceSection', '.paper-library-column');
    }

    function setPaperFiltersOpen(open, restoreFocus = false) {
        if (window.PaperStore.isFilterCollapsed === !open) return;
        window.PaperStore.isFilterCollapsed = !open;
        const panel = document.getElementById('paperAdvancedFilters');
        if (panel) panel.hidden = !open;
        refreshPaperFilterSummary();
        if (open) panel?.focus({preventScroll: true});
        else {
            const picker = knowledgePointViews.get('paper');
            if (picker?.open) setKnowledgePointPickerOpen(picker, false);
            if (restoreFocus) document.getElementById('togglePaperFilterBtn')?.focus({preventScroll: true});
        }
    }

    window.togglePaperFilterBar = function () {
        const open = window.PaperStore.isFilterCollapsed;
        if (open) {
            window.syncPaperConfiguration('meta', false);
            window.syncPaperConfiguration('ai', false);
        }
        setPaperFiltersOpen(open, !open);
    };
    window.closePaperFilterPopover = function (restoreFocus = true) {
        setPaperFiltersOpen(false, restoreFocus);
    };
    bindQuestionFilterPopover('paperAdvancedFilters',
        '#paperAdvancedFilters, #togglePaperFilterBtn, #paperFilterConditions, #mb-kp-picker-paper',
        restoreFocus => setPaperFiltersOpen(false, restoreFocus), fitPaperFilterPopover);
    window.togglePaperConfiguration = function (kind) {
        const meta = kind === 'meta';
        const panel = document.getElementById(meta ? 'paperMetaDetails' : 'paperAiDetails');
        if (!panel) return;
        window.syncPaperConfiguration(kind, panel.hidden);
    };
    window.syncPaperConfiguration = function (kind, open) {
        const meta = kind === 'meta';
        if (open) {
            setPaperFiltersOpen(false);
            window.syncPaperConfiguration(meta ? 'ai' : 'meta', false);
        }
        window.PaperStore[meta ? 'isMetaExpanded' : 'isAiExpanded'] = open;
        const panel = document.getElementById(meta ? 'paperMetaDetails' : 'paperAiDetails');
        if (panel) panel.hidden = !open;
        document.getElementById(meta ? 'togglePaperMetaBtn' : 'togglePaperAiBtn')?.setAttribute('aria-expanded', String(open));
        if (!meta && open) {
            window.loadPaperReferenceExams();
            window.loadPaperBlueprints();
        }
    };
    window.clearPaperFilters = function () {
        Object.assign(window.PaperStore.filters, {compulsory:'', chapter:'', knowledge:'', sub_knowledge:[], sub_knowledge_mode:'any', question_type:'', difficulty:'', exam_type:'', topic:'', complexity_tiers:[], roles:[], roles_mode:'any', training_goals:[], training_goals_mode:'any', solution_style:''});
        window.PaperStore.keywordRules = [];
        KnowledgePointState.setFilter('paper', {knowledge_point_codes:[], knowledge_point_mode:'any', knowledge_point_role:'main',
            knowledge_point_status:'all', knowledge_point_unlabeled:false});
        renderPart2FilterSection();
        reloadPaperFilterResults(true);
    };
    window.onPaperMultiFilterChange = function (key, select) {
        if (!['complexity_tiers', 'roles', 'training_goals'].includes(key) || !select) return;
        window.PaperStore.filters[key] = Array.from(select.selectedOptions || [])
            .map(option => option.value).filter(Boolean);
        reloadPaperFilterResults(true);
    };
    let paperInventorySequence = 0;
    let paperInventoryKey = '';
    window.loadPaperFilterInventory = async function () {
        const store = window.PaperStore;
        const f = store.filters;
        const scope = {
            compulsory: f.compulsory || '', chapter: f.chapter || '',
            knowledge: f.knowledge || '', qtype: f.question_type || '',
            difficulty: f.difficulty || '', exam_type: f.exam_type || '',
            course_id: window.QSmithCourse?.active?.courseId || 'cn_hs_math',
            curriculum_id: window.QSmithCourse?.active?.curriculumId || null
        };
        const key = JSON.stringify(scope);
        if (key === paperInventoryKey) return;
        paperInventoryKey = key;
        const sequence = ++paperInventorySequence;
        const params = new URLSearchParams(Object.entries(scope).filter(([, value]) => value));
        if (window.QSmithCourse) window.QSmithCourse.appendTo(params);
        try {
            const response = await fetch(`/api/questions/inventory?${params.toString()}`);
            const data = await response.json();
            if (sequence !== paperInventorySequence || key !== paperInventoryKey) return;
            if (!response.ok) { paperInventoryKey = ''; return; }
            const counts = data.by_complexity_tier || {};
            const goalCounts = data.by_training_goal || {};
            const styleCounts = data.by_solution_style || {};
            const tierLabels = {1:'T1 保底基础', 2:'T2 常规通法', 3:'T3 综合变式',
                4:'T4 压轴拔高', unknown:'未判定'};
            const tierSelect = document.getElementById('paperFilterComplexity');
            if (tierSelect) Array.from(tierSelect.options).forEach(option => {
                const label = tierLabels[option.value] || option.value;
                const key = option.value === 'unknown' ? 'unknown' : `T${option.value}`;
                option.textContent = `${label}（${Number(counts[key] || 0)}）`;
            });
            const goalSelect = document.getElementById('paperFilterTrainingGoals');
            if (goalSelect) Array.from(goalSelect.options).forEach(option => {
                const count = Number(goalCounts[option.value] || 0);
                const label = option.textContent.replace(/（\d+）$/, '');
                option.textContent = `${label}（${count}）`;
            });
            const styleSelect = document.getElementById('paperFilterSolutionStyle');
            if (styleSelect) Array.from(styleSelect.options).forEach(option => {
                if (!option.value) return;
                const count = Number(styleCounts[option.value] || 0);
                const label = option.textContent.replace(/（\d+）$/, '');
                option.textContent = `${label}（${count}）`;
            });
        } catch (_) {
            // Counts are advisory. Search remains usable when the facet request fails.
            if (sequence === paperInventorySequence) paperInventoryKey = '';
        }
    };
    window.onPaperCurriculumChanged = function () {
        clearTimeout(filterDebounceTimer);
        cancelBankQuestionsFetch();
        const f = window.PaperStore.filters;
        Object.assign(f, {compulsory:'', chapter:'', knowledge:'', sub_knowledge:[], sub_knowledge_mode:'any', exam_type:'', topic:'', complexity_tiers:[], roles:[], roles_mode:'any', training_goals:[], training_goals_mode:'any', solution_style:''});
        const pagination = window.PaperStore.streamPagination.all;
        Object.assign(pagination, {page:1, total:null, totalPages:1, loading:false, error:'', retryPage:1});
        window.PaperStore.bankQuestions = [];
        resetPaperAgentConversation();
        renderPart2FilterSection();
        if (window.PaperStore.activeWorkspace === 'paper') window.renderPaperCanvas();
        fetchBankQuestions(1).then(shouldRender => { if (shouldRender) renderPart3QuestionStream(); });
    };

    // Move Question Order
    window.movePaperQuestion = function (index, direction) {
        const cart = window.PaperStore.cart;
        let newIndex = index;
        const previousSelectedPage = window.PaperStore.streamPagination.selected.page;
        if (direction === 'up' && index > 0) {
            const temp = cart[index];
            cart[index] = cart[index - 1];
            cart[index - 1] = temp;
            newIndex = index - 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        } else if (direction === 'down' && index < cart.length - 1) {
            const temp = cart[index];
            cart[index] = cart[index + 1];
            cart[index + 1] = temp;
            newIndex = index + 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        }
    };

    // Update Score
    window.updatePaperQuestionScore = function (qid, newScore) {
        qid = parseInt(qid, 10);
        newScore = parseInt(newScore, 10) || 5;
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (item) {
            item.score = newScore;
            saveCartToStorage();
            window.renderPaperCanvas();
        }
    };

    let bankQuestionsAbortController = null;
    let filterDebounceTimer = null;
    let bankQuestionsRequestSeq = 0;
    let cartQuestionsLoadPromise = null;
    const paperActionInFlight = new Set();

    function getPaperCartSignature() {
        return JSON.stringify({
            paper_type: (window.PaperStore.meta || {}).paper_type,
            section_order: normalizeSectionOrder((window.PaperStore.meta || {}).section_order),
            custom_sections: typeof normalizeCustomSections === 'function'
                ? normalizeCustomSections((window.PaperStore.meta || {}).custom_sections) : [],
            questions: window.PaperStore.cart.map(item => [
            parseInt(item.id, 10) || 0,
            parseInt(item.score, 10) || 0,
            item.solution_space === undefined ? null : String(item.solution_space)
        ])});
    }

    function beginPaperAction(actionKey, actionLabel) {
        if (paperActionInFlight.has(actionKey)) {
            if (window.showToast) window.showToast(`${actionLabel}正在进行，请稍候。`, 'info');
            return false;
        }
        paperActionInFlight.add(actionKey);
        return true;
    }

    function finishPaperAction(actionKey) {
        paperActionInFlight.delete(actionKey);
    }

    function isPaperCartSnapshotCurrent(expectedSignature, actionLabel) {
        if (getPaperCartSignature() === expectedSignature) return true;
        if (window.showToast) {
            window.showToast(`卷面题目已变化，本次${actionLabel}已停止，请重新操作。`, 'warning');
        }
        return false;
    }

    function clampPaperStreamPage(page, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        return Math.max(1, Math.min(parseInt(page, 10) || 1, safeTotalPages));
    }

    function getSelectedPaperTotalPages() {
        return Math.max(1, Math.ceil(window.PaperStore.cart.length / PAPER_STREAM_PAGE_SIZE));
    }

    function clampStoredPaperStreamPages() {
        const pagination = window.PaperStore.streamPagination;
        pagination.all.page = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
        pagination.selected.page = clampPaperStreamPage(
            pagination.selected.page,
            getSelectedPaperTotalPages()
        );
    }

    function cancelBankQuestionsFetch() {
        bankQuestionsRequestSeq += 1;
        if (bankQuestionsAbortController) {
            bankQuestionsAbortController.abort();
            bankQuestionsAbortController = null;
        }
        const pagination = window.PaperStore.streamPagination.all;
        pagination.loading = false;
    }

    function getMissingCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid && !window.PaperStore.questionsMap[qid])
        ));
    }

    function uniquePaperCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0)
        ));
    }

    function buildCartQuestionLoadError(confirmedMissingIds, failedIds) {
        const messages = [];
        if (confirmedMissingIds.length > 0) {
            messages.push(`有 ${confirmedMissingIds.length} 道已选题目已删除或不存在`);
        }
        if (failedIds.length > 0) {
            messages.push(`有 ${failedIds.length} 道已选题目暂未通过服务端核验`);
        }
        return messages.length > 0 ? `${messages.join('；')}。` : '';
    }

    async function ensureCartQuestionsLoaded(options = {}) {
        const revalidateAll = Boolean(options && options.revalidateAll);
        if (cartQuestionsLoadPromise) await cartQuestionsLoadPromise;

        const loadState = window.PaperStore.cartQuestionLoad;
        const cartIds = uniquePaperCartQuestionIds();
        const cartIdSet = new Set(cartIds);
        const missingIds = getMissingCartQuestionIds();
        const idsToLoad = revalidateAll ? cartIds : missingIds;
        const previousConfirmedMissingIds = (loadState.confirmedMissingIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));
        const previousFailedIds = (loadState.failedIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));

        if (cartIds.length === 0) {
            loadState.loading = false;
            loadState.error = '';
            loadState.missingIds = [];
            loadState.confirmedMissingIds = [];
            loadState.failedIds = [];
            clampStoredPaperStreamPages();
            return true;
        }

        if (idsToLoad.length === 0) {
            loadState.loading = false;
            loadState.missingIds = [];
            loadState.confirmedMissingIds = previousConfirmedMissingIds;
            loadState.failedIds = previousFailedIds;
            loadState.error = buildCartQuestionLoadError(
                previousConfirmedMissingIds,
                previousFailedIds
            );
            clampStoredPaperStreamPages();
            return previousConfirmedMissingIds.length === 0 && previousFailedIds.length === 0;
        }

        loadState.loading = true;
        loadState.error = '';
        loadState.missingIds = missingIds;
        const confirmedMissingIds = new Set(revalidateAll ? [] : previousConfirmedMissingIds);
        const failedIds = new Set(revalidateAll ? [] : previousFailedIds);
        const freshConfirmedMissingIds = new Set();
        const previouslyConfirmedIds = new Set(previousConfirmedMissingIds);
        idsToLoad.forEach(qid => {
            confirmedMissingIds.delete(qid);
            failedIds.delete(qid);
        });

        const activeLoadPromise = (async () => {
            for (let start = 0; start < idsToLoad.length; start += 50) {
                const batchIds = idsToLoad.slice(start, start + 50);
                const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
                try {
                    const params = new URLSearchParams({ ids: batchIds.join(',') });
                    if (window.QSmithCourse) window.QSmithCourse.appendTo(params);
                    const response = await fetch(`/api/paper/questions?${params.toString()}`);
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    const payload = await response.json();
                    if (!payload || payload.status !== 'success' || !Array.isArray(payload.data)) {
                        throw new Error('Invalid paper question response');
                    }
                    const returnedIds = new Set();
                    payload.data.forEach(question => {
                        const qid = parseInt(question && question.id, 10);
                        if (!qid || !batchIds.includes(qid)) return;
                        returnedIds.add(qid);
                        preserveNewerFigureLayout(question, protectedFigureLayouts);
                        window.PaperStore.questionsMap[qid] = question;
                        seedPaperAnswerCache(question);
                    });
                    batchIds.forEach(qid => {
                        failedIds.delete(qid);
                        if (returnedIds.has(qid)) {
                            confirmedMissingIds.delete(qid);
                        } else {
                            confirmedMissingIds.add(qid);
                            freshConfirmedMissingIds.add(qid);
                        }
                    });
                } catch (error) {
                    console.error('Load cart question batch error:', error);
                    batchIds.forEach(qid => {
                        if (previouslyConfirmedIds.has(qid)) {
                            confirmedMissingIds.add(qid);
                            failedIds.delete(qid);
                        } else {
                            confirmedMissingIds.delete(qid);
                            failedIds.add(qid);
                        }
                    });
                }
            }
        })();
        cartQuestionsLoadPromise = activeLoadPromise;

        try {
            await activeLoadPromise;
        } finally {
            if (cartQuestionsLoadPromise === activeLoadPromise) {
                cartQuestionsLoadPromise = null;
            }
        }
        const currentCartIds = new Set(uniquePaperCartQuestionIds());
        const confirmedCurrentIds = Array.from(confirmedMissingIds)
            .filter(qid => currentCartIds.has(qid));
        const failedCurrentIds = Array.from(failedIds)
            .filter(qid => currentCartIds.has(qid) && !confirmedMissingIds.has(qid));
        confirmedCurrentIds.forEach(qid => {
            delete window.PaperStore.questionsMap[qid];
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        const unresolvedIds = getMissingCartQuestionIds();
        loadState.loading = false;
        loadState.missingIds = unresolvedIds;
        loadState.confirmedMissingIds = confirmedCurrentIds;
        loadState.failedIds = failedCurrentIds;
        loadState.error = buildCartQuestionLoadError(confirmedCurrentIds, failedCurrentIds);
        clampStoredPaperStreamPages();
        if (options && typeof options.onConfirmedMissing === 'function') {
            options.onConfirmedMissing(Array.from(freshConfirmedMissingIds)
                .filter(qid => currentCartIds.has(qid)));
        }
        return unresolvedIds.length === 0
            && confirmedCurrentIds.length === 0
            && failedCurrentIds.length === 0;
    }

    async function ensurePaperCartReady(actionLabel, expectedSignature = null) {
        const complete = await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (expectedSignature !== null && !isPaperCartSnapshotCurrent(expectedSignature, actionLabel)) {
            return false;
        }
        if (!complete) {
            const message = window.PaperStore.cartQuestionLoad.error || '已选题目尚未完整加载。';
            if (window.showToast) {
                window.showToast(`${message} 暂不能${actionLabel}。`, 'error');
            }
        }
        return complete;
    }

    // Fetch one server-paginated page for the Question Bank Stream.
    async function fetchBankQuestions(requestedPage = null) {
        clearTimeout(filterDebounceTimer);
        const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
        const f = window.PaperStore.filters;
        const pagination = window.PaperStore.streamPagination.all;
        const targetPage = Math.max(1, parseInt(requestedPage, 10) || pagination.page || 1);
        const params = new URLSearchParams();
        if (f.compulsory) {
            params.append('compulsory', f.compulsory);
            params.append('category_compulsory', f.compulsory);
        }
        if (f.chapter) {
            params.append('chapter', f.chapter);
            params.append('category_chapter', f.chapter);
        }
        if (f.knowledge) {
            params.append('knowledge', f.knowledge);
            params.append('category_knowledge', f.knowledge);
        }
        if (f.question_type) {
            params.append('qtype', f.question_type);
            params.append('question_type', f.question_type);
        }
        if (f.difficulty) {
            params.append('difficulty', f.difficulty);
        }
        if (f.exam_type) {
            params.append('exam_type', f.exam_type);
        }
        if (f.topic) {
            params.append('topic', f.topic);
        }
        (f.sub_knowledge || []).forEach(path => params.append('sub_knowledge', JSON.stringify(path)));
        if ((f.sub_knowledge || []).length) {
            params.append('sub_knowledge_mode', f.sub_knowledge_mode || 'any');
        }
        if (f.keyword) {
            params.append('q', f.keyword);
            params.append('search', f.keyword);
        }
        activePaperSearchRules().forEach(rule => params.append('search_rule', JSON.stringify(rule)));
        params.set('page', String(targetPage));
        params.set('page_size', String(PAPER_STREAM_PAGE_SIZE));
        params.set('sort', 'desc');
        KnowledgePointState.appendParams(params, KnowledgePointState.filter('paper'));
        (f.complexity_tiers || []).forEach(value => params.append('complexity_tiers', value));
        (f.roles || []).forEach(value => params.append('roles', value));
        if ((f.roles || []).length) params.set('roles_mode', f.roles_mode || 'any');
        (f.training_goals || []).forEach(value => params.append('training_goals', value));
        if ((f.training_goals || []).length) params.set('training_goals_mode', f.training_goals_mode || 'any');
        if (f.solution_style) params.set('solution_style', f.solution_style);
        if (window.QSmithCourse) window.QSmithCourse.appendTo(params);

        const requestSeq = ++bankQuestionsRequestSeq;
        if (bankQuestionsAbortController) bankQuestionsAbortController.abort();
        const controller = new AbortController();
        bankQuestionsAbortController = controller;
        pagination.loading = true;
        pagination.error = '';
        pagination.retryPage = targetPage;
        if ((window.PaperStore.filters.tab || 'all') === 'all') {
            renderPart3QuestionStream();
        }

        try {
            const res = await fetch(`/api/questions?${params.toString()}`, {
                signal: controller.signal
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const payload = await res.json();
            if (requestSeq !== bankQuestionsRequestSeq) return false;
            if (payload && Array.isArray(payload.items)) {
                payload.items.forEach(q => preserveNewerFigureLayout(q, protectedFigureLayouts));
                window.PaperStore.bankQuestions = payload.items;
                pagination.total = Math.max(0, parseInt(payload.total, 10) || 0);
                pagination.totalPages = Math.max(1, parseInt(payload.total_pages, 10) || 1);
                pagination.page = clampPaperStreamPage(payload.page, pagination.totalPages);
                pagination.loading = false;
                pagination.error = '';
                payload.items.forEach(q => {
                    window.PaperStore.questionsMap[q.id] = q;
                });
                if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
                return true;
            }
            throw new Error('Invalid paginated question response');
        } catch (e) {
            if (e && e.name === 'AbortError') return false;
            console.error('Fetch bank questions error:', e);
            if (requestSeq === bankQuestionsRequestSeq) {
                pagination.loading = false;
                pagination.error = '题库加载失败，请检查服务状态后重试。';
                return true;
            }
        } finally {
            if (requestSeq === bankQuestionsRequestSeq) {
                bankQuestionsAbortController = null;
            }
        }
        return false;
    }

    // Render Full Paper Workspace (Part 2, Part 3, Part 4)
    window.renderPaperWorkspace = async function () {
        await ensureProvinceGroups();
        ensurePaperTypeForCourse();
        renderPart2FilterSection();
        await fetchBankQuestions();
        await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };

    function hasFixedPaperBlueprint(meta) {
        const type = meta && meta.paper_type;
        if (type === 'exam_19' || type === 'ap_exam' || type === 'physics_exam') {
            return true;
        }
        return Boolean(type === 'exam' && meta && meta.province_group_id);
    }

    function paperBlueprintBarHtml(meta) {
        const type = meta && meta.paper_type;
        const limit = escapeHtml(String(window.PaperStore.aiSelectionLimit || 10));
        let summary = '';
        let actionHtml = `<button type="button" class="paper-agent-template-btn" onclick="syncPaperConfiguration('meta', true)">切换模板</button>`;
        if (isCnPhysicsCourse() && (type === 'physics_exam' || (type === 'exam' && meta.province_group_id))) {
            const profiles = {
                group_northwest_2026: '西北联合卷 · 16题 / 100分（7单选×4 + 6多选×5 + 1实验10分 + 2计算32分）',
                group_northeast_2026: '东北联合卷 · 15题 / 100分（7单选×4 + 3多选×6 + 2实验22分 + 3解答32分）',
                group_shandong_2026: '山东卷 · 18题 / 100分（8单选×3 + 4多选×4 + 2实验18分 + 4计算42分）',
            };
            summary = profiles[meta.province_group_id]
                || '物理考试卷 · 15题 / 100分（7单选×4 + 3多选×6 + 2实验18分 + 3计算36分）';
            actionHtml = `<button type="button" class="paper-agent-template-btn" onclick="syncPaperConfiguration('meta', true)">更换模板/省份卷</button>`;
        } else if (type === 'exam_19') {
            summary = '19题高考卷 · 19题 / 150分（8单选×5 + 3多选×6 + 3填空×5 + 5解答77分）';
        } else if (type === 'ap_exam') {
            summary = 'AP 2027 仿真卷 · 46题（42选择 + 4自由作答，各占50%）';
        } else {
            const matched = paperTypeChoices().find(item => item.value === type);
            const name = (matched ? matched.label : '当前模板').replace(/（自定义题量）$/, '');
            summary = `${name}（无固定题量，默认 ${limit} 题）`;
            if (isCnPhysicsCourse()) {
                actionHtml = `<button type="button" class="paper-agent-template-btn" onclick="updatePaperMeta('paper_type', 'physics_exam')">切为100分考试卷</button>`;
            }
        }
        return `<div id="paperAgentBlueprintBar" class="paper-agent-blueprint"><span>当前模板：${escapeHtml(summary)}</span>${actionHtml}</div>`;
    }

    // Render Part 2: Config & 3-Level Cascade Filter Section
    function renderPart2FilterSection() {
        ensurePaperAgentConversationScope();
        const meta = window.PaperStore.meta;
        const f = window.PaperStore.filters;
        const hasTemplateQuestionCount = hasFixedPaperBlueprint(meta);
        const container = document.getElementById('paperFilterSection');
        if (!container) return;
        const focusId = container.contains(document.activeElement) ? document.activeElement.id : '';
        const filterScroll = document.getElementById('paperFilterScroll')?.scrollTop || 0;

        const tree = window.categoryTree || {};
        const metadata = window.systemMetadata || {};

        // 1. Build Compulsory Book options
        let bookOptions = `<option value="">-- 选择学段 --</option>`;
        Object.keys(tree).forEach(b => {
            bookOptions += `<option value="${escapeHtml(b)}" ${f.compulsory === b ? 'selected' : ''}>${escapeHtml(b)}</option>`;
        });

        // 2. Build Chapter options (Level 2)
        let chapterOptions = `<option value="">-- 先选学段 --</option>`;
        let isChapterDisabled = true;
        if (f.compulsory && tree[f.compulsory]) {
            isChapterDisabled = false;
            chapterOptions = `<option value="">-- 所有章节 --</option>`;
            Object.keys(tree[f.compulsory]).forEach(ch => {
                chapterOptions += `<option value="${escapeHtml(ch)}" ${f.chapter === ch ? 'selected' : ''}>${escapeHtml(ch)}</option>`;
            });
        }

        // 3. Build Knowledge options (Level 3)
        let knowledgeOptions = `<option value="">-- 先选章节 --</option>`;
        let isKnowledgeDisabled = true;
        if (f.compulsory && f.chapter && tree[f.compulsory] && tree[f.compulsory][f.chapter]) {
            isKnowledgeDisabled = false;
            knowledgeOptions = `<option value="">-- 所有小节/知识点 --</option>`;
            const knowList = tree[f.compulsory][f.chapter];
            if (Array.isArray(knowList)) {
                knowList.forEach(k => {
                    knowledgeOptions += `<option value="${escapeHtml(k)}" ${f.knowledge === k ? 'selected' : ''}>${escapeHtml(k)}</option>`;
                });
            }
        }

        // 4. Build Question Type options
        let qTypeOptions = `<option value="">全部题型</option>`;
        const qTypes = metadata.question_types || [
            { value: 'single_choice', label: '单选题' },
            { value: 'multi_choice', label: '多选题' },
            { value: 'fill_in_blank', label: '填空题' },
            { value: 'detailed_answer', label: '解答题' }
        ];
        qTypes.forEach(t => {
            qTypeOptions += `<option value="${escapeHtml(t.value)}" ${f.question_type === t.value ? 'selected' : ''}>${escapeHtml(t.label)}</option>`;
        });

        container.innerHTML = `
            <div class="question-filter-anchor">
                <div class="workspace-command-bar paper-command-bar">
                    <button type="button" id="togglePaperFilterBtn" class="glass-btn" onclick="togglePaperFilterBar()" aria-controls="paperAdvancedFilters" aria-expanded="${!window.PaperStore.isFilterCollapsed}"><i id="paperFilterToggleIcon" class="fa-solid fa-filter" aria-hidden="true"></i><span id="paperFilterToggleTxt">筛选</span></button>
                    <label class="workspace-search"><i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i><input id="paperFilterKeyword" type="search" aria-label="搜索组卷题库" value="${escapeHtml(f.keyword)}" placeholder="搜索题干、解析、来源或标签（#题号）…" class="glass-input"></label>
                    <button type="button" id="togglePaperMetaBtn" class="glass-btn" onclick="togglePaperConfiguration('meta')" aria-controls="paperMetaDetails" aria-expanded="${Boolean(window.PaperStore.isMetaExpanded)}">试卷信息</button>
                    <button type="button" id="togglePaperAiBtn" class="glass-btn" onclick="togglePaperConfiguration('ai')" aria-controls="paperAiDetails" aria-expanded="${Boolean(window.PaperStore.isAiExpanded)}"><i class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i> AI 选题</button>
                </div>
                <div id="paperFilterConditions" class="bank-filter-conditions paper-filter-conditions" role="group" aria-label="组卷关键词条件" hidden></div>
                <section id="paperAdvancedFilters" class="question-filter-popover" aria-labelledby="paperFilterHeading" tabindex="-1" ${window.PaperStore.isFilterCollapsed ? 'hidden' : ''}>
                    <header class="question-filter-popover-heading">
                        <h2 id="paperFilterHeading">筛选试题</h2>
                        <button type="button" id="clearPaperFiltersBtn" class="question-filter-action" onclick="clearPaperFilters()">清除筛选</button>
                        <button type="button" class="question-filter-action question-filter-dismiss" aria-label="关闭筛选" onclick="closePaperFilterPopover()"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
                    </header>
                    <div id="paperFilterScroll" class="workspace-filter-grid question-filter-scroll">
                        <div class="question-scope-filters" role="group" aria-label="题目范围">
                            <label>学段<select id="paperFilterCompulsory" class="glass-select" onchange="onPaperFilterChange('compulsory', this.value)">${bookOptions}</select></label>
                            <label>章节<select id="paperFilterChapter" class="glass-select" onchange="onPaperFilterChange('chapter', this.value)" ${isChapterDisabled ? 'disabled' : ''}>${chapterOptions}</select></label>
                            <label>小节<select id="paperFilterKnowledge" class="glass-select" onchange="onPaperFilterChange('knowledge', this.value)" ${isKnowledgeDisabled ? 'disabled' : ''}>${knowledgeOptions}</select></label>
                            <label>题型<select id="paperFilterType" class="glass-select" onchange="onPaperFilterChange('question_type', this.value)">${qTypeOptions}</select></label>
                            <label>真题类型<select id="paperFilterExamType" class="glass-select" onchange="onPaperFilterChange('exam_type', this.value)"><option value="">全部来源</option><option value="real_exam" ${f.exam_type === 'real_exam' ? 'selected' : ''}>真题</option><option value="practice" ${f.exam_type === 'practice' ? 'selected' : ''}>非真题</option><option value="unknown" ${f.exam_type === 'unknown' ? 'selected' : ''}>未判定</option></select></label>
                            <label>专题<input id="paperFilterTopic" list="questionTopicSuggestions" value="${escapeHtml(f.topic || '')}" class="glass-input" autocomplete="off" placeholder="专题、别名或近义说法" onchange="onPaperFilterChange('topic', this.value.trim())" onkeydown="if(event.key==='Enter'&&!event.isComposing){this.blur();}"></label>
                            <label>复杂度（多选）<select id="paperFilterComplexity" class="glass-select" multiple size="4" aria-label="复杂度多选，未选择表示全部" onchange="onPaperMultiFilterChange('complexity_tiers', this)"><option value="1" ${(f.complexity_tiers || []).includes('1') ? 'selected' : ''}>T1 保底基础</option><option value="2" ${(f.complexity_tiers || []).includes('2') ? 'selected' : ''}>T2 常规通法</option><option value="3" ${(f.complexity_tiers || []).includes('3') ? 'selected' : ''}>T3 综合变式</option><option value="4" ${(f.complexity_tiers || []).includes('4') ? 'selected' : ''}>T4 压轴拔高</option><option value="unknown" ${(f.complexity_tiers || []).includes('unknown') ? 'selected' : ''}>未判定</option></select></label>
                            <label>训练目标（多选）<select id="paperFilterTrainingGoals" class="glass-select" multiple size="3" aria-label="训练目标多选，未选择表示全部" onchange="onPaperMultiFilterChange('training_goals', this)"><option value="concept" ${(f.training_goals || []).includes('concept') ? 'selected' : ''}>概念认知</option><option value="basic" ${(f.training_goals || []).includes('basic') ? 'selected' : ''}>基本功应用</option><option value="combined" ${(f.training_goals || []).includes('combined') ? 'selected' : ''}>综合强化</option></select></label>
                            <label>目标组合<select class="glass-select" onchange="onPaperFilterChange('training_goals_mode', this.value)"><option value="any" ${f.training_goals_mode !== 'all' ? 'selected' : ''}>命中任一</option><option value="all" ${f.training_goals_mode === 'all' ? 'selected' : ''}>同时包含</option></select></label>
                            <label>解法常规性<select id="paperFilterSolutionStyle" class="glass-select" onchange="onPaperFilterChange('solution_style', this.value)"><option value="">全部</option><option value="standard" ${f.solution_style === 'standard' ? 'selected' : ''}>常规</option><option value="variation" ${f.solution_style === 'variation' ? 'selected' : ''}>变式</option><option value="unconventional" ${f.solution_style === 'unconventional' ? 'selected' : ''}>非常规</option></select></label>
                            <label>附加章节匹配<select id="paperSubKnowledgeMode" class="glass-select" onchange="onPaperFilterChange('sub_knowledge_mode', this.value)"><option value="any" ${f.sub_knowledge_mode !== 'all' ? 'selected' : ''}>命中任一</option><option value="all" ${f.sub_knowledge_mode === 'all' ? 'selected' : ''}>同时包含</option></select></label>
                            <details id="paperSubKnowledgePicker" class="sub-knowledge-picker">
                                <summary id="paperSubKnowledgeSummary" class="sub-knowledge-trigger">
                                    <span class="sub-knowledge-chips" aria-live="polite"></span>
                                    <span class="sub-knowledge-placeholder">添加附加章节…</span>
                                    <span class="sub-knowledge-trigger-end" aria-hidden="true"><i class="fa-solid fa-chevron-down"></i></span>
                                </summary>
                                <div class="sub-knowledge-popover">
                                    <div class="sub-knowledge-search-field">
                                        <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
                                        <input id="paperSubKnowledgeSearch" class="sub-knowledge-search" type="search" aria-label="搜索附加章节" placeholder="搜索章节或主题" oninput="searchSubKnowledgeOptions('paper', this.value)">
                                    </div>
                                    <div class="sub-knowledge-popover-head">
                                        <span>可选章节</span>
                                        <span id="paperSubKnowledgeCount" class="sub-knowledge-selected-count">已选 0</span>
                                    </div>
                                    <div id="paperSubKnowledgeOptions" class="sub-knowledge-options" aria-label="附加章节选项"></div>
                                </div>
                            </details>
                            <div id="paperKnowledgePointPicker" class="mb-knowledge-point-field"></div>
                        </div>
                        <div class="bank-keyword-filters" role="group" aria-labelledby="paperKeywordHeading">
                            <div class="bank-keyword-heading">
                                <div><h3 id="paperKeywordHeading">关键词条件</h3><p id="paperKeywordHint">手动和 AI 选题共用</p></div>
                                <button type="button" id="addPaperSearchRuleBtn" class="glass-btn bank-keyword-add" aria-controls="paperSearchRules" aria-describedby="paperKeywordHint"><i class="fa-solid fa-plus" aria-hidden="true"></i> 添加条件</button>
                            </div>
                            <div id="paperSearchRules" class="bank-keyword-rules"></div>
                            <p id="paperSearchRuleLimit" class="bank-keyword-limit" role="status" hidden>已添加 8 条条件，移除一条后可继续添加。</p>
                        </div>
                    </div>
                </section>
                <section id="paperMetaDetails" class="paper-configuration-panel paper-meta-details paper-control-section" aria-labelledby="togglePaperMetaBtn" ${window.PaperStore.isMetaExpanded ? '' : 'hidden'}>
                    <div class="workspace-filter-grid">
                        <label>主标题<input type="text" id="paperMetaTitle" value="${escapeHtml(meta.title)}" oninput="updatePaperMeta('title', this.value)" onchange="updatePaperMeta('title', this.value)" class="glass-input"></label>
                        <label>副标题 / 备注<input type="text" id="paperMetaSubtitle" value="${escapeHtml(meta.subtitle)}" oninput="updatePaperMeta('subtitle', this.value)" onchange="updatePaperMeta('subtitle', this.value)" class="glass-input"></label>
                        <label>试卷模板<select id="paperMetaType" onchange="updatePaperMeta('paper_type', this.value)" class="glass-select">${paperTypeSelectHtml(meta)}</select></label>
                        ${provinceGroupSelectHtml(meta)}
                    </div>
                </section>
                <section id="paperAiDetails" class="paper-configuration-panel paper-ai-details paper-control-section" aria-labelledby="togglePaperAiBtn" ${window.PaperStore.isAiExpanded ? '' : 'hidden'}>
                    <div class="paper-agent-heading">
                        <div><strong>组卷助手</strong><span>理解要求、检索题库，并直接修改右侧试卷</span></div>
                        <span class="paper-agent-scope-note">多轮对话</span>
                    </div>
                    ${paperBlueprintBarHtml(meta)}
                    <div id="paperAgentMessages" class="paper-agent-messages" role="log" aria-live="polite" aria-atomic="false" aria-relevant="additions text" aria-label="组卷对话"></div>
                    <div class="paper-ai-entry paper-agent-composer">
                        <textarea id="paperAiPromptInput" rows="2" maxlength="4000" aria-label="向组卷助手说明要求" oninput="window.PaperStore.aiSelectionPrompt = this.value" onkeydown="if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();sendPaperAgentMessage();}" class="glass-input" placeholder="例如：帮我组一份高二物理必修三和选修二第一章综合性练习试卷">${escapeHtml(window.PaperStore.aiSelectionPrompt || '')}</textarea>
                        <button type="button" id="paperAiSelectBtn" onclick="sendPaperAgentMessage()" aria-busy="${Boolean(window.PaperStore.agentBusy)}" ${window.PaperStore.agentBusy ? 'disabled' : ''} class="glass-btn-primary">${window.PaperStore.agentBusy ? '组卷中…' : '发送'}</button>
                    </div>
                    <details class="paper-agent-settings">
                        <summary>本次组卷设置</summary>
                        <div class="paper-ai-options">
                            ${hasTemplateQuestionCount ? '' : `<label>模板无固定题量时<input id="paperAiLimitInput" type="number" min="1" max="60" step="1" value="${escapeHtml(String(window.PaperStore.aiSelectionLimit))}" oninput="window.PaperStore.aiSelectionLimit = this.value" class="glass-input"></label>`}
                            <label>组卷方式<select id="paperAiBlueprint" onchange="updatePaperAiBlueprint(this.value)" class="glass-select"><option value="">自然语言选题（AI + 本地校验）</option></select></label>
                            <label>风格参考<select id="paperAiReferenceMode" onchange="updatePaperAiReferenceMode(this.value)" class="glass-select"><option value="recent_gaokao" ${window.PaperStore.aiReferenceMode === 'recent_gaokao' ? 'selected' : ''}>近年高考真题</option><option value="none" ${window.PaperStore.aiReferenceMode === 'none' ? 'selected' : ''}>按选题要求</option></select></label>
                            <label class="paper-ai-reference-field">参考试卷<select id="paperAiReferenceKey" onchange="window.PaperStore.aiReferenceKey = this.value" class="glass-select" ${window.PaperStore.aiReferenceMode === 'none' ? 'disabled' : ''}><option value="">自动参考近年真题</option></select></label>
                        </div>
                        <div class="paper-blueprint-actions">
                            <button type="button" id="paperBlueprintAssembleBtn" class="glass-btn-primary" onclick="triggerAiPaperSelect()" aria-busy="${Boolean(window.PaperStore.aiSelectionBusy)}" ${window.PaperStore.aiBlueprintId ? '' : 'hidden'} ${window.PaperStore.aiSelectionBusy ? 'disabled' : ''}>${window.PaperStore.aiSelectionBusy ? '正在组卷…' : '按配方离线组卷'}</button>
                            <button type="button" class="glass-btn" onclick="window.openPaperBlueprintEditor()">新建 / 编辑双向细目表</button>
                            <button type="button" id="paperBlueprintDeleteBtn" class="glass-btn" onclick="window.deletePaperBlueprint()" hidden>删除自定义配方</button>
                        </div>
                        <section id="paperBlueprintEditor" class="paper-blueprint-editor" aria-label="自定义试卷双向细目表" hidden></section>
                        <div class="paper-ai-reference-status"><span id="paperAiBlueprintStatus" role="status"></span><button type="button" id="paperAiBlueprintRetryBtn" onclick="loadPaperBlueprints(true)" class="glass-btn" hidden>重新加载蓝图</button></div>
                        <div class="paper-ai-reference-status"><span id="paperAiReferenceStatus" role="status"></span><button type="button" id="paperAiReferenceRetryBtn" onclick="loadPaperReferenceExams(true)" class="glass-btn" hidden>重新加载参考卷</button></div>
                    </details>
                    <p class="paper-ai-help">直接告诉助手要组什么卷，或继续要求加题、删题、换题；结果会直接写入当前试卷。现有关键词和筛选仍作为约束，自动参考相关课标要求。</p>
                </section>
            </div>`;
        const keywordInput = document.getElementById('paperFilterKeyword');
        bindQuestionSearchInput(keywordInput, immediate => window.onPaperFilterChange('keyword', keywordInput.value, immediate),
            suspendPaperSearch);
        mountPaperSearchRules();
        mountKnowledgePointPicker('paper', document.getElementById('paperKnowledgePointPicker'));
        if (typeof window.renderSubKnowledgeOptions === 'function') window.renderSubKnowledgeOptions('paper', f.sub_knowledge || []);
        renderPaperAiReferenceOptions();
        renderPaperBlueprintOptions();
        renderPaperAgentConversation();
        if (window.PaperStore.isAiExpanded) {
            window.loadPaperReferenceExams();
            window.loadPaperBlueprints();
        }
        window.loadPaperFilterInventory();
        refreshPaperFilterSummary();
        document.getElementById('paperFilterScroll').scrollTop = filterScroll;
        if (focusId) document.getElementById(focusId)?.focus({preventScroll: true});
        renderPaperGroupsColumn();
    }

    function mountPaperSearchRules() {
        const host = document.getElementById('paperSearchRules');
        const add = document.getElementById('addPaperSearchRuleBtn');
        const limit = document.getElementById('paperSearchRuleLimit');
        const updateControls = () => updateQuestionSearchRuleControls(host, add, limit);
        const commit = (immediate, reload) => {
            window.PaperStore.keywordRules = readQuestionSearchRows(host)
                .map(({field, operator, keyword}) => ({field, operator, keyword}));
            if (reload) reloadPaperFilterResults(immediate);
        };
        const remove = row => {
            const adjacent = row.nextElementSibling || row.previousElementSibling;
            const reload = Boolean(row.querySelector('input').value.trim());
            row.remove();
            updateControls();
            commit(true, reload);
            const target = window.PaperStore.isFilterCollapsed ? document.getElementById('togglePaperFilterBtn')
                : adjacent?.querySelector('input') || add;
            target.focus();
        };
        const append = rule => appendQuestionSearchRuleRow(host, rule, commit, suspendPaperSearch, remove);
        window.PaperStore.keywordRules.forEach(append);
        add.addEventListener('click', () => {
            if (host.children.length >= MAX_QUESTION_SEARCH_RULES) return;
            const input = append({field:'all', operator:'include', keyword:''});
            updateControls();
            commit(true, false);
            input.focus();
        });
        updateControls();
    }

    function suspendPaperSearch() {
        clearTimeout(filterDebounceTimer);
        cancelBankQuestionsFetch();
    }

    function reloadPaperFilterResults(immediate) {
        const allPagination = window.PaperStore.streamPagination.all;
        allPagination.page = 1;
        allPagination.total = null;
        allPagination.totalPages = 1;
        allPagination.error = '';
        allPagination.retryPage = 1;
        window.PaperStore.bankQuestions = [];
        suspendPaperSearch();
        refreshPaperFilterSummary();
        const load = async () => {
            if (await fetchBankQuestions(1)) renderPart3QuestionStream();
        };
        if (immediate) load();
        else {
            allPagination.loading = true;
            renderPart3QuestionStream();
            filterDebounceTimer = setTimeout(load, 300);
        }
    }

    window.onPaperFilterChange = function (key, value, immediate = key !== 'keyword') {
        const f = window.PaperStore.filters;
        f[key] = value;
        if (key === 'compulsory') {
            Object.assign(f, {chapter:'', knowledge:'', sub_knowledge:[]});
            renderPart2FilterSection();
        } else if (key === 'chapter') {
            Object.assign(f, {knowledge:'', sub_knowledge:[]});
            renderPart2FilterSection();
        } else if (key === 'knowledge') {
            f.sub_knowledge = [];
            if (typeof window.renderSubKnowledgeOptions === 'function') window.renderSubKnowledgeOptions('paper', []);
            renderKnowledgePointPicker('paper');
        }
        reloadPaperFilterResults(immediate);
        window.loadPaperFilterInventory();
    };

    function syncCanvasHeaderMeta(key, value) {
        const cleanVal = (value || '').trim();
        if (key === 'title') {
            const nodes = document.querySelectorAll('.canvas-meta-title');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaTitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        } else if (key === 'subtitle') {
            const nodes = document.querySelectorAll('.canvas-meta-subtitle');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaSubtitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        } else if (key === 'subject_label') {
            const label = paperSubjectLabel(window.PaperStore.meta);
            document.querySelectorAll('.canvas-meta-subject').forEach(node => {
                if (node !== document.activeElement) {
                    if (!label) {
                        node.innerHTML = '';
                    } else if (node.innerText !== label) {
                        node.innerText = label;
                    }
                } else if (!label && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
        }
    }

    window.updatePaperMeta = function (key, value) {
        if (key === 'paper_type'
                && !paperTypeChoices().some(item => item.value === value)) {
            if (window.showToast) window.showToast('当前课程不支持该试卷模板。', 'error');
            return;
        }
        window.PaperStore.meta[key] = value;
        if (key === 'paper_type') {
            const newDefault = value === 'exam_19' ? '0.0' : '7.0';
            window.PaperStore.meta.solution_space_default = newDefault;
            window.PaperStore.cart.forEach(item => {
                item.solution_space = newDefault;
            });
            saveCartToStorage();
            renderPart2FilterSection();
            renderPart3QuestionStream();
        } else if (key === 'province_group_id') {
            renderPart2FilterSection();
        }
        saveMetaToStorage();

        if (key === 'title' || key === 'subtitle' || key === 'subject_label') {
            syncCanvasHeaderMeta(key, value);
            if (typeof window.scheduleActiveA4Repagination === 'function') {
                window.scheduleActiveA4Repagination();
            }
        } else {
            window.renderPaperCanvas();
        }
    };

    // Reference metadata stays outside the paper body and is fetched only on demand.
    function renderPaperAiReferenceOptions() {
        const store = window.PaperStore;
        const select = document.getElementById('paperAiReferenceKey');
        if (select) {
            select.replaceChildren();
            const addOption = (value, text) => {
                const option = document.createElement('option');
                option.value = value;
                option.textContent = text;
                select.appendChild(option);
            };
            addOption('', '自动参考近年真题');
            store.aiReferenceExams.forEach(exam => {
                if (!exam || typeof exam.key !== 'string') return;
                addOption(exam.key, `${exam.title || exam.key}（${Number(exam.question_count) || 0}题${exam.completeness_note ? '，' + exam.completeness_note : ''}）`);
            });
            if (store.aiReferenceKey && !store.aiReferenceExams.some(exam => exam.key === store.aiReferenceKey)) {
                addOption(store.aiReferenceKey, '原参考卷（请重新加载核对）');
            }
            select.value = store.aiReferenceKey;
            select.disabled = store.aiReferenceMode === 'none' || store.aiReferenceLoading;
        }
        const status = document.getElementById('paperAiReferenceStatus');
        if (status) status.textContent = store.aiReferenceMode === 'none' ? '按当前选题要求与筛选选题。'
            : store.aiReferenceLoading ? '正在读取库中近年高考参考卷…'
            : store.aiReferenceError || (store.aiReferenceLoaded
                ? (store.aiReferenceExams.length ? `可参考 ${store.aiReferenceExams.length} 份库内真题，完整性以各卷说明为准。` : '库中未找到可用的近年高考参考卷，选题时会说明参考不足。')
                : '展开后读取库内真题参考。');
        const retry = document.getElementById('paperAiReferenceRetryBtn');
        if (retry) retry.hidden = store.aiReferenceMode === 'none' || !store.aiReferenceError || store.aiReferenceLoading;
    }

    function renderPaperBlueprintOptions() {
        const select = document.getElementById('paperAiBlueprint');
        if (!select) return;
        const store = window.PaperStore;
        const activeCourseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        const current = store.aiBlueprintCourseId === activeCourseId ? store.aiBlueprintId || '' : '';
        const options = ['<option value="">自然语言选题（AI + 本地校验）</option>']
            .concat((store.aiBlueprintCourseId === activeCourseId ? store.aiBlueprints : []).map(item =>
                `<option value="${escapeHtml(item.id)}" ${item.id === current ? 'selected' : ''}>${escapeHtml(item.title)}（${item.question_count}题）</option>`
            ));
        select.innerHTML = options.join('');
        select.value = (store.aiBlueprints || []).some(item => item.id === current) ? current : '';
        select.disabled = store.aiBlueprintLoadingCourseId === activeCourseId
            || store.aiBlueprintCourseId !== activeCourseId;
        const status = document.getElementById('paperAiBlueprintStatus');
        if (status) status.textContent = store.aiBlueprintError
            || (store.aiBlueprintLoadingCourseId === activeCourseId ? '正在读取当前课程蓝图…' : '');
        const retry = document.getElementById('paperAiBlueprintRetryBtn');
        if (retry) retry.hidden = !store.aiBlueprintError || store.aiBlueprintLoadingCourseId === activeCourseId;
        const limit = document.getElementById('paperAiLimitInput');
        if (limit) {
            const currentBlueprint = store.aiBlueprints.find(item => item.id === current);
            limit.disabled = Boolean(current && !currentBlueprint?.custom);
            limit.title = current && !currentBlueprint?.custom ? '内置蓝图的题位数量固定' : '';
        }
        const deleteButton = document.getElementById('paperBlueprintDeleteBtn');
        if (deleteButton) deleteButton.hidden = !store.aiBlueprints.some(item => item.id === current && item.custom);
        const assembleButton = document.getElementById('paperBlueprintAssembleBtn');
        if (assembleButton) assembleButton.hidden = !select.value;
    }

    const PAPER_BLUEPRINT_TYPES = [
        ['single_choice', '单选题'], ['multi_choice', '多选题'],
        ['fill_in_blank', '填空题'], ['detailed_answer', '解答题']
    ];
    const PAPER_BLUEPRINT_ROLES = [
        ['routine', '常规通法'], ['pitfall', '易错辨析'], ['synthesis', '综合融合'],
        ['novel_extension', '新情境拓展'], ['experiment', '实验探究']
    ];
    function paperBlueprintStorageKey(courseId) { return `qsmith_v4_custom_paper_blueprints_v1.${courseId}`; }
    function readPaperCustomBlueprints(courseId) {
        try {
            const value = JSON.parse(localStorage.getItem(paperBlueprintStorageKey(courseId)) || '[]');
            return Array.isArray(value) ? value.filter(item => item?.custom === true && item.blueprint?.course_id === courseId) : [];
        } catch (_) { return []; }
    }
    function savePaperCustomBlueprints(courseId, items) {
        localStorage.setItem(paperBlueprintStorageKey(courseId), JSON.stringify(items));
    }
    window.openPaperBlueprintEditor = function () {
        const editor = document.getElementById('paperBlueprintEditor');
        if (!editor) return;
        const details = editor.closest && editor.closest('details');
        if (details) details.open = true;
        const store = window.PaperStore;
        const courseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        const selected = store.aiBlueprints.find(item => item.id === store.aiBlueprintId && item.custom)?.blueprint;
        const blueprint = selected || {
            id: '', course_id: courseId, title: '', paper_type: 'exam_19', sections: [],
            role_minimums: {}, max_per_topic: 2
        };
        const matrix = Object.fromEntries(PAPER_BLUEPRINT_TYPES.map(([type]) => [type, [0, 0, 0, 0]]));
        const scores = Object.fromEntries(PAPER_BLUEPRINT_TYPES.map(([type]) => [type, type === 'detailed_answer' ? 12 : 5]));
        (blueprint.sections || []).forEach(section => (section.slots || []).forEach(slot => {
            const tierIndex = Number.isInteger(slot.target_tier) ? slot.target_tier - 1 : 0;
            const row = matrix[section.question_type];
            if (row) row[tierIndex] += 1;
        }));
        (blueprint.sections || []).forEach(section => { if (scores[section.question_type] && Number.isInteger(section.score)) scores[section.question_type] = section.score; });
        const roleMinimums = blueprint.role_minimums || {};
        editor.innerHTML = `<div class="paper-blueprint-editor-head"><h3>${selected ? '编辑自定义配方' : '新建自定义配方'}</h3><button type="button" class="glass-btn" onclick="window.closePaperBlueprintEditor()">收起</button></div>
            <label>配方名称<input id="paperBlueprintTitle" class="glass-input" maxlength="120" value="${escapeHtml(blueprint.title || '')}" placeholder="例如：月考基础与综合比例"></label>
            <div class="paper-blueprint-table-wrap"><table class="paper-blueprint-table"><thead><tr><th scope="col">题型</th><th scope="col">T1</th><th scope="col">T2</th><th scope="col">T3</th><th scope="col">T4</th><th scope="col">每题分值</th></tr></thead><tbody>
            ${PAPER_BLUEPRINT_TYPES.map(([type, label]) => `<tr><th scope="row">${label}</th>${matrix[type].map((count, index) => `<td><input type="number" min="0" max="100" data-blueprint-type="${type}" data-blueprint-tier="${index + 1}" aria-label="${label} T${index + 1}题数" value="${count}"></td>`).join('')}<td><input type="number" min="1" max="100" data-blueprint-score="${type}" aria-label="${label}每题分值" value="${scores[type]}"></td></tr>`).join('')}
            </tbody></table></div>
            <fieldset class="paper-blueprint-roles"><legend>最低教学角色数量</legend>${PAPER_BLUEPRINT_ROLES.map(([role, label]) => `<label>${label}<input type="number" min="0" max="100" data-blueprint-role="${role}" value="${Number(roleMinimums[role] || 0)}"></label>`).join('')}</fieldset>
            <label>同一专题最多选题<input id="paperBlueprintMaxTopic" type="number" min="1" max="100" value="${Number(blueprint.max_per_topic || 2)}"></label>
            <div class="paper-blueprint-editor-actions"><span id="paperBlueprintTotal" role="status"></span><button type="button" class="glass-btn-primary" onclick="window.savePaperBlueprintEditor('${escapeHtml(blueprint.id || '')}')">保存配方</button></div>`;
        editor.hidden = false;
        editor.querySelectorAll('input').forEach(input => input.addEventListener('input', () => {
            const total = Array.from(editor.querySelectorAll('[data-blueprint-type]')).reduce((sum, field) => sum + Math.max(0, Number(field.value) || 0), 0);
            editor.querySelector('#paperBlueprintTotal').textContent = `题位总数 ${total} / 100`;
        }));
        editor.querySelector('#paperBlueprintTotal').textContent = `题位总数 ${Object.values(matrix).flat().reduce((sum, count) => sum + count, 0)} / 100`;
        editor.querySelector('#paperBlueprintTitle')?.focus({preventScroll: true});
    };
    window.closePaperBlueprintEditor = function () {
        const editor = document.getElementById('paperBlueprintEditor');
        if (editor) editor.hidden = true;
    };
    window.savePaperBlueprintEditor = function (existingId = '') {
        const editor = document.getElementById('paperBlueprintEditor');
        if (!editor) return;
        const courseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        const title = editor.querySelector('#paperBlueprintTitle')?.value.trim() || '';
        if (!title) { window.showToast?.('请填写配方名称。', 'warning'); return; }
        const sections = [];
        PAPER_BLUEPRINT_TYPES.forEach(([type, label]) => {
            const slots = Array.from({length: 4}, (_, index) => {
                const count = Math.max(0, Math.min(100, Number(editor.querySelector(`[data-blueprint-type="${type}"][data-blueprint-tier="${index + 1}"]`)?.value) || 0));
                return Array.from({length: count}, () => ({target_tier: index + 1, required_roles: []}));
            }).flat();
            if (slots.length) sections.push({question_type: type, label, slots,
                score: Math.max(1, Math.min(100, Number(editor.querySelector(`[data-blueprint-score="${type}"]`)?.value) || 5))});
        });
        const slotCount = sections.reduce((sum, section) => sum + section.slots.length, 0);
        if (!slotCount || slotCount > 100) { window.showToast?.('题位总数须为 1 至 100。', 'warning'); return; }
        const roleMinimums = Object.fromEntries(PAPER_BLUEPRINT_ROLES.map(([role]) => [role,
            Math.max(0, Math.min(slotCount, Number(editor.querySelector(`[data-blueprint-role="${role}"]`)?.value) || 0))
        ]).filter(([, count]) => count > 0));
        const id = existingId || `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
        const paperType = courseId === 'cn_hs_physics' ? 'physics_custom'
            : courseId.startsWith('ap_physics_c_') ? 'ap_practice' : 'exam';
        const blueprint = {id, course_id: courseId, title, paper_type: paperType, sections,
            role_minimums: roleMinimums,
            max_per_topic: Math.max(1, Math.min(100, Number(editor.querySelector('#paperBlueprintMaxTopic')?.value) || 2))};
        const customs = readPaperCustomBlueprints(courseId).filter(item => item.id !== id);
        const item = {id, course_id: courseId, title, paper_type: blueprint.paper_type,
            question_count: slotCount, custom: true, blueprint};
        customs.push(item);
        try { savePaperCustomBlueprints(courseId, customs); }
        catch (_) { window.showToast?.('浏览器存储空间不足，配方未保存。', 'error'); return; }
        const store = window.PaperStore;
        store.aiBlueprints = store.aiBlueprints.filter(existing => existing.id !== id);
        store.aiBlueprints.push(item);
        store.aiBlueprintId = id;
        store.aiBlueprintCourseId = courseId;
        window.closePaperBlueprintEditor();
        renderPaperBlueprintOptions();
        window.showToast?.('自定义配方已保存在本机浏览器。', 'success');
    };
    window.deletePaperBlueprint = function () {
        const store = window.PaperStore;
        const courseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        const id = store.aiBlueprintId;
        if (!store.aiBlueprints.some(item => item.id === id && item.custom)) return;
        const customs = readPaperCustomBlueprints(courseId).filter(item => item.id !== id);
        try { savePaperCustomBlueprints(courseId, customs); }
        catch (_) { window.showToast?.('无法更新本机配方列表。', 'error'); return; }
        store.aiBlueprints = store.aiBlueprints.filter(item => item.id !== id);
        store.aiBlueprintId = '';
        renderPaperBlueprintOptions();
        window.showToast?.('自定义配方已删除。', 'success');
    };

    window.loadPaperBlueprints = async function (retry = false) {
        const store = window.PaperStore;
        const courseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        if (store.aiBlueprintLoadingCourseId === courseId || (store.aiBlueprintLoaded
                && store.aiBlueprintCourseId === courseId && !retry)) return;
        const requestSeq = ++store.aiBlueprintRequestSeq;
        store.aiBlueprintLoadingCourseId = courseId;
        store.aiBlueprintLoading = true;
        store.aiBlueprintError = '';
        renderPaperBlueprintOptions();
        try {
            const endpoint = window.QSmithCourse
                ? window.QSmithCourse.withQuery('/api/agent/paper-blueprints')
                : '/api/agent/paper-blueprints';
            const response = await fetch(endpoint);
            const data = await response.json();
            if (!response.ok || !Array.isArray(data.items)) {
                throw new Error(paperAiResponseMessage(data, '蓝图读取失败，请重试。'));
            }
            if (requestSeq !== store.aiBlueprintRequestSeq
                    || courseId !== (window.QSmithCourse?.active?.courseId || 'cn_hs_math')) return;
            store.aiBlueprints = data.items.filter(item => item && typeof item.id === 'string')
                .concat(readPaperCustomBlueprints(courseId));
            store.aiBlueprintLoaded = true;
            store.aiBlueprintCourseId = courseId;
            if (!store.aiBlueprints.some(item => item.id === store.aiBlueprintId)) store.aiBlueprintId = '';
        } catch (error) {
            if (requestSeq === store.aiBlueprintRequestSeq
                    && courseId === (window.QSmithCourse?.active?.courseId || 'cn_hs_math')) {
                store.aiBlueprintError = error.message || '蓝图读取失败，请重试。';
            }
        } finally {
            if (requestSeq === store.aiBlueprintRequestSeq) {
                store.aiBlueprintLoading = false;
                store.aiBlueprintLoadingCourseId = '';
                renderPaperBlueprintOptions();
            }
        }
    };

    window.updatePaperAiBlueprint = function (value) {
        const store = window.PaperStore;
        store.aiBlueprintId = typeof value === 'string' ? value : '';
        renderPaperBlueprintOptions();
    };

    window.loadPaperReferenceExams = async function (retry = false) {
        const store = window.PaperStore;
        if (store.aiReferenceMode === 'none' || store.aiReferenceLoading || (store.aiReferenceLoaded && !retry)) return;
        store.aiReferenceLoading = true;
        store.aiReferenceError = '';
        renderPaperAiReferenceOptions();
        try {
            const response = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery('/api/paper/reference-exams')
                : '/api/paper/reference-exams');
            const data = await response.json();
            if (!response.ok || data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(paperAiResponseMessage(data, '参考卷读取失败，请重试。'));
            }
            store.aiReferenceExams = data.data.filter(exam => exam && typeof exam.key === 'string');
            store.aiReferenceLoaded = true;
        } catch (error) {
            store.aiReferenceError = error.message || '参考卷读取失败，请重试。';
        } finally {
            store.aiReferenceLoading = false;
            renderPaperAiReferenceOptions();
        }
    };

    window.updatePaperAiReferenceMode = function (value) {
        window.PaperStore.aiReferenceMode = value === 'none' ? 'none' : 'recent_gaokao';
        renderPaperAiReferenceOptions();
        if (window.PaperStore.aiReferenceMode === 'recent_gaokao') window.loadPaperReferenceExams();
    };

    function paperAiResponseMessage(data, fallback) {
        if (!data || typeof data !== 'object') return fallback;
        const detail = data.detail || data.message;
        if (typeof detail === 'string' && detail) return detail;
        if (detail && typeof detail.message === 'string') return detail.message;
        if (Array.isArray(detail)) return detail.map(item => item && item.msg).filter(Boolean).join('；') || fallback;
        return fallback;
    }

    function activePaperSearchRules() {
        return (window.PaperStore.keywordRules || []).map(({field, operator, keyword}) => ({
            field, operator, keyword: keyword.trim()
        })).filter(rule => rule.keyword);
    }

    function getPaperAiSelectionRequest() {
        const store = window.PaperStore;
        const f = store.filters;
        const input = document.getElementById('paperAiPromptInput');
        return {
            prompt: input ? input.value.trim() : (store.aiSelectionPrompt || '').trim(),
            course_id: window.QSmithCourse?.active?.courseId || 'cn_hs_math',
            curriculum_id: window.QSmithCourse?.active?.curriculumId || null,
            expected_version_code: window.activeCurriculumVersion || null,
            limit: Number(store.aiSelectionLimit),
            reference_mode: store.aiReferenceMode,
            reference_key: store.aiReferenceMode === 'none' ? '' : store.aiReferenceKey,
            exclude_ids: store.cart.map(item => Number(item.id)),
            paper_type: store.meta.paper_type,
            compulsory: f.compulsory,
            chapter: f.chapter,
            knowledge: f.knowledge,
            question_type: f.question_type,
            complexity_tiers: f.complexity_tiers || [], roles: f.roles || [], roles_mode: f.roles_mode || 'any',
            training_goals: f.training_goals || [], training_goals_mode: f.training_goals_mode || 'any',
            solution_style: f.solution_style || '',
            exam_type: f.exam_type,
            topic: f.topic,
            sub_knowledge: f.sub_knowledge || [],
            sub_knowledge_mode: f.sub_knowledge_mode || 'any',
            keyword: f.keyword,
            search_rules: activePaperSearchRules(),
            blueprint_id: store.aiBlueprintId || '',
            ...KnowledgePointState.filter('paper')
        };
    }

    function getPaperAiSelectionSignature() {
        return JSON.stringify({
            request: getPaperAiSelectionRequest(),
            cart: getPaperCartSignature(),
            filters: window.PaperStore.filters,
            meta: window.PaperStore.meta,
            workspace: window.PaperStore.activeWorkspace
        });
    }

    let paperAiSelectionInFlight = false;
    function setPaperAiSelectionBusy(busy) {
        window.PaperStore.aiSelectionBusy = busy;
        const assembleButton = document.getElementById('paperBlueprintAssembleBtn');
        if (assembleButton) {
            assembleButton.disabled = busy;
            assembleButton.setAttribute('aria-busy', String(busy));
            assembleButton.textContent = busy ? '正在组卷…' : '按配方离线组卷';
            return;
        }
        const button = document.getElementById('paperAiSelectBtn');
        if (!button) return;
        button.disabled = busy;
        button.setAttribute('aria-busy', String(busy));
        button.textContent = busy ? '正在选题…' : '开始选题';
    }

    async function runPaperBlueprintAssembly(request, selectionCurrent) {
        const store = window.PaperStore;
        const courseId = window.QSmithCourse?.active?.courseId || 'cn_hs_math';
        const selectedBlueprint = store.aiBlueprints.find(item => item.id === store.aiBlueprintId);
        const filters = {};
        const f = store.filters;
        [['compulsory', f.compulsory], ['chapter', f.chapter], ['knowledge', f.knowledge],
            ['qtype', f.question_type], ['difficulty', f.difficulty], ['exam_type', f.exam_type],
            ['query', f.keyword]].forEach(([key, value]) => {
            if (typeof value === 'string' && value.trim()) filters[key] = value.trim();
        });
        const pointFilter = KnowledgePointState.filter('paper');
        if (Array.isArray(pointFilter.knowledge_point_codes) && pointFilter.knowledge_point_codes.length) {
            filters.knowledge_point_codes = pointFilter.knowledge_point_codes;
            filters.knowledge_point_mode = pointFilter.knowledge_point_mode || 'any';
            filters.knowledge_point_role = pointFilter.knowledge_point_role || 'main';
            filters.knowledge_point_status = pointFilter.knowledge_point_status || 'all';
        }
        if (f.topic) filters.topic_ids = [f.topic];
        if ((f.complexity_tiers || []).length) filters.complexity_tiers = f.complexity_tiers.slice();
        if ((f.roles || []).length) {
            filters.roles = f.roles.slice();
            filters.roles_mode = f.roles_mode || 'any';
        }
        if ((f.training_goals || []).length) {
            filters.training_goals = f.training_goals.slice();
            filters.training_goals_mode = f.training_goals_mode || 'any';
        }
        if (f.solution_style) filters.solution_style = f.solution_style;
        if ((f.sub_knowledge || []).length) {
            throw new Error('蓝图组卷暂不支持附加小节筛选。请清除附加小节条件后重试，题型、主小节和知识点条件仍会保留。');
        }
        if (activePaperSearchRules().length) {
            throw new Error('蓝图组卷暂不支持高级关键词条件。请清除高级关键词条件后重试，原有自然语言选题仍支持该条件。');
        }
        const requestBody = {
            blueprint_id: store.aiBlueprintId,
            ...(selectedBlueprint?.custom ? {blueprint: selectedBlueprint.blueprint} : {}),
            course_id: courseId,
            version_code: request.expected_version_code,
            filters,
            candidate_limit: 1200,
            excluded_ids: request.exclude_ids
        };
        const response = await fetch('/api/agent/assemble-candidates', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(window.QSmithCourse ? window.QSmithCourse.bodyData(requestBody) : requestBody)
        });
        const data = await response.json();
        if (!selectionCurrent()) throw new Error('卷面、课程或筛选条件已变化，本次结果未加入，请按当前条件重新组卷。');
        if (!response.ok || !data.solution || !Array.isArray(data.solution.items)) {
            throw new Error(paperAiResponseMessage(data, `蓝图组卷失败（HTTP ${response.status}）`));
        }
        let selectedItems = data.solution.items.filter(item => Number.isInteger(Number(item.question_id))
            && Number(item.question_id) > 0);
        let arbitrationLabel = '';
        if (Array.isArray(data.candidates) && data.candidates.length) {
            try {
                const arbitrationBody = {
                    course_id: courseId,
                    curriculum_id: request.curriculum_id,
                    expected_version_code: request.expected_version_code,
                    blueprint_id: store.aiBlueprintId,
                    ...(selectedBlueprint?.custom ? {blueprint: selectedBlueprint.blueprint} : {}),
                    solution: data.solution,
                    candidates: data.candidates
                };
                const arbitrationResponse = await fetch('/api/paper/blueprint-arbitrate', {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify(window.QSmithCourse
                        ? window.QSmithCourse.bodyData(arbitrationBody) : arbitrationBody)
                });
                const arbitrationData = await arbitrationResponse.json();
                if (!selectionCurrent()) throw new Error('课程或组卷条件已变化');
                if (arbitrationResponse.ok && arbitrationData.status === 'success'
                        && Array.isArray(arbitrationData.items)) {
                    const slots = new Map(data.solution.items.map(item => [item.slot_index, item]));
                    const used = new Set();
                    const replacements = new Map();
                    const valid = arbitrationData.items.every(item => {
                        const slot = slots.get(item.slot_index);
                        const qid = Number(item.question_id);
                        const allowed = slot && [Number(slot.question_id), ...(slot.alternatives || []).map(Number)];
                        if (!allowed || !allowed.includes(qid) || used.has(qid)) return false;
                        used.add(qid); replacements.set(item.slot_index, qid); return true;
                    });
                    if (valid) {
                        selectedItems = data.solution.items.map(item => replacements.has(item.slot_index)
                            ? {...item, question_id: replacements.get(item.slot_index)} : item)
                            .filter(item => Number.isInteger(Number(item.question_id)) && Number(item.question_id) > 0);
                        arbitrationLabel = arbitrationData.model || '单次 AI 题卡仲裁';
                    }
                }
            } catch (error) {
                if (!selectionCurrent()) throw error;
            }
        }
        const selectedIds = selectedItems.map(item => Number(item.question_id));
        if (!selectedIds.length) throw new Error('当前筛选范围内没有可用题目，请调整条件后重试。');
        if (store.cart.length + selectedIds.filter(id => !window.isInCart(id)).length > 200) {
            throw new Error('加入蓝图题目后会超过单份试卷 200 题上限，请先移除部分已选题。');
        }
        if (selectedIds.length > 100) throw new Error('蓝图题量超过单次安全读取上限，暂不能加入试卷。');
        const params = new URLSearchParams({ids: selectedIds.join(',')});
        if (window.QSmithCourse) window.QSmithCourse.appendTo(params);
        const detailResponse = await fetch(`/api/paper/questions?${params.toString()}`);
        const detailData = await detailResponse.json();
        if (!selectionCurrent()) throw new Error('卷面、课程或筛选条件已变化，本次结果未加入，请按当前条件重新组卷。');
        if (!detailResponse.ok || detailData.status !== 'success' || !Array.isArray(detailData.data)) {
            throw new Error(paperAiResponseMessage(detailData, '无法读取蓝图选中的完整题目。'));
        }
        const fullById = new Map(detailData.data.map(question => [Number(question.id), question]));
        const missing = selectedIds.filter(id => !fullById.has(id));
        if (missing.length) throw new Error(`蓝图结果中有 ${missing.length} 道题已失效，本次未加入试卷。`);
        let addedCount = 0;
        selectedItems.forEach(item => {
            const qid = Number(item.question_id);
            const question = fullById.get(qid);
            if (!question || window.isInCart(qid)) return;
            const score = Number(item.score);
            store.cart.push({id: qid, score: Number.isInteger(score) && score >= 0 && score <= 100 ? score : defaultQuestionScore(question)});
            store.questionsMap[qid] = question;
            addedCount += 1;
        });
        const blueprint = data.blueprint;
        const sections = Array.isArray(blueprint?.sections) ? blueprint.sections : [];
        const sectionTypes = sections.map(section => section.question_type);
        if (courseId === 'cn_hs_physics'
                && (selectedBlueprint?.custom || sectionTypes.some((type, index) => sectionTypes.indexOf(type) !== index))) {
            store.meta.paper_type = 'physics_custom';
            store.meta.custom_sections = sections.map((section, index) => ({
                id: `blueprint-${index + 1}`,
                title: section.label,
                question_ids: selectedItems.filter(item => item.section_label === section.label)
                    .map(item => Number(item.question_id)).filter(qid => qid > 0),
                collapsed: false
            }));
        } else if (typeof blueprint?.paper_type === 'string') {
            store.meta.paper_type = blueprint.paper_type;
            if (blueprint.paper_type !== 'physics_custom') store.meta.custom_sections = [];
        }
        const diagnostics = data.solution.diagnostics || {};
        const shortfall = Array.isArray(diagnostics.shortfall_slots) ? diagnostics.shortfall_slots.length : 0;
        const warnings = [];
        if (shortfall) warnings.push(`蓝图有 ${shortfall} 个题位未能填充`);
        if (data.retrieval?.truncated) warnings.push(`候选池达到 ${data.retrieval.candidate_limit} 题上限`);
        store.meta.ai_analysis = [
            `蓝图组卷新增 ${addedCount} 题，蓝图要求 ${diagnostics.requested || selectedItems.length} 题，候选池 ${data.retrieval?.returned || 0} 题。`,
            `复杂度分布 ${JSON.stringify(diagnostics.tier_distribution || {})}；角色短缺 ${JSON.stringify(diagnostics.role_shortfalls || {})}`,
            warnings.length ? `提示：${warnings.join('；')}` : ''
        ].filter(Boolean).join('\n');
        store.meta.ai_model_used = arbitrationLabel || '本地蓝图求解器';
        store.meta.ai_selection_summary = {
            requested: diagnostics.requested || selectedItems.length,
            selected: addedCount,
            shortfall,
            blueprint_id: store.aiBlueprintId,
            retrieval: data.retrieval || {},
            diagnostics
        };
        store.meta.ai_reference_profile = null;
        saveMetaToStorage();
        saveCartToStorage();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (window.showToast) window.showToast(`蓝图组卷已加入 ${addedCount} 题${warnings.length ? '，请查看组卷说明' : ''}`, warnings.length ? 'warning' : 'success');
    }

    window.triggerAiPaperSelect = async function () {
        if (paperAiSelectionInFlight) {
            if (window.showToast) window.showToast('选题正在进行，请等待本次结果。', 'info');
            return;
        }
        const request = getPaperAiSelectionRequest();
        const blueprintMode = Boolean(window.PaperStore.aiBlueprintId);
        if (!blueprintMode && !request.prompt) {
            if (window.showToast) window.showToast('请先输入智能选题要求', 'warning');
            return;
        }
        if (!blueprintMode && (!Number.isInteger(request.limit) || request.limit < 1 || request.limit > 30)) {
            if (window.showToast) window.showToast('新增题量请输入 1 到 30 的整数。', 'warning');
            return;
        }
        const expectedSignature = getPaperAiSelectionSignature();
        const expectedCart = window.PaperStore.cart;
        const expectedMeta = window.PaperStore.meta;
        const selectionCurrent = () => window.PaperStore.cart === expectedCart
            && window.PaperStore.meta === expectedMeta
            && getPaperAiSelectionSignature() === expectedSignature;
        paperAiSelectionInFlight = true;
        setPaperAiSelectionBusy(true);
        try {
            if (blueprintMode) {
                if (window.showToast) window.showToast('正在按蓝图读取候选并进行本地组合求解…', 'info');
                await runPaperBlueprintAssembly(request, selectionCurrent);
                return;
            }
            if (window.showToast) window.showToast('正在结合选题要求与库内参考遴选题目…', 'info');
            const response = await fetch('/api/paper/ai-select', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(request)
                    : request)
            });
            const data = await response.json();
            if (!selectionCurrent()) {
                if (window.showToast) window.showToast('卷面、教材或选题条件已变化，本次结果未加入，请按当前条件重新选题。', 'warning');
                return;
            }
            if (!response.ok) throw new Error(paperAiResponseMessage(data, `选题请求失败（HTTP ${response.status}）`));
            if (data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(paperAiResponseMessage(data, '未取得可用的选题结果。'));
            }
            // Explicit counts and mixed type quotas in the prompt may override
            // the default count. Follow the validated server plan without truncating it.
            const plannedCount = Number(data.selection_summary && data.selection_summary.requested);
            const effectiveLimit = Number.isInteger(plannedCount) && plannedCount >= 1 && plannedCount <= 30
                ? plannedCount : request.limit;
            let addedCount = 0;
            data.data.forEach(q => {
                const qid = Number(q && q.id);
                if (addedCount >= effectiveLimit || !Number.isInteger(qid) || qid <= 0 || window.isInCart(qid)) return;
                const suggestedScore = Number(q.suggested_score);
                const score = Number.isFinite(suggestedScore) && suggestedScore > 0 && suggestedScore <= 1000
                    ? suggestedScore : q.question_type === 'detailed_answer' ? 12 : 5;
                window.PaperStore.cart.push({ id: qid, score });
                window.PaperStore.questionsMap[qid] = q;
                addedCount++;
            });
            const warnings = Array.isArray(data.warnings) ? data.warnings.filter(item => typeof item === 'string' && item) : [];
            const analysis = typeof data.ai_analysis === 'string' ? data.ai_analysis.trim() : '';
            const countNote = `本次新增 ${addedCount} / ${effectiveLimit} 题；当前卷面共 ${window.PaperStore.cart.length} 题。`;
            window.PaperStore.meta.ai_analysis = [countNote, analysis, warnings.length ? `提示：\n${warnings.join('\n')}` : ''].filter(Boolean).join('\n\n');
            window.PaperStore.meta.ai_model_used = data.fallback ? '本地规则选题' : (data.model_used || 'AI');
            window.PaperStore.meta.ai_selection_summary = data.selection_summary || null;
            window.PaperStore.meta.ai_reference_profile = data.reference_profile || null;
            saveMetaToStorage();
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.showToast) {
                const hasShortfall = addedCount < effectiveLimit || Number(data.selection_summary && data.selection_summary.shortfall) > 0;
                const limited = Boolean(data.fallback) || warnings.length > 0 || hasShortfall;
                const suffix = data.fallback ? '，本次使用本地规则，请核对选题依据。'
                    : hasShortfall ? '，未达到目标题量，请查看选题说明。'
                    : warnings.length ? '，请查看选题提示。' : '。';
                window.showToast(`已新增 ${addedCount} / ${effectiveLimit} 道题${suffix}`, limited ? 'warning' : 'success');
            }
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '智能选题请求异常，请重试。', 'error');
        } finally {
            paperAiSelectionInFlight = false;
            setPaperAiSelectionBusy(false);
        }
    };

    let paperAgentRequestInFlight = false;
    let paperAgentRequestSequence = 0;
    let paperAgentAbortController = null;
    let paperAgentMessageSequence = 0;

    function cancelPaperAgentRequest() {
        paperAgentRequestSequence += 1;
        if (paperAgentAbortController) {
            paperAgentAbortController.abort();
            paperAgentAbortController = null;
        }
        paperAgentRequestInFlight = false;
        window.PaperStore.agentBusy = false;
        updatePaperAgentComposerState();
    }

    function paperAgentMessageId(role) {
        paperAgentMessageSequence += 1;
        return `${role}-${Date.now()}-${paperAgentMessageSequence}`;
    }

    function paperAgentSamplePrompts() {
        const physics = window.QSmithCourse && window.QSmithCourse.active
            && window.QSmithCourse.active.subject === 'physics';
        const samples = [
            physics
                ? '帮我组一份高二物理必修三和选修二第一章的综合性练习试卷'
                : '帮我组一份函数专题练习，兼顾基础、易错和综合应用'
        ];
        if (window.PaperStore.cart.length) {
            samples.push('再加两道基础题');
            samples.push('把最后一道题换掉，难度提高一点');
        } else {
            samples.push('基础题、易错题和综合题都要有');
        }
        return samples.slice(0, 3);
    }

    function appendPaperAgentText(parent, tagName, className, text) {
        const node = document.createElement(tagName);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        parent.appendChild(node);
        return node;
    }

    window.usePaperAgentSample = function (index) {
        const samples = paperAgentSamplePrompts();
        const input = document.getElementById('paperAiPromptInput');
        if (!input || !samples[index]) return;
        input.value = samples[index];
        window.PaperStore.aiSelectionPrompt = input.value;
        input.focus();
    };

    function paperAgentMessageSignature(message) {
        return JSON.stringify([
            message.id || '', message.role, message.content,
            Boolean(message.error), message.retryText || '',
            message.plan || null, Array.isArray(message.warnings) ? message.warnings : []
        ]);
    }

    function appendPaperAgentEmptyState(container) {
        const empty = appendPaperAgentText(container, 'div', 'paper-agent-empty');
        appendPaperAgentText(empty, 'strong', '', '可以直接描述整张试卷，也可以接着改当前试卷。');
        appendPaperAgentText(empty, 'p', '', '我会确认教材范围、检索题库，并把选好的题直接写入右侧卷面。');
        const samples = appendPaperAgentText(empty, 'div', 'paper-agent-samples');
        paperAgentSamplePrompts().forEach((text, index) => {
            const button = appendPaperAgentText(samples, 'button', 'paper-agent-sample', text);
            button.type = 'button';
            button.addEventListener('click', () => window.usePaperAgentSample(index));
        });
        return empty;
    }

    function appendPaperAgentMessageView(container, message) {
        const article = appendPaperAgentText(
            container, 'article',
            `paper-agent-message is-${message.role}${message.error ? ' is-error' : ''}`,
        );
        const bubble = appendPaperAgentText(article, 'div', 'paper-agent-bubble');
        appendPaperAgentText(bubble, 'p', '', message.content);
        if (message.plan) {
            const parts = [];
            if (Number(message.plan.added) > 0) parts.push(`新增 ${Number(message.plan.added)} 题`);
            if (Number(message.plan.removed) > 0) parts.push(`移除 ${Number(message.plan.removed)} 题`);
            if (Number.isFinite(Number(message.plan.finalCount))) {
                parts.push(`当前 ${Number(message.plan.finalCount)} 题`);
            }
            if (Number.isFinite(Number(message.plan.totalScore))) {
                parts.push(`总分 ${Number(message.plan.totalScore)}`);
            }
            const tiers = Object.entries(message.plan.tierCounts || {});
            if (tiers.length) parts.push('复杂度 ' + tiers.map(([name, count]) => name + ' × ' + count).join(' / '));
            if (parts.length) {
                appendPaperAgentText(bubble, 'div', 'paper-agent-result', parts.join(' · '));
            }
        }
        if (Array.isArray(message.warnings) && message.warnings.length) {
            const warning = appendPaperAgentText(bubble, 'div', 'paper-agent-warnings');
            appendPaperAgentText(warning, 'strong', '', '提示');
            const list = appendPaperAgentText(warning, 'ul', '');
            message.warnings.forEach(item => appendPaperAgentText(list, 'li', '', item));
        }
        if (message.error && message.retryText) {
            const retry = appendPaperAgentText(bubble, 'button', 'paper-agent-retry', '重新发送');
            retry.type = 'button';
            retry.addEventListener('click', () => retryPaperAgentMessage(message.id));
        }
        return article;
    }

    function appendPaperAgentPendingView(container) {
        const pending = appendPaperAgentText(
            container, 'article', 'paper-agent-message is-assistant is-pending',
        );
        const bubble = appendPaperAgentText(pending, 'div', 'paper-agent-bubble');
        appendPaperAgentText(bubble, 'p', '', '正在理解要求、检索题库并生成试卷…');
        return pending;
    }

    window.renderPaperAgentConversation = function () {
        const container = document.getElementById('paperAgentMessages');
        if (!container) return;
        ensurePaperAgentConversationScope();
        const store = window.PaperStore;
        const messages = Array.isArray(store.agentMessages) ? store.agentMessages : [];
        const previousSignatures = Array.isArray(container._qsmithAgentViewSignatures)
            ? container._qsmithAgentViewSignatures : null;
        const previousNodes = Array.isArray(container._qsmithAgentViewNodes)
            ? container._qsmithAgentViewNodes : [];
        const previousPendingNode = container._qsmithAgentPendingNode || null;
        const previousEmptyNode = container._qsmithAgentEmptyNode || null;
        const signatures = messages.map(paperAgentMessageSignature);
        const savedScrollTop = Number(container.scrollTop) || 0;
        const wasNearBottom = previousSignatures !== null && (
            container.scrollHeight - savedScrollTop - (Number(container.clientHeight) || 0) <= 48
        );
        const canReuse = Boolean(
            previousSignatures
            && previousSignatures.length <= signatures.length
            && previousNodes.length === previousSignatures.length
            && previousSignatures.every((value, index) => value === signatures[index])
            && (!previousPendingNode || typeof previousPendingNode.remove === 'function')
        );
        const appendedUser = canReuse && messages.slice(previousSignatures.length)
            .some(message => message.role === 'user');
        container._qsmithAgentPendingNode = null;

        if (!messages.length && !store.agentBusy) {
            container.replaceChildren();
            container._qsmithAgentEmptyNode = appendPaperAgentEmptyState(container);
            container._qsmithAgentViewSignatures = [];
            container._qsmithAgentViewNodes = [];
        } else {
            if (previousEmptyNode && typeof previousEmptyNode.remove === 'function') {
                previousEmptyNode.remove();
            }
            container._qsmithAgentEmptyNode = null;
            let nodes;
            if (canReuse) {
                if (previousPendingNode) previousPendingNode.remove();
                nodes = previousNodes.slice();
                for (let index = previousSignatures.length; index < messages.length; index += 1) {
                    nodes.push(appendPaperAgentMessageView(container, messages[index]));
                }
            } else {
                container.replaceChildren();
                nodes = messages.map(message => appendPaperAgentMessageView(container, message));
            }
            container._qsmithAgentViewSignatures = signatures;
            container._qsmithAgentViewNodes = nodes;
            if (store.agentBusy) {
                container._qsmithAgentPendingNode = appendPaperAgentPendingView(container);
            }
        }
        if (store.agentBusy) {
            if (!container._qsmithAgentPendingNode) {
                container._qsmithAgentPendingNode = appendPaperAgentPendingView(container);
            }
        }
        if (previousSignatures === null || appendedUser || wasNearBottom) {
            container.scrollTop = container.scrollHeight;
        } else {
            container.scrollTop = savedScrollTop;
        }
    };

    function updatePaperAgentComposerState() {
        const store = window.PaperStore;
        const button = document.getElementById('paperAiSelectBtn');
        const input = document.getElementById('paperAiPromptInput');
        if (button) {
            button.disabled = Boolean(store.agentBusy);
            button.setAttribute('aria-busy', String(Boolean(store.agentBusy)));
            button.textContent = store.agentBusy ? '组卷中…' : '发送';
        }
        if (input) input.disabled = Boolean(store.agentBusy);
    }

    function setPaperAgentBusy(busy) {
        window.PaperStore.agentBusy = Boolean(busy);
        updatePaperAgentComposerState();
        window.renderPaperAgentConversation();
    }

    function paperAgentHistory(messages = window.PaperStore.agentMessages || []) {
        const completed = [];
        let pendingUser = null;
        messages.forEach(message => {
            if (!message || message.error || message.pending
                    || (message.role !== 'user' && message.role !== 'assistant')) {
                return;
            }
            if (message.role === 'user') {
                pendingUser = { role: 'user', content: message.content };
                return;
            }
            if (pendingUser) {
                completed.push(pendingUser, {
                    role: 'assistant', content: message.content,
                });
            }
            pendingUser = null;
        });
        return completed.slice(-PAPER_AGENT_HISTORY_LIMIT);
    }

    function currentPaperAgentSnapshot() {
        const store = window.PaperStore;
        return {
            title: String(store.meta.title || ''),
            subtitle: String(store.meta.subtitle || ''),
            paper_type: String(store.meta.paper_type || ''),
            province_group_id: String(store.meta.province_group_id || ''),
            questions: store.cart.map(item => {
                const qid = Number(item.id);
                const question = store.questionsMap[qid];
                const rawScore = item.score;
                let score = Number(rawScore);
                if (rawScore === null || rawScore === ''
                        || !Number.isFinite(score) || score < 0 || score > 1000) {
                    score = question && question.question_type === 'detailed_answer' ? 12 : 5;
                }
                const result = { id: qid, score };
                if (item.solution_space !== undefined && item.solution_space !== null) {
                    result.solution_space = String(item.solution_space);
                }
                return result;
            })
        };
    }

    function getPaperAgentRequest(message, history) {
        const base = getPaperAiSelectionRequest();
        return {
            ...base,
            prompt: message,
            message,
            limit: Number(window.PaperStore.aiSelectionLimit),
            conversation: history,
            current_paper: currentPaperAgentSnapshot()
        };
    }

    function paperAgentStateSignature() {
        const store = window.PaperStore;
        const meta = store.meta || {};
        return JSON.stringify({
            scope: paperAgentScopeKey(),
            version: window.activeCurriculumVersion || null,
            cart: store.cart,
            meta: {
                title: meta.title,
                subtitle: meta.subtitle,
                paper_type: meta.paper_type,
                province_group_id: meta.province_group_id,
                section_order: meta.section_order,
                custom_sections: meta.custom_sections,
                show_notice: meta.show_notice,
                show_secret: meta.show_secret
            },
            filters: store.filters,
            keywordRules: store.keywordRules,
            knowledge: KnowledgePointState.filter('paper'),
            defaultLimit: store.aiSelectionLimit,
            referenceMode: store.aiReferenceMode,
            referenceKey: store.aiReferenceKey,
            workspace: store.activeWorkspace
        });
    }

    function applyPaperAgentClearedFilters(data) {
        const raw = data && data.agent_plan && data.agent_plan.clear_filters;
        if (!Array.isArray(raw) || !raw.length) return false;
        const keys = new Set(raw);
        const store = window.PaperStore;
        const f = store.filters || {};
        let changed = false;
        const clearField = field => {
            if (f[field] !== '') {
                f[field] = '';
                changed = true;
            }
        };
        if (keys.has('difficulty') && f.complexity_tiers?.length) {
            f.complexity_tiers = [];
            changed = true;
        }
        if (keys.has('curriculum')) {
            clearField('compulsory');
            clearField('chapter');
            clearField('knowledge');
        }
        if (keys.has('sub_knowledge')
                && Array.isArray(f.sub_knowledge) && f.sub_knowledge.length) {
            f.sub_knowledge = [];
            changed = true;
        }
        for (const field of ['question_type', 'difficulty', 'exam_type', 'topic', 'keyword']) {
            if (keys.has(field)) clearField(field);
        }
        if (keys.has('search_rules') && (store.keywordRules || []).length) {
            store.keywordRules = [];
            changed = true;
        }
        if (keys.has('knowledge_points')) {
            const current = KnowledgePointState.filter('paper');
            if ((current.knowledge_point_codes || []).length
                    || current.knowledge_point_status !== 'all'
                    || current.knowledge_point_unlabeled) {
                KnowledgePointState.setFilter('paper', {
                    knowledge_point_codes: [],
                    knowledge_point_mode: 'any',
                    knowledge_point_role: 'main',
                    knowledge_point_status: 'all',
                    knowledge_point_unlabeled: false
                });
                changed = true;
            }
        }
        if (changed) {
            renderPart2FilterSection();
            reloadPaperFilterResults(true);
        }
        return changed;
    }

    function applyPaperAgentPlan(data) {
        const plan = data && data.paper_plan;
        if (!plan || !Array.isArray(plan.questions) || plan.questions.length > 200) {
            return false;
        }
        const store = window.PaperStore;
        const existingCart = new Map(
            (store.cart || []).map(item => [Number(item.id), item])
        );
        const dataQuestions = new Map();
        (Array.isArray(data.data) ? data.data : []).forEach(question => {
            const qid = Number(question && question.id);
            if (Number.isInteger(qid) && qid > 0) dataQuestions.set(qid, question);
        });
        const cart = [];
        const seen = new Set();
        for (const item of plan.questions) {
            const qid = Number(item && item.id);
            const rawScore = item && item.score;
            const score = Number(rawScore);
            if (!Number.isInteger(qid) || qid <= 0 || seen.has(qid)
                    || rawScore === null || rawScore === ''
                    || !Number.isFinite(score) || score < 0 || score > 1000
                    || !dataQuestions.has(qid)) {
                return false;
            }
            let solutionSpace = item && item.solution_space;
            if (solutionSpace === undefined || solutionSpace === null || solutionSpace === '') {
                solutionSpace = existingCart.get(qid)?.solution_space;
            }
            const nextItem = { id: qid, score };
            if (solutionSpace !== undefined && solutionSpace !== null && solutionSpace !== '') {
                const parsedSpace = Number(solutionSpace);
                if (!Number.isFinite(parsedSpace) || parsedSpace < 0 || parsedSpace > 30) {
                    return false;
                }
                nextItem.solution_space = parsedSpace.toFixed(1);
            }
            seen.add(qid);
            cart.push(nextItem);
        }
        if (Number(plan.final_count) !== cart.length) return false;
        const nextTitle = typeof plan.title === 'string' && plan.title.length <= 200
            ? plan.title : store.meta.title;
        const nextSubtitle = typeof plan.subtitle === 'string' && plan.subtitle.length <= 200
            ? plan.subtitle : store.meta.subtitle;
        let nextCustomSections = store.meta.custom_sections || [];
        if (plan.replace_current) {
            nextCustomSections = [];
        } else if (typeof normalizeCustomSections === 'function') {
            try {
                nextCustomSections = normalizeCustomSections(nextCustomSections, cart);
            } catch (error) {
                return false;
            }
        }
        const warnings = Array.isArray(data.warnings)
            ? data.warnings.filter(item => typeof item === 'string' && item)
            : [];
        store.cart = cart;
        dataQuestions.forEach((question, qid) => {
            if (seen.has(qid)) store.questionsMap[qid] = question;
        });
        store.meta.title = nextTitle;
        store.meta.subtitle = nextSubtitle;
        store.meta.custom_sections = nextCustomSections;
        const titleInput = document.getElementById('paperMetaTitle');
        if (titleInput) titleInput.value = nextTitle;
        const subtitleInput = document.getElementById('paperMetaSubtitle');
        if (subtitleInput) subtitleInput.value = nextSubtitle;
        const message = typeof data.assistant_message === 'string'
            ? data.assistant_message.trim() : '';
        store.meta.ai_analysis = [
            message,
            warnings.length ? `提示：\n${warnings.join('\n')}` : ''
        ].filter(Boolean).join('\n\n');
        store.meta.ai_model_used = data.fallback ? '本地规则选题' : (data.model_used || 'AI 组卷助手');
        store.meta.ai_selection_summary = data.selection_summary || null;
        store.meta.ai_reference_profile = data.reference_profile || null;
        applyPaperAgentClearedFilters(data);
        saveCartToStorage();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (typeof renderPaperGroupsColumn === 'function') renderPaperGroupsColumn();
        saveMetaToStorage();
        const aiPanel = document.getElementById('paperAiDetails');
        if (aiPanel && store.activeWorkspace === 'paper') {
            window.syncPaperConfiguration('ai', false);
        }
        return true;
    }

    function appendPaperAgentMessage(message) {
        const store = window.PaperStore;
        store.agentMessages = (store.agentMessages || []).concat(message)
            .slice(-PAPER_AGENT_MESSAGE_LIMIT);
        savePaperAgentConversation();
        window.renderPaperAgentConversation();
    }

    async function runPaperAgentTurn(message, history, appendUser = true) {
        if (paperAgentRequestInFlight) {
            if (window.showToast) window.showToast('组卷助手正在处理上一轮要求，请稍候。', 'info');
            return;
        }
        const limit = Number(window.PaperStore.aiSelectionLimit);
        const paperType = window.PaperStore.meta.paper_type;
        const hasTemplateQuestionCount = ['exam_19', 'ap_exam', 'physics_exam'].includes(paperType)
            || (paperType === 'exam' && Boolean(window.PaperStore.meta.province_group_id));
        if (!hasTemplateQuestionCount
                && (!Number.isInteger(limit) || limit < 1 || limit > 60)) {
            if (window.showToast) window.showToast('默认题量请输入 1 到 60 的整数。', 'warning');
            return;
        }
        const store = window.PaperStore;
        let applied = false;
        const signature = paperAgentStateSignature();
        const request = getPaperAgentRequest(message, history);
        const requestId = ++paperAgentRequestSequence;
        const controller = typeof AbortController === 'function'
            ? new AbortController() : null;
        paperAgentAbortController = controller;
        if (appendUser) {
            appendPaperAgentMessage({
                id: paperAgentMessageId('user'),
                role: 'user',
                content: message,
                at: Date.now(),
                error: false,
                retryText: '',
                plan: null,
                warnings: []
            });
            store.aiSelectionPrompt = '';
            const input = document.getElementById('paperAiPromptInput');
            if (input) input.value = '';
        }
        paperAgentRequestInFlight = true;
        setPaperAgentBusy(true);
        try {
            const response = await fetch('/api/paper/agent', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: controller ? controller.signal : undefined,
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(request)
                    : request)
            });
            let data = null;
            try {
                data = await response.json();
            } catch (error) {
                data = null;
            }
            if (requestId !== paperAgentRequestSequence) return;
            if (paperAgentStateSignature() !== signature) {
                appendPaperAgentMessage({
                    id: paperAgentMessageId('assistant'),
                    role: 'assistant',
                    content: '卷面、筛选、课程或参考设置已变化，本轮结果没有应用。请按当前状态重新发送。',
                    at: Date.now(),
                    error: true,
                    retryText: message,
                    plan: null,
                    warnings: []
                });
                if (window.showToast) window.showToast('当前组卷状态已变化，本次结果未应用。', 'warning');
                return;
            }
            if (!response.ok) {
                throw new Error(paperAiResponseMessage(data, `组卷请求失败（HTTP ${response.status}）`));
            }
            if (!data || data.status !== 'success'
                    || typeof data.assistant_message !== 'string') {
                throw new Error(paperAiResponseMessage(data, '组卷助手没有返回有效结果。'));
            }
            if (data.applied) {
                if (!applyPaperAgentPlan(data)) {
                    throw new Error('组卷结果不完整，当前试卷保持不变，请重试。');
                }
                applied = true;
            }
            const warnings = Array.isArray(data.warnings)
                ? data.warnings.filter(item => typeof item === 'string' && item)
                : [];
            const summary = data.applied ? (data.paper_plan || null) : null;
            appendPaperAgentMessage({
                id: paperAgentMessageId('assistant'),
                role: 'assistant',
                content: data.assistant_message.trim(),
                at: Date.now(),
                error: false,
                retryText: '',
                plan: summary ? {
                    action: data.action || '',
                    added: Array.isArray(summary.added_ids) ? summary.added_ids.length : 0,
                    removed: Array.isArray(summary.removed_ids) ? summary.removed_ids.length : 0,
                    finalCount: Number(summary.final_count) || 0,
                    totalScore: Number(summary.total_score) || 0,
                    tierCounts: data.selection_summary?.tier_counts || {}
                } : null,
                warnings
            });
            if (window.showToast) {
                if (!data.applied) {
                    window.showToast('助手已回复，当前试卷未改动。', 'info');
                } else {
                    window.showToast(
                        warnings.length ? '试卷已更新，请查看助手提示。' : '试卷已更新。',
                        warnings.length ? 'warning' : 'success'
                    );
                }
            }
        } catch (error) {
            if (requestId !== paperAgentRequestSequence
                    || (controller && controller.signal.aborted)) {
                return;
            }
            appendPaperAgentMessage({
                id: paperAgentMessageId('assistant'),
                role: 'assistant',
                content: error.message || '组卷请求异常，请重试。',
                at: Date.now(),
                error: true,
                retryText: message,
                plan: null,
                warnings: []
            });
            if (window.showToast) {
                window.showToast(error.message || '组卷请求异常，请重试。', 'error');
            }
        } finally {
            if (requestId === paperAgentRequestSequence) {
                paperAgentAbortController = null;
                paperAgentRequestInFlight = false;
                setPaperAgentBusy(false);
                if (!applied) {
                    store.aiSelectionPrompt = message;
                    const input = document.getElementById('paperAiPromptInput');
                    if (input) input.value = message;
                }
                const details = document.getElementById('paperAiDetails');
                const active = document.activeElement;
                if (window.PaperStore.activeWorkspace === 'paper'
                        && details && !details.hidden
                        && (!active || active === document.body || details.contains(active))) {
                    document.getElementById('paperAiPromptInput')?.focus({ preventScroll: true });
                }
            }
        }
    }

    window.sendPaperAgentMessage = async function () {
        if (paperAgentRequestInFlight) {
            if (window.showToast) window.showToast('组卷助手正在处理上一轮要求，请稍候。', 'info');
            return;
        }
        const input = document.getElementById('paperAiPromptInput');
        const message = (input ? input.value : (window.PaperStore.aiSelectionPrompt || '')).trim();
        if (!message) {
            if (window.showToast) window.showToast('请先告诉助手要组什么卷。', 'warning');
            input?.focus();
            return;
        }
        if (message.length > 4000) {
            if (window.showToast) window.showToast('单条要求不能超过 4000 字。', 'warning');
            return;
        }
        const history = paperAgentHistory();
        await runPaperAgentTurn(message, history, true);
    };

    async function retryPaperAgentMessage(messageId) {
        if (paperAgentRequestInFlight) return;
        const messages = window.PaperStore.agentMessages || [];
        const errorIndex = messages.findIndex(message => message.id === messageId && message.error);
        if (errorIndex < 0 || !messages[errorIndex].retryText) return;
        let userIndex = errorIndex - 1;
        while (userIndex >= 0 && messages[userIndex].role !== 'user') userIndex -= 1;
        if (userIndex < 0) return;
        const retryText = messages[errorIndex].retryText;
        const history = paperAgentHistory(messages.slice(0, userIndex));
        messages.splice(errorIndex, 1);
        window.PaperStore.agentMessages = messages;
        savePaperAgentConversation();
        window.renderPaperAgentConversation();
        await runPaperAgentTurn(retryText, history, false);
    }

    window.clearAiAnalysis = function () {
        clearPaperAiMetadata();
        saveMetaToStorage();
        window.renderPaperCanvas();
    };

    function getPaperStreamPageNumbers(currentPage, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        if (safeTotalPages <= 7) {
            return Array.from({ length: safeTotalPages }, (_, index) => index + 1);
        }

        const pages = [1];
        const windowStart = Math.max(2, safeCurrentPage - 1);
        const windowEnd = Math.min(safeTotalPages - 1, safeCurrentPage + 1);
        if (windowStart > 2) pages.push(null);
        for (let page = windowStart; page <= windowEnd; page += 1) pages.push(page);
        if (windowEnd < safeTotalPages - 1) pages.push(null);
        pages.push(safeTotalPages);
        return pages;
    }

    function renderPaperStreamPagination(tabName, currentPage, total, totalPages) {
        const safeTotal = Math.max(0, parseInt(total, 10) || 0);
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        const pageNumbers = getPaperStreamPageNumbers(safeCurrentPage, safeTotalPages);
        const pageDigits = Math.max(3, String(safeTotalPages).length);
        const baseButtonClass = 'min-w-[32px] h-8 px-2 rounded-lg border text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-35';
        const inactiveButtonClass = `${baseButtonClass} border-slate-200 bg-white text-slate-600 hover:border-brand-200 hover:text-brand-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300`;

        return `
            <nav class="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200/70 pt-4 dark:border-slate-700/70"
                aria-label="${tabName === 'selected' ? '已选试题' : '全库试题'}分页">
                <span class="text-xs text-slate-500 dark:text-slate-400">共 ${safeTotal} 题 / ${safeTotalPages} 页</span>
                <div class="flex flex-wrap items-center justify-end gap-1.5">
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage - 1})"
                        ${safeCurrentPage <= 1 ? 'disabled' : ''}
                        class="${inactiveButtonClass}">
                        上一页
                    </button>
                    ${pageNumbers.map(page => page === null
                        ? '<span class="min-w-[24px] text-center text-xs text-slate-400" aria-hidden="true">…</span>'
                        : `<button type="button" onclick="window.changePaperStreamPage('${tabName}', ${page})"
                            ${page === safeCurrentPage ? 'aria-current="page"' : ''}
                            class="${page === safeCurrentPage
                                ? `${baseButtonClass} border-brand-500 bg-brand-600 text-white shadow-sm`
                                : inactiveButtonClass}">
                            ${page}
                        </button>`).join('')}
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage + 1})"
                        ${safeCurrentPage >= safeTotalPages ? 'disabled' : ''}
                        class="${inactiveButtonClass}">
                        下一页
                    </button>
                </div>
                ${safeTotalPages > 1 ? `
                    <form class="flex items-center gap-1.5" style="--pagination-digits-width: ${pageDigits}ch"
                        onsubmit="event.preventDefault(); window.changePaperStreamPage('${tabName}', this.elements.page.valueAsNumber)">
                        <label class="pagination-page-label text-slate-500 dark:text-slate-400">第
                            <input type="number" name="page" aria-label="跳转页码" inputmode="numeric"
                                min="1" max="${safeTotalPages}" step="1" required value="${safeCurrentPage}"
                                class="pagination-jump-input h-8">
                            页
                        </label>
                        <button type="submit" class="${inactiveButtonClass}">跳转</button>
                    </form>
                ` : ''}
            </nav>
        `;
    }

    function scrollPaperQuestionStreamToTop() {
        const stream = document.getElementById('paperQuestionStream');
        // Keep pagination inside the list: scrollIntoView also scrolls the page's ancestors.
        if (stream) stream.scrollTop = 0;
    }

    window.retryPaperBankQuestions = async function () {
        const pagination = window.PaperStore.streamPagination.all;
        const shouldRender = await fetchBankQuestions(pagination.retryPage || pagination.page || 1);
        if (shouldRender) renderPart3QuestionStream();
    };

    window.retryPaperCartQuestions = async function () {
        const actionKey = 'reload-cart';
        if (!beginPaperAction(actionKey, '重新加载卷面')) return;
        const expectedSignature = getPaperCartSignature();
        const expectedCart = window.PaperStore.cart;
        const expectedLoadState = window.PaperStore.cartQuestionLoad;
        let freshConfirmedMissingIds = [];
        try {
            const loadingPromise = ensureCartQuestionsLoaded({
                revalidateAll: true,
                onConfirmedMissing(ids) { freshConfirmedMissingIds = ids; }
            });
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            await loadingPromise;
            if (!isPaperCartSnapshotCurrent(expectedSignature, '重新加载')) return;
            if (window.PaperStore.cart !== expectedCart
                    || window.PaperStore.cartQuestionLoad !== expectedLoadState) {
                if (window.showToast) window.showToast('卷面状态已变化，请重新操作。', 'warning');
                return;
            }
            removeConfirmedMissingPaperCartQuestions(freshConfirmedMissingIds, true);
        } finally {
            finishPaperAction(actionKey);
            renderPart3QuestionStream();
            window.renderPaperCanvas();
        }
    };

    window.removeMissingPaperCartQuestions = function () {
        return removeConfirmedMissingPaperCartQuestions();
    };

    function removeConfirmedMissingPaperCartQuestions(requestedIds = null, skipConfirmation = false) {
        const loadState = window.PaperStore.cartQuestionLoad;
        if (loadState.loading || cartQuestionsLoadPromise) return;
        const allowedIds = requestedIds === null ? null : new Set(
            Array.from(requestedIds).map(qid => parseInt(qid, 10))
        );
        const removableIds = new Set(
            (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => qid && (allowedIds === null || allowedIds.has(qid))
                    && window.PaperStore.cart.some(
                    item => parseInt(item.id, 10) === qid
                ))
        );
        if (removableIds.size === 0) {
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            return;
        }
        if (!skipConfirmation
                && !confirm(`确定从卷面移除这 ${removableIds.size} 道已失效题目吗？其他已选题目会保留。`)) return;

        const previousLength = window.PaperStore.cart.length;
        window.PaperStore.cart = window.PaperStore.cart.filter(item => {
            return !removableIds.has(parseInt(item.id, 10));
        });
        const removedCount = previousLength - window.PaperStore.cart.length;
        removableIds.forEach(qid => {
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        loadState.loading = false;
        loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.failedIds = (loadState.failedIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.missingIds = getMissingCartQuestionIds();
        loadState.error = buildCartQuestionLoadError(
            loadState.confirmedMissingIds,
            loadState.failedIds
        );
        saveCartToStorage();
        clampStoredPaperStreamPages();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (removedCount > 0 && window.showToast) {
            window.showToast(`已移除 ${removedCount} 道失效题目，其他已选题目已保留。`, 'success');
        }
    }

    window.changePaperStreamPage = async function (tabName, requestedPage) {
        if (!['all', 'selected'].includes(tabName)) return;

        if (tabName === 'selected') {
            window.PaperStore.streamPagination.selected.page = clampPaperStreamPage(
                requestedPage,
                getSelectedPaperTotalPages()
            );
            await ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
            return;
        }

        const allPagination = window.PaperStore.streamPagination.all;
        const targetPage = clampPaperStreamPage(requestedPage, allPagination.totalPages);
        if (targetPage === allPagination.page) return;
        const shouldRender = await fetchBankQuestions(targetPage);
        if (shouldRender) {
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
        }
    };

    // Switch Part 3 Tab ('all' or 'selected') while preserving each tab's page.
    window.switchPaperStreamTab = async function (tabName) {
        if (!['all', 'selected'].includes(tabName)) return;
        window.PaperStore.filters.tab = tabName;
        clampStoredPaperStreamPages();
        if (tabName === 'selected') {
            const loadingPromise = ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            await loadingPromise;
        }
        renderPart3QuestionStream();
        scrollPaperQuestionStreamToTop();
    };

    function getPaperQuestionAnswerState(q) {
        const answerExpanded = window.PaperStore.expandedAnswerIds.has(q.id);
        const answerLoading = window.PaperStore.answerLoadingIds.has(q.id);
        const answerError = window.PaperStore.answerErrors[q.id] || '';
        const answerCached = hasCachedPaperAnswer(q.id);
        const answerText = answerCached ? window.PaperStore.answerCache[q.id] : '';
        const answerAvailabilityKnown = typeof q.has_answer === 'boolean' || answerCached;
        const hasAnswer = Boolean((answerText || '').trim()) || q.has_answer === true || !answerAvailabilityKnown;

        let answerBodyHtml = '';
        if (answerExpanded) {
            if (answerLoading) {
                answerBodyHtml = `
                    <div class="flex items-center justify-center gap-2 py-5 text-xs text-slate-500 dark:text-slate-400" aria-live="polite">
                        <i class="fa-solid fa-spinner fa-spin text-brand-500"></i>
                        <span>正在加载答案与解析...</span>
                    </div>
                `;
            } else if (answerError) {
                answerBodyHtml = `
                    <div class="flex flex-wrap items-center justify-between gap-2 py-3 text-xs text-rose-600 dark:text-rose-300" role="alert">
                        <span><i class="fa-solid fa-circle-exclamation mr-1"></i>${escapeHtml(answerError)}</span>
                        <button type="button" onclick="window.retryPaperQuestionAnswer(${q.id})"
                            class="px-3 py-1.5 rounded-lg border border-rose-200 bg-white hover:bg-rose-50 font-semibold transition-colors dark:bg-slate-800 dark:border-rose-900/60 dark:hover:bg-slate-700">
                            重试
                        </button>
                    </div>
                `;
            } else if ((answerText || '').trim()) {
                answerBodyHtml = typeof window.parseMarkdownWithMath === 'function'
                    ? window.parseMarkdownWithMath(answerText, {}, {
                        field: 'answer_markdown', source: answerText, sourceQuestionId: q.id, originalSource: answerText,
                        references: Array.isArray(q.question_references) ? q.question_references : [],
                        isCurrent: () => window.PaperStore.answerCache[q.id] === answerText
                            && window.PaperStore.expandedAnswerIds.has(q.id)
                    })
                    : window.QSmithSafe.sanitizeRichHtml(answerText);
            } else {
                answerBodyHtml = '<p class="py-3 text-xs text-slate-400 italic">本题暂无答案与解析。</p>';
            }
        }
        return { answerExpanded, answerLoading, hasAnswer, answerBodyHtml };
    }

    function renderPaperAnswerMath(qid) {
        const answerEl = document.getElementById(`paper-q-answer-content-${qid}`);
        if (!answerEl || window.PaperStore.answerLoadingIds.has(qid)
                || window.PaperStore.answerErrors[qid] || typeof renderMathInElement !== 'function') return;
        try {
            renderMathInElement(answerEl, {
                delimiters: [
                    { left: '$$', right: '$$', display: true },
                    { left: '$', right: '$', display: false },
                    { left: '\\(', right: '\\)', display: false },
                    { left: '\\[', right: '\\]', display: true }
                ],
                throwOnError: false
            });
        } catch (e) { }
        initializeAutoFigureSizing(answerEl);
    }

    function refreshPaperQuestionReferenceStem(question) {
        if (window.PaperStore.cart.some(item => Number(item.id) === Number(question.id))) {
            schedulePaperReferenceCanvasRefresh();
        }
        const stem = document.getElementById(`paper-q-render-${question.id}`);
        if (!stem) return;
        const scrollLeft = stem.scrollLeft;
        const formulaScrolls = Array.from(stem.querySelectorAll('.katex-display')).map(node => node.scrollLeft);
        stem.innerHTML = formatQuestionContentHtml(question.content, question.id,
            getQuestionFigAlign(question), false, false, getQuestionFigSize(question), question.image_layouts || {});
        try {
            renderMathInElement(stem, {
                delimiters: [
                    {left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false},
                    {left: '\\(', right: '\\)', display: false}, {left: '\\[', right: '\\]', display: true}
                ], throwOnError: false
            });
            if (typeof window.adaptChoicesGridLayout === 'function') window.adaptChoicesGridLayout(stem);
        } catch (_) { }
        initializeAutoFigureSizing(stem);
        stem.scrollLeft = scrollLeft;
        Array.from(stem.querySelectorAll('.katex-display')).forEach((node, index) => {
            node.scrollLeft = formulaScrolls[index] || 0;
        });
    }

    let referenceCanvasFrame = null;
    let referenceCanvasPending = false;
    const referenceCanvasComposing = new Set();
    function hasActiveReferenceCanvasEditor(canvas) {
        if (!canvas) return false;
        for (const element of referenceCanvasComposing) {
            if (!element.isConnected) referenceCanvasComposing.delete(element);
            else if (canvas.contains(element)) return true;
        }
        const active = document.activeElement;
        return Boolean(active && canvas.contains(active) && (
            active.matches('input,textarea,select') || active.isContentEditable
            || active.closest('[contenteditable="true"],[contenteditable=""]')
        ));
    }
    function schedulePaperReferenceCanvasRefresh() {
        referenceCanvasPending = true;
        if (referenceCanvasFrame !== null) return;
        referenceCanvasFrame = requestAnimationFrame(() => {
            referenceCanvasFrame = null;
            const canvas = document.getElementById('paperCanvasSection');
            // Reference updates arrive independently of title/field input.
            // Replacing the canvas during focus or IME composition would lose
            // the editable node, caret and unfinished composition text.
            if (hasActiveReferenceCanvasEditor(canvas)) return;
            referenceCanvasPending = false;
            const scrollTop = canvas ? canvas.scrollTop : 0;
            window.renderPaperCanvas();
            if (canvas) canvas.scrollTop = scrollTop;
        });
    }
    if (typeof document.addEventListener === 'function') {
        document.addEventListener('compositionstart', event => {
            const canvas = document.getElementById('paperCanvasSection');
            if (canvas && canvas.contains(event.target)) referenceCanvasComposing.add(event.target);
        }, true);
        document.addEventListener('compositionend', event => {
            referenceCanvasComposing.delete(event.target);
            if (referenceCanvasPending) schedulePaperReferenceCanvasRefresh();
        }, true);
        document.addEventListener('blur', event => {
            const canvas = document.getElementById('paperCanvasSection');
            if (referenceCanvasPending && canvas && canvas.contains(event.target)) schedulePaperReferenceCanvasRefresh();
        }, true);
    }

    function updatePaperQuestionAnswer(qid) {
        const stream = document.getElementById('paperQuestionStream');
        const button = document.getElementById(`paper-answer-toggle-${qid}`);
        const section = document.getElementById(`paper-q-answer-${qid}`);
        const content = document.getElementById(`paper-q-answer-content-${qid}`);
        const q = window.PaperStore.questionsMap[qid];
        // A delayed response must not replace a newly selected page or workspace.
        if (!stream || !button || !section || !content || !q) return;
        const streamTop = stream.getBoundingClientRect().top;
        const anchor = Array.from(stream.querySelectorAll('.paper-resource-card'))
            .find(card => card.getBoundingClientRect().bottom > streamTop);
        const anchorTop = anchor ? anchor.getBoundingClientRect().top : null;
        const { answerExpanded, answerLoading, hasAnswer, answerBodyHtml } = getPaperQuestionAnswerState(q);
        const hint = answerExpanded ? '收起本题答案与解析' : (hasAnswer ? '查看本题答案与解析' : '本题暂无答案');
        button.setAttribute('aria-expanded', String(answerExpanded));
        button.setAttribute('aria-busy', String(answerLoading));
        button.setAttribute('data-tooltip', hint);
        button.disabled = !hasAnswer && !answerExpanded;
        button.classList.toggle('is-expanded', answerExpanded);
        button.querySelector('i').className = `fa-solid ${answerLoading ? 'fa-spinner fa-spin' : (answerExpanded ? 'fa-eye-slash' : 'fa-eye')}`;
        button.querySelector('span').textContent = answerLoading ? '加载中' : (answerExpanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'));
        section.hidden = !answerExpanded;
        content.innerHTML = answerBodyHtml;
        if (answerExpanded) renderPaperAnswerMath(qid);
        const collapseButton = document.getElementById('paperCollapseAnswersBtn');
        if (collapseButton) {
            const hasExpanded = Array.from(stream.querySelectorAll('.paper-answer-toggle'))
                .some(item => item.getAttribute('aria-expanded') === 'true');
            collapseButton.style.visibility = hasExpanded ? 'visible' : 'hidden';
            collapseButton.disabled = !hasExpanded;
        }
        // Measure at completion, so users can keep scrolling while the request runs.
        if (anchor && anchor.isConnected) {
            stream.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
        }
    }

    let paperStreamLayoutRevision = 0;
    let paperStreamLayoutFrame = null;

    // Render Part 3: Full-Width Question Stream
    function renderPart3QuestionStream() {
        const container = document.getElementById('paperQuestionStream');
        if (!container) return;
        const layoutRevision = ++paperStreamLayoutRevision;
        if (paperStreamLayoutFrame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(paperStreamLayoutFrame);
        paperStreamLayoutFrame = null;
        const savedScrollTop = container.scrollTop;
        const activeWorkspace = window.PaperStore.activeWorkspace;

        const cart = window.PaperStore.cart;
        const bankQuestions = window.PaperStore.bankQuestions;
        const currentTab = window.PaperStore.filters.tab || 'all';
        const candidateLabel = window.PaperStore.filters.keyword?.trim() || paperFilterCount() ? '筛选结果' : '全库试题';
        const pagination = window.PaperStore.streamPagination;
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        clampStoredPaperStreamPages();
        container.setAttribute(
            'aria-busy',
            (currentTab === 'all' ? pagination.all.loading : cartLoadState.loading) ? 'true' : 'false'
        );

        // Prepare one page while retaining the full-cart index for reorder actions.
        let displayEntries = [];
        let currentPage = pagination.all.page;
        let total = pagination.all.total;
        let totalPages = pagination.all.totalPages;
        if (currentTab === 'selected') {
            total = cart.length;
            totalPages = getSelectedPaperTotalPages();
            currentPage = clampPaperStreamPage(pagination.selected.page, totalPages);
            pagination.selected.page = currentPage;
            const startIndex = (currentPage - 1) * PAPER_STREAM_PAGE_SIZE;
            displayEntries = cart
                .slice(startIndex, startIndex + PAPER_STREAM_PAGE_SIZE)
                .map((item, pageIndex) => ({
                    question: window.PaperStore.questionsMap[item.id],
                    cartIndex: startIndex + pageIndex
                }))
                .filter(entry => Boolean(entry.question));
        } else {
            currentPage = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
            pagination.all.page = currentPage;
            displayEntries = bankQuestions.map(question => ({ question, cartIndex: -1 }));
        }
        const displayList = displayEntries.map(entry => entry.question);
        const hasVisibleExpandedAnswers = displayList.some(
            q => q && window.PaperStore.expandedAnswerIds.has(q.id)
        );

        let html = `
            <!-- Part 3 Stream Header Bar -->
            <div id="paperQuestionStreamTop" class="flex flex-wrap items-center justify-between gap-2 pb-3 mb-4 border-b border-slate-200/60 dark:border-slate-700/60">
                <div class="ui-seg paper-stream-tabs" role="tablist">
                    <button type="button" onclick="switchPaperStreamTab('all')" aria-selected="${currentTab === 'all'}" role="tab"
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'all' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        ${candidateLabel} (${Number.isInteger(pagination.all.total) ? pagination.all.total : '—'})
                    </button>
                    <button type="button" onclick="switchPaperStreamTab('selected')" aria-selected="${currentTab === 'selected'}" role="tab"
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'selected' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        已选试题 (${cart.length})
                    </button>
                </div>

                <div class="flex flex-wrap items-center justify-end gap-3">
                    <button type="button" id="paperCollapseAnswersBtn" onclick="window.collapseAllPaperAnswers()"
                        aria-label="收起全部答案" title="收起全部答案" ${hasVisibleExpandedAnswers ? '' : 'disabled'}
                        style="visibility: ${hasVisibleExpandedAnswers ? 'visible' : 'hidden'}"
                        class="paper-collapse-answers text-xs font-medium text-slate-500 hover:text-brand-600">
                        <i class="fa-solid fa-eye-slash" aria-hidden="true"></i>
                    </button>
                </div>
            </div>
        `;

        if (currentTab === 'all' && pagination.all.loading) {
            html += `
                <div class="ui-state ui-state-loading min-h-[220px] rounded-2xl border border-slate-200/80 bg-white/60 dark:border-slate-700 dark:bg-slate-800/50" role="status" aria-live="polite">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-spinner fa-spin"></i></span>
                    <strong class="ui-state-title">正在加载题库第 ${pagination.all.retryPage || 1} 页</strong>
                    <span class="ui-state-description">正在读取当前筛选条件下的题目资源。</span>
                </div>
            `;
            container.innerHTML = html;
            return;
        }

        if (currentTab === 'all' && pagination.all.error) {
            html += `
                <div class="ui-state ui-state-error min-h-[220px] rounded-2xl border border-rose-200 bg-rose-50/60 px-5 dark:border-rose-900/60 dark:bg-rose-950/30" role="alert">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-circle-exclamation"></i></span>
                    <strong class="ui-state-title">${escapeHtml(pagination.all.error)}</strong>
                    <span class="ui-state-description">${Number.isInteger(pagination.all.total)
                        ? `上次成功加载时共 ${pagination.all.total} 题，本次请求尚未完成。`
                        : '当前筛选结果总数尚未确认。'}</span>
                    <button type="button" onclick="window.retryPaperBankQuestions()" class="ui-state-action">重新加载</button>
                </div>
            `;
            container.innerHTML = html;
            return;
        }

        if (currentTab === 'selected' && cartLoadState.error) {
            html += `
                <div class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                    <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${escapeHtml(cartLoadState.error)}</span>
                    <span class="flex flex-wrap items-center gap-2">
                        <button type="button" onclick="window.retryPaperCartQuestions()" ${cartLoadState.loading ? 'disabled' : ''} aria-busy="${cartLoadState.loading ? 'true' : 'false'}" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 disabled:cursor-wait disabled:opacity-60 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
                        ${(cartLoadState.confirmedMissingIds || []).length > 0 ? `
                            <button type="button" onclick="window.removeMissingPaperCartQuestions()" class="rounded-lg border border-rose-300 bg-white px-3 py-1.5 font-semibold text-rose-600 hover:bg-rose-50 dark:border-rose-800 dark:bg-slate-800 dark:text-rose-300 dark:hover:bg-slate-700">只移除确认失效题</button>
                        ` : ''}
                    </span>
                </div>
            `;
        } else if (currentTab === 'selected' && cartLoadState.loading) {
            html += `
                <div class="mb-4 flex items-center gap-2 rounded-xl border border-brand-200 bg-brand-50/60 px-4 py-3 text-xs text-brand-700 dark:border-brand-900/60 dark:bg-brand-900/30 dark:text-brand-200" role="status" aria-live="polite">
                    <i class="fa-solid fa-spinner fa-spin"></i><span>正在加载已选题目...</span>
                </div>
            `;
        }

        if (displayList.length === 0) {
            const emptyTitle = currentTab === 'selected'
                ? (cart.length > 0 ? '已选题目暂未载入' : '尚未选择试题')
                : '未找到符合条件的题目';
            const emptyDescription = currentTab === 'selected'
                ? (cart.length > 0 ? '请重新加载已选题目后再预览或导出试卷。' : `从「${candidateLabel}」中加入的题目会按卷面顺序显示。`)
                : '请在上方调节学段、章节、题型、复杂度或搜索条件。';
            html += `
                <div class="ui-state ui-state-empty py-20 bg-white/50 backdrop-blur-md rounded-2xl border border-dashed border-slate-300 dark:bg-slate-800/40 dark:border-slate-700">
                    <div class="ui-state-icon w-12 h-12 rounded-2xl bg-brand-50 text-brand-500 flex items-center justify-center text-xl dark:bg-slate-800">
                        <i class="fa-solid fa-folder-open"></i>
                    </div>
                    <h4 class="ui-state-title font-semibold text-slate-700 dark:text-slate-200">${emptyTitle}</h4>
                    <p class="ui-state-description text-xs text-slate-500 max-w-xs text-center">${emptyDescription}</p>
                </div>
            `;
            html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
            container.innerHTML = html;
            return;
        }

        html += `<div class="space-y-4">`;

        displayEntries.forEach((entry) => {
            const q = entry.question;
            const cartIndex = entry.cartIndex;
            const inCart = window.isInCart(q.id);
            const cartItem = cart.find(it => it.id === q.id);
            const currentScore = cartItem ? cartItem.score : (q.question_type === 'detailed_answer' ? 12 : 5);
            const qTypeLabel = getQuestionTypeCn(q.question_type);

            const complexityTier = Number(q.effective_complexity?.tier ?? q.effective_complexity_tier ?? q.complexity_tier);
            const complexitySource = String(q.effective_complexity?.source || q.effective_complexity_source || q.complexity_source || '').trim();
            const complexitySourceLabels = {
                manual: '教师显式确认', rubric_ai: '依据结构 rubric 评估',
                legacy_mapped: '旧难度字段映射', provenance_prior: '来源先验推断',
                stem_only: '仅依据题干推断', unknown: '来源未确认'
            };
            const complexitySourceLabel = complexitySourceLabels[complexitySource] || '来源未确认';
            const complexityBadge = Number.isInteger(complexityTier) && complexityTier >= 1 && complexityTier <= 4
                ? `<span class="paper-complexity-provenance ${complexitySource === 'manual' ? 'is-confirmed' : complexitySource === 'rubric_ai' ? 'is-assessed' : 'is-inferred'}" title="${escapeHtml(complexitySourceLabel)}" aria-label="复杂度 T${complexityTier}，${escapeHtml(complexitySourceLabel)}">${complexitySource === 'manual' ? '实线' : complexitySource === 'rubric_ai' ? 'rubric' : '虚线'} T${complexityTier}</span>` : '';
            const usageCount = q.usage_count || 0;
            const questionSource = typeof q.source === 'string' ? q.source.trim() : '';
            const examLabel = typeof window.examTypeLabel === 'function'
                ? window.examTypeLabel(q.exam_type) : (q.exam_type === 'real_exam' ? '真题' : q.exam_type === 'practice' ? '非真题' : '未判定');
            const primaryPath = [q.category_compulsory, q.category_chapter, q.category_knowledge].filter(Boolean).join(' · ');
            const additionalPathBadges = typeof window.renderSubKnowledgeBadges === 'function'
                ? window.renderSubKnowledgeBadges(q.sub_knowledge, true) : '';
            const semanticTopicBadges = (Array.isArray(q.topic_matches) ? q.topic_matches : [])
                .slice(0, 4)
                .map(topic => `<span class="ui-tag ui-tag-warn" title="${escapeHtml(topic.domain || '专题')}"><i class="fa-solid fa-tag text-[8px]" aria-hidden="true"></i>${escapeHtml(topic.name || '')}</span>`)
                .join('');
            seedPaperAnswerCache(q);
            const { answerExpanded, answerLoading, hasAnswer, answerBodyHtml } = getPaperQuestionAnswerState(q);

            const cardBorderClass = inCart 
                ? 'border-brand-500 ring-2 ring-brand-500/20 bg-brand-50/10 dark:border-brand-500/60 dark:bg-brand-900/20'
                : 'border-slate-200/80 hover:border-brand-200/80 bg-white/80 dark:bg-slate-800/80 dark:border-slate-700/70';

            html += `
                <div data-paper-question-id="${q.id}" class="paper-resource-card p-5 rounded-2xl border ${cardBorderClass} shadow-sm hover:shadow-md transition-all">
                    <!-- Card Top Controls Bar -->
                    <div class="paper-resource-header">
                        <div class="paper-resource-heading">
                            <span class="font-bold text-slate-800 dark:text-slate-100 text-sm">#${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)}</span>
                            <span class="px-2 py-0.5 rounded-lg text-xs font-semibold bg-brand-50 text-brand-600 border border-brand-200/50 dark:bg-brand-900/30 dark:text-brand-200 dark:border-brand-900/50">${escapeHtml(qTypeLabel)}</span>
                                ${inCart && window.PaperStore.meta && window.PaperStore.meta.paper_type === 'physics_custom' ? `
                                    <button type="button" class="paper-custom-drag-handle" onpointerdown="window.beginCustomQuestionDrag(event, ${q.id})" aria-label="拖动本题到知识点分组" title="按住拖到知识点分组">
                                        <i class="fa-solid fa-grip-vertical" aria-hidden="true"></i><span>拖动归组</span>
                                    </button>
                                ` : ''}
                                ${inCart && currentTab === 'selected' ? `
                                    <button onclick="window.movePaperQuestion(${cartIndex}, 'up')" ${cartIndex === 0 ? 'disabled' : ''}
                                        class="paper-resource-reorder" title="上移" aria-label="上移本题">
                                        <i class="fa-solid fa-arrow-up text-xs"></i>
                                    </button>
                                    <button onclick="window.movePaperQuestion(${cartIndex}, 'down')" ${cartIndex === cart.length - 1 ? 'disabled' : ''}
                                        class="paper-resource-reorder" title="下移" aria-label="下移本题">
                                        <i class="fa-solid fa-arrow-down text-xs"></i>
                                    </button>
                                ` : ''}

                        </div>

                        <div class="paper-resource-actions">
                            <button type="button" id="paper-answer-toggle-${q.id}"
                                onclick="window.togglePaperQuestionAnswer(${q.id})"
                                aria-expanded="${answerExpanded ? 'true' : 'false'}"
                                aria-controls="paper-q-answer-${q.id}" aria-busy="${answerLoading ? 'true' : 'false'}"
                                ${!hasAnswer && !answerExpanded ? 'disabled' : ''}
                                title="${answerExpanded ? '收起本题答案与解析' : (hasAnswer ? '查看本题答案与解析' : '本题暂无答案')}"
                                class="paper-answer-toggle ${answerExpanded ? 'is-expanded' : ''}">
                                <i class="fa-solid ${answerLoading ? 'fa-spinner fa-spin' : (answerExpanded ? 'fa-eye-slash' : 'fa-eye')}" aria-hidden="true"></i>
                                <span>${answerLoading ? '加载中' : (answerExpanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'))}</span>
                            </button>

                            ${inCart ? `
                                ${typeof customSectionSelectHtml === 'function' ? customSectionSelectHtml(q.id) : ''}
                                <!-- Score Selector -->
                                <label class="paper-score-pill">
                                    <input type="number" min="1" max="100" value="${currentScore}" 
                                        onchange="window.updatePaperQuestionScore(${q.id}, this.value)"
                                        aria-label="题目 #${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)} 的分值"
                                        class="text-center text-xs font-semibold rounded-md">
                                    <span aria-hidden="true">分</span>
                                </label>

                                <!-- Remove Button -->
                                <button onclick="window.removeFromCart(${q.id})" 
                                    class="paper-cart-action is-selected" title="点击移出试卷" aria-label="已入卷，点击移出本题">
                                    <i class="fa-solid fa-check text-xs"></i>
                                    <span>已入卷</span>
                                </button>
                            ` : `
                                <!-- Add Button -->
                                <button onclick="window.addToCart(${q.id})" 
                                    class="paper-cart-action">
                                    <i class="fa-solid fa-plus text-xs"></i>
                                    <span>加入试卷</span>
                                </button>
                            `}
                        </div>
                    </div>

                    <div class="paper-resource-meta">
                        ${complexityBadge}
                        <span class="paper-resource-category" title="${escapeHtml(primaryPath)}">${escapeHtml(primaryPath)}</span>
                        <span class="paper-resource-exam-type" title="真题类型">${escapeHtml(examLabel)}</span>
                        ${additionalPathBadges}
                        ${semanticTopicBadges}
                        ${usageCount ? `<span class="paper-resource-usage">引用 ${escapeHtml(usageCount)} 次</span>` : ''}
                    </div>
                    ${questionSource ? `<p class="paper-resource-source" data-tooltip="${escapeHtml(questionSource)}" data-tooltip-variant="paper-source"><span class="paper-resource-source-text">来源：${escapeHtml(questionSource)}</span></p>` : ''}

                    <!-- Full Question Render Content -->
                    <div class="question-full-render-box text-sm leading-relaxed text-slate-800 dark:text-slate-100 overflow-x-auto select-text" id="paper-q-render-${q.id}">
                        ${formatQuestionContentHtml(q.content, q.id, getQuestionFigAlign(q), false, false, getQuestionFigSize(q), q.image_layouts || {})}
                    </div>

                        <section id="paper-q-answer-${q.id}" ${answerExpanded ? '' : 'hidden'}
                            role="region"
                            aria-label="题目 #${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)} 的参考答案与解析"
                            class="mt-4 pt-4 border-t border-dashed border-brand-200/80 dark:border-brand-900/70">
                            <div class="mb-2 flex items-center gap-2 text-xs font-bold text-brand-700 dark:text-brand-200">
                                <i class="fa-solid fa-signature"></i>
                                <span>参考答案与解析</span>
                            </div>
                            <div class="paper-answer-render-box rounded-xl border border-brand-100 bg-brand-50/40 px-4 py-3 text-sm leading-relaxed text-slate-800 overflow-x-auto select-text dark:border-brand-900/60 dark:bg-brand-900/20 dark:text-slate-100">
                                <div id="paper-q-answer-content-${q.id}">${answerBodyHtml}</div>
                            </div>
                        </section>
                </div>
            `;
        });

        html += `</div>`;
        html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
        container.innerHTML = html;

        // Render a few full cards per frame when entering a page at its top.
        // Rebuilds that preserve a scrolled viewport stay synchronous so a later
        // callback cannot overwrite scrolling performed after an add/remove.
        const layoutQuestion = q => {
            const el = document.getElementById(`paper-q-render-${q.id}`);
            if (el) {
                const pointMeta = document.createElement('div');
                renderKnowledgePointBadges(pointMeta, q.knowledge_points || [], currentTab === 'all' ? KnowledgePointState.filter('paper') : null, true);
                if (pointMeta.childNodes.length) el.before(pointMeta);
            }
            if (el && typeof renderMathInElement === 'function') {
                try {
                    renderMathInElement(el, {
                        delimiters: [
                            { left: '$$', right: '$$', display: true },
                            { left: '$', right: '$', display: false },
                            { left: '\\(', right: '\\)', display: false },
                            { left: '\\[', right: '\\]', display: true }
                        ],
                        throwOnError: false
                    });
                    if (typeof window.adaptChoicesGridLayout === 'function') {
                        window.adaptChoicesGridLayout(el);
                    }
                } catch (e) { }
            }

            if (window.PaperStore.expandedAnswerIds.has(q.id)) renderPaperAnswerMath(q.id);
        };
        if (savedScrollTop > 0 || displayList.length <= 6 || typeof requestAnimationFrame !== 'function') {
            displayList.forEach(layoutQuestion);
            initializeAutoFigureSizing(container);
            container.scrollTop = savedScrollTop;
        } else {
            container.setAttribute('aria-busy', 'true');
            let nextIndex = 0;
            const renderNextCards = () => {
                paperStreamLayoutFrame = null;
                if (layoutRevision !== paperStreamLayoutRevision || container.isConnected === false
                        || document.getElementById('paperQuestionStream') !== container) return;
                if (window.PaperStore.activeWorkspace !== activeWorkspace) {
                    container.setAttribute('aria-busy', 'false');
                    return;
                }
                const end = Math.min(nextIndex + 6, displayList.length);
                while (nextIndex < end) {
                    const question = displayList[nextIndex++];
                    layoutQuestion(question);
                    const card = document.getElementById(`paper-q-render-${question.id}`);
                    if (card) initializeAutoFigureSizing(card);
                }
                if (nextIndex < displayList.length) paperStreamLayoutFrame = requestAnimationFrame(renderNextCards);
                else {
                    const state = window.PaperStore;
                    const stillLoading = state.filters?.tab === 'selected'
                        ? state.cartQuestionLoad?.loading : state.streamPagination?.all?.loading;
                    container.setAttribute('aria-busy', stillLoading ? 'true' : 'false');
                }
            };
            renderNextCards();
        }
    }

    // Render Part 4: Right A4 Canvas & Action Bar
    window.renderPaperCanvas = function () {
        const container = document.getElementById('paperCanvasSection');
        if (!container) return;

        if (window.activeA4PaginationResizeObserver) {
            window.activeA4PaginationResizeObserver.disconnect();
            window.activeA4PaginationResizeObserver = null;
        }
        if (window.activeA4PaginationFrame && typeof cancelAnimationFrame === 'function') {
            cancelAnimationFrame(window.activeA4PaginationFrame);
        }
        window.activeA4PaginationFrame = null;
        window.scheduleActiveA4Repagination = null;

        // 保存更新前的 A4 画布与外层 Section 滚动位置，解决重绘导致的视口跳回第一页问题
        const oldSheet = document.getElementById('a4PaperPreviewSheet');
        const savedSheetScrollTop = oldSheet ? oldSheet.scrollTop : 0;
        const savedContainerScrollTop = container ? container.scrollTop : 0;

        const cart = window.PaperStore.cart;
        const meta = window.PaperStore.meta;
        const missingCartQuestionIds = getMissingCartQuestionIds();
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        const unavailableCartQuestionIds = Array.from(new Set([
            ...missingCartQuestionIds,
            ...(cartLoadState.confirmedMissingIds || []),
            ...(cartLoadState.failedIds || [])
        ].map(qid => parseInt(qid, 10)).filter(qid => qid > 0)));
        const cartIncomplete = Boolean(cartLoadState.loading)
            || unavailableCartQuestionIds.length > 0;

        const {totalScore, totalCount, counts} = cartStatistics(cart);

        let aiAnalysisBanner = '';
        if (meta.ai_analysis) {
            aiAnalysisBanner = `
                <div class="mb-4 p-3.5 rounded-2xl border border-brand-200/80 bg-brand-50/50 backdrop-blur-md shadow-sm dark:bg-brand-900/40 dark:border-brand-900 transition-all">
                    <div class="flex items-center justify-between mb-1.5 pb-1 border-b border-brand-200/50 dark:border-brand-900/60">
                        <div class="flex items-center space-x-1.5 text-xs font-bold text-brand-700 dark:text-brand-200">
                            <i class="fa-solid fa-brain text-brand-500"></i>
                            <span>选题依据与覆盖情况 (${escapeHtml(meta.ai_model_used || 'AI')})</span>
                        </div>
                        <button onclick="window.clearAiAnalysis()" class="text-xs text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 px-1.5 py-0.5 rounded-md hover:bg-slate-200/60 font-medium transition-all" title="关闭分析框">
                            <i class="fa-solid fa-xmark mr-1"></i>关闭分析
                        </button>
                    </div>
                    <div class="text-xs text-slate-700 dark:text-slate-300 whitespace-pre-wrap leading-relaxed">${escapeHtml(meta.ai_analysis)}</div>
                </div>
            `;
        }

        const cartLoadBanner = cartIncomplete ? `
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${cartLoadState.loading
                    ? '正在向服务端核验完整卷面，预览、保存与导出已暂停。'
                    : `${escapeHtml(cartLoadState.error || `有 ${unavailableCartQuestionIds.length} 道已选题目尚未完成核验。`)} 卷面预览、保存与导出已暂停。`}</span>
                <button type="button" onclick="window.retryPaperCartQuestions()" ${cartLoadState.loading ? 'disabled' : ''} aria-busy="${cartLoadState.loading ? 'true' : 'false'}" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 disabled:cursor-wait disabled:opacity-60 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
            </div>
        ` : '';

        container.innerHTML = `
            <!-- Controls and A4 pages share one scroll area. -->
            <div class="flex-1 min-h-0 overflow-y-auto custom-scrollbar pt-1 pb-10 flex flex-col items-center" id="a4PaperPreviewSheet">
            <div class="paper-preview-actions w-full shrink-0 mb-3">
                ${aiAnalysisBanner}
                ${cartLoadBanner}
                <div class="paper-preview-action-card">
                    <!-- Row 1: Header Stats & Solution Space Config -->
                    <div class="paper-preview-stats-row">
                        <div class="paper-preview-stats-inner">
                            <div class="flex items-center space-x-1.5 px-3 py-1 rounded-xl bg-brand-50 text-brand-700 font-bold text-sm border border-brand-200/60 dark:bg-brand-900/40 dark:text-brand-200 dark:border-brand-900">
                                <span>${cartIncomplete ? '已加载总分' : '总分'}: ${totalScore} 分</span>
                                <span class="text-slate-400 font-normal">|</span>
                                <span>${cartIncomplete ? `已加载 ${totalCount} / 已选 ${cart.length} 题` : `${totalCount} 题`}</span>
                            </div>
                            <div class="paper-difficulty-summary">
                                ${counts.map((count,i) => `<span class="cr-badge cr-t${i+1}">T${i+1} · ${count}</span>`).join('')}
                            </div>
                            <!-- Solution Space Selector -->
                            <div class="paper-solution-space-control">
                                <span class="text-slate-500 font-semibold dark:text-slate-300 flex items-center space-x-1">
                                    <i class="fa-solid fa-arrows-up-down text-brand-500"></i>
                                    <span>留白:</span>
                                </span>
                                <select onchange="window.updateGlobalSolutionSpace(this.value)"
                                    class="px-2 py-1 text-sm rounded-xl border border-brand-200/80 bg-brand-50/60 text-brand-900 font-bold focus:ring-2 focus:ring-brand-500 focus:outline-none dark:bg-brand-900/50 dark:border-brand-900 dark:text-brand-200">
                                    ${meta.paper_type === 'exam_19' ? `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="3.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 3.0) ? 'selected' : ''}>3 cm (紧凑留白)</option>
                                    ` : `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="7.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 7.0) ? 'selected' : ''}>7 cm (标准留白)</option>
                                    `}
                                    ${![0, meta.paper_type === 'exam_19' ? 3 : 7].includes(normalizePaperSolutionSpace(meta.solution_space_default, meta.paper_type === 'exam_19' ? 0 : 7)) ? `<option selected value="${normalizePaperSolutionSpace(meta.solution_space_default).toFixed(1)}">${normalizePaperSolutionSpace(meta.solution_space_default).toFixed(1)} cm (自定义)</option>` : ''}
                                </select>
                                <input type="number" min="0" max="30" step="0.5" aria-label="全卷解答题留白厘米，0到30" title="可手动输入0到30厘米" value="${normalizePaperSolutionSpace(meta.solution_space_default, meta.paper_type === 'exam_19' ? 0 : 7).toFixed(1)}" onchange="window.updateGlobalSolutionSpace(this.value)" class="paper-global-solution-input w-16 px-1 py-1 rounded border border-brand-200 text-center"><span>cm</span>
                            </div>
                        </div>
                    </div>

                    <div class="paper-preview-action-row paper-preview-export-row">
                        <div class="paper-export-actions">
                            <button type="button" onclick="exportPaperPdf('paper')" ${totalCount > 0 && !cartIncomplete ? '' : 'disabled'} class="glass-btn"><i aria-hidden="true" class="fa-solid fa-file-pdf"></i><span>PDF 预览</span></button>
                            <button type="button" onclick="exportPaperWord()" ${totalCount > 0 && !cartIncomplete ? '' : 'disabled'} class="glass-btn"><i aria-hidden="true" class="fa-solid fa-file-word"></i><span>Word 导出</span></button>
                            <button type="button" onclick="exportPaperBundle()" ${totalCount > 0 && !cartIncomplete ? '' : 'disabled'} class="glass-btn"><i aria-hidden="true" class="fa-solid fa-box-archive"></i><span>LaTeX 打包</span></button>
                            ${meta.paper_type === 'exam_19' ? `<button type="button" onclick="exportPaperPdf('sheet')" ${totalCount > 0 && !cartIncomplete ? '' : 'disabled'} class="glass-btn"><i aria-hidden="true" class="fa-solid fa-file-lines"></i><span>答题卡 PDF</span></button>` : ''}
                        </div>
                        <div class="paper-primary-actions">
                            <button type="button" onclick="window.clearCart()" ${cart.length ? '' : 'disabled'} class="glass-btn paper-clear-action"><i aria-hidden="true" class="fa-solid fa-trash-can"></i><span>清空卷面</span></button>
                            <button type="button" onclick="savePaperToDb()" ${cart.length ? '' : 'disabled'} class="glass-btn-primary"><i aria-hidden="true" class="fa-solid fa-floppy-disk"></i><span>保存试卷</span></button>
                        </div>
                    </div>
                    ${cart.length ? '' : '<p class="paper-empty-hint">从左侧加入题目后，即可保存和导出。</p>'}

                </div>
            </div>

            <!-- A4 pages remain direct children for measured pagination. -->
                ${cartIncomplete ? `
                    <div class="m-auto max-w-sm rounded-2xl border border-dashed border-amber-300 bg-white/80 px-6 py-8 text-center text-amber-800 shadow-sm dark:border-amber-800 dark:bg-slate-900/70 dark:text-amber-200">
                        <i class="fa-solid fa-file-circle-exclamation mb-3 text-2xl"></i>
                        <p class="text-sm font-semibold">卷面题目尚未完整加载</p>
                        <p class="mt-1 text-xs opacity-80">重新加载成功后才会显示完整 A4 预览。</p>
                    </div>
                ` : cart.length === 0 ? '<div class="paper-empty-skeleton"><div class="paper-skeleton-lines"><i></i><i></i><i></i></div><div class="ui-state ui-state-empty"><strong class="ui-state-title">先选几道题，开始组卷</strong><span class="ui-state-description">在左侧点击“加入试卷”，这里会显示实时卷面。</span></div></div>' : generateA4PaperPagesHtml(cart, meta, totalCount, totalScore)}
            </div>
        `;

        // Render math in A4 sheet
        const sheet = document.getElementById('a4PaperPreviewSheet');
        applyPaperPreviewZoom(sheet);
        if (sheet && typeof renderMathInElement === 'function') {
            try {
                renderMathInElement(sheet, {
                    delimiters: [
                        { left: '$$', right: '$$', display: true },
                        { left: '$', right: '$', display: false },
                        { left: '\\(', right: '\\)', display: false },
                        { left: '\\[', right: '\\]', display: true }
                    ],
                    throwOnError: false
                });
                if (typeof window.adaptChoicesGridLayout === 'function') {
                    window.adaptChoicesGridLayout(sheet);
                }
            } catch (e) { }
        }
        initializeAutoFigureSizing(sheet);
        if (sheet && !cartIncomplete) {
            rebalanceA4PaperPages(sheet, meta, totalCount, totalScore);

            let resizeObserver = null;
            const repaginateAfterLayoutChange = () => {
                if (!sheet.isConnected || window.scheduleActiveA4Repagination !== repaginateAfterLayoutChange) {
                    if (resizeObserver) resizeObserver.disconnect();
                    if (window.activeA4PaginationResizeObserver === resizeObserver) {
                        window.activeA4PaginationResizeObserver = null;
                    }
                    return;
                }
                if (typeof window.applyPaperPreviewZoom === 'function') window.applyPaperPreviewZoom(sheet);
                // The drag placeholder changes block heights. Keep pages still
                // until drop/cancel removes it and renders the final cart.
                if (draggedItemData) return;
                // A resize pointer owns the live image width. Repaginating now
                // would move the page under the pointer; the commit rerenders.
                if (sheet.querySelector('.mb-image-resizer.is-resizing')) return;
                if (window.activeA4PaginationFrame) return;
                if (typeof requestAnimationFrame === 'function') {
                    const frame = requestAnimationFrame(() => {
                        if (window.activeA4PaginationFrame === frame) window.activeA4PaginationFrame = null;
                        if (sheet.isConnected && !draggedItemData
                                && window.scheduleActiveA4Repagination === repaginateAfterLayoutChange) {
                            rebalanceA4PaperPages(sheet, meta, totalCount, totalScore);
                        }
                    });
                    window.activeA4PaginationFrame = frame;
                } else {
                    rebalanceA4PaperPages(sheet, meta, totalCount, totalScore);
                }
            };
            window.scheduleActiveA4Repagination = repaginateAfterLayoutChange;

            if (typeof ResizeObserver !== 'undefined') {
                resizeObserver = new ResizeObserver(repaginateAfterLayoutChange);
                resizeObserver.observe(sheet);
                sheet.querySelectorAll('.paper-page-block').forEach(block => resizeObserver.observe(block));
                const header = sheet.querySelector('.paper-page-header');
                if (header) resizeObserver.observe(header);
                window.activeA4PaginationResizeObserver = resizeObserver;
            }
            sheet.querySelectorAll('img').forEach(image => {
                if (!image.complete) {
                    image.addEventListener('load', repaginateAfterLayoutChange, { once: true });
                    image.addEventListener('error', repaginateAfterLayoutChange, { once: true });
                }
            });
            if (document.fonts && document.fonts.ready) {
                document.fonts.ready.then(repaginateAfterLayoutChange).catch(() => {});
            }
        }

        // 恢复更新前的滚动位置，保证调排版/留白/格式时在原视口位置零跳跃渲染
        const restoreScroll = () => {
            const newSheet = document.getElementById('a4PaperPreviewSheet');
            if (!sheet || newSheet !== sheet || sheet.isConnected === false) return;
            if (savedSheetScrollTop > 0) {
                newSheet.scrollTop = savedSheetScrollTop;
            }
            const curContainer = document.getElementById('paperCanvasSection');
            if (curContainer && savedContainerScrollTop > 0) {
                curContainer.scrollTop = savedContainerScrollTop;
            }
        };

        restoreScroll();
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(restoreScroll);
        }
    };

    function renderA4Header(meta, totalCount, totalScore, totalPages) {
        const isExamType = (meta.paper_type === 'exam' || meta.paper_type === 'exam_19');
        return `
            <!-- Top Secret Mark Bar -->
            ${isExamType ? `
                ${meta.show_secret !== false ? `
                    <div class="group relative flex justify-between items-center mb-3 text-xs font-serif font-bold text-slate-800 pb-1 border border-transparent hover:border-amber-300 hover:bg-amber-50/40 px-2 py-0.5 rounded-lg transition-all duration-200 cursor-default">
                        <span>绝密★启用前</span>
                        <button type="button" onclick="updatePaperMeta('show_secret', false)" 
                                title="点击移除绝密标记"
                                class="opacity-0 group-hover:opacity-100 absolute top-0.5 right-1 bg-amber-500 hover:bg-amber-600 text-white text-xs font-sans px-2 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除标记</span>
                        </button>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_secret', true)" 
                         title="点击恢复绝密标记"
                         class="paper-header-restore-control paper-secret-restore mb-3 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-lg py-0.5 px-2 text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center space-x-1.5 w-fit">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-xs transition-transform"></i>
                        <span class="font-sans font-medium text-xs">已移除绝密标记 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}

            <!-- Exam Header Title & Subject -->
            <div class="title-header-group text-center mb-3">
                <h1 contenteditable="true"
                    oninput="updatePaperMeta('title', this.innerText)"
                    onblur="saveMetaToStorage()"
                    title="点击直接在试卷上修改主标题"
                    placeholder="+ 点击在此直接添加主标题"
                    class="canvas-meta-title text-2xl font-bold tracking-normal text-slate-900 font-serif mb-1.5 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 py-0.5 transition-all cursor-text inline-block min-w-[200px]"
                    spellcheck="false">${(meta.title && meta.title.trim()) ? escapeHtml(meta.title) : ''}</h1>
                <div contenteditable="true"
                     oninput="updatePaperMeta('subject_label', this.innerText)"
                     onblur="saveMetaToStorage()"
                     title="点击修改科目名称，清空后在试卷上隐藏"
                     placeholder="+ 点击添加科目名称"
                     class="canvas-meta-subject text-xl font-bold text-slate-900 font-serif my-2 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 py-0.5 transition-all cursor-text inline-block min-w-[120px]"
                     spellcheck="false">${escapeHtml(paperSubjectLabel(meta))}</div>
                <div contenteditable="true"
                     oninput="updatePaperMeta('subtitle', this.innerText)"
                     onblur="saveMetaToStorage()"
                     title="点击直接在试卷上修改副标题/备注"
                     placeholder="+ 点击在此直接添加副标题 / 备注"
                     class="canvas-meta-subtitle text-sm font-bold font-serif text-slate-900 my-1.5 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 py-0.5 transition-all cursor-text min-w-[140px] inline-block"
                     spellcheck="false">${(meta.subtitle && meta.subtitle.trim()) ? escapeHtml(meta.subtitle) : ''}</div>
            </div>

            ${isExamType ? `
                <div class="text-[12px] text-center font-serif text-slate-800 mb-4">
                    本试卷共 <span data-paper-total-pages>${totalPages}</span> 页，${totalCount} 题。全卷满分 ${totalScore} 分。考试用时 120 分钟。
                </div>

                <!-- Standard LaTeX Notice Block with Interactive Toggle -->
                ${meta.show_notice !== false ? `
                    <div class="group relative mb-5 text-[11.5px] leading-relaxed font-serif text-slate-800 border border-transparent hover:border-amber-300 hover:bg-amber-50/40 p-2.5 rounded-xl transition-all duration-200 cursor-default">
                        <button type="button" onclick="updatePaperMeta('show_notice', false)" 
                                title="点击移除注意事项"
                                class="opacity-0 group-hover:opacity-100 absolute -top-2.5 right-2 bg-amber-500 hover:bg-amber-600 text-white text-xs font-sans px-2.5 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除注意事项</span>
                        </button>
                        <div class="font-bold mb-1 text-slate-900 text-[12px]">注意事项：</div>
                        <ol class="list-decimal list-inside space-y-0.5 text-slate-800 pl-4">
                            <li>答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。</li>
                            <li>回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。</li>
                            <li>考试结束后，将本试卷和答题卡一并交回。</li>
                        </ol>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_notice', true)" 
                         title="点击恢复注意事项"
                         class="paper-header-restore-control paper-notice-restore mb-4 my-2 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-xl p-2 text-center text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center justify-center space-x-1.5">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-sm transition-transform"></i>
                        <span class="font-sans font-medium text-xs">已移除注意事项 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}
        `;
    }

    function paginatePaperBlocksByHeight(blocks, firstPageLimit, laterPageLimit) {
        const pages = [];
        let currentPage = [];
        let currentHeight = 0;
        const minimumHeight = block => block.spaceHeight > 0
            ? block.height - block.spaceHeight + (block.minimumFirstSpaceHeight || 0) : block.height;
        const finishPage = () => {
            pages.push(currentPage);
            currentPage = [];
            currentHeight = 0;
        };

        blocks.forEach((block, index) => {
            let pageLimit = pages.length === 0 ? firstPageLimit : laterPageLimit;
            const nextBlock = blocks[index + 1];
            const keepWithNextHeight = (
                block.type === 'section_title'
                && nextBlock
                && nextBlock.type === 'question'
                && nextBlock.qType === block.qType
            ) ? block.height + minimumHeight(nextBlock) : minimumHeight(block);
            const wouldOverflow = currentHeight + minimumHeight(block) > pageLimit;
            const wouldOrphanHeading = currentHeight + keepWithNextHeight > pageLimit;
            const headingPairFitsLaterPage = (
                block.type === 'section_title'
                && currentPage.length === 0
                && pages.length === 0
                && keepWithNextHeight > firstPageLimit
                && keepWithNextHeight <= laterPageLimit
            );
            if (headingPairFitsLaterPage) {
                pages.push([]);
                pageLimit = laterPageLimit;
            }
            const keepOversizeWithHeading = (
                block.type === 'question'
                && block.height > laterPageLimit
                && currentPage.length === 1
                && currentPage[0].type === 'section_title'
                && currentPage[0].qType === block.qType
            );

            if (currentPage.length > 0 && !keepOversizeWithHeading && (wouldOverflow || wouldOrphanHeading)) {
                finishPage();
                pageLimit = laterPageLimit;
            }

            if (block.spaceHeight > 0) {
                const bodyHeight = block.height - block.spaceHeight;
                const firstSpace = Math.min(block.spaceHeight, Math.max(
                    block.minimumFirstSpaceHeight || 0, pageLimit - currentHeight - bodyHeight));
                const first = {...block, allocatedSpaceHeight: firstSpace, height: bodyHeight + firstSpace};
                currentPage.push(first);
                currentHeight += first.height;
                let remaining = block.spaceHeight - firstSpace;
                while (remaining > 0.1) {
                    finishPage();
                    const height = Math.min(remaining, laterPageLimit);
                    if (height <= 0) break;
                    currentPage.push({type: 'solution_space_continuation', qType: block.qType,
                        questionId: block.questionId, height});
                    currentHeight = height;
                    remaining -= height;
                }
                return;
            }
            currentPage.push(block);
            currentHeight += block.height;
        });

        if (currentPage.length > 0) pages.push(currentPage);
        return pages;
    }
    window.paginatePaperBlocksByHeight = paginatePaperBlocksByHeight;

    function getPaperBlockOuterHeight(element) {
        const style = window.getComputedStyle(element);
        const marginTop = parseFloat(style.marginTop) || 0;
        const marginBottom = parseFloat(style.marginBottom) || 0;
        return Math.ceil(element.getBoundingClientRect().height / getPaperLayoutScale(element) + marginTop + marginBottom - 0.000001);
    }

    function getPaperLayoutScale(element) {
        const page = element && typeof element.closest === 'function' ? element.closest('.a4-paper-sheet') : null;
        if (!page || !page.offsetWidth) return 1;
        const scale = page.getBoundingClientRect().width / page.offsetWidth;
        return Number.isFinite(scale) && scale > 0 ? scale : 1;
    }

    function applyPaperPreviewZoom(sheet) {
        if (!sheet || !sheet.clientWidth || !sheet.style) return;
        const style = window.getComputedStyle(sheet);
        const available = sheet.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0);
        if (available <= 0) return;
        // CSS zoom scales the page's visual box and scroll extent together while
        // keeping all line wrapping in fixed 794px layout coordinates.
        const zoom = Math.min(1, available / A4_PAGE.width);
        if (Math.abs(Number(sheet.dataset.paperPreviewZoom || 0) - zoom) < 0.0001) return;
        sheet.dataset.paperPreviewZoom = String(zoom);
        sheet.style.setProperty('--paper-preview-zoom', String(zoom));
    }

    function createMeasuredA4Page(meta, totalCount, totalScore, pageIndex, totalPages, pageLimit, blocks) {
        const page = document.createElement('div');
        page.className = 'a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none mb-8';
        page.innerHTML = `
            ${pageIndex === 0 ? `<div class="paper-page-header">${renderA4Header(meta, totalCount, totalScore, totalPages)}</div>` : ''}
            <div class="paper-page-content space-y-1.5 text-[13px]"></div>
            <div class="paper-page-footer absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">
                ${paperPageFooter(meta, pageIndex, totalPages)}
            </div>
        `;
        updateMeasuredA4Page(page, meta, pageIndex, totalPages, pageLimit, blocks);
        return page;
    }

    function updateMeasuredA4Page(page, meta, pageIndex, totalPages, pageLimit, blocks) {
        const isExpanded = blocks.reduce((height, block) => height + block.height, 0) > pageLimit;
        page.classList.toggle('a4-paper-sheet--expanded', isExpanded);
        page.dataset.paperPageIndex = String(pageIndex);
        page.dataset.paperPageExpanded = isExpanded ? 'true' : 'false';
        let notice = page.querySelector('.paper-oversize-notice');
        if (isExpanded && !notice) {
            notice = document.createElement('div');
            notice.className = 'paper-oversize-notice';
            notice.setAttribute('role', 'status');
            notice.textContent = '本页题目超过单页高度，预览已自动扩展以完整显示；导出时由排版引擎继续分页。';
            page.insertBefore(notice, page.querySelector('.paper-page-content'));
        } else if (!isExpanded && notice) {
            notice.remove();
        }
        page.querySelector('.paper-page-footer').textContent = paperPageFooterText(meta, pageIndex, totalPages);
    }

    function getA4PageHeightLimits(firstPage, firstContent, firstFooter) {
        const pageStyle = window.getComputedStyle(firstPage);
        const footerStyle = window.getComputedStyle(firstFooter);
        const pageRect = firstPage.getBoundingClientRect();
        const scale = getPaperLayoutScale(firstPage);
        // min-height stays at the standard A4 height even when an oversize page
        // expands. Never derive capacity from that expanded page's bottom.
        const standardHeight = parseFloat(pageStyle.minHeight) || 1123;
        const borderTop = parseFloat(pageStyle.borderTopWidth) || 0;
        const borderBottom = parseFloat(pageStyle.borderBottomWidth) || 0;
        const paddingTop = parseFloat(pageStyle.paddingTop) || 0;
        const footerTop = standardHeight - borderBottom - (parseFloat(footerStyle.bottom) || 0)
            - firstFooter.getBoundingClientRect().height / scale;
        const notice = firstPage.querySelector('.paper-oversize-notice');
        const contentTop = (firstContent.getBoundingClientRect().top - pageRect.top) / scale
            - (notice ? getPaperBlockOuterHeight(notice) : 0);
        const footerGap = 12;
        const paddingBottom = parseFloat(pageStyle.paddingBottom) || 0;
        const contentBottom = Math.min(footerTop - footerGap, standardHeight - borderBottom - paddingBottom);
        return {
            firstPageLimit: Math.max(0, Math.floor(contentBottom - contentTop)),
            laterPageLimit: Math.max(0, Math.floor(contentBottom - borderTop - paddingTop))
        };
    }

    function rebalanceA4PaperPages(sheet, meta, totalCount, totalScore) {
        if (!sheet || !sheet.querySelectorAll) return;
        sheet.querySelectorAll('.paper-solution-continuation').forEach(node => node.remove());
        const blockNodes = Array.from(sheet.querySelectorAll('.paper-page-block'));
        const firstPage = sheet.querySelector('.a4-paper-sheet');
        const firstContent = firstPage ? firstPage.querySelector('.paper-page-content') : null;
        const firstFooter = firstPage ? firstPage.querySelector('.paper-page-footer') : null;
        if (!blockNodes.length || !firstPage || !firstContent || !firstFooter) return;

        const { firstPageLimit, laterPageLimit } = getA4PageHeightLimits(firstPage, firstContent, firstFooter);
        const measuredBlocks = blockNodes.map(node => {
            const zone = node.querySelector('[data-solution-space-total-px]');
            const spaceHeight = zone ? Number(zone.dataset.solutionSpaceTotalPx) || 0 : 0;
            if (zone && spaceHeight > 0) {
                zone.style.height = `${spaceHeight}px`;
                zone.style.minHeight = '0px';
            }
            const figure = zone && zone.querySelector('[data-solution-space-figure]');
            const minimumFirstSpaceHeight = figure
                ? Math.ceil((figure.getBoundingClientRect().bottom - zone.getBoundingClientRect().top) / getPaperLayoutScale(zone) + 2) : 0;
            return {node, zone, type: node.dataset.paperBlockType || 'question',
                qType: node.dataset.paperBlockQtype || '', height: getPaperBlockOuterHeight(node),
                questionId: zone ? zone.dataset.solutionSpaceZoneQid : '',
                spaceHeight, minimumFirstSpaceHeight};
        });
        const pages = paginatePaperBlocksByHeight(measuredBlocks, firstPageLimit, laterPageLimit);
        if (!pages.length) return;

        const savedScrollTop = sheet.scrollTop;
        const oldPages = Array.from(sheet.querySelectorAll(':scope > .a4-paper-sheet'));
        const existingHeader = firstPage.querySelector('.paper-page-header');
        const newPages = [];
        pages.forEach((blocks, pageIndex) => {
            const pageLimit = pageIndex === 0 ? firstPageLimit : laterPageLimit;
            // Retain existing pages, especially the first page and its editable
            // header: even reparenting the same header node loses focus/IME.
            let page = oldPages[pageIndex];
            if (page) {
                updateMeasuredA4Page(page, meta, pageIndex, pages.length, pageLimit, blocks);
            } else {
                page = createMeasuredA4Page(meta, totalCount, totalScore, pageIndex, pages.length, pageLimit, blocks);
                sheet.appendChild(page);
            }
            newPages.push(page);
        });

        if (existingHeader) {
            const totalPagesNode = existingHeader.querySelector('[data-paper-total-pages]');
            if (totalPagesNode && totalPagesNode.textContent !== String(pages.length)) {
                totalPagesNode.textContent = String(pages.length);
            }
        }

        pages.forEach((blocks, pageIndex) => {
            const content = newPages[pageIndex].querySelector('.paper-page-content');
            const pageLimit = pageIndex === 0 ? firstPageLimit : laterPageLimit;
            let nextNode = content.firstElementChild;
            blocks.forEach(block => {
                if (block.type === 'solution_space_continuation') {
                    block.node = document.createElement('div');
                    block.node.className = 'paper-page-block paper-solution-continuation';
                    block.node.style.height = `${block.height}px`;
                    block.node.dataset.solutionSpaceContinuationQid = String(block.questionId);
                    const continuationLabel = isApPaper(meta)
                        ? 'Solution space (continued)' : '作答留白（续）';
                    block.node.innerHTML = `<span class="paper-solution-continuation-label">${continuationLabel}</span>`;
                } else if (block.zone && block.allocatedSpaceHeight !== undefined) {
                    block.zone.style.height = `${block.allocatedSpaceHeight}px`;
                }
                block.node.classList.toggle('paper-page-block--oversize', block.height > pageLimit);
                if (block.node !== nextNode) content.insertBefore(block.node, nextNode);
                nextNode = block.node.nextElementSibling;
            });
        });
        oldPages.slice(pages.length).forEach(page => page.remove());
        sheet.scrollTop = savedScrollTop;
        mountPaperImagePlacementControls(sheet);
    }
    window.rebalanceA4PaperPages = rebalanceA4PaperPages;

    const imageLayoutWrites = Object.create(null);

    function focusPaperImageResizeHandle(qid, key) {
        if (!key) return;
        const item = document.querySelector(`.paper-q-item[data-qid="${qid}"]`);
        if (!item) return;
        const wrapper = Array.from(item.querySelectorAll('.mb-image-resizer')).find(candidate => {
            const image = candidate.querySelector('img');
            return image && window.ImageLayoutTools.key(image.getAttribute('src')) === key;
        });
        wrapper?.querySelector('.mb-image-resize-handle')?.focus({preventScroll: true});
    }

    function savePaperImageLayouts(question, nextLayouts, previousLayouts, focusKey = '') {
        if (!question || !question.id) return;
        const qid = Number(question.id);
        const normalized = window.ImageLayoutTools.normalize(nextLayouts);
        question.image_layouts = normalized;
        rerenderFigureLayoutPreviews();
        focusPaperImageResizeHandle(qid, focusKey);
        const write = (imageLayoutWrites[qid] || Promise.resolve())
            .catch(() => undefined)
            .then(() => {
                const formData = new FormData();
                formData.append('image_layouts', JSON.stringify(normalized));
                return fetch(`/api/questions/${qid}/image_layouts`, {method: 'POST', body: formData});
            })
            .then(async response => {
                const data = await response.json().catch(() => ({}));
                if (!response.ok || data.status !== 'success') {
                    throw new Error(data.detail || data.message || `HTTP ${response.status}`);
                }
                question.image_layouts = window.ImageLayoutTools.normalize(data.image_layouts || normalized);
                rerenderFigureLayoutPreviews();
                focusPaperImageResizeHandle(qid, focusKey);
            })
            .catch(error => {
                if (window.PaperStore.questionsMap[qid] === question) {
                    question.image_layouts = window.ImageLayoutTools.normalize(previousLayouts || {});
                    rerenderFigureLayoutPreviews();
                    focusPaperImageResizeHandle(qid, focusKey);
                }
                console.error('Update question image layout failed:', error);
                if (window.showToast) window.showToast(`题目配图位置保存失败：${error.message}`, 'error');
            });
        imageLayoutWrites[qid] = write;
        return write;
    }

    function mountPaperImagePlacementControls(sheet) {
        if (!sheet || typeof window.QSmithImageResize?.mount !== 'function') return;
        sheet.querySelectorAll('.paper-q-item[data-qid]').forEach(item => {
            const qid = parseInt(item.dataset.qid, 10);
            const question = window.PaperStore.questionsMap[qid];
            if (!qid || !question) return;
            window.QSmithImageResize.mount(item, question.image_layouts || {}, (key, layout, image, options = {}) => {
                const current = window.PaperStore.questionsMap[qid];
                if (current !== question) return;
                const previous = {...(question.image_layouts || {})};
                savePaperImageLayouts(question,
                    {...(question.image_layouts || {}), [key]: layout}, previous,
                    options.focusHandle ? key : '');
            }, {placement: true, placementSkipSelector: '[data-figure-align-qid]',
                containerSelector: '.paper-q-item',
                getScale: () => Number(sheet.dataset.paperPreviewZoom) || 1});
        });
    }

    function generateA4PaperPagesHtml(cart, meta, totalCount, totalScore) {
        if (cart.length === 0) {
            return `
                <div class="a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none">
                    ${renderA4Header(meta, totalCount, totalScore, 1)}
                    <div class="text-center py-24 text-slate-400 font-sans text-xs">暂无试题数据，请在左侧点击“加入试卷”添加题目</div>
                    <div class="absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">${paperPageFooter(meta, 0, 1)}</div>
                </div>
            `;
        }

        const validCart = cart.filter(item => {
            const q = window.PaperStore.questionsMap[item.id];
            return q && q.content && q.content.trim().length > 0;
        });

        const cartItemsWithIndex = validCart.map((item, idx) => ({ ...item, cartIndex: idx }));

        const grouped = Object.create(null);
        const isCustom = meta.paper_type === 'physics_custom';
        const customSections = isCustom ? normalizeCustomSections(meta.custom_sections, cart) : [];
        const customSectionMap = new Map(customSections.map(section => [section.id, section]));
        const assignedIds = new Set(customSections.flatMap(section => section.question_ids));
        const ungroupedItems = isCustom
            ? cartItemsWithIndex.filter(item => !assignedIds.has(Number(item.id)))
            : [];
        const appendGrouped = (key, item) => {
            if (!grouped[key]) grouped[key] = [];
            grouped[key].push(item);
        };

        if (isCustom) {
            customSections.forEach(section => {
                section.question_ids.forEach(qid => {
                    const item = cartItemsWithIndex.find(row => Number(row.id) === Number(qid));
                    const q = item && window.PaperStore.questionsMap[item.id];
                    if (!q) return;
                    appendGrouped(`${section.id}::${q.question_type || 'single_choice'}`, item);
                });
            });
            ungroupedItems.forEach(item => {
                const q = window.PaperStore.questionsMap[item.id];
                appendGrouped(`__ungrouped::${q.question_type || 'single_choice'}`, item);
            });
        } else {
            cartItemsWithIndex.forEach(item => {
                const q = window.PaperStore.questionsMap[item.id];
                if (!q) return;
                appendGrouped(q.question_type || 'single_choice', item);
            });
        }

        const presentTypes = cartItemsWithIndex.map(item => window.PaperStore.questionsMap[item.id].question_type || 'single_choice');
        const typeOrder = isCustom
            ? [
                ...customSections.flatMap(section => ['single_choice', 'multi_choice']
                    .map(type => `${section.id}::${type}`)
                    .filter(key => grouped[key] && grouped[key].length)),
                ...['single_choice', 'multi_choice']
                    .map(type => `__ungrouped::${type}`)
                    .filter(key => grouped[key] && grouped[key].length)
            ]
            : getPaperTypeOrder(presentTypes, meta.paper_type, meta.section_order).filter(type => grouped[type] && grouped[type].length);
        const blocks = [];
        const secNums = ['一', '二', '三', '四', '五'];
        let secIdx = 0;
        const isExam19 = (meta.paper_type === 'exam_19');
        const isApExam = (meta.paper_type === 'ap_exam');
        const isApPractice = (meta.paper_type === 'ap_practice');
        const fixedSectionOrder = isExam19 || isApExam || isCustom;
        const customSectionSeen = new Set();
        let globalQIndex = 1;

        typeOrder.forEach((qType, sectionIndex) => {
            const items = grouped[qType];
            if (!items || items.length === 0) return;

            // For exam_19: set fixed starting question number according to Gaokao rules
            if (isExam19) {
                if (qType === 'single_choice') globalQIndex = 1;
                else if (qType === 'multi_choice') globalQIndex = 9;
                else if (qType === 'fill_in_blank') globalQIndex = 12;
                else if (qType === 'detailed_answer') globalQIndex = 15;
            }

            const secNum = secNums[secIdx] || (secIdx + 1);
            secIdx++;

            let actualType = qType;
            let customSection = null;
            if (isCustom) {
                const splitAt = qType.indexOf('::');
                const sectionId = splitAt >= 0 ? qType.slice(0, splitAt) : '__ungrouped';
                actualType = splitAt >= 0 ? qType.slice(splitAt + 2) : qType;
                customSection = customSectionMap.get(sectionId)
                    || {id: '__ungrouped', title: '未分组题目'};
            }
            const writtenType = isWrittenQuestionType(actualType);
            const typeLabel = escapeHtml(getQuestionTypeCn(actualType));
            const safeType = escapeHtml(qType);
            const count = items.length;
            const secScore = items.reduce((s, it) => s + (parseInt(it.score, 10) || 5), 0);
            const unitScore = items[0] ? (parseInt(items[0].score, 10) || 5) : 5;

            let secHeaderText = '';
            if (isCustom) {
                const showSectionTitle = !customSectionSeen.has(customSection.id);
                customSectionSeen.add(customSection.id);
                const typeSubtitle = actualType === 'single_choice' ? '单选题'
                    : (actualType === 'multi_choice' ? '多选题' : typeLabel);
                secHeaderText = `${showSectionTitle ? `<span class="paper-custom-section-title">${escapeHtml(customSection.title)}</span>` : ''}<span class="paper-custom-type-title">${typeSubtitle}</span>`;
            } else if (meta.paper_type === 'quiz') {
                if (qType === 'single_choice') {
                    secHeaderText = `${secNum}、单选题`;
                } else if (qType === 'multi_choice') {
                    secHeaderText = `${secNum}、多选题`;
                } else if (qType === 'fill_in_blank') {
                    secHeaderText = `${secNum}、填空题`;
                } else {
                    secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}`;
                }
            } else if (isApExam || isApPractice) {
                const questionWord = count === 1 ? 'question' : 'questions';
                const instruction = writtenType
                    ? 'Show your work and explain your reasoning.'
                    : (qType === 'multi_choice'
                        ? 'Select all choices that are correct.'
                        : 'Choose the single best answer for each question.');
                if (isApExam) {
                    const sectionLabel = writtenType
                        ? 'Section II: Free Response'
                        : 'Section I: Multiple Choice';
                    const minutes = writtenType ? 95 : 85;
                    secHeaderText = `${sectionLabel} (${count} ${questionWord}, ${minutes} minutes) — ${instruction}`;
                } else {
                    const typeLabelEn = writtenType
                        ? 'Free Response Questions'
                        : (qType === 'fill_in_blank' ? 'Fill in the Blank' : 'Multiple Choice Questions');
                    secHeaderText = `${typeLabelEn} (${count} ${questionWord}) — ${instruction}`;
                }
            } else {
                if (qType === 'single_choice') {
                    secHeaderText = `${secNum}、选择题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，只有一项是符合题目要求的。`;
                } else if (qType === 'multi_choice') {
                    secHeaderText = `${secNum}、多选题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，有多项符合题目要求。全部选对的得 ${unitScore} 分，部分选对的得部分分，有选错的得 0 分。`;
                } else if (qType === 'fill_in_blank') {
                    const sameFillScore = items.every(it => (parseInt(it.score, 10) || 5) === unitScore);
                    secHeaderText = sameFillScore
                        ? `${secNum}、填空题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。`
                        : `${secNum}、填空题：本题共 ${count} 小题，共 ${secScore} 分。`;
                } else {
                    secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}：本题共 ${count} 小题，共 ${secScore} 分。解答应写出文字说明、证明过程或演算步骤。`;
                }
            }

            blocks.push({
                type: 'section_title',
                qType: qType,
                html: `
                    <div class="paper-sec-block mb-3 flex items-start gap-3" data-qtype="${safeType}">
                        <h3 class="flex-1 min-w-0 font-bold text-[13.5px] font-serif mt-2 mb-2 text-slate-900 leading-snug">${secHeaderText}</h3>
                        ${fixedSectionOrder ? '' : `
                        <div class="paper-section-controls flex shrink-0 gap-1 print:hidden" aria-label="${typeLabel}大题排序">
                            <button type="button" data-section-move="up" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'up')" ${sectionIndex === 0 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="上移${typeLabel}大题" title="上移整个大题">↑ 上移</button>
                            <button type="button" data-section-move="down" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'down')" ${sectionIndex === typeOrder.length - 1 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="下移${typeLabel}大题" title="下移整个大题">↓ 下移</button>
                        </div>`}
                    </div>
                `
            });

            items.forEach((item, subIdx) => {
                const q = window.PaperStore.questionsMap[item.id];
                let rawContent = q ? q.content : '';
                const figAlign = getQuestionFigAlign(q);
                const figSize = getQuestionFigSize(q);
                const figureMetrics = getDetachedFigureMetrics(rawContent, figAlign, figSize);
                const renderedFigAlign = figureMetrics.effectiveAlign;

                let solSpaceCm = 0;
                let isSolSpaceEmbedded = false;

                if (writtenType) {
                    const defaultFallback = meta.paper_type === 'exam_19' ? '0.0' : '7.0';
                    const defaultSpace = parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : defaultFallback);
                    solSpaceCm = normalizePaperSolutionSpace(item.solution_space !== undefined ? item.solution_space : defaultSpace);

                    if (solSpaceCm > 0 && ['bottom_left', 'center', 'bottom_right'].includes(renderedFigAlign)) {
                        isSolSpaceEmbedded = true;
                    }
                }

                const isChoiceQuestion = actualType === 'single_choice' || actualType === 'multi_choice';
                const choiceContentParts = isChoiceQuestion
                    ? splitChoiceContentForPaperPreview(rawContent)
                    : { stemRaw: rawContent, choicesRaw: '' };
                let contentRes = q ? formatQuestionContentHtml(choiceContentParts.stemRaw, q.id, figAlign, isSolSpaceEmbedded, true, figSize, q.image_layouts || {}) : '';
                const separatedChoicesHtml = q && choiceContentParts.choicesRaw
                    ? formatQuestionContentHtml(choiceContentParts.choicesRaw, q.id, figAlign, false, false, figSize, q.image_layouts || {})
                    : '';
                let contentHtml = '';
                let embeddedImgHtml = '';

                if (isSolSpaceEmbedded && typeof contentRes === 'object') {
                    contentHtml = contentRes.stemHtml;
                    embeddedImgHtml = contentRes.imgHtml || '';
                } else {
                    contentHtml = typeof contentRes === 'string' ? contentRes : (contentRes.stemHtml || '');
                }

                let stemLine = '';
                if (isChoiceQuestion) {
                    let stemContent = contentHtml;
                    let choicesGrid = separatedChoicesHtml;
                    if (!choicesGrid && (contentHtml.includes('choices-grid') || contentHtml.includes('katex-choices-grid') || contentHtml.includes('grid-cols-'))) {
                        const match = contentHtml.match(/([\s\S]*?)(<(?:div|p)[^>]*class="[^"]*(?:choices-grid|katex-choices-grid|grid-cols-[124])"[\s\S]*)/i);
                        if (match) {
                            stemContent = match[1];
                            choicesGrid = match[2];
                        }
                    }
                    if (typeof window.cleanChoiceStemParentheses === 'function') {
                        stemContent = window.cleanChoiceStemParentheses(stemContent);
                    } else {
                        stemContent = stemContent.replace(/(?:[\s\xa0\u3000]*[\(（]\s*\$?\s*(?:\\quad|\\qquad|\\hspace\{.*?\}|[\s\xa0\u3000_])*?\s*\$?\s*[\)）]\s*)+$/, '').replace(/\\paren\b/g, '').trim();
                    }

                    stemLine = `
                        <div class="paper-choice-stem-row flex justify-between items-baseline mb-1">
                            <div class="flex-1">${stemContent}</div>
                            <div class="shrink-0 ml-4 font-serif text-slate-900 font-normal select-none">（ &nbsp; ）</div>
                        </div>
                        <div class="paper-choice-options-row">${choicesGrid}</div>
                    `;
                } else {
                    stemLine = contentHtml;
                }

                let solutionBlankHtml = '';
                if (writtenType) {
                    const spacePx = Math.round(solSpaceCm * 96 / 2.54);
                    const isZero = solSpaceCm <= 0;

                    let embeddedImgContainer = '';
                    if (isSolSpaceEmbedded && embeddedImgHtml) {
                        const posClass = renderedFigAlign === 'center'
                            ? 'left-1/2 -translate-x-1/2'
                            : (renderedFigAlign === 'bottom_left' ? 'left-3' : 'right-3');
                        embeddedImgContainer = `
                            <div class="absolute ${posClass} top-2 z-10" data-solution-space-figure>
                                ${embeddedImgHtml}
                            </div>
                        `;
                    }

                    const embeddedFigureHeight = figureMetrics.count > 0
                        ? Math.max(180, figureMetrics.blockHeight)
                        : 180;
                    const minHeightStyle = (isSolSpaceEmbedded && embeddedImgHtml)
                        ? `min-height: ${Math.max(spacePx, embeddedFigureHeight)}px; height: ${Math.max(spacePx, embeddedFigureHeight)}px;`
                        : (isZero ? 'min-height: 20px;' : `height: ${spacePx}px;`);

                    solutionBlankHtml = `
                        <div class="solution-space-zone group/blank relative mt-2 mb-1 ${isZero ? 'py-1 border-b border-dashed border-slate-200 hover:border-sky-300' : 'rounded-lg border border-dashed border-sky-300/80 bg-sky-50/20'} transition-all" data-solution-space-zone-qid="${q ? q.id : 0}" data-solution-space-total-px="${isZero ? 0 : Math.max(spacePx, isSolSpaceEmbedded && embeddedImgHtml ? embeddedFigureHeight : 0)}" data-solution-space-cm="${solSpaceCm}" style="${minHeightStyle}">
                            ${embeddedImgContainer}
                            <!-- Anchor controls to the zone's top edge. They stay out
                                 of document flow, so preview pagination remains stable. -->
                            <div class="solution-space-controls absolute right-2 top-2 opacity-0 group-hover/blank:opacity-100 focus-within:opacity-100 transition-opacity flex items-center space-x-1 whitespace-nowrap bg-white/95 backdrop-blur-sm px-2 py-0.5 rounded-lg border border-slate-200 shadow-sm text-xs font-sans select-none z-20" data-solution-space-controls-qid="${q ? q.id : 0}">
                                <span class="text-slate-400 mr-1 font-medium">留白微调:</span>
                                <button type="button" data-solution-space-delta="-1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 1cm 留白">
                                    - 1cm
                                </button>
                                <button type="button" data-solution-space-delta="-0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 0.5cm 留白">
                                    - 0.5
                                </button>
                                <span class="inline-flex w-14 justify-center px-1 font-bold text-brand-600" data-solution-space-value="${q ? q.id : 0}"><input type="number" min="0" max="30" step="0.5" value="${solSpaceCm.toFixed(1)}" data-solution-space-input="${q ? q.id : 0}" aria-label="本题留白厘米，0到30" class="paper-solution-space-input" onclick="event.stopPropagation()" onkeydown="event.stopPropagation(); if(event.key==='Enter') this.blur()" onchange="window.setQuestionSolutionSpace(${q ? q.id : 0}, this.value)"></span><span>cm</span>
                                <button type="button" data-solution-space-delta="0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 0.5cm 留白">
                                    + 0.5
                                </button>
                                <button type="button" data-solution-space-delta="1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 1cm 留白">
                                    + 1cm
                                </button>
                            </div>
                            <div class="absolute inset-0 flex items-center justify-center pointer-events-none ${isZero ? 'opacity-0 group-hover/blank:opacity-70' : 'opacity-40 group-hover/blank:opacity-80'} transition-opacity">
                                <span class="text-xs font-sans text-sky-700 font-medium tracking-wider select-none">
                                    <i class="fa-solid fa-pen-ruler mr-1"></i> ${typeLabel}留白区域 (${solSpaceCm.toFixed(1)} cm)
                                </span>
                            </div>
                        </div>
                    `;
                }

                const itemHtml = `
                    <div class="paper-q-item group relative text-[13px] leading-normal font-serif p-2 rounded-xl border border-transparent hover:border-brand-200 hover:bg-brand-50/30 transition-all duration-200 cursor-grab active:cursor-grabbing mb-2"
                        draggable="${isCustom ? 'false' : 'true'}"
                        data-qid="${q ? q.id : ''}"
                        data-qtype="${safeType}"
                        data-sub-index="${subIdx}"
                        ondragstart="onPaperCanvasDragStart(event, ${q ? q.id : 0}, ${subIdx}, this.dataset.qtype)"
                        ondragover="onPaperCanvasDragOver(event)"
                        ondragenter="onPaperCanvasDragEnter(event)"
                        ondragleave="onPaperCanvasDragLeave(event)"
                        ondragend="onPaperCanvasDragEnd(event)"
                        ondrop="onPaperCanvasDrop(event)">

                        <!-- Hover Action Bar: Drag Handle & Quick Move/Remove Buttons -->
                        <div class="paper-canvas-toolbar absolute right-2 top-2 opacity-0 group-hover:opacity-100 transition-opacity flex items-center space-x-1.5 px-2.5 py-1 rounded-lg text-xs font-sans select-none z-10">
                            <span class="toolbar-label font-medium mr-0.5"><i class="fa-solid fa-grip-vertical"></i> 按住拖拽排序</span>
                            ${isCustom ? '' : `<button onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'up')" ${subIdx === 0 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" title="上移">
                                <i class="fa-solid fa-chevron-up"></i>
                            </button>
                            <button onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'down')" ${subIdx === items.length - 1 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" title="下移">
                                <i class="fa-solid fa-chevron-down"></i>
                            </button>`}
                            <button onclick="event.stopPropagation(); window.removeFromCart(${q ? q.id : 0})" class="toolbar-btn p-0.5 hover:text-rose-500" title="移出试卷">
                                <i class="fa-solid fa-xmark"></i>
                            </button>
                        </div>

                        <div class="flex items-baseline">
                            <span class="font-bold mr-1 text-slate-900 shrink-0">${globalQIndex}.</span>
                            <div class="inline flex-1">
                                ${writtenType ? `<span class="paper-written-points block">（${Number(item.score) || 0}分）</span>` : ''}
                                ${stemLine}
                                ${solutionBlankHtml}
                            </div>
                        </div>
                    </div>
                `;

                blocks.push({
                    type: 'question',
                    qType: qType,
                    html: itemHtml
                });

                globalQIndex++;
            });
        });

        const initialContent = blocks.map((block, index) => `
            <div class="paper-page-block flow-root" data-paper-block-index="${index}" data-paper-block-type="${block.type}" data-paper-block-qtype="${escapeHtml(block.qType || '')}">
                ${block.html}
            </div>
        `).join('');

        // Render all blocks once at the exact A4 width. After KaTeX and choice
        // layout finish, rebalanceA4PaperPages measures these DOM nodes and
        // replaces this provisional page with the real page set.
        return `
            <div class="a4-paper-sheet w-full max-w-[794px] h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none mb-8" data-paper-page-index="0">
                <div class="paper-page-header">${renderA4Header(meta, totalCount, totalScore, 1)}</div>
                <div class="paper-page-content space-y-1.5 text-[13px]">
                    ${initialContent}
                </div>
                <div class="paper-page-footer absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">
                    ${paperPageFooter(meta, 0, 1)}
                </div>
            </div>
        `;
    }

    window.movePaperSection = function (qType, direction) {
        const store = window.PaperStore;
        if (store.meta.paper_type === 'exam_19' || !['up', 'down'].includes(direction)) return;
        const present = store.cart.map(item => store.questionsMap[item.id])
            .filter(q => q && q.content && q.content.trim())
            .map(q => q.question_type || 'single_choice');
        const order = getPaperTypeOrder(present, store.meta.paper_type, store.meta.section_order);
        const visible = order.filter(type => present.includes(type));
        const index = visible.indexOf(qType);
        const targetIndex = index + (direction === 'up' ? -1 : 1);
        if (index < 0 || targetIndex < 0 || targetIndex >= visible.length) return;
        const from = order.indexOf(qType);
        order.splice(from, 1);
        const to = order.indexOf(visible[targetIndex]);
        order.splice(direction === 'up' ? to : to + 1, 0, qType);
        store.meta.section_order = order;
        saveMetaToStorage();
        window.renderPaperCanvas();
        const focusSection = () => {
            const section = Array.from(document.querySelectorAll('.paper-sec-block'))
                .find(element => element.dataset.qtype === qType);
            if (!section) return;
            section.scrollIntoView({ block: 'nearest' });
            const buttons = Array.from(section.querySelectorAll('[data-section-move]'));
            const button = buttons.find(item => item.dataset.sectionMove === direction && !item.disabled)
                || buttons.find(item => !item.disabled);
            if (button) button.focus({ preventScroll: true });
        };
        // Follow the moved heading after the canvas has restored its scroll position.
        if (typeof requestAnimationFrame === 'function') requestAnimationFrame(focusSection);
        else focusSection();
    };

    // Reorder Items strictly within the same Question Type section
    function reorderItemsWithinType(cart, qType, fromSubIdx, toSubIdx) {
        const itemsOfType = [];
        cart.forEach((item) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                itemsOfType.push(item);
            }
        });

        if (fromSubIdx < 0 || fromSubIdx >= itemsOfType.length || toSubIdx < 0 || toSubIdx >= itemsOfType.length) {
            return cart;
        }

        const moved = itemsOfType.splice(fromSubIdx, 1)[0];
        itemsOfType.splice(toSubIdx, 0, moved);

        const newCart = [...cart];
        let subIdx = 0;
        cart.forEach((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                newCart[idx] = itemsOfType[subIdx];
                subIdx++;
            }
        });

        return newCart;
    }

    // Move Question Order within same question type
    window.movePaperQuestionWithinType = function (qType, subIndex, direction) {
        const cart = window.PaperStore.cart;
        const targetSubIdx = direction === 'up' ? subIndex - 1 : subIndex + 1;
        window.PaperStore.cart = reorderItemsWithinType(cart, qType, subIndex, targetSubIdx);
        saveCartToStorage();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };

    // Real-Time Dynamic Drag and Drop for A4 Paper Canvas Items (Restricted to same question type)
    let draggedItemData = null;
    let dragPlaceholder = null;

    function resetPaperDragTarget() {
        if (!draggedItemData) return;
        draggedItemData.target = null;
        const source = draggedItemData.element;
        if (dragPlaceholder && source.isConnected && source.parentNode) {
            source.parentNode.insertBefore(dragPlaceholder, source);
        }
    }

    function getPaperDragTargetPosition(cart, questionsMap, qType, sourceId, targetId, placeAfter) {
        const items = cart.filter(item => {
            const question = questionsMap[item.id];
            return question && question.question_type === qType;
        });
        const fromIndex = items.findIndex(item => item.id === sourceId);
        const targetIndex = items.findIndex(item => item.id === targetId);
        if (fromIndex < 0 || targetIndex < 0 || sourceId === targetId) return null;
        const insertionIndex = targetIndex + (placeAfter ? 1 : 0);
        return { fromIndex, toIndex: insertionIndex - (fromIndex < insertionIndex ? 1 : 0) };
    }

    window.onPaperCanvasDragStart = function (e, qid, subIndex, qType) {
        const card = e.currentTarget.closest('.paper-q-item');
        if (!card) return;

        draggedItemData = { 
            qid: parseInt(qid, 10),
            qType: qType,
            element: card,
            target: null
        };

        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(qid));

        // Create or reuse dynamic drop placeholder
        if (!dragPlaceholder) {
            dragPlaceholder = document.createElement('div');
            dragPlaceholder.className = 'paper-drag-placeholder border-2 border-dashed border-brand-500 bg-brand-50/70 rounded-xl my-2 flex items-center justify-center text-xs font-semibold text-brand-600 shadow-inner transition-all duration-200 select-none';
            dragPlaceholder.style.height = `${Math.max(48, card.offsetHeight - 8)}px`;
            dragPlaceholder.innerHTML = '<span class="flex items-center space-x-1.5"><i class="fa-solid fa-arrow-down-long text-brand-500 animate-bounce"></i> <span>释放在同题型内插入试题</span></span>';
            // The placeholder is a sibling of the card, so its drop does not
            // bubble through the card's inline handlers.
            dragPlaceholder.addEventListener('dragover', event => {
                if (draggedItemData && draggedItemData.target) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = 'move';
                }
            });
            dragPlaceholder.addEventListener('drop', event => window.onPaperCanvasDrop(event));
        }

        // Apply drag style to current card after browser creates drag ghost image
        setTimeout(() => {
            if (card.isConnected && draggedItemData && draggedItemData.element === card) {
                card.classList.add('opacity-30', 'scale-[0.98]', 'bg-slate-100');
                if (card.parentNode) {
                    card.parentNode.insertBefore(dragPlaceholder, card);
                }
            }
        }, 0);
    };

    window.onPaperCanvasDragOver = function (e) {
        e.preventDefault();
        if (!draggedItemData || !dragPlaceholder) return;

        const targetCard = e.target.closest('.paper-q-item');
        if (!targetCard || targetCard === draggedItemData.element) {
            if (!dragPlaceholder.contains(e.target)) resetPaperDragTarget();
            return;
        }

        // Strict boundary: check if targetCard belongs to the SAME question type section!
        const targetQType = targetCard.dataset.qtype;
        if (targetQType !== draggedItemData.qType) {
            // Different question type section! Disallow drag placeholder insertion
            e.dataTransfer.dropEffect = 'none';
            resetPaperDragTarget();
            return;
        }

        e.dataTransfer.dropEffect = 'move';
        const rect = targetCard.getBoundingClientRect();
        const midY = rect.top + rect.height / 2;
        draggedItemData.target = {
            qid: parseInt(targetCard.dataset.qid, 10),
            placeAfter: e.clientY >= midY
        };

        if (e.clientY < midY) {
            if (targetCard.previousElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard);
            }
        } else {
            if (targetCard.nextElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard.nextElementSibling);
            }
        }
    };

    window.onPaperCanvasDragEnter = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragLeave = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragEnd = function (e, didDrop = false) {
        const drag = draggedItemData;
        if (!drag) return;
        const card = e.currentTarget.closest('.paper-q-item');
        if (card) {
            card.classList.remove('opacity-30', 'scale-[0.98]', 'bg-slate-100');
        }

        if (dragPlaceholder && dragPlaceholder.parentNode) {
            dragPlaceholder.parentNode.removeChild(dragPlaceholder);
        }
        draggedItemData = null;
        dragPlaceholder = null;
        // Each question has its own page-block wrapper. Resolve the insertion
        // against the cart's same-type IDs, independently of wrappers or pages.
        const position = didDrop && drag.target ? getPaperDragTargetPosition(
            window.PaperStore.cart, window.PaperStore.questionsMap,
            drag.qType, drag.qid, drag.target.qid, drag.target.placeAfter
        ) : null;
        const reordered = position && position.fromIndex !== position.toIndex;
        if (reordered) {
            window.PaperStore.cart = reorderItemsWithinType(
                window.PaperStore.cart, drag.qType, position.fromIndex, position.toIndex
            );
            saveCartToStorage();
        }
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (reordered && window.showToast) window.showToast('试题顺序已更新', 'info');
    };

    window.onPaperCanvasDrop = function (e) {
        e.preventDefault();
        const drag = draggedItemData;
        const targetCard = e.target.closest('.paper-q-item');
        const onPlaceholder = dragPlaceholder && dragPlaceholder.contains(e.target);
        // A final drop can follow the last dragover at a different position.
        // Never commit a stale target when released on the source or elsewhere.
        const validDrop = Boolean(drag && drag.target && (onPlaceholder || (
            targetCard && targetCard !== drag.element
            && targetCard.dataset.qtype === drag.qType
            && parseInt(targetCard.dataset.qid, 10) === drag.target.qid
        )));
        window.onPaperCanvasDragEnd(e, validDrop);
    };

    // Solution Space Handlers
    function normalizePaperSolutionSpace(value, fallback = 0) {
        const numeric = Number(value);
        const safeFallback = Number.isFinite(Number(fallback)) ? Number(fallback) : 0;
        return Math.round(Math.max(0, Math.min(30, Number.isFinite(numeric) ? numeric : safeFallback)) * 10) / 10;
    }

    function restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta) {
        if (!Number.isFinite(anchorTop)) return;

        const restoreAnchor = () => {
            const nextControl = document.querySelector(`[data-solution-space-controls-qid="${qid}"]`);
            if (!nextControl) return;
            const shift = nextControl.getBoundingClientRect().top - anchorTop;
            if (Math.abs(shift) > 0.5) {
                let scrollParent = nextControl.parentElement;
                while (scrollParent) {
                    const style = window.getComputedStyle(scrollParent);
                    const canScroll = /(auto|scroll)/.test(style.overflowY || '') &&
                        scrollParent.scrollHeight > scrollParent.clientHeight + 1;
                    if (canScroll) {
                        scrollParent.scrollTop += shift;
                        break;
                    }
                    scrollParent = scrollParent.parentElement;
                }
            }
            if (activeDelta !== null && activeDelta !== undefined) {
                if (activeDelta === 'input') {
                    const input = nextControl.querySelector('[data-solution-space-input]');
                    if (input) input.focus({preventScroll: true});
                }
                const nextButton = Array.from(
                    nextControl.querySelectorAll('[data-solution-space-delta]')
                ).find(button => button.getAttribute('data-solution-space-delta') === String(activeDelta));
                if (nextButton) nextButton.focus({ preventScroll: true });
            }
        };

        // renderPaperCanvas schedules its own scroll restoration. Queue this
        // anchor correction afterwards, then repeat once for late layout.
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(() => {
                restoreAnchor();
                requestAnimationFrame(restoreAnchor);
            });
        } else {
            restoreAnchor();
        }
    }

    window.updateQuestionSolutionSpace = function (qid, delta) {
        qid = parseInt(qid, 10);
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (!item) return;
        const currentControl = document.querySelector(
            `[data-solution-space-controls-qid="${qid}"]`
        );
        const anchorTop = currentControl
            ? currentControl.getBoundingClientRect().top
            : Number.NaN;
        const activeDelta = currentControl && currentControl.contains(document.activeElement)
            ? document.activeElement.getAttribute('data-solution-space-delta')
            : null;
        const defaultSpace = normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default,
            window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7);
        let currentSpace = parseFloat(item.solution_space !== undefined ? item.solution_space : defaultSpace);
        if (isNaN(currentSpace)) currentSpace = 7.0;
        
        let newSpace = normalizePaperSolutionSpace(currentSpace + delta);
        item.solution_space = newSpace.toFixed(1);
        saveCartToStorage();
        window.renderPaperCanvas();
        restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta);
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`题目 #${seqNum} 留白高度设为 ${newSpace.toFixed(1)} cm`, 'info');
    };

    window.setQuestionSolutionSpace = function (qid, value) {
        const item = window.PaperStore.cart.find(it => it.id === Number(qid));
        if (!item) return;
        const control = document.querySelector(`[data-solution-space-controls-qid="${Number(qid)}"]`);
        const anchorTop = control ? control.getBoundingClientRect().top : Number.NaN;
        const fallback = window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7;
        const previous = item.solution_space !== undefined ? item.solution_space
            : normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default, fallback);
        item.solution_space = normalizePaperSolutionSpace(value, Number(previous)).toFixed(1);
        saveCartToStorage();
        window.renderPaperCanvas();
        restoreSolutionSpaceControlViewport(Number(qid), anchorTop, 'input');
    };

    window.updateGlobalSolutionSpace = function (val) {
        const spaceVal = normalizePaperSolutionSpace(val).toFixed(1);
        window.PaperStore.meta.solution_space_default = spaceVal;
        window.PaperStore.cart.forEach(item => {
            item.solution_space = spaceVal;
        });
        saveMetaToStorage();
        saveCartToStorage();
        window.renderPaperCanvas();
        if (window.showToast) {
            window.showToast(`解答题全局留白设为 ${spaceVal} cm（点击 PDF 预览可即时生效）`, 'success');
        }
    };

    // Helper: build cart questions payload with solution_space
    function buildCartQuestionsPayload() {
        const cart = window.PaperStore.cart;
        const missingIds = getMissingCartQuestionIds();
        if (missingIds.length > 0) {
            throw new Error(`Cannot build paper payload with ${missingIds.length} unloaded question(s)`);
        }
        const defaultSpace = normalizePaperSolutionSpace(window.PaperStore.meta.solution_space_default,
            window.PaperStore.meta.paper_type === 'exam_19' ? 0 : 7).toFixed(1);
        return cart.map((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            return {
                id: item.id,
                score: item.score,
                order: idx + 1,
                figure_align: getQuestionFigAlign(q),
                figure_align_custom: Boolean(q.figure_align_custom || q.custom_figure_align),
                figure_size: getQuestionFigSize(q),
                solution_space: item.solution_space !== undefined ? item.solution_space.toString() : defaultSpace
            };
        });
    }

    // Export PDF, Word, TeX, and Save Handlers
    window.exportPaperPdf = async function (target = 'paper') {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法导出 PDF', 'warning');
            return;
        }

        const targetName = (target === 'sheet') ? '答题卡' : '试卷';
        const iconEmoji = (target === 'sheet') ? '📝' : '📄';
        const actionKey = `pdf:${target}`;
        if (!beginPaperAction(actionKey, `导出${targetName} PDF`)) return;
        const expectedCartSignature = getPaperCartSignature();

        // Pre-open single tab synchronously during click event -> 100% bypasses popup blockers!
        const tab = window.open('', '_blank');
        setPdfTabLoadingState(tab, `${iconEmoji} ${targetName} PDF 编译中`, iconEmoji, `正在为您在线静默编译 ${targetName} 高清 PDF...`);

        try {
            if (!await ensurePaperCartReady(`导出${targetName} PDF`, expectedCartSignature)) {
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 暂不可导出`, null, '已选题目尚未完整加载，请返回工作台重新加载。');
                }
                return;
            }
            if (window.showToast) {
                window.showToast(`正在静默编译 ${targetName} PDF...`, 'info');
            }

            const cartQuestions = buildCartQuestionsPayload();

            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                metadata: paperMetadataPayload(),
                target: target,
                questions: cartQuestions
            };

            const res = await fetch('/api/paper/export/pdf', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(payload)
                    : payload)
            });

            if (res.ok && res.headers.get('content-type')?.includes('application/pdf')) {
                document.getElementById('paperCompileErrorPanel')?.remove();
                const blob = await res.blob();
                const url = URL.createObjectURL(blob);
                if (tab && !tab.closed) {
                    tab.location.href = url;
                }
                if (window.showToast) window.showToast(`${targetName} PDF 编译成功！已在新窗口打开`, 'success');
            } else {
                let errLog = `${targetName} PDF 编译失败`;
                let errData = {};
                try {
                    errData = await res.json();
                    errLog = errData.message || errLog;
                } catch (e) {}
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 编译失败`, errData.diagnostic, errLog);
                } else {
                    showPaperExportDiagnostic(errData.diagnostic, errLog);
                }
                if (window.showToast) window.showToast(errLog, 'error');
            }
        } catch (e) {
            if (tab && !tab.closed) tab.close();
            if (window.showToast) window.showToast('PDF 请求编译异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    function setPdfTabLoadingState(tab, title, iconEmoji, text) {
        if (!tab) return;
        try {
            const safeTitle = escapeHtml(title);
            const safeIcon = escapeHtml(iconEmoji);
            const safeText = escapeHtml(text);
            tab.document.write(`
                <!DOCTYPE html>
                <html>
                <head>
                    <meta charset="utf-8">
                    <title>${safeTitle}</title>
                    <style>
                        body {
                            margin: 0;
                            padding: 0;
                            background-color: #0f172a;
                            color: #f8fafc;
                            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                            display: flex;
                            min-height: 100vh;
                            align-items: center;
                            justify-content: center;
                        }
                        .card {
                            background: #1e293b;
                            border: 1px solid #334155;
                            border-radius: 16px;
                            padding: 32px 40px;
                            text-align: center;
                            box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5);
                            max-width: 360px;
                        }
                        .icon-box {
                            width: 56px;
                            height: 56px;
                            border-radius: 14px;
                            background: rgba(99, 102, 241, 0.15);
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            font-size: 28px;
                            margin: 0 auto 16px auto;
                        }
                        h2 { margin: 0 0 8px 0; font-size: 18px; font-weight: 700; color: #ffffff; }
                        p { margin: 0 0 20px 0; font-size: 13px; color: #94a3b8; line-height: 1.5; }
                        .status {
                            display: inline-flex;
                            align-items: center;
                            justify-content: center;
                            gap: 8px;
                            color: #818cf8;
                            font-size: 13px;
                            font-weight: 600;
                        }
                        @keyframes spin { 100% { transform: rotate(360deg); } }
                        .spinner {
                            width: 14px;
                            height: 14px;
                            border: 2px solid rgba(99, 102, 241, 0.3);
                            border-top-color: #818cf8;
                            border-radius: 50%;
                            animation: spin 0.8s linear infinite;
                        }
                    </style>
                </head>
                <body>
                    <div class="card">
                        <div class="icon-box">${safeIcon}</div>
                        <h2>${safeTitle}</h2>
                        <p>${safeText}</p>
                        <div class="status">
                            <div class="spinner"></div>
                            <span>LaTeX 引擎静默编译中...</span>
                        </div>
                    </div>
                </body>
                </html>
            `);
            tab.document.close();
        } catch(e) {}
    }

    function paperDiagnosticEvidenceHtml(report) {
        const excerptLabel = report.excerpt_location_confidence === 'compiler_context'
            ? '编译器读到的未闭合片段（题范围定位）'
            : report.source_candidate_count > 1 ? '题内候选片段（请逐处核对）'
            : report.source_match_line ? '题内候选片段' : '请核对这一处';
        const excerpt = report.error_excerpt
            ? `<section class="section"><h2>${excerptLabel}</h2><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(report.error_excerpt)}</pre><p>请在对应题目的编辑框中核对；此片段来自导出副本，题库原文尚未修改。</p></section>` : '';
        const local = report.ai_used && (report.local_summary || report.local_cause || report.local_fixes)
            ? `<section class="section"><h2>编译日志确认的信息</h2><p>${escapeHtml(report.local_summary || '')}</p><p>${escapeHtml(report.local_cause || '')}</p><ol>${(report.local_fixes || []).map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ol></section>` : '';
        const note = report.ai_note ? `<p>${escapeHtml(report.ai_note)}</p>` : '';
        return excerpt + local + note;
    }

    function showPaperExportDiagnostic(report, message) {
        const actions = document.querySelector('#a4PaperPreviewSheet .paper-preview-actions');
        if (!actions || !report) return;
        let panel = document.getElementById('paperCompileErrorPanel');
        if (!panel) {
            panel = document.createElement('section');
            panel.id = 'paperCompileErrorPanel';
            panel.style.gridColumn = '1 / -1';
            panel.style.width = '100%';
            panel.className = 'mt-3 rounded-xl border border-rose-200 bg-white p-4 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-200';
            panel.setAttribute('role', 'alert');
            actions.appendChild(panel);
        }
        panel.innerHTML = `<h3 class="font-semibold">${escapeHtml(message || report.summary)}</h3><p>${escapeHtml(report.location || '位置待核对')}</p>${paperDiagnosticEvidenceHtml(report)}<ol>${(report.fixes || []).map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ol><details><summary>查看局部源码和编译信息</summary><pre class="overflow-auto whitespace-pre-wrap break-all">${escapeHtml(report.source_context || '')}\n${escapeHtml(report.technical_error || '')}</pre></details>`;
    }

    function setPdfTabErrorState(tab, title, diagnostic, fallbackMessage) {
        if (!tab) return;
        const report = diagnostic || {};
        const fixes = Array.isArray(report.fixes) && report.fixes.length
            ? report.fixes
            : ['返回题目编辑页，核对报错位置附近的公式或排版命令。'];
        const fixesHtml = fixes.map(item => `<li>${escapeHtml(item)}</li>`).join('');
        const sourceHtml = report.source_context
            ? `<details><summary>查看出错位置附近的 LaTeX 源码</summary><pre>${escapeHtml(report.source_context)}</pre></details>`
            : '';
        const technicalHtml = report.technical_error
            ? `<details><summary>查看编译器技术信息</summary><pre>${escapeHtml(report.technical_error)}</pre></details>`
            : '';
        try {
            tab.document.open();
            tab.document.write(`
                <!DOCTYPE html>
                <html lang="zh-CN">
                <head>
                    <meta charset="utf-8">
                    <title>${escapeHtml(title)}</title>
                    <style>
                        * { box-sizing: border-box; }
                        body { margin: 0; padding: 36px 20px; background: #f8fafc; color: #1e293b; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; }
                        .card { max-width: 760px; margin: 0 auto; background: white; border: 1px solid #e2e8f0; border-radius: 18px; padding: 28px; box-shadow: 0 18px 45px rgba(15,23,42,.08); }
                        .head { display: flex; gap: 14px; align-items: flex-start; }
                        .icon { width: 46px; height: 46px; flex: 0 0 46px; border-radius: 13px; background: #fff1f2; color: #e11d48; display: grid; place-items: center; font-size: 23px; }
                        h1 { margin: 0 0 6px; font-size: 20px; }
                        .badge { display: inline-block; margin-top: 4px; padding: 3px 8px; border-radius: 999px; background: ${report.ai_used ? '#eef2ff' : '#f1f5f9'}; color: ${report.ai_used ? '#4f46e5' : '#64748b'}; font-size: 12px; }
                        .section { margin-top: 22px; padding-top: 18px; border-top: 1px solid #e2e8f0; }
                        h2 { margin: 0 0 8px; font-size: 14px; color: #475569; }
                        p, li { font-size: 14px; line-height: 1.75; }
                        p { margin: 0; }
                        ol { margin: 6px 0 0; padding-left: 22px; }
                        code { background: #f1f5f9; border-radius: 5px; padding: 2px 5px; }
                        details { margin-top: 14px; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; }
                        summary { cursor: pointer; color: #475569; font-size: 13px; font-weight: 600; }
                        pre { margin: 10px 0 0; padding: 12px; border-radius: 8px; overflow: auto; background: #0f172a; color: #e2e8f0; font-size: 12px; line-height: 1.55; white-space: pre-wrap; }
                        button { margin-top: 22px; border: 0; border-radius: 9px; padding: 10px 16px; background: #334155; color: white; cursor: pointer; }
                    </style>
                </head>
                <body>
                    <main class="card">
                        <div class="head">
                            <div class="icon">!</div>
                            <div>
                                <h1>${escapeHtml(report.summary || fallbackMessage || title)}</h1>
                                <p>${escapeHtml(report.location || '试卷公式或模板附近')}</p>
                                <span class="badge">${report.ai_used ? 'AI 补充建议，请核对' : '本地诊断结果'}</span>
                            </div>
                        </div>
                        <section class="section"><h2>为什么会这样</h2><p>${escapeHtml(report.cause || fallbackMessage || 'LaTeX 编译没有完成。')}</p></section>
                        <section class="section"><h2>建议如何修复</h2><ol>${fixesHtml}</ol></section>
                        ${paperDiagnosticEvidenceHtml(report)}
                        ${sourceHtml}
                        ${technicalHtml}
                        <button onclick="window.close()">关闭此页并返回修改</button>
                    </main>
                </body>
                </html>
            `);
            tab.document.close();
        } catch (e) {}
    }

    function setPandocModalVisible(visible) {
        const modal = document.getElementById('pandocInstallModal');
        if (!modal) return;
        const surface = modal.querySelector('[data-modal-surface]');
        if (visible) {
            modal.classList.remove('hidden');
            modal.classList.add('flex');
            requestAnimationFrame(() => {
                modal.classList.remove('opacity-0');
                if (surface) surface.classList.remove('scale-[0.98]');
            });
            modal.setAttribute('aria-hidden', 'false');
        } else {
            modal.classList.add('opacity-0');
            if (surface) surface.classList.add('scale-[0.98]');
            modal.setAttribute('aria-hidden', 'true');
            setTimeout(() => {
                modal.classList.add('hidden');
                modal.classList.remove('flex');
            }, 200);
        }
    }

    function resetPandocInstallModal() {
        const progress = document.getElementById('pandocInstallProgress');
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        if (progress) progress.classList.add('hidden');
        if (error) {
            error.classList.add('hidden');
            error.textContent = '';
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-download mr-1.5" aria-hidden="true"></i>安装并继续导出';
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) cancel.disabled = false;
    }

    function updatePandocInstallProgress(state) {
        const progress = document.getElementById('pandocInstallProgress');
        const text = document.getElementById('pandocInstallProgressText');
        const value = document.getElementById('pandocInstallProgressValue');
        const bar = document.getElementById('pandocInstallProgressBar');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        const percent = Math.max(0, Math.min(100, parseInt(state.progress || '0', 10)));
        if (progress) progress.classList.remove('hidden');
        if (text) text.textContent = state.message || '正在准备 Word 可编辑公式组件…';
        if (value) value.textContent = `${percent}%`;
        if (bar) bar.style.width = `${percent}%`;
        if (install) {
            install.disabled = true;
            install.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1.5" aria-hidden="true"></i>正在安装…';
        }
        if (compatibility) compatibility.disabled = true;
        if (cancel) cancel.disabled = true;
    }

    function showPandocInstallError(message, reconnect = false) {
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        if (error) {
            error.textContent = message || 'Word 可编辑公式组件安装失败，可重试或选择本次兼容导出。';
            error.classList.remove('hidden');
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-rotate-right mr-1.5" aria-hidden="true"></i>'
                + (reconnect ? '重新连接原任务' : '重新安装');
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) cancel.disabled = false;
    }

    function waitForPandocDecision() {
        resetPandocInstallModal();
        setPandocModalVisible(true);
        return new Promise(resolve => {
            const install = document.getElementById('pandocInstallBtn');
            const compatibility = document.getElementById('pandocCompatibilityBtn');
            const cancel = document.getElementById('pandocCancelBtn');
            const finish = decision => {
                if (install) install.onclick = null;
                if (compatibility) compatibility.onclick = null;
                if (cancel) cancel.onclick = null;
                if (decision !== 'install') setPandocModalVisible(false);
                resolve(decision);
            };
            if (install) install.onclick = () => finish('install');
            if (compatibility) compatibility.onclick = () => finish('compatibility');
            if (cancel) cancel.onclick = () => finish('cancel');
        });
    }

    async function pollPandocInstall(taskId) {
        const deadline = Date.now() + QSmithTimeouts.PANDOC_INSTALL_MS;
        while (Date.now() < deadline) {
            const controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), Math.min(QSmithTimeouts.QUERY_MS, deadline - Date.now()));
            try {
                const response = await fetch(`/api/runtime/pandoc/install/${encodeURIComponent(taskId)}`, {signal: controller.signal});
                if (!response.ok) {
                    const error = new Error(response.status === 404 ? 'Pandoc 安装任务已失效。' : '暂时无法查询 Pandoc 安装进度。');
                    error.pandocTaskTerminal = response.status === 404;
                    throw error;
                }
                const data = await response.json();
                const state = data.pandoc || {};
                updatePandocInstallProgress(state);
                if (state.status === 'completed' || state.status === 'ready') return true;
                if (state.status === 'error') {
                    const error = new Error(state.error || state.message || 'Pandoc 安装失败。');
                    error.pandocTaskTerminal = true;
                    throw error;
                }
            } catch (error) {
                if (error.name === 'AbortError') throw new Error('查询 Pandoc 安装进度超时，可重新连接原任务。');
                throw error;
            } finally {
                clearTimeout(timeout);
            }
            await new Promise(resolve => setTimeout(resolve, 750));
        }
        throw new Error('Pandoc 安装等待超时，可重新连接原任务查看进度。');
    }

    async function installPandocAndContinue(existingTaskId = null) {
        let retainedTaskId = existingTaskId;
        while (true) {
            try {
                let state;
                if (retainedTaskId) {
                    state = { task_id: retainedTaskId };
                } else {
                    updatePandocInstallProgress({ progress: 0, message: '正在准备安装…' });
                    const response = await fetch('/api/runtime/pandoc/install', { method: 'POST' });
                    const data = await response.json();
                    if (!response.ok || data.status !== 'success') {
                        throw new Error(data.message || 'Pandoc 安装任务创建失败。');
                    }
                    state = data.pandoc || {};
                }
                if (state.status !== 'ready') {
                    if (!state.task_id) throw new Error('Pandoc 安装任务缺少标识。');
                    retainedTaskId = state.task_id;
                    await pollPandocInstall(state.task_id);
                }
                setPandocModalVisible(false);
                if (window.showToast) window.showToast('Word 可编辑公式组件已安装，正在继续导出…', 'success');
                return true;
            } catch (error) {
                if (error?.pandocTaskTerminal) retainedTaskId = null;
                showPandocInstallError(error && error.message ? error.message : 'Pandoc 安装失败。', Boolean(retainedTaskId));
                const decision = await new Promise(resolve => {
                    const install = document.getElementById('pandocInstallBtn');
                    const compatibility = document.getElementById('pandocCompatibilityBtn');
                    const cancel = document.getElementById('pandocCancelBtn');
                    if (install) install.onclick = () => resolve('retry');
                    if (compatibility) compatibility.onclick = () => resolve('compatibility');
                    if (cancel) cancel.onclick = () => resolve('cancel');
                });
                if (decision === 'retry') continue;
                setPandocModalVisible(false);
                return decision === 'compatibility';
            }
        }
    }

    async function ensurePandocForWordExport() {
        let response;
        try {
            response = await fetch('/api/runtime/pandoc/status');
            if (!response.ok) throw new Error('无法检查 Pandoc 状态。');
            const data = await response.json();
            const state = data.pandoc || {};
            if (state.available || state.status === 'ready') return true;
            if (['queued', 'downloading', 'verifying'].includes(state.status) && state.task_id) {
                resetPandocInstallModal();
                setPandocModalVisible(true);
                updatePandocInstallProgress(state);
                return await installPandocAndContinue(state.task_id);
            }
            if (state.status === 'unsupported') {
                if (window.showToast) window.showToast('当前系统暂不支持自动安装 Pandoc，可使用兼容模式导出', 'warning');
            }
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '无法检查 Word 公式组件', 'error');
            return false;
        }

        const decision = await waitForPandocDecision();
        if (decision === 'cancel') return false;
        if (decision === 'compatibility') return true;
        return installPandocAndContinue();
    }

    async function generateAndDownloadWord(payload) {
        try {
            const isExam19 = payload.paper_type === 'exam_19';
            if (window.showToast) {
                window.showToast(isExam19 ? '正在生成 Word 试卷及解析压缩包（正文+解析，不含答题卡）...' : '正在生成 Word 试卷及参考答案压缩包...', 'info');
            }
            const res = await fetch('/api/paper/export/word', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(payload)
                    : payload)
            });
            if (!res.ok) {
                let message = 'Word 导出失败';
                try {
                    const data = await res.json();
                    message = data.message || message;
                } catch (e) {}
                if (window.showToast) window.showToast(message, 'error');
                return;
            }

            const blob = await res.blob();
            const rawTitle = (payload.title || '试卷').trim();
            const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
            const filename = `${safeTitle}_Word打包.zip`;
            const nativeCount = parseInt(res.headers.get('X-Word-Native-Formulas') || '0', 10);
            const fallbackCount = parseInt(res.headers.get('X-Word-Fallback-Formulas') || '0', 10);
            const failedCount = parseInt(res.headers.get('X-Word-Failed-Formulas') || '0', 10);

            if (typeof window.showSaveFilePicker === 'function') {
                try {
                    const handle = await window.showSaveFilePicker({
                        suggestedName: filename,
                        types: [{
                            description: 'Zip Archive',
                            accept: { 'application/zip': ['.zip'] }
                        }]
                    });
                    const writable = await handle.createWritable();
                    await writable.write(blob);
                    await writable.close();
                } catch (err) {
                    if (err && err.name === 'AbortError') return;
                    const url = URL.createObjectURL(blob);
                    const anchor = document.createElement('a');
                    anchor.href = url;
                    anchor.download = filename;
                    anchor.click();
                    URL.revokeObjectURL(url);
                }
            } else {
                const url = URL.createObjectURL(blob);
                const anchor = document.createElement('a');
                anchor.href = url;
                anchor.download = filename;
                anchor.click();
                URL.revokeObjectURL(url);
            }

            if (window.showToast) {
                const baseTip = `Word 打包《${filename}》导出成功（含试卷正文与含答案解析两份文档）！`;
                if (failedCount > 0) {
                    window.showToast(`Word 已导出。两份文档共 ${failedCount} 处公式未能转换，请查看红字「公式待核对」。`, 'warning');
                } else if (fallbackCount > 0) {
                    window.showToast(`${baseTip}，${nativeCount} 处原生公式，${fallbackCount} 处图片保真公式`, 'warning');
                } else if (nativeCount > 0) {
                    window.showToast(`${baseTip}，${nativeCount} 处公式均可直接编辑`, 'success');
                } else {
                    window.showToast(baseTip, 'success');
                }
            }
        } catch (e) {
            if (window.showToast) window.showToast('Word 生成请求异常', 'error');
        }
    }

    window.exportPaperWord = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法导出 Word 试卷', 'warning');
            return;
        }
        const actionKey = 'word';
        if (!beginPaperAction(actionKey, '导出 Word 试卷')) return;
        const expectedCartSignature = getPaperCartSignature();
        try {
            if (!await ensurePaperCartReady('导出 Word 试卷', expectedCartSignature)) return;
            if (!await ensurePandocForWordExport()) return;
            if (!isPaperCartSnapshotCurrent(expectedCartSignature, '导出 Word 试卷')) return;
            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                metadata: paperMetadataPayload(),
                questions: buildCartQuestionsPayload()
            };
            await generateAndDownloadWord(payload);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.exportPaperBundle = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法打包导出 LaTeX 资源包', 'warning');
            return;
        }
        const actionKey = 'bundle';
        if (!beginPaperAction(actionKey, '打包导出 LaTeX 资源')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('打包导出 LaTeX 资源', expectedCartSignature)) return;
            if (window.showToast) window.showToast('正在打包 LaTeX 源码并编译全套 PDF 归档...', 'info');

            const cartQuestions = buildCartQuestionsPayload();

            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                metadata: paperMetadataPayload(),
                questions: cartQuestions
            };

            const res = await fetch('/api/paper/export/bundle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(payload)
                    : payload)
            });

            if (res.ok) {
                document.getElementById('paperCompileErrorPanel')?.remove();
                const blob = await res.blob();
                const rawTitle = (window.PaperStore.meta.title || '试卷').trim();
                const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
                const filename = `${safeTitle}_LaTeX打包.zip`;

                if (typeof window.showSaveFilePicker === 'function') {
                    try {
                        const handle = await window.showSaveFilePicker({
                            suggestedName: filename,
                            types: [{
                                description: 'Zip Archive',
                                accept: { 'application/zip': ['.zip'] }
                            }]
                        });
                        const writable = await handle.createWritable();
                        await writable.write(blob);
                        await writable.close();
                        if (window.showToast) window.showToast(`LaTeX 打包归档已保存至指定目录`, 'success');
                        return;
                    } catch (err) {
                        if (err && err.name === 'AbortError') return;
                    }
                }

                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = filename;
                a.click();
                URL.revokeObjectURL(url);
                if (window.showToast) window.showToast(`LaTeX 打包《${filename}》导出成功！`, 'success');
            } else {
                const errData = await res.json();
                showPaperExportDiagnostic(errData.diagnostic, errData.message);
                if (window.showToast) window.showToast(errData.message || '导出失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('LaTeX 打包请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.savePaperToDb = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法保存试卷', 'warning');
            return;
        }
        const actionKey = 'save';
        if (!beginPaperAction(actionKey, '保存试卷')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('保存试卷', expectedCartSignature)) return;
            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                metadata: paperMetadataPayload(),
                questions: cart
            };

            const res = await fetch('/api/paper/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(window.QSmithCourse
                    ? window.QSmithCourse.bodyData(payload)
                    : payload)
            });

            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('试卷已保存到数据库，题目引用次数已自动更新！', 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '保存失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('保存试卷请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // ----------------- Saved Papers Archive Library -----------------
    let savedPaperRecords = [];
    let savedPaperLoadSequence = 0;
    window.filterSavedPapers = function () {
        const container = document.getElementById('savedPapersListContainer');
        const countEl = document.getElementById('savedPaperTotalCount');
        if (!container) return;
            const term = (document.getElementById('savedPaperSearch')?.value || '').trim().toLocaleLowerCase();
            const type = document.getElementById('savedPaperType')?.value || '';
            const sort = document.getElementById('savedPaperSort')?.value || 'newest';
            const papers = savedPaperRecords.filter(paper => (!type || paper.paper_type === type) &&
                `${paper.title || ''} ${paper.subtitle || ''}`.toLocaleLowerCase().includes(term)).sort((a, b) =>
                sort === 'title' ? String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN') :
                (sort === 'oldest' ? 1 : -1) * (String(a.created_at || '').localeCompare(String(b.created_at || '')) || Number(a.id) - Number(b.id)));
            const result = document.getElementById('savedPaperResultCount');
            if (result) result.textContent = `显示 ${papers.length} / ${savedPaperRecords.length} 份`;
            if (countEl) countEl.textContent = String(savedPaperRecords.length);
            if (papers.length === 0) {
                container.innerHTML = `
                    <div class="records-empty-state ui-state ui-state-empty">
                        <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-box-open"></i></span>
                        <strong class="ui-state-title">${savedPaperRecords.length ? '没有匹配的试卷' : '暂无保存的试卷'}</strong>
                        <span class="ui-state-description">${savedPaperRecords.length ? '请调整标题、类型或清空搜索条件。' : '在智能组卷中保存试卷后，会显示在这里。'}</span>
                    </div>
                `;
                return;
            }

            const paperTypeMap = {
                exam_19: '19题高考卷',
                exam: '常规试卷',
                quiz: '日常小练',
                physics_exam: '物理考试卷',
                ap_exam: 'AP 2027 仿真卷',
                ap_practice: 'AP 专题练习',
                handout: '讲义/教案'
            };
            container.innerHTML = `<div class="records-paper-grid">${papers.map((paper) => {
                const paperId = Number.parseInt(paper.id, 10);
                const typeLabel = paperTypeMap[paper.paper_type] || '试卷';
                const dateText = paper.created_at
                    ? new Date(paper.created_at).toLocaleString('zh-CN', {
                        year: 'numeric', month: '2-digit', day: '2-digit',
                        hour: '2-digit', minute: '2-digit'
                    })
                    : '未知时间';
                const score = escapeHtml(String(paper.total_score ?? 0));
                const questionCount = escapeHtml(String(paper.question_count ?? 0));
                const title = escapeHtml(paper.title || '未命名试卷');
                const subtitle = paper.subtitle
                    ? `备注：${escapeHtml(paper.subtitle)}`
                    : '暂无备注';

                return `
                    <article class="saved-paper-card">
                        <div class="saved-paper-card-heading">
                            <span class="saved-paper-type-badge">${escapeHtml(typeLabel)}</span>
                            <h4 title="${title}">${title}</h4>
                        </div>
                        <div class="saved-paper-card-meta">
                            <span><i class="fa-solid fa-calculator" aria-hidden="true"></i> ${score} 分</span>
                            <span><i class="fa-solid fa-list-check" aria-hidden="true"></i> ${questionCount} 题</span>
                            <span><i class="fa-regular fa-clock" aria-hidden="true"></i> ${escapeHtml(dateText)}</span>
                        </div>
                        <p class="saved-paper-card-note">${subtitle}</p>
                        <div class="saved-paper-card-actions">
                            <button type="button" class="saved-paper-load-action" onclick="loadSavedPaper(${paperId})" title="载入试卷至智能组卷工作区">
                                <i class="fa-solid fa-arrow-right-to-bracket" aria-hidden="true"></i><span>载入试卷</span>
                            </button>
                            <button type="button" class="saved-paper-pdf-action" onclick="quickExportPaperPdf(${paperId})" title="快速编译 PDF">
                                <i class="fa-solid fa-file-pdf" aria-hidden="true"></i><span>导出 PDF</span>
                            </button>
                            <button type="button" class="saved-paper-delete-action" onclick="deleteSavedPaper(${paperId})" aria-label="删除试卷 ${title}" title="删除此保存试卷">
                                <i class="fa-solid fa-trash-can" aria-hidden="true"></i>
                            </button>
                        </div>
                    </article>
                `;
            }).join('')}</div>`;
    };

    async function renderSavedPapersWorkspace() {
        const sequence = ++savedPaperLoadSequence;
        const container = document.getElementById('savedPapersListContainer');
        const countEl = document.getElementById('savedPaperTotalCount');
        if (!container) return;

        container.innerHTML = `
            <div class="records-loading-state ui-state ui-state-loading" role="status" aria-live="polite">
                <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-spinner fa-spin"></i></span>
                <strong class="ui-state-title">正在获取历史试卷</strong>
                <span class="ui-state-description">已保存的试卷记录加载完成后会显示在这里。</span>
            </div>
        `;

        try {
            const res = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery('/api/papers')
                : '/api/papers');
            const data = await res.json();
            if (data.status !== 'success' || !Array.isArray(data.data)) {
                throw new Error(data.message || '无法读取历史试卷');
            }

            if (sequence !== savedPaperLoadSequence) return;
            savedPaperRecords = data.data;
            window.filterSavedPapers();
        } catch (error) {
            if (sequence !== savedPaperLoadSequence) return;
            console.error(error);
            if (countEl) countEl.textContent = '0';
            container.innerHTML = `
                <div class="records-error-state ui-state ui-state-error" role="alert">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-circle-exclamation"></i></span>
                    <strong class="ui-state-title">历史试卷加载失败</strong>
                    <span class="ui-state-description">${escapeHtml(error.message || '请稍后重试')}</span>
                </div>
            `;
        }
    }

    window.closeSavedPapersModal = function () {
        const modal = document.getElementById('savedPapersModal');
        if (!modal) {
            if (window.PaperStore.activeWorkspace === 'records' && typeof window.selectWorkspace === 'function') {
                window.selectWorkspace('paper', '智能组卷');
            }
            return;
        }
        window.QSmithModal.close(modal);
        modal.remove();
    };

    window.openSavedPapersModal = async function () {
        const recordsWorkspace = document.getElementById('recordsWorkspaceSection');
        if (recordsWorkspace && typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('records', '试卷记录');
            await renderSavedPapersWorkspace();
            return;
        }

        let modal = document.getElementById('savedPapersModal');
        if (modal) {
            window.QSmithModal.close(modal);
            modal.remove();
        }

        modal = document.createElement('div');
        modal.id = 'savedPapersModal';
        modal.className = 'fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-md flex items-center justify-center p-4 animate-in fade-in duration-200';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'savedPapersModalTitle');
        modal.innerHTML = `
            <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-3xl shadow-2xl w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden font-sans">
                <!-- Header -->
                <div class="px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between bg-slate-50/50 dark:bg-slate-800/50">
                    <div class="flex items-center space-x-2.5">
                        <div class="w-9 h-9 rounded-2xl bg-amber-500/10 text-amber-600 dark:text-amber-400 flex items-center justify-center font-bold text-lg">
                            <i class="fa-solid fa-folder-open"></i>
                        </div>
                        <div>
                            <h3 id="savedPapersModalTitle" class="font-bold text-slate-800 dark:text-slate-100 text-base">历史试卷归档库</h3>
                            <p class="text-xs text-slate-400">查看、一键载入还原或删除已保存的历史试卷记录</p>
                        </div>
                    </div>
                    <button type="button" data-modal-close onclick="closeSavedPapersModal()" aria-label="关闭历史试卷归档库" class="w-8 h-8 rounded-full hover:bg-slate-200/60 dark:hover:bg-slate-700 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center justify-center transition-colors">
                        <i class="fa-solid fa-xmark text-sm"></i>
                    </button>
                </div>

                <!-- Body (Scrollable List) -->
                <div class="p-6 overflow-y-auto flex-1 space-y-3" id="savedPapersListContainer">
                    <div class="text-center py-12 text-slate-400 font-sans text-xs">
                        <i class="fa-solid fa-spinner fa-spin text-xl text-brand-500 mb-2 block"></i>
                        正在获取历史试卷列表...
                    </div>
                </div>

                <!-- Footer -->
                <div class="px-6 py-3.5 border-t border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/50 flex items-center justify-between text-xs text-slate-400">
                    <span>共保存 <strong id="savedPaperTotalCount" class="text-slate-700 dark:text-slate-200">0</strong> 份历史试卷</span>
                    <button type="button" onclick="closeSavedPapersModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">
                        关闭窗口
                    </button>
                </div>
            </div>
        `;
        document.body.appendChild(modal);
        window.QSmithModal.open(modal, { onEscape: window.closeSavedPapersModal });

        try {
            const res = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery('/api/papers')
                : '/api/papers');
            const data = await res.json();
            const container = document.getElementById('savedPapersListContainer');
            const countEl = document.getElementById('savedPaperTotalCount');

            if (data.status === 'success' && data.data) {
                const papers = data.data;
                if (countEl) countEl.textContent = papers.length;

                if (papers.length === 0) {
                    container.innerHTML = `
                        <div class="ui-state ui-state-empty" role="status"><span class="ui-state-icon"><i class="fa-solid fa-box-open"></i></span><strong class="ui-state-title">暂无保存的历史试卷</strong><span class="ui-state-description">在组卷工作台中挑选题目后点击“保存试卷”即可归档在此处</span><button type="button" class="ui-state-action" onclick="selectWorkspace('paper', '智能组卷')">去智能组卷</button></div>
                    `;
                    return;
                }

                const paperTypeMap = {
                    'exam_19': { label: '19题高考卷', color: 'bg-indigo-50 text-indigo-600 border-indigo-200 dark:bg-indigo-950/40 dark:border-indigo-800 dark:text-indigo-300' },
                    'exam': { label: '常规试卷', color: 'bg-emerald-50 text-emerald-600 border-emerald-200 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-300' },
                    'quiz': { label: '日常小练', color: 'bg-amber-50 text-amber-600 border-amber-200 dark:bg-amber-950/40 dark:border-amber-800 dark:text-amber-300' },
                    'physics_exam': { label: '物理考试卷', color: 'bg-sky-50 text-sky-600 border-sky-200 dark:bg-sky-950/40 dark:border-sky-800 dark:text-sky-300' },
                    'ap_exam': { label: 'AP 2027 仿真卷', color: 'bg-violet-50 text-violet-600 border-violet-200 dark:bg-violet-950/40 dark:border-violet-800 dark:text-violet-300' },
                    'ap_practice': { label: 'AP 专题练习', color: 'bg-cyan-50 text-cyan-700 border-cyan-200 dark:bg-cyan-950/40 dark:border-cyan-800 dark:text-cyan-300' },
                    'handout': { label: '讲义/教案', color: 'bg-rose-50 text-rose-600 border-rose-200 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-300' }
                };

                container.innerHTML = papers.map(p => {
                    const typeInfo = paperTypeMap[p.paper_type] || { label: '试卷', color: 'bg-slate-100 text-slate-600' };
                    const dateStr = p.created_at ? new Date(p.created_at).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '未知时间';

                    return `
                        <div class="bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200/80 dark:border-slate-700/60 rounded-2xl p-4 flex items-center justify-between hover:border-brand-200 dark:hover:border-brand-600 hover:shadow-md transition-all group">
                            <div class="flex-1 min-w-0 pr-4">
                                <div class="flex items-center space-x-2 mb-1">
                                    <span class="inline-flex items-center text-xs font-semibold px-2 py-0.5 rounded-full border ${typeInfo.color}">
                                        ${typeInfo.label}
                                    </span>
                                    <h4 class="font-bold text-slate-800 dark:text-slate-100 text-sm truncate group-hover:text-brand-600 transition-colors">${escapeHtml(p.title)}</h4>
                                </div>
                                <div class="flex items-center space-x-4 text-xs text-slate-400">
                                    <span><i class="fa-solid fa-calculator text-[10px] mr-1 text-slate-400"></i>总分: <strong class="text-slate-600 dark:text-slate-300">${p.total_score}分</strong></span>
                                    <span><i class="fa-solid fa-list-check text-[10px] mr-1 text-slate-400"></i>题目数: <strong class="text-slate-600 dark:text-slate-300">${p.question_count}题</strong></span>
                                    <span><i class="fa-regular fa-clock text-[10px] mr-1 text-slate-400"></i>${dateStr}</span>
                                </div>
                                ${p.subtitle ? `<p class="text-xs text-slate-400 mt-1 truncate italic">备注: ${escapeHtml(p.subtitle)}</p>` : ''}
                            </div>
                            <div class="flex items-center space-x-2 shrink-0">
                                <button onclick="loadSavedPaper(${p.id})" class="records-primary-action" title="载入试卷至工作台">
                                    <i class="fa-solid fa-arrow-right-to-bracket text-[11px]"></i>
                                    <span>载入试卷</span>
                                </button>
                                <button onclick="quickExportPaperPdf(${p.id})" class="saved-paper-pdf-action" title="快速编译 PDF">
                                    <i class="fa-solid fa-file-pdf text-[11px]"></i>
                                    <span>PDF</span>
                                </button>
                                <button onclick="deleteSavedPaper(${p.id})" class="p-1.5 rounded-xl text-slate-400 hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition-colors" title="删除此保存试卷">
                                    <i class="fa-solid fa-trash-can text-xs"></i>
                                </button>
                            </div>
                        </div>
                    `;
                }).join('');
            }
        } catch (e) {
            console.error(e);
            const container = document.getElementById('savedPapersListContainer');
            if (container) {
                container.innerHTML = `<div class="text-center py-12 text-rose-500 text-xs">加载历史试卷失败: ${escapeHtml(e.message)}</div>`;
            }
        }
    };

    window.loadSavedPaper = async function (paperId) {
        try {
            if (window.showToast) window.showToast('正在载入试卷数据...', 'info');

            const res = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery(`/api/papers/${paperId}`)
                : `/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;

                // Update metadata
                window.PaperStore.meta.title = paper.title || '未命名试卷';
                window.PaperStore.meta.subtitle = paper.subtitle || '';
                window.PaperStore.meta.subject_label = paper.subject_label ?? null;
                window.PaperStore.meta.paper_type = paper.paper_type || 'exam';
                window.PaperStore.meta.section_order = normalizeSectionOrder(paper.section_order);
                window.PaperStore.meta.custom_sections = typeof normalizeCustomSections === 'function'
                    ? normalizeCustomSections(paper.custom_sections || []) : [];
                window.PaperStore.meta.show_notice = paper.show_notice !== false;
                window.PaperStore.meta.show_secret = paper.show_secret !== false;
                window.PaperStore.meta.province_group_id = paper.province_group_id || '';

                // Rebuild cart & questionsMap
                window.PaperStore.cart = [];
                if (paper.questions && paper.questions.length > 0) {
                    paper.questions.forEach(item => {
                        const qObj = item.question;
                        window.PaperStore.questionsMap[qObj.id] = qObj;
                        window.PaperStore.cart.push({
                            id: qObj.id,
                            score: item.score ?? 5
                        });
                    });
                }
                window.PaperStore.streamPagination.selected.page = 1;
                window.PaperStore.cartQuestionLoad = {
                    loading: false,
                    error: '',
                    missingIds: [],
                    confirmedMissingIds: [],
                    failedIds: []
                };
                saveCartToStorage();
                saveMetaToStorage();
                resetPaperAgentConversation();

                // Close through the shared manager so background inert/aria state is restored.
                window.closeSavedPapersModal();

                // Re-render UI
                if (typeof window.renderPaperWorkspace === 'function') {
                    await window.renderPaperWorkspace();
                }
                if (window.showToast) window.showToast(`已成功载入试卷: 《${paper.title}》`, 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '载入试卷失败', 'error');
            }
        } catch (e) {
            console.error('Load paper failed:', e);
            if (window.showToast) window.showToast('载入试卷请求失败', 'error');
        }
    };

    window.deleteSavedPaper = async function (paperId) {
        if (!confirm('确定要删除这份历史试卷记录吗？（不会影响题库中的题目数据）')) return;

        try {
            const res = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery(`/api/papers/${paperId}`)
                : `/api/papers/${paperId}`, { method: 'DELETE' });
            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('历史试卷已删除', 'success');
                window.openSavedPapersModal();
            } else {
                if (window.showToast) window.showToast(data.message || '删除失败', 'error');
            }
        } catch (e) {
            console.error('Delete paper failed:', e);
            if (window.showToast) window.showToast('删除试卷请求失败', 'error');
        }
    };

    window.quickExportPaperPdf = async function (paperId) {
        const actionKey = `saved-pdf:${paperId}`;
        if (!beginPaperAction(actionKey, '导出历史试卷 PDF')) return;
        try {
            const res = await fetch(window.QSmithCourse
                ? window.QSmithCourse.withQuery(`/api/papers/${paperId}`)
                : `/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;
                const cartQuestions = (paper.questions || []).map(item => ({
                    id: item.id,
                    score: item.score,
                    figure_align: getQuestionFigAlign(item.question),
                    figure_align_custom: Boolean(item.question.figure_align_custom || item.question.custom_figure_align),
                    figure_size: getQuestionFigSize(item.question)
                }));

                const tab = window.open('', '_blank');
                setPdfTabLoadingState(tab, '📄 试卷 PDF 编译中', '📄', `正在在线静默编译《${paper.title}》高清 PDF...`);

                const pdfRes = await fetch('/api/paper/export/pdf', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        title: paper.title,
                        subtitle: paper.subtitle,
                        paper_type: paper.paper_type,
                        section_order: normalizeSectionOrder(paper.section_order),
                        course_id: paper.course_id,
                        curriculum_id: paper.curriculum_id,
                        metadata: {
                            ...(paper.province_group_id ? { province_group_id: paper.province_group_id } : {}),
                            ...(paper.subject_label !== null && paper.subject_label !== undefined
                                ? { subject_label: paper.subject_label } : {}),
                            ...(paper.paper_type === 'physics_custom'
                                ? { custom_sections: normalizeCustomSections(paper.custom_sections || []) } : {})
                        },
                        target: 'paper',
                        questions: cartQuestions
                    })
                });

                if (pdfRes.ok && pdfRes.headers.get('content-type')?.includes('application/pdf')) {
                    const blob = await pdfRes.blob();
                    const url = URL.createObjectURL(blob);
                    if (tab && !tab.closed) {
                        tab.location.href = url;
                    }
                } else {
                    let errorData = {};
                    try { errorData = await pdfRes.json(); } catch (e) {}
                    if (tab && !tab.closed) {
                        setPdfTabErrorState(tab, '试卷 PDF 编译失败', errorData.diagnostic, errorData.message || '编译 PDF 失败');
                    }
                    if (window.showToast) window.showToast(errorData.message || '编译 PDF 失败', 'error');
                }
            }
        } catch (e) {
            console.error('Quick export PDF failed:', e);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // Dynamic Helper utilities
    function escapeHtml(str) {
        return window.QSmithSafe.escapeText(str);
    }

    function isWrittenQuestionType(type) {
        return !['single_choice', 'multi_choice', 'fill_in_blank'].includes(type || 'single_choice');
    }

    function normalizeSectionOrder(value) {
        return Array.isArray(value) ? [...new Set(value.filter(type => typeof type === 'string' && type.length > 0))] : [];
    }

    function getPaperTypeOrder(presentTypes, paperType, sectionOrder = []) {
        const order = ['single_choice', 'multi_choice', 'fill_in_blank', 'detailed_answer'];
        if (paperType === 'exam_19' || paperType === 'ap_exam') return order;
        const configured = window.systemMetadata && Array.isArray(window.systemMetadata.question_types)
            ? window.systemMetadata.question_types : [];
        configured.forEach(item => {
            if (item && typeof item.value === 'string' && presentTypes.includes(item.value) && !order.includes(item.value)) {
                order.push(item.value);
            }
        });
        presentTypes.forEach(type => {
            if (!order.includes(type)) order.push(type);
        });
        const preferred = normalizeSectionOrder(sectionOrder);
        return preferred.concat(order.filter(type => !preferred.includes(type)));
    }

    function getQuestionTypeCn(type) {
        if (!type) return '题目';
        if (window.systemMetadata && Array.isArray(window.systemMetadata.question_types)) {
            const found = window.systemMetadata.question_types.find(t => t && t.value === type && typeof t.label === 'string' && t.label.trim());
            if (found) return found.label;
        }
        const map = {
            single_choice: '单选题',
            multi_choice: '多选题',
            fill_in_blank: '填空题',
            detailed_answer: '解答题'
        };
        return Object.prototype.hasOwnProperty.call(map, type) ? map[type] : type;
    }

    function getDifficultyBadge(diff) {
        if (!diff) return '';
        let label = diff;
        let colorClass = '';
        if (window.systemMetadata && Array.isArray(window.systemMetadata.difficulties)) {
            const found = window.systemMetadata.difficulties.find(d => d.value === diff);
            if (found) {
                label = found.label;
                if (found.color) {
                    colorClass = found.color;
                }
            }
        } else {
            const fallbackMap = {
                easy: '普通题',
                easy_error: '易错题',
                medium: '挑战题',
                challenge: '挑战题',
                hard: '强基题',
                qiangji: '强基题'
            };
            label = fallbackMap[diff] || diff;
        }

        if (!colorClass) {
            if (typeof window.getDifficultyColor === 'function') {
                colorClass = window.getDifficultyColor(diff);
            } else if (diff === 'easy' || diff === 'normal') {
                colorClass = 'text-blue-600 bg-blue-50 border border-blue-200/60 dark:bg-blue-900/30 dark:text-blue-300';
            } else if (diff === 'easy_error') {
                colorClass = 'text-green-600 bg-green-50 border border-green-200/60 dark:bg-green-900/30 dark:text-green-300';
            } else if (diff === 'hard' || diff === 'qiangji') {
                colorClass = 'text-purple-600 bg-purple-50 border border-purple-200/60 dark:bg-purple-900/30 dark:text-purple-300';
            } else if (diff === 'challenge') {
                colorClass = 'text-red-600 bg-red-50 border border-red-200/60 dark:bg-red-900/30 dark:text-red-300';
            } else {
                colorClass = 'text-slate-600 bg-slate-100 border border-slate-200/60';
            }
        }

        const cleanLabel = String(label || '').replace(/[\u2700-\u27BF]|[\uE000-\uF8FF]|\uD83C[\uDC00-\uDFFF]|\uD83D[\uDC00-\uDFFF]|[\u2011-\u26FF]|\uD83E[\uDD00-\uDFFF]/g, '').trim();
        colorClass = window.QSmithSafe.safeClassList(colorClass, 'text-slate-600 bg-slate-100 border border-slate-200/60');
        return `<span class="px-2 py-0.5 rounded-lg text-xs font-semibold ${colorClass}">${escapeHtml(cleanLabel)}</span>`;
    }

    const figureLayoutWrites = Object.create(null);
    const figureLayoutMutationRevision = Object.create(null);

    function persistedFigureAlign(q) {
        const value = String(q && q.figure_align || 'right');
        return ['right', 'bottom_left', 'center', 'bottom_right'].includes(value) ? value : 'right';
    }

    function snapshotFigureLayoutsForBankFetch() {
        const revisions = { ...figureLayoutMutationRevision };
        const pending = Object.create(null);
        Object.keys(figureLayoutWrites).forEach(key => {
            const state = figureLayoutWrites[key];
            const q = window.PaperStore.questionsMap[key];
            if (!state || state.pending <= 0 || !q) return;
            pending[key] = {
                figure_align: persistedFigureAlign(q),
                custom_figure_align: q.custom_figure_align,
                figure_align_custom: Boolean(q.figure_align_custom),
                figure_size: getQuestionFigSize(q)
            };
        });
        return { revisions, pending };
    }

    function preserveNewerFigureLayout(question, snapshot) {
        const qid = parseInt(question && question.id, 10);
        if (!qid || !snapshot) return;
        const revisionChanged = (figureLayoutMutationRevision[qid] || 0)
            !== (snapshot.revisions[qid] || 0);
        const pendingLayout = snapshot.pending[qid];
        if (!revisionChanged && !pendingLayout) return;
        const current = window.PaperStore.questionsMap[qid];
        const source = current || pendingLayout;
        if (!source) return;
        question.figure_align = persistedFigureAlign(source);
        question.custom_figure_align = source.custom_figure_align;
        question.figure_align_custom = Boolean(source.figure_align_custom || source.custom_figure_align);
        question.figure_size = getQuestionFigSize(source);
    }

    function getFigureLayoutWriteState(qid, q) {
        if (!figureLayoutWrites[qid]) {
            figureLayoutWrites[qid] = {
                revision: 0,
                pending: 0,
                tail: Promise.resolve(),
                settled: Promise.resolve(),
                confirmed: {
                    figure_align: persistedFigureAlign(q),
                    custom_figure_align: q.custom_figure_align,
                    figure_align_custom: Boolean(q.figure_align_custom),
                    figure_size: getQuestionFigSize(q)
                }
            };
        }
        return figureLayoutWrites[qid];
    }

    window.waitForFigureLayoutWrite = async function(qid) {
        const normalizedId = parseInt(qid, 10);
        if (!normalizedId) return;
        while (true) {
            const state = figureLayoutWrites[normalizedId];
            if (!state || state.pending <= 0) return;
            const observed = state.settled;
            await observed.catch(() => undefined);
            const latest = figureLayoutWrites[normalizedId];
            if (!latest || latest.pending <= 0) return;
        }
    };

    window.hasPendingFigureLayoutWrite = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const state = normalizedId ? figureLayoutWrites[normalizedId] : null;
        return Boolean(state && state.pending > 0);
    };

    window.getFigureLayoutMutationRevision = function(qid) {
        const normalizedId = parseInt(qid, 10);
        return normalizedId ? (figureLayoutMutationRevision[normalizedId] || 0) : 0;
    };

    window.getCurrentQuestionFigureLayout = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const question = normalizedId ? window.PaperStore.questionsMap[normalizedId] : null;
        return question ? {
            figure_align: persistedFigureAlign(question),
            figure_align_custom: Boolean(question.figure_align_custom || question.custom_figure_align),
            figure_size: getQuestionFigSize(question)
        } : null;
    };

    function applyQuestionFigureLayout(question, layout) {
        if (!question || !layout) return;
        question.figure_align = persistedFigureAlign(layout);
        question.custom_figure_align = layout.custom_figure_align;
        question.figure_align_custom = Boolean(layout.figure_align_custom || layout.custom_figure_align);
        question.figure_size = normalizeFigureSize(layout.figure_size);
        if (layout.image_layouts && typeof layout.image_layouts === 'object') {
            question.image_layouts = window.ImageLayoutTools
                ? window.ImageLayoutTools.normalize(layout.image_layouts)
                : layout.image_layouts;
        }
    }

    function rerenderFigureLayoutPreviews() {
        if (typeof window.renderPart3QuestionStream === 'function') {
            window.renderPart3QuestionStream();
        }
        if (typeof window.renderPaperCanvas === 'function') {
            window.renderPaperCanvas();
        }
    }

    function refreshCurrentEditorFigureLayout(qid) {
        if (!window.EditorState || window.EditorState.questionId !== qid) return;
        if (typeof window.renderIllustrationBadges === 'function') {
            window.renderIllustrationBadges();
        }
        const textarea = document.getElementById('editContent');
        if (textarea) textarea.dispatchEvent(new Event('input'));
    }

    function syncCurrentEditorFigureLayout(qid, layout, commitBaseline = false, expectedCurrent = null) {
        if (!window.EditorState || window.EditorState.questionId !== qid || !window.FigureLayoutState) {
            return;
        }
        const align = persistedFigureAlign(layout);
        const size = normalizeFigureSize(layout && layout.figure_size);
        const customAlign = Boolean(
            layout && (layout.figure_align_custom || layout.custom_figure_align)
        );
        if (commitBaseline && typeof window.commitEditorFigureLayoutBaseline === 'function') {
            window.commitEditorFigureLayoutBaseline(qid, align, size, customAlign);
        }
        if (expectedCurrent && typeof window.FigureLayoutState.snapshot === 'function') {
            const editorLayout = window.FigureLayoutState.snapshot();
            if (editorLayout.figure_align !== persistedFigureAlign(expectedCurrent)
                    || editorLayout.figure_size !== normalizeFigureSize(expectedCurrent.figure_size)
                    || Boolean(editorLayout.figure_align_custom) !== Boolean(
                        expectedCurrent.figure_align_custom || expectedCurrent.custom_figure_align
                    )) {
                return;
            }
        }
        window.FigureLayoutState.setAlign(align);
        window.FigureLayoutState.setSize(size);
        window.FigureLayoutState.setCustomAlign(customAlign);
        refreshCurrentEditorFigureLayout(qid);
    }

    window.setFigureLayout = function (qid, alignVal, sizeVal, imageLayoutsOverride = null) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        const q = window.PaperStore.questionsMap[qid];
        if (!q) return;
        if (typeof window.isQuestionSaveInFlight === 'function' && window.isQuestionSaveInFlight()) {
            if (window.showToast) window.showToast('题目正在保存，请稍候再调整插图排版。', 'info');
            return;
        }

        const allowedAlignments = ['right', 'bottom_left', 'center', 'bottom_right'];
        const nextAlign = allowedAlignments.includes(alignVal) ? alignVal : getQuestionFigAlign(q);
        const nextSize = normalizeFigureSize(sizeVal);
        const writeState = getFigureLayoutWriteState(qid, q);
        const requestSequence = writeState.revision + 1;
        writeState.revision = requestSequence;
        writeState.pending += 1;
        figureLayoutMutationRevision[qid] = (figureLayoutMutationRevision[qid] || 0) + 1;
        const requestedLayout = {
            figure_align: nextAlign,
            custom_figure_align: nextAlign,
            figure_align_custom: true,
            figure_size: nextSize,
            image_layouts: window.ImageLayoutTools
                ? window.ImageLayoutTools.normalize(imageLayoutsOverride || q.image_layouts || {})
                : (imageLayoutsOverride || q.image_layouts || {})
        };
        if (!imageLayoutsOverride) {
            const parts = window.ImageLayoutTools
                ? window.ImageLayoutTools.split(q.content || '')
                : {matches: [], tailStart: Number.MAX_SAFE_INTEGER};
            new Set(parts.matches.filter(match => match.index >= parts.tailStart)
                .map(match => window.ImageLayoutTools ? window.ImageLayoutTools.key(match[1]) : match[1])).forEach(key => {
                if (requestedLayout.image_layouts[key]?.placement) {
                    delete requestedLayout.image_layouts[key].placement;
                    requestedLayout.image_layouts[key].align = 'center';
                }
            });
        }

        // Optimistically update both layout dimensions so position and size never
        // drift apart between the bank card and the A4 canvas.
        applyQuestionFigureLayout(q, requestedLayout);
        syncCurrentEditorFigureLayout(qid, requestedLayout);

        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();
        rerenderFigureLayoutPreviews();

        const formData = new FormData();
        formData.append('figure_align', nextAlign);
        formData.append('figure_size', nextSize);
        formData.append('image_layouts', JSON.stringify(requestedLayout.image_layouts));

        const requestPromise = writeState.tail.catch(() => undefined).then(() => fetch(
            `/api/questions/${qid}/figure_layout`,
            { method: 'POST', body: formData }
        )).then(async res => {
            const data = await res.json().catch(() => ({}));
            if (!res.ok || data.status !== 'success') {
                throw new Error(data.detail || data.message || `HTTP ${res.status}`);
            }
            return data;
        });
        writeState.tail = requestPromise;

        writeState.settled = requestPromise.then(data => {
            writeState.confirmed = {
                figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                custom_figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                figure_align_custom: data.figure_align_custom !== false,
                figure_size: normalizeFigureSize(data.figure_size || nextSize),
                image_layouts: window.ImageLayoutTools
                    ? window.ImageLayoutTools.normalize(data.image_layouts || requestedLayout.image_layouts)
                    : (data.image_layouts || requestedLayout.image_layouts)
            };
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    true
                );
            if (!editorReconciled && typeof window.commitEditorFigureLayoutBaseline === 'function'
                    && window.EditorState && window.EditorState.questionId === qid) {
                window.commitEditorFigureLayoutBaseline(
                    qid,
                    writeState.confirmed.figure_align,
                    writeState.confirmed.figure_size,
                    writeState.confirmed.figure_align_custom
                );
            }
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, true, requestedLayout);
            rerenderFigureLayoutPreviews();
            const alignLabels = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const seqNum = currentQuestion && currentQuestion.seq_num !== undefined
                ? currentQuestion.seq_num
                : qid;
            if (window.showToast) {
                window.showToast(`已调整题目 #${seqNum} 插图：${alignLabels[writeState.confirmed.figure_align]} · ${FIGURE_SIZE_LABELS[writeState.confirmed.figure_size]}`, 'success');
            }
        })
        .catch(err => {
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    false
                );
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, false, requestedLayout);
            rerenderFigureLayoutPreviews();
            console.error('Update figure layout failed:', err);
            if (window.showToast) window.showToast(`插图排版保存失败：${err.message}`, 'error');
        })
        .finally(() => {
            writeState.pending = Math.max(0, writeState.pending - 1);
            if (writeState.pending === 0 && writeState.revision === requestSequence) {
                delete figureLayoutWrites[qid];
            }
            if (typeof window.prunePaperQuestionCache === 'function') window.prunePaperQuestionCache();
        });
    };

    window.setFigureAlign = function (qid, alignVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentSize = getQuestionFigSize(q);
        const nextSize = alignVal === 'right' && ['medium', 'large'].includes(currentSize)
            ? 'small'
            : currentSize;
        window.setFigureLayout(qid, alignVal, nextSize);
    };

    window.setFigureSize = function (qid, sizeVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentAlign = getQuestionFigAlign(q);
        const nextAlign = currentAlign === 'right' && ['medium', 'large'].includes(sizeVal)
            ? 'bottom_right'
            : currentAlign;
        window.setFigureLayout(qid, nextAlign, sizeVal);
    };

    window.setFigureAbove = function (qid) {
        const question = window.PaperStore.questionsMap[parseInt(qid, 10)];
        if (!question) return;
        const parts = window.ImageLayoutTools.split(question.content || '');
        const keys = parts.matches.filter(match => match.index >= parts.tailStart)
            .map(match => window.ImageLayoutTools.key(match[1]));
        if (!keys.length) return;
        const layouts = {...(question.image_layouts || {})};
        keys.forEach(key => {
            layouts[key] = {...(layouts[key] || {align: 'center', size: 'auto'}), placement: 'above', align: 'center'};
        });
        window.setFigureLayout(qid, 'center', getQuestionFigSize(question), layouts);
    };

    window.showFigureAlignPopover = function (event, qid) {
        event.preventDefault();
        event.stopPropagation();

        qid = parseInt(qid, 10);
        const q = window.PaperStore.questionsMap[qid] || {};
        const currentAlign = getQuestionFigAlign(q);
        const currentSize = getQuestionFigSize(q);

        // Remove existing popover
        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();

        const popover = document.createElement('div');
        popover.id = 'figureAlignPopoverMenu';
        popover.setAttribute('role', 'dialog');
        popover.setAttribute('aria-label', '调整插图排版');
        popover.className = 'fixed z-50 w-56 bg-white/95 backdrop-blur-md rounded-2xl border border-slate-200 shadow-xl p-2 font-sans text-xs flex flex-col space-y-1 animate-in fade-in zoom-in-95 duration-150 dark:bg-slate-800 dark:border-slate-700 text-slate-800 dark:text-slate-100';

        // Position popover near mouse cursor
        let left = event.clientX + 5;
        let top = event.clientY + 5;

        // Keep inside viewport bounds
        if (left + 220 > window.innerWidth) left = window.innerWidth - 230;
        if (top + 265 > window.innerHeight) top = window.innerHeight - 275;

        popover.style.left = `${left}px`;
        popover.style.top = `${top}px`;

        popover.innerHTML = `
            <div class="px-2 py-1 text-xs font-bold text-slate-400 border-b border-slate-100 dark:border-slate-700 flex items-center justify-between">
                <span><i class="fa-solid fa-sliders text-brand-500 mr-1"></i> 调整插图排版</span>
                <button onclick="document.getElementById('figureAlignPopoverMenu').remove()" aria-label="关闭插图排版" class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <button onclick="window.setFigureAlign(${qid}, 'right')" aria-label="插图位置：题干右侧" aria-pressed="${currentAlign === 'right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干右侧 (默认)</span>
                ${currentAlign === 'right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAbove(${qid})" aria-label="插图位置：题干上方居中" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between">
                <span><i class="fa-solid fa-arrow-up text-xs mr-2 text-brand-500"></i> 题干上方居中</span>
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_left')" aria-label="插图位置：题干下方居左" aria-pressed="${currentAlign === 'bottom_left' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_left' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-left text-xs mr-2 text-brand-500"></i> 题干下方居左</span>
                ${currentAlign === 'bottom_left' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'center')" aria-label="插图位置：题干下方居中" aria-pressed="${currentAlign === 'center' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'center' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-center text-xs mr-2 text-brand-500"></i> 题干下方居中</span>
                ${currentAlign === 'center' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_right')" aria-label="插图位置：题干下方居右" aria-pressed="${currentAlign === 'bottom_right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干下方居右</span>
                ${currentAlign === 'bottom_right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <div class="mt-1 border-t border-slate-100 px-1 pt-2 dark:border-slate-700">
                <div class="mb-1 flex items-center justify-between px-1 text-xs text-slate-400">
                    <span>尺寸</span>
                    <span>${currentAlign === 'right' ? '中/大图自动改为下方居右' : '下方布局生效'}</span>
                </div>
                <div class="flex items-center gap-1">
                    ${FIGURE_SIZE_VALUES.map(size => `
                        <button type="button" onclick="window.setFigureSize(${qid}, '${size}')"
                            class="min-w-0 flex-1 rounded-md border px-1.5 py-1 text-center text-xs transition-colors ${currentSize === size ? 'border-brand-200 bg-brand-50 font-bold text-brand-700' : 'border-slate-200 bg-white text-slate-500 hover:border-brand-200 hover:text-brand-600 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300'}"
                            title="${currentAlign === 'right' && ['medium', 'large'].includes(size) ? '为避免挤压题干，将自动改为下方居右' : `插图尺寸：${FIGURE_SIZE_LABELS[size]}`}"
                            aria-label="插图尺寸：${FIGURE_SIZE_LABELS[size]}" aria-pressed="${currentSize === size ? 'true' : 'false'}">${FIGURE_SIZE_LABELS[size]}</button>
                    `).join('')}
                </div>
            </div>
        `;

        document.body.appendChild(popover);

        // Click outside listener
        const closeHandler = function (e) {
            if (!popover.contains(e.target)) {
                popover.remove();
                document.removeEventListener('click', closeHandler);
            }
        };
        setTimeout(() => {
            document.addEventListener('click', closeHandler);
        }, 50);
    };

    function handleFigureAlignImageEvent(event) {
        const image = event.target && event.target.closest
            ? event.target.closest('img[data-figure-align-qid]')
            : null;
        if (!image) return;
        const qid = parseInt(image.dataset.figureAlignQid, 10);
        if (!qid) return;
        event.preventDefault();
        event.stopPropagation();
        window.showFigureAlignPopover(event, qid);
    }

    document.addEventListener('click', handleFigureAlignImageEvent);
    document.addEventListener('contextmenu', handleFigureAlignImageEvent);

    function splitChoiceContentForPaperPreview(raw) {
        const source = String(raw || '');
        const beginMarker = '\\begin{choices}';
        const endMarker = '\\end{choices}';
        const beginIndex = source.indexOf(beginMarker);
        if (beginIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const endIndex = source.indexOf(endMarker, beginIndex + beginMarker.length);
        if (endIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const choicesEnd = endIndex + endMarker.length;
        return {
            stemRaw: `${source.slice(0, beginIndex)}\n${source.slice(choicesEnd)}`.trim(),
            choicesRaw: source.slice(beginIndex, choicesEnd).trim()
        };
    }

    function shouldPreserveInlinePaperImages(raw) {
        const source = String(raw || '');
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        const matches = [...source.matchAll(imagePattern)];
        if (matches.length === 0) return false;

        // A trailing image (or a trailing cluster of images) is the legacy
        // detachable figure layout controlled by figure_align.  As soon as
        // authored content continues after the first image, the image is an
        // inline document anchor.  This includes images inside tabular cells,
        // between sub-questions, and before captions or explanatory text.
        const firstImageIndex = matches[0].index || 0;
        const trailingContent = source.slice(firstImageIndex)
            .replace(imagePattern, '')
            .trim();
        return trailingContent.length > 0;
    }

    const FIGURE_SIZE_VALUES = ['auto', 'small', 'medium', 'large'];
    const FIGURE_SIZE_LABELS = {
        auto: '自动',
        small: '小',
        medium: '中',
        large: '大'
    };

    function normalizeFigureSize(value) {
        return FIGURE_SIZE_VALUES.includes(value) ? value : 'auto';
    }

    function getQuestionFigSize(q) {
        return normalizeFigureSize(q && q.figure_size);
    }

    function getFigureDimensions(figSize, figAlign, imageCount) {
        const count = Math.max(1, parseInt(imageCount, 10) || 1);
        if (figAlign === 'right') {
            return count > 1
                ? { maxWidth: 125, maxHeight: 115 }
                : { maxWidth: 155, maxHeight: 135 };
        }

        const size = normalizeFigureSize(figSize);
        const sharedDimensions = window.ImageLayoutTools && typeof window.ImageLayoutTools.sizeDimensions === 'function'
            ? window.ImageLayoutTools.sizeDimensions('detached', size) : null;
        if (sharedDimensions) return sharedDimensions;
        if (size === 'medium') return { maxWidth: 320, maxHeight: 240 };
        if (size === 'large') return { maxWidth: 420, maxHeight: 300 };
        if (size === 'auto' && count > 1) return { maxWidth: 150, maxHeight: 140 };
        return { maxWidth: 200, maxHeight: 170 };
    }

    function getDetachedFigureMetrics(raw, figAlign, figSize) {
        const fullSource = String(raw || '');
        const source = window.ImageLayoutTools ? window.ImageLayoutTools.split(fullSource).tail : fullSource;
        if (shouldPreserveInlinePaperImages(source)) {
            return {
                count: 0,
                effectiveAlign: figAlign || 'right',
                maxWidth: 0,
                maxHeight: 0,
                blockHeight: 0
            };
        }

        const sources = [];
        const imagePattern = /!\[.*?\]\(([^)]+)\)/g;
        let match;
        while ((match = imagePattern.exec(source)) !== null) {
            const value = String(match[1] || '').trim();
            if (value && !sources.includes(value)) sources.push(value);
        }
        const count = sources.length;
        const effectiveAlign = count > 1 && figAlign === 'right'
            ? 'center'
            : (figAlign || 'right');
        if (count === 0) {
            return { count, effectiveAlign, maxWidth: 0, maxHeight: 0, blockHeight: 0 };
        }

        let dimensions = getFigureDimensions(figSize, effectiveAlign, count);
        if (normalizeFigureSize(figSize) === 'auto' && count === 1 && effectiveAlign !== 'right') {
            // Natural dimensions are not available until the image loads. Reserve
            // the wide-image ceiling up front so pagination and solution space
            // cannot clip a late auto expansion from 200px to 420px.
            dimensions = { maxWidth: 420, maxHeight: 300 };
        }
        if (effectiveAlign === 'right') {
            return {
                count,
                effectiveAlign,
                ...dimensions,
                blockHeight: Math.max(0, dimensions.maxHeight - 70)
            };
        }

        // Reserve against the fixed A4 body, including both page borders.
        // This conservative upper bound is only the provisional figure/space
        // budget; final pagination still measures the loaded DOM at that width.
        const bodyWidth = A4_PAGE.width - 2 * A4_PAGE.margin - 2;
        const columns = Math.max(1, Math.floor(bodyWidth / (dimensions.maxWidth + 8)));
        const rows = Math.ceil(count / columns);
        return {
            count,
            effectiveAlign,
            ...dimensions,
            blockHeight: rows * dimensions.maxHeight + Math.max(0, rows - 1) * 8 + 30
        };
    }

    function figureImageStyle(dimensions) {
        return `max-width: min(100%, ${dimensions.maxWidth}px); max-height: ${dimensions.maxHeight}px; width: auto; height: auto;`;
    }

    function applyAutoFigureImageSize(image) {
        if (!image || image.dataset.figureSize !== 'auto') return;
        if (image.dataset.figureAlign === 'right' || image.dataset.figureImageCount !== '1') return;
        if (!(image.naturalWidth > 0) || !(image.naturalHeight > 0)) return;

        const isWide = image.naturalWidth / image.naturalHeight >= 1.6;
        const dimensions = isWide
            ? { maxWidth: 420, maxHeight: 300 }
            : { maxWidth: 200, maxHeight: 170 };
        image.style.maxWidth = `min(100%, ${dimensions.maxWidth}px)`;
        image.style.maxHeight = `${dimensions.maxHeight}px`;
        image.dataset.figureAutoResolved = isWide ? 'wide' : 'standard';
    }

    function initializeAutoFigureSizing(scope) {
        if (!scope || !scope.querySelectorAll) return;
        scope.querySelectorAll('img[data-figure-size="auto"]').forEach(image => {
            if (image.complete) {
                applyAutoFigureImageSize(image);
                return;
            }
            if (image.dataset.figureAutoListening === 'true') return;
            image.dataset.figureAutoListening = 'true';
            image.addEventListener('load', () => applyAutoFigureImageSize(image), { once: true });
        });
    }

    function paperContentReferenceContext(source, qid) {
        if (!window.PaperStore || !window.PaperStore.questionsMap) return null;
        const question = window.PaperStore.questionsMap[qid];
        const original = String(question && question.content || '');
        // Image extraction, choice cleanup and split options can change offsets.
        // Only a proved prefix keeps every original character at its position.
        if (!source || !original.startsWith(source) || !window.QuestionReferenceTools) return null;
        const checked = window.QuestionReferenceTools.prepare(original, {
            field: 'content', source: original,
            references: Array.isArray(question.question_references) ? question.question_references : []
        });
        const chars = Array.from(source);
        const references = checked.entries.filter(entry => entry.reference.end <= chars.length)
            .flatMap(entry => entry.members.map(member => ({
                ...member.reference,
                suffix: chars.slice(member.reference.end,
                    member.reference.end + Array.from(member.reference.suffix || '').length).join('')
            })));
        const signature = JSON.stringify((question.question_references || []).filter(item => item.field === 'content'));
        return {
            field: 'content', source, originalSource: original, sourceQuestionId: qid, references,
            isCurrent: () => String(window.PaperStore.questionsMap[qid]?.content || '') === original
                && !window.PaperStore.answerLoadingIds.has(qid)
                && JSON.stringify((window.PaperStore.questionsMap[qid]?.question_references || [])
                    .filter(item => item.field === 'content')) === signature
        };
    }

    function formatQuestionContentHtml(raw, qid = null, figAlign = 'right', embedInSolSpace = false, showControls = true, figSize = 'auto', imageLayouts = {}) {
        if (!raw) return embedInSolSpace ? { stemHtml: '', imgHtml: null } : '';
        let html = String(raw).trim();
        figAlign = figAlign || 'right';
        figSize = normalizeFigureSize(figSize);

        if (typeof window.cleanChoiceStemParentheses === 'function' && (html.includes('choices') || html.match(/^\s*[-*]?\s*[A-D][\.、\s]/m))) {
            if (html.includes('\\begin{choices}')) {
                const parts = html.split('\\begin{choices}');
                parts[0] = window.cleanChoiceStemParentheses(parts[0]);
                html = parts[0] + '\\begin{choices}' + parts[1];
            } else {
                html = window.cleanChoiceStemParentheses(html);
            }
        }

        if (window.ImageLayoutTools?.hasPlacements?.(html, imageLayouts)) {
            const placedHtml = window.parseMarkdownWithMath(html, imageLayouts, paperContentReferenceContext(html, qid));
            return embedInSolSpace ? {stemHtml: `<div>${placedHtml}</div>`, imgHtml: null, figAlign} : placedHtml;
        }

        const imageParts = window.ImageLayoutTools ? window.ImageLayoutTools.split(html) : null;
        if (imageParts?.tail && [...imageParts.tail.matchAll(/!\[.*?\]\(([^)]+)\)/g)].some(match =>
            imageLayouts?.[window.ImageLayoutTools.key(match[1])]?.width_cm
        )) {
            const customHtml = window.parseMarkdownWithMath(html, imageLayouts, paperContentReferenceContext(html, qid));
            return embedInSolSpace ? {stemHtml: `<div>${customHtml}</div>`, imgHtml: null, figAlign} : customHtml;
        }
        const anchoredHtml = imageParts && imageParts.tail && imageParts.body
            ? window.parseMarkdownWithMath(imageParts.body, imageLayouts, paperContentReferenceContext(imageParts.body, qid)) : '';
        if (imageParts && imageParts.tail) html = imageParts.tail;
        if (shouldPreserveInlinePaperImages(html)) {
            const inlineHtml = typeof window.parseMarkdownWithMath === 'function'
                ? window.parseMarkdownWithMath(html, imageLayouts, paperContentReferenceContext(html, qid))
                : window.QSmithSafe.sanitizeRichHtml(html);
            if (embedInSolSpace) {
                return {
                    stemHtml: `<div>${inlineHtml}</div>`,
                    imgHtml: null,
                    figAlign: figAlign
                };
            }
            return inlineHtml;
        }

        // 1. Extract ALL Markdown image syntaxes ![](/static/uploads/xxx.png) BEFORE KaTeX processing
        const imgSrcList = [];
        const imgMatches = [...html.matchAll(/!\[.*?\]\(([^)]+)\)/g)];
        imgMatches.forEach(m => {
            const safeSrc = window.QSmithSafe.safeImageUrl(m[1]);
            if (safeSrc && !imgSrcList.includes(safeSrc)) imgSrcList.push(safeSrc);
        });
        html = html.replace(/!\[.*?\]\(([^)]+)\)/g, '').trim();
        
        // 2. Process LaTeX formulas, \underline, choices environment & LaTeX standard paragraphs via preprocessFormulaForKaTeX
        if (typeof window.parseMarkdownWithMath === 'function') {
            html = window.parseMarkdownWithMath(html, imageLayouts, paperContentReferenceContext(html, qid));
        } else {
            html = window.QSmithSafe.sanitizeRichHtml(html);
        }

        const stemText = anchoredHtml + html;

        if (imgSrcList.length > 0) {
            // 如果存在多张插图且原设定为右侧，默认自动优化调整为下方居中 (center) 展示
            const effectiveAlign = (imgSrcList.length > 1 && figAlign === 'right') ? 'center' : (figAlign || 'right');
            const alignLabelMap = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const currentLabel = alignLabelMap[effectiveAlign] || '下方居中';
            const currentSizeLabel = FIGURE_SIZE_LABELS[figSize] || FIGURE_SIZE_LABELS.auto;
            const iconClass = effectiveAlign === 'center'
                ? 'fa-align-center'
                : (effectiveAlign === 'bottom_left' ? 'fa-align-left' : 'fa-align-right');
            const qidAttr = parseInt(qid, 10) || 0;
            const countTag = imgSrcList.length > 1 ? ` (${imgSrcList.length}图)` : '';
            const dimensions = getFigureDimensions(figSize, effectiveAlign, imgSrcList.length);
            const imageStyle = figureImageStyle(dimensions);
            const sizingAttrs = `data-figure-size="${figSize}" data-figure-align="${effectiveAlign}" data-figure-image-count="${imgSrcList.length}"`;

            const imgClass = showControls 
                ? 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm cursor-pointer hover:ring-2 hover:ring-brand-500 hover:scale-[1.02] transition-all inline-block'
                : 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm inline-block';

            const imgsHtml = imgSrcList.map((src, idx) => {
                const controlAttrs = showControls
                    ? `data-figure-align-qid="${qidAttr}" title="点击或右击可切换插图排版位置 (图${idx + 1} 当前: ${currentLabel})"`
                    : '';
                return `<img src="${window.QSmithSafe.escapeAttribute(src)}" alt="题目配图 ${idx + 1}" class="${imgClass}" style="${imageStyle}" ${sizingAttrs} ${controlAttrs} loading="lazy" decoding="async">`;
            }).join('');

            const btnHtml = showControls ? `
                <div class="mt-1 ${effectiveAlign === 'center' ? 'text-center' : (effectiveAlign === 'bottom_left' ? 'text-left' : 'text-right')}">
                    <button onclick="event.stopPropagation(); window.showFigureAlignPopover(event, ${qidAttr})" class="inline-flex items-center text-xs font-sans text-brand-700 bg-brand-50 hover:bg-brand-100 border border-brand-200/80 rounded-md px-1.5 py-0.5 transition-colors shadow-sm">
                        <i class="fa-solid ${iconClass} text-[9px] mr-1 text-brand-500"></i> ${currentLabel} · ${currentSizeLabel}${countTag} <i class="fa-solid fa-chevron-down text-[8px] ml-1 opacity-70"></i>
                    </button>
                </div>
            ` : '';

            const imgControlHtml = `
                <div class="inline-block max-w-full relative group/fig">
                    <div class="flex flex-wrap items-center ${effectiveAlign === 'center' ? 'justify-center' : (effectiveAlign === 'bottom_left' ? 'justify-start' : 'justify-end')} gap-2">
                        ${imgsHtml}
                    </div>
                    ${btnHtml}
                </div>
            `;

            if (embedInSolSpace && ['bottom_left', 'center', 'bottom_right'].includes(effectiveAlign)) {
                return {
                    stemHtml: `<div>${stemText}</div>`,
                    imgHtml: imgControlHtml,
                    figAlign: effectiveAlign
                };
            }

            if (effectiveAlign === 'bottom_left') {
                return `<div>${stemText}</div><div class="my-2 text-left">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'center') {
                return `<div>${stemText}</div><div class="my-2 text-center">${imgControlHtml}</div>`;
            } else if (effectiveAlign === 'bottom_right') {
                return `<div>${stemText}</div><div class="my-2 text-right">${imgControlHtml}</div>`;
            } else { // default 'right': Give text 70%+ dominant width, constrain figure container to 160px
                const rightImgsHtml = imgSrcList.map((src, idx) => {
                    const controlAttrs = showControls
                        ? `data-figure-align-qid="${qidAttr}" title="点击或右击可切换插图排版位置 (图${idx + 1} 当前: ${currentLabel})"`
                        : '';
                    const rightDimensions = getFigureDimensions(figSize, 'right', imgSrcList.length);
                    const rightImgClass = showControls
                        ? 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm cursor-pointer hover:ring-2 hover:ring-brand-500 hover:scale-[1.02] transition-all inline-block'
                        : 'paper-figure-image max-w-full object-contain rounded-lg border border-slate-200 shadow-sm inline-block';
                    return `<img src="${window.QSmithSafe.escapeAttribute(src)}" alt="题目配图 ${idx + 1}" class="${rightImgClass}" style="${figureImageStyle(rightDimensions)}" data-figure-size="${figSize}" data-figure-align="right" data-figure-image-count="${imgSrcList.length}" ${controlAttrs} loading="lazy" decoding="async">`;
                }).join('');

                const rightImgControlHtml = `
                    <div class="inline-block max-w-full relative group/fig">
                        <div class="flex flex-wrap items-center justify-end gap-1.5">
                            ${rightImgsHtml}
                        </div>
                        ${btnHtml}
                    </div>
                `;

                return `
                    <div class="flex items-start justify-between gap-3 my-1">
                        <div class="flex-1 min-w-0 pr-1" style="max-width: calc(100% - 170px);">${stemText}</div>
                        <div class="shrink-0 text-right" style="width: 160px; max-width: 160px;">${rightImgControlHtml}</div>
                    </div>
                `;
            }
        }
        
        if (embedInSolSpace) {
            return { stemHtml: stemText, imgHtml: null, figAlign: figAlign };
        }

        return stemText;
    }

    // Desktop close/update state provider for the cart, paper meta and paper actions.
    // Captured when the provider is initialized so helper-only test slices can
    // load these declarations before a synthetic window exists.
    let initialPaperMetaSignature = null;

    function desktopPaperStorageSnapshot() {
        const rawCart = localStorage.getItem(STORAGE_KEY_CART);
        const expectedCart = window.PaperStore.cart.length ? JSON.stringify(window.PaperStore.cart) : null;
        const rawMeta = localStorage.getItem(STORAGE_KEY_META);
        const metaJson = JSON.stringify(window.PaperStore.meta);
        let cartMatches = rawCart === expectedCart;
        if (!cartMatches && rawCart !== null) {
            try {
                cartMatches = JSON.stringify(JSON.parse(rawCart)) === JSON.stringify(window.PaperStore.cart);
            } catch (error) {
                cartMatches = false;
            }
        }
        let metaMatches = false;
        if (rawMeta === null) {
            metaMatches = metaJson === initialPaperMetaSignature;
        } else if (rawMeta === metaJson) {
            metaMatches = true;
        } else {
            try {
                // Older saved meta may lack newly added defaults or have a
                // different key order; compare the normalized merged object.
                const defaults = JSON.parse(initialPaperMetaSignature);
                const stored = JSON.parse(rawMeta);
                if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
                    metaMatches = JSON.stringify(Object.assign({}, defaults, stored)) === metaJson;
                }
            } catch (error) {
                metaMatches = false;
            }
        }
        return {
            rawCart,
            expectedCart,
            rawMeta,
            metaJson,
            cartMatches,
            metaMatches
        };
    }

    function desktopPaperState() {
        const activeTasks = [];
        const reasons = [];
        let dirty = false;
        try {
            const snapshot = desktopPaperStorageSnapshot();
            if (!snapshot.cartMatches) {
                dirty = true;
                reasons.push({
                    code: 'paper-cart-pending',
                    message: '组卷篮尚未同步到本地存储。',
                    blocking: false
                });
            }
            if (!snapshot.metaMatches) {
                dirty = true;
                reasons.push({
                    code: 'paper-meta-pending',
                    message: '卷面设置尚未同步到本地存储。',
                    blocking: false
                });
            }
        } catch (error) {
            dirty = true;
            reasons.push({
                code: 'paper-storage-unavailable',
                message: '无法读取组卷篮的本地存储。',
                blocking: true
            });
        }
        paperActionInFlight.forEach(key => {
            const action = String(key);
            let kind = 'paper-action';
            if (action.startsWith('pdf')) kind = 'paper-export-pdf';
            else if (action.startsWith('word')) kind = 'paper-export-word';
            else if (action.includes('latex') || action.includes('bundle')) kind = 'paper-export-latex';
            else if (action === 'save') kind = 'paper-save';
            else if (action === 'reload') kind = 'paper-load';
            activeTasks.push({ id: 'paper-action:' + action, kind, state: 'running', canCancel: false });
        });
        if (window.PaperStore.aiSelectionBusy) {
            activeTasks.push({ id: 'paper-ai-selection', kind: 'paper-ai-selection', state: 'running', canCancel: false });
        }
        if (window.PaperStore.agentBusy) {
            activeTasks.push({
                id: 'paper-agent',
                kind: 'paper-ai-agent',
                state: 'running',
                canCancel: Boolean(paperAgentAbortController)
            });
        }
        if (window.PaperStore.aiBlueprintLoading || window.PaperStore.aiReferenceLoading) {
            activeTasks.push({ id: 'paper-ai-load', kind: 'paper-ai-load', state: 'loading', canCancel: false });
        }
        if (window.PaperStore.cartQuestionLoad?.loading || cartQuestionsLoadPromise) {
            activeTasks.push({
                id: 'paper-cart-load',
                kind: 'paper-load',
                state: 'loading',
                canCancel: Boolean(bankQuestionsAbortController)
            });
        }
        return { dirty, reasons, activeTasks };
    }

    function desktopPaperFlush() {
        saveCartToStorage();
        saveMetaToStorage();
        const remaining = [];
        try {
            const snapshot = desktopPaperStorageSnapshot();
            if (!snapshot.cartMatches) {
                remaining.push({
                    code: 'paper-cart-storage-failed',
                    message: '组卷篮未能写入本地存储。',
                    blocking: true
                });
            }
            if (!snapshot.metaMatches) {
                remaining.push({
                    code: 'paper-meta-storage-failed',
                    message: '卷面设置未能写入本地存储。',
                    blocking: true
                });
            }
        } catch (error) {
            remaining.push({
                code: 'paper-storage-failed',
                message: '组卷篮或卷面设置未能写入本地存储。',
                blocking: true
            });
        }
        return { remaining, errors: [] };
    }

    function initDesktopPaperProvider() {
        if (initialPaperMetaSignature === null) {
            initialPaperMetaSignature = JSON.stringify(window.PaperStore.meta);
        }
        if (window.QSmithDesktop && typeof window.QSmithDesktop.registerStateProvider === 'function') {
            window.QSmithDesktop.registerStateProvider('paper', {
                state: desktopPaperState,
                flush: desktopPaperFlush
            });
        }
    }

    // Init on DOMContentLoaded
    document.addEventListener('DOMContentLoaded', function () {
        initPaperSplitResizer();
        loadStateFromStorage();
        loadPaperAgentConversation();
        updateCartBadges();
    });

    initDesktopPaperProvider();

})();
