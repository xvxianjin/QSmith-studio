"""Import review text is metadata, never part of the mathematical expression."""
import copy
import hashlib

import pytest

from qsmith.questions.formula_notices import separate_formula_notices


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
