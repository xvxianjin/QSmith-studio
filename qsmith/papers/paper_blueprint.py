"""Built-in paper recipes (blueprints) for all four courses.

A blueprint describes the paper, never a question: ordered sections, one
target complexity tier per slot (T1..T4, ``None`` = no tier preference) and
minimum counts of pedagogical roles. "Top provincial school final" therefore
lives here instead of as a question column. Pure data, no database access.
"""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
import re


def _section(question_type, tiers, score, *, label="", required_roles=()):
    return {
        "question_type": question_type,
        "label": label or question_type,
        "slots": [{"target_tier": tier, "required_roles": list(required_roles)} for tier in tiers],
        "score": score,
    }


def _ap_exam(course_id, title):
    # 2027 CED: 42 MCQ + 4 FRQ, each half 50%. FRQ order follows science
    # practices, not monotonic difficulty, so FRQ slots carry no tier target.
    mcq_tiers = [1] * 8 + [2] * 18 + [3] * 12 + [4] * 4
    return {
        "id": f"{course_id}_exam_2027",
        "course_id": course_id,
        "title": title,
        "paper_type": "ap_exam",
        "sections": [
            _section("single_choice", mcq_tiers, 1, label="Multiple Choice"),
            _section("detailed_answer", [None] * 4, 10, label="Free Response"),
        ],
        "role_minimums": {"synthesis": 6, "experiment": 1},
        "max_per_topic": 6,
    }


_BLUEPRINTS = {
    "cn_hs_math_key_school_final": {
        "id": "cn_hs_math_key_school_final",
        "course_id": "cn_hs_math",
        "title": "省重点中学期末卷（19 题新高考结构）",
        "paper_type": "exam_19",
        "sections": [
            _section("single_choice", [1, 1, 2, 2, 2, 2, 3, 3], 5, label="单选题"),
            _section("multi_choice", [2, 2, 3], 6, label="多选题"),
            _section("fill_in_blank", [1, 2, 3], 5, label="填空题"),
            _section("detailed_answer", [2, 2, 3, 3, 4], 15, label="解答题"),
        ],
        # Foundation, error-prone and comprehensive problems must all appear.
        "role_minimums": {"routine": 6, "pitfall": 3, "synthesis": 3},
        "max_per_topic": 2,
    },
    "cn_hs_math_regular_final": {
        "id": "cn_hs_math_regular_final",
        "course_id": "cn_hs_math",
        "title": "普通中学期末卷（19 题新高考结构）",
        "paper_type": "exam_19",
        "sections": [
            _section("single_choice", [1, 1, 1, 2, 2, 2, 2, 3], 5, label="单选题"),
            _section("multi_choice", [1, 2, 2], 6, label="多选题"),
            _section("fill_in_blank", [1, 2, 2], 5, label="填空题"),
            _section("detailed_answer", [1, 2, 2, 3, 3], 15, label="解答题"),
        ],
        "role_minimums": {"routine": 9, "pitfall": 2, "synthesis": 2},
        "max_per_topic": 2,
    },
    "cn_hs_physics_key_school_final": {
        "id": "cn_hs_physics_key_school_final",
        "course_id": "cn_hs_physics",
        "title": "省重点中学物理期末卷",
        "paper_type": "physics_exam",
        "sections": [
            _section("single_choice", [1, 1, 2, 2, 2, 3, 3], 4, label="单选题"),
            _section("multi_choice", [2, 3, 3], 6, label="多选题"),
            _section("detailed_answer", [2, 3], 8, label="实验题", required_roles=("experiment",)),
            _section("detailed_answer", [2, 3, 4], 12, label="计算题"),
        ],
        "role_minimums": {"routine": 4, "pitfall": 2, "synthesis": 2, "experiment": 2},
        "max_per_topic": 2,
    },
    "ap_physics_c_mechanics_exam_2027": _ap_exam(
        "ap_physics_c_mechanics", "AP Physics C: Mechanics 2027 full exam"),
    "ap_physics_c_em_exam_2027": _ap_exam(
        "ap_physics_c_em", "AP Physics C: E&M 2027 full exam"),
}


def list_blueprints(course_id: str | None = None) -> list[dict]:
    """Return compact blueprint summaries, optionally for one course."""
    result = []
    for item in _BLUEPRINTS.values():
        if course_id and item["course_id"] != course_id:
            continue
        result.append({
            "id": item["id"], "course_id": item["course_id"], "title": item["title"],
            "paper_type": item["paper_type"],
            "question_count": sum(len(s["slots"]) for s in item["sections"]),
        })
    return result


