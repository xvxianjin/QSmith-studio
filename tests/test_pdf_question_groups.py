"""G01-G10：题组共用材料的识别与逐题补齐。"""

from qsmith.ingestion.pdf.pdf_fidelity import normalize_tabular_choice_options
from qsmith.ingestion.pdf.pdf_question_groups import (
    detect_question_groups,
    expand_shared_pdf_groups,
)
from qsmith.questions.content_locks import lock_visible_math

PAPER = """23. A cart moves along a straight track.

Questions 24-25 refer to the figure below. A block of mass m slides down a rough
ramp and then along a horizontal floor.

24. The block is released from rest at the top of the ramp. What is its speed at
the bottom?

25. The block stops after distance d on the floor. What is the coefficient of
kinetic friction?

26. A different block is pushed up the ramp.
"""

MATCHES = [
    {"field": "content", "question_index": index, "source_number": number}
    for index, number in enumerate((23, 24, 25, 26))
]


def questions(*contents, **extra):
    return [{"content": content, "answer_markdown": "", **extra} for content in contents]


def expand(source, parsed, matches=MATCHES, **kwargs):
    return expand_shared_pdf_groups(parsed, source, kwargs.pop("locks", ()), matches, **kwargs)


# ------------------------------------------------------------------ G01 识别

def test_g01_range_heading_is_detected_with_its_shared_material():
    groups = detect_question_groups(PAPER)
    assert len(groups) == 1
    group = groups[0]
    assert group["numbers"] == [24, 25]
    assert group["group_id"] == "pdf-q24-25"
    assert group["heading"].startswith("Questions 24-25")
    assert "A block of mass m slides down" in group["stimulus"]
    assert "The block is released" not in group["stimulus"]
    assert PAPER[group["stimulus_start"]:group["stimulus_end"]].strip() == group["stimulus"]


def test_g01_plain_paper_has_no_group():
    plain = "1. First question.\n\n2. Second question.\n\n3. Third question.\n"
    assert detect_question_groups(plain) == []
    report = expand(plain, questions("1. First question."))
    assert report["status"] == "no_groups"


# ------------------------------------------------------------- G02 标题写法


def test_g02_heading_variants_are_recognised():
    for heading in ("Questions 24-25", "Question 24–25", "Problems 24 and 25",
                    "Questions 24 through 25", "第 24～25 题", "第24—25题"):
        source = f"{heading}\n\n共用材料：木块从斜面滑下。\n\n24. 第一问\n\n25. 第二问\n"
        groups = detect_question_groups(source)
        assert len(groups) == 1, heading
        assert groups[0]["numbers"] == [24, 25], heading


def test_g02_child_heading_forms_are_recognised():
    for child in ("24. 第一问", "(24) 第一问", "24) 第一问"):
        source = f"Questions 24-25\n\n共用材料：木块从斜面滑下。\n\n{child}\n\n25. 第二问\n"
        groups = detect_question_groups(source)
        assert len(groups) == 1 and groups[0]["numbers"] == [24, 25], child


# ------------------------------------------------------- G03 小数不当题号


def test_g03_decimal_and_short_numbers_are_not_child_headings():
    source = ("Questions 24-25\n\nThe ramp is 1.5 m long and 2.0 m high. A block of mass "
              "0.20 kg slides down.\n\n24. What is the speed?\n\n25. What is the friction?\n")
    groups = detect_question_groups(source)
    assert len(groups) == 1
    assert "1.5 m long" in groups[0]["stimulus"]
    assert "What is the speed" not in groups[0]["stimulus"]


# ------------------------------------------------------------------ G04 补齐


def test_g04_shared_material_is_prepended_to_each_child():
    parsed = questions("23. A cart moves along a straight track.",
                       "24. The block is released from rest at the top of the ramp.",
                       "25. The block stops after distance d on the floor.",
                       "26. A different block is pushed up the ramp.")
    report = expand(PAPER, parsed)
    assert report["status"] == "completed"
    assert report["groups_expanded"] == 1
    assert report["questions_updated"] == 2
    assert report["validation"] == {"ok": True, "checked": 2, "missing": []}
    for index in (1, 2):
        assert parsed[index]["content"].startswith(
            "Questions 24-25 refer to the figure below.\n\n")
        assert "A block of mass m slides down" in parsed[index]["content"]
        assert parsed[index]["content"].endswith(
            "The block stops after distance d on the floor." if index == 2
            else "The block is released from rest at the top of the ramp.")
        assert parsed[index]["pdf_question_group"] == {
            "group_id": "pdf-q24-25", "numbers": [24, 25], "position": index,
            "total": 2, "heading": "Questions 24-25 refer to the figure below."}
    assert parsed[0]["content"] == "23. A cart moves along a straight track."
    assert parsed[3]["content"] == "26. A different block is pushed up the ramp."
    assert "pdf_question_group" not in parsed[0]
    children = {child["source_number"]: child["action"]
                for child in report["groups"][0]["children"]}
    assert children == {24: "prepended", 25: "prepended"}


