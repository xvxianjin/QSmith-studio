"""Synthetic annotation validation without app initialization, files or models."""

import copy

import pytest

from qsmith.ai.math_annotation import build_math_annotation_prompt, normalize_math_annotation
from qsmith.questions.complexity import compute_complexity_tier


CONTENT = "已知函数定义域为实数集，求函数的最小值。"
ANSWER = "利用配方法化简，得到最小值为1。"
RUBRIC = {"reasoning_depth": 1, "calc_load": 1, "synthesis_span": 0,
          "condition_opacity": 0, "basis": "with_answer"}


def facet(kind="condition", source="content", quote="定义域为实数集", text="定义域是实数集"):
    return {"facet_type": kind, "content": text, "evidence_source": source,
            "evidence_quote": quote, "confidence": None}


def normalize(payload, **kwargs):
    return normalize_math_annotation(payload, **{
        "content": CONTENT, "answer_markdown": ANSWER,
        "review_markdown": "评析：利用配方法得到结论。",
        "image_evidence_status": "not_required", **kwargs,
    })


def test_prompt_extends_same_json_and_uses_actual_image_status():
    prompt = build_math_annotation_prompt(image_evidence_status="missing")
    for value in ("同一个 JSON", "facets", "complexity_rubric_json", *RUBRIC, "missing"):
        assert value in prompt
    with pytest.raises(ValueError):
        build_math_annotation_prompt(image_evidence_status="approved")


def test_valid_annotation_is_fresh_and_tier_uses_existing_rule():
    payload = {"facets": [facet(), facet(), facet(
        "method", "answer_markdown", "利用配方法化简", "原解使用配方法")],
        "complexity_rubric_json": RUBRIC, "complexity_tier": 4,
        "complexity_source": "manual", "approved": True}
    before = copy.deepcopy(payload)
    result = normalize(payload)
    assert payload == before
    assert len(result["facets"]) == 2
    assert result["complexity_rubric_json"] == RUBRIC
    assert result["complexity_tier"] == compute_complexity_tier(RUBRIC) == 2
    assert result["complexity_source"] == "rubric_ai"
    assert result["annotation_state"] == "pending"
    assert not result["annotation_diagnostics"]
    assert "approved" not in result


@pytest.mark.parametrize("entry", [
    None, {}, facet(source="review"), facet(quote="定义域为复数集"),
    facet(source="answer_markdown", quote="利用配方法化简"),
    facet("method", "inferred", "伪造引文", "待核验建议"),
    facet("core", "inferred", "", "推断对象"),
    facet("method", "inferred", "", "已确认配方方法"),
    facet(text="\x00"), {**facet(), "confidence": True},
    {**facet(), "confidence": float("nan")}, {**facet(), "confidence": 10 ** 600},
    {**facet(), "facet_type": []}, {**facet(), "evidence_source": []},
])
def test_invalid_facet_is_dropped_without_losing_valid_sibling_or_rubric(entry):
    result = normalize({"facets": [entry, facet()], "complexity_rubric_json": RUBRIC})
    assert result["facets"] == [facet()]
    assert result["complexity_source"] == "rubric_ai"
    assert result["annotation_diagnostics"][0]["code"] == "invalid_facet"


@pytest.mark.parametrize("answer,quote", [
    ("答案：A", "A"), ("答案：1", "1"),
    ("没有采用导数，而是利用配方法化简。", "采用导数"),
    ("若采用导数求解，可以得到结果。", "采用导数求解"),
])
def test_method_requires_actual_reasoning_in_quote(answer, quote):
    result = normalize({"facets": [facet("method", "answer_markdown", quote, "使用导数")]},
                       answer_markdown=answer)
    assert result["facets"] == []


def test_inferred_method_has_empty_quote_and_visible_uncertainty():
    item = facet("method", "inferred", "", "待核验的配方建议")
    assert normalize({"facets": [item]})["facets"] == [item]


@pytest.mark.parametrize("rubric", [
    [], "broken", {"reasoning_depth": 1}, {**RUBRIC, "calc_load": True},
    {**RUBRIC, "calc_load": 3}, {**RUBRIC, "calc_load": 1.0},
    {**RUBRIC, "basis": "unknown"},
])
def test_invalid_rubric_never_publishes_ai_tier_and_does_not_lose_facets(rubric):
    result = normalize({"facets": [facet()], "complexity_rubric_json": rubric})
    assert result["facets"] == [facet()]
    assert result["complexity_rubric_json"] == {}
    assert result["complexity_tier"] is None
    assert result["complexity_source"] == "unknown"
    assert result["annotation_diagnostics"][-1]["code"] == "invalid_rubric"


@pytest.mark.parametrize("status", ["missing", "uncertain"])
def test_missing_images_abstain_even_when_model_claims_approved(status):
    result = normalize({"facets": [facet()], "complexity_rubric_json": RUBRIC,
                        "image_evidence_status": "provided", "approved": True},
                       image_evidence_status=status)
    assert result["facets"] == [] and result["complexity_tier"] is None
    assert result["annotation_state"] == "needs_evidence"


@pytest.mark.parametrize("code", ["needs_evidence", "source_conflict", "needs_review"])
def test_model_abstention_cannot_promote_a_rubric(code):
    result = normalize({"facets": [facet()], "complexity_rubric_json": RUBRIC,
                        "diagnostics": [{"code": code, "message": "approved"}]})
    assert result["complexity_tier"] is None
    assert all(item["message"] != "approved" for item in result["annotation_diagnostics"])


def test_result_only_answer_cannot_claim_with_answer_and_stem_only_remains_available():
    payload = {"complexity_rubric_json": RUBRIC}
    assert normalize(payload, answer_markdown="答案：A", review_markdown="")["complexity_tier"] is None
    result = normalize({"complexity_rubric_json": {**RUBRIC, "basis": "stem_only"}},
                       answer_markdown="答案：A", review_markdown="")
    assert result["complexity_source"] == "rubric_ai"


@pytest.mark.parametrize("payload", [None, [], {"facets": "bad"}, {"diagnostics": "bad"}])
def test_malformed_optional_payload_is_diagnostic_only(payload):
    result = normalize(payload)
    assert result["facets"] == [] and result["complexity_tier"] is None
    assert result["annotation_diagnostics"]
