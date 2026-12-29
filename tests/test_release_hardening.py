import ast
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import build_release, release_overlay


PROJECT_ROOT = Path(__file__).resolve().parents[1]

INTERNAL_TOOL_MODULE_NAMES = (
    "classification_proposals",
    "knowledge_backfill",
    "knowledge_backfill_apply",
    "association_batch",
    "question_exchange",
    "difficulty_batch",
)
INTERNAL_TOOL_MODULE_PATHS = tuple(
    f"{package}/{name}.py"
    for package in ("qsmith", "scripts")
    for name in INTERNAL_TOOL_MODULE_NAMES
) + (
    "scripts/difficulty_classify.py",
    "scripts/backfill_question_references.py",
    "qsmith/zhixue_archive_conversion.py",
    "scripts/zhixue_archive_preview.py",
    "scripts/zhixue_formula_check.js",
)
NON_RUNTIME_RELEASE_SCRIPT_PATHS = (
    "scripts/migrate_word_math_private_chars.py",
    "scripts/build_release.py",
    "scripts/build_tailwind.py",
)
INTERNAL_TOOL_FORBIDDEN_MEMBERS = (
    *INTERNAL_TOOL_MODULE_PATHS,
    *NON_RUNTIME_RELEASE_SCRIPT_PATHS,
    "scripts/resources/classification_proposal.example.json",
    "scripts/resources/nested/protocol.json",
    "scripts/resources/",
    "QSmith/Knowledge_Backfill.py",
    "Scripts/Resources/protocol.json",
    "Scripts/Resources/",
    "Scripts/Migrate_Word_Math_Private_Chars.py",
    "Scripts/Build_Release.py",
    "QSmith/Difficulty_Batch.py",
    "Scripts/Difficulty_Batch.py",
    "Scripts/Difficulty_Classify.py",
    "qsmith/difficulty_batch.py/",
    "scripts/difficulty_batch.py/",
    "scripts/difficulty_classify.py/",
    "scripts/backfill_question_references.py/",
    "Scripts/Backfill_Question_References.py",
    "tests/test_backfill_question_references.py",
    "tests/test_question_references_exchange.py",
    "tests/test_zhixue_archive_preview.py",
    "tests/test_zhixue_archive_conversion.py",
    "tests/test_zhixue_render_contract.py",
    "QSmith/Zhixue_Archive_Conversion.py",
    "Scripts/Zhixue_Archive_Preview.py",
    "Scripts/Zhixue_Formula_Check.js",
    "scripts/zhixue_formula_check.js/",
)


def _zip_bytes(name="payload.txt", content=b"verified"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(name, content)
    return output.getvalue()


class _FakeResponse(io.BytesIO):
    def __init__(self, payload, url):
        super().__init__(payload)
        self._url = url

    def geturl(self):
        return self._url


def _minimal_x64_pe():
    """Build the small PE header needed by the pinned-DLL architecture check."""

    payload = bytearray(0x88)
    payload[:2] = b"MZ"
    pe_offset = 0x80
    payload[0x3C:0x40] = pe_offset.to_bytes(4, "little")
    payload[pe_offset : pe_offset + 4] = b"PE\0\0"
    payload[pe_offset + 4 : pe_offset + 6] = (0x8664).to_bytes(2, "little")
    return bytes(payload)


def test_runtime_downloads_have_fixed_sha256_and_default_tls():
    source = (PROJECT_ROOT / "scripts" / "build_release.py").read_text(
        encoding="utf-8"
    )
    assert "_create_unverified_context" not in source
    assert "_create_default_https_context" not in source
    assert "urlretrieve" not in source
    assert len(build_release.PYTHON_ZIP_SHA256) == 64
    assert len(build_release.NUGET_ZIP_SHA256) == 64
    assert len(build_release.MSVC_REDIST_VSIX_SHA256) == 64
    int(build_release.PYTHON_ZIP_SHA256, 16)
    int(build_release.NUGET_ZIP_SHA256, 16)
    int(build_release.MSVC_REDIST_VSIX_SHA256, 16)
    assert build_release.PYTHON_ZIP_URL.startswith("https://www.python.org/")
    assert build_release.NUGET_ZIP_URL.startswith("https://api.nuget.org/")
    assert build_release.MSVC_REDIST_VSIX_URL.startswith(
        "https://download.visualstudio.microsoft.com/"
    )
    assert build_release.MSVC_REDIST_PACKAGE_VERSION.startswith("14.51.")
    assert set(build_release.MSVC_RUNTIME_DLLS) == {
        "msvcp140.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    }
    assert all(
        "/x64/Microsoft.VC145.CRT/" in member
        and "debug_nonredist" not in member
        for member, _digest in build_release.MSVC_RUNTIME_DLLS.values()
    )


def test_release_builder_print_literals_are_ascii_for_windows_consoles():
    source_path = PROJECT_ROOT / "scripts" / "build_release.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(source_path))
    violations = []

    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "print"
        ):
            continue
        for argument in node.args:
            for child in ast.walk(argument):
                if (
                    isinstance(child, ast.Constant)
                    and isinstance(child.value, str)
                    and not child.value.isascii()
                ):
                    violations.append((node.lineno, child.value))

    assert violations == [], (
        "Release builder print literals must remain ASCII-safe for Windows "
        f"CP1252/CP936 consoles: {violations}"
    )


def test_download_verified_rechecks_cache_and_replaces_atomically(tmp_path, monkeypatch):
    cache_path = tmp_path / "runtime.zip"
    cache_path.write_bytes(b"corrupt-cache")
    payload = _zip_bytes()
    expected = hashlib.sha256(payload).hexdigest()
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, timeout))
        return _FakeResponse(payload, request.full_url)

    monkeypatch.setattr(build_release.urllib.request, "urlopen", fake_urlopen)
    result = build_release.download_verified(
        "https://downloads.example.test/runtime.zip",
        cache_path,
        expected,
        "test runtime",
    )
    assert Path(result).read_bytes() == payload
    assert calls == [("https://downloads.example.test/runtime.zip", 60)]
    assert not list(tmp_path.glob("*.download"))

    def unexpected_urlopen(*_args, **_kwargs):
        raise AssertionError("a verified cache must not be downloaded again")

    monkeypatch.setattr(build_release.urllib.request, "urlopen", unexpected_urlopen)
    build_release.download_verified(
        "https://downloads.example.test/runtime.zip",
        cache_path,
        expected,
        "test runtime",
    )


def test_download_verified_preserves_cache_when_replacement_fails(tmp_path, monkeypatch):
    cache_path = tmp_path / "runtime.zip"
    original = b"existing-invalid-cache"
    cache_path.write_bytes(original)
    expected = hashlib.sha256(_zip_bytes()).hexdigest()

    monkeypatch.setattr(
        build_release.urllib.request,
        "urlopen",
        lambda request, timeout: _FakeResponse(_zip_bytes(content=b"tampered"), request.full_url),
    )
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        build_release.download_verified(
            "https://downloads.example.test/runtime.zip",
            cache_path,
            expected,
            "test runtime",
        )
    assert cache_path.read_bytes() == original
    assert not list(tmp_path.glob("*.download"))


