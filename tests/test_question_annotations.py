"""Synthetic annotation tests; execute in an isolated source copy."""

import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from qsmith.questions.question_annotations import (
    AnnotationValidationError, POLICY_VERSION, annotation_stale_reasons,
    catalog_digest, normalize_external_review, proposal_digest,
    source_fingerprint, validate_independent_review, validate_annotation_payload,
)
from qsmith.questions.question_annotation_batch import (
    apply_proposals, assemble_proposals, bind_review,
)
from qsmith.questions.question_annotation_service import (
    apply_reviewed_annotation, build_image_manifest, prepare_annotation_state,
    save_suggested_facets,
)
from qsmith.storage.database import (
    Base, KnowledgePoint, Question, QuestionAnnotationState, QuestionDerivedProfile,
    QuestionKnowledgePoint, QuestionTeachingFacet,
)


@pytest.fixture
def annotation_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'synthetic.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        question = Question(
            content="A block slides on a smooth plane.", answer_markdown="Apply Newton's second law.",
            review="Check the force direction.", course_id="cn_hs_physics", subject="physics",
        )
        db.add_all([
            question,
            KnowledgePoint(code="phys:cn_hs:mech:newton", course_id="cn_hs_physics",
                           name="Newton", original_name="Newton", source="qsmith"),
            KnowledgePoint(code="math-point", name="Math", original_name="Math", source="qsmith"),
        ])
        db.commit()
        yield db, question, tmp_path
    engine.dispose()


def _proposal(db, question, uploads):
    state = prepare_annotation_state(db, question, uploads_dir=uploads)
    return {
        **{key: state[key] for key in (
            "question_id", "generation", "course_id", "source_fingerprint", "catalog_digest", "policy_version",
        )},
        "batch_id": "synthetic-batch", "annotator_id": "annotator-a",
        "knowledge_points": [{
            "code": "phys:cn_hs:mech:newton", "role": "main",
            "evidence_source": "answer_markdown", "evidence_quote": "Newton's second law", "reason": "force law",
        }],
        "facets": [{
            "facet_type": "condition", "content": "smooth plane",
            "evidence_source": "content", "evidence_quote": "smooth plane", "confidence": None,
        }, {
            "facet_type": "pitfall", "content": "Avoid inventing friction.",
            "evidence_source": "inferred", "evidence_quote": "",
        }],
    }


def _review(proposal, **changes):
    return {
        "question_id": proposal["question_id"], "generation": proposal["generation"],
        "proposal_digest": proposal_digest(proposal), "reviewer_id": "reviewer-b",
        "status": "approved", "note": "Reviewed source.",
        **changes,
    }


def test_fingerprints_preserve_raw_source_and_bind_tikz_assets():
    question = dict(content="x = 1", answer_markdown="", review="", course_id="cn_hs_physics")
    base = source_fingerprint(question)
    for key in ("content", "answer_markdown", "review", "course_id", "tikz_code", "tikz_reference_image_path"):
        assert source_fingerprint({**question, key: "changed"}) != base
    for key in ("image_paths", "content_tikz_assets", "answer_tikz_assets"):
        assert source_fingerprint({**question, key: ["changed"]}) != base
    manifest = [{"path": "static/uploads/a.png", "sha256": "one"}]
    assert source_fingerprint(question, manifest) != source_fingerprint(question, [{**manifest[0], "sha256": "two"}])
    assert source_fingerprint({**question, "image_paths": "[]"}) == source_fingerprint({**question, "image_paths": []})
    points = [{"code": "b", "course_id": "physics", "aliases": ["z", "a"]}, {"code": "a", "aliases": []}]
    assert catalog_digest(points) == catalog_digest(list(reversed(points)))
    assert catalog_digest(points) != catalog_digest([{**points[0], "name": "new"}, points[1]])


def test_source_fingerprint_treats_missing_and_null_json_fields_equally():
    question = dict(content="x = 1", answer_markdown="", review="", course_id="cn_hs_physics")
    assert source_fingerprint(question) == source_fingerprint({**question, "image_paths": None})
    assert source_fingerprint(question) == source_fingerprint({**question, "content_tikz_assets": None})
    assert source_fingerprint(question) == source_fingerprint({**question, "answer_tikz_assets": None})
    assert source_fingerprint(question) == source_fingerprint({**question, "image_paths": []})
    assert source_fingerprint(question) == source_fingerprint({**question, "content_tikz_assets": "null"})


