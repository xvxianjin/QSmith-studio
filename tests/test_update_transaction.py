"""Update transaction: backups, rollback, recovery, locks and restart entry.

All trees are synthetic under ``tmp_path``.  No application, dialog or real
data directory is touched.
"""
from __future__ import annotations

import builtins
import hashlib
import json
import os
from pathlib import Path

import pytest

from qsmith.runtime import release_policy
from scripts import apply_update, release_overlay

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = list(release_policy.PROTECTED_DATA_PATHS)


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    path.write_bytes(data)
    return path


def _build_release(
    root: Path,
    version: str,
    marker: str,
    *,
    extra: dict[str, str] | None = None,
) -> Path:
    files: dict[str, str] = {
        "main.py": f"# {marker}\n",
        "static/index.html": "<!doctype html><title>QSmith</title>\n",
        "scripts/release_overlay.py": (
            ROOT / "scripts" / "release_overlay.py"
        ).read_text(encoding="utf-8"),
        "scripts/apply_update.py": (
            ROOT / "scripts" / "apply_update.py"
        ).read_text(encoding="utf-8"),
        "qsmith/runtime/release_policy.py": (
            ROOT / "qsmith" / "runtime" / "release_policy.py"
        ).read_text(encoding="utf-8"),
        "scripts/windows_launcher.py": "# launcher\n",
        "QSmith Studio.exe": "fake desktop host",
        "启动QSmith Studio.bat": "@echo off\r\n",
        "python/python.exe": "fake",
        "python/python310.zip": "fake stdlib archive",
    }
    for relative in (
        "scripts/desktop_service.py",
        "scripts/local_launcher.py",
    ):
        source = ROOT.joinpath(*relative.split("/"))
        files[relative] = (
            source.read_text(encoding="utf-8")
            if source.is_file()
            else f"# {relative}\n"
        )
    for desktop_file in (
        "desktop-runtime/Microsoft.Web.WebView2.Core.dll",
        "desktop-runtime/Microsoft.Web.WebView2.WinForms.dll",
        "desktop-runtime/WebView2Loader.dll",
        "desktop-runtime/WEBVIEW2-LICENSE.txt",
        "desktop-runtime/WEBVIEW2-NOTICE.txt",
    ):
        files[desktop_file] = f"desktop: {desktop_file}\n"
    lifecycle = ROOT / "scripts" / "local_lifecycle.py"
    files["scripts/local_lifecycle.py"] = (
        lifecycle.read_text(encoding="utf-8")
        if lifecycle.is_file()
        else "# lifecycle\n"
    )
    files.update(extra or {})
    entries = []
    for name, content in files.items():
        target = _write(root / name, content)
        entries.append(
            {
                "path": name,
                "size": target.stat().st_size,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            }
        )
    host_files = {
        entry["path"]: entry["sha256"]
        for entry in entries
        if entry["path"] == "QSmith Studio.exe"
        or entry["path"].startswith("desktop-runtime/")
    }
    manifest = {
        "app_version": version,
        "platform": "windows-x64",
        "schema_version": 1,
        "files": sorted(entries, key=lambda entry: entry["path"]),
        "desktop": {
            "build_config_sha256": "3" * 64,
            "host_files": host_files,
            "host_version": "1.0.0",
            "ipc_protocol_version": 1,
        },
        "overlay": {
            "schema_version": 1,
            "managed_roots": [
                "main.py",
                "scripts",
                "static",
                "python",
                "qsmith",
                "启动QSmith Studio.bat",
                "QSmith Studio.exe",
                "desktop-runtime",
            ],
            "protected_paths": PROTECTED,
        },
    }
    (root / "RELEASE-MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return root


def _make_pair(tmp_path: Path, new_extra: dict[str, str] | None = None):
    install = _build_release(
        tmp_path / "install",
        "1.0.0",
        "old",
        extra={
            "qsmith/obsolete.py": "old obsolete\n",
            "qsmith/legacy.py": "old legacy\n",
        },
    )
    staged = _build_release(
        tmp_path / "updates" / "staged-9.0.0",
        "9.0.0",
        "new",
        extra={"qsmith/new-only.py": "new only\n", **(new_extra or {})},
    )
    return install, staged


def _seed_overlay_state(install: Path) -> tuple[bytes, bytes]:
    release_overlay.apply_release_overlay(install, "windows-x64")
    state_dir = install / ".system_generated"
    manifest = (state_dir / release_overlay.INSTALLED_MANIFEST_NAME).read_bytes()
    digest = (state_dir / release_overlay.INSTALLED_DIGEST_NAME).read_bytes()
    return manifest, digest


def _logger(root: Path):
    return apply_update.UpdateLogger(
        apply_update.update_log_path(root),
        apply_update._load_redaction_secrets(root),
    )


def _state(root: Path) -> dict:
    return json.loads(apply_update.state_path(root).read_text(encoding="utf-8"))


def _seed_active_state(
    root: Path,
    *,
    backup_id: str = "a" * 32,
    replaced: list[str] | None = None,
    created: list[str] | None = None,
    deleted: list[str] | None = None,
    links: dict | None = None,
    phase: str = "replacing",
    include_backup: bool = True,
    overlay_state: dict | None = None,
) -> tuple[dict, Path]:
    state_dir = root / ".system_generated"
    backup_relative = f".system_generated/updates/backups/{backup_id}"
    backup_dir = root / backup_relative
    if include_backup:
        backup_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "schema_version": 1,
        "transaction_id": backup_id,
        "phase": phase,
        "backup": backup_relative,
        "staged": str(root.parent / "updates" / "staged-9.0.0"),
        "source": "browser",
        "version_to": "9.0.0",
        "version_from": "1.0.0",
        "replaced": replaced or [],
        "created": created or [],
        "deleted": deleted or [],
        "links": links or {},
        "started_at": "2025-01-01T00:00:00+00:00",
    }
    if overlay_state is not None:
        state["overlay_state"] = overlay_state
    (state_dir / "updates").mkdir(parents=True, exist_ok=True)
    _write(apply_update.state_path(root), json.dumps(state, ensure_ascii=False))
    return state, backup_dir


