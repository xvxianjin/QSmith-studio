"""Offline production wiring for physics fine-grained teaching annotations.

No real database, uploads, model providers or network calls are used. The
classifier route and paper-splitting route are exercised with monkeypatched
providers, synthetic catalogues and synthetic model payloads.
"""

import copy
import json
from types import SimpleNamespace

import pytest

import qsmith.app as main
from qsmith.ai.physics_annotation import (
    build_physics_annotation_prompt,
    normalize_physics_annotation,
)
from qsmith.ai.prompts_business import (
    build_physics_classification_system_prompt,
    build_pdf_parse_system_prompt,
    build_import_parse_system_prompt,
)


CN_CODE = "phys:cn_hs:mech:rope-length-constraint"
AP_CODE = "phys:ap_c:mech:rope-length-constraint"
CN_SEMANTICS = {
    CN_CODE: {
        "definition": "绳长约束",
        "include_when": ["长度关系"],
        "exclude_when": ["拓扑缺失"],
        "prerequisites": {"required_all": [], "required_any": []},
    }
}
AP_SEMANTICS = {
    AP_CODE: {
        "definition": "rope length constraint",
        "include_when": ["length relation"],
        "exclude_when": [],
        "prerequisites": {"required_all": [], "required_any": []},
    }
}
CONTENT = "（1）轻绳绷紧且不可伸长。（2）求物体的加速度。"
ANSWER = "以物体为研究对象，根据各段绳长建立约束。"
REVIEW = "评析：还需核验死结与活结的张力关系。"


def _provider():
    return SimpleNamespace(
        api_key="isolated",
        api_base="https://example.invalid/v1",
        model_name="test",
        credential_label="test",
        provider_code="test",
        provider_label="test",
        reasoning_effort=None,
    )


def _physics_course(course_id):
    return {"id": course_id, "subject": "physics", "name": "高中物理"}


def _model_payload():
    return {
        "compulsory": "力学",
        "chapter": "运动学",
        "knowledge": "匀变速直线运动",
        "question_form": "detailed_answer",
        "knowledge_points": [{
            "code": CN_CODE,
            "role": "main",
            "evidence_source": "content",
            "evidence_quote": "求物体的加速度",
            "reason": "需先建立连接约束。",
        }],
        "facets": [{
            "facet_type": "condition",
            "content": "轻绳绷紧且不可伸长。",
            "evidence_source": "content",
            "evidence_quote": "轻绳绷紧且不可伸长",
            "confidence": None,
        }],
        "diagnostics": [],
    }


def _patch_classify_route(monkeypatch, db_session, *, course_id, catalog_semantics, curriculum=None):
    curriculum = curriculum or {"力学": {"运动学": ["匀变速直线运动"]}}
    monkeypatch.setattr(main, "resolve_text_provider", lambda _: _provider())
    monkeypatch.setattr(main, "require_question_course", lambda cid: _physics_course(cid))
    monkeypatch.setattr(main, "require_course_curriculum_version", lambda *a, **k: "A")
    monkeypatch.setattr(main, "course_curriculum_tree", lambda course, version: (None, curriculum))
    monkeypatch.setattr(main, "course_curriculum_catalog", lambda course, version: {"exam": {}})
    monkeypatch.setattr(main, "resolve_course_curriculum", lambda course, version: "A")
    monkeypatch.setattr(main, "load_ai_knowledge_catalog", lambda *a, **k: [
        {"code": code, "name": "绳长约束", "original_name": "绳长约束", "aliases": []}
        for code in catalog_semantics
    ])
    monkeypatch.setattr(main, "get_catalog_semantics", lambda *, course_id: catalog_semantics)
    monkeypatch.setattr(db_session, "commit", lambda: pytest.fail("classification must not write"))
    return curriculum


def _split_question():
    return {
        "content": CONTENT,
        "answer_markdown": ANSWER,
        "review_markdown": REVIEW,
        "knowledge_points": [{
            "code": CN_CODE,
            "role": "main",
            "evidence_source": "content",
            "evidence_quote": "求物体的加速度",
            "reason": "需先建立连接约束。",
        }],
        "facets": [{
            "facet_type": "condition",
            "content": "轻绳绷紧且不可伸长。",
            "evidence_source": "content",
            "evidence_quote": "轻绳绷紧且不可伸长",
            "confidence": None,
        }],
        "diagnostics": [],
    }


