from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from scripts.governance import check_boundaries

ROOT = Path(__file__).resolve().parents[2]


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_cycle_between_modules_is_high(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(tmp_path, "qsmith/a.py", '"""a。"""\n\nimport qsmith.b\n')
    _write(tmp_path, "qsmith/b.py", '"""b。"""\n\nfrom qsmith import a\n')

    findings = check_boundaries.collect(tmp_path)

    cycles = [f for f in findings if f.category == "cycle"]
    assert {f.path for f in cycles} == {"qsmith/a.py", "qsmith/b.py"}
    assert all(f.severity == "high" for f in cycles)


def test_mathbank_importing_main_is_forbidden(tmp_path: Path) -> None:
    _write(tmp_path, "main.py", "app = object()\n")
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(tmp_path, "qsmith/x.py", '"""x。"""\n\nfrom main import app\n')

    findings = check_boundaries.collect(tmp_path)

    forbidden = [f for f in findings if f.category == "forbidden-import"]
    assert len(forbidden) == 1
    assert forbidden[0].path == "qsmith/x.py"
    assert forbidden[0].severity == "high"


def test_relative_imports_resolve_without_false_cycle(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(tmp_path, "qsmith/pkg/__init__.py", '"""pkg。"""\n')
    _write(tmp_path, "qsmith/pkg/a.py", '"""a。"""\n\nfrom . import b\n')
    _write(tmp_path, "qsmith/pkg/b.py", '"""b。"""\n\nVALUE = 1\n')

    findings = check_boundaries.collect(tmp_path)

    assert not [f for f in findings if f.category == "cycle"]


def test_dynamic_import_is_info_only(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(
        tmp_path,
        "qsmith/dyn.py",
        '"""dyn。"""\n\nimport importlib\n\n\ndef load(name):\n    return importlib.import_module(name)\n',
    )

    findings = check_boundaries.collect(tmp_path)

    dynamic = [f for f in findings if f.category == "dynamic-import"]
    assert len(dynamic) == 1
    assert dynamic[0].severity == "info"


def test_frontend_rules_do_not_ban_plain_js(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "static/js/plain.js",
        "// 说明文字里的 (?<=x) 不是代码\nfunction add(a, b) { return a + b; }\n",
    )
    _write(tmp_path, "static/js/bad.js", "const re = /(?<=x)y/;\n")
    _write(tmp_path, "static/js/esm.js", "export const value = 1;\n")
    _write(tmp_path, "static/index.html", '<script type="module" src="x.js"></script>\n')
    _write(tmp_path, "package.json", "{}\n")

    findings = check_boundaries.collect(tmp_path)

    categories = {f.category for f in findings if f.path.startswith("static/") or f.path == "package.json"}
    assert {"js-lookbehind", "js-esm", "html-module-script", "build-system"} <= categories
    assert not [f for f in findings if f.path == "static/js/plain.js"]


def test_new_flat_module_uses_git_head_not_a_count(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(tmp_path, "qsmith/old.py", '"""old。"""\n')
    _git(tmp_path, "init")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "base")

    _write(tmp_path, "qsmith/new_flat.py", '"""new。"""\n')

    new_flat, baseline_ok = check_boundaries._new_flat_modules(tmp_path)
    assert baseline_ok is True
    assert new_flat == ["qsmith/new_flat.py"]

    findings = check_boundaries.collect(tmp_path)
    assert any(f.category == "new-flat-module" and f.path == "qsmith/new_flat.py" for f in findings)


def test_cli_parse_error_exits_two(tmp_path: Path) -> None:
    _write(tmp_path, "qsmith/__init__.py", '"""包。"""\n')
    _write(tmp_path, "qsmith/broken.py", "def broken(:\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    result = subprocess.run(
        [sys.executable, "-m", "scripts.governance.check", "boundaries", "--root", str(tmp_path)],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        env=env,
    )

    assert result.returncode == 2
    assert "internal-error" in result.stdout
    assert "error" in result.stdout
