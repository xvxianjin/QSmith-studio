"""Import review text is metadata, never part of the mathematical expression."""
import copy
import hashlib

import pytest

from qsmith.questions.formula_notices import (
    review_missing_formula_notices, separate_formula_notices,
)


def test_notice_moves_out_of_formula_and_keeps_actual_expression():
    questions = [{"content": r"求 $x^2+\text{[公式待核对]}$，见原页。", "answer_markdown": "$[公式待复核]$"}]
    separate_formula_notices(questions)
    q = questions[0]
    assert q["content"] == "求 $x^2+$，见原页。"
    assert q["answer_markdown"] == ""
    assert len(q["source_review"]["formula_notices"]) == 2
    assert q["source_review"]["formula_notice_required"] is True


def test_structure_only_note_does_not_claim_formula_is_wrong():
    questions = [{"content": "$x^2+1$[公式结构待核对]"}]
    separate_formula_notices(questions)
    assert questions[0]["content"] == "$x^2+1$"
    assert questions[0]["source_review"]["formula_notice_required"] is False
    assert "required" not in questions[0]["source_review"]


def test_notice_between_separate_formulas_never_consumes_their_delimiters():
    for left, right in (("$x$", "$y$"), ("$$x$$", "$$y$$"), (r"\(x\)", r"\(y\)"), (r"\[x\]", r"\[y\]")):
        questions = [{"content": left + "[公式待核对]" + right}]
        separate_formula_notices(questions)
        assert questions[0]["content"] == left + right


def test_confirmed_formula_does_not_reintroduce_warning():
    questions = [{"content": "$x$[公式待核对]", "source_review": {"required": False, "verified_by": "vision"}}]
    separate_formula_notices(questions)
    assert questions[0]["source_review"]["required"] is False
    assert questions[0]["source_review"]["formula_notice_required"] is False


def test_removing_notice_preserves_control_word_token_boundary():
    for notice in ("[公式待核对]", r"\text{[公式待核对]}"):
        questions = [{"content": r"$\alpha" + notice + "x$"}]
        separate_formula_notices(questions)
        assert questions[0]["content"] == r"$\alpha x$"


def test_literals_images_comments_and_math_are_preserved():
    text = r'''`[公式待核对]` ![公式待核对](/static/uploads/a.png)
https://example.org/[公式待核对]
<!-- [公式待核对] -->
\begin{tikzpicture}[公式待核对]\end{tikzpicture}
$\frac{x+1}{2}$'''
    questions = [{"content": text}]
    separate_formula_notices(questions)
    assert questions == [{"content": text}]


def assert_binding(question, notice, expression, start):
    cleaned = question[notice["field"]]
    assert notice["formula"] == expression
    assert notice["formula_source"] == cleaned
    assert notice["formula_range"] == [start, start + len(expression)]
    assert cleaned[slice(*notice["formula_range"])] == expression


@pytest.mark.parametrize("left,right", [("$", "$"), ("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]")])
def test_following_notice_binds_only_nearest_complete_occurrence(left, right):
    q = {"content": f"{left}x{right}{left}y{right}， [公式待核对]{left}z{right}"}
    separate_formula_notices([q])
    notice, = q["source_review"]["formula_notices"]
    assert_binding(q, notice, "y", len(left + "x" + right + left))


def test_identical_expressions_have_distinct_cleaned_ranges_and_fields():
    q = {"content": "😀 $x$[公式待核对]；$x$[公式待复核]",
         "answer_markdown": "$y$[公式待核对]"}
    separate_formula_notices([q])
    first, second, answer = q["source_review"]["formula_notices"]
    assert_binding(q, first, "x", 3)
    assert_binding(q, second, "x", 7)
    assert_binding(q, answer, "y", 1)


@pytest.mark.parametrize("marker", ["[公式待核对]", r"\text{[公式待核对]}", r"\mathrm{[公式待核对]}", r"\mbox{[公式待核对]}"])
def test_inside_notice_binding_includes_inserted_token_separator(marker):
    q = {"content": r"$\alpha" + marker + "x$[公式待复核]"}
    separate_formula_notices([q])
    for notice in q["source_review"]["formula_notices"]:
        assert_binding(q, notice, r"\alpha x", 1)


@pytest.mark.parametrize("text", [
    "[公式待核对]$x$", "$x$文字[公式待核对]$y$",
    "$x$ + [公式待核对]", "$x$`code`[公式待核对]",
    "$[公式待核对]$", "$x [公式待核对]", "$x$ $[公式待核对]$",
])
def test_unsafe_or_empty_binding_stays_unresolved(text):
    q = {"content": text}
    separate_formula_notices([q])
    notice, = q["source_review"]["formula_notices"]
    assert "formula" not in notice
    assert "formula_range" not in notice
    assert "formula_source" not in notice
    assert notice["notice_source"] == q["content"]
    assert q["content"][slice(*notice["notice_range"])] == ""


