"""One-click update: staging, verification and file replacement on synthetic trees."""
import hashlib
import io
import json
import os
import stat
import types
import zipfile
from pathlib import Path

import pytest

from qsmith.runtime import release_policy, self_update
from qsmith.runtime.update_source import get_update_source
from scripts import apply_update

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = [".env", ".system_generated", "data_backup", "qsmith.db",
             "qsmith.db-wal", "qsmith.db-shm",
             "static/uploads", "venv"]


def _release_tree(base: Path, version: str, marker: str) -> Path:
    files = {
        "main.py": f"# {marker}\n",
        "static/index.html": "<!doctype html><title>QSmith</title>\n",
        "scripts/release_overlay.py": (ROOT / "scripts/release_overlay.py").read_text("utf-8"),
        "scripts/apply_update.py": (ROOT / "scripts/apply_update.py").read_text("utf-8"),
        "qsmith/runtime/release_policy.py": (
            ROOT / "qsmith" / "runtime" / "release_policy.py"
        ).read_text("utf-8"),
        "QSmith Studio.exe": "fake desktop host",
        "scripts/windows_launcher.py": "# launcher\n",
        "启动QSmith Studio.bat": "@echo off\r\n",
        "python/python.exe": "fake",
        "python/python310.zip": "fake stdlib archive",
    }
    for desktop_file in (
        "desktop-runtime/Microsoft.Web.WebView2.Core.dll",
        "desktop-runtime/Microsoft.Web.WebView2.WinForms.dll",
        "desktop-runtime/WebView2Loader.dll",
        "desktop-runtime/WEBVIEW2-LICENSE.txt",
        "desktop-runtime/WEBVIEW2-NOTICE.txt",
    ):
        files[desktop_file] = f"desktop payload: {desktop_file}\n"
    for relative in (
        "scripts/desktop_service.py",
        "scripts/local_launcher.py",
    ):
        source = ROOT.joinpath(*relative.split("/"))
        files[relative] = (
            source.read_text("utf-8") if source.is_file() else f"# {relative}\n"
        )
    lifecycle = ROOT / "scripts" / "local_lifecycle.py"
    files["scripts/local_lifecycle.py"] = (
        lifecycle.read_text("utf-8") if lifecycle.is_file() else "# lifecycle\n"
    )
    entries = []
    for name, text in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        entries.append({"path": name, "size": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    host_files = {
        entry["path"]: entry["sha256"]
        for entry in entries
        if entry["path"] == "QSmith Studio.exe"
        or entry["path"].startswith("desktop-runtime/")
    }
    manifest = {
        "app_version": version, "platform": "windows-x64", "schema_version": 1, "files": entries,
        "desktop": {
            "build_config_sha256": "3" * 64,
            "host_files": host_files,
            "host_version": "1.0.0",
            "ipc_protocol_version": 1,
        },
        "overlay": {"schema_version": 1, "protected_paths": PROTECTED,
                    "managed_roots": [
                        "main.py", "scripts", "static", "python", "qsmith", "启动QSmith Studio.bat",
                        "QSmith Studio.exe", "desktop-runtime",
                    ]},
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
    probe = self_update._UpdateLock(tmp_path / "updates" / "update.lock")
    assert probe.acquire()
    probe.release()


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
    self_update.abort_update(plan, install)


def test_apply_replaces_program_files_and_keeps_data(tmp_path):
    install = _release_tree(tmp_path / "install", "1.0.0", "old")
    (install / "qsmith.db").write_bytes(b"user data")
    (install / ".env").write_text("KEY=1")
    staged = _release_tree(tmp_path / "updates" / "staged-9.0.0", "9.0.0", "new")
    apply_update.apply(install, staged, lambda message: None)
    assert (install / "main.py").read_text() == "# new\n"
    assert (install / "qsmith.db").read_bytes() == b"user data"
    assert (install / ".env").read_text() == "KEY=1"
    assert json.loads((install / "RELEASE-MANIFEST.json").read_text())["app_version"] == "9.0.0"


def test_apply_rolls_back_when_verification_fails(tmp_path, monkeypatch):
    install = _release_tree(tmp_path / "install", "1.0.0", "old")
    staged = _release_tree(tmp_path / "updates" / "staged-9.0.0", "9.0.0", "new")
    real_loader = apply_update._load_overlay
    loaded_paths = []

    def failing_loader(path):
        loaded_paths.append(Path(path))
        module = real_loader(path)
        if Path(path).resolve().is_relative_to((ROOT / "scripts").resolve()):
            def boom(*_args, **_kwargs):
                raise RuntimeError("verify failed")
            module.apply_release_overlay = boom
        return module
    monkeypatch.setattr(apply_update, "_load_overlay", failing_loader)
    with pytest.raises(RuntimeError, match="verify failed"):
        apply_update.apply(install, staged, lambda message: None)
    assert (install / "main.py").read_text() == "# old\n"
    assert loaded_paths
    assert all(not path.resolve().is_relative_to(install.resolve()) for path in loaded_paths)


# ---------------------------------------------------------------------------
# Download redirect/limit checks


class _FakeResponse:
    def __init__(self, status=200, *, headers=None, url=None, chunks=(), error=None):
        self.status_code = status
        self.headers = headers or {}
        self.url = url
        self._chunks = list(chunks)
        self._error = error
        self.closed = False

    def raise_for_status(self):
        if self._error:
            raise self._error
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, size=8192):
        assert size > 0
        for chunk in self._chunks:
            yield chunk

    def close(self):
        self.closed = True


def _install_fake_get(monkeypatch, get):
    monkeypatch.setattr(
        self_update,
        "requests",
        types.SimpleNamespace(get=get),
    )


def test_download_follows_validated_redirect_chain(tmp_path, monkeypatch):
    calls = []
    responses = [
        _FakeResponse(302, headers={"Location": "https://objects.githubusercontent.com/a.zip"}),
        _FakeResponse(
            200,
            url="https://objects.githubusercontent.com/a.zip",
            chunks=[b"hello ", b"world"],
        ),
    ]
    created = list(responses)

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return responses.pop(0)

    _install_fake_get(monkeypatch, fake_get)
    target = tmp_path / "download" / "file.zip"
    self_update._download("https://github.com/x/y/a.zip", target, 100)
    assert target.read_bytes() == b"hello world"
    assert not target.with_name(target.name + ".part").exists()
    assert calls[0][0] == "https://github.com/x/y/a.zip"
    assert calls[1][0] == "https://objects.githubusercontent.com/a.zip"
    for _url, kwargs in calls:
        assert kwargs["allow_redirects"] is False
        assert kwargs["stream"] is True
        assert kwargs["timeout"] == self_update.DOWNLOAD_TIMEOUT
    assert all(response.closed for response in created)


def test_download_redirect_and_url_validation(tmp_path, monkeypatch):
    target = tmp_path / "file.zip"
    cases = {
        "http": (
            [_FakeResponse(302, headers={"Location": "http://github.com/a.zip"})],
            "HTTPS",
        ),
        "unknown redirect": (
            [_FakeResponse(302, headers={"Location": "https://evil.example/a.zip"})],
            "未知主机",
        ),
        "unknown final url": (
            [_FakeResponse(200, url="https://evil.example/a.zip", chunks=[b"x"])],
            "未知主机",
        ),
    }
    for name, (responses, expected) in cases.items():
        remaining = list(responses)

        def fake_get(url, **kwargs):
            assert kwargs["allow_redirects"] is False
            return remaining.pop(0)

        _install_fake_get(monkeypatch, fake_get)
        with pytest.raises(self_update.SelfUpdateError, match=expected):
            self_update._download("https://github.com/x/a.zip", target, 100)
        assert not target.exists(), name
        assert not target.with_name(target.name + ".part").exists(), name
        assert all(
            response.closed for response in responses
        ), name

    _install_fake_get(
        monkeypatch,
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("get must not be called")
        ),
    )
    with pytest.raises(self_update.SelfUpdateError, match="HTTPS"):
        self_update._download("http://github.com/a.zip", target, 100)
    with pytest.raises(self_update.SelfUpdateError, match="未知主机"):
        self_update._download("https://evil.example/a.zip", target, 100)


def test_download_redirect_limit_cleans_up(tmp_path, monkeypatch):
    count = []

    def fake_get(url, **kwargs):
        count.append(url)
        return _FakeResponse(
            302, headers={"Location": f"https://github.com/next{len(count)}"}
        )

    _install_fake_get(monkeypatch, fake_get)
    target = tmp_path / "file.zip"
    with pytest.raises(self_update.SelfUpdateError, match="重定向次数过多"):
        self_update._download("https://github.com/start", target, 100)
    assert len(count) == self_update.MAX_REDIRECTS + 1
    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()


def test_download_size_limit_and_http_error_clean_up(tmp_path, monkeypatch):
    target = tmp_path / "file.zip"
    response = _FakeResponse(200, chunks=[b"x" * 30, b"y" * 30])
    _install_fake_get(monkeypatch, lambda *_a, **_k: response)
    with pytest.raises(self_update.SelfUpdateError, match="大小上限"):
        self_update._download("https://github.com/a.zip", target, 40)
    assert response.closed
    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()

    failing = _FakeResponse(200, error=RuntimeError("connection broke"))
    _install_fake_get(monkeypatch, lambda *_a, **_k: failing)
    with pytest.raises(self_update.SelfUpdateError, match="下载更新包失败"):
        self_update._download("https://github.com/a.zip", target, 40)
    assert failing.closed
    assert not target.exists()


# ---------------------------------------------------------------------------
# ZIP safety and staged manifest prevalidation


def _zip_payload(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for entry in entries:
            if callable(entry):
                entry(bundle)
            else:
                name, data = entry
                bundle.writestr(name, data)
    return buffer.getvalue()


def _symlink_entry(name: str, target: str):
    def add(bundle):
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(info, target)

    return add


@pytest.mark.parametrize(
    "entries,label",
    [
        ([("../evil.txt", b"bad")], "traversal"),
        ([("scripts/evil:stream", b"bad")], "colon"),
        ([_symlink_entry("scripts/link", "/etc/passwd")], "symlink"),
        ([("a.txt", b"1"), ("a.txt", b"2")], "duplicate"),
        ([("A.txt", b"1"), ("a.txt", b"2")], "case collision"),
        ([("big.bin", b"\0" * (2 * 1024 * 1024))], "compression ratio"),
    ],
)
def test_safe_extract_rejects_unsafe_archives(tmp_path, entries, label):
    archive = tmp_path / "bad.zip"
    archive.write_bytes(_zip_payload(entries))
    destination = tmp_path / "extract"
    with pytest.raises(self_update.SelfUpdateError):
        self_update._safe_extract(archive, destination)
    assert not (tmp_path / "evil.txt").exists(), label
    assert not (tmp_path / "scripts" / "evil.py").exists(), label


def test_safe_extract_uses_shared_policy_for_backslash_members():
    # zipfile itself normalizes Windows separators while reading, so verify
    # the shared policy helper used by ``_safe_extract`` rejects raw names.
    with pytest.raises(release_policy.ReleasePolicyError):
        release_policy.validate_zip_member_name(
            "scripts\\evil.py", label="update member"
        )


def _zip_tree(source: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(source).as_posix())
    return buffer.getvalue()


def _fake_download_for(payload: bytes):
    def fake_download(url, target, limit):
        target.parent.mkdir(parents=True, exist_ok=True)
        data = (
            hashlib.sha256(payload).hexdigest() + "  package.zip\n"
        ).encode() if url.endswith(".sha256") else payload
        assert len(data) <= limit
        target.write_bytes(data)

    return fake_download


def _prepare_with_payload(tmp_path, monkeypatch, payload: bytes, *, tag="v9.0.0", install=None):
    monkeypatch.setattr(self_update, "_download", _fake_download_for(payload))
    if install is None:
        install = tmp_path / "install"
        (install / "python").mkdir(parents=True, exist_ok=True)
        (install / "python" / "python.exe").write_text("old")
    release = {
        "tag_name": tag,
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://github.com/x/y/{name}",
            }
            for name in (
                self_update.WINDOWS_ASSET,
                self_update.WINDOWS_ASSET + ".sha256",
            )
        ],
    }
    return self_update.prepare_update(release, install, tmp_path / "updates")


