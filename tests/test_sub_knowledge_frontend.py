"""Classification controls share one path model across bank, import and paper."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_question_bank_and_paper_expose_exam_type_and_additional_path_controls():
    index = (ROOT / "static/index.html").read_text(encoding="utf-8")
    editor = (ROOT / "static/js/editor.js").read_text(encoding="utf-8")
    paper = (ROOT / "static/js/paper.js").read_text(encoding="utf-8")

    for control_id in (
        "filterExamType",
        "filterSubKnowledgePicker",
        "filterSubKnowledgeMode",
        "editExamType",
        "editSubKnowledgePicker",
    ):
        assert f'id="{control_id}"' in index
    for control_id in (
        "paperFilterExamType",
        "paperSubKnowledgePicker",
        "paperSubKnowledgeMode",
    ):
        assert f'id="{control_id}"' in paper
    assert "function examTypeLabel(value)" in editor
    assert "renderSubKnowledgeBadges(item.sub_knowledge" in editor
    assert "renderSubKnowledgeBadges(q.sub_knowledge" in paper


def test_bank_matcher_and_requests_use_primary_and_additional_paths():
    editor = (ROOT / "static/js/editor.js").read_text(encoding="utf-8")
    matcher = editor[
        editor.index("function matchesQuestionCurriculumFilters"):
        editor.index("function renderSubKnowledgeBadges")
    ]
    assert "item.category_knowledge" in matcher
    assert "sub_knowledge" in matcher
    assert "params.append('exam_type', examType)" in editor
    assert "params.append('sub_knowledge', JSON.stringify(path))" in editor
    assert "params.append('sub_knowledge_mode'" in editor


def test_two_level_course_keeps_whole_topic_paths_in_editor_and_cards():
    editor = (ROOT / "static/js/editor.js").read_text(encoding="utf-8")
    assert ".filter(item => item.compulsory && item.chapter)" in editor
    assert "[path.compulsory, path.chapter, path.knowledge].filter(Boolean).join(' / ')" in editor
    assert "result.push({compulsory, chapter, knowledge: ''})" in editor


def test_import_cards_apply_ai_additional_paths_and_save_exam_type():
    importer = (ROOT / "static/js/import.js").read_text(encoding="utf-8")
    assert "card-sub-knowledge-picker" in importer
    assert "renderParsedCardSubKnowledge(card, q, index)" in importer
    assert "data.additional_paths" in importer
    assert "formData.append('sub_knowledge'" in importer
    assert "formData.append('exam_type', examType)" in importer


def test_additional_path_pickers_use_chips_search_and_grouped_popovers():
    index = (ROOT / "static/index.html").read_text(encoding="utf-8")
    editor = (ROOT / "static/js/editor.js").read_text(encoding="utf-8")
    importer = (ROOT / "static/js/import.js").read_text(encoding="utf-8")
    css = (ROOT / "static/css/app.css").read_text(encoding="utf-8")

    assert index.count("sub-knowledge-trigger") >= 2
    assert index.count("sub-knowledge-popover") >= 2
    assert "sub-knowledge-chip-remove" in editor
    assert "sub-knowledge-chip-remove" in importer
    assert "renderParsedCardSubKnowledgeSummary" in importer
    assert "sub-knowledge-group" in editor
    assert "sub-knowledge-option-scope" in editor
    # Fractional zoom made the glass-card KaTeX look like a scaled screenshot;
    # readability is carried by explicit font sizes instead.
    assert "zoom: 1.15;" not in css
    assert "#parsedCardsContainer .parsed-card-body > .parsed-card-preview" in css
    assert "font-size: 18px;" in css
    assert "parsedQuestionSubKnowledgeCount" in importer
