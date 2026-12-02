"""Bounded resource limits, resolved after the application's environment load.

Defaults preserve existing operation. Overrides require a restart and never
disable image decoding, path validation, cancellation or evidence checks.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import os
import warnings

from qsmith.runtime.env_compat import env_value

MIB = 1024 * 1024


@dataclass(frozen=True)
class ProcessingLimits:
    image_upload_bytes: int = 10 * MIB
    image_pixels: int = 30_000_000
    normalized_image_bytes: int = 20 * MIB
    document_upload_bytes: int = 30 * MIB
    text_source_bytes: int = 5 * MIB
    pdf_pages: int = 80
    document_workers: int = 2
    document_queue: int = 4
    classify_images: int = 4
    classify_image_bytes: int = 4 * MIB
    pdf_ocr_workers: int = 4


# name, default, minimum, maximum, unit multiplier
LIMIT_SPECS = {
    "image_upload_bytes": ("QSMITH_MAX_IMAGE_MIB", 10, 1, 64, MIB),
    "image_pixels": ("QSMITH_MAX_IMAGE_MEGAPIXELS", 30, 1, 120, 1_000_000),
    "normalized_image_bytes": ("QSMITH_MAX_NORMALIZED_IMAGE_MIB", 20, 1, 64, MIB),
    "document_upload_bytes": ("QSMITH_MAX_DOCUMENT_MIB", 30, 1, 256, MIB),
    "text_source_bytes": ("QSMITH_MAX_TEXT_SOURCE_MIB", 5, 1, 32, MIB),
    "pdf_pages": ("QSMITH_MAX_PDF_PAGES", 80, 1, 500, 1),
    "document_workers": ("QSMITH_DOCUMENT_WORKERS", 2, 1, 4, 1),
    "document_queue": ("QSMITH_DOCUMENT_QUEUE", 4, 0, 64, 1),
    "classify_images": ("QSMITH_CLASSIFY_MAX_IMAGES", 4, 1, 12, 1),
    "classify_image_bytes": ("QSMITH_CLASSIFY_IMAGE_MIB", 4, 1, 16, MIB),
    "pdf_ocr_workers": ("QSMITH_PDF_OCR_CONCURRENCY", 4, 1, 12, 1),
}

# Limits exposed by the web settings form.  Every entry is written to .env and
# only takes effect after a restart; the frozen LIMITS above stay untouched.
EDITABLE_LIMIT_FIELDS = (
    "pdf_ocr_workers",
    "document_upload_bytes",
    "pdf_pages",
    "image_upload_bytes",
    "image_pixels",
    "document_workers",
    "document_queue",
)

_UNIT_LABELS = {MIB: "MiB", 1_000_000: "MP", 1: ""}


def bounded_integer(environment, name, default, minimum, maximum):
    raw = env_value(name, environment)
    if raw is None:
        return default
    value = raw.strip() if isinstance(raw, str) else ""
    if (1 <= len(value) <= len(str(maximum)) and value.isascii()
            and value.isdecimal() and minimum <= int(value) <= maximum):
        return int(value)
    warnings.warn(f"{name} must be an integer from {minimum} to {maximum}; "
                  f"using default {default}.", RuntimeWarning, stacklevel=3)
    return default


def resolve_processing_limits(environ: Mapping[str, str] | None = None) -> ProcessingLimits:
    environment = os.environ if environ is None else environ
    return ProcessingLimits(**{field: bounded_integer(environment, name, default, low, high) * unit
        for field, (name, default, low, high, unit) in LIMIT_SPECS.items()})


LIMITS = resolve_processing_limits()
CLASSIFY_IMAGES = LIMITS.classify_images
CLASSIFY_IMAGE_BYTES = LIMITS.classify_image_bytes


def public_processing_limits():
    return asdict(LIMITS)


def editable_limit_options():
    """Return the bounded settings-form values without exposing raw env text."""
    return [{
        "field": field,
        "env": LIMIT_SPECS[field][0],
        "value": getattr(LIMITS, field) // LIMIT_SPECS[field][4],
        "minimum": LIMIT_SPECS[field][2],
        "maximum": LIMIT_SPECS[field][3],
        "step": 1,
        "unit": _UNIT_LABELS.get(LIMIT_SPECS[field][4], ""),
    } for field in EDITABLE_LIMIT_FIELDS]


def limit_override_updates(values):
    """Validate web-form limit values; return {env_name: stored_text}."""
    if not isinstance(values, Mapping):
        raise ValueError("limits 必须是以配置项为键的对象")
    unknown = set(values) - set(EDITABLE_LIMIT_FIELDS)
    if unknown:
        raise ValueError("limits 包含不支持的配置项")
    updates = {}
    for field in EDITABLE_LIMIT_FIELDS:
        if field not in values:
            continue
        name, _default, minimum, maximum, unit = LIMIT_SPECS[field]
        raw = values[field]
        text = str(raw).strip() if isinstance(raw, (int, str)) and not isinstance(raw, bool) else ""
        if (not text or len(text) > len(str(maximum)) or not text.isascii()
                or not text.isdecimal() or not minimum <= int(text) <= maximum):
            raise ValueError(f"{name} 必须是 {minimum} 到 {maximum} 之间的整数")
        updates[name] = str(int(text) * unit)
    return updates
