"""Pure complexity rubric, L∞+L1 tier mapping, and pedagogical-role helpers.

No database, filesystem, network, or model dependencies. These rules separate
school-independent structural complexity (T1-T4) from legacy pedagogical
roles while keeping
legacy ``Question.difficulty`` strings untouched and compatible.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json


COMPLEXITY_TIERS = (1, 2, 3, 4)
COMPLEXITY_TIER_LABELS = {
    1: "保底基础",
    2: "常规通法",
    3: "综合变式",
    4: "压轴拔高",
}
PERSISTED_COMPLEXITY_SOURCES = ("manual", "rubric_ai", "unknown")
COMPLEXITY_SOURCES = ("manual", "rubric_ai", "provenance_prior", "legacy_mapped", "unknown")
PEDAGOGICAL_ROLES = ("routine", "pitfall", "synthesis", "novel_extension", "experiment")
ROLE_BITS = {
    "routine": 1,
    "pitfall": 2,
    "synthesis": 4,
    "novel_extension": 8,
    "experiment": 16,
}
ROLE_LABELS = {
    "routine": "常规通法",
    "pitfall": "易错辨析",
    "synthesis": "综合融合",
    "novel_extension": "新情境/拓展",
    "experiment": "实验探究",
}
RUBRIC_AXES = ("reasoning_depth", "calc_load", "synthesis_span", "condition_opacity")
RUBRIC_BASES = ("with_answer", "stem_only", "unknown")

_LEGACY_TIER_MAP = {
    "easy": 1,
    "normal": 2,
    "medium": 2,
    "challenge": 3,
    "hard": 3,
    "qiangji": 4,
}


def normalize_complexity_tier(value) -> int | None:
    """Return an integer tier 1..4, or None when unset."""

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("结构复杂度必须是 1 至 4 的整数或空值")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if not text.isascii() or not text.isdigit():
            raise ValueError("结构复杂度必须是 1 至 4 的整数")
        value = int(text)
    if not isinstance(value, int) or value not in COMPLEXITY_TIERS:
        raise ValueError("结构复杂度必须是 1 至 4 的整数")
    return value


def normalize_complexity_source(value) -> str:
    """Validate a persisted complexity provenance value."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return "unknown"
    if not isinstance(value, str):
        raise ValueError("复杂度来源必须是文本")
    text = value.strip().lower()
    if text not in PERSISTED_COMPLEXITY_SOURCES:
        raise ValueError("复杂度来源仅支持 manual、rubric_ai 或 unknown")
    return text