def _patch_split_route(monkeypatch, *, course_id, catalog_semantics, curriculum=None):
    curriculum = curriculum or {"力学": {"运动学": ["匀变速直线运动"]}}
    monkeypatch.setattr(main, "resolve_text_provider", lambda _: _provider())
    monkeypatch.setattr(main, "prepare_tex_source", lambda content: {
        "diagnostics": {}, "model_source": content, "title": "",
    })
    monkeypatch.setattr(main, "lock_visible_math", lambda source, prefix, **k: (source, []))
    monkeypatch.setattr(main, "require_question_course", lambda cid: _physics_course(cid))
    monkeypatch.setattr(main, "require_course_curriculum_version", lambda *a, **k: "A")
    monkeypatch.setattr(main, "import_curriculum_tree", lambda course, cid, version: curriculum)
    monkeypatch.setattr(main, "course_curriculum_catalog", lambda course, version: {"exam": {}})
    monkeypatch.setattr(main, "build_import_parse_system_prompt", lambda *a, **k: "parse system")
    monkeypatch.setattr(main, "apply_model_thinking_policy", lambda data, **k: data)
    monkeypatch.setattr(main, "validate_import_knowledge", lambda questions, curriculum, diagnostics=None: None)
    monkeypatch.setattr(main, "reconcile_visible_math", lambda questions, locks, source, **k: {"warnings": []})
    monkeypatch.setattr(main, "finalize_source_answers", lambda questions, source: None)
    monkeypatch.setattr(main, "classify_exam_type", lambda source, content, title: "exam")
    monkeypatch.setattr(main, "tex_asset_references_match", lambda a, b: False)
    monkeypatch.setattr(main, "separate_formula_notices", lambda questions: None)
    monkeypatch.setattr(main, "make_source_review_advisory", lambda questions, diagnostics: None)

    load_calls = []
    semantics_calls = []
    monkeypatch.setattr(main, "load_ai_knowledge_catalog", lambda *a, **k: (
        load_calls.append(k),
        [{"code": code, "name": "绳长约束", "original_name": "绳长约束", "aliases": []}
         for code in catalog_semantics],
    )[1])
    monkeypatch.setattr(main, "get_catalog_semantics", lambda *, course_id: (
        semantics_calls.append(course_id),
        catalog_semantics,
    )[1])
    return curriculum, load_calls, semantics_calls


def _patch_internal_parse(monkeypatch, *, course_id, catalog_semantics, payload):
    curriculum = {"力学": {"运动学": ["匀变速直线运动"]}}
    captured = {}
    monkeypatch.setattr(main, "resolve_text_provider", lambda _: _provider())
    monkeypatch.setattr(main, "require_question_course", lambda cid: _physics_course(cid))
    monkeypatch.setattr(main, "resolve_course_curriculum", lambda course, version: "A")
    monkeypatch.setattr(main, "course_curriculum_tree", lambda course, version: (None, curriculum))
    monkeypatch.setattr(main, "course_curriculum_catalog", lambda course, version: {"exam": {}})
    monkeypatch.setattr(main, "load_ai_knowledge_catalog", lambda *a, **k: [])
    monkeypatch.setattr(main, "get_catalog_semantics", lambda *, course_id: catalog_semantics)
    monkeypatch.setattr(main, "build_pdf_parse_system_prompt", lambda *a, **k: "parse system")
    monkeypatch.setattr(main, "apply_model_thinking_policy", lambda data, **k: data)
    monkeypatch.setattr(main, "bind_ai_knowledge_catalog", lambda question, catalog: None)
    monkeypatch.setattr(
        main, "validate_import_knowledge",
        lambda questions, curriculum, diagnostics=None: None,
    )
    monkeypatch.setattr(main, "normalize_question_math_markdown", lambda value: value)

    def post(provider, data, **kwargs):
        captured["payload"] = data
        return SimpleNamespace(json=lambda: {})

    monkeypatch.setattr(main, "post_chat_completion", post)
    monkeypatch.setattr(
        main, "parse_paper_completion",
        lambda response, diagnostics=None, raw_markdown="": [copy.deepcopy(payload)],
    )
    return captured