@pytest.mark.parametrize(
    "mutation,expected",
    [
        ("platform", "平台"),
        ("version", "版本号"),
        ("tampered", "SHA-256"),
        ("missing", "缺少清单文件"),
        ("extra", "清单未列出"),
        ("duplicate_entry", "清单"),
        ("unsafe_entry", "不安全路径"),
        ("protected_member", "安全校验"),
        ("no_policy", "缺少 qsmith/runtime/release_policy.py"),
        ("no_overlay", "缺少 scripts/release_overlay.py"),
        ("no_desktop_service", "scripts/desktop_service.py"),
        ("no_desktop_meta", "桌面"),
        ("empty_desktop_host", "桌面"),
        ("desktop_missing_runtime", "桌面"),
        ("desktop_hash_mismatch", "不一致"),
    ],
)
def test_prepare_update_rejects_invalid_staged_release(
    tmp_path, monkeypatch, mutation, expected
):
    source = _release_tree(tmp_path / "src", "9.0.0", "new")
    manifest_path = source / "RELEASE-MANIFEST.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if mutation == "platform":
        manifest["platform"] = "macos"
    elif mutation == "version":
        manifest["app_version"] = "8.0.0"
    elif mutation == "tampered":
        (source / "main.py").write_bytes(b"# bad\n")
    elif mutation == "missing":
        (source / "main.py").unlink()
    elif mutation == "extra":
        (source / "scripts" / "extra.py").write_text("# extra\n", encoding="utf-8")
    elif mutation == "duplicate_entry":
        manifest["files"].append(dict(manifest["files"][0]))
    elif mutation == "unsafe_entry":
        manifest["files"].append({"path": "../outside.py", "size": 0, "sha256": "0" * 64})
    elif mutation == "protected_member":
        secret = source / ".env"
        secret.write_text("SECRET=1", encoding="utf-8")
        manifest["files"].append({
            "path": ".env",
            "size": secret.stat().st_size,
            "sha256": hashlib.sha256(secret.read_bytes()).hexdigest(),
        })
    elif mutation in {"no_policy", "no_overlay"}:
        removed = (
            "qsmith/runtime/release_policy.py"
            if mutation == "no_policy"
            else "scripts/release_overlay.py"
        )
        (source / removed).unlink()
        manifest["files"] = [
            entry for entry in manifest["files"] if entry["path"] != removed
        ]
    elif mutation == "no_desktop_service":
        removed = "scripts/desktop_service.py"
        (source / removed).unlink()
        manifest["files"] = [
            entry for entry in manifest["files"] if entry["path"] != removed
        ]
    elif mutation == "no_desktop_meta":
        manifest.pop("desktop", None)
    elif mutation == "empty_desktop_host":
        manifest["desktop"]["host_files"] = {}
    elif mutation == "desktop_missing_runtime":
        removed = "desktop-runtime/WebView2Loader.dll"
        (source / removed).unlink()
        manifest["files"] = [
            entry for entry in manifest["files"] if entry["path"] != removed
        ]
        manifest["desktop"]["host_files"].pop(removed)
    elif mutation == "desktop_hash_mismatch":
        manifest["desktop"]["host_files"]["QSmith Studio.exe"] = "0" * 64
    if mutation not in {"tampered", "missing"}:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
    payload = _zip_tree(source)
    with pytest.raises(self_update.SelfUpdateError, match=expected):
        _prepare_with_payload(tmp_path / mutation, monkeypatch, payload)
    updates = tmp_path / mutation / "updates"
    assert not any(
        child.name.startswith("staged-") or child.name == "runner-python"
        for child in updates.iterdir()
    )
    probe = self_update._UpdateLock(updates / "update.lock")
    assert probe.acquire()
    probe.release()