def test_apply_replaces_files_backs_up_and_records_stages(tmp_path):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    # User data and untracked runtime files must survive (unless runtime-owned).
    _write(install / ".env", "KEY=secret\n")
    _write(install / "qsmith.db", b"db")
    _write(install / "static/uploads/picture.png", b"upload")
    _write(install / "python/user-extra.txt", "runtime extra\n")
    _write(install / ".system_generated/local_token", "token-12345678")
    ready_file = apply_update.ready_path(install)
    events: list[tuple[str, dict]] = []

    def hook(stage, context):
        events.append((stage, dict(context)))

    log = _logger(install)
    result = apply_update.apply(
        install,
        staged,
        log,
        source="browser",
        failure_hook=hook,
        ready_file=ready_file,
        wait_timeout=5,
        lock_timeout=5,
    )
    assert result["status"] == "updated"
    assert result["version"] == "9.0.0"
    assert (install / "main.py").read_text(encoding="utf-8") == "# new\n"
    assert (install / "qsmith/new-only.py").read_text(encoding="utf-8") == "new only\n"
    assert not (install / "qsmith/obsolete.py").exists()
    assert not (install / "qsmith/legacy.py").exists()
    assert not (install / "python/user-extra.txt").exists()
    assert (install / ".env").read_text(encoding="utf-8") == "KEY=secret\n"
    assert (install / "qsmith.db").read_bytes() == b"db"
    assert (install / "static/uploads/picture.png").read_bytes() == b"upload"
    assert (install / ".system_generated/local_token").read_text(
        encoding="utf-8"
    ) == "token-12345678"
    manifest = json.loads(
        (install / "RELEASE-MANIFEST.json").read_text(encoding="utf-8")
    )
    assert manifest["app_version"] == "9.0.0"
    state = _state(install)
    assert state["phase"] == "committed"
    assert state["version_to"] == "9.0.0"
    assert state["transaction_id"] in result["backup"]
    assert set(state["deleted"]) >= {"qsmith/obsolete.py", "qsmith/legacy.py"}
    backup = Path(result["backup"])
    assert backup.is_dir()
    assert (backup / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert (backup / "qsmith/obsolete.py").read_text(encoding="utf-8") == "old obsolete\n"
    assert not staged.exists()
    ready = json.loads(ready_file.read_text(encoding="utf-8"))
    assert ready["stage"] == "locked" and ready["source_mode"] == "browser"
    stages = [stage for stage, _context in events]
    for expected in (
        "prepared",
        "backed-up",
        "replacing",
        "replaced",
        "verifying",
        "deleting",
        "deleted",
        "verified",
        "committing",
    ):
        assert expected in stages
    assert stages.index("prepared") < stages.index("backed-up") < stages.index("replacing")
    replacing = [c for s, c in events if s == "replacing"]
    assert replacing[-1]["kind"] == "manifest"
    assert any(c["path"] == "qsmith/obsolete.py" for s, c in events if s == "deleting")


@pytest.mark.parametrize(
    "failure_stage",
    [
        "prepared",
        "backed-up",
        "replacing",
        "replaced",
        "verifying",
        "deleting",
        "deleted",
        "verified",
        "committing",
    ],
)
def test_apply_rolls_back_on_each_failure_stage(tmp_path, failure_stage):
    install, staged = _make_pair(tmp_path)
    old_manifest, old_digest = _seed_overlay_state(install)
    _write(install / "python/user-extra.txt", "runtime extra\n")
    _write(install / ".env", "KEEP=1\n")

    def hook(stage, _context):
        if stage == failure_stage:
            raise RuntimeError(f"boom-{failure_stage}")

    log = _logger(install)
    with pytest.raises(RuntimeError, match=f"boom-{failure_stage}") as caught:
        apply_update.apply(
            install,
            staged,
            log,
            failure_hook=hook,
            wait_timeout=5,
            lock_timeout=5,
        )
    assert getattr(caught.value, "_qsmith_rollback_ok", False) is True
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert (install / "qsmith/obsolete.py").exists()
    assert (install / "qsmith/legacy.py").exists()
    assert not (install / "qsmith/new-only.py").exists()
    assert (install / "python/user-extra.txt").read_text(
        encoding="utf-8"
    ) == "runtime extra\n"
    assert (install / ".env").read_text(encoding="utf-8") == "KEEP=1\n"
    state = _state(install)
    assert state["phase"] == "failed"
    assert state["rolled_back"] is True
    assert f"boom-{failure_stage}" in state["error"]
    assert Path(state["backup"]).parts[:3] == (
        ".system_generated",
        "updates",
        "backups",
    )
    assert (install / state["backup"]).is_dir()
    assert (
        install / ".system_generated" / release_overlay.INSTALLED_MANIFEST_NAME
    ).read_bytes() == old_manifest
    assert (
        install / ".system_generated" / release_overlay.INSTALLED_DIGEST_NAME
    ).read_bytes() == old_digest
    assert apply_update._state_active(state) is False


def test_rollback_failure_keeps_backup_then_recover_restores(tmp_path):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)

    def hook(stage, _context):
        if stage == "verifying":
            raise RuntimeError("copy failed")
        if stage == "rollback":
            raise RuntimeError("rollback failed")

    log = _logger(install)
    with pytest.raises(apply_update.UpdateRollbackError) as caught:
        apply_update.apply(
            install,
            staged,
            log,
            failure_hook=hook,
            wait_timeout=5,
            lock_timeout=5,
        )
    backup = "备份已保留"
    assert backup in str(caught.value)
    state = _state(install)
    assert state["phase"] == "failed"
    assert state["rolled_back"] is False
    assert "rollback failed" in state["rollback_error"]
    assert apply_update._state_active(state) is True
    backup_dir = install / state["backup"]
    assert backup_dir.is_dir()
    assert (backup_dir / "main.py").read_text(encoding="utf-8") == "# old\n"
    # The partially replaced file is still new because rollback failed.
    assert (install / "main.py").read_text(encoding="utf-8") == "# new\n"

    result = apply_update.recover(install, _logger(install), wait_timeout=5, lock_timeout=5)
    assert result["status"] == "recovered"
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert (install / "qsmith/obsolete.py").exists()
    assert not (install / "qsmith/new-only.py").exists()
    recovered = _state(install)
    assert recovered["phase"] == "failed"
    assert recovered["rolled_back"] is True
    assert recovered["recovered_at"]
    assert backup_dir.is_dir()


