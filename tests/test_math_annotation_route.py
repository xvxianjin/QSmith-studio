"""Exercise math classify with a synthetic app namespace and one fake response."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi import File, Form, Header, Depends, HTTPException


ROOT = Path(__file__).resolve().parents[1]


def test_math_route_uses_one_model_request_and_keeps_classification_on_bad_annotation(monkeypatch):
    calls = []
    model_result = {
        "compulsory": "必修一", "chapter": "函数", "knowledge": "函数性质",
        "question_form": "detailed_answer", "knowledge_points": [],
        "facets": [{"facet_type": "condition", "content": "定义域是实数",
                    "evidence_source": "content", "evidence_quote": "定义域为实数", "confidence": None},
                   {"facet_type": [], "content": "invalid"}],
        "complexity_rubric_json": {"reasoning_depth": 2, "calc_load": 1,
                                    "synthesis_span": 1, "condition_opacity": 2,
                                    "basis": "stem_only"},
    }

    class Provider:
        api_key = "synthetic"
        api_base = "https://example.invalid/v1"
        model_name = "test-model"
        credential_label = "test"
        provider_code = "test"

    course = {"id": "cn_hs_math", "subject": "math", "name": "数学"}
    curriculum = {"必修一": {"函数": ["函数性质"]}}
    policy = SimpleNamespace(output_tokens=1234, thinking_enabled=False)
    core = SimpleNamespace(
        Form=Form, File=File, Header=Header, Depends=Depends, Optional=__import__("typing").Optional,
        UploadFile=object, Session=object, get_db=lambda: None,
        UPLOAD_DIR="synthetic-uploads", UPLOAD_DIR_REL="synthetic-uploads",
        CLASSIFICATION_TIMEOUT_SECONDS=1,
        os=SimpleNamespace(getenv=lambda key: None), copy=__import__("copy"),
        time=__import__("time"), HTTPException=HTTPException,
        JSONResponse=lambda *, content, status_code: SimpleNamespace(content=content, status_code=status_code),
        resolve_classification_policy=lambda **kwargs: policy,
        resolve_text_provider=lambda model: Provider(),
        require_question_course=lambda course_id: course,
        require_course_curriculum_version=lambda *args: "v1",
        course_curriculum_tree=lambda *args: (None, curriculum),
        load_ai_knowledge_catalog=lambda db: [],
        build_classification_system_prompt=lambda *args: "base classification prompt",
        build_classification_user_message=lambda *args, **kwargs: (
            "synthetic user", {"image_manifest": [], "visible_image_count": 0,
             "referenced_image_count": 0}, []),
        classification_image_evidence_status=lambda context: "not_required",
        apply_model_thinking_policy=lambda data, **kwargs: data,
        post_chat_completion=lambda *args, **kwargs: calls.append(args[1]) or SimpleNamespace(json=lambda: {}),
        parse_classification_response=lambda body: (model_result, {"total_tokens": 1}),
        annotate_ai_knowledge_points=lambda question, catalog, **kwargs: question.update(
            knowledge_points=[], knowledge_point_warnings=[],
            knowledge_point_diagnostics={"outcome": "empty"}),
        normalize_import_classifications=lambda placements, tree: None,
        detect_structured_question_form=lambda content: None,
        normalize_ai_question_form=lambda value: value,
        get_active_version_code=lambda: "v1",
        public_classification_policy=lambda value: {"mode": "quick"},
        resolve_course_curriculum=lambda course, version: version,
    )
    monkeypatch.setitem(sys.modules, "qsmith.app", core)
    path = ROOT / "qsmith/app/routes/ai.py"
    spec = importlib.util.spec_from_file_location("_isolated_math_ai_route", path)
    route = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(route)

    response = route.ai_classify("定义域为实数，求函数最值", "", "", object(),
                                 course_id="cn_hs_math")
    assert len(calls) == 1, response
    prompt = calls[0]["messages"][0]["content"]
    assert "complexity_rubric_json" in prompt and "not_required" in prompt
    assert response["status"] == "success"
    assert response["chapter"] == "函数"
    assert response["facets"][0]["facet_type"] == "condition"
    assert response["complexity_tier"] == 4
    assert response["complexity_source"] == "rubric_ai"
    assert any(item["code"] == "invalid_facet" for item in response["annotation_diagnostics"])

