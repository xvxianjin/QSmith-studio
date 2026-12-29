"""AP 2027 and physics paper templates are enforced before export."""

import pytest
import zipfile
from io import BytesIO

from qsmith.curriculum.courses import get_course
from qsmith.app import LOCAL_TOKEN
from qsmith.papers.paper_exam_profile import PaperStructureError, validate_paper_structure
from qsmith.rendering.paper_latex_export import build_latex_document
from qsmith.questions.question_types import PAPER_TYPE_ORDER, paper_type_order
from qsmith.rendering.word_export_helper import build_word_document
from qsmith.storage.database import Question


def _items(choice=42, written=4, choice_score=10, written_score=105):
    return (
        [{"question_type": "single_choice", "score": choice_score}] * choice
        + [{"question_type": "detailed_answer", "score": written_score}] * written
    )


@pytest.mark.parametrize("course_id,curriculum_id", [
    ("ap_physics_c_mechanics", "ap_c_mechanics"),
    ("ap_physics_c_em", "ap_c_em"),
])
def test_ap_2027_requires_42_choice_and_4_free_response(course_id, curriculum_id):
    course = get_course(course_id)
    profile = validate_paper_structure(
        course, curriculum_id, "ap_exam", _items(),
    )
    assert profile["exam_year"] == 2027
    assert profile["multiple_choice"] == 42
    assert profile["free_response"] == 4
    assert profile["section_scores"] == {
        "multiple_choice": 420, "free_response": 420,
    }

    with pytest.raises(PaperStructureError, match="42 道选择题"):
        validate_paper_structure(
            course, curriculum_id, "ap_exam", _items(choice=41),
        )
    with pytest.raises(PaperStructureError, match="50%"):
        validate_paper_structure(
            course, curriculum_id, "ap_exam",
            _items(choice_score=1, written_score=9),
        )
    with pytest.raises(PaperStructureError, match="大于 0"):
        validate_paper_structure(
            course, curriculum_id, "ap_exam",
            _items(choice_score=0, written_score=0),
        )
    with pytest.raises(PaperStructureError, match="AP 2027"):
        validate_paper_structure(
            course, curriculum_id, "exam", _items(),
        )


@pytest.mark.parametrize("course_id,curriculum_id", [
    ("ap_physics_c_mechanics", "ap_c_mechanics"),
    ("ap_physics_c_em", "ap_c_em"),
])
def test_ap_practice_allows_topic_paper_without_exam_structure(
    course_id, curriculum_id,
):
    course = get_course(course_id)
    topic_items = [
        {"question_type": "single_choice", "score": 5},
        {"question_type": "experiment_analysis", "score": 8},
    ]
    profile = validate_paper_structure(
        course, curriculum_id, "ap_practice", topic_items,
    )
    assert profile == {"kind": "ap_physics", "paper_type": "ap_practice"}

    questions = [
        {
            "question": {
                "id": 1, "content": "专题选择题题干",
                "question_type": "single_choice", "course_id": course_id,
            },
            "score": 5,
        },
        {
            "question": {
                "id": 2, "content": "专题实验题题干",
                "question_type": "experiment_analysis", "course_id": course_id,
            },
            "score": 8,
        },
    ]
    tex = build_latex_document(
        "AP 专题", "", "ap_practice", questions,
        subject="AP Physics C: Mechanics",
    )
    assert r"\subject{AP Physics C: Mechanics}" in tex
    assert "Section I: Multiple Choice" not in tex
    assert "Section II: Free Response" not in tex
    assert "考试用时" not in tex
    assert "选择题：本题共" not in tex
    assert "Questions (" in tex

    docx, diagnostics = build_word_document(
        "AP 专题", "", "ap_practice", questions,
        subject="AP Physics C: Mechanics",
    )
    with zipfile.ZipFile(BytesIO(docx)) as package:
        xml = package.read("word/document.xml").decode("utf-8")
    assert "AP Physics C: Mechanics" in xml
    assert "Section I: Multiple Choice" not in xml
    assert "Section II: Free Response" not in xml
    assert "选择题：本题共" not in xml
    assert "Questions (" in xml
    assert diagnostics["answer_card_omitted"] is False


def test_ap_practice_is_rejected_for_math_and_domestic_physics():
    with pytest.raises(PaperStructureError, match="数学试卷"):
        validate_paper_structure(
            get_course("cn_hs_math"), "A", "ap_practice",
            [{"question_type": "single_choice", "score": 5}],
        )
    with pytest.raises(PaperStructureError, match="国内物理"):
        validate_paper_structure(
            get_course("cn_hs_physics"), "cn_physics_renjiao_2019",
            "ap_practice", [{"question_type": "single_choice", "score": 5}],
        )


