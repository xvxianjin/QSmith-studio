"""Validation tests for all four course topic-lens catalogs."""

from __future__ import annotations

import json
from pathlib import Path

from qsmith.questions.question_topics import (
    course_topics,
    match_question_topics,
    resolve_topic_query,
    supported_topic_courses,
    topic_catalog_digest,
)


RESOURCES = Path(__file__).resolve().parents[1] / "qsmith" / "resources"


def test_all_four_courses_have_valid_topic_catalogs_and_digests():
    expected = {"cn_hs_math", "cn_hs_physics", "ap_physics_c_mechanics", "ap_physics_c_em"}
    assert set(supported_topic_courses()) == expected
    for cid in expected:
        topics = course_topics(cid)
        assert len(topics) >= 20, cid
        assert len({t["id"] for t in topics}) == len(topics), cid
        digest = topic_catalog_digest(cid)
        assert len(digest) == 64, cid


def test_math_and_ap_mechanics_topic_codes_exist_in_shipped_kp_resources():
    math_codes = {
        row["code"]
        for row in json.loads((RESOURCES / "knowledge_points.json").read_text("utf-8"))["points"]
    }
    for topic in course_topics("cn_hs_math"):
        assert topic["stage_scope"], topic["id"]
        assert topic["knowledge_point_codes"], topic["id"]
        missing = [code for code in topic["knowledge_point_codes"] if code not in math_codes]
        assert not missing, (topic["id"], missing)

    ap_mech_codes = {
        row["code"]
        for row in json.loads(
            (RESOURCES / "physics/knowledge_points/knowledge_points_ap_mechanics.v1.json").read_text("utf-8")
        )["points"]
    }
    for topic in course_topics("ap_physics_c_mechanics"):
        assert topic["stage_scope"], topic["id"]
        assert topic["knowledge_point_codes"], topic["id"]
        missing = [code for code in topic["knowledge_point_codes"] if code not in ap_mech_codes]
        assert not missing, (topic["id"], missing)

    assert any(t.get("is_experiment") for t in course_topics("cn_hs_physics"))
    assert any(t.get("is_experiment") for t in course_topics("ap_physics_c_mechanics"))
    assert any(t.get("is_experiment") for t in course_topics("ap_physics_c_em"))


def test_cold_start_stem_patterns_and_bilingual_resolution():
    math_hit = match_question_topics(
        "cn_hs_math",
        stem_text="已知函数 f(x) 在 (0,+\\infty) 上恒成立，证明极值点偏移 x_1+x_2 > 2。",
    )
    ids = {item["id"] for item in math_hit}
    assert "constant-existence-inequality" in ids
    assert "derivative-isomorphism-shift" in ids
    assert all(item["strength"] == 1 for item in math_hit)

    math_resolved = resolve_topic_query("极值点偏移", "cn_hs_math")
    assert [t["id"] for t in math_resolved["topics"]] == ["derivative-isomorphism-shift"]

    ap_em_resolved = resolve_topic_query("Gaussian surface", "ap_physics_c_em")
    assert [t["id"] for t in ap_em_resolved["topics"]] == ["ap-em-flux-gauss"]

    ap_mech_zh = resolve_topic_query("转动惯量", "ap_physics_c_mechanics")
    assert [t["id"] for t in ap_mech_zh["topics"]] == ["ap-mech-rotational-inertia"]

    # Stage scope filters out Selective Compulsory models during Compulsory Book 1.
    b1_only = match_question_topics(
        "cn_hs_math",
        stem_text="已知不等式恒成立，且函数有两个零点。",
        stage_scope_filter={"必修一"},
    )
    assert "constant-existence-inequality" in {item["id"] for item in b1_only}
    assert "derivative-zeros-hidden-zero" not in {item["id"] for item in b1_only}
