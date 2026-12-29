import hashlib
import json
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from qsmith.runtime import release_policy
from scripts import build_release


def _make_minimal_tree(root, platform_name, *, desktop=False):
    common = (
        *build_release.COURSE_RUNTIME_FILES,
        *build_release.RUNTIME_POLICY_FILES,
        "main.py",
        "requirements.txt",
        "QSmith Studio 覆盖升级说明.txt",
        "qsmith/__init__.py",
        *build_release.RUNTIME_REQUIRED_SCRIPTS,
        "static/index.html",
        "static/uploads/.gitkeep",
    )
    for relative_path in common:
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    if platform_name == "windows-x64":
        for relative_path in (
            "python/python.exe",
            "python/python310.zip",
            "python/_sqlite3.pyd",
            *(f"python/{name}" for name in build_release.MSVC_RUNTIME_DLLS),
            f"python/{build_release.MSVC_RUNTIME_NOTICE_NAME}",
            "scripts/windows_launcher.py",
        ):
            path = root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"pass\n")
        (root / build_release.WINDOWS_LAUNCHER_NAME).write_bytes(
            b"@echo off\r\nexit /b 0\r\n"
        )
        if desktop:
            _write_desktop_host(root)
    elif platform_name == "macos":
        launcher = root / "启动QSmith Studio.command"
        launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        launcher.chmod(0o755)


def _write_desktop_host(root, *, extra=()):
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
    for name in sorted(names | set(extra)):
        (runtime / name).write_bytes(f"runtime:{name}\n".encode("utf-8"))
    return names


def _write_build_config(repository_root, *, host_version="2.3.4", ipc=7):
    config = repository_root / "desktop" / "build-config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"host_version": host_version, "ipc_protocol_version": ipc},
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
    config.write_bytes(payload)
    return config, hashlib.sha256(payload).hexdigest()


def test_manifest_and_archive_record_windows_desktop_host(tmp_path, monkeypatch):
    repository_root = tmp_path / "repo"
    config, config_hash = _write_build_config(repository_root)
    monkeypatch.setattr(build_release, "BASE_DIR", str(repository_root))
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)

    manifest_path = build_release.write_release_manifest(staging, "windows-x64")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    desktop = manifest["desktop"]
    assert desktop["host_version"] == "2.3.4"
    assert desktop["ipc_protocol_version"] == 7
    assert desktop["build_config_sha256"] == config_hash
    expected_host_paths = {
        build_release.WINDOWS_DESKTOP_EXECUTABLE,
        *(
            f"{build_release.WINDOWS_DESKTOP_RUNTIME_DIR}/{name}"
            for name in (
                set(build_release.WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES)
                | {"WEBVIEW2-LICENSE.txt", "WEBVIEW2-NOTICE.txt"}
            )
            & set(build_release.WINDOWS_DESKTOP_RUNTIME_FILES)
        ),
    }
    assert set(desktop["host_files"]) == expected_host_paths
    for relative_path, expected_hash in desktop["host_files"].items():
        assert expected_hash == hashlib.sha256(
            (staging / relative_path).read_bytes()
        ).hexdigest()
    manifest_files = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    for relative_path, expected_hash in desktop["host_files"].items():
        assert manifest_files[relative_path] == expected_hash
    assert "QSmith Studio.exe" in manifest["overlay"]["managed_roots"]
    assert "desktop-runtime" in manifest["overlay"]["managed_roots"]
    assert manifest["overlay"]["protected_paths"] == list(
        release_policy.PROTECTED_DATA_PATHS
    )

    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "QSmith-Studio-Windows-x64"),
        "windows-x64",
        build_release.WINDOWS_LAUNCHER_NAME,
    )
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        archived_manifest = json.loads(archive.read("RELEASE-MANIFEST.json"))
    assert expected_host_paths.issubset(names)
    assert archived_manifest["desktop"]["host_files"] == desktop["host_files"]
    assert "static/uploads/" not in names
    assert "static/uploads/.gitkeep" in names
    extracted = tmp_path / "update-extracted"
    release_policy.extract_zip_file(
        archive_path,
        extracted,
        label="update archive",
        reject_sensitive=True,
    )
    assert (extracted / "static" / "uploads" / ".gitkeep").is_file()
    assert config.exists()