def test_msvc_runtime_vsix_extracts_only_pinned_production_x64_files(
    tmp_path, monkeypatch
):
    runtime_members = {}
    archive_path = tmp_path / "runtime.vsix"
    for filename in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        member = f"Contents/VC/Redist/MSVC/test/x64/Microsoft.VC145.CRT/{filename}"
        payload = _minimal_x64_pe()
        digest = hashlib.sha256(payload).hexdigest()
        runtime_members[filename] = (member, digest)
    with zipfile.ZipFile(archive_path, "w") as archive:
        for filename, (member, _digest) in runtime_members.items():
            archive.writestr(member, _minimal_x64_pe())
        archive.writestr(
            "Contents/VC/Redist/MSVC/test/debug_nonredist/msvcp140d.dll",
            _minimal_x64_pe(),
        )

    runtime_dir = tmp_path / "python"
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(runtime_dir))
    monkeypatch.setattr(build_release, "MSVC_RUNTIME_DLLS", runtime_members)
    monkeypatch.setattr(
        build_release,
        "download_verified",
        lambda *_args, **_kwargs: str(archive_path),
    )

    build_release.download_and_extract_msvc_runtime()

    assert {path.name for path in runtime_dir.glob("*.dll")} == set(runtime_members)
    assert not any("debug" in path.name.casefold() for path in runtime_dir.iterdir())
    assert (runtime_dir / build_release.MSVC_RUNTIME_NOTICE_NAME).is_file()


def test_msvc_runtime_vsix_rejects_missing_pinned_member(tmp_path, monkeypatch):
    member = "Contents/VC/Redist/MSVC/test/x64/Microsoft.VC145.CRT/msvcp140.dll"
    payload = _minimal_x64_pe()
    digest = hashlib.sha256(payload).hexdigest()
    archive_path = tmp_path / "missing-runtime.vsix"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("placeholder.txt", "missing runtime")

    monkeypatch.setattr(build_release, "PYTHON_DIR", str(tmp_path / "python"))
    monkeypatch.setattr(
        build_release, "MSVC_RUNTIME_DLLS", {"msvcp140.dll": (member, digest)}
    )
    monkeypatch.setattr(
        build_release,
        "download_verified",
        lambda *_args, **_kwargs: str(archive_path),
    )

    with pytest.raises(RuntimeError, match="missing production member"):
        build_release.download_and_extract_msvc_runtime()


@pytest.mark.parametrize("digest", ["", "abc", "g" * 64, "0" * 63])
def test_verify_sha256_fails_closed_without_valid_pin(tmp_path, digest):
    payload = tmp_path / "payload"
    payload.write_bytes(b"content")
    with pytest.raises(RuntimeError, match="no valid pinned SHA-256"):
        build_release.verify_sha256(payload, digest, "payload")


