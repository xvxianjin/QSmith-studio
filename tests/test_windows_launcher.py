"""Shared local-launcher behavior; runs without importing the application or data."""
import hashlib
import errno
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import local_launcher as launcher


@pytest.fixture(autouse=True)
def isolated_launcher_address(monkeypatch, tmp_path):
    monkeypatch.delenv("QSMITH_PORT", raising=False)
    monkeypatch.setattr(launcher, "ACTIVE_ROOT", tmp_path)
    monkeypatch.setattr(launcher, "PORT", 8000)
    monkeypatch.setattr(launcher, "BASE_URL", "http://127.0.0.1:8000")


def test_windows_entry_uses_shared_launcher():
    from scripts import windows_launcher
    assert windows_launcher.main is launcher.main


@pytest.mark.parametrize("old_state", ['broken JSON', '{"pid": 1}', ''])
def test_existing_service_opens_without_environment_or_state_checks(tmp_path, monkeypatch, old_state):
    state = tmp_path / ".system_generated"
    state.mkdir()
    (state / "server-state.json").write_text(old_state)
    (tmp_path / "RELEASE-MANIFEST.json").write_text("invalid manifest")
    opened = []
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: True)
    monkeypatch.setattr(launcher, "open_browser", lambda: opened.append(True))
    monkeypatch.setattr(launcher, "prepare_python", lambda *_: pytest.fail("environment touched"))
    monkeypatch.setattr(launcher, "check_startup_storage", lambda *_: pytest.fail("write probe ran"))
    launcher.run_launcher(tmp_path)
    assert opened == [True]
    assert (state / "server-state.json").read_text() == old_state


def test_free_port_starts_despite_broken_old_state_and_manifest(tmp_path, monkeypatch):
    state = tmp_path / ".system_generated"
    state.mkdir()
    for name in ("server-state.json", "installed-release-manifest.json", "server.pid"):
        (state / name).write_text("invalid old record")
    (tmp_path / "RELEASE-MANIFEST.json").write_text("not JSON")
    events = []
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "port_in_use", lambda: False)
    monkeypatch.setattr(launcher, "prepare_python", lambda root: (Path(sys.executable), None))
    monkeypatch.setattr(launcher, "ensure_dependencies", lambda *_: events.append("dependencies"))
    monkeypatch.setattr(launcher, "start_server", lambda *_: events.append("start"))
    launcher.run_launcher(tmp_path)
    assert events == ["dependencies", "start"]
    assert (state / "server.pid").read_text() == "invalid old record"


def test_foreign_port_reports_conflict_without_starting_or_stopping(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "port_in_use", lambda: True)
    monkeypatch.setattr(launcher, "start_server", lambda *_: pytest.fail("started"))
    with pytest.raises(launcher.LauncherError, match="8000"):
        launcher.run_launcher(tmp_path)


def test_preflight_mode_only_checks_fixed_project_root(tmp_path, monkeypatch):
    root, elsewhere = tmp_path / "题库", tmp_path / "other"
    root.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(launcher, "PROJECT_ROOT", root)
    checked = []
    monkeypatch.setattr(launcher, "check_startup_storage", lambda path: checked.append(path))
    monkeypatch.setattr(launcher, "run_launcher", lambda *_: pytest.fail("started application"))
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: pytest.fail("contacted service"))
    assert launcher.main(["--check-write-access"]) == 0
    assert checked == [root]
    assert not (root / "qsmith.db").exists()
    assert not (root / "venv").exists()


def test_permission_failure_precedes_lock_environment_and_service(tmp_path, monkeypatch, capsys):
    root = tmp_path / "只读题库"
    root.mkdir()
    failure = launcher.StorageAccessError(root, label="程序目录", stage="create", cause=PermissionError(errno.EACCES, "raw private error"))
    checked = []
    def fail_check(path):
        checked.append(path)
        raise failure
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "check_startup_storage", fail_check)
    monkeypatch.setattr(launcher, "launcher_lock", lambda *_: pytest.fail("lock opened"))
    monkeypatch.setattr(launcher, "prepare_python", lambda *_: pytest.fail("environment touched"))
    monkeypatch.setattr(launcher, "ensure_dependencies", lambda *_: pytest.fail("dependencies touched"))
    monkeypatch.setattr(launcher, "start_server", lambda *_: pytest.fail("started service"))
    with pytest.raises(launcher.LauncherError) as caught:
        launcher.run_launcher(root)
    assert str(caught.value) == failure.safe_message
    assert caught.value.__cause__ is failure
    monkeypatch.setattr(launcher, "PROJECT_ROOT", root)
    assert launcher.main(["--check-write-access"]) == 1
    output = capsys.readouterr()
    assert failure.safe_message in output.err
    assert "raw private error" not in output.err
    assert checked == [root, root]
    assert not list(root.iterdir())


