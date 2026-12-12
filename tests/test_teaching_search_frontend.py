"""Execute the shipped teaching-search panel against a synthetic DOM only."""

from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def _run_node(source: str):
    node = shutil.which("node")
    assert node, "Node is required for the teaching-search frontend test"
    result = subprocess.run(
        [node, "-"],
        input=source,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=20,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_teaching_search_is_explicit_course_scoped_and_late_responses_are_ignored():
    module = (ROOT / "static/js/teaching-search.js").read_text(encoding="utf-8")
    import_module = (ROOT / "static/js/import.js").read_text(encoding="utf-8")
    assert "innerHTML" not in module
    assert "(?<=" not in module and "(?<!" not in module
    assert "window.selectQuestionById = selectQuestionById;" in import_module

    _run_node(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');

class Element {
  constructor(tag = 'div', id = '') {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this.dataset = {};
    this.hidden = false;
    this.disabled = false;
    this.inert = false;
    this.value = '';
    this.type = '';
    this.scrollTop = 0;
    this._text = '';
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this.children.length ? this.children.map(c => c.textContent).join('') : this._text; }
  set textContent(value) { this.children = []; this._text = String(value == null ? '' : value); }
  appendChild(child) { this.children.push(child); child.parentElement = this; return child; }
  removeChild(child) { this.children = this.children.filter(item => item !== child); child.parentElement = null; }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'hidden') this.hidden = true;
    if (name === 'tabindex') this.tabIndex = String(value);
  }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name === 'hidden') this.hidden = false;
    if (name === 'tabindex') delete this.tabIndex;
  }
  addEventListener(name, fn) { (this.listeners[name] || (this.listeners[name] = [])).push(fn); }
  emit(name, event = {}) {
    const payload = Object.assign({target: this, currentTarget: this, preventDefault() {}}, event);
    (this.listeners[name] || []).forEach(fn => fn(payload));
    return payload;
  }
  contains(node) {
    if (node === this) return true;
    return this.children.some(child => child.contains(node));
  }
  focus() { document.activeElement = this; }
  querySelector(selector) {
    if (!selector.startsWith('span')) return null;
    return descendants(this).find(node => node.tagName === 'SPAN') || null;
  }
  querySelectorAll() {
    return descendants(this).filter(node => ['BUTTON', 'TEXTAREA', 'SELECT', 'INPUT', 'A'].includes(node.tagName));
  }
}

function descendants(root) {
  const result = [];
  (function walk(node) {
    node.children.forEach(child => { result.push(child); walk(child); });
  })(root);
  return result;
}

const ids = [
  'teachingSearchPanel', 'teachingSearchTitle', 'teachingSearchOpen', 'teachingSearchClose',
  'teachingSearchForm', 'teachingSearchQuery', 'teachingSearchDifficulty', 'teachingSearchSubmit', 'teachingSearchStatus',
  'teachingSearchResults', 'teachingSearchPager', 'teachingSearchPageLabel',
  'teachingSearchPrev', 'teachingSearchNext', 'teachingSearchCourseHint'
];
const tagById = {
  teachingSearchQuery: 'textarea',
  teachingSearchDifficulty: 'select',
  teachingSearchOpen: 'button',
  teachingSearchClose: 'button',
  teachingSearchSubmit: 'button',
  teachingSearchPrev: 'button',
  teachingSearchNext: 'button'
};
const elements = Object.fromEntries(ids.map(id => [id, new Element(tagById[id] || 'div', id)]));
elements.teachingSearchSubmit.appendChild(new Element('span'));
elements.teachingSearchSubmit.disabled = false;
elements.teachingSearchPanel.appendChild(elements.teachingSearchClose);
elements.teachingSearchPanel.appendChild(elements.teachingSearchTitle);
elements.teachingSearchPanel.appendChild(elements.teachingSearchForm);
elements.teachingSearchForm.appendChild(elements.teachingSearchQuery);
elements.teachingSearchForm.appendChild(elements.teachingSearchDifficulty);
elements.teachingSearchForm.appendChild(elements.teachingSearchSubmit);
elements.teachingSearchPanel.appendChild(elements.teachingSearchResults);
elements.teachingSearchPanel.appendChild(elements.teachingSearchPager);
elements.teachingSearchPager.appendChild(elements.teachingSearchPrev);
elements.teachingSearchPager.appendChild(elements.teachingSearchPageLabel);
elements.teachingSearchPager.appendChild(elements.teachingSearchNext);
elements.teachingSearchPanel.hidden = true;
elements.teachingSearchPager.hidden = true;

const body = new Element('body');
const backgroundSibling = new Element('div');
body.appendChild(backgroundSibling);
body.appendChild(elements.teachingSearchPanel);

const document = {
  readyState: 'complete',
  activeElement: null,
  body,
  listeners: {},
  getElementById(id) { return elements[id] || null; },
  createElement(tag) { return new Element(tag); },
  addEventListener(name, fn) { (this.listeners[name] || (this.listeners[name] = [])).push(fn); },
  emit(name, event = {}) { (this.listeners[name] || []).forEach(fn => fn(event)); }
};
const window = {
  QSmithCourse: {active: {courseId: 'cn_hs_physics', courseName: '高中物理'}},
  selectQuestionById(id) { window.openedQuestion = id; },
  listeners: {},
  addEventListener(name, fn) { (this.listeners[name] || (this.listeners[name] = [])).push(fn); },
  emit(name, event = {}) { (this.listeners[name] || []).forEach(fn => fn(event)); }
};