def test_unresolved_notice_keeps_a_zero_width_red_mark_position():
    q = {"content": "How  [公式待核对]much work is done by the net force?"}
    separate_formula_notices([q])
    notice, = q["source_review"]["formula_notices"]
    assert q["content"] == "How  much work is done by the net force?"
    assert notice["notice_source"] == q["content"]
    start, end = notice["notice_range"]
    assert start == end == q["content"].index("much")


def test_multiple_removals_map_to_final_snapshot_preserving_inner_whitespace():
    q = {"content": "$[公式待核对]$ $ a[公式待复核]+b $；$ c $[公式待核对]"}
    separate_formula_notices([q])
    empty, inside, following = q["source_review"]["formula_notices"]
    assert "formula_range" not in empty
    assert q["content"] == " $ a+b $；$ c $"
    assert_binding(q, inside, " a+b ", 2)
    assert_binding(q, following, " c ", 10)


@pytest.mark.parametrize("left,right", [("$", "$"), ("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]")])
def test_containing_formula_and_source_evidence_survive_multiple_notices(left, right):
    original = left + r"\alpha[公式待核对]x+[公式待复核]y" + right
    q = {"content": original}
    separate_formula_notices([q])
    for notice in q["source_review"]["formula_notices"]:
        assert_binding(q, notice, r"\alpha x+y", len(left))
        assert original[slice(*notice["source_range"])] == notice["message"]
        assert notice["source_sha256"] == hashlib.sha256(original.encode()).hexdigest()
    once = copy.deepcopy(q)
    separate_formula_notices([q])
    assert q == once


@pytest.mark.parametrize("literal", [
    "`$x$`", "![image](/static/uploads/$x$.png)", "<!-- $x$ -->",
    r"\begin{tikzpicture}$x$\end{tikzpicture}",
])
def test_literal_formula_cannot_receive_visible_notice(literal):
    q = {"content": literal + "[公式待核对]"}
    separate_formula_notices([q])
    assert q["content"] == literal
    notice, = q["source_review"]["formula_notices"]
    assert "formula_range" not in notice


