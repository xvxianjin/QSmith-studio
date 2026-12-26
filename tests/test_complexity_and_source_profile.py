"""Pure unit tests for L∞+L1 structural complexity, roles, and source provenance."""

from __future__ import annotations

import pytest

from qsmith.questions.complexity import (
    compute_complexity_tier,
    compute_synthesis_span,
    derive_effective_profile_signals,
    mask_to_roles,
    normalize_complexity_source,
    normalize_complexity_tier,
    normalize_pedagogical_roles,
    normalize_rubric,
    roles_to_mask,
)
from qsmith.questions.source_profile import parse_source_profile


def test_l_inf_plus_l1_tier_mapping_handles_single_axis_extremes():
    assert compute_complexity_tier({
        "reasoning_depth": 0, "calc_load": 0, "synthesis_span": 0, "condition_opacity": 0,
    }) == 1
    assert compute_complexity_tier({
        "reasoning_depth": 1, "calc_load": 0, "synthesis_span": 0, "condition_opacity": 0,
    }) == 1
    assert compute_complexity_tier({
        "reasoning_depth": 1, "calc_load": 1, "synthesis_span": 0, "condition_opacity": 0,
    }) == 2
    assert compute_complexity_tier({
        "reasoning_depth": 1, "calc_load": 1, "synthesis_span": 1, "condition_opacity": 0,
    }) == 2
    # Brutal calculation monster with low synthesis must floor at T3, never T2.
    assert compute_complexity_tier({
        "reasoning_depth": 1, "calc_load": 2, "synthesis_span": 0, "condition_opacity": 0,
    }) == 3
    # Short conceptual genius trap with zero calculation must floor at T3, never T2.
    assert compute_complexity_tier({
        "reasoning_depth": 1, "calc_load": 0, "synthesis_span": 0, "condition_opacity": 2,
    }) == 3
    assert compute_complexity_tier({
        "reasoning_depth": 2, "calc_load": 1, "synthesis_span": 1, "condition_opacity": 1,
    }) == 3
    assert compute_complexity_tier({
        "reasoning_depth": 2, "calc_load": 2, "synthesis_span": 1, "condition_opacity": 0,
    }) == 4
    assert compute_complexity_tier({
        "reasoning_depth": 2, "calc_load": 2, "synthesis_span": 1, "condition_opacity": 1,
    }) == 4


def test_easy_error_never_maps_to_difficulty_tier_and_lifts_pitfall_role():
    signals = derive_effective_profile_signals(
        explicit_tier=None,
        explicit_source="unknown",
        rubric={},
        explicit_roles=[],
        legacy_difficulty="easy_error",
        source_profile=parse_source_profile(""),
        synthesis_span=0,
        has_pitfall_facet=False,
        is_experiment_question=False,
        has_answer=True,
        course_id="cn_hs_math",
    )
    assert signals["effective_tier"] is None
    assert signals["effective_tier_source"] == "unknown"
    assert "pitfall" in signals["effective_roles"]
    assert "routine" not in signals["effective_roles"]


def test_stem_only_tail_rubric_lifts_minimum_tier_and_manual_always_wins():
    tail_source = parse_source_profile("2024年新课标Ⅰ卷·第8题", course_id="cn_hs_math", question_type="single_choice")
    assert tail_source["source_slot_band"] == "tail"
    assert tail_source["source_tier"] == "national"

    lifted = derive_effective_profile_signals(
        explicit_tier=None,
        explicit_source="rubric_ai",
        rubric={"reasoning_depth": 1, "calc_load": 0, "synthesis_span": 0, "condition_opacity": 0, "basis": "stem_only"},
        explicit_roles=[],
        legacy_difficulty="normal",
        source_profile=tail_source,
        synthesis_span=0,
        has_pitfall_facet=False,
        is_experiment_question=False,
        has_answer=False,
        course_id="cn_hs_math",
    )
    assert lifted["effective_tier"] == 3
    assert lifted["effective_tier_source"] == "rubric_ai"

    manual = derive_effective_profile_signals(
        explicit_tier=2,
        explicit_source="manual",
        rubric={"reasoning_depth": 2, "calc_load": 2, "synthesis_span": 2, "condition_opacity": 2},
        explicit_roles=["routine", "pitfall"],
        legacy_difficulty="qiangji",
        source_profile=tail_source,
        synthesis_span=2,
        has_pitfall_facet=True,
        is_experiment_question=False,
        has_answer=True,
        course_id="cn_hs_math",
    )
    assert manual["effective_tier"] == 2
    assert manual["effective_tier_source"] == "manual"
    assert manual["effective_roles"] == ["routine", "pitfall"]