def test_prepare_update_concurrent_lock_and_cleanup(tmp_path, monkeypatch):
    source = _release_tree(tmp_path / "src", "9.0.0", "new")
    payload = _zip_tree(source)
    monkeypatch.setattr(self_update, "_download", _fake_download_for(payload))
    updates = tmp_path / "updates"
    updates.mkdir()
    held = self_update._UpdateLock(updates / "update.lock")
    assert held.acquire()
    try:
        with pytest.raises(self_update.SelfUpdateError, match="已有更新正在进行"):
            _prepare_with_payload(tmp_path, monkeypatch, payload)
    finally:
        held.release()
    plan = _prepare_with_payload(tmp_path, monkeypatch, payload)
    assert plan["version"] == "9.0.0"
    probe = self_update._UpdateLock(updates / "update.lock")
    assert not probe.acquire()
    assert plan["runner"] == updates / "runner-python"
    assert plan["script"] == plan["runner"] / "apply_update.py"
    assert plan["python"] == plan["runner"] / "python.exe"
    self_update.abort_update(plan, tmp_path / "install")
    assert probe.acquire()
    probe.release()
    assert not plan["staged"].exists()
    assert not plan["runner"].exists()


def test_prepare_update_copies_flat_runner_and_isolates_old_install(tmp_path, monkeypatch):
    source = _release_tree(tmp_path / "src", "9.0.0", "new")
    payload = _zip_tree(source)
    install = tmp_path / "install"
    (install / "python" / "Lib").mkdir(parents=True)
    (install / "python" / "site-packages").mkdir(parents=True)
    (install / "python" / "__pycache__").mkdir(parents=True)
    (install / "python" / "python.exe").write_text("fake")
    (install / "python" / "Lib" / "removed.py").write_text("no")
    (install / "python" / "site-packages" / "removed.py").write_text("no")
    (install / "python" / "__pycache__" / "removed.pyc").write_bytes(b"no")
    (install / "python" / "runtime.dll").write_bytes(b"dll")
    poison_marker = tmp_path / "poison-imported"
    poison = (
        "from pathlib import Path\n"
        f"Path({str(poison_marker)!r}).write_text('poison')\n"
        "raise RuntimeError('old install module imported')\n"
    )
    (install / "scripts").mkdir()
    (install / "scripts" / "release_policy.py").write_text(poison)
    (install / "scripts" / "release_overlay.py").write_text(poison)
    plan = _prepare_with_payload(tmp_path, monkeypatch, payload, install=install)
    runner = plan["runner"]
    for name in (
        "apply_update.py",
        "release_overlay.py",
        "release_policy.py",
        "local_lifecycle.py",
        "python.exe",
        "runtime.dll",
    ):
        assert (runner / name).is_file(), name
    assert not (runner / "Lib").exists()
    assert not (runner / "site-packages").exists()
    assert not (runner / "__pycache__").exists()
    assert not poison_marker.exists()
    self_update.abort_update(plan, install)


