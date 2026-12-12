"""Pure annotation checks; run with --noconftest to avoid application fixtures."""

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from qsmith.ai.physics_annotation import (
    build_physics_annotation_prompt,
    normalize_physics_annotation,
)

ROOT = Path(__file__).resolve().parents[1]
CODE = "phys:cn_hs:mech:rope-length-constraint"
CATALOG = {CODE: {"definition": "绳长约束", "include_when": ["长度关系"],
                  "exclude_when": ["拓扑缺失"], "prerequisites": {}}}
CONTENT = "（1）轻绳绷紧且不可伸长。（2）求物体的加速度。"
ANSWER = "以物体为研究对象，根据各段绳长建立约束。"
REVIEW = "评析：还需核验死结与活结的张力关系。"


def point(**changes):
    value = {"code": CODE, "role": "main", "evidence_source": "content",
             "evidence_quote": "求物体的加速度", "reason": "需先建立连接约束。"}
    return {**value, **changes}


def facet(**changes):
    value = {"facet_type": "condition", "content": "本题绳绷紧且不可伸长。",
             "evidence_source": "content", "evidence_quote": "轻绳绷紧且不可伸长",
             "confidence": None}
    return {**value, **changes}


def normalize(payload, **changes):
    kwargs = {"course_id": "cn_hs_physics", "catalog_semantics": CATALOG,
              "content": CONTENT, "answer_markdown": ANSWER,
              "review_markdown": REVIEW,
              "image_evidence_status": "not_required"}
    return normalize_physics_annotation(payload, **{**kwargs, **changes})


def test_import_does_not_initialize_app_database_or_http():
    source = """
import sys
import qsmith.ai.physics_annotation
assert not any(n.startswith(('qsmith.storage', 'qsmith.app', 'requests', 'sqlalchemy'))
               or n == 'main' for n in sys.modules)
"""
    subprocess.run([sys.executable, "-B", "-c", source], cwd=ROOT, check=True)


def test_builder_is_deterministic_and_preserves_input():
    before = copy.deepcopy(CATALOG)
    prompt = build_physics_annotation_prompt(
        course_id="cn_hs_physics", catalog_semantics=CATALOG,
        image_evidence_status="not_required",
    )
    assert prompt == build_physics_annotation_prompt(
        course_id="cn_hs_physics", catalog_semantics=CATALOG,
        image_evidence_status="not_required",
    )
    context = json.loads(prompt.split("程序提供的课程与目录数据：\n")[1])
    assert context["catalog_semantics"] == CATALOG == before
    assert context["image_evidence_status"] == "not_required"
    assert "phys:cn_hs:mech:rope-tension-relation" in prompt
    assert "活结不自动保证等张力" not in prompt


def test_valid_body_preserves_quotes_and_strips_model_authority():
    payload = {"knowledge_points": [point(status="confirmed")],
               "facets": [facet(status="approved", origin="teacher")],
               "status": "approved", "source_fingerprint": "model-forgery"}
    before = copy.deepcopy(payload)
    result = normalize(payload)
    assert result["state"] == "pending"
    assert result["knowledge_points"] == [point()]
    assert result["facets"] == [facet()]
    assert result["diagnostics"] == []
    assert payload == before
    assert "source_fingerprint" not in result
    result["facets"][0]["content"] = "caller changed output"
    assert payload == before


@pytest.mark.parametrize("course_id", ["cn_hs_math", "ap_physics_c_em", "unknown"])
def test_unsupported_courses_do_not_receive_domestic_prompt(course_id):
    assert build_physics_annotation_prompt(course_id=course_id, catalog_semantics=CATALOG) == ""
    assert normalize({"knowledge_points": [point()]}, course_id=course_id)["knowledge_points"] == []


def test_ap_requires_independent_codes():
    with pytest.raises(ValueError, match="outside"):
        build_physics_annotation_prompt(course_id="ap_physics_c_mechanics", catalog_semantics=CATALOG)
    ap_code = "phys:ap_c:mech:rope-length-constraint"
    result = normalize({"knowledge_points": [point()]},
                       course_id="ap_physics_c_mechanics", catalog_semantics={ap_code: {}})
    assert result["knowledge_points"] == []
    assert result["diagnostics"][0]["code"] == "catalog_gap"


@pytest.mark.parametrize("image_status", ["missing", "uncertain"])
def test_missing_or_uncertain_image_blocks_even_claimed_approval(image_status):
    result = normalize({"knowledge_points": [point()], "facets": [facet()], "state": "reviewed"},
                       image_evidence_status=image_status)
    assert result["state"] == "needs_evidence"
    assert result["knowledge_points"] == result["facets"] == []


def test_model_can_abstain_despite_provided_image_but_cannot_approve():
    result = normalize({"facets": [facet()],
                        "diagnostics": [{"code": "needs_evidence", "message": "图中刻度不清"}]},
                       image_evidence_status="provided")
    assert result["state"] == "needs_evidence"
    assert result["facets"] == []
    assert normalize({"facets": [facet()], "state": "approved"})["state"] == "pending"