def test_external_review_missing_digest_is_rejected_without_backfill():
    proposal = {
        "question_id": 1, "generation": 1, "course_id": "cn_hs_physics",
        "source_fingerprint": "a" * 64, "catalog_digest": "b" * 64,
        "policy_version": POLICY_VERSION, "batch_id": "b", "annotator_id": "a",
        "knowledge_points": [], "facets": [],
    }
    with pytest.raises(AnnotationValidationError) as error:
        normalize_external_review({"reviewer_id": "r", "status": "approved"}, proposal)
    assert error.value.code == "missing_proposal_digest"


def test_bind_review_generates_digest_after_freeze_and_rejects_tamper():
    proposal = {
        "question_id": 1, "generation": 1, "course_id": "cn_hs_physics",
        "source_fingerprint": "a" * 64, "catalog_digest": "b" * 64,
        "policy_version": POLICY_VERSION, "batch_id": "b", "annotator_id": "a",
        "knowledge_points": [], "facets": [],
    }
    review = bind_review(proposal, reviewer_id="reviewer-b", note="checked")
    assert review["proposal_digest"] == proposal_digest(proposal)
    validate_independent_review(proposal, review)
    mutated = {**proposal, "facets": [{
        "facet_type": "core", "content": "new", "evidence_source": "inferred",
        "evidence_quote": "",
    }]}
    with pytest.raises(AnnotationValidationError) as error:
        validate_independent_review(mutated, review)
    assert error.value.code == "proposal_changed"


def test_raw_annotation_assembler_generates_exact_proposal(annotation_db):
    db, question, uploads = annotation_db
    raw = {
        "question_id": question.id,
        "course_id": "cn_hs_physics",
        "annotator_id": "annotator-a",
        "state": "pending",
        "note": "discard me",
        "knowledge_points": [{
            "code": "phys:cn_hs:mech:newton", "role": "main",
            "evidence_source": "answer_markdown", "evidence_quote": "Newton's second law",
            "reason": "force law",
        }],
        "facets": [],
    }
    proposals = assemble_proposals(db, [raw], batch_id="synthetic-batch", uploads_dir=uploads)
    proposal = proposals[0]
    assert set(proposal) == {
        "question_id", "generation", "course_id", "source_fingerprint",
        "catalog_digest", "policy_version", "batch_id", "annotator_id",
        "knowledge_points", "facets",
    }
    assert "state" not in proposal and "note" not in proposal
    assert proposal["annotator_id"] == "annotator-a"
    assert proposal["knowledge_points"] == raw["knowledge_points"]


def test_apply_is_idempotent_and_does_not_commit(annotation_db):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    db.commit()
    before_content = question.content
    result = apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert result["applied"] is True and result["state"] == "reviewed"
    assert apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)["applied"] is False
    assert len(db.scalars(select(QuestionTeachingFacet)).all()) == 2
    point = db.scalar(select(QuestionKnowledgePoint))
    assert json.loads(point.evidence) == "Newton's second law"
    assert point.status == "suggested"
    assert question.content == before_content
    db.rollback()
    assert db.scalar(select(QuestionTeachingFacet)) is None
    assert db.get(QuestionAnnotationState, question.id).state == "pending"


def test_generation_already_reviewed_rejects_different_proposal(annotation_db):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    different = {**proposal, "facets": [{**proposal["facets"][0], "content": "different facet"}]}
    with pytest.raises(AnnotationValidationError) as error:
        apply_reviewed_annotation(db, different, _review(different), uploads_dir=uploads)
    assert error.value.code == "generation_already_reviewed"


