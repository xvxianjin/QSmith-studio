# -*- coding: utf-8 -*-
"""非题块不得拆成独立题，知识点填空整块只保留一条填空。"""

from qsmith.ingestion.word.word_structure import apply_teacher_structure
from qsmith.questions.content_locks import _source_parts, lock_visible_math


def _part_index(parts, prefix):
    for index, part in enumerate(parts):
        if part.field == "content" and part.text.strip().startswith(prefix):
            return index
    raise AssertionError(f"未找到原文段：{prefix}")


def test_context_intro_and_fill_block_do_not_become_five_questions():
    source = (
        "情境导入\n\n为了使赛车加速，需要研究加速度与力、质量的关系。\n\n"
        "提示：加速度与力成正比，与质量成反比。\n\n"
        "知识点填空\n\n（阅读教材，完成下列填空）\n\n"
        "1.定义：物体加速度的大小跟它受到的作用力成____。\n\n"
        "2.表达式：F=____。\n\n"
        "3.单位：力的单位是____。\n\n"
        "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大\n"
    )
    _, locks = lock_visible_math(source, "nqblock")
    parts = _source_parts(source, locks)

    questions = [
        {"content": "情境导入：为了使赛车加速，需要研究加速度与力、质量的关系。", "question_type": "detailed_answer"},
        {"content": "提示：加速度与力成正比，与质量成反比。", "question_type": "detailed_answer"},
        {"content": "1.定义：物体加速度的大小跟它受到的作用力成____。", "question_type": "fill_in_blank"},
        {
            "content": "2.表达式：F=____。",
            "question_type": "fill_in_blank",
            "source_review": {
                "required": True,
                "reasons": ["原卷公式锁未按编号恢复，请对照原文核对公式。"],
                "formula_lock_review": {
                    "blocking": True,
                    "missing_count": 1,
                    "items": [{"lock_id": "QSMITH_nqblock_0001", "question_number": 2, "formula": "$F=ma$"}],
                },
            },
        },
        {"content": "3.单位：力的单位是____。", "question_type": "fill_in_blank"},
        {
            "content": "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大",
            "question_type": "single_choice",
        },
    ]
    fill_indices = [
        _part_index(parts, "1.定义"),
        _part_index(parts, "2.表达式"),
        _part_index(parts, "3.单位"),
    ]
    choice_index = _part_index(parts, "1. 下列说法")
    diagnostics = {
        "source_matches": [
            {
                "question_index": question_index,
                "field": "content",
                "source_number": parts[part_index].number,
                "source_excerpt": parts[part_index].text,
                "source_start": parts[part_index].source_start,
                "source_end": parts[part_index].source_end,
            }
            for question_index, part_index in enumerate([*fill_indices, choice_index], start=2)
        ]
    }

    final = apply_teacher_structure(questions, source, diagnostics)

    assert len(final) == 2
    assert final[0]["question_type"] == "fill_in_blank"
    assert all(marker in final[0]["content"] for marker in ("定义", "表达式", "单位"))
    assert final[0]["source_review"]["formula_lock_review"]["missing_count"] == 1
    assert final[1]["question_type"] == "single_choice"
    assert "速度越大" in final[1]["content"]


def _teacher_real_question_source():
    return (
        "易错辨析\n\n"
        "1.由 $F=ma$ 可知，物体所受的合外力与物体的质量成正比，与物体的加速度成反比。（×）\n\n"
        "2.公式 $F=ma$ 中，各量的单位可以任意选取。（×）\n\n"
        "3.任何情况下，物体的加速度的方向始终与它所受的合外力方向一致。（√）\n\n"
        "4.物体的运动方向一定与它所受合外力的方向一致。（×）\n\n"
        "如图所示，小明用力拉地面上的箱子，但箱子没动。\n\n"
        "（1）根据牛顿第二定律，有力就能产生加速度，但为什么箱子一直没动呢？\n\n"
        "（2）如果箱底光滑，当拉力作用在箱子上的瞬间，箱子是否立刻获得加速度？是否立刻获得速度？\n\n"
        "知识点二 牛顿第二定律的简单应用\n\n"
        "如图所示，有一辆满载西瓜的汽车在水平路面上向左沿直线做匀加速运动，"
        "那么如何得出西瓜所受合力 $F$ 的大小和方向呢？\n\n"
        "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大"
    )


def _match(source, index, prefix, source_number, end):
    start = source.index(prefix)
    return {
        "question_index": index,
        "field": "content",
        "source_number": source_number,
        "source_excerpt": source[start:end],
        "source_start": start,
        "source_end": end,
    }


