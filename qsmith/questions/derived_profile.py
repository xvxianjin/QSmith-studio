"""Rebuildable derived profile, topic-lens index, and FTS5 sync helpers.

All derived rows (``question_derived_profile``, ``question_derived_topics``,
``question_fts``) are deterministically recomputable from authoritative tables
and shipped JSON topic catalogs. Writers never commit; callers own transactions.
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import re

from qsmith.questions.complexity import (
    compute_synthesis_span,
    derive_effective_profile_signals,
    normalize_complexity_source,
    normalize_complexity_tier,
    normalize_pedagogical_roles,
    normalize_rubric,
)
from qsmith.questions.fts_search import delete_fts_rows, tokenize_for_fts, upsert_fts_row
from qsmith.questions.question_topics import match_question_topics, topic_catalog_digest
from qsmith.questions.source_comments import strip_source_attribution_comment
from qsmith.questions.source_profile import parse_source_profile


PROFILE_VERSION = 1
_EXPERIMENT_TYPE_HINT_RE = re.compile(r"实验|打点计时器|纸带|游标卡尺|螺旋测微器|电表改装|伏安法|lineariz|experiment", re.IGNORECASE)
_SUBQUESTION_FALLBACK_RE = re.compile(r"(?:^|\n)\s*(?:\([1-9]\)|（[1-9]）|[1-9][\.．、]|\([a-d]\))")
_FIGURE_HINT_RE = re.compile(r"!\[|\\includegraphics|\\begin\{tikzpicture\}")


def _json_load(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value


def _count_subquestions(content: str) -> int:
    text = strip_source_attribution_comment(content or "")
    if not text:
        return 0
    if len(text) <= 100_000:
        try:
            from qsmith.ai.knowledge_annotation_targets import extract_knowledge_annotation_targets

            plan = extract_knowledge_annotation_targets(text)
            if plan.get("mode") == "subquestions" and plan.get("targets"):
                return len(plan["targets"])
        except Exception:
            pass
    hits = _SUBQUESTION_FALLBACK_RE.findall(text)
    return len(hits)


def _has_figure(question, content: str) -> bool:
    if _FIGURE_HINT_RE.search(content):
        return True
    if str(getattr(question, "tikz_code", "") or "").strip():
        return True
    image_paths = _json_load(getattr(question, "image_paths", None), [])
    if isinstance(image_paths, list) and image_paths:
        return True
    for field in ("content_tikz_assets", "answer_tikz_assets"):
        assets = _json_load(getattr(question, field, None), [])
        if isinstance(assets, list) and assets:
            return True
    return False


def _point_chapter_set(points: Sequence[dict]) -> set[str]:
    chapters: set[str] = set()
    for pt in points or ():
        if pt.get("role") != "main":
            continue
        paths = pt.get("curriculum_paths") or []
        if isinstance(paths, list) and paths:
            # Prefer a single authoritative chapter clue if present.
            ch = paths[0].get("chapter") if isinstance(paths[0], dict) else ""
            if ch:
                chapters.add(str(ch))
    return chapters


def compute_question_derived_bundle(
    question,
    *,
    points: Sequence[dict] = (),
    facets: Sequence[dict] = (),
    annotation_state: dict | None = None,
    custom_key_schools: Sequence[str] = (),
    chapter_by_point_code: dict[str, set[str]] | None = None,
) -> dict:
    """Compute scalar profile, topic rows, and FTS text for one question."""

    course_id = str(getattr(question, "course_id", "") or "cn_hs_math")
    content = str(getattr(question, "content", "") or "")
    answer_markdown = str(getattr(question, "answer_markdown", "") or "")
    review = str(getattr(question, "review", "") or "")
    source = str(getattr(question, "source", "") or "")
    tags = str(getattr(question, "tags", "") or "")
    question_type = str(getattr(question, "question_type", "") or "")
    legacy_difficulty = str(getattr(question, "difficulty", "") or "")
    clean_stem = strip_source_attribution_comment(content)
    has_answer = bool(answer_markdown.strip())

    explicit_tier = normalize_complexity_tier(getattr(question, "complexity_tier", None))
    explicit_source = normalize_complexity_source(getattr(question, "complexity_source", "unknown"))
    rubric = normalize_rubric(getattr(question, "complexity_rubric", None) or getattr(question, "_complexity_rubric_json", None))
    explicit_roles = normalize_pedagogical_roles(
        getattr(question, "pedagogical_roles", None) if hasattr(question, "pedagogical_roles") else getattr(question, "_pedagogical_roles_json", None),
        course_id=course_id,
    )

    point_codes = [str(pt.get("code") or pt.get("point_code") or "") for pt in points or () if pt.get("code") or pt.get("point_code")]
    facet_contents = [str(fc.get("content") or "") for fc in facets or () if fc.get("content")]
    has_pitfall_facet = any(
        str(fc.get("facet_type") or "") == "pitfall"
        and str(fc.get("content") or "").strip()
        for fc in facets or ()
    )
    matched_topics = match_question_topics(
        course_id,
        tags=tags,
        point_codes=point_codes,
        facet_contents=facet_contents,
        stem_text=clean_stem,
    )
    is_experiment = course_id != "cn_hs_math" and (
        any(topic.get("is_experiment") for topic in matched_topics)
        or question_type == "experiment"
        or bool(_EXPERIMENT_TYPE_HINT_RE.search(tags + " " + " ".join(facet_contents)))
    )

    main_chapters: set[str] = set()
    if chapter_by_point_code:
        for pt in points or ():
            if pt.get("role") == "main":
                code = str(pt.get("code") or pt.get("point_code") or "")
                mapped = chapter_by_point_code.get(code)
                if mapped and len(mapped) == 1:
                    main_chapters.update(mapped)
    else:
        main_chapters = _point_chapter_set(points)
    primary_chapter = str(getattr(question, "category_chapter", "") or "").strip()
    if primary_chapter and not main_chapters and any(pt.get("role") == "main" for pt in points or ()):
        main_chapters.add(primary_chapter)

    subquestion_count = _count_subquestions(clean_stem)
    synthesis_span = compute_synthesis_span(
        main_chapters=main_chapters,
        total_points=len(set(point_codes)),
        subquestion_count=subquestion_count,
    )
    source_profile = parse_source_profile(
        source,
        course_id=course_id,
        question_type=question_type,
        custom_key_schools=custom_key_schools,
    )
    effective = derive_effective_profile_signals(
        explicit_tier=explicit_tier,
        explicit_source=explicit_source,
        rubric=rubric,
        explicit_roles=explicit_roles,
        legacy_difficulty=legacy_difficulty,
        source_profile=source_profile,
        synthesis_span=synthesis_span,
        has_pitfall_facet=has_pitfall_facet,
        is_experiment_question=is_experiment,
        has_answer=has_answer,
        question_type=question_type,
        course_id=course_id,
    )
    annotation_fresh = bool(
        annotation_state
        and annotation_state.get("state") == "reviewed"
        and annotation_state.get("review_status") == "approved"
    )
    fts_raw = "\n".join(part for part in (
        clean_stem,
        answer_markdown,
        review,
        source,
        tags,
        " ".join(facet_contents),
    ) if part)
    fts_text = tokenize_for_fts(fts_raw, mask_image_targets=True)
    catalog_digest = topic_catalog_digest(course_id)
    profile_fields = {
        "question_id": int(question.id),
        "course_id": course_id,
        "profile_version": PROFILE_VERSION,
        "topic_catalog_digest": catalog_digest,
        "effective_tier": effective["effective_tier"],
        "effective_tier_source": effective["effective_tier_source"],
        "calc_load": effective["calc_load"],
        "synthesis_span": effective["synthesis_span"],
        "effective_roles_mask": effective["effective_roles_mask"],
        "source_year": source_profile["source_year"],
        "source_exam_kind": source_profile["source_exam_kind"],
        "source_tier": source_profile["source_tier"],
        "source_item_no": source_profile["source_item_no"],
        "source_slot_band": source_profile["source_slot_band"],
        "source_adapted": bool(source_profile["source_adapted"]),
        "stem_chars": len(clean_stem),
        "subquestion_count": subquestion_count,
        "has_figure": _has_figure(question, clean_stem),
        "has_pitfall_facet": has_pitfall_facet,
        "annotation_fresh": annotation_fresh,
    }
    topic_rows = [
        {
            "course_id": course_id,
            "topic_id": topic["id"],
            "question_id": int(question.id),
            "match_strength": int(topic["strength"]),
        }
        for topic in matched_topics
    ]
    return {
        "profile_fields": profile_fields,
        "topic_rows": topic_rows,
        "fts_text": fts_text,
    }


def _load_related_signals(db, question_ids: Sequence[int]) -> tuple[dict, dict, dict, dict]:
    from qsmith.storage.database import (
        KnowledgePointCurriculum,
        QuestionAnnotationState,
        QuestionKnowledgePoint,
        QuestionTeachingFacet,
    )

    ids = list(dict.fromkeys(int(qid) for qid in question_ids))
    points_by_q: dict[int, list[dict]] = {qid: [] for qid in ids}
    facets_by_q: dict[int, list[dict]] = {qid: [] for qid in ids}
    states_by_q: dict[int, dict] = {}
    point_codes: set[str] = set()
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        for row in db.query(
            QuestionKnowledgePoint.question_id,
            QuestionKnowledgePoint.point_code,
            QuestionKnowledgePoint.role,
        ).filter(QuestionKnowledgePoint.question_id.in_(batch)).all():
            points_by_q[row[0]].append({"code": row[1], "role": row[2]})
            point_codes.add(row[1])
        for row in db.query(
            QuestionTeachingFacet.question_id,
            QuestionTeachingFacet.facet_type,
            QuestionTeachingFacet.content,
        ).filter(QuestionTeachingFacet.question_id.in_(batch)).all():
            facets_by_q[row[0]].append({"facet_type": row[1], "content": row[2]})
        for row in db.query(
            QuestionAnnotationState.question_id,
            QuestionAnnotationState.state,
            QuestionAnnotationState.review_status,
        ).filter(QuestionAnnotationState.question_id.in_(batch)).all():
            states_by_q[row[0]] = {"state": row[1], "review_status": row[2]}

    chapter_by_code: dict[str, set[str]] = {}
    code_list = list(point_codes)
    for start in range(0, len(code_list), 500):
        batch = code_list[start:start + 500]
        for code, chapter in db.query(
            KnowledgePointCurriculum.point_code,
            KnowledgePointCurriculum.chapter,
        ).filter(
            KnowledgePointCurriculum.point_code.in_(batch),
            KnowledgePointCurriculum.chapter != "",
        ).all():
            chapter_by_code.setdefault(code, set()).add(chapter)
    return points_by_q, facets_by_q, states_by_q, chapter_by_code


def _present_derived_tables(conn) -> set[str]:
    rows = conn.exec_driver_sql(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name IN ('question_derived_profile', 'question_derived_topics', 'question_fts')"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _write_bundles(db, bundles: Sequence[dict]) -> None:
    if not bundles:
        return
    conn = db.connection()
    present = _present_derived_tables(conn)
    if not {"question_derived_profile", "question_derived_topics"}.issubset(present):
        return
    raw_ids = [bundle["profile_fields"]["question_id"] for bundle in bundles]
    profile_params = [
        tuple(bundle["profile_fields"][col] for col in (
            "question_id", "course_id", "profile_version", "topic_catalog_digest",
            "effective_tier", "effective_tier_source", "calc_load", "synthesis_span",
            "effective_roles_mask", "source_year", "source_exam_kind", "source_tier",
            "source_item_no", "source_slot_band", "source_adapted", "stem_chars",
            "subquestion_count", "has_figure", "has_pitfall_facet", "annotation_fresh",
        ))
        for bundle in bundles
    ]
    for start in range(0, len(raw_ids), 500):
        batch_ids = tuple(raw_ids[start:start + 500])
        placeholders = ",".join("?" for _ in batch_ids)
        conn.exec_driver_sql(
            f"DELETE FROM question_derived_topics WHERE question_id IN ({placeholders})",
            batch_ids,
        )
    conn.exec_driver_sql(
        """
        INSERT INTO question_derived_profile (
            question_id, course_id, profile_version, topic_catalog_digest,
            effective_tier, effective_tier_source, calc_load, synthesis_span,
            effective_roles_mask, source_year, source_exam_kind, source_tier,
            source_item_no, source_slot_band, source_adapted, stem_chars,
            subquestion_count, has_figure, has_pitfall_facet, annotation_fresh
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(question_id) DO UPDATE SET
            course_id = excluded.course_id,
            profile_version = excluded.profile_version,
            topic_catalog_digest = excluded.topic_catalog_digest,
            effective_tier = excluded.effective_tier,
            effective_tier_source = excluded.effective_tier_source,
            calc_load = excluded.calc_load,
            synthesis_span = excluded.synthesis_span,
            effective_roles_mask = excluded.effective_roles_mask,
            source_year = excluded.source_year,
            source_exam_kind = excluded.source_exam_kind,
            source_tier = excluded.source_tier,
            source_item_no = excluded.source_item_no,
            source_slot_band = excluded.source_slot_band,
            source_adapted = excluded.source_adapted,
            stem_chars = excluded.stem_chars,
            subquestion_count = excluded.subquestion_count,
            has_figure = excluded.has_figure,
            has_pitfall_facet = excluded.has_pitfall_facet,
            annotation_fresh = excluded.annotation_fresh
        """,
        profile_params,
    )
    topic_params = [
        (row["course_id"], row["topic_id"], row["question_id"], row["match_strength"])
        for bundle in bundles
        for row in bundle["topic_rows"]
    ]
    if topic_params:
        conn.exec_driver_sql(
            """
            INSERT OR REPLACE INTO question_derived_topics
                (course_id, topic_id, question_id, match_strength)
            VALUES (?, ?, ?, ?)
            """,
            topic_params,
        )
    if "question_fts" in present:
        for bundle in bundles:
            upsert_fts_row(conn, bundle["profile_fields"]["question_id"], bundle["fts_text"])


def sync_questions_derived_profiles_batch(
    db,
    questions: Sequence,
    *,
    custom_key_schools: Sequence[str] = (),
) -> int:
    """Recompute and upsert derived rows for a batch of flushed questions.

    Never commits; the caller owns the enclosing transaction.
    """

    rows = [q for q in (questions or ()) if getattr(q, "id", None) is not None]
    if not rows:
        return 0
    ids = [int(q.id) for q in rows]
    points_by_q, facets_by_q, states_by_q, chapter_by_code = _load_related_signals(db, ids)
    bundles = [
        compute_question_derived_bundle(
            question,
            points=points_by_q.get(int(question.id), ()),
            facets=facets_by_q.get(int(question.id), ()),
            annotation_state=states_by_q.get(int(question.id)),
            custom_key_schools=custom_key_schools,
            chapter_by_point_code=chapter_by_code,
        )
        for question in rows
    ]
    _write_bundles(db, bundles)
    return len(bundles)


def sync_question_derived_profile(
    db,
    question,
    *,
    custom_key_schools: Sequence[str] = (),
) -> int:
    """Recompute and upsert derived rows for one flushed question."""

    return sync_questions_derived_profiles_batch(
        db, [question], custom_key_schools=custom_key_schools,
    )


def delete_question_derived_profiles(db, question_ids: Sequence[int]) -> None:
    """Remove derived and FTS rows for deleted questions."""

    ids = [int(qid) for qid in dict.fromkeys(question_ids or ())]
    if not ids:
        return
    conn = db.connection()
    present = _present_derived_tables(conn)
    for start in range(0, len(ids), 500):
        batch = tuple(ids[start:start + 500])
        placeholders = ",".join("?" for _ in batch)
        if "question_derived_topics" in present:
            conn.exec_driver_sql(
                f"DELETE FROM question_derived_topics WHERE question_id IN ({placeholders})",
                batch,
            )
        if "question_derived_profile" in present:
            conn.exec_driver_sql(
                f"DELETE FROM question_derived_profile WHERE question_id IN ({placeholders})",
                batch,
            )
    if "question_fts" in present:
        delete_fts_rows(conn, ids)


def rebuild_stale_derived_profiles(
    db,
    course_id: str | None = None,
    *,
    batch_size: int = 256,
    custom_key_schools: Sequence[str] = (),
) -> dict[str, int]:
    """Rebuild missing or stale derived profiles and FTS rows in bounded batches."""

    from qsmith.questions.question_topics import supported_topic_courses
    from qsmith.storage.database import Question

    courses = [course_id] if course_id else list(supported_topic_courses())
    rebuilt = 0
    total = 0
    conn = db.connection()
    for cid in courses:
        digest = topic_catalog_digest(cid)
        stale_ids = [
            int(row[0])
            for row in conn.exec_driver_sql(
                """
                SELECT q.id
                FROM questions q
                LEFT JOIN question_derived_profile p ON p.question_id = q.id
                WHERE q.course_id = ?
                  AND (
                    p.question_id IS NULL
                    OR p.profile_version != ?
                    OR p.topic_catalog_digest != ?
                    OR NOT EXISTS (SELECT 1 FROM question_fts f WHERE f.rowid = q.id)
                  )
                ORDER BY q.id
                """,
                (cid, PROFILE_VERSION, digest),
            ).fetchall()
        ]
        total += len(stale_ids)
        for start in range(0, len(stale_ids), batch_size):
            batch_ids = stale_ids[start:start + batch_size]
            questions = db.query(Question).filter(Question.id.in_(batch_ids)).all()
            rebuilt += sync_questions_derived_profiles_batch(
                db, questions, custom_key_schools=custom_key_schools,
            )
            db.flush()
    return {"stale_found": total, "rebuilt": rebuilt}
