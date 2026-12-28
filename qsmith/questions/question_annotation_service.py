"""Prepare and apply teaching annotations within the caller's transaction.

Prepare must precede proposal construction: copy its revision identity into the
proposal, have a different actor review proposal_digest(proposal), then apply.
Neither entry point commits. The caller rolls back failures and commits success.
"""

import hashlib
import json
import os
from pathlib import Path
import stat

from sqlalchemy import select, update

from qsmith.paths import UPLOADS_DIR
from qsmith.storage.asset_security import resolve_upload_asset
from qsmith.storage.database import (
    KnowledgePoint, Question, QuestionAnnotationState, QuestionKnowledgePoint,
    QuestionTeachingFacet, _utcnow_naive,
)
from qsmith.storage.question_assets import embedded_question_assets, structured_question_assets
from qsmith.questions.complexity import compute_complexity_tier
from qsmith.questions.question_annotations import (
    AnnotationValidationError, POLICY_VERSION, SOURCE_JSON_FIELDS, SOURCE_TEXT_FIELDS,
    annotation_digest, catalog_digest, proposal_digest, source_fingerprint,
    validate_annotation_payload, validate_complexity_rubric, validate_independent_review,
)


def build_image_manifest(question, *, uploads_dir=UPLOADS_DIR):
    """Hash every source asset without hydration, restore, or out-of-root reads."""
    root = Path(uploads_dir).resolve()
    paths = question.get("image_paths") or []
    if isinstance(paths, str):
        paths = json.loads(paths)
    if not isinstance(paths, list):
        raise AnnotationValidationError("invalid_image_manifest")
    references = [
        *paths,
        *embedded_question_assets(*(question.get(key) or "" for key in ("content", "answer_markdown", "review"))),
        *structured_question_assets(
            question.get("content_tikz_assets"), question.get("answer_tikz_assets"),
            legacy_reference=question.get("tikz_reference_image_path") or "",
        ),
    ]
    manifest = {}
    for reference in references:
        path = resolve_upload_asset(
            reference, uploads_dir=root, url_prefix="/static/uploads", require_file=False,
        )
        canonical = "static/uploads/" + path.relative_to(root).as_posix()
        if canonical in manifest:
            continue
        try:
            # Recheck the resolver immediately before opening, then compare the
            # opened handle with the named regular file. Never follow symlinks.
            path = resolve_upload_asset(
                reference, uploads_dir=root, url_prefix="/static/uploads", require_file=False,
            )
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            manifest[canonical] = {"path": canonical, "sha256": "missing"}
            continue
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not os.path.samestat(before, path.stat(follow_symlinks=False)):
                raise AnnotationValidationError("image_changed")
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise AnnotationValidationError("image_changed")
        manifest[canonical] = {"path": canonical, "sha256": digest.hexdigest()}
    return [manifest[key] for key in sorted(manifest)]


def _question_snapshot(db, question_id):
    # Selecting columns bypasses potentially stale ORM identity-map contents.
    fields = ("id", *SOURCE_TEXT_FIELDS, *SOURCE_JSON_FIELDS)
    row = db.execute(select(*(Question.__table__.c[key] for key in fields)).where(
        Question.id == question_id,
    )).mappings().one_or_none()
    if row is None:
        raise AnnotationValidationError("question_not_found")
    return dict(row)


def _catalog(db, course_id):
    return [dict(row) for row in db.execute(select(
        *(KnowledgePoint.__table__.c[key] for key in (
            "code", "course_id", "name", "original_name", "source", "aliases",
        ))
    ).where(KnowledgePoint.course_id == course_id)).mappings()]


def _annotation_rows(db, question_id):
    points = []
    for row in db.execute(select(QuestionKnowledgePoint.__table__).where(
        QuestionKnowledgePoint.question_id == question_id,
    )).mappings():
        points.append({
            "code": row["point_code"], "role": row["role"],
            "status": row["status"], "position": row["position"],
            **{key: json.loads(row[key]) for key in (
                "scope", "evidence_source", "evidence", "reason", "origin",
            )},
        })
    facets = [dict(row) for row in db.execute(select(QuestionTeachingFacet.__table__).where(
        QuestionTeachingFacet.question_id == question_id,
    )).mappings()]
    return points, facets


def _lock_question(db, question_id):
    # A no-op write acquires SQLite's writer lock without committing or changing
    # source data. Source/catalog/annotation checks and writes share that lock.
    result = db.execute(update(Question).where(Question.id == question_id).values(id=Question.id))
    if result.rowcount != 1:
        raise AnnotationValidationError("question_not_found")