def _part_at(parts, prefix):
    for part in parts:
        if part.field == "content" and part.text.strip().startswith(prefix):
            return part
    raise AssertionError(f"未找到原文段：{prefix}")


def test_easy_error_true_false_prompt_discussion_and_force_question_are_kept():
    source = _teacher_real_question_source()
    questions = [
        {
            "content": "易错辨析\n\n1.由 $F=ma$ 可知……\n\n2.公式 $F=ma$ 中……（×）\n\n3.……（√）\n\n4.……（×）",
            "answer_markdown": "×；×；√；×",
            "question_type": "fill_in_blank",
        },
        {
            "content": "如图所示，小明用力拉地面上的箱子，但箱子没动。\n\n（1）为什么箱子一直没动呢？\n\n（2）箱子是否立刻获得加速度？",
            "answer_markdown": "提示：\n\n（1）合力为零，所以加速度为零。\n\n（2）有力就有加速度，但速度需要时间。",
            "question_type": "detailed_answer",
        },
        {
            "content": "如图所示，有一辆满载西瓜的汽车……如何得出西瓜所受合力 $F$ 的大小和方向呢？",
            "answer_markdown": "提示：根据牛顿第二定律和勾股定理求合力。",
            "question_type": "detailed_answer",
        },
        {
            "content": "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大",
            "answer_markdown": "B",
            "question_type": "single_choice",
        },
    ]
    q1_start = source.index("如图所示，小明")
    q2_start = source.index("如图所示，有一辆")
    q3_start = source.index("1. 下列说法")
    diagnostics = {
        "source_matches": [
            _match(source, 0, "易错辨析", None, q1_start),
            _match(source, 1, "如图所示，小明", None, q2_start),
            _match(source, 2, "如图所示，有一辆", None, q3_start),
            _match(source, 3, "1. 下列说法", 1, len(source)),
        ]
    }

    final = apply_teacher_structure(questions, source, diagnostics)

    assert len(final) == 4
    assert any("×；×；√；×" in (question.get("answer_markdown") or "") for question in final)
    assert any("箱子一直没动" in question["content"] for question in final)
    assert any("满载西瓜" in question["content"] for question in final)
    assert diagnostics["uncovered_source_segments"]["count"] == 0


def test_uncovered_real_question_segment_is_reported():
    source = _teacher_real_question_source()
    questions = [
        {
            "content": "易错辨析\n\n1.由 $F=ma$ 可知……（×）\n\n2.公式 $F=ma$ 中……（×）\n\n3.……（√）\n\n4.……（×）",
            "answer_markdown": "×；×；√；×",
            "question_type": "fill_in_blank",
        },
        {
            "content": "如图所示，小明用力拉地面上的箱子，但箱子没动。",
            "answer_markdown": "提示：合力为零。",
            "question_type": "detailed_answer",
        },
        {
            "content": "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大",
            "answer_markdown": "B",
            "question_type": "single_choice",
        },
    ]
    q1_start = source.index("如图所示，小明")
    q2_start = source.index("如图所示，有一辆")
    q3_start = source.index("1. 下列说法")
    diagnostics = {
        "source_matches": [
            _match(source, 0, "易错辨析", None, q1_start),
            _match(source, 1, "如图所示，小明", None, q2_start),
            _match(source, 2, "1. 下列说法", 1, len(source)),
        ]
    }

    apply_teacher_structure(questions, source, diagnostics)

    uncovered = diagnostics["uncovered_source_segments"]
    assert uncovered["count"] >= 1
    assert any("满载西瓜" in item["excerpt"] for item in uncovered["items"])


def test_model_context_intro_without_source_heading_is_dropped():
    source = (
        "知识点一 牛顿第二定律\n\n"
        "为了使赛车加速，需要研究加速度与力、质量的关系。加速度与力、质量之间有怎样的定量关系呢？\n\n"
        "提示：加速度与力成正比，与质量成反比。\n\n"
        "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大"
    )
    questions = [
        {
            "content": "为了使赛车加速，需要研究加速度与力、质量的关系。加速度与力、质量之间有怎样的定量关系呢？",
            "answer_markdown": "提示：加速度与力成正比，与质量成反比。",
            "section_path": "知识点一 > 情境导入",
            "question_type": "detailed_answer",
        },
        {
            "content": "1. 下列说法正确的是（　　）\n\nA．速度越大，加速度越大\n\nB．合力越大，加速度越大",
            "answer_markdown": "B",
            "section_path": "知识点一 > 即学即练",
            "question_type": "single_choice",
        },
    ]

    final = apply_teacher_structure(questions, source, {})

    assert len(final) == 1
    assert final[0]["content"].startswith("下列说法")
    assert "情境导入" not in final[0]["source"]
