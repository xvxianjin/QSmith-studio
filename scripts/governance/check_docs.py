"""Markdown 本地链接与锚点检查。

范围：根 ``README.md`` / ``README_EN.md`` / ``AGENTS.md`` / ``docs/**/*.md``。
只做启发式静态解析：跳过代码块、行内代码、外链与纯 URL；被 Git 忽略且未
跟踪的 ``docs/``、``过程记录/``、``.工作区/`` 目标按本机材料报告为 info，
不当成断链。Markdown 语义（渲染器差异、HTML 链接等）不做自动判定。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

from scripts.governance import Finding

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
HTML_TAG_RE = re.compile(r"<[^>]+>")
SLUG_DROP_RE = re.compile(r"[^\w\- ]", re.UNICODE)


def _iter_docs(root: Path) -> list[Path]:
    files: list[Path] = []
    for name in ("README.md", "README_EN.md", "AGENTS.md"):
        path = root / name
        if path.is_file():
            files.append(path)
    docs = root / "docs"
    if docs.is_dir():
        files.extend(sorted(p for p in docs.rglob("*.md") if p.is_file()))
    return files


def _git_toplevel(root: Path) -> Path | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    value = result.stdout.decode("utf-8", "replace").strip()
    return Path(value).resolve() if value else None


def _tracked(root: Path) -> set[str] | None:
    if _git_toplevel(root) != root.resolve():
        return None
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return {item for item in result.stdout.decode("utf-8", "replace").split("\0") if item}


def slugify(text: str) -> str:
    text = HTML_TAG_RE.sub("", text)
    text = text.replace("`", "")
    text = re.sub(r"[*_]{1,3}", "", text)
    text = text.strip().lower()
    text = SLUG_DROP_RE.sub("", text)
    return text.replace(" ", "-")


def _headings(lines: list[str]) -> list[tuple[int, str]]:
    """按 GitHub 近似规则返回 (行号, 锚点)，重复标题追加 -1、-2。"""
    seen: dict[str, int] = {}
    result: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for number, line in enumerate(lines, start=1):
        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(2)
            if not in_fence:
                in_fence, fence_marker = True, marker[0]
            elif marker[0] == fence_marker:
                in_fence = False
            continue
        if in_fence:
            continue
        match = HEADING_RE.match(line)
        if not match:
            continue
        base = slugify(match.group(2))
        count = seen.get(base, 0)
        seen[base] = count + 1
        result.append((number, base if count == 0 else f"{base}-{count}"))
    return result


def _strip_inline_code(line: str) -> str:
    return INLINE_CODE_RE.sub("", line)


def _target_relative(root: Path, source: Path, target: str) -> Path | None:
    target = unquote(target)
    if target.startswith("/"):
        candidate = root / target.lstrip("/")
    else:
        candidate = source.parent / target
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return candidate


def _is_local_only(root: Path, candidate: Path, tracked: set[str] | None) -> bool:
    if tracked is None:
        return False
    try:
        rel = candidate.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return False
    if rel in tracked:
        return False
    if not rel.startswith(("docs/", "过程记录/", ".工作区/")):
        return False
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--no-index", "-q", "--", rel],
            capture_output=True,
        )
    except OSError:
        return False
    return result.returncode == 0


def collect(root: Path) -> list[Finding]:
    root = root.resolve()
    tracked = _tracked(root)
    findings: list[Finding] = []

    for source in _iter_docs(root):
        rel_source = source.relative_to(root).as_posix()
        try:
            lines = source.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"无法读取 {rel_source}: {exc}") from exc

        anchors = _headings(lines)
        anchor_names = {name for _, name in anchors}
        reported_duplicates: set[str] = set()
        for number, name in anchors:
            base = re.sub(r"-\d+$", "", name)
            if name != base and base not in reported_duplicates:
                reported_duplicates.add(base)
                findings.append(
                    Finding(rel_source, number, "medium", "duplicate-anchor", f"重复标题锚点：{base}")
                )

        in_fence = False
        fence_marker = ""
        for number, raw in enumerate(lines, start=1):
            fence = FENCE_RE.match(raw)
            if fence:
                marker = fence.group(2)
                if not in_fence:
                    in_fence, fence_marker = True, marker[0]
                elif marker[0] == fence_marker:
                    in_fence = False
                continue
            if in_fence:
                continue
            line = _strip_inline_code(raw)
            for match in LINK_RE.finditer(line):
                target = match.group(2).strip()
                if not target or target.startswith("#"):
                    fragment = target[1:] if target.startswith("#") else ""
                    path_part = ""
                else:
                    if SCHEME_RE.match(target):
                        continue
                    path_part, _, fragment = target.partition("#")
                    fragment = unquote(fragment.strip())
                if path_part:
                    candidate = _target_relative(root, source, path_part)
                    if candidate is None:
                        findings.append(
                            Finding(rel_source, number, "info", "outside-root", f"链接指向仓库外：{path_part}")
                        )
                        continue
                    if not candidate.exists():
                        if _is_local_only(root, candidate, tracked):
                            findings.append(
                                Finding(
                                    rel_source,
                                    number,
                                    "info",
                                    "local-only",
                                    f"本机未分发材料，跳过断链判定：{path_part}",
                                )
                            )
                        else:
                            findings.append(
                                Finding(rel_source, number, "high", "broken-link", f"链接目标不存在：{path_part}")
                            )
                        continue
                    if fragment and candidate.suffix.lower() == ".md":
                        try:
                            target_lines = candidate.read_text(encoding="utf-8").splitlines()
                        except (OSError, UnicodeDecodeError) as exc:
                            raise RuntimeError(f"无法读取链接目标 {candidate}: {exc}") from exc
                        if fragment not in {name for _, name in _headings(target_lines)}:
                            findings.append(
                                Finding(
                                    rel_source,
                                    number,
                                    "high",
                                    "missing-anchor",
                                    f"锚点不存在：{path_part}#{fragment}",
                                )
                            )
                    continue
                if fragment and fragment not in anchor_names:
                    findings.append(
                        Finding(rel_source, number, "high", "missing-anchor", f"本文件锚点不存在：#{fragment}")
                    )
    return findings
