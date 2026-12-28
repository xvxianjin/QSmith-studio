"""Shared read-only SQLite inventory aggregation for UI chips and Agent APIs.

Accepts a raw ``sqlite3.Connection`` so FastAPI (via SQLAlchemy DBAPI handle)
and read-only ``AgentReader`` (``mode=ro``) execute identical counting logic.
Never writes to the database; when derived tables are missing or stale against
the shipped topic catalog digest, transparently falls back to live evaluation.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import sqlite3

from qsmith.questions.complexity import (
    PEDAGOGICAL_ROLES,
    ROLE_BITS,
    SOLUTION_STYLES,
    TRAINING_GOALS,
    compute_synthesis_span,
    derive_effective_profile_signals,
    normalize_complexity_source,
    normalize_complexity_tier,
    normalize_pedagogical_roles,
    normalize_rubric,
    normalize_solution_style,
    normalize_training_goals,
)
from qsmith.questions.derived_profile import PROFILE_VERSION
from qsmith.questions.question_topics import (
    course_topics,
    match_question_topics,
    topic_catalog_digest,
)
from qsmith.questions.source_comments import strip_source_attribution_comment
from qsmith.questions.source_profile import parse_source_profile


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }


def is_derived_index_fresh(conn: sqlite3.Connection, course_id: str) -> bool:
    """Return True iff every question in ``course_id`` has a fresh derived row."""

    tables = _table_names(conn)
    if not {"question_derived_profile", "question_derived_topics"}.issubset(tables):
        return False
    digest = topic_catalog_digest(course_id)
    total = int(conn.execute(
        "SELECT COUNT(*) FROM questions WHERE course_id = ?", (course_id,),
    ).fetchone()[0])
    if total == 0:
        return True
    fresh = int(conn.execute(
        """
        SELECT COUNT(*)
        FROM questions q
        JOIN question_derived_profile p ON p.question_id = q.id
        WHERE q.course_id = ?
          AND p.profile_version = ?
          AND p.topic_catalog_digest = ?
        """,
        (course_id, PROFILE_VERSION, digest),
    ).fetchone()[0])
    return fresh == total


def _normalize_multi(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    else:
        items = [str(part).strip() for part in value]
    return list(dict.fromkeys(part for part in items if part))


def _tier_key(tier: int | None) -> str:
    return f"T{tier}" if tier in (1, 2, 3, 4) else "unknown"


def _build_fresh_inventory(
    conn: sqlite3.Connection,
    *,
    course_id: str,
    filters: Mapping,
    active_version_code: str,
    version_code: str | None,
) -> dict:
    clauses = ["q.course_id = ?"]
    params: list = [course_id]
    version = version_code or active_version_code
    q_columns = {row[1] for row in conn.execute("PRAGMA table_info(questions)").fetchall()}
    has_goals_col = "training_goals_json" in q_columns
    has_style_col = "solution_style" in q_columns
    compulsory = str(filters.get("compulsory") or "").strip()
    chapter = str(filters.get("chapter") or "").strip()
    knowledge = str(filters.get("knowledge") or "").strip()
    if any((compulsory, chapter, knowledge)):
        if version == active_version_code:
            for field, val in (("compulsory", compulsory), ("chapter", chapter), ("knowledge", knowledge)):
                if val:
                    clauses.append(f"q.category_{field} = ?")
                    params.append(val)
        else:
            sub = ["c.question_id = q.id", "c.version_code = ?"]
            sub_params: list = [version]
            for field, val in (("compulsory", compulsory), ("chapter", chapter), ("knowledge", knowledge)):
                if val:
                    sub.append(f"c.{field} = ?")
                    sub_params.append(val)
            clauses.append("EXISTS(SELECT 1 FROM question_curriculums c WHERE " + " AND ".join(sub) + ")")
            params.extend(sub_params)
    qtype = str(filters.get("qtype") or filters.get("question_type") or "").strip()
    if qtype:
        clauses.append("q.question_type = ?")
        params.append(qtype)
    exam_type = str(filters.get("exam_type") or "").strip().lower()
    if exam_type:
        clauses.append("q.exam_type = ?")
        params.append(exam_type)
    difficulty = str(filters.get("difficulty") or "").strip()
    if difficulty:
        clauses.append("q.difficulty = ?")
        params.append(difficulty)
    tiers = _normalize_multi(filters.get("complexity_tiers"))
    if tiers:
        tier_clauses = []
        for token in tiers:
            if token.lower() in {"unknown", "none", "null"}:
                tier_clauses.append("p.effective_tier IS NULL")
            else:
                num = int(token.lstrip("Tt"))
                tier_clauses.append("p.effective_tier = ?")
                params.append(num)
        clauses.append("(" + " OR ".join(tier_clauses) + ")")
    roles = _normalize_multi(filters.get("roles"))
    roles_mode = str(filters.get("roles_mode") or "any").lower()
    if roles:
        mask = 0
        for role in roles:
            if role in ROLE_BITS:
                mask |= ROLE_BITS[role]
        if mask:
            if roles_mode == "all":
                clauses.append("(p.effective_roles_mask & ?) = ?")
                params.extend([mask, mask])
            else:
                clauses.append("(p.effective_roles_mask & ?) != 0")
                params.append(mask)
    training_goals_mode = str(filters.get("training_goals_mode") or "any").lower()
    if training_goals_mode not in ("any", "all"):
        raise ValueError("训练目标匹配方式必须是 any 或 all")
    training_goals = normalize_training_goals(_normalize_multi(filters.get("training_goals")))
    if training_goals:
        if has_goals_col:
            goal_clauses = []
            for goal in training_goals:
                goal_clauses.append("EXISTS(SELECT 1 FROM json_each(q.training_goals_json) WHERE value = ?)")
                params.append(goal)
            if training_goals_mode == "all":
                clauses.extend(goal_clauses)
            else:
                clauses.append("(" + " OR ".join(goal_clauses) + ")")
        else:
            clauses.append("0 = 1")
    solution_style = normalize_solution_style(filters.get("solution_style"))
    if solution_style is not None:
        if has_style_col:
            clauses.append("q.solution_style = ?")
            params.append(solution_style)
        else:
            clauses.append("0 = 1")
    source_tiers = _normalize_multi(filters.get("source_tiers"))
    if source_tiers:
        clauses.append("p.source_tier IN (" + ",".join("?" for _ in source_tiers) + ")")
        params.extend(source_tiers)
    source_exam_kinds = _normalize_multi(filters.get("source_exam_kinds"))
    if source_exam_kinds:
        clauses.append("p.source_exam_kind IN (" + ",".join("?" for _ in source_exam_kinds) + ")")
        params.extend(source_exam_kinds)
    slot_band = str(filters.get("source_slot_band") or "").strip()
    if slot_band:
        clauses.append("p.source_slot_band = ?")
        params.append(slot_band)
    if filters.get("exclude_adapted"):
        clauses.append("p.source_adapted = 0")
    topic_ids = _normalize_multi(filters.get("topic_ids"))
    if topic_ids:
        clauses.append(
            "EXISTS(SELECT 1 FROM question_derived_topics dt "
            "WHERE dt.question_id = q.id AND dt.course_id = ? AND dt.topic_id IN ("
            + ",".join("?" for _ in topic_ids) + "))"
        )
        params.extend([course_id, *topic_ids])

    where = " AND ".join(clauses)
    base_from = "FROM questions q JOIN question_derived_profile p ON p.question_id = q.id WHERE " + where

    total = int(conn.execute("SELECT COUNT(*) " + base_from, params).fetchone()[0])
    by_chapter = {
        (row[0] or "未分类"): int(row[1])
        for row in conn.execute(
            "SELECT q.category_chapter, COUNT(*) " + base_from + " GROUP BY q.category_chapter ORDER BY COUNT(*) DESC, q.category_chapter",
            params,
        ).fetchall()
    }
    by_type = {
        (row[0] or "unknown"): int(row[1])
        for row in conn.execute(
            "SELECT q.question_type, COUNT(*) " + base_from + " GROUP BY q.question_type",
            params,
        ).fetchall()
    }
    by_tier = {f"T{t}": 0 for t in (1, 2, 3, 4)}
    by_tier["unknown"] = 0
    for tier, count in conn.execute(
        "SELECT p.effective_tier, COUNT(*) " + base_from + " GROUP BY p.effective_tier",
        params,
    ).fetchall():
        by_tier[_tier_key(tier)] = int(count)

    by_tier_source = {
        str(row[0] or "unknown"): int(row[1])
        for row in conn.execute(
            "SELECT p.effective_tier_source, COUNT(*) " + base_from + " GROUP BY p.effective_tier_source",
            params,
        ).fetchall()
    }
    by_source_tier = {
        str(row[0] or "unknown"): int(row[1])
        for row in conn.execute(
            "SELECT p.source_tier, COUNT(*) " + base_from + " GROUP BY p.source_tier",
            params,
        ).fetchall()
    }
    by_source_exam_kind = {
        str(row[0] or "unknown"): int(row[1])
        for row in conn.execute(
            "SELECT p.source_exam_kind, COUNT(*) " + base_from + " GROUP BY p.source_exam_kind",
            params,
        ).fetchall()
    }
    by_slot_band = {
        str(row[0] or "unknown"): int(row[1])
        for row in conn.execute(
            "SELECT p.source_slot_band, COUNT(*) " + base_from + " GROUP BY p.source_slot_band",
            params,
        ).fetchall()
    }
    role_select = ", ".join(
        f"COALESCE(SUM(CASE WHEN (p.effective_roles_mask & {ROLE_BITS[role]}) != 0 THEN 1 ELSE 0 END), 0)"
        for role in PEDAGOGICAL_ROLES
    )
    role_row = conn.execute("SELECT " + role_select + " " + base_from, params).fetchone()
    by_role = {role: int(role_row[idx]) for idx, role in enumerate(PEDAGOGICAL_ROLES)}
    by_training_goal = {goal: 0 for goal in TRAINING_GOALS}
    if has_goals_col:
        for goal, count in conn.execute(
            "SELECT j.value, COUNT(DISTINCT q.id) " + base_from.replace(" WHERE ", ", json_each(q.training_goals_json) j WHERE ", 1)
            + " AND j.value IN (" + ",".join("?" for _ in TRAINING_GOALS) + ") GROUP BY j.value",
            [*params, *TRAINING_GOALS],
        ).fetchall():
            if goal in by_training_goal:
                by_training_goal[goal] = int(count)
    by_solution_style = {style: 0 for style in SOLUTION_STYLES}
    by_solution_style["unknown"] = 0
    if has_style_col:
        for style, count in conn.execute(
            "SELECT q.solution_style, COUNT(*) " + base_from + " GROUP BY q.solution_style",
            params,
        ).fetchall():
            key = style if style in SOLUTION_STYLES else "unknown"
            by_solution_style[key] += int(count)
    else:
        by_solution_style["unknown"] = total

    topic_names = {topic["id"]: topic["name"] for topic in course_topics(course_id)}
    if len(clauses) == 1 and not topic_ids:
        # Pure course-wide query hits the covering PK index on question_derived_topics.
        topic_rows = conn.execute(
            "SELECT topic_id, COUNT(*) FROM question_derived_topics WHERE course_id = ? GROUP BY topic_id ORDER BY COUNT(*) DESC, topic_id",
            (course_id,),
        ).fetchall()
    else:
        topic_rows = conn.execute(
            "SELECT dt.topic_id, COUNT(*) FROM question_derived_topics dt "
            "JOIN questions q ON q.id = dt.question_id "
            "JOIN question_derived_profile p ON p.question_id = q.id "
            "WHERE dt.course_id = ? AND " + where + " GROUP BY dt.topic_id ORDER BY COUNT(*) DESC, dt.topic_id",
            [course_id, *params],
        ).fetchall()
    by_topic = [
        {"id": row[0], "name": topic_names.get(row[0], row[0]), "count": int(row[1])}
        for row in topic_rows
    ]

    matrix: dict[str, dict[str, int]] = {}
    for ch, tier, count in conn.execute(
        "SELECT q.category_chapter, p.effective_tier, COUNT(*) " + base_from
        + " GROUP BY q.category_chapter, p.effective_tier",
        params,
    ).fetchall():
        key = ch or "未分类"
        bucket = matrix.setdefault(key, {f"T{t}": 0 for t in (1, 2, 3, 4)} | {"unknown": 0})
        bucket[_tier_key(tier)] = int(count)

    return {
        "course_id": course_id,
        "version_code": version,
        "total": total,
        "derived_index_stale": False,
        "by_chapter": by_chapter,
        "by_type": by_type,
        "by_complexity_tier": by_tier,
        "by_complexity_source": by_tier_source,
        "by_role": by_role,
        "by_training_goal": by_training_goal,
        "by_solution_style": by_solution_style,
        "by_source_tier": by_source_tier,
        "by_source_exam_kind": by_source_exam_kind,
        "by_source_slot_band": by_slot_band,
        "by_topic": by_topic,
        "matrix_chapter_x_tier": matrix,
    }


def _build_fallback_inventory(
    conn: sqlite3.Connection,
    *,
    course_id: str,
    filters: Mapping,
    active_version_code: str,
    version_code: str | None,
) -> dict:
    """Strictly read-only live aggregation when derived index is missing or stale."""

    columns = {row[1] for row in conn.execute("PRAGMA table_info(questions)").fetchall()}
    tables = _table_names(conn)
    select_cols = [
        "id", "content", "question_type", "category_compulsory", "category_chapter",
        "category_knowledge", "difficulty", "source", "answer_markdown", "tags",
    ]
    for opt in ("exam_type", "complexity_tier", "complexity_source", "complexity_rubric_json",
                "pedagogical_roles_json", "training_goals_json", "solution_style"):
        if opt in columns:
            select_cols.append(opt)
    rows = conn.execute(
        f"SELECT {', '.join(select_cols)} FROM questions WHERE course_id = ? LIMIT 10000",
        (course_id,),
    ).fetchall()
    points_by_q: dict[int, list[tuple[str, str]]] = {}
    facets_by_q: dict[int, list[tuple[str, str]]] = {}
    if {"question_knowledge_points", "knowledge_points"}.issubset(tables):
        for qid, code, role in conn.execute(
            "SELECT r.question_id, r.point_code, r.role FROM question_knowledge_points r "
            "JOIN questions q ON q.id = r.question_id WHERE q.course_id = ?",
            (course_id,),
        ).fetchall():
            points_by_q.setdefault(qid, []).append((code, role))
    if "question_teaching_facets" in tables:
        for qid, ftype, fcontent in conn.execute(
            "SELECT question_id, facet_type, content FROM question_teaching_facets WHERE course_id = ?",
            (course_id,),
        ).fetchall():
            facets_by_q.setdefault(qid, []).append((ftype, fcontent))

    by_chapter, by_type, by_tier, by_tier_source = Counter(), Counter(), Counter({f"T{t}": 0 for t in (1, 2, 3, 4)} | {"unknown": 0}), Counter()
    by_role = Counter({role: 0 for role in PEDAGOGICAL_ROLES})
    by_training_goal = Counter({goal: 0 for goal in TRAINING_GOALS})
    by_solution_style = Counter({style: 0 for style in SOLUTION_STYLES} | {"unknown": 0})
    by_source_tier, by_source_exam_kind, by_slot_band, by_topic = Counter(), Counter(), Counter(), Counter()
    matrix: dict[str, dict[str, int]] = {}
    topic_names = {topic["id"]: topic["name"] for topic in course_topics(course_id)}

    filter_comp = str(filters.get("compulsory") or "").strip()
    filter_chap = str(filters.get("chapter") or "").strip()
    filter_know = str(filters.get("knowledge") or "").strip()
    filter_type = str(filters.get("qtype") or filters.get("question_type") or "").strip()
    filter_exam = str(filters.get("exam_type") or "").strip().lower()
    filter_diff = str(filters.get("difficulty") or "").strip()
    filter_tiers = set(_normalize_multi(filters.get("complexity_tiers")))
    filter_roles = set(_normalize_multi(filters.get("roles")))
    filter_roles_mode = str(filters.get("roles_mode") or "any").lower()
    filter_goals_mode = str(filters.get("training_goals_mode") or "any").lower()
    if filter_goals_mode not in ("any", "all"):
        raise ValueError("训练目标匹配方式必须是 any 或 all")
    filter_goals = set(normalize_training_goals(_normalize_multi(filters.get("training_goals"))))
    filter_style = normalize_solution_style(filters.get("solution_style"))
    filter_source_tiers = set(_normalize_multi(filters.get("source_tiers")))
    filter_exam_kinds = set(_normalize_multi(filters.get("source_exam_kinds")))
    filter_slot = str(filters.get("source_slot_band") or "").strip()
    exclude_adapted = bool(filters.get("exclude_adapted"))
    filter_topic_ids = set(_normalize_multi(filters.get("topic_ids")))

    total = 0
    for raw in rows:
        data = dict(zip(select_cols, raw))
        qid = data["id"]
        if filter_comp and (data.get("category_compulsory") or "") != filter_comp:
            continue
        if filter_chap and (data.get("category_chapter") or "") != filter_chap:
            continue
        if filter_know and (data.get("category_knowledge") or "") != filter_know:
            continue
        if filter_type and (data.get("question_type") or "") != filter_type:
            continue
        if filter_exam and (data.get("exam_type") or "unknown") != filter_exam:
            continue
        if filter_diff and (data.get("difficulty") or "") != filter_diff:
            continue
        pts = points_by_q.get(qid, [])
        fcs = facets_by_q.get(qid, [])
        has_pitfall = any(kind == "pitfall" and str(text or "").strip() for kind, text in fcs)
        topics = match_question_topics(
            course_id,
            tags=data.get("tags") or "",
            point_codes=[code for code, _ in pts],
            facet_contents=[text for _, text in fcs],
            stem_text=strip_source_attribution_comment(data.get("content") or ""),
        )
        matched_ids = {t["id"] for t in topics}
        if filter_topic_ids and not (matched_ids & filter_topic_ids):
            continue
        span = compute_synthesis_span(
            main_chapters={data["category_chapter"]} if data.get("category_chapter") and any(r == "main" for _, r in pts) else set(),
            total_points=len({c for c, _ in pts}),
            subquestion_count=1,
        )
        sp = parse_source_profile(
            data.get("source") or "",
            course_id=course_id,
            question_type=data.get("question_type") or "",
        )
        if filter_source_tiers and sp["source_tier"] not in filter_source_tiers:
            continue
        if filter_exam_kinds and sp["source_exam_kind"] not in filter_exam_kinds:
            continue
        if filter_slot and sp["source_slot_band"] != filter_slot:
            continue
        if exclude_adapted and sp["source_adapted"]:
            continue
        eff = derive_effective_profile_signals(
            explicit_tier=normalize_complexity_tier(data.get("complexity_tier")),
            explicit_source=normalize_complexity_source(data.get("complexity_source")),
            rubric=normalize_rubric(data.get("complexity_rubric_json")),
            explicit_roles=normalize_pedagogical_roles(data.get("pedagogical_roles_json"), course_id=course_id),
            legacy_difficulty=data.get("difficulty") or "",
            source_profile=sp,
            synthesis_span=span,
            has_pitfall_facet=has_pitfall,
            is_experiment_question=course_id != "cn_hs_math" and any(t.get("is_experiment") for t in topics),
            has_answer=bool(str(data.get("answer_markdown") or "").strip()),
            question_type=data.get("question_type") or "",
            course_id=course_id,
        )
        tkey = _tier_key(eff["effective_tier"])
        if filter_tiers:
            allowed_keys = {_tier_key(None) if tok.lower() in {"unknown", "none", "null"} else f"T{int(tok.lstrip('Tt'))}" for tok in filter_tiers}
            if tkey not in allowed_keys:
                continue
        role_set = set(eff["effective_roles"])
        if filter_roles:
            if filter_roles_mode == "all" and not filter_roles.issubset(role_set):
                continue
            if filter_roles_mode != "all" and not (role_set & filter_roles):
                continue
        try:
            goal_list = normalize_training_goals(data.get("training_goals_json"))
        except ValueError:
            goal_list = []
        goal_set = set(goal_list)
        if filter_goals:
            if filter_goals_mode == "all" and not filter_goals.issubset(goal_set):
                continue
            if filter_goals_mode != "all" and not (goal_set & filter_goals):
                continue
        try:
            style_val = normalize_solution_style(data.get("solution_style"))
        except ValueError:
            style_val = None
        if filter_style is not None and style_val != filter_style:
            continue
        total += 1
        ch = data.get("category_chapter") or "未分类"
        by_chapter[ch] += 1
        by_type[data.get("question_type") or "unknown"] += 1
        by_tier[tkey] += 1
        by_tier_source[eff["effective_tier_source"]] += 1
        for role in role_set:
            by_role[role] += 1
        for goal in goal_set:
            by_training_goal[goal] += 1
        by_solution_style[style_val if style_val in SOLUTION_STYLES else "unknown"] += 1
        by_source_tier[sp["source_tier"]] += 1
        by_source_exam_kind[sp["source_exam_kind"]] += 1
        by_slot_band[sp["source_slot_band"]] += 1
        for tid in matched_ids:
            by_topic[tid] += 1
        bucket = matrix.setdefault(ch, {f"T{t}": 0 for t in (1, 2, 3, 4)} | {"unknown": 0})
        bucket[tkey] += 1

    return {
        "course_id": course_id,
        "version_code": version_code or active_version_code,
        "total": total,
        "derived_index_stale": True,
        "by_chapter": dict(by_chapter.most_common()),
        "by_type": dict(by_type),
        "by_complexity_tier": dict(by_tier),
        "by_complexity_source": dict(by_tier_source),
        "by_role": dict(by_role),
        "by_training_goal": dict(by_training_goal),
        "by_solution_style": dict(by_solution_style),
        "by_source_tier": dict(by_source_tier),
        "by_source_exam_kind": dict(by_source_exam_kind),
        "by_source_slot_band": dict(by_slot_band),
        "by_topic": [
            {"id": tid, "name": topic_names.get(tid, tid), "count": count}
            for tid, count in by_topic.most_common()
        ],
        "matrix_chapter_x_tier": matrix,
    }


def build_inventory(
    conn: sqlite3.Connection,
    *,
    course_id: str,
    filters: Mapping | None = None,
    active_version_code: str = "A",
    version_code: str | None = None,
) -> dict:
    """Aggregate inventory counts across chapter, type, tier, role, source, and topic."""

    applied = dict(filters or {})
    if is_derived_index_fresh(conn, course_id):
        return _build_fresh_inventory(
            conn,
            course_id=course_id,
            filters=applied,
            active_version_code=active_version_code,
            version_code=version_code,
        )
    return _build_fallback_inventory(
        conn,
        course_id=course_id,
        filters=applied,
        active_version_code=active_version_code,
        version_code=version_code,
    )