def test_bootstrap_preflight_runs_without_application_or_database_imports(tmp_path):
    root = tmp_path / "中文题库"
    root.mkdir()
    source_root = Path(launcher.__file__).resolve().parents[1]
    for relative in (
        "scripts/local_launcher.py", "scripts/windows_launcher.py",
        "scripts/local_lifecycle.py",
        "qsmith/__init__.py", "qsmith/paths.py",
        "qsmith/runtime/__init__.py", "qsmith/runtime/env_settings.py",
        "qsmith/storage/__init__.py", "qsmith/storage/storage_access.py",
    ):
        target = root / relative
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source_root / relative, target)
    for relative in ("main.py", "qsmith/storage/database.py"):
        (root / relative).write_text("raise AssertionError('application imported during write preflight')\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.windows_launcher", "--check-write-access"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (root / "qsmith.db").exists()
    assert not (root / "venv").exists()
    assert not (root / ".system_generated" / "launcher.lock").exists()
    assert not (root / ".system_generated" / "server.log").exists()
    batch = (source_root / "启动QSmith Studio.bat").read_bytes()
    assert batch.isascii()
    assert b"\n" not in batch.replace(b"\r\n", b"")
    preflight = batch.index(b"%BOOTSTRAP_CMD% -B -m scripts.windows_launcher --check-write-access")
    assert preflight < batch.index(b'%BOOTSTRAP_CMD% -m venv')
    assert batch[preflight:].split(b"\r\n", 2)[1] == b"if errorlevel 1 goto bootstrap_error"


@pytest.mark.parametrize("ready,repo,expected", [
    (True, "", True), (False, "", False),
    # A modern service is identified by project/server IDs, not its optional
    # release repository; a fork may configure a different repo or none.
    (True, "other/app", True), (False, "other/app", False), (True, None, True),
])
def test_existing_service_requires_usable_qsmith_page(monkeypatch, ready, repo, expected):
    identity = {"project_instance_id": launcher.project_instance_id(launcher.ACTIVE_ROOT),
                "server_instance_id": "synthetic-instance"}
    monkeypatch.setattr(launcher, "read_json", lambda route:
                        {"repo": repo, **identity} if route == "/api/version" else {"ready": ready, **identity})
    assert launcher.existing_service_ready() is expected


def test_new_service_readiness_does_not_depend_on_launcher_pid(monkeypatch):
    child = SimpleNamespace(poll=lambda: 0, returncode=0)
    monkeypatch.setattr(launcher, "read_json", lambda _: {"ready": True, "server_instance_id": "ours"})
    assert launcher.wait_until_ready(child, "ours") == (True, "ready")


def test_another_services_health_cannot_mask_start_failure(monkeypatch):
    child = SimpleNamespace(poll=lambda: 1, returncode=1)
    monkeypatch.setattr(launcher, "read_json", lambda _: {"ready": True, "server_instance_id": "other"})
    ready, detail = launcher.wait_until_ready(child, "ours")
    assert not ready
    assert "退出码 1" in detail


def test_redirector_exit_zero_allows_delegated_service_to_finish_starting(monkeypatch):
    child = SimpleNamespace(poll=lambda: 0, returncode=0)
    responses = iter([OSError("not listening yet"), {"ready": True, "server_instance_id": "ours"}])
    def read(_route):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr(launcher, "read_json", read)
    monkeypatch.setattr(launcher.time, "sleep", lambda _: None)
    assert launcher.wait_until_ready(child, "ours") == (True, "ready")


def test_proxy_variables_do_not_affect_local_requests(monkeypatch):
    import urllib.request
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    seen = []
    original = urllib.request.build_opener
    def opener(*handlers):
        seen.extend(handlers)
        result = original(*handlers)
        result.open = lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("offline"))
        return result
    monkeypatch.setattr(urllib.request, "build_opener", opener)
    assert not launcher.existing_service_ready()
    assert seen[0].proxies == {}


