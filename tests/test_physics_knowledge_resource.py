"""Validate resource structure/references, not scientific correctness.

Run with --noconftest; reads only public resource JSON and initializes no app.
Semantic accuracy is independently reviewed by a physics reviewer.
"""

import json
from pathlib import Path
import re


RESOURCES = Path(__file__).resolve().parents[1] / "qsmith" / "resources"
INITIAL_SLUGS = {
    "particle-approximation", "reference-frame", "displacement-distance",
    "average-instantaneous", "acceleration-velocity", "xt-slope", "vt-slope-area",
    "at-area", "constant-acceleration-domain", "freefall-initial",
    "vertical-return-phases", "braking-stop-boundary", "chase-relative-position",
    "piecewise-state-continuity", "force-agent-body", "contact-normal",
    "hooke-deformation", "static-friction-required", "limiting-static",
    "sliding-friction", "friction-direction", "thirdlaw-vs-balance",
    "vector-resolution", "equilibrium-components", "inertia-vs-force",
    "force-acceleration-components", "system-internal-force", "rope-length-constraint",
    "no-slip-contact", "loss-contact-boundary", "spring-rope-instant",
    "apparent-weight", "parameter-regime-boundary", "timing-velocity",
    "acceleration-fit", "force-mass-control", "force-calibration", "measurement-error",
}
CN_REVIEW_ADDITIONS = {
    "time-instant-interval", "rope-tension-relation",
    "vector-scalar-quantity-classification", "xt-graph-interpretation",
    "gravity-weight-mass", "center-of-mass", "deformation-elastic-plastic",
    "physical-quantity-units-dimensions",
}
AP_REVIEW_ADDITIONS = {"kinematics-constant-acceleration"}


def read_resource(relative):
    path = (RESOURCES / relative).resolve()
    assert path.is_relative_to(RESOURCES.resolve())
    return json.loads(path.read_text(encoding="utf-8"))


def test_manifest_preserves_math_and_course_identity():
    manifest = read_resource("knowledge_catalogs.json")
    assert manifest["schema_version"] == 1
    assert manifest["catalogs"]["cn_hs_math"] == "knowledge_points.json"
    assert manifest["catalogs"]["cn_hs_physics"] == "physics/knowledge_points/knowledge_points_cn_mechanics.v1.json"
    for course, relative in manifest["catalogs"].items():
        resource = read_resource(relative)
        if course != "cn_hs_math":
            assert resource["course_id"] == course


def test_initial_38_stable_identities_are_present():
    points = read_resource("physics/knowledge_points/knowledge_points_cn_mechanics.v1.json")["points"]
    assert len(INITIAL_SLUGS) == 38
    assert {"phys:cn_hs:mech:" + slug for slug in INITIAL_SLUGS} <= {p["code"] for p in points}


def test_reviewed_cn_additions_are_present_and_versioned():
    resource = read_resource("physics/knowledge_points/knowledge_points_cn_mechanics.v1.json")
    codes = {point["code"] for point in resource["points"]}
    assert len(CN_REVIEW_ADDITIONS) == 8
    assert {"phys:cn_hs:mech:" + slug for slug in CN_REVIEW_ADDITIONS} <= codes
    assert resource["taxonomy_version"] == "2026-12-12.rev3"


def test_reviewed_ap_addition_is_present():
    resource = read_resource("physics/knowledge_points/knowledge_points_ap_mechanics.v1.json")
    codes = {point["code"] for point in resource["points"]}
    assert {"phys:ap_c:mech:" + slug for slug in AP_REVIEW_ADDITIONS} <= codes


def test_physics_resources_have_valid_fields_course_codes_and_dependencies():
    manifest = read_resource("knowledge_catalogs.json")
    prefixes = {"cn_hs_physics": "phys:cn_hs:mech:",
                "ap_physics_c_mechanics": "phys:ap_c:mech:"}
    for course, relative in manifest["catalogs"].items():
        if course not in prefixes:
            continue
        resource = read_resource(relative)
        assert resource["schema_version"] == "qsmith-physics-knowledge-points-v1"
        assert resource["source"] == "qsmith"
        assert resource["scope"]["course_ids"] == [course]
        points = resource["points"]
        codes = {p["code"] for p in points}
        assert len(codes) == len(points)
        edges = {}
        for point in points:
            assert re.fullmatch(re.escape(prefixes[course]) + r"[a-z]+(?:-[a-z]+)*", point["code"])
            assert point["source"] == "qsmith"
            for key in ("name", "original_name"):
                assert isinstance(point[key], str) and point[key].strip()
            assert isinstance(point["aliases"], list)
            assert all(isinstance(alias, str) and alias.strip() for alias in point["aliases"])
            assert isinstance(point["curriculum_paths"], list)
            semantics = point["semantics"]
            assert isinstance(semantics["definition"], str) and semantics["definition"].strip()
            for key in ("include_when", "exclude_when"):
                assert isinstance(semantics[key], list) and semantics[key]
                assert all(isinstance(s, str) and s.strip() for s in semantics[key])
            prereqs = semantics["prerequisites"]
            edges[point["code"]] = []
            for key in ("required_all", "required_any"):
                refs = prereqs[key]
                assert isinstance(refs, list)
                assert len(set(refs)) == len(refs)
                assert set(refs) <= codes
                assert point["code"] not in refs
                edges[point["code"]].extend(refs)

        def visit(code, active, finished):
            assert code not in active, f"Cyclic prerequisite: {code}"
            if code in finished:
                return
            for dependency in edges[code]:
                visit(dependency, active | {code}, finished)
            finished.add(code)

        finished = set()
        for code in codes:
            visit(code, set(), finished)
