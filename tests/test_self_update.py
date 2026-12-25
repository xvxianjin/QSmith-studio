"""One-click update: staging, verification and file replacement on synthetic trees."""
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from qsmith.runtime import self_update
from qsmith.runtime.update_source import get_update_source
from scripts import apply_update

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = [".env", ".system_generated", "data_backup", "math_question_bank.db",
             "math_question_bank.db-wal", "math_question_bank.db-shm",
             "static/uploads", "venv"]


def _release_tree(base: Path, version: str, marker: str) -> Path:
    files = {
        "main.py": f"# {marker}\n",
        "scripts/release_overlay.py": (ROOT / "scripts/release_overlay.py").read_text("utf-8"),
        "scripts/apply_update.py": (ROOT / "scripts/apply_update.py").read_text("utf-8"),
        "scripts/windows_launcher.py": "# launcher\n",
        "启动题库系统.bat": "@echo off\r\n",
        "python/python.exe": "fake",
    }
    entries = []
    for name, text in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        entries.append({"path": name, "size": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    manifest = {
        "app_version": version, "platform": "windows-x64", "schema_version": 1, "files": entries,
        "overlay": {"schema_version": 1, "protected_paths": PROTECTED,
                    "managed_roots": ["main.py", "scripts", "python", "启动题库系统.bat"]},
    }
    (base / "RELEASE-MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    return base


def test_default_repo_only_for_release_installs(tmp_path):
    assert self_update.default_update_repo(tmp_path) == ""
    (tmp_path / "RELEASE-MANIFEST.json").write_text("{}", encoding="utf-8")
    assert self_update.default_update_repo(tmp_path) == "xvxianjin/QSmith-studio"
    source = get_update_source({}, default_repo="owner/repo")
    assert source["enabled"] and source["api_url"].endswith("/owner/repo/releases/latest")
    assert get_update_source({"QSMITH_UPDATE_REPO": "a/b"}, default_repo="owner/repo")["repo"] == "a/b"


def test_prepare_update_rejects_bad_checksum(tmp_path, monkeypatch):
    def fake_download(url, target, limit):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"0" * 64 if url.endswith(".sha256") else b"zip")
    monkeypatch.setattr(self_update, "_download", fake_download)
    release = {"tag_name": "v9.0.0", "assets": [
        {"name": n, "browser_download_url": f"https://github.com/x/y/{n}"}
        for n in (self_update.WINDOWS_ASSET, self_update.WINDOWS_ASSET + ".sha256")]}
    with pytest.raises(self_update.SelfUpdateError, match="SHA-256"):
        self_update.prepare_update(release, tmp_path, tmp_path / "updates")


def test_prepare_update_stages_verified_release(tmp_path, monkeypatch):
    source = _release_tree(tmp_path / "src", "9.0.0", "new")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for path in source.rglob("*"):
            if path.is_file():
                bundle.write(path, path.relative_to(source).as_posix())
    payload = buffer.getvalue()

    def fake_download(url, target, limit):
        target.parent.mkdir(parents=True, exist_ok=True)
        data = (hashlib.sha256(payload).hexdigest() + "  x.zip\n").encode() \
            if url.endswith(".sha256") else payload
        target.write_bytes(data)
    monkeypatch.setattr(self_update, "_download", fake_download)
    install = tmp_path / "install"
    (install / "python").mkdir(parents=True)
    (install / "python" / "python.exe").write_text("old")
    release = {"tag_name": "v9.0.0", "assets": [
        {"name": n, "browser_download_url": f"https://github.com/x/y/{n}"}
        for n in (self_update.WINDOWS_ASSET, self_update.WINDOWS_ASSET + ".sha256")]}
    plan = self_update.prepare_update(release, install, tmp_path / "updates")
    assert plan["version"] == "9.0.0"
    assert (plan["staged"] / "main.py").read_text() == "# new\n"
    assert plan["python"].is_file() and plan["script"].is_file()


def test_apply_replaces_program_files_and_keeps_data(tmp_path):
    install = _release_tree(tmp_path / "install", "1.0.0", "old")
    (install / "math_question_bank.db").write_bytes(b"user data")
    (install / ".env").write_text("KEY=1")
    staged = _release_tree(tmp_path / "updates" / "staged-9.0.0", "9.0.0", "new")
    apply_update.apply(install, staged, lambda message: None)
    assert (install / "main.py").read_text() == "# new\n"
    assert (install / "math_question_bank.db").read_bytes() == b"user data"
    assert (install / ".env").read_text() == "KEY=1"
    assert json.loads((install / "RELEASE-MANIFEST.json").read_text())["app_version"] == "9.0.0"


def test_apply_rolls_back_when_verification_fails(tmp_path, monkeypatch):
    install = _release_tree(tmp_path / "install", "1.0.0", "old")
    staged = _release_tree(tmp_path / "updates" / "staged-9.0.0", "9.0.0", "new")
    real_loader = apply_update._load_overlay

    def failing_loader(path):
        module = real_loader(path)
        if Path(path).is_relative_to(install):
            def boom(*_args):
                raise RuntimeError("verify failed")
            module.apply_release_overlay = boom
        return module
    monkeypatch.setattr(apply_update, "_load_overlay", failing_loader)
    with pytest.raises(RuntimeError, match="verify failed"):
        apply_update.apply(install, staged, lambda message: None)
    assert (install / "main.py").read_text() == "# old\n"