def test_physics_course_registration_is_exactly_the_manifest():
    assert main.is_physics_annotation_course("cn_hs_physics") is True
    assert main.is_physics_annotation_course("ap_physics_c_mechanics") is True
    assert main.is_physics_annotation_course("ap_physics_c_em") is False
    assert main.is_physics_annotation_course("cn_hs_math") is False
    assert build_physics_annotation_prompt(
        course_id="ap_physics_c_em", catalog_semantics=CN_SEMANTICS,
    ) == ""


def test_classification_image_status_uses_actual_delivery_not_manifest():
    assert main.classification_image_evidence_status({
        "referenced_image_count": 0, "visible_image_count": 0,
    }) == "not_required"
    assert main.classification_image_evidence_status({
        "referenced_image_count": 2, "visible_image_count": 2,
    }) == "provided"
    assert main.classification_image_evidence_status({
        "referenced_image_count": 2, "visible_image_count": 0,
    }) == "missing"
    assert main.classification_image_evidence_status({
        "referenced_image_count": 2, "visible_image_count": 1,
    }) == "uncertain"
    assert main.classification_image_evidence_status(None) == "uncertain"


def test_parse_image_status_is_honest_about_text_only_split():
    assert main.parse_image_evidence_status("普通题干没有插图") == "not_required"
    assert main.parse_image_evidence_status(r"\includegraphics{fig.png}") == "missing"
    assert main.parse_image_evidence_status("![插图](/static/uploads/x.png)") == "missing"
    assert main.question_image_evidence_status({"content": CONTENT}) == "not_required"
    assert main.question_image_evidence_status({
        "content": CONTENT, "image_paths": ["static/uploads/x.png"],
    }) == "missing"
    assert main.question_image_evidence_status({
        "content": "![插图](/static/uploads/x.png)",
    }) == "missing"