def test_error_messages_do_not_expose_paths_or_urls(tmp_path, monkeypatch):
    secret_path = tmp_path / "private-local-path"
    private_url = "https://private.invalid/secret/release.zip?token=abc"
    install = tmp_path / "install"
    (install / "python").mkdir(parents=True)
    (install / "python" / "python.exe").write_text("old")
    release = {
        "tag_name": "v9.0.0",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://github.com/x/y/{name}",
            }
            for name in (
                self_update.WINDOWS_ASSET,
                self_update.WINDOWS_ASSET + ".sha256",
            )
        ],
    }

    def failing_download(url, target, limit):
        raise RuntimeError(f"GET {private_url} failed at {secret_path}")

    monkeypatch.setattr(self_update, "_download", failing_download)
    with pytest.raises(self_update.SelfUpdateError) as caught:
        self_update.prepare_update(release, install, tmp_path / "updates")
    message = str(caught.value)
    assert "准备更新失败" in message
    assert str(tmp_path) not in message
    assert "private.invalid" not in message
    assert "https://" not in message
    assert "token=abc" not in message

    with pytest.raises(self_update.SelfUpdateError) as caught:
        self_update._validate_download_url(private_url)
    assert "private.invalid" not in str(caught.value)
    assert "https://" not in str(caught.value)

    with pytest.raises(self_update.SelfUpdateError) as caught:
        self_update._version(private_url)
    assert "private.invalid" not in str(caught.value)
    assert "https://" not in str(caught.value)

    plan = _manual_plan(tmp_path / "launch")

    def failing_popen(*_args, **_kwargs):
        raise OSError(f"spawn failed: {secret_path} {private_url}")

    monkeypatch.setattr(self_update.subprocess, "Popen", failing_popen)
    with pytest.raises(self_update.SelfUpdateError) as caught:
        self_update.launch_updater(plan, root=tmp_path / "launch", ready_timeout=1)
    message = str(caught.value)
    assert "启动更新器失败" in message
    assert str(tmp_path) not in message
    assert "private.invalid" not in message
    assert "https://" not in message


