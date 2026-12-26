import json

import pytest

from qsmith.papers.paper_selection_ai import (
    blueprint_arbitration_payload,
    parse_blueprint_arbitration,
)


def _card(qid, stem):
    return {
        "id": qid, "question_type": "single_choice",
        "complexity": {"tier": 2}, "roles": ["routine"],
        "topics": [{"name": "函数"}], "stem_brief": stem,
    }


def _body(value):
    return {"choices": [{"message": {"content": json.dumps(value, ensure_ascii=False)}}]}


def test_blueprint_arbitration_is_slot_bounded_and_checks_only_offered_ids():
    blueprint = {"title": "单选小测"}
    solution = {"items": [{
        "slot_index": 0, "question_id": 10, "alternatives": [11, 12],
        "section_label": "单选题", "question_type": "single_choice", "target_tier": 2,
    }]}
    payload = blueprint_arbitration_payload(
        blueprint, solution, [_card(10, "题甲"), _card(11, "题乙"), _card(12, "题丙")],
    )
    assert [choice["id"] for choice in payload["slots"][0]["choices"]] == [10, 11, 12]
    parsed = parse_blueprint_arbitration(
        _body({"items": [
            {"slot_index": 0, "question_id": 999},
            {"slot_index": 0, "question_id": 11},
        ]}), payload,
    )
    assert parsed == [{"slot_index": 0, "question_id": 11}]


def test_blueprint_arbitration_rejects_payload_and_candidate_budget_overflow():
    blueprint = {"title": "卷"}
    solution = {"items": [{
        "slot_index": index, "question_id": index + 1,
        "alternatives": [index + 1000, index + 2000],
        "section_label": "题", "question_type": "single_choice", "target_tier": 2,
    } for index in range(70)]}
    cards = [_card(qid, "题") for item in solution["items"]
             for qid in [item["question_id"], *item["alternatives"]]]
    with pytest.raises(ValueError, match="候选数量"):
        blueprint_arbitration_payload(blueprint, solution, cards)