def test_ap_practice_keeps_teacher_section_order():
    order = ["experiment_analysis", "single_choice"]
    assert paper_type_order(
        order, "ap_practice", [], order,
    )[:2] == order


def test_ap_practice_topic_paper_saves_without_full_exam_structure(
    client, db_session,
):
    questions = [
        Question(
            content=f"AP 专题题 {index}",
            question_type="single_choice",
            course_id="ap_physics_c_mechanics",
            subject="physics",
        )
        for index in range(3)
    ]
    db_session.add_all(questions)
    db_session.commit()
    saved = client.post(
        "/api/paper/save",
        headers={"X-Local-Token": LOCAL_TOKEN},
        json={
            "title": "AP 力学专题练习",
            "paper_type": "ap_practice",
            "course_id": "ap_physics_c_mechanics",
            "curriculum_id": "ap_c_mechanics",
            "metadata": {"subject_label": "AP Physics C: Mechanics"},
            "questions": [
                {"id": question.id, "score": 5} for question in questions
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    detail = client.get(f"/api/papers/{saved.json()['paper_id']}").json()["data"]
    assert detail["paper_type"] == "ap_practice"
    assert detail["subject_label"] == "AP Physics C: Mechanics"
    assert len(detail["questions"]) == 3


@pytest.mark.parametrize("course_id, paper_type, expected", [
    ("cn_hs_math", "exam", "数学"),
    ("cn_hs_physics", "physics_exam", "物理"),
    ("ap_physics_c_mechanics", "ap_exam", "Physics"),
    ("ap_physics_c_em", "ap_practice", "Physics"),
])
def test_default_export_subject(course_id, paper_type, expected):
    from qsmith.app.routes.rendering import _paper_subject

    assert _paper_subject({"paper_type": paper_type}, get_course(course_id)) == expected


def test_ap_practice_export_uses_subject_label(client, db_session):
    question = Question(
        content="AP 专题导出题",
        question_type="single_choice",
        course_id="ap_physics_c_mechanics",
        subject="physics",
    )
    db_session.add(question)
    db_session.commit()
    response = client.post(
        "/api/paper/export/tex",
        headers={"X-Local-Token": LOCAL_TOKEN},
        json={
            "title": "AP 磁学专题练习",
            "paper_type": "ap_practice",
            "course_id": "ap_physics_c_mechanics",
            "curriculum_id": "ap_c_mechanics",
            "metadata": {"subject_label": "AP Physics C: E&M"},
            "questions": [{"id": question.id, "score": 5}],
        },
    )
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        tex_outputs = [
            archive.read(name).decode("utf-8")
            for name in ("试卷正文.tex", "参考答案与解析.tex")
        ]
    for tex in tex_outputs:
        assert r"\subject{AP Physics C: E\&M}" in tex
        assert r"\newcommand{\qsmithPaperSubject}{AP Physics C: E\&M}" in tex
        assert r"page/foot-content={\qsmithPaperSubject\quad Page ; of ;}" in tex
        assert "Section I: Multiple Choice" not in tex
        assert "Section II: Free Response" not in tex


@pytest.mark.parametrize("label", ["数学", "物理", "力学;电磁学", ""])
def test_paper_footer_preserves_subject_and_page_fields(label):
    source = build_latex_document("测试", "", "quiz", [], subject=label)
    assert rf"\newcommand{{\qsmithPaperSubject}}{{{label}}}" in source
    prefix = r"\qsmithPaperSubject\quad " if label else ""
    assert rf"page/foot-content={{{prefix}第;页（共;页）}}" in source


def test_subject_label_roundtrip_and_validation(client, db_session):
    question = Question(
        content="科目名称保存验证", question_type="single_choice", difficulty="easy",
    )
    db_session.add(question)
    db_session.commit()
    headers = {"X-Local-Token": LOCAL_TOKEN}
    base_payload = {
        "title": "科目名称保存验证",
        "paper_type": "exam",
        "questions": [{"id": question.id, "score": 5}],
    }

    saved = client.post(
        "/api/paper/save",
        headers=headers,
        json={**base_payload, "metadata": {"subject_label": "  高等数学  "}},
    )
    assert saved.status_code == 200, saved.text
    detail = client.get(f"/api/papers/{saved.json()['paper_id']}").json()["data"]
    assert detail["subject_label"] == "高等数学"

    hidden = client.post(
        "/api/paper/save",
        headers=headers,
        json={**base_payload, "metadata": {"subject_label": ""}},
    )
    assert hidden.status_code == 200, hidden.text
    hidden_detail = client.get(
        f"/api/papers/{hidden.json()['paper_id']}",
    ).json()["data"]
    assert hidden_detail["subject_label"] == ""

    rejected = client.post(
        "/api/paper/save",
        headers=headers,
        json={**base_payload, "metadata": {"subject_label": "科" * 41}},
    )
    assert rejected.status_code == 400
    assert "40" in rejected.json()["message"]


def test_domestic_physics_uses_group_and_rejects_math_exam_template():
    course = get_course("cn_hs_physics")
    profile = validate_paper_structure(
        course, "cn_physics_renjiao_2019", "physics_exam",
        [{"question_type": "single_choice", "score": 4}],
    )
    assert profile["kind"] == "cn_physics"

    grouped = validate_paper_structure(
        course, "cn_physics_renjiao_2019", "physics_exam",
        [{"question_type": "single_choice", "score": 4}],
        {"province_group_id": "group_shanghai_2026"},
    )
    assert grouped["province_group_id"] == "group_shanghai_2026"
    assert grouped["exam_profile_id"] == "cn_physics_shanghai_2026"

    with pytest.raises(PaperStructureError, match="19 题"):
        validate_paper_structure(
            course, "cn_physics_renjiao_2019", "exam_19",
            [{"question_type": "single_choice", "score": 4}],
        )
    with pytest.raises(PaperStructureError, match="不存在"):
        validate_paper_structure(
            course, "cn_physics_renjiao_2019", "physics_exam",
            [{"question_type": "single_choice", "score": 4}],
            {"province_group_id": "missing_group"},
        )


def test_physics_paper_latex_has_two_ap_sections():
    questions = [
        {
            "question": {
                "id": 1, "content": "选择题题干", "question_type": "single_choice",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 1,
        },
        {
            "question": {
                "id": 2, "content": "自由作答题干",
                "question_type": "detailed_answer",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 10,
        },
    ]
    source = build_latex_document(
        "AP 测试卷", "", "ap_exam", questions, subject="物理",
    )
    assert "Section I: Multiple Choice" in source
    assert "Section II: Free Response" in source
    assert r"\subject{物理}" in source
    assert "180 minutes" in source
    assert "选择题：本题共" not in source


def test_physics_word_export_has_two_ap_sections():
    questions = [
        {
            "question": {
                "id": 1, "content": "选择题题干", "question_type": "single_choice",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 1,
        },
        {
            "question": {
                "id": 2, "content": "自由作答题干",
                "question_type": "detailed_answer",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 10,
        },
    ]
    document, diagnostics = build_word_document(
        "AP 测试卷", "", "ap_exam", questions, subject="物理",
    )
    with zipfile.ZipFile(BytesIO(document)) as package:
        xml = package.read("word/document.xml").decode("utf-8")
    assert "Section I: Multiple Choice" in xml
    assert "Section II: Free Response" in xml
    assert "Multiple Choice Questions" in xml
    assert "选择题：本题共" not in xml
    assert diagnostics["answer_card_omitted"] is False


def test_ap_exam_ignores_saved_section_order_that_reverses_sections():
    reversed_order = ["detailed_answer", "single_choice"]
    assert paper_type_order(
        reversed_order, "ap_exam", [], reversed_order,
    ) == list(PAPER_TYPE_ORDER)

    questions = [
        {
            "question": {
                "id": 2, "content": "自由作答题干",
                "question_type": "detailed_answer",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 10,
        },
        {
            "question": {
                "id": 1, "content": "选择题题干",
                "question_type": "single_choice",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 1,
        },
    ]
    source = build_latex_document(
        "AP 测试卷", "", "ap_exam", questions, subject="物理",
        section_order=reversed_order,
    )
    assert source.index("Section I: Multiple Choice") < source.index(
        "Section II: Free Response"
    )


def test_ap_exam_keeps_custom_written_type_in_section_two():
    questions = [
        {
            "question": {
                "id": 1, "content": "选择题题干", "question_type": "single_choice",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 1,
        },
        {
            "question": {
                "id": 2, "content": "实验分析题干",
                "question_type": "experiment_analysis",
                "course_id": "ap_physics_c_mechanics",
            },
            "score": 9,
        },
    ]
    source = build_latex_document(
        "AP 测试卷", "", "ap_exam", questions, subject="物理",
        section_order=["experiment_analysis", "single_choice"],
    )
    assert "实验分析题干" in source
    assert source.index("Section I: Multiple Choice") < source.index(
        "Section II: Free Response"
    )
    assert source.index("Section II: Free Response") < source.index("实验分析题干")