# ------------------------------------------------------------ G05 已有材料


def test_g05_existing_stimulus_is_not_duplicated():
    parsed = questions(
        "23. A cart moves along a straight track.",
        "A block of mass m slides down a rough ramp and then along a horizontal floor.\n\n"
        "24. What is its speed at the bottom?",
        "25. What is the coefficient of kinetic friction?",
        "26. A different block is pushed up the ramp.")
    report = expand(PAPER, parsed)
    assert report["questions_updated"] == 1
    assert report["groups"][0]["children"][0]["action"] == "already_present"
    assert parsed[1]["content"].count("A block of mass m slides down") == 1
    assert parsed[2]["content"].count("A block of mass m slides down") == 1
    # 已存在的题也带上题组标记，方便前端按组展示
    assert parsed[1]["pdf_question_group"]["group_id"] == "pdf-q24-25"


# --------------------------------------------------------- G06 公式不重复


def test_g06_formula_locks_become_visible_latex_in_the_copy():
    source = ("Questions 24-25\n\nA block has speed $v$ and its final speed is "
              "$v=\\dfrac{v_0}{2}$ on the floor.\n\n24. What is the speed?\n\n25. What is "
              "the friction?\n")
    locked, locks = lock_visible_math(source, "PDF1")
    assert "<mathbank-math" in locked
    parsed = questions("23. A cart moves.", "24. What is the speed?",
                       "25. What is the friction?")
    report = expand(locked, parsed, locks=locks)
    assert report["groups"][0]["formula_locks"] == 2
    copied = parsed[2]["content"]
    assert "<mathbank-math" not in copied
    assert "$v=\\dfrac{v_0}{2}$" in copied
    assert copied.count("$v$") == 1
    assert len(locks) == 2


# ------------------------------------------------------ G07 上一题不删原文


def test_g07_previous_question_is_reported_not_edited():
    contaminated = ("23. A cart moves along a straight track.\n\nA block of mass m slides "
                    "down a rough ramp and then along a horizontal floor.")
    parsed = questions(contaminated, "24. What is its speed?", "25. What is the friction?")
    report = expand(PAPER, parsed)
    assert parsed[0]["content"] == contaminated
    assert report["groups"][0]["adjacent_with_stimulus"] == [0]


# ------------------------------------------------------- G08 成员不足不猜


def test_g08_incomplete_group_is_skipped_without_editing():
    parsed = questions("23. A cart moves.", "24. What is its speed?")
    matches = [{"field": "content", "question_index": 0, "source_number": 23},
               {"field": "content", "question_index": 1, "source_number": 24}]
    report = expand(PAPER, parsed, matches)
    assert report["status"] == "completed"
    assert report["groups_expanded"] == 0
    assert report["skipped"] == [{"group_id": "pdf-q24-25", "numbers": [24, 25],
                                  "reason": "children_not_found"}]
    assert parsed[1]["content"] == "24. What is its speed?"
    assert report["groups"][0]["missing_numbers"] == [25]


def test_g08_without_source_numbers_nothing_changes():
    parsed = questions("24. What is its speed?", "25. What is the friction?")
    report = expand(PAPER, parsed, [])
    assert report["status"] == "no_numbers"
    assert parsed[0]["content"] == "24. What is its speed?"


def test_g08_child_without_source_match_is_found_by_its_stem():
    parsed = questions(
        "23. A cart moves along a straight track.",
        "24. The block is released from rest at the top of the ramp.",
        "The block stops after distance d on the floor. What is the coefficient "
        "of kinetic friction?",
        "26. A different block is pushed up the ramp.",
    )
    matches = [
        {"field": "content", "question_index": 0, "source_number": 23},
        {"field": "content", "question_index": 1, "source_number": 24},
        {"field": "content", "question_index": 3, "source_number": 26},
    ]
    report = expand(PAPER, parsed, matches)
    assert report["questions_updated"] == 2
    assert "A block of mass m slides down" in parsed[2]["content"]
    assert parsed[2]["content"].endswith(
        "The block stops after distance d on the floor. What is the coefficient "
        "of kinetic friction?"
    )
    assert report["validation"] == {"ok": True, "checked": 2, "missing": []}


