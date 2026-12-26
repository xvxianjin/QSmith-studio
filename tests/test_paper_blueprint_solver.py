"""Pure blueprint and offline solver contracts."""

import pytest

from qsmith.papers.paper_assembly import assemble_cards, card_to_candidate
from qsmith.papers.paper_blueprint import get_blueprint, list_blueprints, blueprint_slots
from qsmith.papers.paper_solver import solve_paper


def _card(qid, kind="single_choice", tier=2, roles=("routine",), topics=("functions",),
          group="", stem=None, usage=0):
    return {
        "id": qid,
        "question_type": kind,
        "complexity": {"tier": tier},
        "roles": list(roles),
        "topics": [{"id": topic} for topic in topics],
        "main_points": [{"code": f"p{qid}"}],
        "aux_points": [],
        "structure": {
            "association_group_id": group,
            "content_key": stem or f"stem:{qid}",
            "usage_count": usage,
        },
    }


def test_builtin_blueprints_cover_four_courses_and_ap_shape():
    assert {item["course_id"] for item in list_blueprints()} == {
        "cn_hs_math", "cn_hs_physics", "ap_physics_c_mechanics", "ap_physics_c_em",
    }
    ap = get_blueprint("ap_physics_c_mechanics_exam_2027")
    slots = blueprint_slots(ap)
    assert len(slots) == 46
    assert [slot["question_type"] for slot in slots[:42]] == ["single_choice"] * 42
    assert [slot["question_type"] for slot in slots[42:]] == ["detailed_answer"] * 4


def test_solver_honors_hard_constraints_and_reports_shortfalls():
    blueprint = {
        "id": "test",
        "sections": [{
            "label": "选择题", "question_type": "single_choice", "score": 1,
            "slots": [{"target_tier": 1, "required_roles": []},
                      {"target_tier": 2, "required_roles": ["pitfall"]}],
        }],
        "role_minimums": {"pitfall": 1}, "max_per_topic": 1,
    }
    cards = [
        _card(1, tier=1, topics=("a",), group="g", stem="same"),
        _card(2, tier=2, roles=("pitfall",), topics=("b",), group="g", stem="other"),
        _card(3, tier=2, roles=("pitfall",), topics=("c",), stem="fallback"),
    ]
    result = solve_paper(blueprint, [card_to_candidate(card) for card in cards])
    assert result["diagnostics"]["filled"] == 2
    assert set(result["selected_ids"]) == {2, 3}
    assert 1 not in result["selected_ids"]
    assert result["diagnostics"]["role_shortfalls"] == {}
    assert result["items"][0]["alternatives"] == []


def test_card_assembly_excludes_ids_and_keeps_compact_candidate_contract():
    result = assemble_cards(
        "cn_hs_math_regular_final",
        [_card(index, tier=1 if index < 5 else 2) for index in range(1, 25)],
        excluded_ids=[1, 2],
    )
    assert result["excluded_ids"] == [1, 2]
    assert 1 not in result["solution"]["selected_ids"]
    assert "answer_markdown" not in card_to_candidate(_card(3))


def test_custom_blueprint_is_bounded_and_course_scoped():
    blueprint = {
        "id": "custom_teacher_recipe",
        "course_id": "cn_hs_math",
        "title": "教师自定义周测",
        "paper_type": "exam_19",
        "sections": [{
            "question_type": "single_choice", "label": "单选题", "score": 5,
            "slots": [{"target_tier": 2, "required_roles": ["routine"]}],
        }],
        "role_minimums": {"routine": 1},
        "max_per_topic": 2,
    }
    normalized = get_blueprint(blueprint, course_id="cn_hs_math")
    assert blueprint_slots(normalized)[0]["required_roles"] == ["routine"]
    assert normalized is not blueprint
    with pytest.raises(ValueError, match="课程不一致"):
        get_blueprint(blueprint, course_id="cn_hs_physics")
    invalid = {**blueprint, "sections": [{**blueprint["sections"][0],
        "slots": [{"target_tier": 5, "required_roles": []}]}]}
    with pytest.raises(ValueError, match="目标复杂度"):
        get_blueprint(invalid, course_id="cn_hs_math")