# ---------------------------------------------------------------------------
# Updater launch, pending marker and ready handshake


class _FakeProcess:
    def __init__(self, pid=4242, exit_code=None, on_start=None):
        self.pid = pid
        self.returncode = exit_code
        self.terminated = False
        self.killed = False
        self.waited = []
        self._on_start = on_start

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 1

    def kill(self):
        self.killed = True
        self.returncode = 1

    def wait(self, timeout=None):
        self.waited.append(timeout)
        return self.returncode


def _manual_plan(root: Path, *, version="9.0.0"):
    updates = root / ".system_generated" / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    staged = updates / f"staged-{version}"
    staged.mkdir()
    (staged / "main.py").write_text("# new\n")
    runner = updates / "runner-python"
    runner.mkdir()
    (runner / "python.exe").write_text("fake")
    (runner / "apply_update.py").write_text("# updater\n")
    lock = self_update._UpdateLock(updates / "update.lock")
    assert lock.acquire()
    return {
        "version": version,
        "staged": staged,
        "script": runner / "apply_update.py",
        "python": runner / "python.exe",
        "runner": runner,
        "updates_dir": updates,
        "_lock": lock,
    }


def _ready_during_spawn(root: Path, stage="locked", source_mode="browser"):
    def on_start(proc, command, kwargs):
        ready = self_update.ready_path(root)
        ready.parent.mkdir(parents=True, exist_ok=True)
        ready.write_text(
            json.dumps(
                {
                    "v": 1,
                    "stage": stage,
                    "pid": proc.pid,
                    "source_mode": source_mode,
                    "version": "9.0.0",
                }
            ),
            encoding="utf-8",
        )

    return on_start


