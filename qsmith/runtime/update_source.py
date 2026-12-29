"""Resolve an explicitly configured update source without network or Git access."""
from __future__ import annotations

import os
import re
from collections.abc import Mapping

from qsmith.runtime.env_settings import env_value


def get_update_source(environ: Mapping[str, str] | None = None,
                      default_repo: str = "") -> dict:
    """Return safe public metadata; never include an invalid configuration value.

    ``default_repo`` is used only when the variable is unset; formal release
    packages pass the project repository so downloads update themselves.
    """
    value = env_value("QSMITH_UPDATE_REPO", environ, "") or default_repo
    if not value:
        return {
            "enabled": False, "repo": "", "release_url": "",
            "reason": "未配置更新源（QSMITH_UPDATE_REPO）。",
        }
    # GitHub owner: 1–39 ASCII characters, no edge or consecutive hyphens.
    # Repository: 1–100 ASCII characters; reject path segments and URL syntax.
    if (not isinstance(value, str)
            or re.fullmatch(
                r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}",
                value,
            ) is None
            or "--" in value.split("/")[0]
            or value.split("/")[-1] in {".", ".."}):
        return {
            "enabled": False, "repo": "", "release_url": "",
            "reason": "更新源配置无效，QSMITH_UPDATE_REPO 必须为合法的 owner/repo。",
        }
    return {
        "enabled": True, "repo": value,
        "api_url": f"https://api.github.com/repos/{value}/releases/latest",
        "release_url": f"https://github.com/{value}/releases/latest",
        "reason": "",
    }