def test_manifest_marks_desktop_host_unbuilt_when_files_absent(
    tmp_path, monkeypatch
):
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    monkeypatch.setattr(build_release, "BASE_DIR", str(repository_root))
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=False)
    manifest_path = build_release.write_release_manifest(staging, "windows-x64")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["desktop"] == {
        "build_config_sha256": None,
        "host_files": {},
        "host_version": None,
        "ipc_protocol_version": None,
    }
    with pytest.raises(RuntimeError, match="desktop host"):
        build_release.assert_release_tree_clean(staging, "windows-x64")
    with pytest.raises(RuntimeError, match="desktop host"):
        build_release._build_archive(
            staging,
            str(tmp_path / "QSmith-Studio-Windows-x64"),
            "windows-x64",
            build_release.WINDOWS_LAUNCHER_NAME,
        )

    archive_path = Path(
        shutil.make_archive(
            str(tmp_path / "hostless-windows"),
            "zip",
            root_dir=staging,
        )
    )
    with pytest.raises(RuntimeError, match="desktop host files"):
        build_release.verify_zip_archive(
            archive_path,
            {
                "RELEASE-MANIFEST.json",
                "main.py",
                build_release.WINDOWS_LAUNCHER_NAME,
            },
        )


@pytest.mark.parametrize(
    "missing_script",
    ["scripts/desktop_service.py", "scripts/local_lifecycle.py"],
)
def test_windows_complete_tree_requires_runtime_scripts(tmp_path, missing_script):
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    (staging / missing_script).unlink()
    with pytest.raises(RuntimeError, match=missing_script):
        build_release.assert_release_tree_clean(staging, "windows-x64")


def test_real_desktop_build_config_hash_matches_manifest_metadata(tmp_path):
    config_path = Path(
        build_release.BASE_DIR, build_release.DESKTOP_BUILD_CONFIG_RELATIVE_PATH
    )
    if not config_path.is_file():
        pytest.skip("desktop/build-config.json is not present in this checkout")
    config_bytes = config_path.read_bytes()
    config = json.loads(config_bytes.decode("utf-8"))
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    manifest_path = build_release.write_release_manifest(staging, "windows-x64")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["desktop"]["host_version"] == config["host_version"]
    assert (
        manifest["desktop"]["ipc_protocol_version"]
        == config["ipc_protocol_version"]
    )
    assert manifest["desktop"]["build_config_sha256"] == hashlib.sha256(
        config_bytes
    ).hexdigest()


def test_windows_desktop_rejects_unreviewed_and_missing_runtime_files(
    tmp_path,
):
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    runtime = staging / build_release.WINDOWS_DESKTOP_RUNTIME_DIR
    (runtime / "unreviewed.dll").write_bytes(b"unreviewed")
    with pytest.raises(RuntimeError, match="unreviewed"):
        build_release.assert_release_tree_clean(staging, "windows-x64")

    (runtime / "unreviewed.dll").unlink()
    (runtime / "WebView2Loader.dll").unlink()
    with pytest.raises(RuntimeError, match="WebView2Loader.dll"):
        build_release.assert_release_tree_clean(staging, "windows-x64")


