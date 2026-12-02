"""Read current QSmith settings while accepting legacy MathBank keys."""

import os
from collections.abc import Mapping


def legacy_names(name: str) -> tuple[str, ...]:
    if name.startswith("QSMITH_"):
        suffix = name.removeprefix("QSMITH_")
        names = ["MATHBANK_" + suffix]
        if name == "QSMITH_PDF_OCR_CONCURRENCY":
            names.append("PDF_OCR_CONCURRENCY")
        return tuple(names)
    return ()


def legacy_name(name: str) -> str | None:
    names = legacy_names(name)
    return names[0] if names else None


def env_value(name: str, environ: Mapping[str, str] | None = None, default=None):
    environment = os.environ if environ is None else environ
    if name in environment:
        return environment[name]
    for old_name in legacy_names(name):
        if old_name in environment:
            return environment[old_name]
    return default


def env_name(name: str, environ: Mapping[str, str] | None = None) -> str:
    environment = os.environ if environ is None else environ
    if name in environment:
        return name
    for old_name in legacy_names(name):
        if old_name in environment:
            return old_name
    return name