let requests = [];
let responder = () => Promise.resolve(response({items: []}));
function response(body, ok = true) {
  return {ok, status: ok ? 200 : 500, json: async () => body};
}
function teachingPayload(overrides = {}) {
  return Object.assign({
    course_id: 'cn_hs_physics',
    profile: 'teaching',
    teaching_index: {
      status: 'ready', catalog_total: 38,
      annotation_states_available: true, facets_available: true
    },
    teaching_query_plan: {
      status: 'recognized',
      strategy: 'saved_vocabulary_and_literal_fragments',
      terms: ['牛顿'],
      excluded_terms: [],
      recognized_points: [],
      unrecognized_terms: [],
      truncated: false,
      combination: 'all_terms',
      semantic_inference: false
    },
    items: [],
    total: 0,
    page: 1,
    page_size: 20,
    total_pages: 1,
    next_page: null,
    truncated: false
  }, overrides);
}
function teachingPlan(overrides = {}) {
  return Object.assign({
    status: 'recognized',
    strategy: 'saved_vocabulary_and_literal_fragments',
    terms: ['牛顿'],
    excluded_terms: [],
    recognized_points: [],
    unrecognized_terms: [],
    truncated: false,
    combination: 'all_terms',
    semantic_inference: false
  }, overrides);
}
function teachingEvidence(overrides = {}) {
  return Object.assign({
    knowledge_points: [],
    facets: [],
    annotation_state: {
      state: 'unannotated', review_status: 'pending', stale: false,
      stale_reasons: ['unannotated'], generation: null
    }
  }, overrides);
}
const fetch = (url, options = {}) => {
  requests.push({url, options});
  return responder(url, options);
};
const flush = () => new Promise(resolve => setImmediate(resolve));

const source = fs.readFileSync('static/js/teaching-search.js', 'utf8');
new Function('window', 'document', 'fetch', source)(window, document, fetch);

