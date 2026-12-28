"""Read-only paper planning against isolated databases and synthetic sources."""

from collections import Counter

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from qsmith.storage.database import Base, KnowledgePoint, Question, QuestionKnowledgePoint
from qsmith.papers.paper_selection import (
    MAX_CANDIDATES, assign_blueprint_scores, build_reference_context,
    collect_candidates, list_reference_exams, local_paper_agent_plan,
    parse_gaokao_source, parse_selection_request, resolve_blueprint_type_counts,
    resolve_local_agent_scopes, select_local_candidates,
    template_paper_blueprint, template_type_counts,
)
from qsmith.papers.paper_selection_ai import selection_summary


@pytest.fixture
def paper_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize("prompt,count", [("抽取19道高考题", 19), ("十九题", 19),
    ("抽取二十二道题", 22), ("五道函数单选题", 5), ("抽取30题", 30)])
def test_counts_preserve_both_digits(prompt, count):
    assert parse_selection_request({"prompt": prompt})["limit"] == count


@pytest.mark.parametrize("payload", [{"limit": True}, {"limit": "5"}, {"limit": 0},
    {"limit": 31}, {"prompt": "抽取100题"}, {"exclude_ids": [True]}, {"exclude_ids": [-1]},
    {"type_counts": {"single_choice": True}}, {"type_counts": {"single_choice": 31}}])
def test_invalid_limits_and_identifiers_are_rejected(payload):
    with pytest.raises(ValueError):
        parse_selection_request(payload)


def test_mixed_types_and_generic_choices_do_not_become_single_choice():
    request = parse_selection_request({"prompt": "8道单选、3道多选、3道填空、5道解答"})
    assert request["type_counts"] == {"single_choice": 8, "multi_choice": 3, "fill_in_blank": 3, "detailed_answer": 5}
    assert request["limit"] == 19 and request["question_type"] == ""
    request = parse_selection_request({"prompt": "5道函数选择题"})
    assert request["question_type"] == "" and request["question_types"] == ["single_choice", "multi_choice"]
    assert parse_selection_request({"prompt": "5道单选题"})["question_type"] == "single_choice"


def test_revision_is_not_repeated_question_intent_and_negation_is_not_positive_topic():
    assert parse_selection_request({"prompt": "高三复习，函数专题"})["review"] is False
    assert parse_selection_request({"prompt": "重做五道旧题"})["review"] is True
    assert parse_selection_request({"prompt": "函数专题，不要导数"})["topics"] == ["函数"]
    assert parse_selection_request({"prompt": "三角函数专项"})["topics"] == ["三角函数"]


def test_local_agent_negated_actions_do_not_become_changes_and_clear_filters():
    scopes = [
        {
            "id": "s001", "kind": "book", "label": "必修第三册",
            "compulsory": "必修第三册", "chapter": "", "chapter_index": 0,
        },
        {
            "id": "s002", "kind": "book", "label": "选择性必修第二册",
            "compulsory": "选择性必修第二册", "chapter": "", "chapter_index": 0,
        },
    ]
    current = [{"id": 1, "question_type": "single_choice"}]

    protected = local_paper_agent_plan("先不要重新组卷", scopes, current)
    assert protected["intent"] == "edit"
    assert protected["replace_current"] is False
    assert protected["add_count"] == 0

    no_add = local_paper_agent_plan("不要加3道题", scopes, current)
    assert no_add["add_count"] == 0
    assert resolve_local_agent_scopes(
        "组一份5道物理题，不要必修第三册", scopes,
    ) == []
    negated_scope = local_paper_agent_plan(
        "组一份5道物理题，不要必修第三册", scopes, [],
    )
    assert negated_scope["intent"] == "clarify"

    filtered_add = local_paper_agent_plan(
        "再加3道物理题，不要选择题", scopes, current,
    )
    assert filtered_add["add_count"] == 3
    assert filtered_add["excluded_question_types"] == [
        "single_choice", "multi_choice",
    ]
    cleared = local_paper_agent_plan(
        "帮我组一份2道，不限题型和难度", scopes, [],
    )
    assert cleared["clear_filters"] == ["question_type", "difficulty"]