def test_lock_file_is_reusable_after_exception(tmp_path):
    with pytest.raises(ValueError):
        with launcher.launcher_lock(tmp_path):
            raise ValueError("interrupted")
    with launcher.launcher_lock(tmp_path, timeout=0):
        pass


@pytest.mark.parametrize("changed,imports_ok,installs", [
    (False, True, False), (True, True, True), (False, False, True),
])
def test_dependencies_install_only_when_needed(tmp_path, monkeypatch, changed, imports_ok, installs):
    monkeypatch.delenv("QSMITH_PORTABLE_RUNTIME", raising=False)
    requirements = b"fastapi==1.0\n"
    (tmp_path / "requirements.txt").write_bytes(requirements)
    state = tmp_path / ".system_generated"
    state.mkdir()
    stamp = state / "requirements.sha256"
    stamp.write_text("old" if changed else hashlib.sha256(requirements).hexdigest())
    monkeypatch.setattr(launcher, "environment_works", lambda *_: imports_ok)
    commands = []
    monkeypatch.setattr(launcher, "run_checked", lambda command, *_: commands.append(command))
    launcher.ensure_dependencies(tmp_path, Path(sys.executable))
    assert bool(commands) is installs
    if installs:
        assert "install" in commands[0]
        assert stamp.read_text().strip() == hashlib.sha256(requirements).hexdigest()


def test_portable_missing_dependency_shows_import_error_without_pip(tmp_path, monkeypatch):
    monkeypatch.setenv("QSMITH_PORTABLE_RUNTIME", "1")
    monkeypatch.setattr(launcher, "environment_works", lambda *_: False)
    commands = []
    def fail(command, root, message):
        commands.append(command)
        raise launcher.LauncherError(message)
    monkeypatch.setattr(launcher, "run_checked", fail)
    with pytest.raises(launcher.LauncherError, match="依赖不完整"):
        launcher.ensure_dependencies(tmp_path, Path(sys.executable))
    assert "pip" not in commands[0]


def test_mac_rebuild_failure_restores_existing_venv(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "environment_works", lambda *_: False)
    (tmp_path / ".system_generated").mkdir()
    venv = tmp_path / "venv"
    venv.mkdir()
    (venv / "keep.txt").write_text("old environment")
    def fail(*_args):
        venv.mkdir()
        raise launcher.LauncherError("create failed")
    monkeypatch.setattr(launcher, "run_checked", fail)
    with pytest.raises(launcher.LauncherError):
        launcher.prepare_python(tmp_path)
    assert (venv / "keep.txt").read_text() == "old environment"


def test_failure_keeps_service_log_and_does_not_kill_child(tmp_path, monkeypatch, capsys):
    (tmp_path / ".system_generated").mkdir()
    class Child:
        pid = 123
        def terminate(self):
            pytest.fail("terminated")
        def kill(self):
            pytest.fail("killed")
    def spawn(*args, **kwargs):
        kwargs["stdout"].write(b"ImportError: missing_package\n")
        return Child()
    monkeypatch.setattr(launcher.subprocess, "Popen", spawn)
    monkeypatch.setattr(launcher, "wait_until_ready", lambda *_: (False, "failed"))
    monkeypatch.setattr(launcher, "open_browser", lambda: pytest.fail("opened"))
    with pytest.raises(launcher.LauncherError):
        launcher.start_server(tmp_path, Path(sys.executable))
    assert "missing_package" in capsys.readouterr().out
    assert (tmp_path / ".system_generated/probe.log").read_text() == "failed"


def test_create_shortcuts_writes_marker_and_respects_force(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    (tmp_path / "启动QSmith Studio.bat").write_text("@echo off\r\n", encoding="ascii")
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("env", {})))
    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    assert launcher.create_shortcuts(tmp_path) is True
    assert len(calls) == 1
    assert calls[0][1]["QSMITH_LNK_TARGET"] == str(tmp_path / "启动QSmith Studio.bat")
    assert calls[0][1]["QSMITH_LNK_WINDOW_STYLE"] == "7"
    assert (tmp_path / ".system_generated" / launcher.SHORTCUT_MARKER).is_file()
    # Second automatic run is a no-op once marker exists
    assert launcher.create_shortcuts(tmp_path) is False
    assert len(calls) == 1
    # Explicit --create-shortcut forces recreation
    monkeypatch.setattr(launcher, "PROJECT_ROOT", tmp_path)
    assert launcher.main(["--create-shortcut"]) == 0
    assert len(calls) == 2