def _fresh_context(db, question_id, uploads_dir):
    question = _question_snapshot(db, question_id)
    points = _catalog(db, question["course_id"])
    manifest = build_image_manifest(question, uploads_dir=uploads_dir)
    digests = {
        "course_id": question["course_id"],
        "source_fingerprint": source_fingerprint(question, manifest),
        "catalog_digest": catalog_digest(points),
        "policy_version": POLICY_VERSION,
        "annotation_digest": annotation_digest(*_annotation_rows(db, question_id)),
    }
    return question, points, manifest, digests


def prepare_annotation_state(db, question, *, uploads_dir=UPLOADS_DIR):
    """Return a persisted revision guard to bind into a later proposal."""
    question_id = question["id"] if isinstance(question, dict) else question.id
    db.flush()
    _lock_question(db, question_id)
    _, _, manifest, digests = _fresh_context(db, question_id, uploads_dir)
    state = db.get(QuestionAnnotationState, question_id, populate_existing=True)
    missing = any(row["sha256"] == "missing" for row in manifest)
    if state is None:
        state = QuestionAnnotationState(
            question_id=question_id, generation=1, **digests,
            state="needs_evidence" if missing else "pending",
        )
        db.add(state)
    elif any(getattr(state, key) != value for key, value in digests.items()):
        state.generation += 1
        for key, value in digests.items():
            setattr(state, key, value)
        state.state = "needs_evidence" if missing else "stale"
        state.review_status = "pending"
        for key in ("proposal_digest", "batch_id", "annotator_id", "reviewer_id", "review_note"):
            setattr(state, key, "")
        state.updated_at = _utcnow_naive()
    db.flush()
    return state.to_dict()


def apply_reviewed_annotation(db, proposal, review, *, uploads_dir=UPLOADS_DIR):
    """Apply exactly one reviewed proposal or raise a stable validation error."""
    validate_independent_review(proposal, review)
    question_id = proposal.get("question_id")
    db.flush()
    _lock_question(db, question_id)
    question, points, manifest, digests = _fresh_context(db, question_id, uploads_dir)
    if proposal.get("course_id") != question["course_id"]:
        raise AnnotationValidationError("course_mismatch")
    if any(row["sha256"] == "missing" for row in manifest):
        raise AnnotationValidationError("needs_evidence")
    state = db.get(QuestionAnnotationState, question_id, populate_existing=True)
    if state is None:
        raise AnnotationValidationError("unprepared")
    if state.generation != proposal["generation"]:
        raise AnnotationValidationError("generation_changed")
    for key in ("course_id", "source_fingerprint", "catalog_digest", "policy_version"):
        if proposal[key] != digests[key] or getattr(state, key) != digests[key]:
            raise AnnotationValidationError("stale", f"stale:{key}")
    if state.annotation_digest != digests["annotation_digest"]:
        raise AnnotationValidationError("annotation_changed")
    validate_annotation_payload(proposal, question, points)
    digest = proposal_digest(proposal)
    if state.proposal_digest == digest and state.state == "reviewed":
        return {**state.to_dict(), "applied": False}
    if state.proposal_digest:
        raise AnnotationValidationError("generation_already_reviewed")

    # Preserve teacher-confirmed selections and unrelated historical suggestions.
    existing_points = db.scalars(select(QuestionKnowledgePoint).where(
        QuestionKnowledgePoint.question_id == question_id,
    )).all()
    preserved = set()
    for row in existing_points:
        if row.status == "confirmed" or json.loads(row.origin) != "reviewed_annotation":
            preserved.add(row.point_code)
        else:
            db.delete(row)
    existing_facets = db.scalars(select(QuestionTeachingFacet).where(
        QuestionTeachingFacet.question_id == question_id,
    )).all()
    preserved_facets = set()
    for row in existing_facets:
        if row.status == "confirmed" or row.origin not in {"reviewed_annotation", "ingestion_suggestion"}:
            preserved_facets.add((row.facet_type, row.content))
        else:
            db.delete(row)
    db.flush()
    for position, point in enumerate(proposal["knowledge_points"]):
        if point["code"] not in preserved:
            db.add(QuestionKnowledgePoint(
                question_id=question_id, point_code=point["code"],
                role=point["role"], status="suggested", position=position,
                evidence_source=json.dumps(point["evidence_source"], ensure_ascii=False),
                evidence=json.dumps(point["evidence_quote"], ensure_ascii=False),
                reason=json.dumps(point["reason"], ensure_ascii=False),
                origin=json.dumps("reviewed_annotation"),
            ))
    for position, facet in enumerate(proposal["facets"]):
        if (facet["facet_type"], facet["content"]) not in preserved_facets:
            db.add(QuestionTeachingFacet(
                question_id=question_id, course_id=question["course_id"],
                **facet, status="suggested", origin="reviewed_annotation", position=position,
            ))
    db.flush()
    # Assets can change outside SQLite; verify again before reporting success.
    if source_fingerprint(question, build_image_manifest(question, uploads_dir=uploads_dir)) != digests["source_fingerprint"]:
        raise AnnotationValidationError("stale", "stale:source_fingerprint")
    state.state = "reviewed"
    state.review_status = "approved"
    state.proposal_digest = digest
    state.annotation_digest = annotation_digest(*_annotation_rows(db, question_id))
    state.batch_id = proposal["batch_id"]
    state.annotator_id = proposal["annotator_id"]
    state.reviewer_id = review["reviewer_id"]
    state.review_note = review["note"]
    state.updated_at = _utcnow_naive()
    db.flush()
    # Reload after acquiring the writer lock so a stale ORM instance cannot
    # hide a teacher's manual complexity. The entire manual profile survives.
    owner = db.get(Question, question_id, populate_existing=True)
    if owner is not None:
        if "complexity_rubric" in proposal and owner.complexity_source != "manual":
            rubric = validate_complexity_rubric(proposal["complexity_rubric"])
            owner.complexity_rubric = rubric
            owner.complexity_tier = compute_complexity_tier(rubric)
            owner.complexity_source = "rubric_ai"
            db.flush()
        from qsmith.questions.derived_profile import sync_question_derived_profile
        sync_question_derived_profile(db, owner)
    return {**state.to_dict(), "applied": True}