def test_wiring_maps_review_markdown_to_review_for_persistence():
    question = {
        "content": CONTENT,
        "answer_markdown": ANSWER,
        "review_markdown": REVIEW,
        "knowledge_points": [{
            "code": CN_CODE,
            "role": "auxiliary",
            "evidence_source": "review_markdown",
            "evidence_quote": "核验死结与活结的张力关系",
            "reason": "评析中的实际步骤。",
        }],
        "facets": [{
            "facet_type": "pitfall",
            "content": "死结与活结张力关系。",
            "evidence_source": "review_markdown",
            "evidence_quote": "核验死结与活结的张力关系",
            "confidence": None,
        }],
    }
    main.normalize_physics_question_annotation(
        question,
        course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert question["knowledge_points"][0]["evidence_source"] == "review"
    assert question["facets"][0]["evidence_source"] == "review"


def test_malformed_payload_preserves_question_text_and_rejects_annotation():
    question = {
        "content": CONTENT,
        "answer_markdown": ANSWER,
        "knowledge_points": "not-a-list",
        "facets": {"bad": "shape"},
        "diagnostics": "not-a-list",
    }
    main.normalize_physics_question_annotation(
        question,
        course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert question["content"] == CONTENT
    assert question["answer_markdown"] == ANSWER
    assert question["knowledge_points"] == []
    assert question["facets"] == []
    assert question["annotation_state"] == "pending"


def test_missing_image_blocks_annotation_despite_model_claims():
    question = {
        "content": CONTENT,
        "answer_markdown": ANSWER,
        "knowledge_points": [{
            "code": CN_CODE,
            "role": "main",
            "evidence_source": "content",
            "evidence_quote": "求物体的加速度",
            "reason": "需先建立连接约束。",
        }],
        "facets": [],
        "diagnostics": [],
    }
    main.normalize_physics_question_annotation(
        question,
        course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS,
        image_evidence_status="missing",
    )
    assert question["annotation_state"] == "needs_evidence"
    assert question["knowledge_points"] == question["facets"] == []


def test_cn_and_ap_catalogues_are_isolated():
    cn = {"content": CONTENT, "answer_markdown": ANSWER}
    cn["knowledge_points"] = [{
        "code": CN_CODE, "role": "main", "evidence_source": "content",
        "evidence_quote": "求物体的加速度", "reason": "需先建立连接约束。",
    }]
    main.normalize_physics_question_annotation(
        cn, course_id="cn_hs_physics", catalog_semantics=CN_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert cn["knowledge_points"][0]["code"] == CN_CODE

    ap = {"content": "求 rope length constraint 加速度。", "answer_markdown": ""}
    ap["knowledge_points"] = [{
        "code": AP_CODE, "role": "main", "evidence_source": "content",
        "evidence_quote": "求 rope length constraint 加速度", "reason": "direct target.",
    }]
    main.normalize_physics_question_annotation(
        ap, course_id="ap_physics_c_mechanics", catalog_semantics=AP_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert ap["knowledge_points"][0]["code"] == AP_CODE
    # A CN code is never accepted in the AP catalog.
    ap["knowledge_points"][0]["code"] = CN_CODE
    main.normalize_physics_question_annotation(
        ap, course_id="ap_physics_c_mechanics", catalog_semantics=AP_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert ap["knowledge_points"] == []


def test_facets_require_verbatim_quotes():
    question = {"content": CONTENT, "answer_markdown": ANSWER, "facets": [{
        "facet_type": "condition", "content": "轻绳可伸长。",
        "evidence_source": "content", "evidence_quote": "轻绳可伸长", "confidence": None,
    }]}
    main.normalize_physics_question_annotation(
        question, course_id="cn_hs_physics", catalog_semantics=CN_SEMANTICS,
        image_evidence_status="not_required",
    )
    assert question["facets"] == []
    assert question["annotation_diagnostics"][0]["code"] == "invalid_facet"


def test_physics_prompt_no_longer_forbids_empty_points():
    prompt = build_physics_classification_system_prompt(
        {"力学": {"运动学": ["匀变速直线运动"]}},
        course_name="高中物理",
        exam={},
        annotation_enabled=True,
    )
    assert "必须为空数组" not in prompt
    assert '"knowledge_points"' in prompt
    assert '"facets"' in prompt
    assert '"diagnostics"' in prompt
    parse_prompt = build_pdf_parse_system_prompt(
        {"力学": {"运动学": ["匀变速直线运动"]}}, False, [],
        subject="physics", exam={}, annotation_enabled=True,
    )
    assert "必须始终为空数组" not in parse_prompt
    assert '"facets": []' in parse_prompt
    assert '"diagnostics": []' in parse_prompt
    # Math prompt stays unchanged and never asks for physics facets.
    math_prompt = build_pdf_parse_system_prompt(
        {"必修一": {"1. 集合": ["1.1 集合的概念"]}}, False,
    )
    assert '"facets": []' not in math_prompt


def test_classify_route_wires_physics_catalog_and_normalizes(monkeypatch, db_session):
    _patch_classify_route(
        monkeypatch, db_session, course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS,
    )
    captured = {}

    def post(_provider, payload, **_kwargs):
        captured["payload"] = payload
        return SimpleNamespace(json=lambda: {"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps(_model_payload(), ensure_ascii=False)},
        }]})

    monkeypatch.setattr(main, "post_chat_completion", post)
    result = main.ai_classify(CONTENT, ANSWER, "", db_session, "A", None, "cn_hs_physics")
    assert result["status"] == "success"
    assert result["knowledge_points"][0]["code"] == CN_CODE
    assert result["facets"][0]["evidence_source"] == "content"
    assert result["annotation_state"] == "pending"
    system = captured["payload"]["messages"][0]["content"]
    assert "物理细粒度标注补充协议" in system
    assert '"image_evidence_status": "not_required"' in system


def test_classify_route_rejects_model_authority_fields(monkeypatch, db_session):
    _patch_classify_route(
        monkeypatch, db_session, course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS,
    )
    payload = _model_payload()
    payload["state"] = "approved"
    payload["knowledge_points"][0]["status"] = "confirmed"
    payload["facets"][0]["status"] = "approved"

    def post(_provider, _payload, **_kwargs):
        return SimpleNamespace(json=lambda: {"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps(payload, ensure_ascii=False)},
        }]})

    monkeypatch.setattr(main, "post_chat_completion", post)
    result = main.ai_classify(CONTENT, ANSWER, "", db_session, "A", None, "cn_hs_physics")
    assert result["annotation_state"] == "pending"
    assert "status" not in result["knowledge_points"][0]
    assert "status" not in result["facets"][0]


def test_unregistered_physics_course_does_not_fall_back_to_math(monkeypatch, db_session):
    _patch_classify_route(
        monkeypatch, db_session, course_id="ap_physics_c_em",
        catalog_semantics={},
    )
    annotated = {}

    def annotate(question, catalog, **k):
        annotated["catalog"] = catalog
        question["knowledge_point_warnings"] = []
        question["knowledge_point_diagnostics"] = []

    monkeypatch.setattr(main, "annotate_ai_knowledge_points", annotate)

    def post(_provider, payload, **_kwargs):
        return SimpleNamespace(json=lambda: {"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps(_model_payload(), ensure_ascii=False)},
        }]})

    monkeypatch.setattr(main, "post_chat_completion", post)
    result = main.ai_classify(CONTENT, ANSWER, "", db_session, "A", None, "ap_physics_c_em")
    assert result["status"] == "success"
    assert annotated["catalog"] == []
    assert "高中数学" not in result


