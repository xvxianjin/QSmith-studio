        // Teaching-goal search is a read-only view over the active course. It
        // never calls a model, changes the question bank or adds cart items.
        (() => {
            'use strict';

            const PAGE_SIZE = 20;
            const MAX_QUERY_LENGTH = 500;
            const TYPE_LABELS = Object.freeze({
                single_choice: '单选题',
                multi_choice: '多选题',
                fill_in_blank: '填空题',
                detailed_answer: '解答题'
            });
            const MATCH_FIELD_LABELS = Object.freeze({
                content: '题干',
                answer_markdown: '解析',
                review: '教师评析',
                source: '来源',
                tags: '标签',
                category_compulsory: '学段',
                category_chapter: '章节',
                category_knowledge: '小节',
                knowledge_points: '知识点'
            });
            const TEACHING_MATCH_FIELD_LABELS = Object.freeze({
                'knowledge_points.name': '知识点名称',
                'knowledge_points.code': '知识点编码',
                'facets.content': '标注内容字段',
                'facets.evidence_quote': '标注引文字段'
            });
            const FACET_ORDER = Object.freeze(['core', 'condition', 'method', 'pitfall']);
            const FACET_LABELS = Object.freeze({
                core: '核心认识',
                condition: '适用条件',
                method: '解题方法',
                pitfall: '易错点'
            });
            const FACET_STATUS_LABELS = Object.freeze({
                confirmed: '已确认',
                suggested: '建议'
            });
            const EVIDENCE_SOURCE_LABELS = Object.freeze({
                content: '题干',
                answer_markdown: '解析',
                review: '教师评析',
                inferred: '推断'
            });
            const ANNOTATION_STATE_LABELS = Object.freeze({
                unannotated: '未标注',
                pending: '待审核',
                reviewed: '已审核',
                needs_evidence: '缺少证据',
                stale: '已过期'
            });
            const REVIEW_STATUS_LABELS = Object.freeze({
                pending: '待处理',
                approved: '已通过',
                rejected: '未通过'
            });
            const STALE_REASON_LABELS = Object.freeze({
                source_changed: '题目原文或图片已变化',
                catalog_changed: '知识点目录已更新',
                policy_changed: '标注规范已更新',
                state_stale: '标注记录已过期',
                annotation_changed: '已保存的关系或标注被手动修改',
                unannotated: '尚无审核记录',
                source_unavailable: '无法核验图片',
                index_unavailable: '审核索引暂不可读'
            });
            const state = {
                initialized: false,
                open: false,
                controller: null,
                sequence: 0,
                loading: false,
                page: 1,
                totalPages: 1,
                query: '',
                difficulty: '',
                background: [],
                lastFocus: null
            };
            let elements = null;

            function byId(id) {
                return document.getElementById(id);
            }

            function courseId() {
                const active = window.QSmithCourse && window.QSmithCourse.active;
                if (active && typeof active.courseId === 'string' && active.courseId) {
                    return active.courseId;
                }
                const bodyId = document.body && document.body.dataset
                    ? document.body.dataset.courseId
                    : '';
                return bodyId || 'cn_hs_math';
            }

            function courseName() {
                const active = window.QSmithCourse && window.QSmithCourse.active;
                return active && active.courseName ? active.courseName : courseId();
            }

            function create(tagName, className, text) {
                const node = document.createElement(tagName);
                if (className) node.className = className;
                if (text !== undefined && text !== null) node.textContent = String(text);
                return node;
            }

            function clearNode(node) {
                while (node.firstChild) node.removeChild(node.firstChild);
            }

            function setStatus(message, tone) {
                if (!elements || !elements.status) return;
                elements.status.textContent = message || '';
                elements.status.dataset.tone = tone || '';
            }

            function setBusy(busy) {
                state.loading = Boolean(busy);
                if (!elements) return;
                elements.form.setAttribute('aria-busy', busy ? 'true' : 'false');
                elements.submit.disabled = Boolean(busy);
                const label = elements.submit.querySelector('span');
                if (label) label.textContent = busy ? '检索中…' : '检索';
            }

            function setPager(page, totalPages) {
                state.page = page;
                state.totalPages = totalPages;
                if (!elements) return;
                elements.pager.hidden = totalPages <= 1;
                elements.pageLabel.textContent = `第 ${page} / ${totalPages} 页`;
                elements.prev.disabled = page <= 1 || state.loading;
                elements.next.disabled = page >= totalPages || state.loading;
            }

            function hidePager() {
                state.page = 1;
                state.totalPages = 1;
                if (!elements) return;
                elements.pager.hidden = true;
                elements.pageLabel.textContent = '第 1 / 1 页';
                elements.prev.disabled = true;
                elements.next.disabled = true;
            }

            function textExcerpt(value, limit) {
                const compact = String(value == null ? '' : value).replace(/\s+/g, ' ').trim();
                if (!compact) return '';
                return compact.length > limit ? compact.slice(0, limit) + '…' : compact;
            }

            function stateBlock(title, description) {
                const block = create('div', 'teaching-search-state');
                block.appendChild(create('strong', '', title));
                if (description) block.appendChild(create('p', '', description));
                return block;
            }

            function renderInitialState() {
                if (!elements) return;
                clearNode(elements.results);
                elements.results.appendChild(stateBlock(
                    '输入教学目标后检索',
                    '候选来自当前课程已保存的教学目标、知识点标注与依据。空结果不等于题库没有相关题。'
                ));
                hidePager();
                setStatus('', '');
            }

            function updateCourseHint() {
                if (!elements) return;
                elements.courseHint.textContent =
                    `当前课程：${courseName()}。切换课程后需要重新检索。`;
            }

            function abortCurrent() {
                state.sequence += 1;
                if (state.controller) {
                    state.controller.abort();
                    state.controller = null;
                }
            }

            function buildUrl(query, page, course, difficulty) {
                const params = new URLSearchParams();
                params.set('course_id', course || courseId());
                params.set('teaching_query', query);
                if (difficulty) params.set('complexity_tiers', difficulty);
                params.set('profile', 'teaching');
                params.set('page_size', String(PAGE_SIZE));
                params.set('page', String(page));
                return `/api/agent/questions?${params.toString()}`;
            }

            function payloadProblem(payload, expectedCourse, expectedPage) {
                if (!payload || typeof payload !== 'object') return '返回内容不是对象';
                if (payload.profile !== 'teaching') return '未返回 teaching 读取层次';
                if (typeof payload.course_id !== 'string' || !payload.course_id) {
                    return '缺少响应 course_id';
                }
                if (payload.course_id !== expectedCourse) {
                    return `响应课程 ${payload.course_id} 与当前课程 ${expectedCourse} 不一致`;
                }
                const index = payload.teaching_index;
                if (!index || typeof index !== 'object') return '缺少 teaching_index';
                if (!['ready', 'empty_catalog', 'unavailable'].includes(index.status)) {
                    return 'teaching_index.status 不受支持';
                }
                if (!Number.isInteger(index.catalog_total) || index.catalog_total < 0) {
                    return 'teaching_index.catalog_total 无效';
                }
                if (typeof index.annotation_states_available !== 'boolean') {
                    return 'teaching_index.annotation_states_available 缺失';
                }
                if (typeof index.facets_available !== 'boolean') {
                    return 'teaching_index.facets_available 缺失';
                }
                const plan = payload.teaching_query_plan;
                if (!plan || typeof plan !== 'object') return '缺少 teaching_query_plan';
                if (plan.status !== 'recognized' && plan.status !== 'no_recognized_terms') {
                    return 'teaching_query_plan.status 不受支持';
                }
                if (!Array.isArray(plan.terms)
                    || !plan.terms.every(term => typeof term === 'string')) {
                    return 'teaching_query_plan.terms 无效';
                }
                if (!Array.isArray(plan.excluded_terms)
                    || !plan.excluded_terms.every(term => typeof term === 'string')) {
                    return 'teaching_query_plan.excluded_terms 无效';
                }
                if (!Array.isArray(plan.recognized_points)) {
                    return 'teaching_query_plan.recognized_points 无效';
                }
                if (!Array.isArray(plan.unrecognized_terms)
                    || !plan.unrecognized_terms.every(term => typeof term === 'string')) {
                    return 'teaching_query_plan.unrecognized_terms 无效';
                }
                if (plan.status === 'recognized' && !plan.terms.length) {
                    return 'teaching_query_plan 声明已识别但没有检索词';
                }
                if (plan.status === 'no_recognized_terms' && plan.terms.length) {
                    return 'teaching_query_plan 未识别却返回了检索词';
                }
                if (plan.semantic_inference !== false) {
                    return 'teaching_query_plan 声明了语义推断';
                }
                if (!['all_terms', 'matched_topics_any'].includes(plan.combination)) {
                    return 'teaching_query_plan.combination 不受支持';
                }
                if (typeof plan.truncated !== 'boolean') {
                    return 'teaching_query_plan.truncated 缺失';
                }
                if (!Array.isArray(payload.items)) return '缺少 items 列表';
                if (plan.status === 'no_recognized_terms' && payload.items.length) {
                    return '未识别教学目标却返回了候选';
                }
                if (!Number.isInteger(payload.total) || payload.total < 0) return 'total 无效';
                if (!Number.isInteger(payload.page) || payload.page !== expectedPage) {
                    return `响应页码 ${payload.page} 与请求页码 ${expectedPage} 不一致`;
                }
                if (payload.page_size !== PAGE_SIZE) {
                    return `响应 page_size ${payload.page_size} 与请求 ${PAGE_SIZE} 不一致`;
                }
                if (!Number.isInteger(payload.total_pages) || payload.total_pages < 1) {
                    return 'total_pages 无效';
                }
                if (payload.page > payload.total_pages) return 'page 超出 total_pages';
                if (payload.next_page !== null
                    && (!Number.isInteger(payload.next_page) || payload.next_page < 2)) {
                    return 'next_page 无效';
                }
                if (payload.next_page !== null && payload.next_page !== expectedPage + 1) {
                    return 'next_page 与当前分页不衔接';
                }
                if (typeof payload.truncated !== 'boolean') return 'truncated 缺失';
                if (payload.items.length > PAGE_SIZE) {
                    return `items 数量超过请求的 ${PAGE_SIZE} 条`;
                }
                for (const item of payload.items) {
                    if (!item || typeof item !== 'object' || !Number.isInteger(item.id)) {
                        return '候选项缺少有效 id';
                    }
                    if (Object.prototype.hasOwnProperty.call(item, 'course_id')
                        && item.course_id !== expectedCourse) {
                        return '候选项 course_id 与当前课程不一致';
                    }
                    const evidence = item.teaching_evidence;
                    if (!evidence || typeof evidence !== 'object') {
                        return '候选项缺少 teaching_evidence';
                    }
                    if (!Array.isArray(evidence.knowledge_points)) {
                        return '候选项 knowledge_points 无效';
                    }
                    if (!Array.isArray(evidence.facets)) return '候选项 facets 无效';
                    const annotation = evidence.annotation_state;
                    if (!annotation || typeof annotation !== 'object') {
                        return '候选项缺少 annotation_state';
                    }
                    if (!['unannotated', 'pending', 'reviewed', 'needs_evidence', 'stale']
                        .includes(annotation.state)) {
                        return '候选项 annotation_state.state 不受支持';
                    }
                    if (!['pending', 'approved', 'rejected'].includes(annotation.review_status)) {
                        return '候选项 annotation_state.review_status 不受支持';
                    }
                    if (annotation.state === 'needs_evidence'
                        && annotation.review_status === 'approved') {
                        return '缺少证据的标注不能标记为已通过';
                    }
                    if (typeof annotation.stale !== 'boolean') {
                        return '候选项 annotation_state.stale 无效';
                    }
                    if (!Array.isArray(annotation.stale_reasons)
                        || !annotation.stale_reasons.every(reason => typeof reason === 'string')) {
                        return '候选项 annotation_state.stale_reasons 无效';
                    }
                    if (annotation.generation !== null
                        && !Number.isInteger(annotation.generation)) {
                        return '候选项 annotation_state.generation 无效';
                    }
                }
                return '';
            }

            function matchReasonText(reason) {
                const field = MATCH_FIELD_LABELS[reason.field] || reason.field || '相关字段';
                if (reason.name && reason.code) return `${field}：${reason.name}（${reason.code}）`;
                if (reason.name) return `${field}：${reason.name}`;
                if (reason.code) return `${field}：${reason.code}`;
                if (reason.query) return `${field}：命中“${reason.query}”`;
                return field;
            }

            function appendMetadata(card, item) {
                const meta = create('div', 'teaching-search-meta');
                const type = TYPE_LABELS[item.question_type] || item.question_type || '题型未标注';
                meta.appendChild(create('span', 'teaching-search-badge', type));
                const idText = item.seq_num !== undefined && item.seq_num !== null
                    ? `#${item.seq_num}`
                    : `ID ${item.id}`;
                meta.appendChild(create('span', 'teaching-search-id', idText));
                if (item.source) {
                    meta.appendChild(create('span', 'teaching-search-source', textExcerpt(item.source, 80)));
                }
                card.appendChild(meta);
            }

            function appendKnowledgePoints(card, item) {
                const points = Array.isArray(item.knowledge_points) ? item.knowledge_points : [];
                if (!points.length) return;
                const section = create('section', 'teaching-search-section');
                section.appendChild(create('h4', '', '知识点标注'));
                const list = create('ul', 'teaching-search-points');
                points.forEach(point => {
                    const role = point.role === 'main' ? '主要考查' : '辅助考查';
                    const status = point.status === 'confirmed' ? '已确认' : '待确认';
                    const label = point.name || point.code || '未命名知识点';
                    const code = point.code ? `（${point.code}）` : '';
                    list.appendChild(create('li', '', `${label}${code} · ${role} · ${status}`));
                });
                section.appendChild(list);
                card.appendChild(section);
            }

            function appendMatchReasons(card, item) {
                const reasons = Array.isArray(item.match_reasons) ? item.match_reasons : [];
                if (!reasons.length) return;
                const section = create('section', 'teaching-search-section');
                section.appendChild(create('h4', '', '题库词面命中（仅表示筛选字段命中）'));
                const list = create('ul', 'teaching-search-reasons');
                reasons.forEach(reason => {
                    if (reason && typeof reason === 'object') {
                        list.appendChild(create('li', '', matchReasonText(reason)));
                    }
                });
                if (list.firstChild) {
                    section.appendChild(list);
                    card.appendChild(section);
                }
            }

            function teachingMatchText(reason) {
                const field = TEACHING_MATCH_FIELD_LABELS[reason.field] || reason.field || '索引字段';
                const query = reason.query ? `“${reason.query}”` : '';
                const code = reason.code ? `（${reason.code}）` : '';
                return `${field}命中${query}${code}`;
            }

            function appendTeachingMatchReasons(card, item) {
                const reasons = Array.isArray(item.teaching_match_reasons)
                    ? item.teaching_match_reasons
                    : [];
                if (!reasons.length) return;
                const section = create('section', 'teaching-search-section');
                section.appendChild(create('h4', '', '教学目标索引命中（不是解题证据）'));
                const list = create('ul', 'teaching-search-reasons');
                reasons.forEach(reason => {
                    if (reason && typeof reason === 'object') {
                        list.appendChild(create('li', '', teachingMatchText(reason)));
                    }
                });
                if (list.firstChild) {
                    section.appendChild(list);
                    card.appendChild(section);
                }
            }

            function statusBadge(text, tone) {
                return create('span', `teaching-search-status-badge ${tone || ''}`, text);
            }

            function annotationReasons(annotation) {
                const reasons = annotation && Array.isArray(annotation.stale_reasons)
                    ? annotation.stale_reasons
                    : [];
                return reasons
                    .filter(reason => typeof reason === 'string' && reason)
                    .map(reason => STALE_REASON_LABELS[reason] || reason);
            }

            function annotationContext(annotation, index) {
                const flags = index && typeof index === 'object' ? index : {};
                if (flags.annotation_states_available === false) {
                    return '当前服务无法读取本题的审核索引';
                }
                const current = annotation && typeof annotation === 'object' ? annotation : null;
                const currentState = current ? current.state : '';
                if (currentState === 'unannotated') return '本题没有已保存的审核记录';
                if (currentState === 'needs_evidence') {
                    return '本题缺少可核验的图片或原文证据，暂不能通过审核';
                }
                if (currentState === 'pending') return '本题标注仍在待审核';
                if (currentState === 'stale') return '本题原标注已过期';
                if (currentState === 'reviewed') {
                    if (current.review_status === 'approved') return '本题已通过审核';
                    if (current.review_status === 'rejected') return '本题审核未通过';
                    return '本题已审核';
                }
                return '本题暂未确认审核状态';
            }

            function appendAnnotationState(card, evidence, index) {
                const annotation = evidence && evidence.annotation_state
                    && typeof evidence.annotation_state === 'object'
                    ? evidence.annotation_state
                    : null;
                const section = create('section', 'teaching-search-annotation');
                const heading = create('div', 'teaching-search-annotation-heading');
                heading.appendChild(create('h4', '', '标注与审核状态'));

                const flags = index && typeof index === 'object' ? index : {};
                if (flags.annotation_states_available === false) {
                    heading.appendChild(statusBadge('审核状态暂不可读', 'is-muted'));
                } else if (!annotation) {
                    heading.appendChild(statusBadge('审核状态缺失', 'is-warning'));
                } else {
                    const state = annotation.state === 'unannotated' || annotation.state === 'pending'
                        || annotation.state === 'reviewed' || annotation.state === 'needs_evidence'
                        || annotation.state === 'stale'
                        ? annotation.state
                        : 'unannotated';
                    const stale = annotation.stale === true || state === 'stale';
                    const tone = state === 'unannotated' ? 'is-muted'
                        : state === 'needs_evidence' || annotation.review_status === 'rejected'
                            ? 'is-warning'
                            : state === 'reviewed' && annotation.review_status === 'approved'
                                ? 'is-success'
                                : state === 'stale' ? 'is-warning' : 'is-pending';
                    heading.appendChild(statusBadge(ANNOTATION_STATE_LABELS[state] || state, tone));
                    if (stale && state !== 'stale') {
                        heading.appendChild(statusBadge('已过期', 'is-warning'));
                    }
                    if (annotation.review_status) {
                        const review = REVIEW_STATUS_LABELS[annotation.review_status]
                            || annotation.review_status;
                        heading.appendChild(statusBadge(`审核：${review}`, 'is-review'));
                    }
                }
                section.appendChild(heading);

                if (flags.annotation_states_available === false) {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '当前服务无法读取本题的审核索引，不能据此判断是否已审核。'));
                    card.appendChild(section);
                    return;
                }
                if (!annotation) {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '本题缺少审核状态字段，不能据此判断是否已审核。'));
                } else if (annotation.state === 'unannotated') {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '本题没有已保存的审核记录。这不表示题目有误，也不能当作已经审核。'));
                } else if (annotation.state === 'needs_evidence') {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '本题缺少可核验的图片或原文证据，暂不能通过审核。'));
                }
                const reasons = annotationReasons(annotation);
                const relevantReasons = annotation && annotation.state === 'unannotated'
                    ? reasons.filter(reason => reason !== STALE_REASON_LABELS.unannotated)
                    : reasons;
                const stale = annotation && (annotation.stale === true || annotation.state === 'stale');
                if (stale) {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '标注已过期，旧标注不能继续当作当前题目的可靠依据。'));
                }
                if (relevantReasons.length) {
                    const list = create('ul', 'teaching-search-stale-reasons');
                    relevantReasons.forEach(reason => list.appendChild(create('li', '', reason)));
                    section.appendChild(list);
                }
                card.appendChild(section);
            }

            function appendTeachingKnowledgePoints(card, points, annotation, index) {
                const section = create('section', 'teaching-search-section');
                section.appendChild(create('h4', '', '知识点关联与原文依据'));
                const list = create('div', 'teaching-search-kp-list');
                const items = Array.isArray(points) ? points : [];
                items.forEach(point => {
                    if (!point || typeof point !== 'object') return;
                    const item = create('article', 'teaching-search-kp');
                    const heading = create('div', 'teaching-search-kp-heading');
                    const name = point.name || point.code || '未命名知识点';
                    heading.appendChild(create('strong', '', name));
                    if (point.code) heading.appendChild(create('span', 'teaching-search-kp-code', point.code));
                    if (point.role) {
                        heading.appendChild(create('span', 'teaching-search-kp-tag',
                            point.role === 'main' ? '主要' : '辅助'));
                    }
                    if (point.status) {
                        heading.appendChild(create('span', 'teaching-search-kp-tag',
                            point.status === 'confirmed' ? '教师确认' : '建议'));
                    }
                    if (point.scope) {
                        heading.appendChild(create('span', 'teaching-search-kp-scope', point.scope));
                    }
                    item.appendChild(heading);
                    if (point.reason) {
                        item.appendChild(create('p', 'teaching-search-kp-reason',
                            `关联理由：${point.reason}`));
                    }
                    if (point.evidence && point.evidence_source !== 'inferred') {
                        const source = EVIDENCE_SOURCE_LABELS[point.evidence_source]
                            || point.evidence_source || '原文';
                        const quote = create('p', 'teaching-search-quote');
                        quote.appendChild(create('strong', '', '原文依据'));
                        quote.appendChild(create('span', '', `${source}：“${point.evidence}”`));
                        item.appendChild(quote);
                    } else if (point.evidence_source === 'inferred') {
                        item.appendChild(create('p', 'teaching-search-inferred',
                            '推断依据，未提供原文引文。'));
                    }
                    list.appendChild(item);
                });
                if (list.firstChild) {
                    section.appendChild(list);
                } else {
                    const flags = index && typeof index === 'object' ? index : {};
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        flags.annotation_states_available === false
                            ? '当前服务无法读取本题的审核索引，暂不能确认知识点关联记录是否完整。'
                            : `${annotationContext(annotation, flags)}，暂无已保存的知识点关联与原文依据。`));
                }
                card.appendChild(section);
            }

            function appendFacet(facet) {
                const facetType = FACET_ORDER.includes(facet.facet_type)
                    ? facet.facet_type
                    : 'other';
                const item = create('article', 'teaching-search-facet');
                const heading = create('div', 'teaching-search-facet-heading');
                heading.appendChild(statusBadge(
                    FACET_LABELS[facetType] || facet.facet_type || '其他标注',
                    'is-facet'
                ));
                const status = facet.status ? FACET_STATUS_LABELS[facet.status] || facet.status : '';
                if (status) heading.appendChild(statusBadge(status, 'is-review'));
                if (typeof facet.confidence === 'number' && Number.isFinite(facet.confidence)) {
                    const confidence = create('span', 'teaching-search-confidence',
                        `标注参考值 ${facet.confidence.toFixed(2)}`);
                    confidence.title = '标注参考值，不代表准确率，也不作为审核阈值';
                    heading.appendChild(confidence);
                }
                item.appendChild(heading);
                if (facet.content) item.appendChild(create('p', '', facet.content));
                if (facet.evidence_quote && facet.evidence_source !== 'inferred') {
                    const source = EVIDENCE_SOURCE_LABELS[facet.evidence_source]
                        || facet.evidence_source || '原文';
                    const quote = create('p', 'teaching-search-quote');
                    quote.appendChild(create('strong', '', '原文依据'));
                    quote.appendChild(create('span', '',
                        `${source}：“${facet.evidence_quote}”`));
                    item.appendChild(quote);
                } else if (facet.evidence_source === 'inferred' || !facet.evidence_quote) {
                    item.appendChild(create('p', 'teaching-search-inferred',
                        '推断依据，未提供原文引文。'));
                }
                return item;
            }

            function appendFacets(card, evidence, index) {
                const facets = Array.isArray(evidence && evidence.facets) ? evidence.facets : [];
                const available = !index || index.facets_available !== false;
                const annotation = evidence && evidence.annotation_state
                    && typeof evidence.annotation_state === 'object'
                    ? evidence.annotation_state
                    : null;
                if (!available) {
                    const section = create('section', 'teaching-search-section');
                    section.appendChild(create('h4', '', '教学目标标注'));
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '当前服务暂不可读取本题的教学目标标注。'));
                    card.appendChild(section);
                    return;
                }
                if (!facets.length) {
                    const section = create('section', 'teaching-search-section');
                    section.appendChild(create('h4', '', '教学目标标注'));
                    const flags = index && typeof index === 'object' ? index : {};
                    const message = flags.annotation_states_available === false
                        ? '当前服务无法读取本题的审核索引，暂不能确认教学目标标注是否完整。'
                        : `${annotationContext(annotation, flags)}，暂无已保存的核心认识、适用条件、解题方法或易错点标注。`;
                    section.appendChild(create('p', 'teaching-search-annotation-note', message));
                    card.appendChild(section);
                    return;
                }

                const section = create('section', 'teaching-search-section');
                section.appendChild(create('h4', '', '教学目标标注'));
                const ordered = facets.slice().sort((left, right) => {
                    const leftPosition = Number.isInteger(left.position) ? left.position : 0;
                    const rightPosition = Number.isInteger(right.position) ? right.position : 0;
                    if (leftPosition !== rightPosition) return leftPosition - rightPosition;
                    const leftId = Number.isInteger(left.id) ? left.id : 0;
                    const rightId = Number.isInteger(right.id) ? right.id : 0;
                    return leftId - rightId;
                });
                const groups = new Map();
                ordered.forEach(facet => {
                    if (!facet || typeof facet !== 'object') return;
                    const type = FACET_ORDER.includes(facet.facet_type) ? facet.facet_type : 'other';
                    if (!groups.has(type)) groups.set(type, []);
                    groups.get(type).push(facet);
                });
                FACET_ORDER.concat(['other']).forEach(type => {
                    const groupFacets = groups.get(type);
                    if (!groupFacets || !groupFacets.length) return;
                    const group = create('div', 'teaching-search-facet-group');
                    group.appendChild(create('h5', '', FACET_LABELS[type] || '其他标注'));
                    groupFacets.forEach(facet => group.appendChild(appendFacet(facet)));
                    section.appendChild(group);
                });
                if (ordered.some(facet => facet && typeof facet.confidence === 'number'
                    && Number.isFinite(facet.confidence))) {
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '标注参考值只用于辅助阅读，不代表准确率，也不作为审核阈值。'));
                }
                card.appendChild(section);
            }

            function appendTeachingEvidence(card, item, index) {
                const evidence = item && item.teaching_evidence
                    && typeof item.teaching_evidence === 'object'
                    ? item.teaching_evidence
                    : null;
                if (!evidence) {
                    appendKnowledgePoints(card, item);
                    const section = create('section', 'teaching-search-section');
                    section.appendChild(create('h4', '', '教学目标标注'));
                    section.appendChild(create('p', 'teaching-search-annotation-note',
                        '本题暂无可展示的教学目标标注与依据。'));
                    card.appendChild(section);
                    return;
                }
                appendAnnotationState(card, evidence, index);
                appendTeachingKnowledgePoints(
                    card, evidence.knowledge_points, evidence.annotation_state, index
                );
                appendFacets(card, evidence, index);
            }

            function renderCard(item, index) {
                const card = create('article', 'teaching-search-card');
                const heading = create('div', 'teaching-search-card-heading');
                const title = create('h3', '', textExcerpt(item.content_preview || item.content, 160)
                    || '题干为空');
                heading.appendChild(title);
                card.appendChild(heading);
                appendMetadata(card, item);

                const excerpt = create('p', 'teaching-search-excerpt',
                    textExcerpt(item.content_preview || item.content, 360));
                if (excerpt.textContent) card.appendChild(excerpt);

                const review = textExcerpt(item.review, 240);
                if (review) {
                    const reviewBlock = create('section', 'teaching-search-section');
                    reviewBlock.appendChild(create('h4', '', '教师评析'));
                    reviewBlock.appendChild(create('p', 'teaching-search-review', review));
                    card.appendChild(reviewBlock);
                }

                appendMatchReasons(card, item);
                appendTeachingMatchReasons(card, item);
                appendTeachingEvidence(card, item, index);

                const actions = create('div', 'teaching-search-actions');
                const openButton = create('button', 'teaching-search-open-question', '打开题目');
                openButton.type = 'button';
                openButton.addEventListener('click', () => {
                    if (typeof window.selectQuestionById !== 'function') {
                        setStatus('题库编辑器尚未就绪，暂时无法打开题目。', 'error');
                        return;
                    }
                    closePanel();
                    window.selectQuestionById(item.id);
                });
                const cartButton = create('button', 'teaching-search-cart-question', '加入题篮');
                cartButton.type = 'button';
                cartButton.addEventListener('click', () => {
                    if (typeof window.addToCart !== 'function') {
                        setStatus(
                            '题篮暂不可用，当前页面无法加入题目；题目仍可单独打开查看。',
                            'error'
                        );
                        return;
                    }
                    try {
                        window.addToCart(item.id, null);
                        setStatus('已提交加入题篮，可按题库默认分值在题篮中确认。', 'success');
                    } catch (error) {
                        setStatus('加入题篮失败，请确认题篮已就绪后重试。', 'error');
                    }
                });
                actions.appendChild(openButton);
                actions.appendChild(cartButton);
                card.appendChild(actions);
                return card;
            }

            function teachingIndexBanner(index) {
                if (!index || typeof index !== 'object') return null;
                const status = typeof index.status === 'string' ? index.status : '';
                if (!status) return null;
                const banner = create('section', 'teaching-search-index');
                const heading = create('div', 'teaching-search-index-heading');
                if (status === 'empty_catalog') {
                    heading.appendChild(statusBadge('教学目标目录为空', 'is-warning'));
                    banner.appendChild(heading);
                    banner.appendChild(create('p', '',
                        '当前课程尚未建立教学目标知识点目录。可关闭本面板后改用题库主检索，按题干或教材分类查找。'));
                } else if (status === 'unavailable') {
                    heading.appendChild(statusBadge('教学目标索引暂不可用', 'is-warning'));
                    banner.appendChild(heading);
                    banner.appendChild(create('p', '',
                        '当前服务无法读取教学目标索引。请检查本地题库服务后重试。'));
                } else if (status === 'ready') {
                    const total = Number.isInteger(index.catalog_total) ? index.catalog_total : 0;
                    heading.appendChild(statusBadge('教学目标索引已就绪', 'is-success'));
                    banner.appendChild(heading);
                    banner.appendChild(create('p', '',
                        total > 0
                            ? `当前课程目录共 ${total} 个知识点。命中词只表示索引匹配，不是解题证据。`
                            : '当前课程目录暂无可检索知识点。'));
                } else {
                    heading.appendChild(statusBadge(`教学目标索引状态：${status}`, 'is-muted'));
                    banner.appendChild(heading);
                }
                const limitations = [];
                if (index.annotation_states_available === false) {
                    limitations.push('审核索引暂不可读');
                }
                if (index.facets_available === false) {
                    limitations.push('题级标注暂不可读');
                }
                if (limitations.length) {
                    banner.appendChild(create('p', 'teaching-search-index-note',
                        limitations.join('；') + '。'));
                }
                return banner;
            }

            function teachingPlanBanner(plan) {
                if (!plan || typeof plan !== 'object') return null;
                const section = create('section', 'teaching-search-index teaching-search-plan');
                const heading = create('div', 'teaching-search-index-heading');
                if (plan.status === 'no_recognized_terms') {
                    heading.appendChild(statusBadge('未识别出可检索教学目标', 'is-warning'));
                    section.appendChild(heading);
                    section.appendChild(create('p', '',
                        '没有从输入中找到已保存的知识点名称、标注词或字面片段。'
                        + '可换用教材中的明确术语；这不表示题库没有相关题，也不会调用模型猜测目标。'));
                } else {
                    heading.appendChild(statusBadge(
                        `已识别 ${plan.terms.length} 个检索词`, 'is-success'
                    ));
                    section.appendChild(heading);
                    section.appendChild(create(
                        'p', '',
                        plan.combination === 'matched_topics_any'
                            ? `检索专题：${plan.terms.join('、')}；按专题规范名、教师别名、知识点和教学标注匹配。`
                            : `检索词：${plan.terms.join('、')}；按全部词同时匹配。`
                    ));
                }
                if (plan.excluded_terms.length) {
                    section.appendChild(create('p', 'teaching-search-index-note',
                        `排除词：${plan.excluded_terms.join('、')}。排除词不会被当作同义词。`));
                }
                const notes = ['仅使用已保存专题目录、知识点与教学标注，不调用模型'];
                if (plan.truncated) notes.push('检索词或排除词较多，已按上限截断');
                section.appendChild(create('p', 'teaching-search-index-note', notes.join('；') + '。'));
                return section;
            }

            function renderPayload(payload) {
                if (!elements) return;
                const items = Array.isArray(payload.items) ? payload.items : [];
                const plan = payload.teaching_query_plan;
                const page = Number.isInteger(payload.page) && payload.page > 0 ? payload.page : 1;
                const totalPages = Number.isInteger(payload.total_pages) && payload.total_pages > 0
                    ? payload.total_pages
                    : 1;
                const total = Number.isInteger(payload.total) && payload.total >= 0 ? payload.total : items.length;
                const index = payload.teaching_index && typeof payload.teaching_index === 'object'
                    ? payload.teaching_index
                    : null;

                clearNode(elements.results);
                const banner = teachingIndexBanner(index);
                if (banner) elements.results.appendChild(banner);
                const planBanner = teachingPlanBanner(plan);
                if (planBanner) elements.results.appendChild(planBanner);
                if (!items.length) {
                    const indexStatus = index && index.status;
                    if (indexStatus === 'empty_catalog') {
                        elements.results.appendChild(stateBlock(
                            '当前课程尚未建立教学目标目录',
                            '这不是“题库没有相关题”。可关闭本面板后改用题库主检索，按题干或教材分类查找。'
                        ));
                    } else if (indexStatus === 'unavailable') {
                        elements.results.appendChild(stateBlock(
                            '教学目标索引暂不可用',
                            '请检查本地题库服务后重试；当前结果不能说明题库没有相关题。'
                        ));
                    } else if (plan && plan.status === 'no_recognized_terms') {
                        elements.results.appendChild(stateBlock(
                            '没有识别出可检索的教学目标',
                            '可换用教材中的明确术语；未识别不等于题库没有相关题。'
                        ));
                    } else {
                        elements.results.appendChild(stateBlock(
                            '当前课程没有匹配候选',
                            '可更换教学目标关键词。未标注的题目不会仅凭题干词面自动认定为相关题。'
                        ));
                    }
                    hidePager();
                    setStatus(`共 ${total} 题。`, 'empty');
                    return;
                }

                items.forEach(item => elements.results.appendChild(renderCard(item, index)));
                setPager(page, totalPages);
                elements.prev.disabled = page <= 1 || state.loading;
                elements.next.disabled = !payload.next_page || page >= totalPages || state.loading;
                setStatus(`共 ${total} 题，第 ${page} / ${totalPages} 页。`, 'success');
                elements.results.setAttribute('tabindex', '-1');
                if (typeof elements.results.focus === 'function') {
                    elements.results.focus({ preventScroll: true });
                }
                if (typeof elements.results.scrollTop === 'number') elements.results.scrollTop = 0;
            }

            async function responseDetail(response) {
                try {
                    const payload = await response.json();
                    if (payload && typeof payload.detail === 'string') return payload.detail;
                } catch (error) {
                    return '';
                }
                return '';
            }

            async function search(page, submitted) {
                if (!elements) return;
                const query = submitted === undefined
                    ? String(elements.query.value || '').trim()
                    : String(submitted.query || '').trim();
                const difficulty = submitted === undefined
                    ? String(elements.difficulty && elements.difficulty.value || '')
                    : String(submitted.difficulty || '');
                if (!query || query.includes('\u0000') || query.length > MAX_QUERY_LENGTH) {
                    abortCurrent();
                    state.controller = null;
                    setBusy(false);
                    state.query = '';
                    state.difficulty = '';
                    clearNode(elements.results);
                    hidePager();
                    if (!query) {
                        elements.results.appendChild(stateBlock(
                            '请先输入教学目标',
                            '检索不会根据空白输入自动展开，也不会调用模型猜测目标。'
                        ));
                        setStatus('请输入不少于一个有效字符的教学目标。', 'error');
                    } else if (query.includes('\u0000')) {
                        elements.results.appendChild(stateBlock(
                            '当前输入无法检索',
                            '教学目标不能包含空字符。旧候选已清除。'
                        ));
                        setStatus('教学目标不能包含空字符。', 'error');
                    } else {
                        elements.results.appendChild(stateBlock(
                            '当前输入过长',
                            `教学目标不能超过 ${MAX_QUERY_LENGTH} 个字符。旧候选已清除。`
                        ));
                        setStatus(`教学目标不能超过 ${MAX_QUERY_LENGTH} 个字符。`, 'error');
                    }
                    elements.query.focus();
                    return;
                }

                const expectedCourse = courseId();
                state.query = query;
                state.difficulty = difficulty;
                abortCurrent();
                const sequence = ++state.sequence;
                const controller = new AbortController();
                state.controller = controller;
                setBusy(true);
                clearNode(elements.results);
                setStatus('正在检索当前课程…', 'loading');
                hidePager();

                let response;
                try {
                    response = await fetch(buildUrl(query, page, expectedCourse, difficulty), {
                        signal: controller.signal,
                        headers: { Accept: 'application/json' },
                        cache: 'no-store'
                    });
                } catch (error) {
                    if (sequence !== state.sequence) return;
                    setBusy(false);
                    state.controller = null;
                    clearNode(elements.results);
                    elements.results.appendChild(stateBlock(
                        '检索暂时不可用',
                        '请确认本地题库服务已就绪，然后重试。'
                    ));
                    setStatus(error && error.name === 'AbortError'
                        ? '检索已取消。'
                        : '无法连接题库检索接口。', 'error');
                    return;
                }

                if (sequence !== state.sequence) return;
                if (!response.ok) {
                    const detail = await responseDetail(response);
                    if (sequence !== state.sequence) return;
                    setBusy(false);
                    state.controller = null;
                    clearNode(elements.results);
                    elements.results.appendChild(stateBlock(
                        '检索失败',
                        detail || '题库服务返回了错误，请稍后重试。'
                    ));
                    setStatus(detail || `检索失败（HTTP ${response.status}）。`, 'error');
                    return;
                }

                let payload;
                try {
                    payload = await response.json();
                } catch (error) {
                    if (sequence !== state.sequence) return;
                    setBusy(false);
                    state.controller = null;
                    clearNode(elements.results);
                    elements.results.appendChild(stateBlock(
                        '返回格式不可读',
                        '检索接口没有返回有效的 JSON，请重试。'
                    ));
                    setStatus('检索结果无法解析。', 'error');
                    return;
                }

                if (sequence !== state.sequence) return;
                state.controller = null;
                setBusy(false);
                const problem = payloadProblem(payload, expectedCourse, page);
                if (problem) {
                    clearNode(elements.results);
                    elements.results.appendChild(stateBlock(
                        '检索接口版本不兼容',
                        `${problem}。当前前端需要 course_id、teaching_index 与`
                        + ' teaching_query_plan；请更新本地题库服务后重试。'
                    ));
                    hidePager();
                    setStatus('检索接口版本不兼容，未显示候选。', 'error');
                    return;
                }
                renderPayload(payload);
            }

            function focusableElements() {
                if (!elements || !elements.panel) return [];
                return Array.from(elements.panel.querySelectorAll(
                    'button:not([disabled]), textarea:not([disabled]), select:not([disabled]), '
                    + 'input:not([disabled]), [href]'
                )).filter(node => !isHiddenInPanel(node) && node.getAttribute('tabindex') !== '-1');
            }

            function isHiddenInPanel(node) {
                let current = node;
                while (current && current !== elements.panel) {
                    if (current.hidden === true) return true;
                    current = current.parentElement;
                }
                return false;
            }

            function isolateBackground() {
                const targets = [];
                const skipTags = ['SCRIPT', 'STYLE', 'LINK', 'META', 'TEMPLATE'];
                let node = elements.panel;
                while (node && node.parentElement && node !== document.body) {
                    const parent = node.parentElement;
                    Array.from(parent.children).forEach(sibling => {
                        if (sibling === node || sibling === elements.panel) return;
                        if (!sibling.tagName || skipTags.includes(sibling.tagName)) return;
                        targets.push({
                            element: sibling,
                            inert: sibling.inert === true,
                            ariaHidden: sibling.getAttribute('aria-hidden')
                        });
                        sibling.inert = true;
                        sibling.setAttribute('aria-hidden', 'true');
                    });
                    node = parent;
                }
                state.background = targets;
            }

            function restoreBackground() {
                const targets = state.background;
                state.background = [];
                targets.forEach(entry => {
                    entry.element.inert = entry.inert;
                    if (entry.ariaHidden === null) {
                        entry.element.removeAttribute('aria-hidden');
                    } else {
                        entry.element.setAttribute('aria-hidden', entry.ariaHidden);
                    }
                });
            }

            function guardCommandPaletteExports() {
                ['openCommandPalette', 'toggleCommandPalette'].forEach(name => {
                    const original = window[name];
                    if (typeof original !== 'function' || original.__teachingSearchGuarded) {
                        return;
                    }
                    const guarded = function () {
                        if (state.open) {
                            setStatus(
                                '请先关闭教学目标检索，再使用 Ctrl+K 命令面板。',
                                'info'
                            );
                            return;
                        }
                        return original.apply(this, arguments);
                    };
                    guarded.__teachingSearchGuarded = true;
                    window[name] = guarded;
                });
            }

            function openPanel() {
                init();
                if (!elements || state.open) return;
                if (typeof window.closeCommandPalette === 'function') {
                    window.closeCommandPalette(true);
                }
                guardCommandPaletteExports();
                state.lastFocus = document.activeElement || elements.trigger;
                state.open = true;
                elements.panel.hidden = false;
                elements.trigger.setAttribute('aria-expanded', 'true');
                updateCourseHint();
                if (!elements.results.firstChild) renderInitialState();
                if (typeof elements.title.focus === 'function') elements.title.focus();
                isolateBackground();
            }

            function closePanel() {
                if (!elements || !state.open) return;
                abortCurrent();
                setBusy(false);
                state.open = false;
                elements.panel.hidden = true;
                elements.trigger.setAttribute('aria-expanded', 'false');
                restoreBackground();
                const target = state.lastFocus;
                state.lastFocus = null;
                if (target && typeof target.focus === 'function') {
                    target.focus();
                } else if (typeof elements.trigger.focus === 'function') {
                    elements.trigger.focus();
                }
            }

            function onKeydown(event) {
                if (!state.open) return;
                if (event.key === 'Escape') {
                    event.preventDefault();
                    closePanel();
                    return;
                }
                if (event.key !== 'Tab') return;
                const focusables = focusableElements();
                if (!focusables.length) {
                    event.preventDefault();
                    elements.panel.focus();
                    return;
                }
                const first = focusables[0];
                const last = focusables[focusables.length - 1];
                const active = document.activeElement;
                if (!active || !elements.panel.contains(active)
                    || active === elements.panel || active === elements.title) {
                    event.preventDefault();
                    (event.shiftKey ? last : first).focus();
                    return;
                }
                if (event.shiftKey && active === first) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && active === last) {
                    event.preventDefault();
                    first.focus();
                }
            }

            function onGlobalShortcut(event) {
                if (!state.open || event.isComposing) return;
                if ((event.ctrlKey || event.metaKey) && !event.altKey
                    && String(event.key).toLowerCase() === 'k') {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                    setStatus('请先关闭教学目标检索，再使用 Ctrl+K 命令面板。', 'info');
                }
            }

            function onCourseChanged() {
                abortCurrent();
                state.controller = null;
                setBusy(false);
                if (!elements) return;
                if (elements.query) elements.query.value = '';
                if (elements.difficulty) elements.difficulty.value = '';
                state.query = '';
                state.difficulty = '';
                clearNode(elements.results);
                elements.results.appendChild(stateBlock(
                    '课程已切换',
                    '旧课程候选已清除。请按新的当前课程重新输入教学目标检索。'
                ));
                hidePager();
                updateCourseHint();
                setStatus('课程已切换，请重新检索。', 'info');
            }

            function init() {
                if (state.initialized) return;
                const ids = {
                    panel: 'teachingSearchPanel',
                    title: 'teachingSearchTitle',
                    trigger: 'teachingSearchOpen',
                    close: 'teachingSearchClose',
                    form: 'teachingSearchForm',
                    query: 'teachingSearchQuery',
                    difficulty: 'teachingSearchDifficulty',
                    submit: 'teachingSearchSubmit',
                    status: 'teachingSearchStatus',
                    results: 'teachingSearchResults',
                    pager: 'teachingSearchPager',
                    pageLabel: 'teachingSearchPageLabel',
                    prev: 'teachingSearchPrev',
                    next: 'teachingSearchNext',
                    courseHint: 'teachingSearchCourseHint'
                };
                elements = {};
                Object.keys(ids).forEach(key => {
                    elements[key] = byId(ids[key]);
                });
                if (!elements.panel || !elements.trigger || !elements.form) return;

                state.initialized = true;
                elements.form.addEventListener('submit', event => {
                    event.preventDefault();
                    search(1, {
                        query: elements.query.value,
                        difficulty: elements.difficulty && elements.difficulty.value
                    });
                });
                elements.close.addEventListener('click', closePanel);
                elements.prev.addEventListener('click', () => search(state.page - 1, {
                    query: state.query,
                    difficulty: state.difficulty
                }));
                elements.next.addEventListener('click', () => search(state.page + 1, {
                    query: state.query,
                    difficulty: state.difficulty
                }));
                document.addEventListener('keydown', onKeydown);
                document.addEventListener('mathbank:course-changed', onCourseChanged);
                updateCourseHint();
            }

            window.openTeachingSearch = openPanel;
            window.closeTeachingSearch = closePanel;
            window.TeachingSearch = Object.freeze({
                init,
                open: openPanel,
                close: closePanel,
                search,
                state
            });

            window.addEventListener('keydown', onGlobalShortcut, true);
            if (document.readyState === 'loading') {
                document.addEventListener('DOMContentLoaded', init);
            } else {
                init();
            }
        })();