def test_apply_recovers_active_transaction_before_starting_new_one(tmp_path):
    install, staged = _make_pair(tmp_path)
    state, backup_dir = _seed_active_state(
        install,
        replaced=["main.py"],
        created=["stray.py"],
    )
    _write(backup_dir / "main.py", "# old\n")
    _write(install / "main.py", "# partially replaced\n")
    _write(install / "stray.py", "stray")
    old_id = state["transaction_id"]
    log = _logger(install)
    result = apply_update.apply(
        install, staged, log, wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "updated"
    assert result["transaction_id"] != old_id
    assert (install / "main.py").read_text(encoding="utf-8") == "# new\n"
    assert not (install / "stray.py").exists()
    final_state = _state(install)
    assert final_state["phase"] == "committed"
    assert final_state["transaction_id"] == result["transaction_id"]
    assert not (
        install / ".system_generated" / "updates" / "backups" / old_id
    ).exists()


def test_update_lock_busy_rejects_without_touching_install(tmp_path):
    install, staged = _make_pair(tmp_path)
    lock_path = apply_update.updates_directory(install) / "update.lock"
    held = apply_update.HeldFileLock(lock_path)
    assert held.acquire()
    try:
        with pytest.raises(apply_update.UpdateError, match="等待更新锁超时"):
            apply_update.apply(
                install,
                staged,
                _logger(install),
                wait_timeout=0.1,
                lock_timeout=0.1,
            )
    finally:
        held.release()
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert not apply_update.state_path(install).exists()


def test_runtime_lock_busy_rejects_and_releases_update_lock(tmp_path):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    runtime_lock = install / ".system_generated" / "runtime.lock"
    held = apply_update.HeldFileLock(runtime_lock)
    assert held.acquire()
    try:
        with pytest.raises(apply_update.UpdateError, match="runtime.lock"):
            apply_update.apply(
                install,
                staged,
                _logger(install),
                wait_timeout=0.1,
                lock_timeout=0.1,
            )
    finally:
        held.release()
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert not apply_update.state_path(install).exists()
    probe = apply_update.HeldFileLock(
        apply_update.updates_directory(install) / "update.lock"
    )
    assert probe.acquire()
    probe.release()
    result = apply_update.apply(
        install, staged, _logger(install), wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "updated"


def test_wait_for_pid_exit_timeout(tmp_path):
    calls = []

    def always_alive(pid):
        calls.append(pid)
        return True

    original = apply_update.pid_alive
    apply_update.pid_alive = always_alive
    try:
        with pytest.raises(apply_update.UpdateError, match="等待题库服务关闭超时"):
            apply_update._wait_for_pid_exit(1234, 0.05, lambda _message: None)
    finally:
        apply_update.pid_alive = original
    assert calls


def test_desktop_state_and_lock_are_waited_for(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    state_path = install / ".system_generated" / "desktop-state.json"
    _write(state_path, json.dumps({"pid": 4321, "root": str(install)}))
    monkeypatch.setattr(apply_update, "pid_alive", lambda pid: pid == 4321)
    with pytest.raises(apply_update.UpdateError, match="桌面应用退出超时"):
        apply_update.apply(
            install,
            staged,
            _logger(install),
            wait_timeout=0.15,
            lock_timeout=0.15,
        )
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert not apply_update.state_path(install).exists()

    monkeypatch.setattr(apply_update, "pid_alive", lambda _pid: False)
    # A stale state file whose PID is gone must not block the update.
    result = apply_update.apply(
        install, staged, _logger(install), wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "updated"


def test_desktop_lock_busy_times_out(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    lock_path = install / ".system_generated" / "desktop.lock"
    held = apply_update.HeldFileLock(lock_path)
    assert held.acquire()
    monkeypatch.setattr(apply_update, "pid_alive", lambda _pid: False)
    try:
        with pytest.raises(apply_update.UpdateError, match="桌面应用退出超时"):
            apply_update.apply(
                install,
                staged,
                _logger(install),
                wait_timeout=0.15,
                lock_timeout=0.15,
            )
    finally:
        held.release()
    result = apply_update.apply(
        install, staged, _logger(install), wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "updated"


def test_logs_and_state_redact_local_token_and_headers(tmp_path):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    token = "s3cr3t-token-abcdef123456"
    _write(install / ".system_generated/local_token", token)
    header_secret = "header-secret-987654321"

    def hook(stage, _context):
        if stage == "replacing":
            raise RuntimeError(
                f"failure X-Local-Token: {header_secret} and raw {token}"
            )

    log = _logger(install)
    try:
        apply_update.apply(
            install,
            staged,
            log,
            failure_hook=hook,
            wait_timeout=5,
            lock_timeout=5,
        )
    except RuntimeError:
        log.exception()
    else:
        raise AssertionError("update should have failed")
    log_text = apply_update.update_log_path(install).read_text(encoding="utf-8")
    state_text = apply_update.state_path(install).read_text(encoding="utf-8")
    for text in (log_text, state_text):
        assert token not in text
        assert header_secret not in text
        assert "[REDACTED]" in text


def test_recover_main_reports_missing_backup_without_input(tmp_path, monkeypatch):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    _seed_active_state(install, include_backup=False)
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "browser", "version": "9.0.0"}),
    )
    dialogs = []
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda message, root=None: dialogs.append(str(message)) or True,
    )
    monkeypatch.setattr(
        builtins,
        "input",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("input() must not be called")
        ),
    )
    code = apply_update.main(["--root", str(install), "--recover"])
    assert code == 1
    assert dialogs and "恢复失败" in dialogs[0]
    assert apply_update._state_active(_state(install)) is True
    assert not apply_update.pending_restart_path(install).exists()
    log_text = apply_update.update_log_path(install).read_text(encoding="utf-8")
    assert "恢复旧版本失败" in log_text


def test_recover_without_state_clears_pending_marker(tmp_path):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "browser", "version": "9.0.0"}),
    )
    result = apply_update.recover(
        install, _logger(install), wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "noop"
    assert not apply_update.pending_restart_path(install).exists()


def test_recover_no_dialog_flag_prints_sanitized_error_and_log_path(
    tmp_path, monkeypatch, capsys
):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    token = "recover-secret-token-123456"
    header_secret = "header-secret-abcdef987654"
    _write(install / ".system_generated/local_token", token)
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "browser", "version": "9.0.0"}),
    )

    def failing_recover(*_args, **_kwargs):
        raise RuntimeError(
            f"X-Local-Token: {header_secret} raw {token}"
        )

    monkeypatch.setattr(apply_update, "recover", failing_recover)
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("dialog must not open in --no-dialog mode")
        ),
    )
    code = apply_update.main(
        ["--root", str(install), "--recover", "--no-dialog"]
    )
    assert code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "更新恢复失败" in captured.err
    assert "详细日志：" in captured.err
    assert str(apply_update.update_log_path(install)) in captured.err
    assert token not in combined
    assert header_secret not in combined
    assert "[REDACTED]" in captured.err
    log_text = apply_update.update_log_path(install).read_text(encoding="utf-8")
    assert token not in log_text
    assert header_secret not in log_text
    assert not apply_update.pending_restart_path(install).exists()