def test_math_classify_keeps_existing_annotation_path(monkeypatch, db_session):
    _patch_classify_route(
        monkeypatch, db_session, course_id="cn_hs_math",
        catalog_semantics={},
        curriculum={"必修一": {"1. 集合": ["1.1 集合的概念"]}},
    )
    calls = []
    original = main.annotate_ai_knowledge_points
    monkeypatch.setattr(main, "annotate_ai_knowledge_points", lambda question, catalog, **k: calls.append(catalog) or original(question, catalog, **k))
    monkeypatch.setattr(main, "build_classification_system_prompt", lambda curriculum, catalog: "math system")

    def post(_provider, payload, **_kwargs):
        return SimpleNamespace(json=lambda: {"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps({
                "compulsory": "必修一", "chapter": "1. 集合", "knowledge": "1.1 集合的概念",
                "question_form": "choice", "knowledge_points": [],
            }, ensure_ascii=False)},
        }]})

    monkeypatch.setattr(main, "post_chat_completion", post)
    result = main.ai_classify("集合的概念", "", "", db_session, "A")
    assert result["status"] == "success"
    assert calls and calls[0] == []


def test_split_route_wires_physics_catalog_and_normalizes(monkeypatch):
    _, load_calls, semantics_calls = _patch_split_route(
        monkeypatch, course_id="cn_hs_physics", catalog_semantics=CN_SEMANTICS,
    )
    captured = {}
    annotate_calls = []
    monkeypatch.setattr(main, "annotate_ai_knowledge_points", lambda question, catalog, **k: annotate_calls.append(catalog))

    def post(_provider, payload, **_kwargs):
        captured["payload"] = payload
        return SimpleNamespace(json=lambda: {
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        })

    monkeypatch.setattr(main, "post_chat_completion", post)
    monkeypatch.setattr(main, "parse_paper_completion", lambda response, diagnostics=None: [copy.deepcopy(_split_question())])
    result = main.ai_parse_paper(CONTENT, "", "{}", "false", "tex", "cn_hs_physics")
    assert result["status"] == "success"
    question = result["questions"][0]
    assert question["knowledge_points"][0]["code"] == CN_CODE
    assert question["facets"][0]["facet_type"] == "condition"
    assert question["annotation_state"] == "pending"
    assert question["annotation_diagnostics"] == []
    assert annotate_calls == []
    assert load_calls and load_calls[0].get("course_id") == "cn_hs_physics"
    assert semantics_calls == ["cn_hs_physics"]
    system = captured["payload"]["messages"][0]["content"]
    assert "parse system" in system
    assert "物理细粒度标注补充协议" in system
    assert '"image_evidence_status": "not_required"' in system