def test_ap_exam_blueprint_uses_course_counts_without_inventing_single_multi_split():
    blueprint = template_paper_blueprint(
        "ap_exam", {"id": "ap_physics_c_em", "subject": "physics"},
        exam={"multiple_choice": 42, "free_response": 4},
    )
    plan = local_paper_agent_plan(
        "帮我组一份 AP 2027 仿真卷", [], [], default_limit=10,
        blueprint=blueprint,
    )

    assert blueprint == {
        "source": "ap_exam", "total_count": 46, "type_counts": {},
        "type_groups": {
            "choice": {"count": 42, "question_types": [
                "single_choice", "multi_choice",
            ]},
            "written": {"count": 4, "question_types": [
                "detailed_answer", "fill_in_blank",
            ]},
        },
    }
    assert plan["add_count"] == 46
    assert plan["type_counts"] == {}
    candidates = [
        type("Question", (), {"question_type": "single_choice"})()
        for _ in range(30)
    ] + [
        type("Question", (), {"question_type": "multi_choice"})()
        for _ in range(22)
    ] + [
        type("Question", (), {"question_type": "detailed_answer"})()
        for _ in range(4)
    ]
    assert template_type_counts(blueprint, candidates) == {
        "single_choice": 30, "multi_choice": 12, "detailed_answer": 4,
    }
    assert template_type_counts(
        blueprint, candidates,
        requested={"single_choice": 20, "multi_choice": 22, "detailed_answer": 4},
    ) == {"single_choice": 20, "multi_choice": 22, "detailed_answer": 4}
    assert template_type_counts(
        blueprint, candidates,
        requested={"single_choice": 20, "multi_choice": 20, "detailed_answer": 6},
    ) is None


def test_local_difficulty_planning_keeps_mixed_and_gradient_requests_unfiltered():
    plan = local_paper_agent_plan(
        "帮我组一套物理卷，从基础到综合逐步加难，并穿插易错题",
        [], [], default_limit=8,
    )

    assert plan["difficulty"] == ""


def test_selected_difficulty_distribution_is_reported_from_actual_question_labels():
    questions = [
        type("Question", (), {"question_type": "single_choice", "difficulty": "normal",
                               "knowledge_points": []})(),
        type("Question", (), {"question_type": "detailed_answer", "difficulty": "challenge",
                               "knowledge_points": []})(),
        type("Question", (), {"question_type": "detailed_answer", "difficulty": None,
                               "knowledge_points": []})(),
    ]
    summary = selection_summary(questions, requested=3, candidate_count=8)

    assert summary["difficulty_counts"] == {
        "normal": 1, "challenge": 1, "未标注": 1,
    }


def test_cn_physics_exam_and_province_blueprints_define_100_point_structures():
    physics_course = {"id": "cn_hs_physics", "subject": "physics"}
    standard = template_paper_blueprint("physics_exam", physics_course)
    assert standard["total_count"] == 15
    assert standard["total_score"] == 100
    assert standard["type_counts"] == {
        "single_choice": 7, "multi_choice": 3,
        "fill_in_blank": 2, "detailed_answer": 3,
    }
    assert sum(sum(v) for v in standard["scores_by_type"].values()) == 100

    shandong = template_paper_blueprint(
        "physics_exam", physics_course, province_group_id="group_shandong_2026",
    )
    assert shandong["total_count"] == 18
    assert shandong["total_score"] == 100
    assert shandong["type_counts"] == {
        "single_choice": 8, "multi_choice": 4,
        "fill_in_blank": 2, "detailed_answer": 4,
    }
    assert sum(sum(v) for v in shandong["scores_by_type"].values()) == 100

    northeast = template_paper_blueprint(
        "exam", physics_course, province_group_id="group_northeast_2026",
    )
    assert northeast["total_count"] == 15
    assert northeast["total_score"] == 100
    assert sum(sum(v) for v in northeast["scores_by_type"].values()) == 100

    northwest = template_paper_blueprint(
        "physics_exam", physics_course, province_group_id="group_northwest_2026",
    )
    assert northwest["total_count"] == 16
    assert northwest["total_score"] == 100
    assert sum(sum(v) for v in northwest["scores_by_type"].values()) == 100

    assert template_paper_blueprint("exam", physics_course) is None

    math_19 = template_paper_blueprint(
        "exam_19", {"id": "cn_hs_math", "subject": "math"},
    )
    assert math_19["total_count"] == 19
    assert math_19["total_score"] == 150
    assert math_19["type_counts"] == {
        "single_choice": 8, "multi_choice": 3,
        "fill_in_blank": 3, "detailed_answer": 5,
    }
    assert sum(sum(v) for v in math_19["scores_by_type"].values()) == 150