def test_recover_env_silences_dialog_and_reports_failure(
    tmp_path, monkeypatch, capsys
):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    _seed_active_state(install, include_backup=False)
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "desktop", "version": "9.0.0"}),
    )
    monkeypatch.setenv("QSMITH_UPDATER_NO_DIALOG", "1")
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("dialog must not open with env suppression")
        ),
    )
    code = apply_update.main(["--root", str(install), "--recover"])
    assert code == 1
    captured = capsys.readouterr()
    assert "更新恢复失败" in captured.err
    assert "详细日志：" in captured.err
    assert apply_update._state_active(_state(install)) is True
    assert not apply_update.pending_restart_path(install).exists()


def test_recover_no_desktop_wait_ignores_held_desktop_lock(tmp_path):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    _seed_active_state(install, replaced=["main.py"], phase="replacing")
    state = _state(install)
    backup_dir = install / state["backup"]
    backup_dir.mkdir(parents=True, exist_ok=True)
    _write(backup_dir / "main.py", "# old\n")
    _write(install / "main.py", "# broken\n")
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "desktop", "version": "9.0.0"}),
    )
    held = apply_update.HeldFileLock(
        install / ".system_generated" / "desktop.lock"
    )
    assert held.acquire()
    try:
        with pytest.raises(apply_update.UpdateError, match="桌面应用退出超时"):
            apply_update.recover(
                install, _logger(install), wait_timeout=0.05, lock_timeout=0.05
            )
        result = apply_update.recover(
            install,
            _logger(install),
            wait_timeout=0.05,
            lock_timeout=0.05,
            wait_for_desktop=False,
        )
        assert result["status"] == "recovered"
    finally:
        held.release()
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert _state(install)["rolled_back"] is True


