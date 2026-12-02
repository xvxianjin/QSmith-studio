from __future__ import annotations

from pathlib import Path

from scripts.governance import check_readmes


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_package_readme_is_medium(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/foo/__init__.py", '"""foo。"""\n')

    findings = check_readmes.collect(tmp_path)

    missing = [f for f in findings if f.category == "missing-readme"]
    assert len(missing) == 1
    assert missing[0].severity == "medium"
    assert missing[0].path == "qsmith/foo"


def test_readme_four_sections_pass(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/README.md", "# qsmith\n")
    _write(tmp_path, "qsmith/foo/__init__.py", '"""foo。"""\n')
    _write(
        tmp_path,
        "qsmith/foo/README.md",
        "# foo\n\n## 职责\n\n演示。\n\n## 入口\n\n无。\n\n## 依赖\n\n无。\n\n## 验证\n\n`pytest`。\n",
    )

    findings = check_readmes.collect(tmp_path)

    assert not [f for f in findings if f.path.startswith("qsmith/foo")]


def test_missing_section_is_medium(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/README.md", "# qsmith\n")
    _write(tmp_path, "qsmith/foo/__init__.py", '"""foo。"""\n')
    _write(tmp_path, "qsmith/foo/README.md", "# foo\n\n## 职责\n\n演示。\n\n## 依赖\n\n无。\n")

    findings = check_readmes.collect(tmp_path)

    sections = {f.message for f in findings if f.category == "missing-section"}
    assert any("入口" in message for message in sections)
    assert any("验证" in message for message in sections)
    assert all(f.severity == "medium" for f in findings if f.category == "missing-section")


def test_large_package_without_contract_is_medium(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/README.md", "# qsmith\n")
    _write(tmp_path, "qsmith/bar/__init__.py", '"""bar。"""\n')
    for name in ("a", "b", "c"):
        _write(tmp_path, f"qsmith/bar/{name}.py", '"""模块。"""\n')
    _write(
        tmp_path,
        "qsmith/bar/README.md",
        "# bar\n\n## 职责\n\n演示。\n\n## 入口\n\n无。\n\n## 依赖\n\n无。\n\n## 验证\n\n`pytest`。\n",
    )

    findings = check_readmes.collect(tmp_path)

    assert any(f.category == "missing-contract" and f.severity == "medium" for f in findings)


def test_flat_module_docstring_gap_is_info(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/README.md", "# qsmith\n")
    _write(tmp_path, "qsmith/no_doc.py", "X = 1\n")
    _write(tmp_path, "qsmith/with_doc.py", '"""有职责说明。"""\n\nX = 1\n')

    findings = check_readmes.collect(tmp_path)

    gaps = [f for f in findings if f.category == "module-docstring-missing"]
    assert [f.path for f in gaps] == ["qsmith/no_doc.py"]
    assert gaps[0].severity == "info"


def test_planned_gaps_are_info_and_do_not_create_dirs(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/README.md", "# qsmith\n")

    findings = check_readmes.collect(tmp_path)

    gaps = [f for f in findings if f.category == "planned-gap"]
    assert gaps, "应报告规划缺口"
    assert all(f.severity == "info" for f in gaps)
    assert not (tmp_path / "qsmith" / "app").exists()
    assert not (tmp_path / "qsmith" / "ingestion").exists()