def test_blueprint_adaptive_fallback_and_score_allocation_preserve_full_score():
    blueprint = template_paper_blueprint(
        "physics_exam", {"id": "cn_hs_physics", "subject": "physics"},
    )
    candidates = [
        type("Question", (), {"id": i + 1, "question_type": "single_choice", "difficulty": "normal"})()
        for i in range(7)
    ] + [
        type("Question", (), {"id": 20 + i, "question_type": "multi_choice", "difficulty": "easy_error"})()
        for i in range(3)
    ] + [
        type("Question", (), {"id": 30, "question_type": "fill_in_blank", "difficulty": "normal"})()
    ] + [
        type("Question", (), {"id": 40 + i, "question_type": "detailed_answer", "difficulty": "challenge"})()
        for i in range(5)
    ]
    resolved, warnings = resolve_blueprint_type_counts(blueprint, candidates)
    assert resolved == {
        "single_choice": 7, "multi_choice": 3,
        "fill_in_blank": 1, "detailed_answer": 4,
    }
    assert warnings and "填空/实验题" in warnings[0]
    selected = candidates[:11] + candidates[11:15]
    scores = assign_blueprint_scores(selected, blueprint, full_rebuild=True)
    assert sum(scores) == 100
    assert all(score >= 1 for score in scores)


def test_local_selection_prioritizes_physics_experiment_fill_questions():
    ordinary = type("Question", (), {
        "id": 1, "question_type": "fill_in_blank", "usage_count": 0,
        "content": "求导体棒所受安培力大小。", "category_chapter": "安培力",
        "category_knowledge": "", "tags": "", "knowledge_points": [],
    })()
    experiment = type("Question", (), {
        "id": 2, "question_type": "fill_in_blank", "usage_count": 3,
        "content": "某同学用伏安法测量待测电阻阻值，记录电流表和电压表示数。",
        "category_chapter": "电路及其应用", "category_knowledge": "实验：导体电阻率的测量",
        "tags": "", "knowledge_points": [],
    })()
    selected = select_local_candidates(
        [ordinary, experiment], 1,
        type_counts={"fill_in_blank": 1}, prefer_experiment_fill=True,
    )
    assert [item.id for item in selected] == [2]


@pytest.mark.parametrize("source,key,number", [
    ("2024年新课标一卷 第19题", "2024:national_1", 19),
    ("2026年全国二卷 第1题", "2026:national_2", 1),
    ("2026新高考一卷", "2026:national_1", None),
    ("2023·全国甲卷·第1题", None, None),
    ("2025·浙江卷·第22题", "2025:浙江", 22),
    ("重庆市 2025 年普通高等学校统一招生考试 物理试卷", "2025:重庆物理", None),
    ("重庆市 2025 年普通高等学校招生全国统一考试 物理试卷（第12题）", "2025:重庆物理", 12),
    ("2025·重庆物理卷·第3题", "2025:重庆物理", 3),
])
def test_source_recognition_is_compact_and_groups_numbered_variants(source, key, number):
    result = parse_gaokao_source(source)
    assert (result["key"] if result else None) == key
    if result:
        assert result["number"] == number