def normalize_rubric(value) -> dict:
    """Normalize a 4-axis 0/1/2 complexity rubric JSON string or mapping."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return {}
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError as exc:
            raise ValueError("复杂度评分明细不是有效 JSON") from exc
    elif isinstance(value, Mapping):
        decoded = dict(value)
    else:
        raise ValueError("复杂度评分明细必须是对象或 JSON 字符串")
    if not isinstance(decoded, Mapping):
        raise ValueError("复杂度评分明细必须是对象")
    result: dict = {}
    for axis in RUBRIC_AXES:
        if axis not in decoded or decoded[axis] is None:
            continue
        raw = decoded[axis]
        if isinstance(raw, bool) or not isinstance(raw, int) or raw not in (0, 1, 2):
            raise ValueError(f"复杂度维度 {axis} 必须是 0、1 或 2 的整数")
        result[axis] = raw
    if "basis" in decoded and decoded["basis"] is not None:
        basis = str(decoded["basis"]).strip().lower()
        if basis not in RUBRIC_BASES:
            raise ValueError("复杂度评估依据仅支持 with_answer、stem_only 或 unknown")
        result["basis"] = basis
    return result


def compute_complexity_tier(rubric: Mapping) -> int | None:
    """Map four observable 0/1/2 axes to T1-T4 via an L∞ + L1 rule.

    A single axis at 2 among reasoning depth, calculation load, or condition
    opacity floors the item at T3 so single-axis hard items never collapse to T2.
    """

    if not isinstance(rubric, Mapping):
        return None
    if any(axis not in rubric for axis in RUBRIC_AXES):
        return None
    values = {}
    for axis in RUBRIC_AXES:
        raw = rubric[axis]
        if isinstance(raw, bool) or not isinstance(raw, int) or raw not in (0, 1, 2):
            return None
        values[axis] = raw
    h = values["reasoning_depth"]
    c = values["calc_load"]
    s = values["synthesis_span"]
    o = values["condition_opacity"]
    total = h + c + s + o
    peak = max(h, c, o)
    twos = sum(1 for item in (h, c, s, o) if item == 2)
    if total <= 1 and peak <= 1:
        return 1
    if total >= 6 or (total >= 5 and twos >= 2):
        return 4
    if total >= 4 or peak == 2:
        return 3
    return 2


def normalize_pedagogical_roles(value, *, course_id: str = "cn_hs_math") -> list[str]:
    """Validate and canonicalize multi-select pedagogical role labels."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                raw_items = json.loads(stripped)
            except ValueError as exc:
                raise ValueError("教学角色不是有效 JSON 数组") from exc
        else:
            raw_items = [item.strip() for item in stripped.replace("，", ",").split(",") if item.strip()]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        raw_items = list(value)
    else:
        raise ValueError("教学角色必须是数组")
    if not isinstance(raw_items, list):
        raise ValueError("教学角色必须是数组")
    chosen = set()
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError("教学角色项必须是文本")
        role = item.strip().lower()
        if not role:
            continue
        if role not in ROLE_BITS:
            raise ValueError(f"不支持的教学角色: {role}")
        chosen.add(role)
    if course_id == "cn_hs_math" and "experiment" in chosen:
        chosen.discard("experiment")
    return [role for role in PEDAGOGICAL_ROLES if role in chosen]


def roles_to_mask(roles: Sequence[str] | set[str]) -> int:
    mask = 0
    for role in roles or ():
        bit = ROLE_BITS.get(role)
        if bit:
            mask |= bit
    return mask


def mask_to_roles(mask: int) -> list[str]:
    value = int(mask or 0)
    return [role for role in PEDAGOGICAL_ROLES if value & ROLE_BITS[role]]


def compute_synthesis_span(
    *,
    main_chapters: set[str] | Sequence[str],
    total_points: int,
    subquestion_count: int,
) -> int:
    """Deterministically estimate cross-module synthesis span on 0..2."""

    chapter_count = len({str(ch).strip() for ch in (main_chapters or ()) if str(ch).strip()})
    if chapter_count >= 2 or (total_points >= 4 and subquestion_count >= 2):
        return 2
    if total_points >= 2 or subquestion_count >= 2:
        return 1
    return 0


def _provenance_prior_tier(
    source_profile: Mapping,
    *,
    question_type: str = "",
) -> int | None:
    if not source_profile or source_profile.get("source_adapted"):
        return None
    tier = source_profile.get("source_tier")
    band = source_profile.get("source_slot_band")
    exam_kind = source_profile.get("source_exam_kind")
    if tier not in {"national", "provincial", "municipal_key"}:
        return None
    if band == "entry":
        return 2 if question_type == "detailed_answer" else 1
    if band == "mid":
        if tier == "national" and question_type == "detailed_answer":
            return 3
        return 2
    if band == "tail":
        if exam_kind in {"gaokao", "ap_official"} or tier in {"national", "provincial"}:
            return 4
        return 3
    return None