def test_windows_desktop_requires_executable_when_runtime_present(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    (staging / build_release.WINDOWS_DESKTOP_EXECUTABLE).unlink()
    with pytest.raises(RuntimeError, match="QSmith Studio.exe"):
        build_release.assert_release_tree_clean(staging, "windows-x64")


def test_windows_desktop_rejects_desktop_directory_with_extra_nesting(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    nested = (
        staging
        / build_release.WINDOWS_DESKTOP_RUNTIME_DIR
        / "x64"
        / "WebView2Loader.dll"
    )
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_bytes(b"nested")
    with pytest.raises(RuntimeError, match="unreviewed"):
        build_release.assert_release_tree_clean(staging, "windows-x64")


def test_macos_release_rejects_desktop_host_artifacts(tmp_path, monkeypatch):
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    monkeypatch.setattr(build_release, "BASE_DIR", str(repository_root))
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "macos", desktop=False)
    build_release.assert_release_tree_clean(staging, "macos")
    _write_desktop_host(staging)
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(staging, "macos")

    clean_staging = tmp_path / "clean-staging"
    _make_minimal_tree(clean_staging, "macos", desktop=False)
    archive_path = build_release._build_archive(
        clean_staging,
        str(tmp_path / "QSmith-Studio-macOS"),
        "macos",
        "启动QSmith Studio.command",
    )
    with zipfile.ZipFile(archive_path, "a") as archive:
        archive.write(
            staging / build_release.WINDOWS_DESKTOP_EXECUTABLE,
            build_release.WINDOWS_DESKTOP_EXECUTABLE,
        )
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.verify_zip_archive(
            archive_path,
            {"RELEASE-MANIFEST.json", "main.py", "启动QSmith Studio.command"},
        )


def test_desktop_metadata_requires_config_fields_and_rejects_broken_json(
    tmp_path, monkeypatch
):
    repository_root = tmp_path / "repo"
    config, _ = _write_build_config(repository_root)
    monkeypatch.setattr(build_release, "BASE_DIR", str(repository_root))
    staging = tmp_path / "staging"
    _make_minimal_tree(staging, "windows-x64", desktop=True)
    config.write_text('{"host_version": "1.0.0"}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="ipc_protocol_version"):
        build_release.write_release_manifest(staging, "windows-x64")
    config.write_text("not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="valid UTF-8 JSON"):
        build_release.write_release_manifest(staging, "windows-x64")


def test_desktop_builder_module_is_lazily_required(tmp_path, monkeypatch):
    destination = tmp_path / "staging"

    def missing_import(name):
        raise ImportError("builder unavailable")

    monkeypatch.setattr(build_release.importlib, "import_module", missing_import)
    with pytest.raises(RuntimeError, match="build_desktop_host"):
        build_release.ensure_desktop_host_for_release(destination)


def test_desktop_builder_hook_writes_and_validates_host(tmp_path, monkeypatch):
    destination = tmp_path / "staging"
    calls = {}

    def ensure_host_for_release(staging_root, *, force=False, root=None):
        calls["staging_root"] = Path(staging_root)
        calls["force"] = force
        calls["root"] = root
        _write_desktop_host(Path(staging_root))
        return {
            "reused": False,
            "exe_sha256": hashlib.sha256(
                (Path(staging_root) / build_release.WINDOWS_DESKTOP_EXECUTABLE).read_bytes()
            ).hexdigest(),
            "staging_root": str(staging_root),
        }

    monkeypatch.setattr(
        build_release.importlib,
        "import_module",
        lambda name: SimpleNamespace(
            ensure_host_for_release=ensure_host_for_release
        ),
    )
    result = build_release.ensure_desktop_host_for_release(
        destination, force=True
    )
    assert calls["staging_root"] == destination
    assert calls["force"] is True
    assert calls["root"] == Path(build_release.BASE_DIR)
    assert result["staging_root"] == str(destination)
    assert build_release._validate_desktop_release_tree(
        destination, "windows-x64"
    )
    assert (destination / build_release.WINDOWS_DESKTOP_EXECUTABLE).is_file()


def test_copy_app_files_can_build_desktop_host_into_staging(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    for relative_path in (
        *build_release.ROOT_FILE_ALLOWLIST,
        build_release.WINDOWS_LAUNCHER_NAME,
        "scripts/__init__.py",
        "qsmith/__init__.py",
        "qsmith/runtime/__init__.py",
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative_path == build_release.WINDOWS_LAUNCHER_NAME:
            path.write_bytes(b"@echo off\r\nexit /b 0\r\n")
        else:
            path.write_bytes(b"pass\n")
    for script_name in build_release.SCRIPTS_RELEASE_ALLOWLIST:
        path = source / "scripts" / script_name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"pass\n")
    for relative_name in build_release.STATIC_ALLOWLIST:
        path = source / "static" / relative_name
        if relative_name in {"css", "js", "lib"}:
            path.mkdir(parents=True, exist_ok=True)
            (path / "runtime.txt").write_bytes(b"runtime asset\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime asset\n")
    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    monkeypatch.setattr(
        build_release,
        "ensure_desktop_host_for_release",
        lambda destination, force=False: _write_desktop_host(Path(destination)),
    )
    staged = tmp_path / "staged"
    build_release.copy_app_files(
        staged, build_release.WINDOWS_LAUNCHER_NAME, include_desktop_host=True
    )
    assert (staged / build_release.WINDOWS_DESKTOP_EXECUTABLE).is_file()
    assert (
        staged
        / build_release.WINDOWS_DESKTOP_RUNTIME_DIR
        / "WebView2Loader.dll"
    ).is_file()
    assert not (staged / "qsmith" / "runtime" / "release_policy.py").exists()


def test_copy_app_files_rejects_unreviewed_desktop_runtime_source(tmp_path, monkeypatch):
    source = tmp_path / "source"
    for relative_path in (
        *build_release.ROOT_FILE_ALLOWLIST,
        build_release.WINDOWS_LAUNCHER_NAME,
        "scripts/__init__.py",
        "qsmith/__init__.py",
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    for script_name in build_release.SCRIPTS_RELEASE_ALLOWLIST:
        path = source / "scripts" / script_name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"pass\n")
    for relative_name in build_release.STATIC_ALLOWLIST:
        path = source / "static" / relative_name
        if relative_name in {"css", "js", "lib"}:
            path.mkdir(parents=True, exist_ok=True)
            (path / "runtime.txt").write_bytes(b"runtime asset\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime asset\n")
    _write_desktop_host(source, extra=("unreviewed.dll",))
    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    with pytest.raises(RuntimeError, match="unreviewed"):
        build_release.copy_app_files(
            tmp_path / "staged", build_release.WINDOWS_LAUNCHER_NAME
        )
