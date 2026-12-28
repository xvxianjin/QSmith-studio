"""Compact, derived question cards (~150-200 tokens/question) for AI & Agents.

Cards are pure read-only projections over authoritative rows and derived scalar
signals. Nothing is persisted separately, eliminating silent drift when a stem
or annotation changes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import re

from qsmith.questions.complexity import (
    COMPLEXITY_TIER_LABELS,
    mask_to_roles,
    normalize_solution_style,
    normalize_training_goals,
)
from qsmith.questions.source_comments import strip_source_attribution_comment


_WHITESPACE_RE = re.compile(r"\s+")
_FACET_MAX_CHARS = 90
_FACET_ORDER = ("core", "condition", "method", "pitfall")


def _compact_text(value: str | None, limit: int) -> str:
    text = _WHITESPACE_RE.sub(" ", strip_source_attribution_comment(str(value or ""))).strip()
    if len(text) <= limit:
        return text
    return text[:max(0, limit - 1)].rstrip() + "…"


def _compact_facets(facets: Sequence[Mapping]) -> dict[str, str]:
    best: dict[str, tuple[int, str]] = {}
    for row in facets or ():
        kind = str(row.get("facet_type") or "")
        if kind not in _FACET_ORDER:
            continue
        content = _compact_text(row.get("content"), _FACET_MAX_CHARS)
        if not content:
            continue
        priority = 2 if row.get("status") == "confirmed" else 1
        previous = best.get(kind)
        if previous is None or priority > previous[0]:
            best[kind] = (priority, content)
    return {kind: best[kind][1] for kind in _FACET_ORDER if kind in best}


def project_compact_card(
    question_data: Mapping,
    *,
    points: Sequence[Mapping] = (),
    facets: Sequence[Mapping] = (),
    derived: Mapping | None = None,
    topics: Sequence[Mapping] = (),
    annotation_state: Mapping | None = None,
    seq_num: int | None = None,
) -> dict:
    """Build one compact question card without mutating source dictionaries."""

    derived_map = derived if isinstance(derived, Mapping) else {}
    main_points = [
        {"code": str(pt.get("code") or ""), "name": str(pt.get("name") or "")}
        for pt in points or ()
        if pt.get("role") == "main"
    ][:6]
    aux_points = [
        {"code": str(pt.get("code") or ""), "name": str(pt.get("name") or "")}
        for pt in points or ()
        if pt.get("role") == "auxiliary"
    ][:4]
    compact_facets = _compact_facets(facets)
    content_key = str(question_data.get("content_key") or "").strip()
    if not content_key:
        canonical_content = _WHITESPACE_RE.sub(
            " ", strip_source_attribution_comment(str(question_data.get("content") or ""))
        ).strip()
        content_key = hashlib.sha256(canonical_content.encode("utf-8")).hexdigest()
    brief_limit = 120 if "core" in compact_facets else 180
    effective_tier = derived_map.get("effective_tier")
    roles_mask = derived_map.get("effective_roles_mask")
    roles = (
        list(derived_map["effective_roles"])
        if isinstance(derived_map.get("effective_roles"), list)
        else mask_to_roles(int(roles_mask or 0))
    )
    try:
        raw_goals = question_data.get("training_goals")
        if raw_goals is None:
            raw_goals = question_data.get("training_goals_json")
        training_goals = normalize_training_goals(raw_goals)
    except ValueError:
        training_goals = []
    try:
        solution_style = normalize_solution_style(question_data.get("solution_style"))
    except ValueError:
        solution_style = None
    card = {
        "id": question_data.get("id"),
        "course_id": question_data.get("course_id") or "cn_hs_math",
        "question_type": question_data.get("question_type") or "",
        "curriculum": {
            "compulsory": question_data.get("category_compulsory") or "",
            "chapter": question_data.get("category_chapter") or "",
            "knowledge": question_data.get("category_knowledge") or "",
        },
        "topics": [
            {
                "id": str(topic.get("id") or topic.get("topic_id") or ""),
                "name": str(topic.get("name") or ""),
                "strength": int(topic.get("strength", topic.get("match_strength", 0))),
            }
            for topic in (topics or ())[:6]
        ],
        "main_points": main_points,
        "aux_points": aux_points,
        "facets": compact_facets,
        "complexity": {
            "tier": effective_tier,
            "label": COMPLEXITY_TIER_LABELS.get(effective_tier, "未判定"),
            "source": derived_map.get("effective_tier_source") or "unknown",
            "calc_load": derived_map.get("calc_load"),
            "synthesis_span": derived_map.get("synthesis_span", 0),
        },
        "roles": roles,
        "training_goals": training_goals,
        "solution_style": solution_style,
        "provenance": {
            "source": _compact_text(question_data.get("source"), 120),
            "exam_type": question_data.get("exam_type") or "unknown",
            "source_year": derived_map.get("source_year"),
            "source_exam_kind": derived_map.get("source_exam_kind") or "unknown",
            "source_tier": derived_map.get("source_tier") or "unknown",
            "source_item_no": derived_map.get("source_item_no"),
            "source_slot_band": derived_map.get("source_slot_band") or "unknown",
            "source_adapted": bool(derived_map.get("source_adapted", False)),
        },
        "structure": {
            "stem_chars": int(derived_map.get("stem_chars", len(str(question_data.get("content") or "")))),
            "subquestion_count": int(derived_map.get("subquestion_count", 0)),
            "has_figure": bool(derived_map.get("has_figure", False)),
            "has_answer": bool(question_data.get("has_answer") or str(question_data.get("answer_markdown") or "").strip()),
            "usage_count": int(question_data.get("usage_count") or 0),
            "association_group_id": str(question_data.get("association_group_id") or ""),
            "content_key": content_key,
        },
        "stem_brief": _compact_text(question_data.get("content"), brief_limit),
    }
    if seq_num is not None:
        card["seq_num"] = seq_num
    if annotation_state:
        card["annotation_state"] = {
            "state": annotation_state.get("state") or "unannotated",
            "review_status": annotation_state.get("review_status") or "pending",
        }
    return card