@pytest.mark.parametrize("quote,source", [
    ("轻绳可伸长", "content"),
    ("轻绳绷紧…求物体", "content"),
    ("轻绳绷紧且不可伸长", "answer_markdown"),
    ("", "content"),
    (" ", "content"),
    ("不是原文", "inferred"),
    ("轻绳绷紧", "image"),
])
def test_invalid_and_noncontiguous_evidence_rejected(quote, source):
    result = normalize({"facets": [facet(evidence_quote=quote, evidence_source=source)]})
    assert result["facets"] == []
    assert result["diagnostics"][0]["code"] == "invalid_facet"


def test_inference_has_empty_quote_and_nullable_confidence():
    inferred = facet(facet_type="method", content="待核验建议：按绳段建立关系。",
                     evidence_source="inferred", evidence_quote="")
    inferred.pop("confidence")
    result = normalize({"facets": [inferred]})
    assert result["facets"][0]["evidence_source"] == "inferred"
    assert result["facets"][0]["confidence"] is None


@pytest.mark.parametrize("value", [True, -1, 1.01, float("nan"), float("inf"), "0.9", 10**1000])
def test_invalid_confidence_is_not_silently_clamped(value):
    assert normalize({"facets": [facet(confidence=value)]})["facets"] == []


def test_auxiliary_requires_solution_or_review_quote():
    assert normalize({"knowledge_points": [point(role="auxiliary")]})["knowledge_points"] == []
    item = point(role="auxiliary", evidence_source="answer_markdown",
                 evidence_quote="根据各段绳长建立约束")
    assert normalize({"knowledge_points": [item]})["knowledge_points"] == [item]


@pytest.mark.parametrize("source,quote", [
    ("inferred", ""),
    ("answer_markdown", "根据各段绳长建立约束"),
    ("review_markdown", "评析：还需核验死结与活结的张力关系。"),
])
def test_main_requires_verbatim_content_evidence(source, quote):
    item = point(evidence_source=source, evidence_quote=quote)
    result = normalize({"knowledge_points": [item]})
    assert result["knowledge_points"] == []
    assert result["diagnostics"][0]["code"] == "invalid_point"


@pytest.mark.parametrize("kind", ["core", "condition"])
@pytest.mark.parametrize("source,quote", [
    ("answer_markdown", "根据各段绳长建立约束"),
    ("review_markdown", "评析：还需核验死结与活结的张力关系。"),
    ("inferred", ""),
])
def test_core_and_condition_facets_require_content(kind, source, quote):
    item = facet(facet_type=kind, evidence_source=source, evidence_quote=quote)
    result = normalize({"facets": [item]})
    assert result["facets"] == []
    assert result["diagnostics"][0]["code"] == "invalid_facet"


def test_method_and_pitfall_facets_accept_review_or_inferred():
    review_item = facet(facet_type="pitfall", evidence_source="review_markdown",
                        evidence_quote="评析：还需核验死结与活结的张力关系。")
    inferred_item = facet(facet_type="method", evidence_source="inferred",
                          evidence_quote="")
    result = normalize({"facets": [review_item, inferred_item]})
    assert result["facets"] == [review_item, inferred_item]


def test_review_markdown_original_text_is_embedded():
    item = facet(facet_type="pitfall", evidence_source="review_markdown",
                 evidence_quote="评析：还需核验死结与活结的张力关系。")
    result = normalize({"facets": [item]}, review_markdown=REVIEW)
    assert result["facets"] == [item]


@pytest.mark.parametrize("second", [point(), point(evidence_quote="轻绳绷紧且不可伸长")])
def test_duplicate_code_rejects_both_without_losing_coverage_silently(second):
    result = normalize({"knowledge_points": [point(), second]})
    assert result["knowledge_points"] == []
    assert any(d["code"] == "needs_review" and "coverage" in d["message"]
               for d in result["diagnostics"])


def test_foreign_code_rejected_while_independent_facet_survives():
    result = normalize({"knowledge_points": [point(code="1228")], "facets": [facet()]})
    assert result["knowledge_points"] == []
    assert result["facets"] == [facet()]
    assert result["diagnostics"][0]["code"] == "catalog_gap"


@pytest.mark.parametrize("payload", [None, [], "{}", 42])
def test_non_mapping_payload_rejected(payload):
    result = normalize(payload)
    assert result["diagnostics"][0]["code"] == "invalid_payload"


def test_malformed_fields_fail_without_type_errors():
    result = normalize({"knowledge_points": [None, {"code": []}],
                        "facets": [None, facet(facet_type=[])],
                        "diagnostics": [{"code": []}]})
    assert result["knowledge_points"] == result["facets"] == []


def test_unknown_diagnostic_code_is_not_forwarded_or_duplicated():
    result = normalize({"diagnostics": [
        {"code": "model_unknown", "message": "ignored"},
        {"code": "needs_review", "message": "check"},
    ]})
    assert result["diagnostics"] == [
        {"code": "needs_review", "message": "Model requested independent review: needs_review"}
    ]


def test_duplicate_facets_are_deduplicated():
    item = facet()
    result = normalize({"facets": [item, dict(item)]})
    assert result["facets"] == [item]


def test_invalid_image_status_is_integration_error():
    with pytest.raises(ValueError, match="image_evidence_status"):
        normalize({}, image_evidence_status="model-says-visible")
