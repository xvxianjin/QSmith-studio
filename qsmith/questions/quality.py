"""Question quality summaries shared by API and user-facing views."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def summarize_question_quality(question: Any) -> dict[str, Any]:
    """Return a compact readiness summary while preserving detailed fields."""

    def read(name: str, default: Any = "") -> Any:
        if isinstance(question, Mapping):
            return question.get(name, default)
        return getattr(question, name, default)

    content_ok = bool(str(read("content") or "").strip())
    answer_ok = bool(str(read("answer_markdown") or "").strip())
    category_ok = bool(
        str(read("category_compulsory") or "").strip()
        and str(read("category_chapter") or "").strip()
    )
    source_ok = bool(str(read("source") or "").strip())
    image_paths = read("display_image_paths", None)
    if image_paths is None:
        image_paths = read("image_paths", []) or []
    images_ok = isinstance(image_paths, list)
    checks = {
        "content": {"status": "confirmed" if content_ok else "blocked"},
        "answer": {"status": "confirmed" if answer_ok else "needs_review"},
        "classification": {"status": "confirmed" if category_ok else "needs_review"},
        "source": {"status": "confirmed" if source_ok else "needs_review"},
        "images": {"status": "confirmed" if images_ok else "needs_review"},
    }
    if not content_ok:
        overall, label = "blocked", "禁止入库"
    elif answer_ok and category_ok:
        overall, label = "ready", "可直接使用"
    else:
        overall, label = "needs_review", "建议复核"
    return {
        "overall": overall,
        "label": label,
        "ready_for_paper": bool(content_ok and answer_ok and category_ok),
        "checks": checks,
    }