def test_cross_platform_requirements_are_locked_and_target_explicit():
    runtime_lines = (PROJECT_ROOT / "requirements.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    package_lines = [
        line.strip()
        for line in runtime_lines
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert package_lines
    pillow_markers = {
        'pillow==12.3.0; python_version < "3.11"',
        'pillow==13.0.0; python_version >= "3.11"',
    }
    assert pillow_markers.issubset(package_lines)
    assert all("==" in line and (";" not in line or line in pillow_markers) for line in package_lines)
    assert "colorama==0.4.6" in package_lines
    assert "greenlet==3.5.4" in package_lines

    dev_lines = (PROJECT_ROOT / "requirements-dev.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    dev_packages = [
        line.strip()
        for line in dev_lines
        if line.strip()
        and not line.lstrip().startswith(("#", "-r", "--requirement"))
    ]
    assert all("==" in line and ";" not in line for line in dev_packages)
    # Starlette 1.x has moved its TestClient to the Pydantic-maintained
    # HTTPX2 package; keep this explicit so a clean environment does not fall
    # back to the deprecated legacy httpx client.
    assert "httpx2==2.7.0" in dev_packages
    assert {
        "httpcore2==2.7.0",
        "truststore==0.10.4",
        "iniconfig==2.3.0",
        "packaging==26.3",
        "pluggy==1.6.0",
        "pygments==2.20.0",
        "tomli==2.4.1",
    }.issubset(dev_packages)

    windows_requirements = (PROJECT_ROOT / "requirements-windows.txt").read_text(
        encoding="utf-8"
    )
    windows_lines = {
        line.strip() for line in windows_requirements.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert all("==" in line and ";" not in line for line in windows_lines)
    assert windows_lines == (set(package_lines) - pillow_markers) | {"pillow==12.3.0"}
    build_release.validate_target_requirements()


def test_windows_runtime_layout_requires_platform_transitive_dependencies(tmp_path):
    required_paths = (
        "python/python.exe",
        "python/python310._pth",
        "python/python310.zip",
        "python/_sqlite3.pyd",
        "python/sqlite3.dll",
        "python/site-packages/fastapi",
        "python/site-packages/uvicorn",
        "python/site-packages/sqlalchemy",
    )
    for relative_path in required_paths:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix:
            path.touch()
        else:
            path.mkdir()
    (tmp_path / "python" / "python310._pth").write_text(
        "python310.zip\n.\n..\nsite-packages\nimport site\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError) as exc_info:
        build_release.validate_windows_runtime(tmp_path)

    message = str(exc_info.value)
    assert "greenlet" in message
    assert "colorama" in message
    assert "pymupdf" in message
    assert "msvcp140.dll" in message


def test_embedded_python_path_includes_application_root(tmp_path, monkeypatch):
    runtime = tmp_path / "python"
    runtime.mkdir()
    path_file = runtime / "python310._pth"
    path_file.write_text(
        "python310.zip\n.\n\n#import site\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(runtime))

    build_release.configure_python_path()

    assert path_file.read_text(encoding="utf-8").splitlines() == [
        "python310.zip",
        ".",
        "..",
        "site-packages",
        "",
        "import site",
    ]


@pytest.mark.parametrize("include_app_root", [False, True])
def test_windows_runtime_application_root_and_cache_safety(tmp_path, monkeypatch, include_app_root):
    required_paths = (
        "python/python.exe",
        "python/python310.zip",
        "python/_sqlite3.pyd",
        "python/sqlite3.dll",
        "python/site-packages/fastapi",
        "python/site-packages/uvicorn",
        "python/site-packages/sqlalchemy",
        "python/site-packages/greenlet",
        "python/site-packages/colorama",
        "python/site-packages/pymupdf",
        "python/site-packages/pdf_inspector",
        f"python/{build_release.MSVC_RUNTIME_NOTICE_NAME}",
        *(f"python/{name}" for name in build_release.MSVC_RUNTIME_DLLS),
    )
    for relative_path in required_paths:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix:
            path.touch()
        else:
            path.mkdir()
    (tmp_path / "python" / "python310._pth").write_text(
        "python310.zip\n.\n" + ("..\n" if include_app_root else "") + "site-packages\nimport site\n",
        encoding="utf-8",
    )

    if not include_app_root:
        with pytest.raises(RuntimeError, match="cannot import the application root"):
            build_release.validate_windows_runtime(tmp_path)
        return

    from types import SimpleNamespace

    calls = []
    real_check_call = subprocess.check_call
    (tmp_path / "cache_probe.py").write_text("value = 1\n", encoding="utf-8")

    def run_cache_probe(command, *, cwd):
        calls.append(command)
        # Execute the smoke command's interpreter flags with a portable import.
        real_check_call([sys.executable, *command[1:-1], "import cache_probe"], cwd=cwd)

    with monkeypatch.context() as patch:
        patch.setattr(build_release, "os", SimpleNamespace(name="nt"))
        patch.setattr(build_release.subprocess, "check_call", run_cache_probe)
        build_release.validate_windows_runtime(tmp_path)
    assert len(calls) == 1
    assert not list(tmp_path.rglob("*.pyc"))
    assert not list(tmp_path.rglob("__pycache__"))


def test_windows_launcher_builder_forces_crlf_on_every_host(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    build_root = tmp_path / "build"
    source_root.mkdir()
    source_launcher = source_root / build_release.WINDOWS_LAUNCHER_NAME
    source_launcher.write_bytes(b"@echo off\nset value=1\nexit /b 0\n")
    monkeypatch.setattr(build_release, "BASE_DIR", str(source_root))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(build_root))

    build_release.create_launcher()

    built_launcher = build_root / build_release.WINDOWS_LAUNCHER_NAME
    payload = built_launcher.read_bytes()
    assert payload == b"@echo off\r\nset value=1\r\nexit /b 0\r\n"
    build_release.validate_windows_launcher(built_launcher)


def test_windows_launcher_builder_rejects_non_ascii_source(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    source_root.mkdir()
    (source_root / build_release.WINDOWS_LAUNCHER_NAME).write_bytes(
        "@echo off\necho 启动\n".encode("utf-8")
    )
    monkeypatch.setattr(build_release, "BASE_DIR", str(source_root))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(tmp_path / "build"))

    with pytest.raises(RuntimeError, match="ASCII bytes only"):
        build_release.create_launcher()


@pytest.mark.parametrize(
    "payload",
    [
        b"@echo off\nexit /b 0\n",
        b"@echo off\r\nexit /b 0\n",
        b"\xef\xbb\xbf@echo off\r\nexit /b 0\r\n",
        "@echo off\r\necho 启动\r\n".encode("utf-8"),
    ],
)
def test_windows_launcher_guard_rejects_lf_mixed_bom_and_non_ascii(
    tmp_path, payload
):
    launcher = tmp_path / build_release.WINDOWS_LAUNCHER_NAME
    launcher.write_bytes(payload)
    with pytest.raises(RuntimeError):
        build_release.validate_windows_launcher(launcher)


def test_windows_launcher_source_is_crlf_and_gitattributes_preserves_it():
    attributes = (PROJECT_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attributes.splitlines()
    build_release.validate_windows_launcher(
        PROJECT_ROOT / build_release.WINDOWS_LAUNCHER_NAME
    )


def test_windows_launcher_is_ascii_thin_wrapper():
    payload = (PROJECT_ROOT / build_release.WINDOWS_LAUNCHER_NAME).read_bytes()

    assert not payload.startswith(b"\xef\xbb\xbf")
    assert payload.isascii()
    assert payload.endswith(b"\r\n")
    assert b"\r" not in payload.replace(b"\r\n", b"")
    assert b"\n" not in payload.replace(b"\r\n", b"")
    assert b"-B -m scripts.windows_launcher" in payload


def test_windows_launcher_helper_exists_and_imports():
    helper = PROJECT_ROOT / "scripts" / "windows_launcher.py"
    assert helper.is_file()

    result = subprocess.run(
        [sys.executable, "-B", "-c", "import scripts.windows_launcher"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_paper_latex_export_direct_import_is_safe_with_legacy_windows_stdio():
    # Release-guard CI deliberately installs only pytest, so stub the imported
    # application dependencies and isolate this check to module-level output.
    code = """
import sys
import types
from pathlib import Path

import qsmith

sys.stdout.reconfigure(encoding="cp936", errors="strict")
sys.stderr.reconfigure(encoding="cp936", errors="strict")

dummy = type("Dummy", (), {})
orm = types.ModuleType("sqlalchemy.orm")
orm.Session = dummy
sqlalchemy = types.ModuleType("sqlalchemy")
sqlalchemy.orm = orm
sys.modules["sqlalchemy"] = sqlalchemy
sys.modules["sqlalchemy.orm"] = orm

database = types.ModuleType("qsmith.storage.database")
for name in ("Question", "Paper", "PaperQuestion", "QuestionCurriculum"):
    setattr(database, name, dummy)
sys.modules["qsmith.storage.database"] = database

paths = types.ModuleType("qsmith.paths")
paths.TEMPLATES_DIR = Path(".")
paths.PROJECT_ROOT = Path(".")
paths.EXPORT_PREFLIGHTS_DIR = Path(".system_generated/export_preflights")
paths.LOCAL_CONTENT_SOURCES_PATH = Path(".system_generated/content_sources.local.json")
sys.modules["qsmith.paths"] = paths

diagnostics = types.ModuleType("qsmith.rendering.latex_diagnostics")
diagnostics.build_local_latex_diagnostic = lambda *_args, **_kwargs: {}
diagnostics.extract_missing_glyphs = lambda *_args, **_kwargs: []
sys.modules["qsmith.rendering.latex_diagnostics"] = diagnostics

security = types.ModuleType("qsmith.storage.asset_security")
security.AssetSecurityError = RuntimeError
security.SAFE_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
security.resolve_upload_asset = lambda *_args, **_kwargs: None
sys.modules["qsmith.storage.asset_security"] = security

import qsmith.rendering.paper_latex_export
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("cp936", errors="replace")
    assert result.stdout == b""


def _write_desktop_host(root):
    (root / build_release.WINDOWS_DESKTOP_EXECUTABLE).write_bytes(
        b"MZ synthetic desktop host"
    )
    runtime = root / build_release.WINDOWS_DESKTOP_RUNTIME_DIR
    runtime.mkdir(parents=True, exist_ok=True)
    names = set(build_release.WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES)
    names.update(
        {
            "WEBVIEW2-LICENSE.txt",
            "WEBVIEW2-NOTICE.txt",
        }
        & set(build_release.WINDOWS_DESKTOP_RUNTIME_FILES)
    )
    for name in sorted(names):
        (runtime / name).write_bytes(f"runtime:{name}\n".encode("utf-8"))


def _make_minimal_windows_tree(
    root, *, include_launcher_helper=True, include_desktop_host=True
):
    for relative_path in (
        *build_release.COURSE_RUNTIME_FILES,
        "main.py",
        "requirements.txt",
        "QSmith Studio 覆盖升级说明.txt",
        "qsmith/__init__.py",
        *build_release.RUNTIME_REQUIRED_SCRIPTS,
        "static/index.html",
        "static/uploads/.gitkeep",
        "python/python.exe",
        "python/python310.zip",
        "python/_sqlite3.pyd",
        *(f"python/{name}" for name in build_release.MSVC_RUNTIME_DLLS),
        f"python/{build_release.MSVC_RUNTIME_NOTICE_NAME}",
        *build_release.RUNTIME_POLICY_FILES,
    ):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    (root / build_release.WINDOWS_LAUNCHER_NAME).write_bytes(
        b"@echo off\r\nexit /b 0\r\n"
    )
    if include_launcher_helper:
        (root / build_release.WINDOWS_LAUNCHER_HELPER).write_bytes(b"pass\n")
    if include_desktop_host:
        _write_desktop_host(root)


def test_finished_windows_archive_revalidates_crlf_launcher(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_windows_tree(staging)

    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "QSmith-Studio-Windows-x64"),
        "windows-x64",
        build_release.WINDOWS_LAUNCHER_NAME,
    )

    with zipfile.ZipFile(archive_path, "r") as archive:
        payload = archive.read(build_release.WINDOWS_LAUNCHER_NAME)
        manifest = json.loads(archive.read("RELEASE-MANIFEST.json"))
    assert payload == b"@echo off\r\nexit /b 0\r\n"
    assert build_release.WINDOWS_LAUNCHER_HELPER in {
        entry["path"] for entry in manifest["files"]
    }
    assert build_release.WINDOWS_LAUNCHER_HELPER in archive.namelist()


def test_windows_release_tree_requires_app_local_msvc_runtime(tmp_path):
    _make_minimal_windows_tree(tmp_path)
    (tmp_path / "python" / "msvcp140.dll").unlink()

    with pytest.raises(RuntimeError, match="msvcp140.dll"):
        build_release.assert_release_tree_clean(tmp_path, "windows-x64")


def test_windows_release_tree_requires_launcher_helper(tmp_path):
    _make_minimal_windows_tree(tmp_path, include_launcher_helper=False)

    with pytest.raises(RuntimeError, match="scripts/windows_launcher.py"):
        build_release.assert_release_tree_clean(tmp_path, "windows-x64")


def _make_minimal_macos_tree(root):
    for relative_path in (
        *build_release.COURSE_RUNTIME_FILES,
        "main.py",
        "requirements.txt",
        "QSmith Studio 覆盖升级说明.txt",
        "qsmith/__init__.py",
        *build_release.RUNTIME_REQUIRED_SCRIPTS,
        "static/index.html",
        "static/uploads/.gitkeep",
        "启动QSmith Studio.command",
        *build_release.RUNTIME_POLICY_FILES,
    ):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("safe\n", encoding="utf-8")
    (root / "启动QSmith Studio.command").chmod(0o755)


def test_release_allowlist_uses_only_the_canonical_prompts_module():
    assert "qsmith/ai/prompts.py" in build_release.COURSE_RUNTIME_FILES
    assert "qsmith/prompts.py" not in build_release.COURSE_RUNTIME_FILES


@pytest.mark.parametrize("relative_path", sorted(build_release.COURSE_RUNTIME_FILES))
def test_release_tree_requires_course_runtime_and_directory_resources(tmp_path, relative_path):
    _make_minimal_macos_tree(tmp_path)
    (tmp_path / relative_path).unlink()
    with pytest.raises(RuntimeError, match=re.escape(relative_path)):
        build_release.assert_release_tree_clean(tmp_path, "macos")


def test_release_copy_excludes_internal_tools_and_preserves_runtime_imports(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    staged = tmp_path / "staged"
    for relative_path in (
        *build_release.ROOT_FILE_ALLOWLIST,
        "启动QSmith Studio.command",
        "scripts/__init__.py",
        "scripts/backup.py",
        "scripts/restore.py",
        "scripts/search_questions.py",
        "qsmith/README.md",
        "qsmith/contract.md",
        "qsmith/backup.py",
        "qsmith/db_migrations.py",
        "qsmith/database.py",
        "qsmith/storage/__init__.py",
        "qsmith/storage/backup.py",
        "qsmith/storage/db_migrations.py",
        "qsmith/storage/database.py",
        "qsmith/exchange/question_file_export.py",
        "qsmith/ingestion/image/ocr_illustrations.py",
        "qsmith/ingestion/image/ocr_figure_review.py",
        "qsmith/ingestion/image/ocr_raster_layout.py",
        *INTERNAL_TOOL_MODULE_PATHS,
        *NON_RUNTIME_RELEASE_SCRIPT_PATHS,
        "scripts/resources/classification_proposal.schema.json",
        "scripts/resources/classification_proposal.example.json",
        "scripts/resources/nested/protocol.json",
        "QSmith/Knowledge_Backfill.py",
        "Scripts/Resources/protocol.json",
        # These names belong to other package paths and must survive.
        "qsmith/resources/classification_proposal.example.json",
        "qsmith/vendor/knowledge_backfill.py",
        "qsmith/vendor/difficulty_batch.py",
        "qsmith/vendor/zhixue_archive_conversion.py",
        "scripts/vendor/question_exchange.py",
        "scripts/vendor/zhixue_formula_check.js",
        "templates/template.tex",
        ".env",
        ".env.local",
        "local.sqlite-wal",
        "server.log",
        "retry.failed_attempt",
        "paper.pdf",
        "export.zip",
        "archive.tar",
        "archive.tar.gz",
        "archive.tgz",
        "archive.7z",
        "canary.txt",
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            b"RELEASE_CANARY_SECRET\n"
            if relative_path in {
                ".env",
                ".env.local",
                "local.sqlite-wal",
                "server.log",
                "retry.failed_attempt",
                "paper.pdf",
                "export.zip",
                "archive.tar",
                "archive.tar.gz",
                "archive.tgz",
                "archive.7z",
                "canary.txt",
                "qsmith/README.md",
                "qsmith/contract.md",
            }
            else b"pass\n"
        )
    for relative_path in (
        "scripts/apply_update.py",
        "scripts/local_lifecycle.py",
        "scripts/desktop_service.py",
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        real_path = PROJECT_ROOT / relative_path
        if real_path.is_file():
            shutil.copy2(real_path, path)
        else:
            path.write_bytes(b"pass\n")
    for script_name in build_release.SCRIPTS_RELEASE_ALLOWLIST:
        path = source / "scripts" / script_name
        if path.exists():
            continue
        real_path = PROJECT_ROOT / "scripts" / script_name
        path.parent.mkdir(parents=True, exist_ok=True)
        if real_path.is_file():
            shutil.copy2(real_path, path)
        else:
            path.write_bytes(b"pass\n")
    uploads_source = source / "static" / "uploads" / "user.png"
    uploads_source.parent.mkdir(parents=True, exist_ok=True)
    uploads_source.write_bytes(b"RELEASE_CANARY_SECRET")
    test_uploads_source = source / "static" / "test_uploads" / "capture.png"
    test_uploads_source.parent.mkdir(parents=True, exist_ok=True)
    test_uploads_source.write_bytes(b"RELEASE_CANARY_SECRET")
    for relative_name in build_release.STATIC_ALLOWLIST:
        path = source / "static" / relative_name
        if relative_name in {"css", "js", "lib"}:
            path.mkdir(parents=True, exist_ok=True)
            (path / "runtime.txt").write_bytes(b"runtime asset\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime asset\n")

    safe_modules = (
        "qsmith.paths",
        "qsmith.runtime.env_settings",
        "qsmith.runtime.release_policy",
        # A release branch may precede the optional product module. Test it
        # only when this branch contains it; never borrow uncommitted sources.
        *(("qsmith.curriculum.sub_knowledge",) if (PROJECT_ROOT / "qsmith/curriculum/sub_knowledge.py").is_file() else ()),
        "qsmith.storage.question_assets",
        "qsmith.curriculum.curriculums",
        "qsmith.storage.storage_access",
        "scripts.local_launcher",
        "scripts.windows_launcher",
        "scripts.release_overlay",
    )
    # Real, standard-library-only runtime sources make the import smoke useful
    # even in the release-guard CI job, which installs only pytest.
    for relative_path in (
        "qsmith/__init__.py",
        "qsmith/storage/__init__.py",
        "qsmith/curriculum/__init__.py",
        *(name.replace(".", "/") + ".py" for name in safe_modules),
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_ROOT / relative_path, path)
    runtime_source = PROJECT_ROOT / "qsmith" / "runtime"
    for runtime_module in sorted(runtime_source.glob("*.py")):
        path = source / "qsmith" / "runtime" / runtime_module.name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(runtime_module, path)
    curriculum = {"必修一": {"1. 集合": ["1.1 集合的概念"]}}
    for version in ("A", "B", "S", "H"):
        path = source / "qsmith/resources/curriculums" / f"{version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(curriculum, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    build_release.copy_app_files(staged, "启动QSmith Studio.command")

    for relative_path in (*INTERNAL_TOOL_MODULE_PATHS, *NON_RUNTIME_RELEASE_SCRIPT_PATHS):
        assert not (staged / relative_path).exists(), relative_path
    assert not (staged / "scripts/resources").exists()
    assert not (staged / "scripts" / "vendor").exists()
    assert not (staged / "qsmith" / "README.md").exists()
    assert not (staged / "qsmith" / "contract.md").exists()
    # Case-insensitive source files may alias these paths on macOS/Windows.
    assert not (staged / "QSmith/Knowledge_Backfill.py").exists()
    assert not (staged / "Scripts/Resources").exists()
    for relative_path in (
        "main.py",
        "scripts/backup.py",
        "scripts/restore.py",
        "scripts/search_questions.py",
        "scripts/apply_update.py",
        "scripts/local_lifecycle.py",
        "scripts/desktop_service.py",
        "qsmith/backup.py",
        "qsmith/db_migrations.py",
        "qsmith/database.py",
        "qsmith/storage/__init__.py",
        "qsmith/storage/backup.py",
        "qsmith/storage/db_migrations.py",
        "qsmith/storage/database.py",
        "qsmith/exchange/question_file_export.py",
        "qsmith/ingestion/image/ocr_illustrations.py",
        "qsmith/ingestion/image/ocr_figure_review.py",
        "qsmith/ingestion/image/ocr_raster_layout.py",
        "qsmith/resources/classification_proposal.example.json",
        "qsmith/vendor/knowledge_backfill.py",
        "qsmith/vendor/difficulty_batch.py",
        "qsmith/vendor/zhixue_archive_conversion.py",
        "templates/template.tex",
        *("qsmith/resources/curriculums/" + version + ".json" for version in ("A", "B", "S", "H")),
        *(name.replace(".", "/") + ".py" for name in safe_modules),
    ):
        assert (staged / relative_path).read_bytes() == (source / relative_path).read_bytes()
    for relative_path in (
        ".env",
        ".env.local",
        "local.sqlite-wal",
        "server.log",
        "retry.failed_attempt",
        "paper.pdf",
        "export.zip",
        "archive.tar",
        "archive.tar.gz",
        "archive.tgz",
        "archive.7z",
        "canary.txt",
        "static/test_uploads/capture.png",
    ):
        assert not (staged / relative_path).exists(), relative_path
    assert (staged / "static" / "uploads" / ".gitkeep").read_bytes() == b""
    assert not any(
        b"RELEASE_CANARY_SECRET" in path.read_bytes()
        for path in staged.rglob("*")
        if path.is_file()
    )
    assert build_release._release_path_violation(
        "python/site-packages/vendor/knowledge_backfill.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/scripts/resources/protocol.json"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/difficulty_batch.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/difficulty_classify.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/backfill_question_references.py"
    ) is None

    smoke_code = """
import importlib
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
for name in sys.argv[2:]:
    module = importlib.import_module(name)
    assert Path(module.__file__).resolve().is_relative_to(root), name
from qsmith.curriculum.curriculums import load_curriculum
assert load_curriculum("A")["必修一"]["1. 集合"] == ["1.1 集合的概念"]
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", smoke_code, str(staged), *safe_modules],
        cwd=staged,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not list(staged.rglob("__pycache__"))


def test_git_ignores_only_local_batch_tools_and_their_dedicated_tests(tmp_path):
    shutil.copy2(PROJECT_ROOT / ".gitignore", tmp_path / ".gitignore")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    ignored_paths = [
        *INTERNAL_TOOL_MODULE_PATHS,
        "scripts/migrate_word_math_private_chars.py",
        "tests/test_migrate_word_math_private_chars.py",
        "tests/test_backfill_question_references.py",
        "tests/test_question_references_exchange.py",
        "scripts/resources/classification_proposal.schema.json",
        "scripts/resources/classification_proposal.example.json",
        *("tests/test_" + name + ".py" for name in (
            "association_batch", "classification_proposals", "knowledge_backfill",
            "knowledge_backfill_apply", "question_exchange", "difficulty_batch",
        )),
    ]
    runtime_paths = [
        "qsmith/sub_knowledge.py", "qsmith/curriculum/sub_knowledge.py",
        "qsmith/ingestion/image/ocr_illustrations.py",
        "qsmith/ingestion/image/ocr_figure_review.py", "qsmith/ingestion/image/ocr_raster_layout.py",
        "qsmith/resources/curriculums/A.json", "scripts/build_release.py",
        "scripts/local_launcher.py", "scripts/backup.py", "scripts/restore.py",
        "tests/test_release_hardening.py", "tests/test_sub_knowledge.py",
        "tests/test_single_ocr_illustrations.py",
        "qsmith/vendor/difficulty_batch.py", "scripts/vendor/difficulty_classify.py",
        "scripts/vendor/backfill_question_references.py", "qsmith/question_references.py",
        "qsmith/questions/question_references.py",
        "tests/test_question_references.py", "tests/test_question_references_api.py",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-z", "--stdin"],
        input=("\0".join(ignored_paths + runtime_paths) + "\0").encode("utf-8"),
        cwd=tmp_path, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert set(result.stdout.decode("utf-8").rstrip("\0").split("\0")) == set(ignored_paths)


@pytest.mark.parametrize("forbidden_path", INTERNAL_TOOL_FORBIDDEN_MEMBERS)
def test_release_tree_rejects_internal_tool_files_and_directories(
    tmp_path, forbidden_path
):
    _make_minimal_macos_tree(tmp_path)
    path = tmp_path / forbidden_path
    if forbidden_path.endswith("/"):
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"must not ship\n")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")


@pytest.mark.parametrize(
    "forbidden_path",
    [
        "static/.DS_Store",
        "static/test_uploads/capture.png",
        "docs/pdf-layout-upgrade.md",
        "tests/test_release.py",
        "tests/artifacts/capture.png",
        ".pytest_cache/v/cache/nodeids",
        "qsmith/__pycache__/module.pyc",
        ".env",
        "qsmith.db",
        "data_backup/custom_metadata.json",
        ".system_generated/local_token",
        "static/uploads/user.png",
        "venv/bin/python",
    ],
)
def test_release_tree_rejects_hidden_test_and_data_artifacts(tmp_path, forbidden_path):
    _make_minimal_macos_tree(tmp_path)
    path = tmp_path / forbidden_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"must not ship")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")


def test_release_manifest_records_every_staged_file_hash(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    build_release.assert_release_tree_clean(tmp_path, "macos")
    manifest_path = build_release.write_release_manifest(tmp_path, "macos")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = {entry["path"]: entry for entry in manifest["files"]}
    assert manifest["app_version"] == build_release.__version__
    assert manifest["platform"] == "macos"
    assert manifest["overlay"] == {
        "managed_roots": build_release._overlay_managed_roots("macos"),
        "protected_paths": list(build_release.OVERLAY_PROTECTED_PATHS),
        "schema_version": 1,
    }
    assert "RELEASE-MANIFEST.json" not in entries
    assert entries["main.py"]["sha256"] == build_release.sha256_file(
        tmp_path / "main.py"
    )
    assert entries["main.py"]["size"] == (tmp_path / "main.py").stat().st_size
    assert release_overlay.apply_release_overlay(tmp_path, "macos")["status"] == "updated"


def test_reviewed_certifi_tests_are_pruned_before_strict_release_check(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    certifi_tests = tmp_path / "python" / "site-packages" / "certifi" / "tests"
    certifi_tests.mkdir(parents=True)
    (certifi_tests / "test_certify.py").write_text("assert True\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")

    build_release._prune_dependency_test_artifacts(
        tmp_path / "python" / "site-packages"
    )
    build_release.assert_release_tree_clean(tmp_path, "macos")
    assert not certifi_tests.exists()


def test_reviewed_dependency_non_runtime_payloads_are_pruned(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    site_packages = tmp_path / "python" / "site-packages"
    payloads = (
        site_packages / "colorama" / "tests",
        site_packages / "fastapi" / ".agents",
        site_packages / "greenlet" / "tests",
    )
    for payload in payloads:
        payload.mkdir(parents=True)
        (payload / "fixture.txt").write_text("non-runtime\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")

    build_release._prune_dependency_test_artifacts(site_packages)
    build_release.assert_release_tree_clean(tmp_path, "macos")
    assert all(not payload.exists() for payload in payloads)


def test_docx_relationship_metadata_is_allowed(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    relationship_file = (
        tmp_path
        / "python"
        / "site-packages"
        / "docx"
        / "templates"
        / "default-docx-template"
        / "_rels"
        / ".rels"
    )
    relationship_file.parent.mkdir(parents=True)
    relationship_file.write_text("relationships\n", encoding="utf-8")
    build_release.assert_release_tree_clean(tmp_path, "macos")


def test_finished_archive_crc_manifest_and_sidecar(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "QSmith-Studio-macOS"),
        "macos",
        "启动QSmith Studio.command",
    )
    checksum_path = Path(archive_path + ".sha256")
    assert checksum_path.is_file()
    assert checksum_path.read_text(encoding="utf-8").split()[0] == build_release.sha256_file(
        archive_path
    )
    with zipfile.ZipFile(archive_path, "r") as archive:
        names = {info.filename.rstrip("/") for info in archive.infolist()}
        launcher = archive.getinfo("启动QSmith Studio.command")
    assert {"main.py", "QSmith Studio 覆盖升级说明.txt", "RELEASE-MANIFEST.json"}.issubset(names)
    assert not any(name.startswith("QSmith-") for name in names)
    if launcher.create_system == 3:
        assert launcher.external_attr >> 16 & 0o111


@pytest.mark.parametrize(
    "forbidden_path",
    [
        "docs/community-qa.md",
        "tests/fixtures/school_math_symbols.json",
        "tests/artifacts/capture.png",
        ".pytest_cache/v/cache/nodeids",
    ],
)
def test_finished_archive_rejects_documentation_and_test_artifacts(
    tmp_path, forbidden_path
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "QSmith-Studio-macOS"),
        "macos",
        "启动QSmith Studio.command",
    )
    with zipfile.ZipFile(archive_path, "a") as archive:
        archive.writestr(forbidden_path, b"must not ship")

    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.verify_zip_archive(
            archive_path,
            {"RELEASE-MANIFEST.json", "main.py", "启动QSmith Studio.command"},
        )


@pytest.mark.parametrize("forbidden_path", INTERNAL_TOOL_FORBIDDEN_MEMBERS)
def test_finished_archive_rejects_internal_tool_files_and_directories(
    tmp_path, forbidden_path
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "QSmith-Studio-macOS"),
        "macos",
        "启动QSmith Studio.command",
    )
    with zipfile.ZipFile(archive_path, "a") as archive:
        archive.writestr(forbidden_path, b"" if forbidden_path.endswith("/") else b"must not ship\n")
    # A CRC-valid, otherwise well-formed archive must fail the explicit package
    # boundary before the manifest's extra-member check can catch it.
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.verify_zip_archive(
            archive_path,
            {"RELEASE-MANIFEST.json", "main.py", "启动QSmith Studio.command"},
        )


def test_failed_final_verification_removes_archive_and_checksum(
    tmp_path, monkeypatch
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_stem = tmp_path / "QSmith-Studio-macOS"
    checksum = tmp_path / "QSmith-Studio-macOS.zip.sha256"
    checksum.write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(
        build_release,
        "verify_zip_archive",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected")),
    )

    with pytest.raises(RuntimeError, match="injected"):
        build_release._build_archive(
            staging,
            str(archive_stem),
            "macos",
            "启动QSmith Studio.command",
        )

    assert not archive_stem.with_suffix(".zip").exists()
    assert not checksum.exists()


def test_failed_release_preflight_also_removes_stale_outputs(tmp_path):
    staging = tmp_path / "invalid-staging"
    staging.mkdir()
    archive_stem = tmp_path / "QSmith-Studio-macOS"
    archive = archive_stem.with_suffix(".zip")
    checksum = tmp_path / "QSmith-Studio-macOS.zip.sha256"
    archive.write_bytes(b"stale")
    checksum.write_text("stale\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="missing required files"):
        build_release._build_archive(
            staging,
            str(archive_stem),
            "macos",
            "启动QSmith Studio.command",
        )

    assert not archive.exists()
    assert not checksum.exists()


def test_main_failure_removes_stale_and_partial_cross_platform_outputs(
    tmp_path, monkeypatch
):
    dist = tmp_path / "dist"
    dist.mkdir()
    unrelated = dist / "teacher-notes.txt"
    unrelated.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(build_release, "DIST_DIR", str(dist))

    def write_windows_output():
        (dist / "QSmith-Studio-Windows-x64.zip").write_bytes(b"partial")
        (dist / "QSmith-Studio-Windows-x64.zip.sha256").write_text(
            "partial\n", encoding="utf-8"
        )

    for function_name in (
        "validate_target_requirements",
        "clean_directories",
        "download_python",
        "download_and_extract_sqlite",
        "download_and_extract_msvc_runtime",
        "configure_python_path",
        "download_and_extract_wheels",
        "copy_app_files",
        "create_launcher",
    ):
        monkeypatch.setattr(build_release, function_name, lambda *_args: None)
    monkeypatch.setattr(build_release, "validate_release_source", lambda: None)
    monkeypatch.setattr(build_release, "zip_release", write_windows_output)
    monkeypatch.setattr(
        build_release,
        "zip_macos_release",
        lambda: (_ for _ in ()).throw(RuntimeError("macOS injected failure")),
    )

    with pytest.raises(RuntimeError, match="macOS injected failure"):
        build_release.main()

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not any((dist / name).exists() for name in build_release.RELEASE_OUTPUT_NAMES)

    for name in build_release.RELEASE_OUTPUT_NAMES:
        (dist / name).write_text("stale", encoding="utf-8")
    monkeypatch.setattr(
        build_release,
        "validate_release_source",
        lambda: (_ for _ in ()).throw(RuntimeError("preflight injected failure")),
    )
    with pytest.raises(RuntimeError, match="preflight injected failure"):
        build_release.main()
    assert not any((dist / name).exists() for name in build_release.RELEASE_OUTPUT_NAMES)
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_clean_directories_preserves_unrelated_dist_artifacts(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    unrelated = dist / "teacher-notes.txt"
    unrelated.parent.mkdir()
    unrelated.write_text("keep", encoding="utf-8")
    build_dir = dist / "qsmith-windows"
    wheels_dir = dist / "wheels"
    macos_dir = dist / "qsmith-macos"
    for directory in (build_dir, wheels_dir, macos_dir):
        directory.mkdir()
        (directory / "old").write_text("remove", encoding="utf-8")
    (dist / "QSmith-Studio-macOS.zip").write_bytes(b"old")

    monkeypatch.setattr(build_release, "DIST_DIR", str(dist))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(build_dir))
    monkeypatch.setattr(build_release, "WHEELS_DIR", str(wheels_dir))
    monkeypatch.setattr(build_release, "MACOS_BUILD_DIR", str(macos_dir))
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(build_dir / "python"))
    monkeypatch.setattr(
        build_release,
        "SITE_PACKAGES",
        str(build_dir / "python" / "site-packages"),
    )

    build_release.clean_directories()

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not (dist / "QSmith-Studio-macOS.zip").exists()
    assert (build_dir / "python" / "site-packages").is_dir()


def test_finished_archive_rejects_crc_valid_member_tampering(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = Path(
        build_release._build_archive(
            staging,
            str(tmp_path / "QSmith-Studio-macOS"),
            "macos",
            "启动QSmith Studio.command",
        )
    )
    rewritten = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path, "r") as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            payload = source.read(info.filename)
            if info.filename == "main.py":
                assert payload
                payload = b"x" * len(payload)
            target.writestr(info, payload)

    # Rewriting updates the CRC, so only the embedded SHA-256 manifest can
    # detect this kind of valid-ZIP tampering.
    build_release.validate_zip(rewritten, "tampered release")
    with pytest.raises(RuntimeError, match="SHA-256 does not match manifest"):
        build_release.verify_zip_archive(
            rewritten,
            {"RELEASE-MANIFEST.json", "main.py", "启动QSmith Studio.command"},
        )


def test_finished_macos_archive_rejects_non_executable_launcher(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = Path(
        build_release._build_archive(
            staging,
            str(tmp_path / "QSmith-Studio-macOS"),
            "macos",
            "启动QSmith Studio.command",
        )
    )
    rewritten = tmp_path / "non-executable.zip"
    with zipfile.ZipFile(archive_path, "r") as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for source_info in source.infolist():
            info = zipfile.ZipInfo(source_info.filename, source_info.date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = source_info.create_system
            info.external_attr = source_info.external_attr
            if info.filename == "启动QSmith Studio.command":
                info.create_system = 3
                info.external_attr = 0o100644 << 16
            target.writestr(info, source.read(source_info.filename))

    with pytest.raises(RuntimeError, match="launcher is not executable"):
        build_release.verify_zip_archive(
            rewritten,
            {"RELEASE-MANIFEST.json", "main.py", "启动QSmith Studio.command"},
        )


def test_static_release_allowlist_excludes_uploads_and_test_assets():
    assert "test_uploads" not in build_release.STATIC_ALLOWLIST
    assert "uploads" not in build_release.STATIC_ALLOWLIST
    assert build_release._release_path_violation("static/uploads/.gitkeep") is None
    assert build_release._release_path_violation("static/uploads/user.png")
    assert build_release._release_path_violation("data_backup/custom_metadata.json")


def test_launchers_use_shared_environment_and_startup_flow():
    mac = (PROJECT_ROOT / "启动QSmith Studio.command").read_text(encoding="utf-8")
    windows = (PROJECT_ROOT / "启动QSmith Studio.bat").read_text(encoding="utf-8")
    shared = (PROJECT_ROOT / "scripts/local_launcher.py").read_text(encoding="utf-8")
    assert "scripts.local_launcher" in mac
    assert "scripts.windows_launcher" in windows
    assert "sys.version_info >= (3, 10)" in mac
    assert "find_supported_python" in mac
    assert "QSMITH_NO_PAUSE" in windows
    assert "QSMITH_NO_PAUSE" in mac
    assert "from qsmith.paths import PROJECT_ROOT" in shared
    assert "ProxyHandler({})" in shared
    assert "QSMITH_LAUNCH_ID" in shared
    for source in (mac, windows, shared):
        assert "--reload" not in source
        assert "taskkill" not in source.lower()
        assert "Get-CimInstance" not in source
        assert "scripts.release_overlay" not in source
    assert "creation_ticks" not in shared
    assert "requirements.sha256" in shared
    assert "pymupdf as fitz" in shared


def test_release_builder_uses_invoking_interpreter_for_pip():
    source = (PROJECT_ROOT / "scripts" / "build_release.py").read_text(
        encoding="utf-8"
    )
    assert 'sys.executable,\n        "-m",\n        "pip"' in source
    assert '"pip", "download"' not in source


def test_windows_ci_builds_and_import_smokes_embedded_runtime():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "download_and_extract_msvc_runtime()" in workflow
    assert "validate_windows_runtime(b.BUILD_DIR)" in workflow
    assert "b.zip_release()" in workflow
    assert "invalid old state" in workflow
    assert "Start and reopen the packaged Windows service" in workflow
    assert "server_instance_id" in workflow
    assert "X-QSmith-Launch-ID" in workflow
    assert "tests/test_windows_launcher.py" in workflow


def test_release_builder_never_runs_during_unit_import(monkeypatch):
    # Importing the module above must be side-effect free; guard against a
    # future unconditional main() call without executing a real build here.
    monkeypatch.setattr(build_release, "clean_directories", lambda: pytest.fail("built"))
    assert callable(build_release.main)
    assert shutil.which("definitely-not-a-command") is None


@pytest.mark.parametrize("filename,old,new", [
    ("requirements-windows.txt", "pillow==12.3.0", 'pillow==12.3.0; python_version < "3.11"'),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==13.0.0"),
    ("requirements-windows.txt", "colorama==0.4.6", "colorama==0.4.5"),
    ("requirements-windows.txt", "pillow==12.3.0", "-r requirements.txt"),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==12.3.0\npillow==12.3.0"),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==12.3.0\nPillow==12.3.0"),
    ("requirements.txt", 'pillow==13.0.0; python_version >= "3.11"', "pillow==13.0.0"),
    ("requirements.txt", "colorama==0.4.6", 'colorama==0.4.6; sys_platform == "win32"'),
    ("requirements.txt", "colorama==0.4.6", "colorama==0.4.6\ncolorama==0.4.6"),
])
def test_target_requirements_fail_closed_on_markers_includes_duplicates_or_drift(tmp_path, monkeypatch, filename, old, new):
    for name in ("requirements.txt", "requirements-windows.txt"):
        (tmp_path / name).write_text((PROJECT_ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    path = tmp_path / filename
    source = path.read_text(encoding="utf-8")
    assert old in source
    path.write_text(source.replace(old, new), encoding="utf-8")
    monkeypatch.setattr(build_release, "BASE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError):
        build_release.validate_target_requirements()


def _make_copyable_source(tmp_path):
    source = tmp_path / "source"
    for relative_path in (*build_release.ROOT_FILE_ALLOWLIST, "启动QSmith Studio.command"):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    (source / "scripts").mkdir(exist_ok=True)
    (source / "scripts" / "__init__.py").write_bytes(b"pass\n")
    (source / "qsmith").mkdir(exist_ok=True)
    (source / "qsmith" / "__init__.py").write_bytes(b"pass\n")
    for relative_name in build_release.STATIC_ALLOWLIST:
        path = source / "static" / relative_name
        if relative_name in {"css", "js", "lib"}:
            path.mkdir(parents=True, exist_ok=True)
            (path / "runtime.txt").write_bytes(b"runtime asset\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime asset\n")
    for script_name in build_release.SCRIPTS_RELEASE_ALLOWLIST:
        path = source / "scripts" / script_name
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    templates = source / "templates"
    templates.mkdir(exist_ok=True)
    (templates / "template.tex").write_bytes(b"\\documentclass{article}\n")
    return source


def test_copy_app_files_skips_qsmith_docs_and_fails_closed_on_unknown_assets(
    tmp_path, monkeypatch
):
    source = _make_copyable_source(tmp_path)
    (source / "qsmith" / "README.md").write_text("internal docs", encoding="utf-8")
    (source / "qsmith" / "contract.md").write_text("internal contract", encoding="utf-8")
    resource = source / "qsmith" / "resources" / "courses.json"
    resource.parent.mkdir(parents=True, exist_ok=True)
    resource.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    staged = tmp_path / "staged"
    build_release.copy_app_files(staged, "启动QSmith Studio.command")
    assert (staged / "qsmith" / "resources" / "courses.json").is_file()
    assert not (staged / "qsmith" / "README.md").exists()
    assert not (staged / "qsmith" / "contract.md").exists()
    assert (staged / "templates" / "template.tex").is_file()

    unknown_resource = source / "qsmith" / "resources" / "unknown.bin"
    unknown_resource.write_bytes(b"unknown")
    with pytest.raises(RuntimeError, match="unreviewed qsmith resource type"):
        build_release.copy_app_files(tmp_path / "staged-2", "启动QSmith Studio.command")
    unknown_resource.unlink()
    (source / "qsmith" / "notes.md").write_text("unexpected doc", encoding="utf-8")
    with pytest.raises(RuntimeError, match="unreviewed qsmith release file"):
        build_release.copy_app_files(tmp_path / "staged-3", "启动QSmith Studio.command")


@pytest.mark.parametrize(
    "missing_script",
    ["scripts/desktop_service.py", "scripts/local_lifecycle.py"],
)
def test_copy_app_files_requires_every_allowlisted_runtime_script(
    tmp_path, monkeypatch, missing_script
):
    source = _make_copyable_source(tmp_path)
    (source / missing_script).unlink()
    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    with pytest.raises(
        RuntimeError, match="missing allowlisted runtime scripts"
    ) as exc_info:
        build_release.copy_app_files(
            tmp_path / "staged", "启动QSmith Studio.command"
        )
    assert missing_script in str(exc_info.value)


@pytest.mark.parametrize(
    "relative_path",
    [
        ".env.local",
        "nested/server.sqlite-wal",
        "qsmith/retry.failed_attempt",
        "static/lib/server.log",
        "static/lib/notes.pdf",
        "static/lib/export.zip",
        "static/lib/export.tar",
        "static/lib/export.tgz",
        "static/lib/export.7z",
        "qsmith/__pycache__/module.pyc",
        "static/uploads/user.png",
        "data_backup/custom_metadata.json",
        "tests/test_release.py",
        "docs/plan.md",
        "desktop/build-config.json",
        "static/test_uploads/capture.png",
        "qsmith/README.md",
        "canary.txt",
        "static/unknown/notes.txt",
    ],
)
def test_release_tree_rejects_sensitive_and_private_artifacts(
    tmp_path, relative_path
):
    _make_minimal_macos_tree(tmp_path)
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("RELEASE_CANARY_SECRET\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")


def test_release_assert_and_copy_reject_junction_reparse_points(
    tmp_path, monkeypatch
):
    source = _make_copyable_source(tmp_path)
    real_lstat = os.lstat
    flagged = os.path.normcase(os.path.abspath(source / "qsmith"))

    def fake_lstat(path, *args, **kwargs):
        metadata = real_lstat(path, *args, **kwargs)
        if os.path.normcase(os.path.abspath(os.fspath(path))) == flagged:
            return SimpleNamespace(
                st_mode=metadata.st_mode,
                st_file_attributes=0x400,
                st_reparse_tag=0xA0000003,
            )
        return metadata

    monkeypatch.setattr(build_release.os, "lstat", fake_lstat)
    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    with pytest.raises(RuntimeError, match="symbolic link|junction|reparse"):
        build_release.copy_app_files(
            tmp_path / "staged", "启动QSmith Studio.command"
        )
    staging = tmp_path / "junction-tree"
    _make_minimal_macos_tree(staging)
    flagged = os.path.normcase(os.path.abspath(staging / "qsmith"))
    with pytest.raises(RuntimeError, match="symbolic link|junction|reparse"):
        build_release.assert_release_tree_clean(staging, "macos")


def test_finished_archive_rejects_zip_symlinks_and_case_collisions(tmp_path):
    required_members = {
        "RELEASE-MANIFEST.json",
        "main.py",
        "启动QSmith Studio.command",
    }
    staging = tmp_path / "symlink-staging"
    _make_minimal_macos_tree(staging)
    symlink_archive = Path(
        build_release._build_archive(
            staging,
            str(tmp_path / "QSmith-Studio-macOS-symlink"),
            "macos",
            "启动QSmith Studio.command",
        )
    )
    with zipfile.ZipFile(symlink_archive, "a") as archive:
        info = zipfile.ZipInfo("qsmith/link.py")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "main.py")
    with pytest.raises(RuntimeError, match="symbolic link"):
        build_release.verify_zip_archive(symlink_archive, required_members)

    staging = tmp_path / "collision-staging"
    _make_minimal_macos_tree(staging)
    collision_archive = Path(
        build_release._build_archive(
            staging,
            str(tmp_path / "QSmith-Studio-macOS-collision"),
            "macos",
            "启动QSmith Studio.command",
        )
    )
    with zipfile.ZipFile(collision_archive, "a") as archive:
        archive.writestr("qsmith/Alpha.py", b"pass\n")
        archive.writestr("qsmith/alpha.py", b"pass\n")
    with pytest.raises(RuntimeError, match="collision"):
        build_release.verify_zip_archive(collision_archive, required_members)


def test_release_manifest_covers_shared_release_policy_module(tmp_path):
    staging = tmp_path / "policy-staging"
    _make_minimal_macos_tree(staging)
    manifest_path = build_release.write_release_manifest(staging, "macos")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = {entry["path"]: entry for entry in manifest["files"]}
    assert "qsmith/runtime/release_policy.py" in entries
    assert (
        entries["qsmith/runtime/release_policy.py"]["sha256"]
        == hashlib.sha256(
            (staging / "qsmith" / "runtime" / "release_policy.py").read_bytes()
        ).hexdigest()
    )


@pytest.mark.parametrize(
    "relative_path,expected_reason",
    [
        (".env.local", "local environment or secret file"),
        ("local.db-wal", "persistent database or companion file"),
        ("server.log", "runtime log"),
        ("retry.failed_attempt", "failed attempt artifact"),
        ("paper.pdf", "local export or archive"),
        ("static/uploads/user.png", "user uploads"),
        ("static/uploads/.gitkeep", None),
        ("static/css/app.css", None),
        ("qsmith/resources/courses.json", None),
        ("scripts/backup.py", None),
        ("scripts/build_desktop_host.py", "non-runtime source tooling"),
        ("scripts/build_release.py", "non-runtime source tooling"),
        ("scripts/unknown_runtime.py", "non-runtime script"),
        ("qsmith/notes.md", "unreviewed qsmith release file"),
        ("static/README.md", "static file outside the reviewed directories"),
        ("templates/unknown.bin", "unreviewed template asset type"),
    ],
)
def test_release_path_violation_uses_shared_policy(
    relative_path, expected_reason
):
    assert build_release._release_path_violation(relative_path) == expected_reason
