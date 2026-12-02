"""Compatibility bridge for the byte-frozen PDF helper.

``pdf_inspector_helper.py`` is moved without byte edits, so its existing
``from .content_locks import _next_math_span`` needs a package-local name.
This module re-exports the single B2 helper object; it is not a second
implementation and is not a B8 target.
"""

from qsmith.questions.content_locks import _next_math_span

__all__ = ["_next_math_span"]
