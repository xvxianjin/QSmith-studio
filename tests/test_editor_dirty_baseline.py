"""Loading a question must not look dirty because sub-knowledge was never captured."""
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_loaded_sub_knowledge_is_part_of_the_unmodified_baseline():
    node = shutil.which("node")
    assert node, "Node.js is required for executable frontend regression"
    editor = (ROOT / "static/js/editor.js").read_text()
    sources = [
        editor[editor.index("function normalizeSubKnowledge"):editor.index("function getSubKnowledgeSelection")],
        editor[editor.index("function backupEditorState"):editor.index("// Custom Premium Confirmation Modal")],
    ]
    harness = r"""
const assert = require('node:assert/strict');
const window = {};
let originalQuestionState = null, uploadedImages = [];
const EditorState = {questionId: 7};
const TikzState = {contentAssets: [], answerAssets: []};
const FigureLayoutState = {align: 'right', size: 'auto', customAlign: false, imageLayouts: {}};
const KnowledgePointState = {
  snapshot: () => [], normalize: value => value || [],
  signature: value => JSON.stringify(value || []), acknowledge() {}
};
let currentSubKnowledge = [];
function getEditorSubKnowledge() { return currentSubKnowledge; }
function editorSubKnowledgeVersionSnapshot() { return currentSubKnowledge.length ? {v1: currentSubKnowledge} : {}; }
const values = {
  editContent: '题干', editAnswerMarkdown: '', editReview: '',
  editQType: 'single_choice', editDifficulty: 'medium', editSource: '',
  editCompulsory: '必修第一册', editChapter: '磁场', editKnowledge: '',
  editRelatedQuestion: '', editTags: ''
};
const elements = Object.fromEntries(Object.entries(values).map(([id, value]) => [id, {value}]));
const document = {getElementById: id => elements[id] || null};
"""
    checks = r"""
const path = {compulsory: '必修第一册', chapter: '磁场', knowledge: ''};
currentSubKnowledge = [path];
backupEditorState(7);
assert.equal(isEditorModified(), false, 'a freshly loaded question with sub-knowledge is not modified');

currentSubKnowledge = [path, {compulsory: '必修第一册', chapter: '电磁感应', knowledge: ''}];
assert.equal(isEditorModified(), true, 'adding sub-knowledge marks the editor dirty');
"""
    result = subprocess.run(
        [node, "-e", harness + "\n".join(sources) + checks],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