def _shortcut_environment(tmp_path):
    (tmp_path / "启动QSmith Studio.bat").write_text("@echo off\r\n", encoding="ascii")


def test_create_shortcuts_prefers_root_desktop_executable(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    _shortcut_environment(tmp_path)
    executable = tmp_path / "QSmith Studio.exe"
    executable.write_bytes(b"MZ synthetic desktop host")
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    assert launcher.create_shortcuts(tmp_path) is True
    assert len(calls) == 1
    environment = calls[0][1]["env"]
    assert environment["QSMITH_LNK_TARGET"] == str(executable)
    assert environment["QSMITH_LNK_ICON"] == str(executable)
    assert environment["QSMITH_LNK_WINDOW_STYLE"] == "1"
    assert "QSMITH_LNK_WINDOW_STYLE" in launcher._SHORTCUT_SCRIPT
    assert "WindowStyle=7" not in launcher._SHORTCUT_SCRIPT
    marker = json.loads((tmp_path / ".system_generated" / launcher.SHORTCUT_MARKER).read_text(encoding="utf-8"))
    assert marker == {"version": launcher.SHORTCUT_MARKER_VERSION, "target": "exe"}
    # Hidden PowerShell: no console window and no visible startup window.
    options = calls[0][1]
    if hasattr(launcher.subprocess, "CREATE_NO_WINDOW"):
        assert options.get("creationflags", 0) & launcher.subprocess.CREATE_NO_WINDOW
    if hasattr(launcher.subprocess, "STARTUPINFO"):
        assert options["startupinfo"].dwFlags & launcher.subprocess.STARTF_USESHOWWINDOW
        assert options["startupinfo"].wShowWindow == launcher.subprocess.SW_HIDE
    assert launcher.create_shortcuts(tmp_path) is False
    assert len(calls) == 1


def test_legacy_bat_shortcut_marker_migrates_once_when_desktop_executable_appears(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    _shortcut_environment(tmp_path)
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append(kwargs["env"])
    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    # Pre-existing marker written by old launchers (only the project root).
    marker = tmp_path / ".system_generated" / launcher.SHORTCUT_MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(tmp_path) + "\n", encoding="utf-8")
    assert launcher.create_shortcuts(tmp_path) is True
    assert calls[0]["QSMITH_LNK_TARGET"] == str(tmp_path / "启动QSmith Studio.bat")
    assert calls[0]["QSMITH_LNK_WINDOW_STYLE"] == "7"
    assert launcher.create_shortcuts(tmp_path) is False
    assert len(calls) == 1
    assert json.loads(marker.read_text(encoding="utf-8"))["target"] == "bat"
    # Installing the desktop host later migrates the old .bat shortcut once.
    executable = tmp_path / "QSmith Studio.exe"
    executable.write_bytes(b"MZ synthetic desktop host")
    assert launcher.create_shortcuts(tmp_path) is True
    assert len(calls) == 2
    assert calls[1]["QSMITH_LNK_TARGET"] == str(executable)
    assert calls[1]["QSMITH_LNK_WINDOW_STYLE"] == "1"
    assert json.loads(marker.read_text(encoding="utf-8"))["target"] == "exe"
    assert launcher.create_shortcuts(tmp_path) is False
    assert len(calls) == 2


def test_ensure_shortcut_cli_is_non_forced_and_never_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "PROJECT_ROOT", tmp_path)
    calls = []

    def record(root, *, force=False):
        calls.append((root, force))
        return False

    monkeypatch.setattr(launcher, "create_shortcuts", record)
    assert launcher.main(["--ensure-shortcut"]) == 0
    assert calls == [(tmp_path, False)]

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic shortcut failure")

    monkeypatch.setattr(launcher, "create_shortcuts", fail)
    assert launcher.main(["--ensure-shortcut"]) == 0