def test_recover_main_restores_and_clears_pending_marker(tmp_path, monkeypatch):
    install = _build_release(tmp_path / "install", "1.0.0", "old")
    _write(install / "qsmith/obsolete.py", "old obsolete\n")
    state, backup_dir = _seed_active_state(
        install,
        replaced=["main.py"],
        created=["new-only.py"],
        deleted=["qsmith/obsolete.py"],
    )
    _write(backup_dir / "main.py", "# old restored\n")
    _write(backup_dir / "qsmith/obsolete.py", "old obsolete\n")
    _write(install / "main.py", "# broken half update\n")
    _write(install / "new-only.py", "half-created")
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "browser", "version": "9.0.0"}),
    )
    dialogs = []
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda message, root=None: dialogs.append(str(message)) or True,
    )
    code = apply_update.main(["--root", str(install), "--recover"])
    assert code == 0
    assert not dialogs
    assert (install / "main.py").read_text(encoding="utf-8") == "# old restored\n"
    assert (install / "qsmith/obsolete.py").read_text(
        encoding="utf-8"
    ) == "old obsolete\n"
    assert not (install / "new-only.py").exists()
    assert not apply_update.pending_restart_path(install).exists()
    restored = _state(install)
    assert restored["rolled_back"] is True
    assert restored["recovered_at"]