@pytest.mark.parametrize("change,code", [
    ("self_review", "review_not_independent"), ("hash", "proposal_changed"),
    ("question", "question_mismatch"), ("generation", "generation_changed"),
    ("course", "course_mismatch"), ("foreign_point", "invalid_point"),
    ("quote", "invalid_quote"), ("noncontinuous", "invalid_quote"),
    ("empty_quote", "inference_required"), ("nan", "invalid_confidence"),
    ("duplicate_point", "invalid_point"), ("unapproved", "review_not_approved"),
])
def test_rejects_bad_proposal_without_annotations(annotation_db, change, code):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    if change == "question":
        # A different real identity must fail before applying any relations.
        original = proposal["question_id"]
        proposal["question_id"] = original + 999
        code = "question_not_found"
    if change == "generation":
        proposal["generation"] += 1
    if change == "course":
        proposal["course_id"] = "cn_hs_math"
    if change == "foreign_point":
        proposal["knowledge_points"][0]["code"] = "math-point"
    if change == "duplicate_point":
        proposal["knowledge_points"] *= 2
    if change == "quote":
        proposal["facets"][0]["evidence_quote"] = "rough plane"
    if change == "noncontinuous":
        proposal["facets"][0]["evidence_quote"] = "block plane"
    if change == "empty_quote":
        proposal["facets"][0]["evidence_quote"] = ""
    review = _review(proposal)
    if change == "nan":
        # Hash validation rejects non-finite JSON before any write.
        proposal["facets"][0]["confidence"] = float("nan")
        with pytest.raises(ValueError):
            apply_reviewed_annotation(db, proposal, review, uploads_dir=uploads)
        return
    if change == "self_review":
        review["reviewer_id"] = proposal["annotator_id"]
    if change == "hash":
        proposal["facets"][0]["content"] = "mutated after review"
    if change == "unapproved":
        review["status"] = "rejected"
    with pytest.raises(AnnotationValidationError) as error:
        apply_reviewed_annotation(db, proposal, review, uploads_dir=uploads)
    assert error.value.code == code
    assert db.scalar(select(QuestionTeachingFacet)) is None


@pytest.mark.parametrize("source,quote", [
    ("content", "smooth plane"),
    ("inferred", ""),
])
def test_auxiliary_point_rejects_content_and_inferred_evidence(annotation_db, source, quote):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    proposal["knowledge_points"][0]["role"] = "auxiliary"
    proposal["knowledge_points"][0]["evidence_source"] = source
    proposal["knowledge_points"][0]["evidence_quote"] = quote
    with pytest.raises(AnnotationValidationError) as error:
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert error.value.code == "invalid_auxiliary_evidence"
    assert db.scalar(select(QuestionTeachingFacet)) is None


@pytest.mark.parametrize("source,quote", [
    ("answer_markdown", "Newton's second law"),
    ("review", "Check the force direction."),
])
def test_auxiliary_point_accepts_answer_and_review_evidence(annotation_db, source, quote):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    proposal["knowledge_points"][0]["role"] = "auxiliary"
    proposal["knowledge_points"][0]["evidence_source"] = source
    proposal["knowledge_points"][0]["evidence_quote"] = quote
    result = apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert result["state"] == "reviewed"