def test_local_launcher_script_runs_directly_for_ensure_shortcut():
    root = Path(__file__).resolve().parents[1]
    script = root / "scripts" / "local_launcher.py"
    environment = {
        **os.environ,
        "PYTEST_CURRENT_TEST": "direct-script-test",
        "QSMITH_NO_SHORTCUT": "1",
    }
    result = subprocess.run(
        [sys.executable, "-B", str(script), "--ensure-shortcut"],
        cwd=str(root),
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _synthetic_interrupted_update(root):
    updates = root / ".system_generated" / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    (updates / "state.json").write_text(
        json.dumps({"schema_version": 1, "phase": "replacing"}), encoding="utf-8"
    )
    script = root / "scripts" / "apply_update.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("# synthetic recovery runner\n", encoding="utf-8")
    return updates


def test_launcher_recovers_interrupted_update_before_environment_and_service(tmp_path, monkeypatch):
    root = tmp_path / "题库"
    root.mkdir()
    updates = _synthetic_interrupted_update(root)
    events = []

    def fake_recover_run(command, **kwargs):
        events.append(("recover", command, kwargs))
        (updates / "state.json").write_text(
            json.dumps({"schema_version": 1, "phase": "failed", "rolled_back": True}),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def fake_prepare(root_path):
        events.append(("prepare",))
        return Path(sys.executable), None

    monkeypatch.setattr(launcher.lifecycle.subprocess, "run", fake_recover_run)
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "port_in_use", lambda: False)
    monkeypatch.setattr(launcher, "prepare_python", fake_prepare)
    monkeypatch.setattr(launcher, "ensure_dependencies", lambda *_: events.append(("dependencies",)))
    monkeypatch.setattr(launcher, "start_server", lambda *_: events.append(("start",)))
    launcher.run_launcher(root)
    assert [event[0] for event in events] == ["recover", "prepare", "dependencies", "start"]
    command, options = events[0][1], events[0][2]
    assert command[1:4] == ["-B", str(root / "scripts" / "apply_update.py"), "--recover"]
    assert command[command.index("--root") + 1] == str(root.resolve())
    assert "--no-dialog" in command and "--no-desktop-wait" in command
    assert options["cwd"] == str((root / "scripts").resolve())
    assert not any(key.upper() == "PYTHONPATH" for key in options["env"])
    assert options["env"]["QSMITH_UPDATER_NO_DIALOG"] == "1"


def test_launcher_recovery_failure_aborts_before_environment_or_service(tmp_path, monkeypatch):
    root = tmp_path / "题库"
    root.mkdir()
    _synthetic_interrupted_update(root)
    monkeypatch.setattr(
        launcher.lifecycle.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="private-output", stderr=""),
    )
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: False)
    monkeypatch.setattr(launcher, "port_in_use", lambda: False)
    monkeypatch.setattr(launcher, "prepare_python", lambda *_: pytest.fail("environment touched"))
    monkeypatch.setattr(
        launcher, "ensure_dependencies", lambda *_: pytest.fail("dependencies touched")
    )
    monkeypatch.setattr(launcher, "start_server", lambda *_: pytest.fail("started service"))
    with pytest.raises(launcher.LauncherError) as caught:
        launcher.run_launcher(root)
    assert isinstance(caught.value, launcher.lifecycle.UpdateRecoveryError)
    assert "旧版本恢复失败" in str(caught.value)
    assert str(root.resolve() / ".system_generated" / "updates" / "update.log") in str(caught.value)
    assert "private-output" not in str(caught.value)
    assert not (root / ".system_generated" / "server.log").exists()


def test_ready_existing_service_path_does_not_trigger_update_recovery(tmp_path, monkeypatch):
    root = tmp_path / "题库"
    root.mkdir()
    _synthetic_interrupted_update(root)
    opened = []
    monkeypatch.setattr(launcher, "existing_service_ready", lambda: True)
    monkeypatch.setattr(launcher, "open_browser", lambda: opened.append(True))
    monkeypatch.setattr(
        launcher.lifecycle,
        "recover_pending_update",
        lambda *args, **kwargs: pytest.fail("recovery must not run for a ready service"),
    )
    launcher.run_launcher(root)
    assert opened == [True]