def test_g08_table_choices_keep_the_shared_stem_when_one_child_lost_its_match():
    source = (
        "Questions 21-22\n\n"
        "A 20 kg box moving at an initial speed of 10 m/s slides 25 m to the right "
        "on a horizontal floor before it comes to a complete stop.\n\n"
        "21. What is the coefficient of friction between the box and the floor?\n\n"
        "22. Which of the following best describes the frictional forces exerted "
        "on the box and on the floor while the box is sliding?\n"
    )
    rows = [
        ("None", "None"),
        ("To the right", "To the right"),
        ("To the right", "To the left"),
        ("To the left", "None"),
        ("To the left", "To the right"),
    ]
    choices = "\n".join(
        rf"\item \begin{{tabular}}{{ll}}{box} & {floor}\end{{tabular}}"
        for box, floor in rows
    )
    parsed = questions(
        "21. What is the coefficient of friction between the box and the floor?",
        "22. Which of the following best describes the frictional forces exerted "
        "on the box and on the floor while the box is sliding?\n\n"
        "\\begin{tabular}{ll}\n\\underline{Box} & \\underline{Floor}\n\\end{tabular}\n\n"
        "\\begin{choices}\n" + choices + "\n\\end{choices}",
    )
    assert normalize_tabular_choice_options(parsed) == {"normalized": 1}
    report = expand(source, parsed, [
        {"field": "content", "question_index": 0, "source_number": 21},
    ])
    assert report["questions_updated"] == 2
    assert parsed[1]["content"].startswith("Questions 21-22")
    assert "A 20 kg box moving at an initial speed" in parsed[1]["content"]
    assert "Box: None; Floor: None" in parsed[1]["content"]
    assert "Box: To the left; Floor: To the right" in parsed[1]["content"]
    assert "\\begin{tabular}" not in parsed[1]["content"]


# ------------------------------------------------------- G09 多组与编号


def test_g09_multiple_groups_keep_separate_ids():
    source = ("Questions 18-19\n\nFirst shared passage about a spring.\n\n18. A\n\n19. B\n\n"
              "Questions 24-25\n\nSecond shared passage about a ramp.\n\n24. C\n\n25. D\n")
    groups = detect_question_groups(source)
    assert [group["group_id"] for group in groups] == ["pdf-q18-19", "pdf-q24-25"]
    assert [group["numbers"] for group in groups] == [[18, 19], [24, 25]]


def test_g09_duplicate_range_titles_get_distinct_ids():
    source = ("Questions 24-25\n\nFirst passage about a ramp.\n\n24. A\n\n25. B\n\n"
              "Questions 24-25\n\nSecond passage about a spring.\n\n24. C\n\n25. D\n")
    groups = detect_question_groups(source)
    assert [group["group_id"] for group in groups] == ["pdf-q24-25", "pdf-q24-25-2"]


# --------------------------------------------------------- G10 重复执行


def test_g10_expansion_is_idempotent():
    parsed = questions("23. A cart moves.", "24. What is its speed?",
                       "25. What is the friction?")
    first = expand(PAPER, parsed)
    assert first["questions_updated"] == 2
    snapshot = [question["content"] for question in parsed]
    second = expand(PAPER, parsed)
    assert second["questions_updated"] == 0
    assert second["groups"][0]["action"] == "already_present"
    assert [question["content"] for question in parsed] == snapshot
    assert snapshot[2].count("A block of mass m slides down") == 1


def test_g10_pages_are_attributed_from_page_texts():
    parsed = questions("23. A cart moves.", "24. What is its speed?",
                       "25. What is the friction?")
    report = expand(PAPER, parsed,
                    page_texts=["23. A cart moves along a straight track.",
                                "Questions 24-25 refer to the figure below. A block of mass m "
                                "slides down a rough ramp and then along a horizontal floor.",
                                "26. A different block is pushed up the ramp."],
                    page_indices=[26, 27, 28])
    assert report["groups"][0]["stimulus_pages"] == [28]


# ------------------------------------------------------- G11 来源匹配下标冲突


def test_g11_stale_match_indices_fall_back_to_question_numbers():
    parsed = [{"content": content, "answer_markdown": "", "source_number": number}
              for content, number in (
                  ("23. A cart moves along a straight track.", 23),
                  ("24. The block is released from rest at the top of the ramp.", 24),
                  ("25. The block stops after distance d on the floor.", 25),
                  ("26. A different block is pushed up the ramp.", 26))]
    stale = [
        {"field": "content", "question_index": 2, "source_number": 24},
        {"field": "content", "question_index": 1, "source_number": 25},
        {"field": "content", "question_index": 3, "source_number": 26},
    ]
    report = expand(PAPER, parsed, matches=stale)
    assert report["groups_expanded"] == 1
    assert "A block of mass m slides down" in parsed[1]["content"]
    assert "A block of mass m slides down" in parsed[2]["content"]
    assert report["validation"] == {"ok": True, "checked": 2, "missing": []}