@pytest.mark.parametrize("source", ["2026年全国一卷模拟 第1题", "2025新高考一卷改编第2题",
    "2026讲义专题 高考链接 2025年全国一卷第1题", "2026年全国一卷预测第1题",
    "2026年全国一卷 第1题 (改编)", "2026年第1题", "2025北京期末卷第1题",
    "重庆市 2025 年普通高等学校统一招生考试 物理模拟试卷",
    "重庆市 2025 年普通高等学校统一招生考试 物理试卷 改编",
    "重庆市 2025 年物理试卷"])
def test_simulated_or_embedded_sources_are_never_reference_papers(source):
    assert parse_gaokao_source(source) is None


def _add_exam(db, year, volume="一", counts=(8, 3, 3, 5), prefix="全国"):
    number = 0
    for kind, count in zip(("single_choice", "multi_choice", "fill_in_blank", "detailed_answer"), counts):
        for _ in range(count):
            number += 1
            db.add(Question(content=f"{year} {volume} 第{number}题 函数$f(x)$", question_type=kind,
                source=f"{year}年{prefix}{volume}卷 第{number}题", difficulty="challenge"))
    db.commit()


def test_references_use_latest_collected_years_and_keep_series_separate(paper_db):
    for year in (2022, 2023, 2024, 2025):
        _add_exam(paper_db, year)
    _add_exam(paper_db, 2025, "二", counts=(8, 4, 4, 6))
    paper_db.add(Question(content="散题", source="2025新高考一卷", question_type="single_choice"))
    paper_db.commit()
    profiles = list_reference_exams(paper_db)
    assert {item["year"] for item in profiles} == {2023, 2024, 2025}
    first = profiles[0]
    assert first["key"] == "2025:national_1" and first["question_count"] == 19 and first["complete"]
    assert first["type_counts"] == {"single_choice": 8, "multi_choice": 3, "fill_in_blank": 3, "detailed_answer": 5}
    assert [slot["number"] for slot in first["slots"]] == list(range(1, 20))
    assert [slot["question_type"] for slot in first["slots"]] == (["single_choice"]*8 + ["multi_choice"]*3 + ["fill_in_blank"]*3 + ["detailed_answer"]*5)
    assert first["slots"][0]["difficulty_label"] == "challenge"
    before = paper_db.query(Question).count()
    context = build_reference_context(paper_db)
    assert {item["series"] for item in context["references"]} == {"national_1"}
    assert [item["year"] for item in context["references"]] == [2025, 2024, 2023]
    assert all(len(item["samples"]) <= 5 for item in context["references"])
    assert paper_db.query(Question).count() == before and not paper_db.new and not paper_db.dirty
    with pytest.raises(ValueError):
        build_reference_context(paper_db, "missing")
    assert build_reference_context(paper_db, "none")["enabled"] is False


def test_province_first_official_physics_sources_become_reference_profiles(paper_db):
    for number in range(1, 4):
        paper_db.add(Question(
            content=f"物理题 {number}",
            source=f"重庆市 2025 年普通高等学校统一招生考试 物理试卷 第{number}题",
            question_type="single_choice",
        ))
    paper_db.commit()

    profiles = list_reference_exams(paper_db)
    assert len(profiles) == 1
    assert profiles[0]["key"] == "2025:重庆物理"
    assert profiles[0]["title"] == "2025年重庆物理卷"
    assert [slot["number"] for slot in profiles[0]["slots"]] == [1, 2, 3]