def derive_effective_profile_signals(
    *,
    explicit_tier: int | None,
    explicit_source: str,
    rubric: Mapping | None,
    explicit_roles: Sequence[str],
    legacy_difficulty: str,
    source_profile: Mapping,
    synthesis_span: int,
    has_pitfall_facet: bool,
    is_experiment_question: bool,
    has_answer: bool,
    question_type: str = "",
    course_id: str = "cn_hs_math",
) -> dict:
    """Resolve effective T1-T4 tier, provenance source, and pedagogical roles."""

    rubric_dict = rubric if isinstance(rubric, Mapping) else {}
    legacy = str(legacy_difficulty or "").strip().lower()
    persisted_source = normalize_complexity_source(explicit_source)
    persisted_tier = normalize_complexity_tier(explicit_tier)

    effective_tier: int | None = None
    effective_source = "unknown"

    if persisted_source == "manual" and persisted_tier is not None:
        effective_tier = persisted_tier
        effective_source = "manual"
    else:
        rubric_tier = compute_complexity_tier(rubric_dict)
        if rubric_tier is not None:
            basis = rubric_dict.get("basis", "with_answer" if has_answer else "stem_only")
            if (
                (not has_answer or basis == "stem_only")
                and source_profile.get("source_slot_band") == "tail"
                and source_profile.get("source_tier") in {"national", "provincial", "municipal_key"}
                and rubric_tier < 3
            ):
                rubric_tier = 3
            effective_tier = rubric_tier
            effective_source = "rubric_ai"
        elif persisted_tier is not None:
            effective_tier = persisted_tier
            effective_source = persisted_source if persisted_source != "unknown" else "rubric_ai"
        else:
            prior_tier = _provenance_prior_tier(source_profile, question_type=question_type)
            if prior_tier is not None:
                effective_tier = prior_tier
                effective_source = "provenance_prior"
            elif legacy in _LEGACY_TIER_MAP:
                # Explicitly never map "easy_error" to a difficulty tier.
                effective_tier = _LEGACY_TIER_MAP[legacy]
                effective_source = "legacy_mapped"

    normalized_explicit_roles = normalize_pedagogical_roles(explicit_roles, course_id=course_id)
    if normalized_explicit_roles:
        roles = set(normalized_explicit_roles)
    else:
        roles = set()
        if legacy == "easy_error" or has_pitfall_facet:
            roles.add("pitfall")
        if synthesis_span >= 2:
            roles.add("synthesis")
        if legacy == "qiangji" or source_profile.get("source_exam_kind") == "contest_qiangji":
            roles.add("novel_extension")
        if is_experiment_question and course_id != "cn_hs_math":
            roles.add("experiment")
    ordered_roles = [role for role in PEDAGOGICAL_ROLES if role in roles]
    calc_load = rubric_dict.get("calc_load")
    if not isinstance(calc_load, int) or isinstance(calc_load, bool) or calc_load not in (0, 1, 2):
        calc_load = None
    return {
        "effective_tier": effective_tier,
        "effective_tier_source": effective_source,
        "calc_load": calc_load,
        "synthesis_span": synthesis_span,
        "effective_roles": ordered_roles,
        "effective_roles_mask": roles_to_mask(ordered_roles),
    }


TRAINING_GOALS = ("concept", "basic", "combined")
TRAINING_GOAL_LABELS = {
    "concept": "概念认知",
    "basic": "基本功应用",
    "combined": "综合强化",
}
SOLUTION_STYLES = ("standard", "variation", "unconventional")
SOLUTION_STYLE_LABELS = {
    "standard": "常规",
    "variation": "变式",
    "unconventional": "非常规",
}


def normalize_training_goals(value) -> list[str]:
    """Validate and canonicalize multi-select training goals."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                raw_items = json.loads(stripped)
            except ValueError as exc:
                raise ValueError("训练目标不是有效 JSON 数组") from exc
        else:
            raw_items = [item.strip() for item in stripped.replace("，", ",").split(",") if item.strip()]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        raw_items = list(value)
    else:
        raise ValueError("训练目标必须是数组")
    if not isinstance(raw_items, list):
        raise ValueError("训练目标必须是数组")
    selected = set()
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError("训练目标项必须是文本")
        goal = item.strip().lower()
        if not goal:
            continue
        if goal not in TRAINING_GOALS:
            raise ValueError(f"不支持的训练目标: {goal}")
        selected.add(goal)
    return [goal for goal in TRAINING_GOALS if goal in selected]


def normalize_solution_style(value) -> str | None:
    """Validate one optional solution-path conventionality value."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError("解法常规性必须是文本或空值")
    style = value.strip().lower()
    if style not in SOLUTION_STYLES:
        raise ValueError("解法常规性仅支持 standard、variation、unconventional 或空值")
    return style
