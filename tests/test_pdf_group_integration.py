"""P2 兼容：题组补齐与公式编号、共用插图、原答案共存。"""

import json
import re

from qsmith.ingestion.pdf.pdf_figures import isolate_shared_pdf_figures
from qsmith.ingestion.pdf.pdf_question_groups import expand_shared_pdf_groups
from qsmith.questions.content_locks import lock_visible_math, reconcile_visible_math

FIGURE_URL = "/static/uploads/tmp/pdf_question_groups_figure.png"

SOURCE = (
    "23. A cart moves on a horizontal track.\n\n"
    "Questions 24-25 refer to the figure below.\n\n"
    f"A block has speed $v$ at the top of the ramp. ![]( {FIGURE_URL} )\n\n"
    "24. What is $a$ at the bottom of the ramp?\n\n"
    "25. What is $b$ after the block travels distance d?\n"
)

MATCHES = [
    {"field": "content", "question_index": index, "source_number": number}
    for index, number in enumerate((23, 24, 25))
]


def _figures_result():
    return {"pages": [{"page_index": 26, "figures": [
        {"id": "f1", "page_index": 26, "bbox": [0.0, 0.0, 10.0, 10.0], "image_path": FIGURE_URL},
    ]}]}


def _paper(tmp_path):
    """按真实顺序造一份「已编号 → 已拆分 → 已还原」的拆题结果。"""
    locked, locks = lock_visible_math(SOURCE, "PDF1")
    # 模型回抄的是整段 <mathbank-math> 标记，不是裸编号。
    token = {match.group(1): match.group(0) for match in re.finditer(
        r"<mathbank-math\b[^>]*>(.*?)</mathbank-math>", locked, re.S)}
    assert len(locks) == 3 and set(token) == {"$v$", "$a$", "$b$"}, (locks, token)
    questions = [
        {"content": "23. A cart moves on a horizontal track.\n\nQuestions 24-25 refer to the "
                    f"figure below.\n\nA block has speed {token['$v$']} at the top of the ramp.",
         "answer_markdown": ""},
        {"content": f"24. What is {token['$a$']} at the bottom of the ramp?",
         "answer_markdown": "It is $g h$."},
        {"content": f"25. What is {token['$b$']} after the block travels distance d?",
         "answer_markdown": ""},
    ]
    # 生产链路把「未编号的原文」交给 reconcile，编号只出现在模型回执里。
    report = reconcile_visible_math(questions, locks, SOURCE)
    return questions, locks, report


def test_group_expansion_survives_locked_formulas(tmp_path):
    questions, locks, report = _paper(tmp_path)
    assert report["math_locks_missing"] == 0
    assert report["math_locks_duplicated"] == 0
    assert report["math_locks_restored"] == 3
    assert "<mathbank-math" not in "".join(question["content"] for question in questions)

    expansion = expand_shared_pdf_groups(questions, SOURCE, locks, report["source_matches"])
    assert expansion["questions_updated"] == 2
    joined = "\n".join(question["content"] for question in questions)
    # 三份正文都不带编号标记，共用材料里的公式是可见 LaTeX
    assert "<mathbank-math" not in joined
    assert joined.count("$v$") == 3
    assert questions[2]["content"].startswith("Questions 24-25")
    assert "A block has speed $v$ at the top of the ramp." in questions[2]["content"]
    # 原答案与题号不受影响
    assert questions[1]["answer_markdown"] == "It is $g h$."
    assert [question["content"].splitlines()[-1] for question in questions[1:]] == [
        "24. What is $a$ at the bottom of the ramp?",
        "25. What is $b$ after the block travels distance d?",
    ]
    json.dumps(questions)


def test_group_expansion_copies_the_shared_figure_per_question(tmp_path):
    (tmp_path / "pdf_question_groups_figure.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 12)
    questions, locks, report = _paper(tmp_path)
    expand_shared_pdf_groups(questions, SOURCE, locks, report["source_matches"])
    assert questions[1]["content"].count(FIGURE_URL) == 1
    assert questions[2]["content"].count(FIGURE_URL) == 1

    isolate_shared_pdf_figures(
        questions, _figures_result(), output_dir=tmp_path,
        url_prefix="/static/uploads/tmp", register_asset=lambda path: None,
        check_cancelled=lambda: None)

    first, second = questions[1]["content"], questions[2]["content"]
    assert first.count(FIGURE_URL) == 1
    assert FIGURE_URL not in second
    shared = [line for line in second.splitlines() if "pdf_figure_shared_" in line]
    assert len(shared) == 1
    copied = shared[0].split("](")[1].split(")")[0].strip()
    assert copied.startswith("/static/uploads/tmp/pdf_figure_shared_")
    assert (tmp_path / copied.rsplit("/", 1)[-1]).is_file()


def test_group_expansion_keeps_answers_and_numbers_untouched(tmp_path):
    questions = [
        {"content": "23. A cart moves.", "answer_markdown": "", "source_number": 23},
        {"content": "24. What is the speed?", "answer_markdown": "$2.0\\,\\mathrm{m/s}$",
         "source_number": 24},
        {"content": "25. What is the friction?", "answer_markdown": "", "source_number": 25},
    ]
    report = expand_shared_pdf_groups(questions, SOURCE, (), MATCHES)
    assert report["questions_updated"] == 2
    assert [question["answer_markdown"] for question in questions] == [
        "", "$2.0\\,\\mathrm{m/s}$", ""]
    assert [question["source_number"] for question in questions] == [23, 24, 25]
    assert "pdf_question_group" in questions[1]
    assert questions[0].get("pdf_question_group") is None
