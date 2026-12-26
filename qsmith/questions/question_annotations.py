"""Pure digests and validation for independently reviewed teaching annotations.

No database, filesystem or model calls. Callers supply raw question fields and
an image manifest whose paths have already passed the upload boundary checks.
"""

from collections.abc import Mapping
import hashlib
import json
import math

from qsmith.questions.complexity import RUBRIC_AXES, compute_complexity_tier, normalize_rubric

POLICY_VERSION = "teaching-annotation-v1"
FACET_TYPES = frozenset({"core", "condition", "method", "pitfall"})
EVIDENCE_SOURCES = frozenset({"content", "answer_markdown", "review", "inferred"})
STATE_VALUES = frozenset({"pending", "reviewed", "stale", "needs_evidence"})
REVIEW_STATUSES = frozenset({"pending", "approved", "rejected"})
REVIEW_DECISION_FIELDS = ("decision", "verdict", "status")
DECISION_ALIASES = {
    "approved": "approved",
    "pass": "approved",
    "rejected": "rejected",
    "needs_fix": "needs_fix",
    "needs_evidence": "needs_evidence",
}
SOURCE_TEXT_FIELDS = (
    "content", "answer_markdown", "review", "course_id",
    "tikz_code", "tikz_reference_image_path",
)
SOURCE_JSON_FIELDS = ("image_paths", "content_tikz_assets", "answer_tikz_assets")


class AnnotationValidationError(ValueError):
    """Stable code for callers; messages never include source question text."""

    def __init__(self, code, message=None):
        self.code = code
        super().__init__(message or code)


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


def source_fingerprint(question: Mapping, image_manifest=None) -> str:
    """Hash exact source strings and sorted {path, sha256} image records."""
    manifest = [
        {"path": row["path"], "sha256": row["sha256"]}
        for row in (image_manifest or [])
    ]
    structured = {}
    for key in SOURCE_JSON_FIELDS:
        value = question.get(key)
        if isinstance(value, str):
            value = json.loads(value)
        if value is None:
            value = []
        structured[key] = value
    return _digest({
        **{key: question.get(key) for key in SOURCE_TEXT_FIELDS},
        **structured,
        "image_manifest": sorted(manifest, key=lambda row: (row["path"], row["sha256"])),
    })


def catalog_digest(points) -> str:
    """Hash the current course's full point catalogue, independent of order."""
    rows = []
    for point in points:
        aliases = point.get("aliases", [])
        if isinstance(aliases, str):
            aliases = json.loads(aliases)
        rows.append({
            **{key: point.get(key) for key in (
                "code", "course_id", "name", "original_name", "source",
            )},
            "aliases": sorted(aliases),
        })
    return _digest(sorted(rows, key=lambda row: row["code"]))


def proposal_digest(proposal: Mapping) -> str:
    """Bind the entire proposal, including identities and array order."""
    return _digest(dict(proposal))


def annotation_digest(knowledge_points, facets) -> str:
    """Hash persisted annotation values, excluding surrogate row identities."""
    point_fields = (
        "code", "role", "status", "position", "scope",
        "evidence_source", "evidence", "reason", "origin",
    )
    facet_fields = (
        "facet_type", "content", "evidence_source", "evidence_quote",
        "status", "confidence", "origin", "position",
    )
    points = [{key: row.get(key) for key in point_fields} for row in knowledge_points]
    facet_rows = [{key: row.get(key) for key in facet_fields} for row in facets]
    return _digest({
        "knowledge_points": sorted(points, key=lambda row: row["code"]),
        "facets": sorted(facet_rows, key=lambda row: json.dumps(row, sort_keys=True)),
    })


def annotation_stale_reasons(
    state, *, source_fingerprint, catalog_digest,
    policy_version=POLICY_VERSION, annotation_digest=None,
) -> list[str]:
    if not state:
        return ["unannotated"]
    reasons = [
        reason for key, value, reason in (
            ("source_fingerprint", source_fingerprint, "source_changed"),
            ("catalog_digest", catalog_digest, "catalog_changed"),
            ("policy_version", policy_version, "policy_changed"),
        ) if state.get(key) != value
    ]
    if annotation_digest is not None and state.get("annotation_digest") != annotation_digest:
        reasons.append("annotation_changed")
    if state.get("state") == "stale":
        reasons.append("state_stale")
    if state.get("state") == "needs_evidence":
        reasons.append("needs_evidence")
    return reasons


def _require(condition, code, message=None):
    if not condition:
        raise AnnotationValidationError(code, message)


def _text(value, *, empty=False):
    return isinstance(value, str) and (empty or bool(value.strip()))


def _evidence(item, question):
    source = item.get("evidence_source")
    quote = item.get("evidence_quote")
    _require(source in EVIDENCE_SOURCES and isinstance(quote, str), "invalid_evidence")
    if quote:
        _require(source != "inferred" and quote in (question.get(source) or ""), "invalid_quote")
    else:
        _require(source == "inferred", "inference_required")


def validate_complexity_rubric(value) -> dict:
    """Require a complete optional rubric without silently dropping fields.

    Omit the proposal field to leave persisted complexity untouched. An explicit
    rubric must be an object with all four axes and an optional valid basis.
    Keep the original proposal unchanged so its exact value stays review-bound.
    """
    _require(isinstance(value, Mapping), "invalid_complexity_rubric")
    _require(set(RUBRIC_AXES).issubset(value)
             and set(value).issubset({*RUBRIC_AXES, "basis"}), "invalid_complexity_rubric")
    try:
        rubric = normalize_rubric(value)
    except ValueError as exc:
        raise AnnotationValidationError("invalid_complexity_rubric") from exc
    _require(compute_complexity_tier(rubric) is not None, "invalid_complexity_rubric")
    return rubric