def test_split_route_applies_image_evidence_per_question(monkeypatch):
    _patch_split_route(
        monkeypatch, course_id="cn_hs_physics", catalog_semantics=CN_SEMANTICS,
    )
    text_question = copy.deepcopy(_split_question())
    image_question = copy.deepcopy(_split_question())
    image_question["referenced_images"] = ["figure.png"]

    def post(_provider, _payload, **_kwargs):
        return SimpleNamespace(json=lambda: {
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        })

    monkeypatch.setattr(main, "post_chat_completion", post)
    monkeypatch.setattr(
        main, "parse_paper_completion",
        lambda response, diagnostics=None: [text_question, image_question],
    )
    monkeypatch.setattr(
        main, "tex_asset_references_match",
        lambda left, right: left.replace("\\", "/").rsplit("/", 1)[-1]
        == right.replace("\\", "/").rsplit("/", 1)[-1],
    )
    result = main.ai_parse_paper(
        r"第一题无图。\includegraphics{figure.png}", "",
        json.dumps({"figure.png": "/static/uploads/fig.png"}),
        "false", "tex",
        "cn_hs_physics",
    )
    assert result["questions"][0]["annotation_state"] == "pending"
    assert result["questions"][1]["annotation_state"] == "needs_evidence"


@pytest.mark.parametrize("preserve_source_answers", [False, True])
def test_internal_pdf_parse_normalizes_registered_physics(monkeypatch, preserve_source_answers):
    captured = _patch_internal_parse(
        monkeypatch, course_id="cn_hs_physics",
        catalog_semantics=CN_SEMANTICS, payload=_split_question(),
    )
    result = main.parse_paper_text_internal(
        CONTENT, False, preserve_source_answers=preserve_source_answers,
        course_id="cn_hs_physics",
    )
    question = result[0]
    assert question["knowledge_points"][0]["code"] == CN_CODE
    assert question["annotation_state"] == "pending"
    assert "物理细粒度标注补充协议" in captured["payload"]["messages"][0]["content"]


@pytest.mark.parametrize("preserve_source_answers", [False, True])
def test_internal_pdf_parse_clears_unregistered_physics_claims(
    monkeypatch, preserve_source_answers,
):
    payload = _split_question()
    payload["facets"] = [{"model_claimed": True}]
    payload["annotation_diagnostics"] = [{"code": "needs_evidence"}]
    payload["annotation_state"] = "approved"
    _patch_internal_parse(
        monkeypatch, course_id="ap_physics_c_em",
        catalog_semantics={}, payload=payload,
    )
    result = main.parse_paper_text_internal(
        CONTENT, False, preserve_source_answers=preserve_source_answers,
        course_id="ap_physics_c_em",
    )
    question = result[0]
    assert question["knowledge_points"] == []
    assert "facets" not in question
    assert "annotation_diagnostics" not in question
    assert "annotation_state" not in question


def test_unregistered_split_course_does_not_append_physics_prompt(monkeypatch):
    _, load_calls, semantics_calls = _patch_split_route(
        monkeypatch, course_id="ap_physics_c_em", catalog_semantics={},
    )
    captured = {}
    annotate_calls = []
    monkeypatch.setattr(main, "annotate_ai_knowledge_points", lambda question, catalog, **k: annotate_calls.append(catalog))

    def post(_provider, payload, **_kwargs):
        captured["payload"] = payload
        return SimpleNamespace(json=lambda: {
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        })

    monkeypatch.setattr(main, "post_chat_completion", post)
    monkeypatch.setattr(main, "parse_paper_completion", lambda response, diagnostics=None: [copy.deepcopy(_split_question())])
    result = main.ai_parse_paper(CONTENT, "", "{}", "false", "tex", "ap_physics_c_em")
    assert result["status"] == "success"
    assert annotate_calls == [[]]
    assert "annotation_state" not in result["questions"][0]
    system = captured["payload"]["messages"][0]["content"]
    assert "物理细粒度标注补充协议" not in system
