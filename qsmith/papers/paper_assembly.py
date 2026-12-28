"""Shared card-to-solver assembly helpers.

This module contains no database or HTTP code. It converts compact question
cards into the stable candidate shape consumed by :mod:`paper_solver`.
"""

from __future__ import annotations

from collections.abc import Mapping

from qsmith.papers.paper_blueprint import get_blueprint
from qsmith.papers.paper_solver import solve_paper


MAX_ASSEMBLY_CANDIDATES = 2000

_FILTER_FIELDS = frozenset({
    "query", "q", "source", "compulsory", "chapter", "knowledge",
    "knowledge_point_codes", "knowledge_query", "knowledge_point_mode",
    "knowledge_point_role", "knowledge_point_status", "qtype", "difficulty",
    "complexity_tiers", "roles", "roles_mode", "training_goals",
    "training_goals_mode", "solution_style", "source_tiers",
    "source_exam_kinds", "source_slot_band", "topic_ids", "exclude_adapted",
    "max_usage_count", "exam_type", "teaching_query", "sort",
})


def normalize_assembly_filters(value) -> dict:
    """Validate the public search subset and normalize its query alias."""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("组卷筛选条件必须是对象")
    unknown = sorted(set(value) - _FILTER_FIELDS)
    if unknown:
        raise ValueError("不支持的组卷筛选条件: " + ", ".join(unknown))
    filters = dict(value)
    if "q" in filters and "query" in filters:
        raise ValueError("组卷筛选条件不能同时提供 q 和 query")
    if "q" in filters:
        filters["query"] = filters.pop("q")
    return filters


def normalize_excluded_ids(value) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or len(value) > 2000:
        raise ValueError("排除题目 ID 必须是不超过2000项的数组")
    result = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValueError("排除题目 ID 必须是正整数")
        if item not in result:
            result.append(item)
    return result


def card_to_candidate(card: Mapping) -> dict:
    """Project one compact card into the solver's plain candidate contract."""
    structure = card.get("structure") if isinstance(card.get("structure"), Mapping) else {}
    complexity = card.get("complexity") if isinstance(card.get("complexity"), Mapping) else {}
    topics = card.get("topics") if isinstance(card.get("topics"), list) else []
    main_points = card.get("main_points") if isinstance(card.get("main_points"), list) else []
    aux_points = card.get("aux_points") if isinstance(card.get("aux_points"), list) else []
    return {
        "id": card.get("id"),
        "question_type": card.get("question_type") or "",
        "tier": complexity.get("tier"),
        "roles": card.get("roles") or (),
        "topic_ids": [item.get("id") for item in topics if isinstance(item, Mapping) and item.get("id")],
        "point_codes": [
            item.get("code")
            for item in [*main_points, *aux_points]
            if isinstance(item, Mapping) and item.get("code")
        ],
        "association_group_id": structure.get("association_group_id") or "",
        "content_key": structure.get("content_key") or f"id:{card.get('id')}",
        "usage_count": structure.get("usage_count") or 0,
    }


def assemble_cards(blueprint_id: str | dict, cards: list[Mapping], *, excluded_ids=()) -> dict:
    """Solve a blueprint using compact cards and return the selected plan."""
    blueprint = get_blueprint(blueprint_id)
    excluded = normalize_excluded_ids(excluded_ids)
    candidates = [card_to_candidate(card) for card in cards]
    solution = solve_paper(blueprint, candidates, excluded_ids=excluded)
    return {
        "blueprint": blueprint,
        "candidate_count": len(candidates),
        "excluded_ids": excluded,
        "solution": solution,
    }
