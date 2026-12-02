"""模块 README、入口与职责缺口检查。

只报告实际存在的 ``qsmith`` 包与模块：包缺 README / 缺四节记 medium，
模块缺 docstring 记 info。规划中的模块目录只报 info 规划缺口，绝不创建空包。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from scripts.governance import Finding

SECTIONS = ("职责", "入口", "依赖", "验证")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")

# 目标模块层级；仅用于报告“尚未创建”的规划缺口，不写目录、不作为失败阈值。
PLANNED_MODULES = (
    "runtime",
    "storage",
    "curriculum",
    "questions",
    "ingestion/pdf",
    "ingestion/word",
    "ingestion/image",
    "papers",
    "rendering",
    "exchange",
    "ai",
    "app",
)


def _package_dirs(root: Path) -> list[Path]:
    base = root / "qsmith"
    if not base.is_dir():
        return []
    return sorted({p.parent for p in base.rglob("__init__.py") if p.is_file()})


def _heading_texts(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"无法读取 {path}: {exc}") from exc
    texts: list[str] = []
    for line in lines:
        match = HEADING_RE.match(line)
        if match:
            texts.append(match.group(2).strip())
    return texts


def _check_package(root: Path, package: Path) -> list[Finding]:
    rel = package.relative_to(root).as_posix()
    readme = package / "README.md"
    findings: list[Finding] = []
    if not readme.is_file():
        findings.append(Finding(rel, 1, "medium", "missing-readme", "包缺少 README.md"))
        return findings
    texts = _heading_texts(readme)
    for section in SECTIONS:
        if not any(section in text for text in texts):
            findings.append(
                Finding(
                    readme.relative_to(root).as_posix(),
                    1,
                    "medium",
                    "missing-section",
                    f"README 缺少“{section}”小节",
                )
            )
    py_files = [p for p in package.glob("*.py") if p.name != "__init__.py"]
    if len(py_files) >= 3 and not (package / "contract.md").is_file():
        findings.append(
            Finding(rel, 1, "medium", "missing-contract", "复杂包缺少 contract.md（导出/依赖/退出条件）")
        )
    return findings


def _module_docstring(path: Path) -> str | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise RuntimeError(f"无法解析 {path}: {exc}") from exc
    return ast.get_docstring(tree)


def collect(root: Path) -> list[Finding]:
    root = root.resolve()
    findings: list[Finding] = []
    base = root / "qsmith"

    if (base / "README.md").is_file() is False and base.is_dir():
        findings.append(Finding("qsmith", 1, "medium", "missing-package-readme", "qsmith/ 缺少总 README"))

    for package in _package_dirs(root):
        if package == base:
            continue
        findings.extend(_check_package(root, package))

    for path in sorted(base.glob("*.py")):
        if not _module_docstring(path):
            findings.append(
                Finding(
                    path.relative_to(root).as_posix(),
                    1,
                    "info",
                    "module-docstring-missing",
                    "模块缺少 docstring，职责不可静态识别",
                )
            )

    for planned in PLANNED_MODULES:
        target = base / planned
        if not target.is_dir():
            findings.append(
                Finding(
                    "qsmith",
                    1,
                    "info",
                    "planned-gap",
                    f"规划模块尚未创建：qsmith/{planned}（仅报告，不建目录）",
                )
            )
    return findings