@pytest.mark.parametrize("field", ["content", "answer_markdown", "review", "tikz_code", "image"])
def test_source_change_rejects_old_review(annotation_db, field):
    db, question, uploads = annotation_db
    image = uploads / "block.png"
    image.write_bytes(b"synthetic-image-1")
    question.image_paths = ["static/uploads/block.png"]
    db.commit()
    proposal = _proposal(db, question, uploads)
    if field == "image":
        image.write_bytes(b"synthetic-image-2")
    else:
        setattr(question, field, "changed")
    with pytest.raises(AnnotationValidationError, match="stale"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    state = prepare_annotation_state(db, question, uploads_dir=uploads)
    assert state["generation"] == proposal["generation"] + 1
    assert state["state"] == "stale" and state["review_status"] == "pending"


def test_catalog_change_and_manual_facet_change_conflict(annotation_db):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    point = db.get(KnowledgePoint, "phys:cn_hs:mech:newton")
    point.name = "Revised identity"
    with pytest.raises(AnnotationValidationError, match="stale"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    proposal = _proposal(db, question, uploads)
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    db.scalar(select(QuestionTeachingFacet)).content = "Teacher edit"
    with pytest.raises(AnnotationValidationError, match="annotation_changed"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)


def test_confirmed_labels_survive_and_empty_review_is_distinct(annotation_db):
    db, question, uploads = annotation_db
    db.add(QuestionKnowledgePoint(
        question_id=question.id, point_code="phys:cn_hs:mech:newton",
        status="confirmed", role="auxiliary", evidence=json.dumps("teacher source"),
    ))
    db.add(QuestionTeachingFacet(
        question_id=question.id, course_id=question.course_id, facet_type="core",
        content="Teacher objective", evidence_source="inferred", evidence_quote="",
        status="confirmed", origin="teacher", position=0,
    ))
    proposal = _proposal(db, question, uploads)
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    point = db.scalar(select(QuestionKnowledgePoint))
    assert point.status == "confirmed" and point.role == "auxiliary"
    assert json.loads(point.evidence) == "teacher source"
    assert db.scalar(select(QuestionTeachingFacet).where(QuestionTeachingFacet.status == "confirmed")).content == "Teacher objective"
    # A new empty question can be explicitly reviewed without fabricating tags.
    empty = Question(content="No teaching tags", course_id="cn_hs_physics")
    db.add(empty)
    db.flush()
    proposal = _proposal(db, empty, uploads)
    proposal["knowledge_points"] = []
    proposal["facets"] = []
    result = apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert result["state"] == "reviewed" and result["review_status"] == "approved"
    assert annotation_stale_reasons(None, source_fingerprint="", catalog_digest="") == ["unannotated"]


def test_suggested_teacher_facet_survives_reviewed_application(annotation_db):
    db, question, uploads = annotation_db
    db.add(QuestionTeachingFacet(
        question_id=question.id, course_id=question.course_id, facet_type="method",
        content="Teacher suggested method", evidence_source="inferred", evidence_quote="",
        status="suggested", confidence=None, origin="teacher", position=0,
    ))
    proposal = _proposal(db, question, uploads)
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    facets = db.scalars(select(QuestionTeachingFacet)).all()
    assert {(f.facet_type, f.content, f.origin, f.status) for f in facets} == {
        ("method", "Teacher suggested method", "teacher", "suggested"),
        ("condition", "smooth plane", "reviewed_annotation", "suggested"),
        ("pitfall", "Avoid inventing friction.", "reviewed_annotation", "suggested"),
    }


def test_missing_image_needs_evidence_and_never_approved(annotation_db):
    db, question, uploads = annotation_db
    question.image_paths = ["static/uploads/absent.png"]
    proposal = _proposal(db, question, uploads)
    assert db.get(QuestionAnnotationState, question.id).state == "needs_evidence"
    with pytest.raises(AnnotationValidationError, match="needs_evidence"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert db.get(QuestionAnnotationState, question.id).review_status == "pending"


def test_manifest_covers_review_and_tikz_and_rejects_escape(tmp_path):
    for name in ("body", "answer", "review", "render", "reference", "legacy"):
        (tmp_path / f"{name}.png").write_bytes(name.encode())
    question = {
        "content": "![](static/uploads/body.png)",
        "answer_markdown": "![](static/uploads/answer.png)",
        "review": "![](static/uploads/review.png)",
        "content_tikz_assets": [{
            "image_path": "static/uploads/render.png",
            "reference_image_path": "static/uploads/reference.png",
        }],
        "tikz_reference_image_path": "static/uploads/legacy.png",
    }
    manifest = build_image_manifest(question, uploads_dir=tmp_path)
    assert len(manifest) == 6 and all(not row["path"].startswith("/") for row in manifest)
    with pytest.raises(ValueError):
        build_image_manifest({"image_paths": ["static/uploads/../secret.png"]}, uploads_dir=tmp_path)
    link = tmp_path / "linked.png"
    try:
        link.symlink_to(tmp_path / "body.png")
    except OSError:
        return  # Windows accounts without symlink privileges still test traversal.
    with pytest.raises(ValueError):
        build_image_manifest({"image_paths": ["static/uploads/linked.png"]}, uploads_dir=tmp_path)


def test_preparation_does_not_commit(annotation_db):
    db, question, uploads = annotation_db
    prepare_annotation_state(db, question, uploads_dir=uploads)
    db.rollback()
    assert db.get(QuestionAnnotationState, question.id) is None


def test_ingestion_cannot_claim_review_and_preserves_reviewed_result(annotation_db):
    db, question, uploads = annotation_db
    proposal = _proposal(db, question, uploads)
    facets = [{
        **proposal["facets"][0], "status": "confirmed",
        "origin": "teacher", "review_status": "approved",
    }]
    result = save_suggested_facets(db, question, facets, uploads_dir=uploads)
    assert result["saved"] == 1
    assert result["state"] == "pending" and result["review_status"] == "pending"
    facet = db.scalar(select(QuestionTeachingFacet))
    assert facet.status == "suggested" and facet.origin == "ingestion_suggestion"
    assert save_suggested_facets(db, question, facets, uploads_dir=uploads)["saved"] == 0
    with pytest.raises(AnnotationValidationError, match="generation_changed"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    proposal = _proposal(db, question, uploads)
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    facets[0]["content"] = "Automatic replacement"
    result = save_suggested_facets(db, question, facets, uploads_dir=uploads)
    assert result["saved"] == 0 and result["state"] == "reviewed"
    assert "Automatic replacement" not in db.scalars(select(QuestionTeachingFacet.content)).all()


def test_ingestion_empty_and_missing_image_are_distinct(annotation_db):
    db, question, uploads = annotation_db
    result = save_suggested_facets(db, question, [], uploads_dir=uploads)
    assert result["state"] == "pending" and result["review_status"] == "pending"
    question.image_paths = ["static/uploads/missing.png"]
    result = save_suggested_facets(db, question, [], uploads_dir=uploads)
    assert result["state"] == "needs_evidence"


def _rubric(**changes):
    return {
        "reasoning_depth": 2, "calc_load": 1, "synthesis_span": 1,
        "condition_opacity": 0, "basis": "with_answer", **changes,
    }


def test_optional_rubric_applies_and_derived_rolls_back_with_annotations(annotation_db):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": _rubric()}
    db.commit()
    result = apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert result["applied"] is True
    assert question.complexity_rubric == _rubric()
    assert (question.complexity_tier, question.complexity_source) == (3, "rubric_ai")
    profile = db.get(QuestionDerivedProfile, question.id)
    assert (profile.effective_tier, profile.effective_tier_source, profile.calc_load) == (3, "rubric_ai", 1)
    assert apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)["applied"] is False
    db.rollback()
    assert question.complexity_rubric == {}
    assert (question.complexity_tier, question.complexity_source) == (None, "unknown")
    assert db.get(QuestionDerivedProfile, question.id) is None
    assert db.scalar(select(QuestionTeachingFacet)) is None
    assert db.get(QuestionAnnotationState, question.id).state == "pending"


def test_legacy_proposal_preserves_existing_complexity(annotation_db):
    db, question, uploads = annotation_db
    question.complexity_rubric = _rubric(calc_load=2)
    question.complexity_tier = 4
    question.complexity_source = "rubric_ai"
    proposal = _proposal(db, question, uploads)
    assert "complexity_rubric" not in proposal
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert question.complexity_rubric == _rubric(calc_load=2)
    assert (question.complexity_tier, question.complexity_source) == (4, "rubric_ai")


@pytest.mark.parametrize("tier", [None, 1, 4])
def test_manual_complexity_survives_even_with_stale_identity_map(annotation_db, tier):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": _rubric()}
    db.commit()
    question_id = question.id
    # Cache the old values, then model a teacher update in another transaction.
    assert question.complexity_source == "unknown"
    with db.bind.begin() as connection:
        connection.execute(Question.__table__.update().where(Question.id == question_id).values(
            complexity_source="manual", complexity_tier=tier,
            complexity_rubric_json=json.dumps(_rubric(reasoning_depth=0)),
        ))
    apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    db.commit()
    assert question.complexity_source == "manual"
    assert question.complexity_tier == tier
    assert question.complexity_rubric == _rubric(reasoning_depth=0)
    if tier is not None:
        profile = db.get(QuestionDerivedProfile, question_id)
        assert (profile.effective_tier, profile.effective_tier_source) == (tier, "manual")


@pytest.mark.parametrize("rubric", [
    None, {}, [], "{}", {"reasoning_depth": 1},
    _rubric(reasoning_depth=None), _rubric(calc_load=True),
    _rubric(synthesis_span=3), _rubric(condition_opacity=1.0),
    _rubric(basis="invented"), _rubric(extra="ignored?"),
])
def test_explicit_invalid_rubric_is_rejected_before_annotation_writes(annotation_db, rubric):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": rubric}
    with pytest.raises(AnnotationValidationError) as error:
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert error.value.code == "invalid_complexity_rubric"
    assert db.scalar(select(QuestionTeachingFacet)) is None
    assert question.complexity_source == "unknown"


@pytest.mark.parametrize("field", [
    "reasoning_depth", "calc_load", "synthesis_span", "condition_opacity", "basis", "remove",
])
def test_review_digest_binds_every_rubric_field(annotation_db, field):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": _rubric()}
    review = _review(proposal)
    if field == "remove":
        del proposal["complexity_rubric"]
    else:
        proposal["complexity_rubric"][field] = "stem_only" if field == "basis" else 0 if field == "reasoning_depth" else 2
    with pytest.raises(AnnotationValidationError, match="proposal_changed"):
        apply_reviewed_annotation(db, proposal, review, uploads_dir=uploads)


def test_raw_rubric_is_preserved_before_review_and_validated(annotation_db):
    db, question, uploads = annotation_db
    raw = {"question_id": question.id, "annotator_id": "annotator-a", "complexity_rubric": _rubric()}
    proposal = assemble_proposals(db, [raw], batch_id="b", uploads_dir=uploads)[0]
    assert proposal["complexity_rubric"] == raw["complexity_rubric"]
    assert proposal["complexity_rubric"] is not raw["complexity_rubric"]
    validate_annotation_payload(proposal, {"id": question.id, "course_id": question.course_id}, [])
    review = bind_review(proposal, reviewer_id="reviewer-b")
    assert apply_reviewed_annotation(db, proposal, review, uploads_dir=uploads)["applied"] is True
    with pytest.raises(AnnotationValidationError, match="invalid_complexity_rubric"):
        assemble_proposals(db, [{**raw, "complexity_rubric": {}}], batch_id="b", uploads_dir=uploads)


def test_null_rubric_basis_is_normalized_as_optional(annotation_db):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": _rubric(basis=None)}
    result = apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    assert result["applied"] is True
    assert question.complexity_rubric == {key: value for key, value in _rubric().items() if key != "basis"}


def test_rubric_failure_rolls_back_entire_batch(annotation_db):
    db, first, uploads = annotation_db
    second = Question(content="Synthetic second question", course_id="cn_hs_physics")
    db.add(second)
    first_proposal = {**_proposal(db, first, uploads), "complexity_rubric": _rubric()}
    second_proposal = {**_proposal(db, second, uploads), "complexity_rubric": {}}
    db.commit()
    results, all_ok = apply_proposals(db, [
        (proposal, _review(proposal)) for proposal in (first_proposal, second_proposal)
    ], uploads_dir=uploads)
    assert all_ok is False
    assert results[0]["applied"] is True
    assert results[1]["error"]["code"] == "invalid_complexity_rubric"
    db.rollback()
    assert first.complexity_rubric == {}
    assert db.scalar(select(QuestionDerivedProfile)) is None
    assert db.scalar(select(QuestionTeachingFacet)) is None
    assert all(state.state == "pending" for state in db.scalars(select(QuestionAnnotationState)))


def test_derived_sync_failure_rolls_back_rubric_and_review(annotation_db, monkeypatch):
    db, question, uploads = annotation_db
    proposal = {**_proposal(db, question, uploads), "complexity_rubric": _rubric()}
    db.commit()
    from qsmith.questions import derived_profile

    def fail(*args, **kwargs):
        raise RuntimeError("injected derived failure")

    monkeypatch.setattr(derived_profile, "sync_question_derived_profile", fail)
    with pytest.raises(RuntimeError, match="injected derived failure"):
        apply_reviewed_annotation(db, proposal, _review(proposal), uploads_dir=uploads)
    db.rollback()
    assert question.complexity_rubric == {}
    assert question.complexity_source == "unknown"
    assert db.scalar(select(QuestionTeachingFacet)) is None
    assert db.get(QuestionAnnotationState, question.id).state == "pending"
