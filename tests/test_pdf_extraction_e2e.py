"""P3 端到端：AP 物理 20-32（第 27-31 页）这一段的定稿流程。

合成一份与该段结构相同的整卷文本（题组标题 + 共用材料 + 共用插图），
用「模型只把材料塞进第一个子题」的固定回执模拟真实失败，再跑真实的
补齐、共用图复制两个阶段。不调用任何模型接口。
"""

from qsmith.ingestion.pdf.pdf_figures import isolate_shared_pdf_figures
from qsmith.ingestion.pdf.pdf_question_groups import expand_shared_pdf_groups

FIRST_PAGE, LAST_PAGE = 27, 31
NUMBERS = list(range(20, 33))
GROUPS = {22: 23, 24: 25, 27: 28, 31: 32}
SINGLES = [number for number in NUMBERS if number not in GROUPS and number not in GROUPS.values()]
FIGURES = {first: f"/static/uploads/tmp/e2e_ap_{first}.png" for first in GROUPS}


def stem(number):
    return (f"{number}. A block moves along a straight track. What is the speed after "
            f"{number} seconds if it starts from rest? Use $x_{{{number}}}$.")


def heading(first):
    return f"Questions {first}-{GROUPS[first]} refer to the figure below."


def body(first):
    return (f"A block of mass $m$ slides along a rough horizontal surface with initial speed "
            f"$v_{{{first}}}$. ![]({FIGURES[first]})")


def build_source():
    blocks = []
    for number in NUMBERS:
        if number in GROUPS:
            blocks.extend([heading(number), body(number)])
        blocks.append(stem(number))
    return "\n\n".join(blocks) + "\n"


def build_split():
    """模拟真实回执：13 道题都在，但只把共用材料写进每个题组的第一个子题。"""
    questions = []
    for number in NUMBERS:
        content = stem(number)
        if number in GROUPS:
            content = f"{content}\n\n{heading(number)}\n\n{body(number)}"
        questions.append({"content": content, "answer_markdown": "", "source_number": number})
    return questions


def run_pipeline(questions, source):
    return expand_shared_pdf_groups(questions, source, (), [], page_texts=[source],
                                    page_indices=[FIRST_PAGE])


def test_ap_slice_returns_thirteen_questions_and_none_beyond_the_range():
    source = build_source()
    questions = build_split()
    report = run_pipeline(questions, source)
    assert [question["source_number"] for question in questions] == NUMBERS
    assert len(questions) == 13
    assert "33" not in {str(number) for number in NUMBERS}
    assert "33." not in source
    assert all("33." not in question["content"] for question in questions)
    assert report["groups_detected"] == 4
    assert report["groups_expanded"] == 4
    assert report["validation"] == {"ok": True, "checked": 8, "missing": []}


def test_every_child_of_a_group_carries_the_shared_material():
    source = build_source()
    questions = build_split()
    run_pipeline(questions, source)
    for first, last in GROUPS.items():
        for number in (first, last):
            content = questions[number - NUMBERS[0]]["content"]
            assert content.count("A block of mass $m$ slides") == 1, number
            assert content.count("Questions") == 1, number
            assert heading(first) in content, number


def test_single_questions_and_answers_are_untouched():
    source = build_source()
    questions = build_split()
    before = {number: questions[number - NUMBERS[0]]["content"] for number in SINGLES}
    run_pipeline(questions, source)
    for number in SINGLES:
        content = questions[number - NUMBERS[0]]["content"]
        assert content == before[number]
        assert "A block of mass" not in content
        assert "Questions" not in content


def test_no_question_gains_a_formula_or_a_review_marker():
    source = build_source()
    questions = build_split()
    run_pipeline(questions, source)
    for question in questions:
        content = question["content"]
        assert content.count("$") % 2 == 0
        assert "[公式待核对]" not in content
        assert "\\frac" not in content


def test_shared_figure_is_copied_once_per_child(tmp_path):
    for url in FIGURES.values():
        (tmp_path / url.rsplit("/", 1)[-1]).write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 12)
    source = build_source()
    questions = build_split()
    run_pipeline(questions, source)
    result = {"pages": [
        {"page_index": FIRST_PAGE + index, "figures": [
            {"id": f"f{first}", "page_index": FIRST_PAGE + index,
             "bbox": [0.0, 0.0, 10.0, 10.0], "image_path": url}
        ]} for index, (first, url) in enumerate(FIGURES.items())
    ]}
    isolate_shared_pdf_figures(
        questions, result, output_dir=tmp_path, url_prefix="/static/uploads/tmp",
        register_asset=lambda path: None, check_cancelled=lambda: None)
    for first, last in GROUPS.items():
        original = questions[first - NUMBERS[0]]["content"]
        copy = questions[last - NUMBERS[0]]["content"]
        assert FIGURES[first] in original
        assert FIGURES[first] not in copy
        shared = [part for part in copy.split("](") if "pdf_figure_shared_" in part]
        assert len(shared) == 1
        filename = shared[0].split(")")[0].strip().rsplit("/", 1)[-1]
        assert (tmp_path / filename).is_file()


def test_a_second_run_changes_nothing():
    source = build_source()
    questions = build_split()
    run_pipeline(questions, source)
    snapshot = [question["content"] for question in questions]
    again = run_pipeline(questions, source)
    assert again["questions_updated"] == 0
    assert [question["content"] for question in questions] == snapshot