def test_partial_papers_are_labeled_and_only_main_points_are_counted(paper_db):
    paper_db.add_all([KnowledgePoint(code="main", name="函数", original_name="函数", source="test"), KnowledgePoint(code="aux", name="数形结合", original_name="数形结合", source="test")])
    question = Question(content="函数题", source="2026新高考一卷", question_type="single_choice", difficulty="challenge")
    paper_db.add(question)
    paper_db.flush()
    paper_db.add_all([QuestionKnowledgePoint(question_id=question.id, point_code="main", role="main"),
                      QuestionKnowledgePoint(question_id=question.id, point_code="aux", role="auxiliary")])
    paper_db.commit()
    profile = list_reference_exams(paper_db)[0]
    assert not profile["complete"] and profile["difficulty_labels"] == {"challenge": 1}
    assert profile["main_knowledge_counts"] == [{"code": "main", "name": "函数", "count": 1}]
    assert profile["slots"] == [{"number": None, "question_type": "single_choice",
        "difficulty_label": "challenge", "main_knowledge_points": [{"code": "main", "name": "函数"}]}]
    assert build_reference_context(paper_db)["warnings"]


def test_empty_reference_database_is_explicit(paper_db):
    assert list_reference_exams(paper_db) == []
    assert build_reference_context(paper_db)["warnings"]


def test_candidates_retrieve_topic_before_newest_bound_and_preserve_filters(paper_db):
    # The requested topic is deliberately older than 35 unrelated questions.
    relevant = Question(content="函数专题", source="旧", question_type="single_choice", category_knowledge="函数")
    paper_db.add(relevant)
    paper_db.flush()
    rid = relevant.id
    for number in range(150):
        paper_db.add(Question(content=f"无关题{number}", question_type="single_choice"))
    paper_db.add(Question(content="函数不在本次题型范围", question_type="detailed_answer"))
    paper_db.commit()
    query = paper_db.query(Question).filter(Question.question_type == "single_choice")
    candidates = collect_candidates(query, topics=["函数"])
    assert rid in {question.id for question in candidates}
    assert len(candidates) <= MAX_CANDIDATES
    assert all(question.question_type == "single_choice" for question in candidates)
    candidates = collect_candidates(query, excluded_ids=[rid], topics=["函数"])
    assert rid not in {question.id for question in candidates}


def test_candidate_hydration_is_stratified_and_bounded(paper_db):
    for kind in ("single_choice", "multi_choice", "fill_in_blank", "detailed_answer"):
        for number in range(80):
            paper_db.add(Question(content=f"{kind}-{number}", question_type=kind))
    paper_db.commit()
    candidates = collect_candidates(paper_db.query(Question))
    assert len(candidates) == MAX_CANDIDATES
    assert set(Counter(question.question_type for question in candidates).values()) == {30}


def test_local_selection_deduplicates_and_honors_quotas(paper_db):
    for content, kind in [("函数题", "single_choice"), ("函数题", "single_choice"),
        ("函数填空", "fill_in_blank"), ("另一道函数", "single_choice"), ("函数解答", "detailed_answer")]:
        paper_db.add(Question(content=content, question_type=kind))
    paper_db.commit()
    candidates = collect_candidates(paper_db.query(Question))
    chosen = select_local_candidates(candidates, 4, topics=["函数"],
        type_counts={"single_choice": 2, "fill_in_blank": 2})
    assert len(chosen) == 3
    assert Counter(question.question_type for question in chosen) == {"single_choice": 2, "fill_in_blank": 1}
    assert len({question.content for question in chosen}) == 3


def test_reference_question_number_is_not_a_requested_total():
    assert parse_selection_request({"prompt": "参考第19题的风格", "limit": 5})["limit"] == 5


def test_different_paper_formats_do_not_share_a_reference_context(paper_db):
    _add_exam(paper_db, 2026)
    _add_exam(paper_db, 2025)
    _add_exam(paper_db, 2024, counts=(8, 4, 4, 6))
    context = build_reference_context(paper_db)
    assert [item["year"] for item in context["references"]] == [2026, 2025]


def test_missing_topic_never_fills_from_unrelated_questions(paper_db):
    paper_db.add(Question(content="集合题", question_type="single_choice"))
    paper_db.commit()
    assert collect_candidates(paper_db.query(Question), topics=["函数"]) == []