def test_apply_backup_directories_are_unique_and_old_ones_pruned(tmp_path):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    first = apply_update.apply(
        install, staged, _logger(install), wait_timeout=5, lock_timeout=5
    )
    first_backup = Path(first["backup"])
    assert first_backup.is_dir()
    staged2 = _build_release(tmp_path / "updates" / "staged-10.0.0", "10.0.0", "newer")
    second = apply_update.apply(
        install, staged2, _logger(install), wait_timeout=5, lock_timeout=5
    )
    second_backup = Path(second["backup"])
    assert second_backup.is_dir()
    assert first_backup != second_backup
    assert first["transaction_id"] != second["transaction_id"]
    assert len(first["transaction_id"]) == 32
    assert not first_backup.exists()


def test_restart_entry_resolution_prefers_and_falls_back(tmp_path):
    root = tmp_path / "app"
    exe = _write(root / "QSmith Studio.exe", "exe")
    bat = _write(root / "启动QSmith Studio.bat", "bat")
    desktop = apply_update.resolve_restart_entry(root, "desktop")
    assert desktop.path == exe and desktop.kind == "exe"
    browser = apply_update.resolve_restart_entry(root, "browser")
    assert browser.path == bat and browser.kind == "bat"
    unspecified = apply_update.resolve_restart_entry(root, None)
    assert unspecified.path == exe
    (root / "QSmith Studio.exe").unlink()
    desktop_old = apply_update.resolve_restart_entry(root, "desktop")
    assert desktop_old.path == bat and desktop_old.kind == "bat"
    assert desktop_old.fallback_used is True
    (root / "启动QSmith Studio.bat").unlink()
    with pytest.raises(apply_update.UpdateError, match="找不到可启动"):
        apply_update.resolve_restart_entry(root, "desktop")
    # The lifecycle adapter returning exists=False must also fail closed.
    with apply_update._isolated_modules(
        ROOT / "scripts", None, None
    ) as modules:
        with pytest.raises(apply_update.UpdateError, match="找不到可启动"):
            apply_update.resolve_restart_entry(
                root, "desktop", modules=modules
            )


def test_launch_entry_uses_hidden_flags_and_no_pause(tmp_path, monkeypatch):
    root = tmp_path / "app"
    exe = _write(root / "QSmith Studio.exe", "exe")
    bat = _write(root / "启动QSmith Studio.bat", "bat")
    calls = []

    class FakeProcess:
        pid = 1234

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return FakeProcess()

    monkeypatch.setattr(apply_update.subprocess, "Popen", fake_popen)
    apply_update._launch_entry(root, "desktop", lambda _m: None)
    command, kwargs = calls[-1]
    assert command == [str(exe)]
    expected_flags = getattr(apply_update.subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        apply_update.subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    assert kwargs["creationflags"] == expected_flags
    assert "CREATE_NEW_CONSOLE" not in repr(kwargs)
    assert kwargs["env"]["QSMITH_NO_PAUSE"] == "1"
    assert kwargs["cwd"] == str(root)
    assert kwargs["close_fds"] is True

    apply_update._launch_entry(root, "browser", lambda _m: None)
    command, kwargs = calls[-1]
    assert command == [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(bat)]

    def failing_popen(*_args, **_kwargs):
        raise OSError("no")

    monkeypatch.setattr(apply_update.subprocess, "Popen", failing_popen)
    with pytest.raises(apply_update.UpdateError, match="无法重新启动"):
        apply_update._launch_entry(root, "browser", lambda _m: None)


def test_main_apply_success_cleans_markers_and_launches(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    _write(
        apply_update.pending_restart_path(install),
        json.dumps({"v": 1, "source_mode": "desktop", "version": "9.0.0"}),
    )
    launches = []
    dialogs = []
    monkeypatch.setattr(
        apply_update,
        "_launch_entry",
        lambda root, source, log, modules=None, entry=None: launches.append(
            (Path(root), source)
        ),
    )
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda message, root=None: dialogs.append(str(message)) or True,
    )
    code = apply_update.main(
        [
            "--root",
            str(install),
            "--staged",
            str(staged),
            "--source",
            "desktop",
        ]
    )
    assert code == 0
    assert launches == [(install.resolve(), "desktop")]
    assert not dialogs
    assert not apply_update.pending_restart_path(install).exists()
    assert not apply_update.ready_path(install).exists()
    assert _state(install)["phase"] == "committed"


def test_main_apply_failure_rolls_back_and_never_calls_input(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    _write(install / "python/user-extra.txt", "runtime extra\n")
    launches = []
    dialogs = []

    def failing_copy(*_args, **_kwargs):
        raise RuntimeError("copy exploded")

    monkeypatch.setattr(apply_update, "_copy_release_file", failing_copy)
    monkeypatch.setattr(
        apply_update,
        "_launch_entry",
        lambda root, source, log, modules=None, entry=None: launches.append(
            (Path(root), source)
        ),
    )
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda message, root=None: dialogs.append(str(message)) or True,
    )
    monkeypatch.setattr(
        builtins,
        "input",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("input() must not be called")
        ),
    )
    code = apply_update.main(
        ["--root", str(install), "--staged", str(staged), "--desktop"]
    )
    assert code == 1
    assert launches == [(install.resolve(), "desktop")]
    assert dialogs and "已恢复到旧版本" in dialogs[0]
    assert (install / "main.py").read_text(encoding="utf-8") == "# old\n"
    assert (install / "python/user-extra.txt").exists()
    assert not apply_update.pending_restart_path(install).exists()
    state = _state(install)
    assert state["phase"] == "failed" and state["rolled_back"] is True