(async () => {
  assert.equal(elements.teachingSearchPanel.hidden, true);
  window.openTeachingSearch();
  assert.equal(elements.teachingSearchPanel.hidden, false);
  assert.equal(elements.teachingSearchOpen.getAttribute('aria-expanded'), 'true');
  assert.equal(document.activeElement, elements.teachingSearchTitle);
  assert.equal(backgroundSibling.inert, true);
  assert.equal(backgroundSibling.getAttribute('aria-hidden'), 'true');
  assert.match(elements.teachingSearchCourseHint.textContent, /高中物理/);
  assert.match(elements.teachingSearchResults.textContent, /输入教学目标后检索/);
  document.activeElement = elements.teachingSearchSubmit;
  document.emit('keydown', {key: 'Tab', preventDefault() {}});
  assert.equal(document.activeElement, elements.teachingSearchClose,
    'tab wraps from the last control to the first');
  document.activeElement = elements.teachingSearchTitle;
  document.emit('keydown', {key: 'Tab', shiftKey: true, preventDefault() {}});
  assert.equal(document.activeElement, elements.teachingSearchSubmit,
    'shift-tab from the heading stays inside the dialog');
  document.activeElement = elements.teachingSearchClose;
  document.emit('keydown', {key: 'Tab', shiftKey: true, preventDefault() {}});
  assert.equal(document.activeElement, elements.teachingSearchSubmit,
    'shift-tab wraps to the last visible dialog control');

  // Empty input stays an explicit user action and never queries the bank.
  elements.teachingSearchForm.emit('submit');
  await flush();
  assert.equal(requests.length, 0);
  assert.match(elements.teachingSearchStatus.textContent, /请输入不少于一个有效字符的教学目标/);
  assert.equal(document.activeElement, elements.teachingSearchQuery);

  elements.teachingSearchQuery.value = '目标\u0000';
  elements.teachingSearchForm.emit('submit');
  await flush();
  assert.equal(requests.length, 0, 'NUL is rejected before a request');
  assert.match(elements.teachingSearchStatus.textContent, /不能包含空字符/);
  elements.teachingSearchQuery.value = '目'.repeat(501);
  elements.teachingSearchForm.emit('submit');
  await flush();
  assert.equal(requests.length, 0, 'overlong goals are rejected before a request');
  assert.match(elements.teachingSearchStatus.textContent, /不能超过 500 个字符/);

  // Clearing the input must cancel an in-flight request so its late response
  // cannot repopulate the empty state.
  let finishBlank;
  responder = () => new Promise(resolve => { finishBlank = resolve; });
  elements.teachingSearchQuery.value = '待取消旧请求';
  elements.teachingSearchForm.emit('submit');
  await flush();
  const blankSignal = requests.at(-1).options.signal;
  elements.teachingSearchQuery.value = '';
  elements.teachingSearchForm.emit('submit');
  await flush();
  assert.equal(blankSignal.aborted, true);
  assert.equal(elements.teachingSearchSubmit.disabled, false);
  assert.match(elements.teachingSearchResults.textContent, /请先输入教学目标/);
  finishBlank(response(teachingPayload({
    items: [{
      id: 906, content: 'BLANK QUERY STALE', teaching_evidence: teachingEvidence()
    }],
    total: 1
  })));
  await flush();
  await flush();
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /BLANK QUERY STALE/);
  assert.match(elements.teachingSearchResults.textContent, /请先输入教学目标/);

  const requestCountBeforeFirstSearch = requests.length;
  let finishFirst;
  responder = () => new Promise(resolve => { finishFirst = resolve; });
  elements.teachingSearchQuery.value = '  牛顿第二定律 连接体  ';
  elements.teachingSearchDifficulty.value = 'normal';
  elements.teachingSearchForm.emit('submit');
  await flush();
  assert.equal(requests.length, requestCountBeforeFirstSearch + 1);
  const firstUrl = new URL(requests.at(-1).url, 'http://localhost');
  assert.equal(firstUrl.pathname, '/api/agent/questions');
  assert.equal(firstUrl.searchParams.get('course_id'), 'cn_hs_physics');
  assert.equal(firstUrl.searchParams.get('teaching_query'), '牛顿第二定律 连接体');
  assert.equal(firstUrl.searchParams.get('difficulty'), 'normal');
  assert.equal(firstUrl.searchParams.get('profile'), 'teaching');
  assert.equal(firstUrl.searchParams.get('page_size'), '20');
  assert.equal(firstUrl.searchParams.get('page'), '1');
  assert.equal(elements.teachingSearchSubmit.disabled, true);
  assert.match(elements.teachingSearchStatus.textContent, /正在检索/);

  const firstSignal = requests.at(-1).options.signal;
  finishFirst(response(teachingPayload({
    items: [{
      id: 42, seq_num: 7, question_type: 'detailed_answer',
      content: '<img src=x onerror=alert(1)> 连接体加速度相同',
      review: '<script>alert(1)</script> 先隔离受力',
      knowledge_points: [{code: '1.2', name: '牛顿第二定律', role: 'main', status: 'confirmed'}],
      teaching_evidence: teachingEvidence({
        knowledge_points: [{
          code: '1.2', name: '牛顿第二定律', role: 'main', status: 'confirmed',
          evidence_source: 'content', evidence: '连接体加速度相同'
        }]
      }),
      match_reasons: [{field: 'content', query: '连接体'}]
    }],
    total: 21, page: 1, page_size: 20, total_pages: 2, next_page: 2, truncated: true
  })));
  await flush();
  await flush();
  assert.equal(firstSignal.aborted, false);
  assert.match(elements.teachingSearchResults.textContent, /<img src=x onerror=alert\(1\)>/);
  assert.equal(descendants(elements.teachingSearchResults).some(node => node.tagName === 'IMG'), false);
  assert.match(elements.teachingSearchResults.textContent, /牛顿第二定律/);
  assert.match(elements.teachingSearchResults.textContent, /题库词面命中/);
  assert.match(elements.teachingSearchResults.textContent, /题干：命中“连接体”/);
  assert.match(elements.teachingSearchStatus.textContent, /共 21 题，第 1 \/ 2 页/);
  assert.equal(elements.teachingSearchPager.hidden, false);
  assert.equal(elements.teachingSearchPrev.disabled, true);
  assert.equal(elements.teachingSearchNext.disabled, false);
  assert.equal(document.activeElement, elements.teachingSearchResults);

  // A later page replaces the visible candidates and keeps the same course.
  responder = () => Promise.resolve(response(teachingPayload({
    items: [{
      id: 43, seq_num: 8, question_type: 'single_choice', content: '第二页候选',
      teaching_evidence: teachingEvidence()
    }],
    total: 21, page: 2, page_size: 20, total_pages: 2, next_page: null, truncated: false
  })));
  elements.teachingSearchQuery.value = '还没有提交的新目标';
  elements.teachingSearchNext.emit('click');
  await flush();
  await flush();
  const secondUrl = new URL(requests.at(-1).url, 'http://localhost');
  assert.equal(secondUrl.searchParams.get('page'), '2');
  assert.equal(secondUrl.searchParams.get('course_id'), 'cn_hs_physics');
  assert.equal(secondUrl.searchParams.get('teaching_query'), '牛顿第二定律 连接体',
    'paging reuses the submitted query, not unsubmitted edits');
  assert.equal(secondUrl.searchParams.get('difficulty'), 'normal',
    'paging reuses the submitted difficulty filter');
  assert.match(elements.teachingSearchResults.textContent, /第二页候选/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /连接体加速度相同/);
  assert.equal(elements.teachingSearchPrev.disabled, false);
  assert.equal(elements.teachingSearchNext.disabled, true);

  // The agreed teaching contract is rendered as evidence, never as a lexical
  // hit or an unsupported quotation.
  responder = () => Promise.resolve(response(teachingPayload({
    course_id: 'cn_hs_physics',
    teaching_index: {
      status: 'ready', catalog_total: 38,
      annotation_states_available: true, facets_available: true
    },
    teaching_query_plan: {
      status: 'recognized',
      strategy: 'saved_vocabulary_and_literal_fragments',
      terms: ['牛顿', '连接体'],
      excluded_terms: ['动量'],
      recognized_points: [{code: 'p1', name: '牛顿定律', matched_terms: ['牛顿']}],
      unrecognized_terms: [],
      truncated: false,
      combination: 'all_terms',
      semantic_inference: false
    },
    items: [{
      id: 101,
      content: '质量为m的物体沿光滑斜面下滑',
      match_reasons: [],
      teaching_match_reasons: [
        {field: 'knowledge_points.name', query: '牛顿', code: 'p1'}
      ],
      teaching_evidence: {
        knowledge_points: [{
          code: 'p1', name: '牛顿定律', role: 'main', status: 'confirmed',
          scope: '(1)', evidence_source: 'content', evidence: '求物体的加速度',
          reason: '直接求解目标'
        }],
        facets: [
          {id: 1, facet_type: 'core', content: '合力决定加速度',
            evidence_source: 'content', evidence_quote: '质量不变', status: 'confirmed',
            confidence: 0.9, position: 0, origin: 'reviewed_annotation'},
          {id: 2, facet_type: 'condition', content: '接触面光滑',
            evidence_source: 'content', evidence_quote: '光滑斜面', status: 'confirmed',
            confidence: 0.88, position: 1},
          {id: 3, facet_type: 'method', content: '沿斜面分解重力',
            evidence_source: 'inferred', evidence_quote: '', status: 'suggested',
            confidence: null, position: 2},
          {id: 4, facet_type: 'pitfall', content: '不要遗漏支持力',
            evidence_source: 'content', evidence_quote: '受重力作用', status: 'suggested',
            confidence: 0.66, position: 3}
        ],
        annotation_state: {
          state: 'reviewed', review_status: 'approved', stale: false,
          stale_reasons: [], generation: 1
        }
      }
    }],
    total: 1, page: 1, page_size: 20, total_pages: 1, next_page: null, truncated: false
  })));
  elements.teachingSearchQuery.value = '牛顿定律';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const evidenceText = elements.teachingSearchResults.textContent;
  assert.match(evidenceText, /教学目标索引已就绪/);
  assert.match(evidenceText, /目录共 38 个知识点/);
  assert.match(evidenceText, /已识别 2 个检索词/);
  assert.match(evidenceText, /检索词：牛顿、连接体/);
  assert.match(evidenceText, /按全部词同时匹配/);
  assert.match(evidenceText, /排除词：动量/);
  assert.match(evidenceText, /不调用模型/);
  assert.match(evidenceText, /教学目标索引命中（不是解题证据）/);
  assert.match(evidenceText, /知识点名称命中“牛顿”（p1）/);
  assert.match(evidenceText, /已审核/);
  assert.match(evidenceText, /审核：已通过/);
  assert.match(evidenceText, /关联理由：直接求解目标/);
  assert.match(evidenceText, /原文依据/);
  assert.match(evidenceText, /题干：“求物体的加速度”/);
  assert.match(evidenceText, /核心认识/);
  assert.match(evidenceText, /适用条件/);
  assert.match(evidenceText, /解题方法/);
  assert.match(evidenceText, /易错点/);
  assert.match(evidenceText, /标注参考值 0.90/);
  assert.match(evidenceText, /不代表准确率，也不作为审核阈值/);
  assert.doesNotMatch(evidenceText, /标注置信度|90%/);
  assert.doesNotMatch(evidenceText, /标注参考值 0.70/);
  assert.doesNotMatch(evidenceText, /NaN/);
  assert.match(evidenceText, /推断依据，未提供原文引文/);
  assert.doesNotMatch(evidenceText, /reviewed_annotation/,
    'origin remains an evidence-profile field');

  // An empty catalog is not an ordinary zero-hit search.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_index: {
      status: 'empty_catalog', catalog_total: 0,
      annotation_states_available: true, facets_available: true
    },
    teaching_query_plan: teachingPlan({
      status: 'no_recognized_terms', terms: [], excluded_terms: ['空目录']
    }),
    items: [],
    total: 0
  })));
  elements.teachingSearchQuery.value = '空目录';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const emptyCatalogText = elements.teachingSearchResults.textContent;
  assert.match(emptyCatalogText, /教学目标目录为空/);
  assert.match(emptyCatalogText, /当前课程尚未建立教学目标知识点目录/);
  assert.match(emptyCatalogText, /未识别出可检索教学目标/);
  assert.match(emptyCatalogText, /排除词：空目录/);
  assert.doesNotMatch(emptyCatalogText, /检索接口版本不兼容/);

  // A question without an annotation record gets separate, honest copy.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_query_plan: teachingPlan({terms: ['未标注']}),
    items: [{
      id: 102, content: '未标注候选', teaching_match_reasons: [],
      teaching_evidence: {
        knowledge_points: [], facets: [],
        annotation_state: {
          state: 'unannotated', review_status: 'pending', stale: false,
          stale_reasons: ['unannotated'], generation: null
        }
      }
    }],
    total: 1
  })));
  elements.teachingSearchQuery.value = '未标注';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const unannotatedText = elements.teachingSearchResults.textContent;
  assert.match(unannotatedText, /未标注/);
  assert.match(unannotatedText, /没有已保存的审核记录/);
  assert.match(unannotatedText, /这不表示题目有误/);
  assert.match(unannotatedText,
    /本题没有已保存的审核记录，暂无已保存的知识点关联与原文依据/);
  assert.match(unannotatedText,
    /本题没有已保存的审核记录，暂无已保存的核心认识、适用条件、解题方法或易错点标注/);

  // A stale annotation keeps the old evidence visible but clearly flags it.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_index: {
      status: 'ready', catalog_total: 38,
      annotation_states_available: true, facets_available: true
    },
    teaching_query_plan: teachingPlan({terms: ['过期标注']}),
    items: [{
      id: 103, content: '题目已经修改', teaching_match_reasons: [],
      teaching_evidence: {
        knowledge_points: [], facets: [],
        annotation_state: {
          state: 'stale', review_status: 'approved', stale: true,
          stale_reasons: ['source_changed', 'annotation_changed'], generation: 2
        }
      }
    }],
    total: 1
  })));
  elements.teachingSearchQuery.value = '过期标注';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const staleText = elements.teachingSearchResults.textContent;
  assert.match(staleText, /已过期/);
  assert.match(staleText, /题目原文或图片已变化/);
  assert.match(staleText, /已保存的关系或标注被手动修改/);

  // A reviewed question with no saved annotations is not the same as a
  // question that has never been annotated.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_index: {
      status: 'ready', catalog_total: 38,
      annotation_states_available: true, facets_available: true
    },
    teaching_query_plan: teachingPlan({terms: ['空标注区别']}),
    items: [
      {
        id: 105, content: '缺图题目', teaching_match_reasons: [],
        teaching_evidence: {
          knowledge_points: [], facets: [],
          annotation_state: {
            state: 'needs_evidence', review_status: 'pending', stale: false,
            stale_reasons: ['source_unavailable'], generation: 3
          }
        }
      },
      {
        id: 106, content: '已审核但空标注', teaching_match_reasons: [],
        teaching_evidence: {
          knowledge_points: [], facets: [],
          annotation_state: {
            state: 'reviewed', review_status: 'approved', stale: false,
            stale_reasons: [], generation: 4
          }
        }
      }
    ],
    total: 2
  })));
  elements.teachingSearchQuery.value = '空标注区别';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const emptyStateText = elements.teachingSearchResults.textContent;
  assert.match(emptyStateText, /缺少证据/);
  assert.match(emptyStateText, /本题缺少可核验的图片或原文证据，暂不能通过审核/);
  assert.match(emptyStateText, /无法核验图片/);
  assert.match(emptyStateText,
    /本题缺少可核验的图片或原文证据，暂不能通过审核，暂无已保存的知识点关联与原文依据/);
  assert.match(emptyStateText, /本题已通过审核，暂无已保存的知识点关联与原文依据/);
  assert.match(emptyStateText, /本题已通过审核，暂无已保存的核心认识/);
  assert.doesNotMatch(emptyStateText, /本题没有已保存的审核记录/,
    'needs_evidence and reviewed records must not be described as unannotated');

  // An unreadable teaching index must not look like a clean "no match" result.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_index: {
      status: 'unavailable', catalog_total: 0,
      annotation_states_available: false, facets_available: false
    },
    teaching_query_plan: teachingPlan({terms: ['索引不可用']}),
    items: [{
      id: 104, content: '索引不可用候选', teaching_match_reasons: [],
      teaching_evidence: {
        knowledge_points: [], facets: [],
        annotation_state: {
          state: 'unannotated', review_status: 'pending', stale: false,
          stale_reasons: ['unannotated'], generation: null
        }
      }
    }],
    total: 1
  })));
  elements.teachingSearchQuery.value = '索引不可用';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const unavailableText = elements.teachingSearchResults.textContent;
  assert.match(unavailableText, /教学目标索引暂不可用/);
  assert.match(unavailableText, /审核索引暂不可读/);
  assert.match(unavailableText, /当前服务无法读取本题的审核索引/);
  assert.match(unavailableText, /暂不能确认知识点关联记录是否完整/);
  assert.match(unavailableText, /当前服务暂不可读取本题的教学目标标注/);

  // A legacy endpoint that ignores the teaching parameters must not leak the
  // whole bank into this panel.
  responder = () => Promise.resolve(response({
    items: [{id: 900, content: 'LEGACY WHOLE BANK LEAK'}],
    total: 1, page: 1, page_size: 20, total_pages: 1, next_page: null
  }));
  elements.teachingSearchQuery.value = '旧接口';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.match(elements.teachingSearchStatus.textContent, /未显示候选/);
  assert.match(elements.teachingSearchResults.textContent, /检索接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /LEGACY WHOLE BANK LEAK/);

  // A full-looking response for another course is still unsafe to render.
  responder = () => Promise.resolve(response(teachingPayload({
    course_id: 'cn_hs_math',
    items: [{id: 901, content: 'WRONG COURSE CANDIDATE'}],
    total: 1
  })));
  elements.teachingSearchQuery.value = '错误课程';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /WRONG COURSE CANDIDATE/);
  assert.equal(elements.teachingSearchPager.hidden, true);

  // Query plans that claim semantic inference are outside the agreed contract.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_query_plan: teachingPlan({semantic_inference: true}),
    items: [{id: 902, content: 'SEMANTIC CANDIDATE'}],
    total: 1
  })));
  elements.teachingSearchQuery.value = '语义推断';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /SEMANTIC CANDIDATE/);

  // Paging must match the submitted page, not just look structurally valid.
  responder = () => Promise.resolve(response(teachingPayload({
    page: 2,
    items: [{id: 903, content: 'WRONG PAGE CANDIDATE'}],
    total: 21, total_pages: 2, next_page: null
  })));
  elements.teachingSearchQuery.value = '错误分页';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /WRONG PAGE CANDIDATE/);

  // A candidate without the promised evidence wrapper would be a partial,
  // misleading render, so the whole response is rejected.
  responder = () => Promise.resolve(response(teachingPayload({
    items: [{id: 904, content: 'NO EVIDENCE CANDIDATE'}],
    total: 1
  })));
  elements.teachingSearchQuery.value = '缺少依据';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /NO EVIDENCE CANDIDATE/);

  // Item-level course ownership must agree with the response envelope.
  responder = () => Promise.resolve(response(teachingPayload({
    items: [{
      id: 905, course_id: 'cn_hs_math', content: 'ITEM WRONG COURSE',
      teaching_evidence: teachingEvidence()
    }],
    total: 1
  })));
  elements.teachingSearchQuery.value = '单项错课程';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.match(elements.teachingSearchStatus.textContent, /接口版本不兼容/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /ITEM WRONG COURSE/);

  // The no-recognition state is a valid empty result with an honest plan.
  responder = () => Promise.resolve(response(teachingPayload({
    teaching_query_plan: teachingPlan({
      status: 'no_recognized_terms', terms: [], excluded_terms: ['模型']
    }),
    items: [],
    total: 0
  })));
  elements.teachingSearchQuery.value = '请自动理解';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  const noTermsText = elements.teachingSearchResults.textContent;
  assert.match(noTermsText, /未识别出可检索教学目标/);
  assert.match(noTermsText, /排除词：模型/);
  assert.match(noTermsText, /不调用模型/);
  assert.match(noTermsText, /没有识别出可检索的教学目标/);
  assert.doesNotMatch(noTermsText, /检索接口版本不兼容/);

  // Switching courses aborts the request and clears candidates even if the
  // abandoned response resolves later.
  let finishStale;
  responder = () => new Promise(resolve => { finishStale = resolve; });
  elements.teachingSearchQuery.value = '旧课程目标';
  elements.teachingSearchForm.emit('submit');
  await flush();
  const staleSignal = requests.at(-1).options.signal;
  window.QSmithCourse.active = {courseId: 'cn_hs_math', courseName: '高中数学'};
  document.emit('mathbank:course-changed', {detail: {courseId: 'cn_hs_math'}});
  assert.equal(staleSignal.aborted, true);
  assert.equal(elements.teachingSearchQuery.value, '');
  assert.match(elements.teachingSearchResults.textContent, /课程已切换/);
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /旧课程目标/);
  assert.equal(elements.teachingSearchPager.hidden, true);
  finishStale(response({
    items: [{id: 99, content: 'STALE ANSWER'}],
    total: 1, page: 1, page_size: 20, total_pages: 1, next_page: null
  }));
  await flush();
  await flush();
  assert.doesNotMatch(elements.teachingSearchResults.textContent, /STALE ANSWER/);

  // Opening a candidate uses the existing unsaved-edit guard. Adding to the
  // cart requires a separate explicit click.
  responder = () => Promise.resolve(response(teachingPayload({
    course_id: 'cn_hs_math',
    teaching_query_plan: teachingPlan({terms: ['打开候选']}),
    items: [{
      id: 77, seq_num: 12, question_type: 'single_choice', content: '打开我',
      teaching_evidence: teachingEvidence()
    }],
    total: 1
  })));
  const beforeOpenRequests = requests.length;
  elements.teachingSearchQuery.value = '打开候选';
  elements.teachingSearchForm.emit('submit');
  await flush();
  await flush();
  assert.equal(requests.length, beforeOpenRequests + 1, 'opening must not fetch details separately');
  const openButton = descendants(elements.teachingSearchResults)
    .find(node => node.tagName === 'BUTTON' && node.textContent === '打开题目');
  assert(openButton, 'each candidate needs an explicit open action');
  const cartButton = descendants(elements.teachingSearchResults)
    .find(node => node.tagName === 'BUTTON' && node.textContent === '加入题篮');
  assert(cartButton, 'each candidate needs an explicit cart action');
  const cartCalls = [];
  window.addToCart = (id, score) => cartCalls.push([id, score]);
  assert.equal(cartCalls.length, 0, 'searching must not add a candidate to the cart');
  cartButton.emit('click');
  assert.deepEqual(cartCalls, [[77, null]]);
  assert.equal(requests.length, beforeOpenRequests + 1,
    'adding to the cart must not fetch question details');
  assert.equal(elements.teachingSearchPanel.hidden, false,
    'adding to the cart keeps the dialog open for further review');
  assert(descendants(elements.teachingSearchResults)
    .some(node => node.tagName === 'BUTTON' && node.textContent === '打开题目'),
  'the open action remains available after adding to the cart');
  assert.match(elements.teachingSearchStatus.textContent, /已提交加入题篮/);
  window.openedQuestion = null;
  openButton.emit('click');
  assert.equal(window.openedQuestion, 77);
  assert.equal(elements.teachingSearchPanel.hidden, true);
  assert.equal(document.activeElement, elements.teachingSearchOpen);
  assert.equal(backgroundSibling.inert, false);
  assert.equal(backgroundSibling.getAttribute('aria-hidden'), null);

  // Escape closes the dialog and restores the trigger focus.
  window.openTeachingSearch();
  assert.equal(elements.teachingSearchPanel.hidden, false);
  const openAgain = descendants(elements.teachingSearchResults)
    .find(node => node.tagName === 'BUTTON' && node.textContent === '打开题目');
  assert(openAgain, 'the retained candidates still expose an open action');
  const cartAgain = descendants(elements.teachingSearchResults)
    .find(node => node.tagName === 'BUTTON' && node.textContent === '加入题篮');
  assert(cartAgain, 'the retained candidates still expose a cart action');
  const savedAddToCart = window.addToCart;
  window.addToCart = () => { throw new Error('cart unavailable'); };
  cartAgain.emit('click');
  assert.equal(elements.teachingSearchPanel.hidden, false);
  assert.match(elements.teachingSearchStatus.textContent, /加入题篮失败/);
  window.addToCart = undefined;
  cartAgain.emit('click');
  assert.equal(elements.teachingSearchPanel.hidden, false);
  assert.match(elements.teachingSearchStatus.textContent, /题篮暂不可用/);
  window.addToCart = savedAddToCart;
  let fallbackCalled = false;
  const savedSelectQuestionById = window.selectQuestionById;
  window.selectQuestionById = undefined;
  window.selectQuestion = () => { fallbackCalled = true; };
  window.openedQuestion = null;
  openAgain.emit('click');
  assert.equal(elements.teachingSearchPanel.hidden, false,
    'a missing editor keeps the panel open for the error message');
  assert.match(elements.teachingSearchStatus.textContent, /题库编辑器尚未就绪/);
  assert.equal(window.openedQuestion, null);
  assert.equal(fallbackCalled, false, 'the unguarded selectQuestion fallback must not run');
  window.selectQuestionById = savedSelectQuestionById;
  delete window.selectQuestion;
  const escape = document.emit('keydown', {key: 'Escape', preventDefault() {}});
  assert.equal(elements.teachingSearchPanel.hidden, true);
  assert.equal(document.activeElement, elements.teachingSearchOpen);
})().catch(error => {
  process.stderr.write(String(error.stack));
  process.exitCode = 1;
});
""")


def test_teaching_search_and_command_palette_share_ctrl_k_without_inert_overlap():
    _run_node(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');

class Element {
  constructor(tag = 'div', id = '') {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = [];
    this.className = '';
    this.dataset = {};
    this.hidden = false;
    this.disabled = false;
    this.inert = false;
    this.value = '';
    this.type = '';
    this.isConnected = true;
    this._text = '';
    this._html = '';
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this.children.length ? this.children.map(c => c.textContent).join('') : this._text; }
  set textContent(value) { this.children = []; this._text = String(value == null ? '' : value); }
  get innerHTML() { return this._html; }
  set innerHTML(value) { this._html = String(value); this.children = []; }
  get classList() {
    const self = this;
    return {
      contains(name) { return String(self.className).split(/\s+/).includes(name); },
      toggle(name, force) {
        const words = new Set(String(self.className).split(/\s+/).filter(Boolean));
        const active = force === undefined ? !words.has(name) : Boolean(force);
        if (active) words.add(name); else words.delete(name);
        self.className = Array.from(words).join(' ');
      }
    };
  }
  appendChild(child) { this.children.push(child); child.parentElement = this; return child; }
  removeChild(child) { this.children = this.children.filter(item => item !== child); child.parentElement = null; }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'hidden') this.hidden = true;
    if (name === 'tabindex') this.tabIndex = String(value);
    if (name === 'aria-hidden') this.ariaHidden = String(value);
  }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name === 'hidden') this.hidden = false;
    if (name === 'tabindex') delete this.tabIndex;
    if (name === 'aria-hidden') delete this.ariaHidden;
  }
  addEventListener(name, fn) { this.listeners.push({name, fn}); }
  contains(node) {
    if (node === this) return true;
    return this.children.some(child => child.contains(node));
  }
  focus() { document.activeElement = this; }
  scrollIntoView() {}
  querySelector(selector) {
    if (!selector.startsWith('span')) return null;
    return descendants(this).find(node => node.tagName === 'SPAN') || null;
  }
  querySelectorAll(selector) {
    if (selector.startsWith('.') || selector.startsWith('#')) return [];
    return descendants(this).filter(node => {
      if (selector.includes('button') && node.tagName === 'BUTTON' && !node.disabled) return true;
      if (selector.includes('textarea') && node.tagName === 'TEXTAREA' && !node.disabled) return true;
      if (selector.includes('input') && node.tagName === 'INPUT' && !node.disabled) return true;
      if (selector.includes('[href]') && node.getAttribute('href')) return true;
      return false;
    });
  }
}

function descendants(root) {
  const result = [];
  (function walk(node) {
    node.children.forEach(child => { result.push(child); walk(child); });
  })(root);
  return result;
}

function listen(store, name, fn, options) {
  const capture = options === true || Boolean(options && options.capture);
  (store[name] || (store[name] = [])).push({fn, capture});
}

function emitPhase(store, name, event, capture) {
  const list = store[name] || [];
  for (const entry of list) {
    if (entry.capture !== capture) continue;
    entry.fn(event);
    if (event.immediateStopped || event.propagationStopped) return;
  }
}

const ids = [
  'teachingSearchPanel', 'teachingSearchTitle', 'teachingSearchOpen', 'teachingSearchClose',
  'teachingSearchForm', 'teachingSearchQuery', 'teachingSearchDifficulty', 'teachingSearchSubmit', 'teachingSearchStatus',
  'teachingSearchResults', 'teachingSearchPager', 'teachingSearchPageLabel',
  'teachingSearchPrev', 'teachingSearchNext', 'teachingSearchCourseHint',
  'commandPaletteModal', 'commandPaletteInput', 'commandPaletteResults'
];
const tagById = {
  teachingSearchQuery: 'textarea',
  teachingSearchDifficulty: 'select',
  teachingSearchOpen: 'button',
  teachingSearchClose: 'button',
  teachingSearchSubmit: 'button',
  teachingSearchPrev: 'button',
  teachingSearchNext: 'button',
  commandPaletteInput: 'input'
};
const elements = Object.fromEntries(ids.map(id => [id, new Element(tagById[id] || 'div', id)]));
elements.teachingSearchSubmit.appendChild(new Element('span'));
elements.teachingSearchPanel.appendChild(elements.teachingSearchClose);
elements.teachingSearchPanel.appendChild(elements.teachingSearchTitle);
elements.teachingSearchPanel.appendChild(elements.teachingSearchForm);
elements.teachingSearchForm.appendChild(elements.teachingSearchQuery);
elements.teachingSearchForm.appendChild(elements.teachingSearchDifficulty);
elements.teachingSearchForm.appendChild(elements.teachingSearchSubmit);
elements.teachingSearchPanel.appendChild(elements.teachingSearchResults);
elements.teachingSearchPanel.appendChild(elements.teachingSearchPager);
elements.teachingSearchPanel.hidden = true;
elements.commandPaletteModal.hidden = true;
elements.commandPaletteModal.setAttribute('aria-hidden', 'true');

const body = new Element('body');
const backgroundSibling = new Element('div');
const bankWorkspace = new Element('div');
body.appendChild(backgroundSibling);
body.appendChild(bankWorkspace);
bankWorkspace.appendChild(elements.teachingSearchOpen);
bankWorkspace.appendChild(elements.teachingSearchPanel);
body.appendChild(elements.commandPaletteModal);

const document = {
  readyState: 'complete',
  activeElement: null,
  body,
  listeners: {},
  getElementById(id) { return elements[id] || null; },
  createElement(tag) { return new Element(tag); },
  addEventListener(name, fn, options) { listen(this.listeners, name, fn, options); },
  emitPhase(name, event, capture) { emitPhase(this.listeners, name, event, capture); }
};
const window = {
  QSmithCourse: {active: {courseId: 'cn_hs_physics', courseName: '高中物理'}},
  selectQuestionById() {},
  listeners: {},
  addEventListener(name, fn, options) { listen(this.listeners, name, fn, options); },
  emitPhase(name, event, capture) { emitPhase(this.listeners, name, event, capture); }
};

function dispatchKeydown(key, options = {}) {
  const event = Object.assign({
    key,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    isComposing: false,
    defaultPrevented: false,
    propagationStopped: false,
    immediateStopped: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.propagationStopped = true; },
    stopImmediatePropagation() { this.immediateStopped = true; }
  }, options);
  window.emitPhase('keydown', event, true);
  if (!event.propagationStopped && !event.immediateStopped) {
    document.emitPhase('keydown', event, true);
  }
  if (!event.propagationStopped && !event.immediateStopped) {
    document.emitPhase('keydown', event, false);
  }
  return event;
}

const fetch = () => Promise.reject(new Error('no network request expected'));
const requestAnimationFrame = fn => { fn(); return 1; };

const teachingSource = fs.readFileSync('static/js/teaching-search.js', 'utf8');
const paletteSource = fs.readFileSync('static/js/command-palette.js', 'utf8');
new Function('window', 'document', 'fetch', teachingSource)(window, document, fetch);
new Function('window', 'document', 'fetch', 'requestAnimationFrame', paletteSource)(
  window, document, fetch, requestAnimationFrame
);

assert.equal(elements.teachingSearchPanel.hidden, true);
assert.equal(elements.commandPaletteModal.hidden, true);

document.activeElement = elements.teachingSearchOpen;
const paletteShortcut = dispatchKeydown('k', {ctrlKey: true});
assert.equal(paletteShortcut.defaultPrevented, true);
assert.equal(elements.commandPaletteModal.hidden, false,
  'Ctrl+K still opens the real command palette while the teaching panel is closed');

window.openTeachingSearch();
assert.equal(elements.teachingSearchPanel.hidden, false);
assert.equal(elements.commandPaletteModal.hidden, true,
  'opening teaching search closes an already-open command palette');

const blockedShortcut = dispatchKeydown('k', {ctrlKey: true});
assert.equal(blockedShortcut.defaultPrevented, true);
assert.equal(blockedShortcut.immediateStopped, true);
assert.equal(elements.commandPaletteModal.hidden, true,
  'the real command palette must not open behind the teaching dialog');
assert.equal(elements.commandPaletteModal.inert, true);
assert.match(elements.teachingSearchStatus.textContent, /请先关闭教学目标检索/);
assert.equal(elements.teachingSearchPanel.hidden, false);

window.openCommandPalette();
assert.equal(elements.commandPaletteModal.hidden, true,
  'direct palette calls are also refused while teaching search is open');
window.toggleCommandPalette();
assert.equal(elements.commandPaletteModal.hidden, true);

window.closeTeachingSearch();
assert.equal(elements.commandPaletteModal.inert, false,
  'closing the dialog restores the command palette background state');
const reopenedShortcut = dispatchKeydown('k', {ctrlKey: true});
assert.equal(reopenedShortcut.defaultPrevented, true);
assert.equal(elements.commandPaletteModal.hidden, false,
  'Ctrl+K works again after the teaching dialog closes');
""")