def test_cn_math_and_physics_source_parser_covers_provinces_finals_alliances_and_adapted():
    cases = [
        ("2024·全国甲卷·T12", "cn_hs_math", "single_choice", "gaokao", "national", 12, "tail", False),
        ("2024·全国乙卷·第15题", "cn_hs_math", "fill_in_blank", "gaokao", "national", 15, "tail", False),
        ("2025·湖南长郡中学高一上期末·第8题", "cn_hs_math", "single_choice", "final_exam", "municipal_key", 8, "tail", False),
        ("2025·T8联考·第19题", "cn_hs_math", "detailed_answer", "joint_exam", "provincial", 19, "tail", False),
        ("2024·九省联考·第14题", "cn_hs_math", "fill_in_blank", "joint_exam", "provincial", 14, "tail", False),
        ("2025·浙江名校协作体高二期中·第4题", "cn_hs_math", "single_choice", "midterm_exam", "provincial", 4, "entry", False),
        ("2023·四川成都高三一模·第18题改编", "cn_hs_math", "detailed_answer", "mock_exam", "municipal_key", 18, "tail", True),
        ("2025·西藏高考物理·第13题", "cn_hs_physics", "detailed_answer", "gaokao", "provincial", 13, "entry", False),
        ("2024·新疆高一期末·第7题", "cn_hs_physics", "single_choice", "final_exam", "school", 7, "tail", False),
        ("必刷题·必修一·第3题", "cn_hs_math", "single_choice", "workbook", "workbook", 3, "unknown", False),
    ]
    for source, cid, qtype, kind, tier, item_no, slot, adapted in cases:
        parsed = parse_source_profile(source, course_id=cid, question_type=qtype)
        assert parsed["source_exam_kind"] == kind, source
        assert parsed["source_tier"] == tier, source
        assert parsed["source_item_no"] == item_no, source
        assert parsed["source_slot_band"] == slot, source
        assert parsed["source_adapted"] is adapted, source

    custom = parse_source_profile("2025·某实验高级中学期末·第6题", custom_key_schools=("某实验高级中学",))
    assert custom["source_tier"] == "municipal_key"


def test_ap_physics_c_source_parser_and_frq_slot_guard():
    mech_mcq = parse_source_profile(
        "2024 College Board AP Physics C: Mechanics MCQ #38",
        course_id="ap_physics_c_mechanics",
        question_type="single_choice",
    )
    assert mech_mcq["source_exam_kind"] == "ap_official"
    assert mech_mcq["source_tier"] == "national"
    assert mech_mcq["source_item_no"] == 38
    assert mech_mcq["source_slot_band"] == "tail"

    # 2027 CED FRQs 1-4 represent distinct practice types, not monotonic difficulty.
    em_frq = parse_source_profile(
        "2025 AP Physics C: E&M FRQ 4",
        course_id="ap_physics_c_em",
        question_type="detailed_answer",
    )
    assert em_frq["source_exam_kind"] == "ap_official"
    assert em_frq["source_tier"] == "national"
    assert em_frq["source_item_no"] == 4
    assert em_frq["source_slot_band"] == "unknown"

    ap_mock = parse_source_profile(
        "AP Classroom Progress Check Unit 11 MCQ 5",
        course_id="ap_physics_c_em",
        question_type="single_choice",
    )
    assert ap_mock["source_exam_kind"] == "mock_exam"
    assert ap_mock["source_tier"] == "provincial"
    assert ap_mock["source_slot_band"] == "entry"

    ap_book = parse_source_profile(
        "Barron's AP Physics C Chapter 3 Practice #12",
        course_id="ap_physics_c_mechanics",
        question_type="single_choice",
    )
    assert ap_book["source_exam_kind"] == "workbook"
    assert ap_book["source_tier"] == "workbook"


def test_validation_and_role_bitmask_roundtrip():
    assert normalize_complexity_tier("3") == 3
    assert normalize_complexity_tier("") is None
    with pytest.raises(ValueError):
        normalize_complexity_tier(5)
    assert normalize_complexity_source("MANUAL") == "manual"
    with pytest.raises(ValueError):
        normalize_complexity_source("legacy_mapped")
    assert normalize_rubric('{"reasoning_depth": 2, "basis": "with_answer"}')["reasoning_depth"] == 2
    roles = normalize_pedagogical_roles(["synthesis", "pitfall", "experiment"], course_id="cn_hs_math")
    assert roles == ["pitfall", "synthesis"]
    phys_roles = normalize_pedagogical_roles(["experiment", "pitfall"], course_id="cn_hs_physics")
    assert mask_to_roles(roles_to_mask(phys_roles)) == ["pitfall", "experiment"]
    assert compute_synthesis_span(main_chapters={"A", "B"}, total_points=2, subquestion_count=1) == 2
