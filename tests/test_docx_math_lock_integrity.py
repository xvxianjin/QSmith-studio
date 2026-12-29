# -*- coding: utf-8 -*-
"""Word 公式锁：完整 ID、错 ID、少字符和逐字同式都必须有确定结论。"""

from qsmith.questions.content_locks import lock_visible_math, reconcile_visible_math


def _source_and_question():
    source = "1. 已知速度为 $v={v}_{0}+at$，求结果。"
    _, locks = lock_visible_math(source, "wordlock")
    return source, locks


def _reconcile(question, source, locks):
    questions = [{"content": question}]
    report = reconcile_visible_math(questions, locks, source)
    return questions[0], report


def test_complete_lock_id_is_verified_even_when_surrounding_typesetting_changed():
    source, locks = _source_and_question()
    lock_id = locks[0].lock_id
    question, report = _reconcile(
        f"1. 已知速度为 $v = {{v}}_{{0}} + at$ [[{lock_id}]]，求结果。",
        source,
        locks,
    )

    assert report["math_locks_by_id"] == 1
    assert report["math_locks_missing"] == 0
    assert question["content"].count(locks[0].original) == 1


def test_wrong_lock_id_is_missing_and_creates_blocking_review_with_formula():
    source, locks = _source_and_question()
    wrong_id = "QSMITH_wordlock_9999"
    question, report = _reconcile(
        f"1. 已知速度为 [[{wrong_id}]]，求结果。",
        source,
        locks,
    )

    assert report["math_locks_missing"] == 1
    review = question["source_review"]
    assert review["required"] is True
    assert review["formula_lock_review"]["blocking"] is True
    assert review["formula_lock_review"]["items"][0]["question_number"] == 1
    assert locks[0].original in review["formula_lock_review"]["items"][0]["formula"]


def test_formula_missing_one_character_without_id_is_not_verified():
    source, locks = _source_and_question()
    question, report = _reconcile(
        "1. 已知速度为 $v={v}_{0}+a$，求结果。",
        source,
        locks,
    )

    assert report["math_locks_missing"] == 1
    assert report["math_locks_by_content"] == 0
    assert question["source_review"]["formula_lock_review"]["blocking"] is True


def test_verbatim_source_formula_without_id_hits_by_content():
    source, locks = _source_and_question()
    question, report = _reconcile(
        f"1. 已知速度为 {locks[0].original}，求结果。",
        source,
        locks,
    )

    assert report["math_locks_missing"] == 0
    assert report["math_locks_by_content"] == 1
    assert question.get("source_review") is None


def test_id_fallback_without_prose_evidence_does_not_certify_formula():
    source = "1. 甲题求 $a+b$。\n\n2. 乙题求 $c+d$。"
    _, locks = lock_visible_math(source, "wordlockweak")
    question = {"content": "完全无关的题干 [[%s]]。" % locks[0].lock_id}

    report = reconcile_visible_math([question], locks, source)

    assert report["math_locks_by_id"] == 0
    assert report["math_locks_missing"] == 2
    assert report["math_lock_review"]["weak_assignment_count"] == 1


def test_swapped_owned_ids_are_not_certified():
    source = "1. 已知 $a+b$ 与 $c+d$。"
    _, locks = lock_visible_math(source, "wordlockswap")
    question = {
        "content": f"1. 已知 [[{locks[1].lock_id}]] 与 [[{locks[0].lock_id}]]。",
    }

    report = reconcile_visible_math([question], locks, source)

    assert report["math_locks_by_id"] == 0
    assert report["math_locks_missing"] == 2
    assert question["source_review"]["formula_lock_review"]["blocking"] is True


def test_same_number_wrong_body_does_not_certify_formula_id():
    source = "1. 已知速度为 $v={v}_{0}+at$，求结果。"
    _, locks = lock_visible_math(source, "wordlockwrongbody")
    question = {
        "content": f"1. 完全无关的错误题干，只保留编号 [[{locks[0].lock_id}]]。",
    }

    report = reconcile_visible_math([question], locks, source)

    assert report["math_locks_by_id"] == 0
    assert report["math_locks_missing"] == 1
    assert question["source_review"]["formula_lock_review"]["blocking"] is True


def test_missing_formula_reason_is_visible_with_count_and_detail():
    source = "1. 已知速度为 $v={v}_{0}+at$，求结果。"
    _, locks = lock_visible_math(source, "wordlockreason")
    question = {"content": "1. 已知速度为 $v={v}_{0}+a$，求结果。"}

    reconcile_visible_math([question], locks, source)

    reasons = question["source_review"]["reasons"]
    assert any("公式锁缺失 1/1" in reason and locks[0].original in reason for reason in reasons)