def test_formula_notice_dropped_by_split_becomes_blocking_review():
    source = "10. 细绳 AC 段的拉力 $F_{EG}$[公式待核对] 与细绳 EG 段的拉力大小之比为多少？"
    questions = [{"content": "10. 细绳 AC 段的拉力 $F_{EC}$ 与细绳 EG 段的拉力大小之比为多少？",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["required"] is True
    assert review["blocking"] is True
    assert review["disposition"] == "blocking"
    assert any("公式待核对" in reason for reason in review["reasons"])
    assert "F_{EG}" in review["source_excerpt"]
    assert review["formula_notices"][-1]["lost_in_split"] is True
    assert diagnostics["source_review_blocking_count"] == 1


def test_normal_formula_without_source_notice_adds_no_blocking_review():
    source = "10. 细绳 AC 段的拉力 $F_{EG}$ 与细绳 EG 段的拉力大小之比为多少？"
    questions = [{"content": "10. 细绳 AC 段的拉力 $F_{EG}$ 与细绳 EG 段的拉力大小之比为多少？",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    assert "source_review" not in questions[0]
    assert diagnostics["source_review_blocking_count"] == 0


def test_only_the_dropped_notice_position_is_recorded():
    source = "10. 拉力 $F_{EG}$[公式待核对] 与 $F_{AB}$[公式待核对] 的大小之比。"
    second = source.index("[公式待核对]", source.index("[公式待核对]") + 1)
    questions = [{"content": "10. 拉力 $F_{EG}$[公式待核对] 与 $F_{AB}$ 的大小之比。",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    lost = [entry for entry in questions[0]["source_review"]["formula_notices"]
            if entry.get("lost_in_split")]
    assert len(lost) == 1
    assert lost[0]["source_range"] == [second, second + len("[公式待核对]")]
    assert diagnostics["pdf_formula_notice_review"]["retained"] == 1
    assert diagnostics["pdf_formula_notice_review"]["missing"] == 1


def test_unassigned_notice_uses_covering_source_range_as_blocking():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 题干甲 $x=1$[公式待核对] 后续内容。\n"
              "2. 题干乙 $y=2$ 后续内容。")
    first = source.index("1.")
    second = source.index("2.")
    excerpt = source[first:second].replace("题干甲", "题　干甲")
    questions = [{"content": "$x=1$", "answer_markdown": ""},
                 {"content": "$y=2$", "answer_markdown": ""}]
    diagnostics = {"source_matches": [
        {"question_index": 0, "field": "content", "source_start": first,
         "source_end": second, "source_excerpt": excerpt},
        {"question_index": 1, "field": "content", "source_start": second,
         "source_end": len(source), "source_excerpt": source[second:]},
    ]}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert diagnostics["source_review_blocking_count"] == 1
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0]["fallback"] == "source_range"


def test_unassigned_notice_uses_nearest_same_page_card_as_blocking():
    filler = "说明文字" * 80
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲\n"
              f"[公式待核对]{filler}\n"
              "2. 第二题独有内容乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙\n"
              "3. 第三题独有内容丙丙丙丙丙丙丙丙丙丙丙丙丙丙丙丙")
    questions = [
        {"content": "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲", "answer_markdown": ""},
        {"content": "2. 第二题独有内容乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙", "answer_markdown": ""},
        {"content": "3. 第三题独有内容丙丙丙丙丙丙丙丙丙丙丙丙丙丙丙丙", "answer_markdown": ""},
    ]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert diagnostics["source_review_blocking_count"] == 1
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0]["fallback"] == "same_page_nearest"


def test_unassigned_notice_uses_previous_page_card_with_formula_anchor():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 甲组完成实验记录，测得 $F_{EG}$ 随时间变化。\n"
              f"{'说明文字' * 40}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "$F_{EG}$[公式待核对] 的读数如下。")
    questions = [{"content": "1. 甲组完成实验记录，测得 $F_{EG}$ 随时间变化。",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert diagnostics["source_review_blocking_count"] == 1
    report = diagnostics["pdf_formula_notice_review"]
    assert report["unassigned"][0]["fallback"] == "previous_page"


def test_unassigned_notice_uses_next_page_card_with_formula_anchor():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 甲组完成实验记录，测得 $F_{EG}$ 随时间变化。\n"
              f"$F_{{EG}}$[公式待核对]{'说明文字' * 40}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "2. 后续记录 $F_{EG}$ 的读数。")
    questions = [{"content": "2. 后续记录 $F_{EG}$ 的读数。", "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert diagnostics["source_review_blocking_count"] == 1
    report = diagnostics["pdf_formula_notice_review"]
    assert report["unassigned"][0]["fallback"] == "next_page"


def test_unassigned_notice_does_not_cross_to_unrelated_previous_page():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲\n"
              f"{'说明文字' * 40}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "说明文字[公式待核对]说明文字")
    questions = [{"content": "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    assert "source_review" not in questions[0]
    assert diagnostics["source_review_blocking_count"] == 0
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0].get("fallback") is None


def test_unassigned_notice_does_not_cross_to_distant_previous_page():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 甲组完成实验记录，测得 $F_{EG}$ 随时间变化。\n"
              f"{'说明文字' * 400}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "$F_{EG}$[公式待核对] 的读数如下。")
    questions = [{"content": "1. 甲组完成实验记录，测得 $F_{EG}$ 随时间变化。",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    assert "source_review" not in questions[0]
    assert diagnostics["source_review_blocking_count"] == 0
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0].get("fallback") is None


def test_unassigned_notice_uses_previous_page_text_anchor():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 弹簧与细绳夹角实验记录完整，读数稳定。\n"
              f"{'说明文字' * 40}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "弹簧与细绳夹角实验记录需要补核。[公式待核对]")
    questions = [{"content": "1. 弹簧与细绳夹角实验记录完整，读数稳定。", "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert diagnostics["source_review_blocking_count"] == 1
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0]["fallback"] == "previous_page"


def test_unassigned_notice_without_same_page_card_stays_diagnostic_only():
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              f"说明文字{'说明文字' * 60}[公式待核对]{'说明文字' * 60}\n"
              "<!-- MATHBANK_PDF_PAGE:70 -->\n"
              "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲")
    questions = [{"content": "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲",
                  "answer_markdown": ""}]
    diagnostics = {}
    review_missing_formula_notices(questions, source, diagnostics)
    assert "source_review" not in questions[0]
    assert diagnostics["source_review_blocking_count"] == 0
    assert diagnostics["pdf_formula_notice_review"]["unassigned"][0].get("attached_question_index") is None


def test_unassigned_notice_already_retained_still_blocks_without_duplicate():
    filler = "说明文字" * 80
    source = ("<!-- MATHBANK_PDF_PAGE:69 -->\n"
              "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲\n"
              f"[公式待核对]{filler}\n"
              "2. 第二题独有内容乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙")
    questions = [
        {"content": "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲",
         "answer_markdown": "",
         "source_review": {"formula_notices": [
             {"field": "content", "message": "[公式待核对]"}]}},
        {"content": "2. 第二题独有内容乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙", "answer_markdown": ""},
    ]
    diagnostics = {}
    report = review_missing_formula_notices(questions, source, diagnostics)
    review = questions[0]["source_review"]
    assert review["blocking"] is True
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert report["retained"] == 1
    assert report["missing"] == 0
    assert report["unattributed_attached"] == 1
    assert report["unassigned"][0]["retained_in_target"] is True
    messages = [entry.get("message") for entry in review["formula_notices"]]
    assert messages.count("[公式待核对]") == 1
