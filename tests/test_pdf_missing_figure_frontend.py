"""Missing-figure markers open the manual crop at their exact source slot."""

from pathlib import Path

from test_document_projects_frontend import run_node


ROOT = Path(__file__).resolve().parents[1]


def test_missing_figure_marker_opens_selected_crop_slot():
    source = (ROOT / "static/js/import.js").read_text(encoding="utf-8")
    begin = source.index("const PARSED_MISSING_FIGURE_MARKER =")
    helpers = source[begin:source.index("function openPdfCropModalForQuestion(", begin)]
    script = r"""
const assert = require('node:assert/strict');
class TextNode {
  constructor(text) { this.nodeValue = text; this.parentElement = null; }
  get parentNode() { return this.parentElement; }
}
class Element {
  constructor(tag = 'div') {
    this.tagName = tag; this.children = []; this.parentElement = null; this.className = '';
    this._listeners = {}; this.attributes = {}; this.value = ''; this.style = {};
  }
  appendChild(child) {
    child.parentElement = this; this.children.push(child); return child;
  }
  replaceChild(fragment, oldNode) {
    const index = this.children.indexOf(oldNode);
    assert.ok(index >= 0);
    this.children.splice(index, 1, ...fragment.children);
    fragment.children.forEach(child => { child.parentElement = this; });
  }
  addEventListener(type, handler) { this._listeners[type] = handler; }
  setAttribute(name, value) { this.attributes[name] = value; }
  querySelector(selector) {
    return selector === '.card-content-textarea' ? cardTextarea
      : selector === '.card-answer-textarea' ? null : null;
  }
  click() { this._listeners.click({preventDefault() {}, stopPropagation() {}}); }
}
function collect(node, out = []) {
  if (node instanceof TextNode) out.push(node);
  else node.children.forEach(child => collect(child, out));
  return out;
}
const preview = new Element('div');
const first = new TextNode('前文 [插图待补: 图3] 后文');
const second = new TextNode('第二处 [插图待补: 图4]');
preview.appendChild(first); preview.appendChild(second);
const card = new Element('div'); card.__sourceQuestion = null;
const cardTextarea = new Element('textarea');
cardTextarea.value = '前文 [插图待补: 图3] 后文第二处 [插图待补: 图4]';
const question = {source_number: 18};
card.__sourceQuestion = question;
let opened = null;
const toasts = [];
let parsedQuestionsData = [question];
let parsedFigureReviewReport = {pdf_figure_review: {items: [
  {page_number: 7, slot_id: 'p7-s3', slot_label: '[插图待补: 图3]',
    question_index: 0, source_number: 18, target_field: 'content', status: 'pending'},
  {page_number: 8, slot_id: 'p8-s4', slot_label: '[插图待补: 图4]',
    question_index: 0, source_number: 18, target_field: 'content', status: 'pending'}
]}};
const document = {
  createTreeWalker(container) {
    const nodes = collect(container); let index = 0;
    return {nextNode() { return nodes[index++] || null; }};
  },
  createElement(tag) { return new Element(tag); },
  createTextNode(text) { return new TextNode(text); },
  createDocumentFragment() { return new Element('#fragment'); },
  getElementById(id) { return id === 'parsed-card-0' ? card : null; }
};
const window = {NodeFilter: {SHOW_TEXT: 4}};
const showToast = text => toasts.push(text);
function openPdfCropModalForQuestion(index, options) { opened = {index, options}; }
""" + helpers + r"""
mountParsedMissingFigureActions(preview, question, 0, 'content', cardTextarea.value);
const buttons = [];
(function walk(node) {
  if (node.tagName === 'button') buttons.push(node);
  (node.children || []).forEach(walk);
})(preview);
assert.equal(buttons.length, 2);
assert.ok(buttons[0].className.includes('parsed-missing-figure'));
buttons[1].click();
assert.equal(opened.index, 0);
assert.equal(opened.options.targetField, 'content');
assert.equal(opened.options.pageNumber, 8);
assert.equal(opened.options.slotId, 'p8-s4');
assert.equal(cardTextarea.value.slice(opened.options.selection.start, opened.options.selection.end),
  '[插图待补: 图4]');
assert.deepEqual(toasts, []);
"""
    run_node(script)
