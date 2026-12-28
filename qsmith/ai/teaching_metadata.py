"""Shared, optional teaching suggestions for existing extraction requests."""
from qsmith.ai.math_annotation import normalize_math_annotation
from qsmith.questions.complexity import PEDAGOGICAL_ROLES

TEACHING_RULE = """
每道题的 teaching 对象包含以下字段，证据不足时相应数组或对象留空。
additional_paths 列出实际用到的其他教材位置，每项为目录原文 compulsory、chapter、knowledge（可空）。
complexity_rubric_json 包含 reasoning_depth 推理深度、calc_load 运算量、synthesis_span 综合跨度、
condition_opacity 条件隐蔽度，各取整数 0 基础、1 中等、2 高。basis 为 stem_only 或 with_answer（有原解时）。
pedagogical_roles 可多选 routine 常规、pitfall 易错、synthesis 综合、novel_extension 拓展、experiment 物理实验。
tags 为简短专题名数组。facets 为教学标注数组，每项含 facet_type、content、evidence_source、evidence_quote。
core 考点和 condition 条件必须逐字引用 content，method 方法和 pitfall 易错点也可引用 answer_markdown 原解。
引用必须是连续原文。缺少解题必需的图或条件时不要猜测评分或方法。不要输出传统难度。
"""

TEACHING_FIELDS = ("sub_knowledge", "complexity_tier", "complexity_source",
                   "complexity_rubric_json", "pedagogical_roles", "facets", "tags")


def teaching_suggestions(raw, question, *, image_status=None):
    if not isinstance(raw, dict):
        return {}
    content = question.get("content") or ""
    answer = question.get("answer_markdown") or ""
    if not isinstance(content, str) or not isinstance(answer, str):
        return {}
    if image_status is None:
        missing = question.get("image_paths") or any(
            marker in content + answer for marker in ("![", "/static/uploads/", "如图", "见图")
        )
        image_status = "missing" if missing else "not_required"
    annotation = normalize_math_annotation(
        raw, content=content, answer_markdown=answer, image_evidence_status=image_status,
    )
    result = {}
    if annotation["complexity_tier"]:
        for key in ("complexity_tier", "complexity_source", "complexity_rubric_json"):
            result[key] = annotation[key]
    if annotation["facets"]:
        result["facets"] = annotation["facets"]
    roles = raw.get("pedagogical_roles")
    if isinstance(roles, list):
        result["pedagogical_roles"] = [role for role in PEDAGOGICAL_ROLES if role in roles]
    tags = raw.get("tags")
    if isinstance(tags, list):
        result["tags"] = ",".join(
            tag for tag in tags[:10] if isinstance(tag, str) and 0 < len(tag) <= 32
        )
    return result
