"""Offline annotation-batch orchestration around the per-question service.

Each function takes a caller-owned SQLAlchemy ``Session``. Mutating helpers
never commit: the CLI commits only after a fully successful write and rolls back
for dry-runs and failures, so an interrupted batch leaves the database unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from qsmith.paths import UPLOADS_DIR
from qsmith.storage.database import (
    Question, QuestionAnnotationState,
    QuestionKnowledgePoint, QuestionTeachingFacet,
)
from qsmith.questions.question_annotations import (
    AnnotationValidationError, DECISION_ALIASES, POLICY_VERSION,
    REVIEW_DECISION_FIELDS,
    normalize_external_review, proposal_digest, validate_complexity_rubric,
)
from qsmith.questions.question_annotation_service import (
    _catalog, _question_snapshot, apply_reviewed_annotation,
    build_image_manifest, prepare_annotation_state,
)


RAW_ANNOTATION_FIELDS = {
    "question_id", "course_id", "annotator_id", "state", "note",
    "knowledge_points", "facets", "complexity_rubric",
}


def _error(exc) -> dict:
    return {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}


def export_pending(
    db, *, course_id: str | None = None, limit: int | None = None,
    batch_id: str | None = None, uploads_dir=UPLOADS_DIR,
) -> dict:
    """Return a read-only snapshot of questions still awaiting annotation."""
    query = select(Question).order_by(Question.id)
    if course_id:
        query = query.where(Question.course_id == course_id)
    states = {
        row.question_id: row.to_dict()
        for row in db.scalars(select(QuestionAnnotationState)).all()
    }
    catalog: dict[str, list[dict]] = {}
    items: list[dict] = []
    for question in db.scalars(query).all():
        if limit is not None and len(items) >= limit:
            break
        state = states.get(question.id)
        if state and state["state"] == "reviewed":
            continue
        raw = {
            "id": question.id,
            "course_id": question.course_id,
            "content": question.content or "",
            "answer_markdown": question.answer_markdown or "",
            "review": question.review or "",
            "tikz_code": question.tikz_code or "",
            "tikz_reference_image_path": question.tikz_reference_image_path or "",
            "image_paths": question.image_paths,
            "content_tikz_assets": question.content_tikz_assets,
            "answer_tikz_assets": question.answer_tikz_assets,
        }
        if question.course_id not in catalog:
            catalog[question.course_id] = [
                {
                    "code": row["code"],
                    "name": row["name"],
                    "aliases": (
                        json.loads(row["aliases"])
                        if isinstance(row["aliases"], str)
                        else row["aliases"]
                    ),
                }
                for row in _catalog(db, question.course_id)
            ]
        item = {
            "question_id": question.id,
            "subject": question.subject,
            "course_id": question.course_id,
            "source": question.source or "",
            "question_type": question.question_type,
            "difficulty": question.difficulty,
            "annotation_status": state["state"] if state else "unprocessed",
            "image_manifest": build_image_manifest(raw, uploads_dir=uploads_dir),
            "content": raw["content"],
            "answer_markdown": raw["answer_markdown"],
            "review": raw["review"],
            "tikz_code": raw["tikz_code"],
            "tikz_reference_image_path": raw["tikz_reference_image_path"],
            "image_paths": raw["image_paths"],
            "content_tikz_assets": raw["content_tikz_assets"],
            "answer_tikz_assets": raw["answer_tikz_assets"],
        }
        if state:
            item["state"] = state
        items.append(item)
    return {
        "batch_id": batch_id or "",
        "policy_version": POLICY_VERSION,
        "catalog": catalog,
        "items": items,
        "total": len(items),
    }


def prepare_questions(
    db, question_ids, *, batch_id: str | None = None, uploads_dir=UPLOADS_DIR,
) -> tuple[list[dict], bool]:
    """Prepare revision guards; results are pending until the caller commits."""
    results = []
    all_ok = True
    for question_id in question_ids:
        try:
            state = prepare_annotation_state(
                db, {"id": question_id}, uploads_dir=uploads_dir,
            )
            results.append({
                "question_id": question_id,
                "ok": True,
                "state": state["state"],
                "generation": state["generation"],
                "course_id": state["course_id"],
                "source_fingerprint": state["source_fingerprint"],
                "catalog_digest": state["catalog_digest"],
                "policy_version": state["policy_version"],
                "review_status": state["review_status"],
            })
        except Exception as exc:
            all_ok = False
            results.append({"question_id": question_id, "ok": False, "error": _error(exc)})
    return results, all_ok


def validate_proposal(
    db, proposal, *, uploads_dir=UPLOADS_DIR,
) -> dict:
    """Validate one proposal without mutating the session."""
    from qsmith.questions.question_annotations import validate_annotation_payload
    try:
        question = _question_snapshot(db, proposal["question_id"])
        points = _catalog(db, question["course_id"])
        validate_annotation_payload(proposal, question, points)
        manifest = build_image_manifest(question, uploads_dir=uploads_dir)
        return {
            "question_id": proposal["question_id"],
            "ok": True,
            "course_id": question["course_id"],
            "missing_images": [
                row["path"] for row in manifest if row["sha256"] == "missing"
            ],
        }
    except Exception as exc:
        return {"ok": False, "error": _error(exc)}


def build_review(
    proposal, *, reviewer_id: str, note: str, status: str = "approved",
) -> dict:
    """Bind an independent reviewer identity to the exact proposal digest."""
    return {
        "question_id": proposal["question_id"],
        "generation": proposal["generation"],
        "proposal_digest": proposal_digest(proposal),
        "reviewer_id": reviewer_id,
        "status": status,
        "note": note,
    }


def _raw_annotation_row(raw) -> None:
    if not isinstance(raw, dict):
        raise AnnotationValidationError("invalid_raw_annotation")
    if not set(raw).issubset(RAW_ANNOTATION_FIELDS):
        raise AnnotationValidationError("invalid_raw_annotation_fields")
    question_id = raw.get("question_id")
    if type(question_id) is not int or question_id <= 0:
        raise AnnotationValidationError("invalid_identity")
    if not isinstance(raw.get("annotator_id"), str) or not raw["annotator_id"].strip():
        raise AnnotationValidationError("invalid_identity")
    if not isinstance(raw.get("knowledge_points", []), list):
        raise AnnotationValidationError("invalid_annotations")
    if not isinstance(raw.get("facets", []), list):
        raise AnnotationValidationError("invalid_annotations")
    if "complexity_rubric" in raw:
        validate_complexity_rubric(raw["complexity_rubric"])


def assemble_proposals(
    db, raw_rows, *, batch_id: str = "", uploads_dir=UPLOADS_DIR,
) -> list[dict]:
    """Turn raw annotator output into exact proposals, discarding state/note."""
    proposals = []
    for raw in raw_rows:
        _raw_annotation_row(raw)
        question_id = raw["question_id"]
        state = prepare_annotation_state(
            db, {"id": question_id}, uploads_dir=uploads_dir,
        )
        raw_course = raw.get("course_id")
        if raw_course not in (None, "") and raw_course != state["course_id"]:
            raise AnnotationValidationError("course_mismatch")
        proposals.append({
            "question_id": state["question_id"],
            "generation": state["generation"],
            "course_id": state["course_id"],
            "source_fingerprint": state["source_fingerprint"],
            "catalog_digest": state["catalog_digest"],
            "policy_version": state["policy_version"],
            "batch_id": batch_id,
            "annotator_id": raw["annotator_id"],
            "knowledge_points": raw.get("knowledge_points", []),
            "facets": raw.get("facets", []),
            **({"complexity_rubric": dict(raw["complexity_rubric"])}
               if "complexity_rubric" in raw else {}),
        })
    return proposals


def bind_review(
    proposal, *, reviewer_id: str, note: str = "", status: str = "approved",
) -> dict:
    """Bind a real reviewer after the proposal digest is frozen."""
    if not isinstance(status, str) or status.strip().lower() not in DECISION_ALIASES:
        raise AnnotationValidationError("invalid_review_decision")
    decision = DECISION_ALIASES[status.strip().lower()]
    if decision != "approved":
        raise AnnotationValidationError("review_not_approved")
    reviewer = str(reviewer_id or "").strip()
    if not reviewer or reviewer == str(proposal.get("annotator_id", "")).strip():
        raise AnnotationValidationError("review_not_independent")
    return build_review(proposal, reviewer_id=reviewer, note=note, status="approved")


def bind_reviews(proposals, manifest) -> list[dict]:
    """Bind per-question reviewer identities from a real review manifest."""
    by_question = {}
    for entry in manifest:
        if not isinstance(entry, dict):
            raise AnnotationValidationError("invalid_review_payload")
        question_id = entry.get("question_id")
        if type(question_id) is not int or question_id <= 0:
            raise AnnotationValidationError("review_identity_mismatch")
        by_question[question_id] = entry
    reviews = []
    for proposal in proposals:
        entry = by_question.get(proposal["question_id"])
        if entry is None:
            raise AnnotationValidationError("review_missing")
        decision_fields = [field for field in REVIEW_DECISION_FIELDS if field in entry]
        if len(decision_fields) != 1:
            raise AnnotationValidationError("ambiguous_review_decision")
        decision_field = decision_fields[0]
        raw_decision = entry[decision_field]
        if not isinstance(raw_decision, str) or raw_decision.strip().lower() not in DECISION_ALIASES:
            raise AnnotationValidationError("invalid_review_decision")
        reviews.append(bind_review(
            proposal,
            reviewer_id=entry.get("reviewer_id") or entry.get("reviewer") or "",
            note=entry.get("note") or entry.get("comment") or "",
            status=raw_decision,
        ))
    return reviews


def apply_proposals(
    db, proposal_reviews, *, uploads_dir=UPLOADS_DIR,
) -> tuple[list[dict], bool]:
    """Apply reviewed proposals without committing; rollback on any failure."""
    results = []
    all_ok = True
    for proposal, review in proposal_reviews:
        question_id = proposal.get("question_id")
        try:
            result = apply_reviewed_annotation(
                db, proposal, review, uploads_dir=uploads_dir,
            )
            results.append({
                "question_id": question_id,
                "ok": True,
                "applied": result["applied"],
                "state": result["state"],
                "review_status": result["review_status"],
                "proposal_digest": proposal_digest(proposal),
            })
        except Exception as exc:
            all_ok = False
            results.append({"question_id": question_id, "ok": False, "error": _error(exc)})
    return results, all_ok


def verify_questions(
    db, question_ids, *, uploads_dir=UPLOADS_DIR,
) -> list[dict]:
    """Read back persisted states and relations without mutating anything."""
    results = []
    for question_id in question_ids:
        state = db.get(QuestionAnnotationState, question_id)
        points = db.scalars(select(QuestionKnowledgePoint).where(
            QuestionKnowledgePoint.question_id == question_id,
        )).all()
        facets = db.scalars(select(QuestionTeachingFacet).where(
            QuestionTeachingFacet.question_id == question_id,
        )).all()
        point_rows = [
            {"code": row.point_code, "role": row.role, "status": row.status}
            for row in points
        ]
        facet_rows = [row.to_dict() for row in facets]
        processed = state is not None
        reviewed = bool(state and state.state == "reviewed")
        results.append({
            "question_id": question_id,
            "processed": processed,
            "annotation_status": state.state if state else "unprocessed",
            "reviewed_empty": reviewed and not point_rows and not facet_rows,
            "state": state.to_dict() if state else None,
            "points": point_rows,
            "facets": facet_rows,
        })
    return results


def load_json_file(path: str | Path) -> object:
    """Load one JSON value, rejecting non-object/array top-level shapes."""
    with open(path, "r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, (dict, list)):
        raise ValueError(f"{path} 顶层必须是 JSON 对象或数组")
    return value


def _as_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    raise ValueError("顶层必须是 JSON 对象或数组")


def load_proposal_reviews(proposal_path, review_path) -> list[tuple[dict, dict]]:
    """Pair and normalize proposal and review JSON files.

    External review files may use ``decision``/``verdict``/``status`` and the
    accepted ``approved``/``pass``/``rejected``/``needs_fix``/``needs_evidence``
    values. Unknown decisions are rejected, never silently treated as approved.
    Every review must carry an explicit ``proposal_digest``.
    """
    proposals = _as_list(load_json_file(proposal_path))
    reviews = _as_list(load_json_file(review_path))
    if len(proposals) != len(reviews):
        raise ValueError(
            f"proposal 与 review 数量不一致: {len(proposals)} != {len(reviews)}"
        )
    pairs = []
    for proposal, review in zip(proposals, reviews):
        if not isinstance(proposal, dict):
            raise ValueError("proposal 必须是 JSON 对象")
        pairs.append((proposal, normalize_external_review(review, proposal)))
    return pairs


def load_checkpoint(path: str | Path) -> dict:
    """Read a batch checkpoint, treating a missing file as empty."""
    checkpoint = Path(path)
    if not checkpoint.exists():
        return {}
    value = json.loads(checkpoint.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} checkpoint 顶层必须是 JSON 对象")
    return value


def save_checkpoint(path: str | Path, entries: dict) -> None:
    """Atomically replace a batch checkpoint file."""
    checkpoint = Path(path)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    temporary = checkpoint.with_suffix(checkpoint.suffix + ".tmp")
    temporary.write_text(
        json.dumps(entries, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    temporary.replace(checkpoint)
