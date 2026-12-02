from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from scripts.governance import check_docs

ROOT = Path(__file__).resolve().parents[2]


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _run_cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "scripts.governance.check", *args, "--root", str(root)],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        env=env,
    )


def test_clean_links_and_anchors_have_no_high(tmp_path: Path) -> None:
    _write(tmp_path, "README.md", "# 项目\n\n## 用法\n\n见 [文档](docs/a.md#细节)。\n")
    _write(tmp_path, "docs/a.md", "# A\n\n## 细节\n\n正文。\n")

    findings = check_docs.collect(tmp_path)

    assert not [f for f in findings if f.severity in {"high", "error"}]


def test_broken_link_and_missing_anchor_are_high(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "README.md",
        "# 项目\n\n[缺失](docs/missing.md)\n\n[锚点](docs/a.md#不存在)\n",
    )
    _write(tmp_path, "docs/a.md", "# A\n\n## 存在\n")

    findings = check_docs.collect(tmp_path)

    assert any(f.category == "broken-link" and f.severity == "high" for f in findings)
    assert any(f.category == "missing-anchor" and f.severity == "high" for f in findings)


def test_code_fence_inline_code_and_urls_are_ignored(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "README.md",
        "# 项目\n\n`[行内](docs/none-inline.md)`\n\n"
        "```markdown\n[代码块](docs/none-fence.md)\n```\n\n"
        "[外链](https://example.com/none)\n\n裸链接 https://example.com/none\n",
    )

    findings = check_docs.collect(tmp_path)

    assert not [f for f in findings if f.category == "broken-link"]


def test_duplicate_anchor_reports_medium_and_suffix_resolves(tmp_path: Path) -> None:
    _write(tmp_path, "README.md", "# 项目\n\n[第二个](docs/a.md#同一-1)\n")
    _write(tmp_path, "docs/a.md", "# A\n\n## 同一\n\n## 同一\n")

    findings = check_docs.collect(tmp_path)

    duplicates = [f for f in findings if f.category == "duplicate-anchor"]
    assert len(duplicates) == 1
    assert duplicates[0].severity == "medium"
    assert not [f for f in findings if f.category == "missing-anchor"]


def test_local_only_ignored_docs_are_info(monkeypatch, tmp_path: Path) -> None:
    _write(tmp_path, "README.md", "# 项目\n\n[本机](docs/local-plan.md)\n")
    monkeypatch.setattr(check_docs, "_tracked", lambda root: set())
    monkeypatch.setattr(check_docs, "_is_local_only", lambda root, candidate, tracked: True)

    findings = check_docs.collect(tmp_path)

    local = [f for f in findings if f.category == "local-only"]
    assert len(local) == 1
    assert local[0].severity == "info"
    assert not [f for f in findings if f.category == "broken-link"]


def test_cli_report_strict_and_missing_root_exit_codes(tmp_path: Path) -> None:
    _write(tmp_path, "README.md", "# 项目\n\n[缺失](docs/missing.md)\n")

    report = _run_cli(tmp_path, "docs")
    assert report.returncode == 0, report.stderr
    assert "high: broken-link" in report.stdout
    assert "report" in report.stdout

    strict = _run_cli(tmp_path, "docs", "--strict")
    assert strict.returncode == 1, strict.stderr
    assert "high: broken-link" in strict.stdout

    missing = _run_cli(tmp_path / "not-exists", "docs")
    assert missing.returncode == 2
    assert "error" in missing.stderr


def test_governance_run_does_not_import_product_app() -> None:
    # 与 --confcutdir 配合：根 conftest 若被加载，会导入 main/qsmith.storage.database。
    assert "main" not in sys.modules
    assert "qsmith.storage.database" not in sys.modules