def save_suggested_facets(db, question, facets, *, uploads_dir=UPLOADS_DIR):
    """Persist ingestion suggestions without claiming an independent review.

Only the five facet input fields are consumed. Teacher annotations and any
independently reviewed result survive automatic ingestion. Caller owns commit.
"""
    question_id = question["id"] if isinstance(question, dict) else question.id
    db.flush()
    _lock_question(db, question_id)
    existing_state = db.get(QuestionAnnotationState, question_id, populate_existing=True)
    reviewed = bool(existing_state and existing_state.proposal_digest)
    existing = db.scalars(select(QuestionTeachingFacet).where(
        QuestionTeachingFacet.question_id == question_id,
    )).all()
    reviewed = reviewed or any(row.origin == "reviewed_annotation" for row in existing)
    state_data = prepare_annotation_state(db, question, uploads_dir=uploads_dir)
    if reviewed:
        return {**state_data, "saved": 0}
    if not isinstance(facets, list) or any(not isinstance(row, dict) for row in facets):
        raise AnnotationValidationError("invalid_facets")
    clean = [{key: row[key] for key in (
        "facet_type", "content", "evidence_source", "evidence_quote", "confidence",
    ) if key in row} for row in facets]
    for facet in clean:
        if facet.get("evidence_source") == "review_markdown":
            facet["evidence_source"] = "review"
    snapshot, points, _, _ = _fresh_context(db, question_id, uploads_dir)
    payload = {
        **{key: state_data[key] for key in (
            "question_id", "generation", "course_id", "source_fingerprint", "catalog_digest", "policy_version",
        )},
        "batch_id": "ingestion", "annotator_id": "ingestion",
        "knowledge_points": [], "facets": clean,
    }
    validate_annotation_payload(payload, snapshot, points)
    seen = {(row.facet_type, row.content) for row in existing}
    position = max((row.position for row in existing), default=-1) + 1
    saved = 0
    for facet in clean:
        identity = (facet["facet_type"], facet["content"])
        if identity in seen:
            continue
        seen.add(identity)
        db.add(QuestionTeachingFacet(
            question_id=question_id, course_id=snapshot["course_id"], **facet,
            status="suggested", origin="ingestion_suggestion", position=position,
        ))
        position += 1
        saved += 1
    db.flush()
    state = db.get(QuestionAnnotationState, question_id)
    if saved and existing_state is not None:
        state.generation += 1
    state.annotation_digest = annotation_digest(*_annotation_rows(db, question_id))
    if state.state != "needs_evidence":
        state.state = "pending"
    state.review_status = "pending"
    state.updated_at = _utcnow_naive()
    db.flush()
    if saved:
        owner = db.get(Question, question_id)
        if owner is not None:
            from qsmith.questions.derived_profile import sync_question_derived_profile
            sync_question_derived_profile(db, owner)
    return {**state.to_dict(), "saved": saved}
