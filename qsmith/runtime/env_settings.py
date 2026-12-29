"""Read QSmith settings from canonical QSMITH_* environment variables."""

import os
from collections.abc import Mapping


def env_value(name: str, environ: Mapping[str, str] | None = None, default=None):
    if not isinstance(name, str) or not name.startswith("QSMITH_"):
        return default
    environment = os.environ if environ is None else environ
    return environment.get(name, default)


def env_name(name: str, environ: Mapping[str, str] | None = None) -> str:
    return name if isinstance(name, str) and name.startswith("QSMITH_") else ""