def test_launch_updater_browser_marker_flags_and_handshake(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    (root / "QSmith Studio.exe").write_text("exe")
    (root / "启动QSmith Studio.bat").write_text("bat")
    plan = _manual_plan(root)
    inner_lock = plan["_lock"]
    marker_path = self_update.pending_restart_path(root)
    ready_file = self_update.ready_path(root)
    calls = []
    marker_seen = {}
    events = {}

    class _ReleaseWritesLocked:
        def release(self):
            inner_lock.release()
            events["marker_at_lock_release"] = marker_path.is_file()
            ready_file.write_text(
                json.dumps(
                    {
                        "v": 1,
                        "stage": "locked",
                        "pid": 4242,
                        "source_mode": "browser",
                        "version": "9.0.0",
                    }
                ),
                encoding="utf-8",
            )

    plan["_lock"] = _ReleaseWritesLocked()

    def fake_popen(command, **kwargs):
        events["marker_at_popen"] = marker_path.is_file()
        proc = _FakeProcess()
        calls.append((command, kwargs, proc))
        ready_file.parent.mkdir(parents=True, exist_ok=True)
        ready_file.write_text(
            json.dumps(
                {
                    "v": 1,
                    "stage": "started",
                    "pid": proc.pid,
                    "source_mode": "browser",
                    "version": "9.0.0",
                }
            ),
            encoding="utf-8",
        )
        return proc

    monkeypatch.setattr(self_update.subprocess, "Popen", fake_popen)
    monkeypatch.delenv("QSMITH_DESKTOP", raising=False)
    monkeypatch.delenv("QSMITH_DESKTOP_MODE", raising=False)
    monkeypatch.setenv("QSMITH_UPDATER_NO_DIALOG", "1")
    monkeypatch.setenv("QSMITH_NO_DIALOG", "1")
    monkeypatch.setenv("qsmith_no_dialog", "1")
    monkeypatch.setenv("QSMITH_TEST_SENTINEL", "keep")
    result = self_update.launch_updater(
        plan, root=root, wait_pid=777, ready_timeout=1
    )
    assert result["ready"] is True
    assert result["updater_pid"] == 4242
    assert result["source_mode"] == "browser"
    assert result["desktop"] is False
    assert "_lock" not in result
    command, kwargs, _proc = calls[0]
    assert command[:4] == [
        str(plan["python"]),
        "-B",
        str(plan["script"]),
        "--root",
    ]
    assert "--staged" in command and str(plan["staged"]) in command
    assert command[command.index("--wait-pid") + 1] == "777"
    assert command[command.index("--source") + 1] == "browser"
    assert "--desktop" not in command
    expected_flags = getattr(self_update.subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        self_update.subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    assert kwargs["creationflags"] == expected_flags
    assert "CREATE_BREAKAWAY_FROM_JOB" not in repr(kwargs)
    assert kwargs["cwd"] == str(plan["runner"])
    assert kwargs["close_fds"] is True
    assert kwargs["stdin"] == self_update.subprocess.DEVNULL
    assert kwargs["stdout"] == self_update.subprocess.DEVNULL
    assert kwargs["stderr"] == self_update.subprocess.DEVNULL
    assert isinstance(kwargs["env"], dict)
    child_env = kwargs["env"]
    for key in child_env:
        assert key.upper() not in {
            "QSMITH_UPDATER_NO_DIALOG",
            "QSMITH_NO_DIALOG",
        }, key
    assert child_env["QSMITH_TEST_SENTINEL"] == "keep"
    assert os.environ["QSMITH_UPDATER_NO_DIALOG"] == "1"
    assert events["marker_at_popen"] is False
    assert events["marker_at_lock_release"] is False
    marker = marker_path.read_text(encoding="utf-8")
    marker_seen.update(json.loads(marker))
    assert marker_seen["source_mode"] == "browser"
    assert marker_seen["target"] == "启动QSmith Studio.bat"
    assert marker_seen["desktop"] is False
    assert marker_seen["version"] == "9.0.0"
    assert marker_seen["pid"] == os.getpid()
    assert "timestamp" in marker_seen
    assert "token" not in json.dumps(marker_seen).lower()
    probe = self_update._UpdateLock(plan["updates_dir"] / "update.lock")
    assert probe.acquire()
    probe.release()


def test_apply_update_route_honors_explicit_source_header(monkeypatch):
    from qsmith.app.routes import runtime as runtime_routes
    from qsmith.runtime import update_source

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"tag_name": "v9.9.9"}

    monkeypatch.setattr(runtime_routes, "robust_request_get", lambda *a, **k: FakeResponse())
    monkeypatch.setattr(
        update_source,
        "get_update_source",
        lambda **k: {"enabled": True, "api_url": "https://example.invalid/releases/latest"},
    )
    monkeypatch.setattr(self_update, "update_capability", lambda: {"supported": True, "reason": ""})
    monkeypatch.setattr(
        self_update, "prepare_update", lambda release: {"version": "9.9.9", "staged": "x"}
    )
    calls = []
    monkeypatch.setattr(
        self_update, "launch_updater", lambda plan, **kw: calls.append(kw)
    )
    shutdowns = []
    monkeypatch.setattr(
        runtime_routes,
        "shutdown_server",
        lambda launch_id: shutdowns.append(launch_id),
    )
    monkeypatch.setattr(runtime_routes._core, "SERVER_INSTANCE_ID", "inst-1")

    result = runtime_routes.apply_version_update("inst-1", "desktop")
    assert result["restarting"] is True
    assert calls[-1] == {"source": "desktop"}
    runtime_routes.apply_version_update("inst-1", "browser")
    assert calls[-1] == {"source": "browser"}
    runtime_routes.apply_version_update("inst-1", "bogus")
    assert calls[-1] == {"source": None}
    assert shutdowns == ["inst-1", "inst-1", "inst-1"]


def test_launch_updater_marker_waits_until_locked_stage(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    (root / "启动QSmith Studio.bat").write_text("bat")
    plan = _manual_plan(root)
    marker_path = self_update.pending_restart_path(root)
    observed = []

    def fake_popen(command, **kwargs):
        proc = _FakeProcess()
        ready_file = self_update.ready_path(root)
        ready_file.parent.mkdir(parents=True, exist_ok=True)
        ready_file.write_text(
            json.dumps({"v": 1, "stage": "started", "pid": proc.pid}),
            encoding="utf-8",
        )
        observed.append((marker_path.is_file(), ready_file.exists()))
        return proc

    monkeypatch.setattr(self_update.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(self_update, "READY_POLL_INTERVAL", 0.01)
    with pytest.raises(self_update.SelfUpdateError, match="准备就绪超时"):
        self_update.launch_updater(plan, root=root, ready_timeout=0.05)
    assert observed and observed[0][0] is False
    assert not marker_path.exists()


def test_launch_updater_desktop_env_and_breakaway_flag(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    (root / "QSmith Studio.exe").write_text("exe")
    (root / "启动QSmith Studio.bat").write_text("bat")
    plan = _manual_plan(root)
    calls = []

    def fake_popen(command, **kwargs):
        assert not self_update.pending_restart_path(root).exists()
        proc = _FakeProcess()
        calls.append((command, kwargs, proc))
        _ready_during_spawn(root, source_mode="desktop")(proc, command, kwargs)
        return proc

    monkeypatch.setattr(self_update.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("QSMITH_DESKTOP", "1")
    result = self_update.launch_updater(plan, root=root, ready_timeout=1)
    assert result["source_mode"] == "desktop"
    assert result["desktop"] is True
    command, kwargs, _proc = calls[0]
    assert command[command.index("--source") + 1] == "desktop"
    assert "--desktop" in command
    expected_flags = (
        getattr(self_update.subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(self_update.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(self_update.subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    )
    assert kwargs["creationflags"] == expected_flags
    marker = json.loads(
        self_update.pending_restart_path(root).read_text(encoding="utf-8")
    )
    assert marker["source_mode"] == "desktop"
    assert marker["target"] == "QSmith Studio.exe"
    assert marker["desktop"] is True


def test_launch_updater_timeout_cleans_process_marker_and_lock(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    plan = _manual_plan(root)
    proc = _FakeProcess()
    monkeypatch.setattr(
        self_update.subprocess, "Popen", lambda *_a, **_k: proc
    )
    monkeypatch.setattr(self_update, "READY_POLL_INTERVAL", 0.01)
    with pytest.raises(self_update.SelfUpdateError, match="准备就绪超时"):
        self_update.launch_updater(plan, root=root, ready_timeout=0.05)
    assert proc.terminated or proc.killed
    assert not self_update.pending_restart_path(root).exists()
    assert not self_update.ready_path(root).exists()
    assert not plan["staged"].exists()
    assert not plan["runner"].exists()
    assert "_lock" not in plan
    probe = self_update._UpdateLock(plan["updates_dir"] / "update.lock")
    assert probe.acquire()
    probe.release()


def test_launch_updater_early_exit_and_spawn_failure_clean_up(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    plan = _manual_plan(root)
    proc = _FakeProcess(exit_code=3)
    monkeypatch.setattr(self_update.subprocess, "Popen", lambda *_a, **_k: proc)
    with pytest.raises(self_update.SelfUpdateError, match="提前退出"):
        self_update.launch_updater(plan, root=root, ready_timeout=1)
    assert "_lock" not in plan
    assert not self_update.pending_restart_path(root).exists()
    assert not plan["staged"].exists()
    assert not plan["runner"].exists()
    probe = self_update._UpdateLock(plan["updates_dir"] / "update.lock")
    assert probe.acquire()
    probe.release()

    plan = _manual_plan(root)

    def failing_popen(*_args, **_kwargs):
        raise OSError("cannot start")

    monkeypatch.setattr(self_update.subprocess, "Popen", failing_popen)
    with pytest.raises(self_update.SelfUpdateError, match="启动更新器失败"):
        self_update.launch_updater(plan, root=root, ready_timeout=1)
    assert "_lock" not in plan
    assert not self_update.pending_restart_path(root).exists()
    assert not plan["staged"].exists()
    assert not plan["runner"].exists()
    probe = self_update._UpdateLock(plan["updates_dir"] / "update.lock")
    assert probe.acquire()
    probe.release()


def test_prepare_update_emits_download_and_stage_progress(tmp_path, monkeypatch):
    source = _release_tree(tmp_path / "src", "9.0.0", "new")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for path in source.rglob("*"):
            if path.is_file():
                bundle.write(path, path.relative_to(source).as_posix())
    payload = buffer.getvalue()
    sha_bytes = (hashlib.sha256(payload).hexdigest() + "  x.zip\n").encode()
    mid = max(1, len(payload) // 2)

    def fake_get(url, **kwargs):
        if url.endswith(".sha256"):
            return _FakeResponse(
                200,
                url=url,
                headers={"Content-Length": str(len(sha_bytes))},
                chunks=[sha_bytes],
            )
        return _FakeResponse(
            200,
            url=url,
            headers={"Content-Length": str(len(payload))},
            chunks=[payload[:mid], payload[mid:]],
        )

    _install_fake_get(monkeypatch, fake_get)
    install = tmp_path / "install"
    (install / "python").mkdir(parents=True)
    (install / "python" / "python.exe").write_text("old")
    release = {
        "tag_name": "v9.0.0",
        "assets": [
            {
                "name": self_update.WINDOWS_ASSET,
                "size": len(payload),
                "browser_download_url": f"https://github.com/x/y/{self_update.WINDOWS_ASSET}",
            },
            {
                "name": self_update.WINDOWS_ASSET + ".sha256",
                "size": len(sha_bytes),
                "browser_download_url": f"https://github.com/x/y/{self_update.WINDOWS_ASSET}.sha256",
            },
        ],
    }
    events = []
    plan = self_update.prepare_update(
        release,
        install,
        tmp_path / "updates",
        progress_callback=events.append,
    )
    self_update.abort_update(plan, install)

    stages = [e["stage"] for e in events]
    assert stages[0] == "fetching_checksum"
    assert "downloading" in stages
    assert "verifying_checksum" in stages
    assert "extracting" in stages
    assert stages[-1] == "preparing_updater"
    assert (
        stages.index("fetching_checksum")
        < stages.index("downloading")
        < stages.index("verifying_checksum")
        < stages.index("extracting")
        < stages.index("preparing_updater")
    )
    dl_events = [e for e in events if e["stage"] == "downloading"]
    assert dl_events[0]["downloaded_bytes"] == 0
    assert dl_events[0]["total_bytes"] == len(payload)
    assert dl_events[-1]["downloaded_bytes"] == len(payload)
    assert dl_events[-1]["total_bytes"] == len(payload)
    assert dl_events[-1]["percent"] == 100.0
    assert "speed_bps" in dl_events[-1]
    assert all(e["version"] == "9.0.0" for e in events)


def test_apply_update_async_reports_progress_status_and_errors(monkeypatch):
    import threading
    import time
    from qsmith.app.routes import runtime as runtime_routes
    from qsmith.runtime import update_source

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"tag_name": "v9.9.9"}

    monkeypatch.setattr(runtime_routes, "robust_request_get", lambda *a, **k: FakeResponse())
    monkeypatch.setattr(
        update_source,
        "get_update_source",
        lambda **k: {"enabled": True, "api_url": "https://example.invalid/releases/latest"},
    )
    monkeypatch.setattr(self_update, "update_capability", lambda: {"supported": True, "reason": ""})
    monkeypatch.setattr(runtime_routes._core, "SERVER_INSTANCE_ID", "inst-async")
    monkeypatch.setattr(runtime_routes._core.time, "sleep", lambda _s: None)
    shutdowns = []
    monkeypatch.setattr(
        runtime_routes,
        "shutdown_server",
        lambda launch_id: shutdowns.append(launch_id),
    )
    monkeypatch.setattr(self_update, "launch_updater", lambda plan, **kw: None)

    entered = threading.Event()
    proceed = threading.Event()

    def fake_prepare_success(release, progress_callback=None):
        assert progress_callback is not None
        progress_callback(
            {
                "stage": "downloading",
                "stage_label": "正在下载更新包...",
                "version": "9.9.9",
                "downloaded_bytes": 50,
                "total_bytes": 100,
                "percent": 50.0,
                "speed_bps": 2048.0,
                "eta_seconds": 1,
            }
        )
        entered.set()
        assert proceed.wait(timeout=5)
        return {"version": "9.9.9", "staged": "x"}

    try:
        runtime_routes._set_update_progress(**runtime_routes._default_update_progress())
        monkeypatch.setattr(self_update, "prepare_update", fake_prepare_success)

        resp = runtime_routes.apply_version_update("inst-async", "desktop", "1")
        assert resp.status_code == 202
        body = json.loads(resp.body.decode("utf-8"))
        assert body["status"] == "started"
        assert body["active"] is True

        assert entered.wait(timeout=5)
        mid = runtime_routes.get_update_status()
        assert mid["active"] is True
        assert mid["status"] == "running"
        assert mid["stage"] == "downloading"
        assert mid["percent"] == 50.0
        assert mid["speed_bps"] == 2048.0
        assert mid["downloaded_bytes"] == 50
        assert mid["total_bytes"] == 100
        serialized = json.dumps(mid, ensure_ascii=False).lower()
        assert "http://" not in serialized and "https://" not in serialized
        assert "c:\\" not in serialized and "d:\\" not in serialized

        proceed.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            cur = runtime_routes.get_update_status()
            if cur["status"] == "restarting":
                break
            time.sleep(0.02)
        done = runtime_routes.get_update_status()
        assert done["active"] is False
        assert done["status"] == "restarting"
        assert done["percent"] == 100.0
        assert done["restarting"] is True
        assert shutdowns == ["inst-async"]

        # Error path surfaces sanitized SelfUpdateError message
        def fake_prepare_fail(release, progress_callback=None):
            raise self_update.SelfUpdateError("模拟下载失败")

        runtime_routes._set_update_progress(**runtime_routes._default_update_progress())
        monkeypatch.setattr(self_update, "prepare_update", fake_prepare_fail)
        err_resp = runtime_routes.apply_version_update("inst-async", "desktop", "1")
        assert err_resp.status_code == 202
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            cur = runtime_routes.get_update_status()
            if cur["status"] == "error":
                break
            time.sleep(0.02)
        failed = runtime_routes.get_update_status()
        assert failed["active"] is False
        assert failed["status"] == "error"
        assert "模拟下载失败" in failed["message"]
    finally:
        runtime_routes._set_update_progress(**runtime_routes._default_update_progress())