def validate_annotation_payload(proposal: Mapping, question: Mapping, points) -> None:
    """Validate identities, course-scoped point codes and literal evidence."""
    _require(isinstance(proposal, Mapping), "invalid_payload")
    required = {
        "question_id", "generation", "course_id", "source_fingerprint",
        "catalog_digest", "policy_version", "batch_id", "annotator_id",
        "knowledge_points", "facets",
    }
    _require(required.issubset(proposal)
             and set(proposal).issubset(required | {"complexity_rubric"}), "invalid_payload_fields")
    if "complexity_rubric" in proposal:
        validate_complexity_rubric(proposal["complexity_rubric"])
    _require(type(proposal["question_id"]) is int and proposal["question_id"] > 0, "invalid_identity")
    _require(type(proposal["generation"]) is int and proposal["generation"] > 0, "invalid_generation")
    _require(proposal["question_id"] == question["id"], "question_mismatch")
    _require(proposal["course_id"] == question["course_id"], "course_mismatch")
    for key in ("course_id", "batch_id", "annotator_id", "policy_version"):
        _require(_text(proposal[key]) and len(proposal[key]) <= 200, "invalid_identity")
    for key in ("source_fingerprint", "catalog_digest"):
        _require(isinstance(proposal[key], str) and len(proposal[key]) == 64
                 and all(c in "0123456789abcdef" for c in proposal[key]), "invalid_digest")
    _require(proposal["policy_version"] == POLICY_VERSION, "policy_changed")
    _require(isinstance(proposal["knowledge_points"], list)
             and isinstance(proposal["facets"], list), "invalid_annotations")
    allowed = {point["code"] for point in points if point["course_id"] == proposal["course_id"]}
    seen = set()
    for point in proposal["knowledge_points"]:
        _require(isinstance(point, Mapping) and set(point) == {
            "code", "role", "evidence_source", "evidence_quote", "reason",
        }, "invalid_point_fields")
        code = point["code"]
        _require(isinstance(code, str) and code in allowed and code not in seen, "invalid_point")
        seen.add(code)
        role = point["role"]
        _require(role in {"main", "auxiliary"}, "invalid_role")
        if role == "auxiliary":
            _require(
                point["evidence_source"] in {"answer_markdown", "review"},
                "invalid_auxiliary_evidence",
            )
        _require(_text(point["reason"], empty=True), "invalid_reason")
        _evidence(point, question)
    for facet in proposal["facets"]:
        _require(isinstance(facet, Mapping) and set(facet).issubset({
            "facet_type", "content", "evidence_source", "evidence_quote", "confidence",
        }), "invalid_facet_fields")
        _require(facet.get("facet_type") in FACET_TYPES and _text(facet.get("content")), "invalid_facet")
        confidence = facet.get("confidence")
        _require(confidence is None or (
            type(confidence) in (float, int) and math.isfinite(confidence) and 0 <= confidence <= 1
        ), "invalid_confidence")
        _evidence(facet, question)


def validate_independent_review(proposal: Mapping, review: Mapping) -> None:
    """An approved review must name a different actor and the exact proposal."""
    _require(isinstance(review, Mapping) and set(review) == {
        "question_id", "generation", "proposal_digest", "reviewer_id", "status", "note",
    }, "invalid_review_fields")
    _require(type(review["question_id"]) is int and type(review["generation"]) is int
             and review["question_id"] == proposal["question_id"]
             and review["generation"] == proposal["generation"], "review_identity_mismatch")
    _require(_text(review["reviewer_id"]) and len(review["reviewer_id"]) <= 200
             and review["reviewer_id"].strip() != proposal["annotator_id"].strip(), "review_not_independent")
    _require(review["status"] == "approved", "review_not_approved")
    _require(_text(review["note"], empty=True), "invalid_review_note")
    _require(review["proposal_digest"] == proposal_digest(proposal), "proposal_changed")


def normalize_external_review(review: Mapping, proposal: Mapping) -> dict:
    """Normalize an external review file to the strict internal schema.

    The caller must supply an explicit ``proposal_digest`` bound to the frozen
    proposal. It is never back-filled from ``proposal``, so a missing digest is
    rejected and a tampered proposal still fails ``proposal_changed``.
    """
    _require(isinstance(review, Mapping), "invalid_review_payload")
    present = [field for field in REVIEW_DECISION_FIELDS if field in review]
    _require(len(present) == 1, "ambiguous_review_decision")
    raw_decision = review[present[0]]
    _require(isinstance(raw_decision, str), "invalid_review_decision")
    decision = DECISION_ALIASES.get(raw_decision.strip().lower())
    _require(
        decision is not None,
        "invalid_review_decision",
        "无法识别的审核决策值，仅接受 approved/pass/rejected/needs_fix/needs_evidence",
    )
    raw_digest = review.get("proposal_digest")
    _require(isinstance(raw_digest, str) and bool(raw_digest.strip()), "missing_proposal_digest")
    return {
        "question_id": review.get("question_id", proposal.get("question_id")),
        "generation": review.get("generation", proposal.get("generation")),
        "proposal_digest": raw_digest,
        "reviewer_id": review.get("reviewer_id") or review.get("reviewer") or "",
        "status": decision,
        "note": review.get("note") or review.get("comment") or "",
    }
