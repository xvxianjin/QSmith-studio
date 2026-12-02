"""Document-ingestion packages and shared source-review verifier registry."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


_SOURCE_REVIEW_VERIFIER: Callable[..., dict[str, Any]] | None = None


def register_source_review_verifier(verifier: Callable[..., dict[str, Any]]) -> None:
    """Register the Word source-review verifier without importing Word here."""
    if not callable(verifier):
        raise TypeError("source-review verifier must be callable")
    global _SOURCE_REVIEW_VERIFIER
    _SOURCE_REVIEW_VERIFIER = verifier


def verify_source_review_evidence(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Invoke the registered verifier; Word registers it when imported."""
    if _SOURCE_REVIEW_VERIFIER is None:
        raise RuntimeError("Word source-review verifier is not registered")
    return _SOURCE_REVIEW_VERIFIER(*args, **kwargs)
