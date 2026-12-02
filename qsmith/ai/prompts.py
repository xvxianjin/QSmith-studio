"""Generic prompt assembly helpers for AI request builders.

This module intentionally contains no domain prompt text, model configuration,
HTTP calls, or task-specific prompt builders. Business prompt text lives in
:mod:`qsmith.ai.prompts_business`.
"""

from __future__ import annotations


def join_prompt_sections(*sections: str) -> str:
    """Join non-empty prompt sections with one blank line between them."""
    return "\n\n".join(section.strip() for section in sections if section and section.strip())


def normalize_prompt_text(text: str) -> str:
    """Normalize line endings and trim outer whitespace without changing inner text."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


__all__ = ["join_prompt_sections", "normalize_prompt_text"]