def normalize_blueprint(value, *, course_id: str | None = None) -> dict:
    """Validate and copy a bounded custom blueprint supplied by the UI."""
    if not isinstance(value, Mapping):
        raise ValueError("自定义试卷配方必须是对象")
    if set(value) - {"id", "course_id", "title", "paper_type", "sections", "role_minimums", "max_per_topic"}:
        raise ValueError("自定义试卷配方包含不支持的字段")
    result = deepcopy(dict(value))
    if not isinstance(result.get("id"), str) or not re.fullmatch(r"custom_[A-Za-z0-9_-]{1,72}", result["id"]):
        raise ValueError("自定义试卷配方 ID 无效")
    if not isinstance(result.get("course_id"), str) or (course_id and result["course_id"] != course_id):
        raise ValueError("自定义试卷配方与课程不一致")
    if not isinstance(result.get("title"), str) or not result["title"].strip() or len(result["title"]) > 120:
        raise ValueError("自定义试卷配方标题无效")
    paper_types = {
        "cn_hs_math": {"exam", "quiz", "exam_19"},
        "cn_hs_physics": {"exam", "quiz", "exam_19", "physics_exam", "physics_custom"},
        "ap_physics_c_mechanics": {"ap_exam", "ap_practice"},
        "ap_physics_c_em": {"ap_exam", "ap_practice"},
    }
    if result.get("paper_type") not in paper_types.get(result["course_id"], set()):
        raise ValueError("自定义试卷模板无效")
    sections = result.get("sections")
    if not isinstance(sections, list) or not 1 <= len(sections) <= 20:
        raise ValueError("自定义配方须包含 1 至 20 个题型区块")
    allowed_types = {"single_choice", "multi_choice", "fill_in_blank", "detailed_answer"}
    allowed_roles = {"routine", "pitfall", "synthesis", "novel_extension", "experiment"}
    total_slots = 0
    for section in sections:
        if not isinstance(section, dict) or set(section) - {"question_type", "label", "slots", "score"}:
            raise ValueError("自定义配方区块格式无效")
        if section.get("question_type") not in allowed_types:
            raise ValueError("自定义配方包含不支持的题型")
        label = section.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > 40:
            raise ValueError("自定义配方区块标题无效")
        score = section.get("score")
        if type(score) is not int or not 1 <= score <= 100:
            raise ValueError("自定义配方单题分值须为 1 至 100 的整数")
        slots = section.get("slots")
        if not isinstance(slots, list) or not slots or len(slots) > 100:
            raise ValueError("自定义配方区块须包含 1 至 100 个题位")
        total_slots += len(slots)
        for slot in slots:
            if not isinstance(slot, dict) or set(slot) - {"target_tier", "required_roles"}:
                raise ValueError("自定义配方题位格式无效")
            tier = slot.get("target_tier")
            if tier is not None and (type(tier) is not int or not 1 <= tier <= 4):
                raise ValueError("目标复杂度须为 T1 至 T4 或不限")
            roles = slot.get("required_roles", [])
            if not isinstance(roles, list) or any(role not in allowed_roles for role in roles):
                raise ValueError("自定义配方包含不支持的教学角色")
            slot["required_roles"] = list(dict.fromkeys(roles))
    if total_slots > 100:
        raise ValueError("自定义配方最多包含 100 个题位")
    minimums = result.get("role_minimums", {})
    if not isinstance(minimums, dict) or any(
        role not in allowed_roles or type(count) is not int or not 0 <= count <= total_slots
        for role, count in minimums.items()
    ):
        raise ValueError("教学角色最低数量无效")
    max_per_topic = result.get("max_per_topic", 2)
    if type(max_per_topic) is not int or not 1 <= max_per_topic <= 100:
        raise ValueError("单专题题数上限无效")
    result["role_minimums"] = dict(minimums)
    result["max_per_topic"] = max_per_topic
    return result


def get_blueprint(blueprint_id: str | dict, *, course_id: str | None = None) -> dict:
    """Return a validated copy of a built-in or custom blueprint."""
    if isinstance(blueprint_id, dict):
        if blueprint_id.get("id") in _BLUEPRINTS:
            return get_blueprint(blueprint_id["id"], course_id=course_id)
        return normalize_blueprint(blueprint_id, course_id=course_id)
    if blueprint_id not in _BLUEPRINTS:
        raise ValueError(f"未知的试卷配方: {blueprint_id}")
    result = deepcopy(_BLUEPRINTS[blueprint_id])
    if course_id and result["course_id"] != course_id:
        raise ValueError("试卷配方与课程不一致")
    return result


def blueprint_slots(blueprint: dict) -> list[dict]:
    """Flatten sections into ordered slots with a stable ``slot_index``."""
    slots = []
    for section_index, section in enumerate(blueprint["sections"]):
        for slot in section["slots"]:
            slots.append({
                "slot_index": len(slots),
                "section_index": section_index,
                "section_label": section["label"],
                "question_type": section["question_type"],
                "target_tier": slot["target_tier"],
                "required_roles": list(slot.get("required_roles", ())),
                "score": section["score"],
            })
    return slots