def test_separate_legacy_diagrams_distinguish_identically_worded_questions(paper_db):
    first = Question(content="如图求面积", question_type="single_choice")
    second = Question(content="如图求面积", question_type="single_choice")
    first.image_paths = ["/static/uploads/first.png"]
    second.image_paths = ["/static/uploads/second.png"]
    paper_db.add_all([first, second])
    paper_db.commit()
    candidates = collect_candidates(paper_db.query(Question))
    assert len(select_local_candidates(candidates, 2)) == 2


def test_reference_slots_bound_each_main_knowledge_list(paper_db):
    question = Question(content="综合题", source="2026年全国一卷 第19题", question_type="detailed_answer")
    paper_db.add(question)
    paper_db.flush()
    for index in range(15):
        code = f"point{index}"
        paper_db.add(KnowledgePoint(code=code, name=code, original_name=code, source="test"))
        paper_db.flush()
        paper_db.add(QuestionKnowledgePoint(question_id=question.id, point_code=code, role="main", position=index))
    paper_db.commit()
    slots = build_reference_context(paper_db)["references"][0]["slots"]
    assert slots[0]["number"] == 19 and len(slots[0]["main_knowledge_points"]) == 12


@pytest.mark.parametrize("prompt,positive,excluded", [
    ("选5道单选题，不要解答题", "single_choice", ["detailed_answer"]),
    ("选5道题，不选做过的，不要解答题", "", ["detailed_answer"]),
    ("选5道题，排除填空题", "", ["fill_in_blank"]),
    ("选5道选择题，不含多选题", "single_choice", ["multi_choice"]),
    ("选5道题，不考单选和多选", "", ["single_choice", "multi_choice"]),
    ("选5道题，不要选择题", "", ["single_choice", "multi_choice"]),
    ("选5道单项选择题", "single_choice", []),
    ("不选题型为解答题", "detailed_answer", []),
])
def test_explicit_negative_types_are_not_positive_type_requests(prompt, positive, excluded):
    request = parse_selection_request({"prompt": prompt})
    assert request["question_type"] == positive
    assert request["excluded_question_types"] == excluded


@pytest.mark.parametrize("prompt", ["不要旧题", "不选做过的题", "排除已用过的", "不含考过的题", "不考旧题", "不要再重做旧题", "不要已经做过的题"])
def test_explicit_negative_review_never_prioritizes_used_questions(prompt):
    assert parse_selection_request({"prompt": prompt})["review"] is False


def test_independent_function_and_trigonometry_requests_both_survive():
    assert parse_selection_request({"prompt": "函数与三角函数专项"})["topics"] == ["函数", "三角函数"]
    assert parse_selection_request({"prompt": "函数专题，不要三角函数"})["topics"] == ["函数"]
    assert parse_selection_request({"prompt": "不要函数和导数"})["topics"] == []
    assert parse_selection_request({"prompt": "不要三角函数"})["topics"] == []


def test_negative_per_type_count_does_not_override_positive_total():
    request = parse_selection_request({"prompt": "选5道单选题，不要3道多选题"})
    assert request["limit"] == 5 and not request["type_counts"]


def test_weighted_candidate_budgets_cover_large_custom_type_quota(paper_db):
    counts = {"major": 19, **{f"custom_{index}": 1 for index in range(11)}}
    for kind in counts:
        for number in range(85):
            paper_db.add(Question(content=f"{kind}-{number}", question_type=kind))
    paper_db.commit()
    candidates = collect_candidates(paper_db.query(Question), type_counts=counts)
    actual = Counter(question.question_type for question in candidates)
    assert len(candidates) <= MAX_CANDIDATES
    assert all(actual[kind] >= required for kind, required in counts.items())
    chosen = select_local_candidates(candidates, 30, type_counts=counts)
    assert Counter(question.question_type for question in chosen) == counts