def test_main_apply_failure_with_active_state_refuses_restart(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    launches = []
    dialogs = []

    def failing_copy(*_args, **_kwargs):
        raise RuntimeError("copy exploded")

    monkeypatch.setattr(apply_update, "_copy_release_file", failing_copy)
    monkeypatch.setattr(
        apply_update, "_rollback_transaction", lambda *_args, **_kwargs: False
    )
    monkeypatch.setattr(
        apply_update,
        "_launch_entry",
        lambda root, source, log, modules=None, entry=None: launches.append(root),
    )
    monkeypatch.setattr(
        apply_update,
        "_show_error_dialog",
        lambda message, root=None: dialogs.append(str(message)) or True,
    )
    code = apply_update.main(
        ["--root", str(install), "--staged", str(staged)]
    )
    assert code == 1
    assert launches == []
    assert dialogs and "请勿继续使用" in dialogs[0]
    assert apply_update._state_active(_state(install)) is True
    assert not apply_update.pending_restart_path(install).exists()


def test_apply_rejects_linked_state_directory(tmp_path):
    install, staged = _make_pair(tmp_path)
    outside = tmp_path / "outside-state"
    outside.mkdir()
    state_dir = install / ".system_generated"
    try:
        os.symlink(outside, state_dir, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        import subprocess

        result = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(state_dir), str(outside)],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            pytest.skip("links unavailable on this host")
    with pytest.raises(apply_update.UpdateError, match="状态目录不安全"):
        apply_update.apply(
            install,
            staged,
            _logger(install),
            wait_timeout=5,
            lock_timeout=5,
        )
    assert list(outside.iterdir()) == []


def test_apply_isolated_from_old_install_helper_modules(tmp_path, monkeypatch):
    install, staged = _make_pair(tmp_path)
    _seed_overlay_state(install)
    marker = tmp_path / "poison-ran"
    poison = (
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('poisoned')\n"
        "raise RuntimeError('old install module imported')\n"
    )
    _write(install / "scripts/release_overlay.py", poison)
    _write(install / "scripts/release_policy.py", poison)
    _write(install / "release_overlay.py", poison)
    _write(install / "release_policy.py", poison)
    monkeypatch.syspath_prepend(str(install))
    log = _logger(install)
    result = apply_update.apply(
        install, staged, log, wait_timeout=5, lock_timeout=5
    )
    assert result["status"] == "updated"
    assert not marker.exists()
    assert (install / "scripts/release_overlay.py").read_text(
        encoding="utf-8"
    ) != poison


def _tree_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize(
    ("installed_version", "legacy_extra"),
    [
        ("3.2.1", {}),
        (
            "1.0.0",
            {
                "legacy-library.sqlite": "legacy database",
            },
        ),
    ],
)
def test_pre_4_installation_blocks_in_place_update_without_touching_files(
    tmp_path, capsys, installed_version, legacy_extra
):
    install = _build_release(
        tmp_path / "install", installed_version, "old", extra=legacy_extra
    )
    staged = _build_release(tmp_path / "staged", "4.0.0", "new")
    before = _tree_snapshot(install)
    messages: list[str] = []

    with pytest.raises(apply_update.LegacyUpdateBlocked, match="全新的空目录"):
        apply_update.apply(install, staged, messages.append)

    assert messages == []
    assert _tree_snapshot(install) == before
    assert not (install / ".system_generated").exists()

    assert (
        apply_update.main(
            [
                "--root",
                str(install),
                "--staged",
                str(staged),
                "--no-dialog",
            ]
        )
        == 1
    )
    assert "全新的空目录" in capsys.readouterr().err
    assert _tree_snapshot(install) == before
    assert not (install / ".system_generated").exists()


def test_self_check_works_in_repository_layout(capsys):
    assert apply_update._self_check() == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True
    assert set(payload["modules"]) >= {
        "release_policy",
        "release_overlay",
        "local_lifecycle",
    }
    assert apply_update.main(["--self-check"]) == 0


def test_isolated_modules_path_filter_blocks_old_modules(tmp_path, monkeypatch):
    poison_dir = tmp_path / "poison"
    poison_dir.mkdir()
    (poison_dir / "release_policy.py").write_text("raise RuntimeError('poison')\n")
    monkeypatch.syspath_prepend(str(poison_dir))
    staged = _build_release(tmp_path / "staged", "9.0.0", "new")
    with apply_update._isolated_modules(
        apply_update.ROOT / "scripts" if hasattr(apply_update, "ROOT") else ROOT / "scripts",
        staged,
        None,
    ) as modules:
        path = modules.paths["release_policy"]
        assert path.resolve().is_relative_to(staged.resolve())
        assert modules.policy.__file__
    saved = list(__import__("sys").path)
    assert str(poison_dir) in saved
    poisoned = any(
        Path(entry).resolve() == poison_dir.resolve() for entry in saved
    )
    assert poisoned  # exited context restored the caller's sys.path
    assert "raise RuntimeError" not in (
        modules.paths["release_policy"].read_text(encoding="utf-8")
    )


def _minimal_windows_release(root: Path, *, desktop=None, include_entries=()):
    files = {
        "main.py": "# minimal\n",
        "static/index.html": "<!doctype html>\n",
        "scripts/release_overlay.py": (
            ROOT / "scripts" / "release_overlay.py"
        ).read_text(encoding="utf-8"),
        "scripts/apply_update.py": "# apply\n",
        "scripts/desktop_service.py": "# desktop service\n",
        "scripts/local_launcher.py": "# launcher\n",
        "scripts/local_lifecycle.py": "# lifecycle\n",
        "scripts/windows_launcher.py": "# launcher\n",
        "启动QSmith Studio.bat": "@echo off\r\n",
        "python/python.exe": "fake",
        "python/python310.zip": "fake stdlib archive",
    }
    for name in include_entries:
        files[name] = f"extra: {name}\n"
    entries = []
    for name, content in files.items():
        target = _write(root / name, content)
        entries.append({
            "path": name,
            "size": target.stat().st_size,
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        })
    manifest = {
        "app_version": "9.0.0",
        "platform": "windows-x64",
        "schema_version": 1,
        "files": sorted(entries, key=lambda entry: entry["path"]),
        "overlay": {
            "schema_version": 1,
            "managed_roots": [
                "main.py", "scripts", "static", "python", "启动QSmith Studio.bat",
                "QSmith Studio.exe", "desktop-runtime",
            ],
            "protected_paths": PROTECTED,
        },
    }
    if desktop is not None:
        manifest["desktop"] = desktop
    (root / "RELEASE-MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("desktop", [None, {
    "build_config_sha256": "2" * 64,
    "host_files": {},
    "host_version": "1.0.0",
    "ipc_protocol_version": 1,
}])
def test_overlay_accepts_minimal_windows_manifest_without_desktop_host(
    tmp_path, desktop
):
    root = _minimal_windows_release(tmp_path / "minimal", desktop=desktop)
    result = release_overlay.apply_release_overlay(root, "windows-x64")
    assert result["status"] == "updated"
    assert (
        root / ".system_generated" / release_overlay.INSTALLED_MANIFEST_NAME
    ).is_file()


def test_overlay_rejects_declared_desktop_host_when_files_are_missing(tmp_path):
    root = _minimal_windows_release(
        tmp_path / "declared",
        desktop={
            "build_config_sha256": "0" * 64,
            "host_files": {"QSmith Studio.exe": "1" * 64},
            "host_version": "1.0.0",
            "ipc_protocol_version": 1,
        },
    )
    with pytest.raises(
        release_overlay.ReleaseOverlayError, match="omits a required application file"
    ):
        release_overlay.apply_release_overlay(root, "windows-x64")


def test_overlay_rejects_partial_desktop_host_payload(tmp_path):
    root = _minimal_windows_release(
        tmp_path / "partial",
        include_entries=("QSmith Studio.exe",),
    )
    with pytest.raises(
        release_overlay.ReleaseOverlayError, match="omits a required application file"
    ):
        release_overlay.apply_release_overlay(root, "windows-x64")
