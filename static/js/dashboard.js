/**
 * dashboard.js - 教学准备工作台
 * 只读取现有题库统计与试卷记录接口，不改变原有业务数据或工作流。
 */
(function () {
    'use strict';

    const numberFormatter = new Intl.NumberFormat('zh-CN');
    const STATS_UTC_OFFSET_MS = 8 * 60 * 60 * 1000;

    function escapeText(value) {
        if (window.QSmithSafe && typeof window.QSmithSafe.escapeText === 'function') {
            return window.QSmithSafe.escapeText(value == null ? '' : String(value));
        }
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function formatCount(value) {
        const numeric = Number(value);
        return Number.isFinite(numeric) ? numberFormatter.format(numeric) : '--';
    }

    function formatDate(value) {
        if (!value) return '时间未知';
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) return '时间未知';
        return date.toLocaleString('zh-CN', {
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit'
        });
    }

    function setText(id, value) {
        const element = document.getElementById(id);
        if (element) element.textContent = value;
    }

    function monthAdditionCount(dailyAdds) {
        if (!dailyAdds || typeof dailyAdds !== 'object') return 0;
        // /api/stats groups daily_adds by UTC+8, independent of browser timezone.
        const monthKey = new Date(Date.now() + STATS_UTC_OFFSET_MS).toISOString().slice(0, 7);
        return Object.entries(dailyAdds).reduce((total, [dateKey, count]) => {
            return dateKey.startsWith(monthKey) ? total + (Number(count) || 0) : total;
        }, 0);
    }

    function renderTaskList(papers) {
        const container = document.getElementById('dashboardTaskList');
        if (!container) return;

        const recentPapers = Array.isArray(papers) ? papers.slice(0, 3) : [];
        if (recentPapers.length === 0) {
            container.innerHTML = `
                <div class="ui-state ui-state-empty">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-clipboard-list"></i></span>
                    <strong class="ui-state-title">还没有保存的试卷</strong>
                    <span class="ui-state-description">可以从右侧快速开始导入试卷、录入题目或创建试卷草稿。</span>
                    <button type="button" class="ui-state-action dashboard-state-action" onclick="selectWorkspace('import', '导入中心')">
                        <i class="fa-solid fa-plus" aria-hidden="true"></i><span>导入试卷</span>
                    </button>
                </div>`;
            return;
        }

        container.innerHTML = recentPapers.map((paper) => {
            const paperId = Number.parseInt(paper && paper.id, 10);
            const title = escapeText(paper && paper.title ? paper.title : '未命名试卷');
            const count = formatCount(paper && paper.question_count);
            const date = escapeText(formatDate(paper && paper.created_at));
            const canResume = Number.isFinite(paperId) && paperId > 0;
            return `
                <article class="dashboard-task-card">
                    <div class="dashboard-task-card-heading">
                        <div>
                            <strong>${title}</strong>
                            <span>已保存 ${count} 题 · ${date}</span>
                        </div>
                        ${canResume ? `<button type="button" class="dashboard-task-resume" onclick="resumeSavedPaper(${paperId})">继续编辑</button>` : ''}
                    </div>
                </article>`;
        }).join('');
    }

    function renderActivity(papers, stats) {
        const container = document.getElementById('dashboardActivityList');
        if (!container) return;

        const activities = [];
        const monthlyAdds = monthAdditionCount(stats && stats.daily_adds);
        if (monthlyAdds > 0) {
            activities.push({
                icon: 'fa-database',
                title: `本月新增题目 ${formatCount(monthlyAdds)} 道`,
                meta: '题库统计'
            });
        }
        (Array.isArray(papers) ? papers : []).slice(0, 3).forEach((paper) => {
            activities.push({
                icon: 'fa-file-lines',
                title: `保存试卷 · ${paper && paper.title ? paper.title : '未命名试卷'}`,
                meta: formatDate(paper && paper.created_at)
            });
        });

        if (activities.length === 0) {
            container.innerHTML = `
                <div class="ui-state ui-state-empty">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-regular fa-clock"></i></span>
                    <span class="ui-state-description">暂无最近动态，完成一次导入或保存试卷后会显示在这里。</span>
                </div>`;
            return;
        }

        container.innerHTML = activities.slice(0, 4).map((activity) => `
            <div class="dashboard-activity-item">
                <span class="dashboard-activity-icon" aria-hidden="true"><i class="fa-solid ${escapeText(activity.icon)}"></i></span>
                <div><strong>${escapeText(activity.title)}</strong><small>${escapeText(activity.meta)}</small></div>
            </div>`).join('');
    }

    function renderActions(stats) {
        const container = document.getElementById('dashboardActionList');
        if (!container) return;
        const total = Math.max(0, Number(stats && stats.total_count) || 0);
        const actions = [
            {
                count: Math.max(0, Number(stats && stats.missing_answer_count) || 0),
                icon: 'fa-file-circle-question',
                title: '补齐答案与解析',
                description: '没有答案的题目暂不适合直接组卷。',
                filter: 'missing-answer',
                tone: 'warning'
            },
            {
                count: Math.max(0, Number(stats && stats.uncategorized_count) || 0),
                icon: 'fa-layer-group',
                title: '完善教材位置',
                description: '补齐章节后，检索和组卷范围更准确。',
                filter: 'uncategorized',
                tone: 'accent'
            },
            {
                count: Math.max(0, Number(stats && stats.role_counts?.pitfall) || 0),
                icon: 'fa-flag',
                title: '复核易错题',
                description: '检查答案、解析和教师评析是否完整。',
                filter: 'easy-error',
                tone: 'danger'
            }
        ].filter(action => action.count > 0);

        if (actions.length === 0) {
            const ready = Math.min(
                total,
                Math.max(0, Number(stats && stats.ready_for_paper_count) || 0)
            );
            container.innerHTML = `
                <div class="dashboard-action-empty">
                    <span class="dashboard-action-empty-icon" aria-hidden="true"><i class="fa-solid fa-circle-check"></i></span>
                    <strong>${total ? '题库整理得很完整' : '从第一道题开始'}</strong>
                    <span>${total ? `当前课程已有 ${formatCount(ready)} 道题具备基本组卷条件。` : '导入现有试卷，或手动录入一道题。'}</span>
                    <button type="button" class="dashboard-link-action" onclick="${total ? "selectWorkspace('paper', '智能组卷')" : 'startManualQuestion()'}">
                        ${total ? '去创建试卷' : '手动录题'} <i class="fa-solid fa-arrow-right" aria-hidden="true"></i>
                    </button>
                </div>`;
            return;
        }

        container.innerHTML = actions.map(action => `
            <button type="button" class="dashboard-action-item dashboard-action-${escapeText(action.tone)}"
                    onclick="openDashboardAction('${escapeText(action.filter)}')">
                <span class="dashboard-action-icon" aria-hidden="true"><i class="fa-solid ${escapeText(action.icon)}"></i></span>
                <span class="dashboard-action-copy">
                    <strong>${escapeText(action.title)}</strong>
                    <small>${formatCount(action.count)} 道 · ${escapeText(action.description)}</small>
                </span>
                <i class="fa-solid fa-chevron-right dashboard-action-arrow" aria-hidden="true"></i>
            </button>`).join('');
    }

    function openDashboardAction(filter) {
        if (typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('bank', '题库管理');
        }
        window.requestAnimationFrame(() => {
            if (typeof window.applyDashboardQuestionFilter === 'function') {
                window.applyDashboardQuestionFilter(filter);
            }
        });
    }

    function renderDashboardError(message) {
        const safeMessage = escapeText(message || '后台数据暂时不可用');
        ['dashboardTaskList', 'dashboardActionList', 'dashboardActivityList'].forEach((id) => {
            const container = document.getElementById(id);
            if (!container) return;
            container.innerHTML = `
                <div class="ui-state ui-state-error">
                    <span class="ui-state-icon" aria-hidden="true"><i class="fa-solid fa-triangle-exclamation"></i></span>
                    <strong class="ui-state-title">工作台数据加载失败</strong>
                    <span class="ui-state-description">${safeMessage}</span>
                    <button type="button" class="ui-state-action dashboard-state-action" onclick="loadDashboardData()">
                        <i class="fa-solid fa-arrows-rotate" aria-hidden="true"></i><span>重新加载</span>
                    </button>
                </div>`;
        });
    }

    async function loadDashboardData() {
        const taskContainer = document.getElementById('dashboardTaskList');
        const activityContainer = document.getElementById('dashboardActivityList');
        if (!taskContainer || !activityContainer) return;

        taskContainer.setAttribute('aria-busy', 'true');
        activityContainer.setAttribute('aria-busy', 'true');
        window.QSmithState?.update('dashboard', {loading: true});
        try {
            const [statsResponse, papersResponse] = await Promise.all([
                fetch(window.QSmithCourse
                    ? window.QSmithCourse.withQuery('/api/stats')
                    : '/api/stats'),
                fetch(window.QSmithCourse
                    ? window.QSmithCourse.withQuery('/api/papers')
                    : '/api/papers')
            ]);
            if (!statsResponse.ok || !papersResponse.ok) {
                throw new Error('后台统计接口暂时不可用');
            }
            const stats = await statsResponse.json();
            const paperPayload = await papersResponse.json();
            if (stats.status && stats.status !== 'success') {
                throw new Error(stats.message || '题库统计读取失败');
            }
            if (paperPayload.status && paperPayload.status !== 'success') {
                throw new Error(paperPayload.message || '试卷记录读取失败');
            }

            const papers = Array.isArray(paperPayload.data) ? paperPayload.data : [];
            const monthlyAdds = monthAdditionCount(stats.daily_adds);
            setText('dashboardQuestionTotal', formatCount(stats.total_count));
            setText('dashboardQuestionTotalMeta', `当前本地题库 · ${formatCount(stats.ready_for_paper_count)} 道可直接组卷`);
            setText('dashboardReviewCount', formatCount(stats.role_counts?.pitfall));
            setText('dashboardReviewMeta', '按题目属性统计');
            setText('dashboardPaperCount', formatCount(papers.length));
            setText('dashboardPaperMeta', papers.length ? '可从试卷记录继续编辑' : '还没有保存的试卷');
            setText('dashboardMonthAdditions', formatCount(monthlyAdds));
            setText('dashboardMonthMeta', monthlyAdds ? '本月新增题目' : '本月暂无新增题目');
            renderTaskList(papers);
            renderActions(stats);
            renderActivity(papers, stats);
            window.QSmithState?.update('dashboard', {loading: false, stats, papers});
        } catch (error) {
            console.error('加载工作台数据失败:', error);
            renderDashboardError(error && error.message);
            window.QSmithState?.update('dashboard', {loading: false, error: error && error.message});
        } finally {
            taskContainer.removeAttribute('aria-busy');
            activityContainer.removeAttribute('aria-busy');
        }
    }

    // Dashboard quick actions must switch to the target workspace before opening
    // a modal or loading a saved paper.  Calling the underlying actions directly
    // while the dashboard is active leaves the target workspace hidden, which can
    // make the app appear frozen behind the toast notification.
    function startManualQuestion() {
        if (typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('bank', '题库管理');
        }
        window.requestAnimationFrame(() => {
            if (typeof window.openNewQuestionEditor === 'function') {
                window.openNewQuestionEditor();
            }
        });
    }

    async function resumeSavedPaper(paperId) {
        if (typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('paper', '智能组卷');
        }
        if (typeof window.loadSavedPaper === 'function') {
            await window.loadSavedPaper(paperId);
        }
    }

    window.loadDashboardData = loadDashboardData;
    window.startManualQuestion = startManualQuestion;
    window.resumeSavedPaper = resumeSavedPaper;
    window.openDashboardAction = openDashboardAction;
})();
