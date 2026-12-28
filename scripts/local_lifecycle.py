"""Standard-library-only local service lifecycle for launchers, sidecar, updater.

This module deliberately imports neither ``qsmith`` nor any other ``scripts``
module so the updater runner can copy it next to staged files and import it in
isolation.  Every operation takes an explicit project root; no absolute path is
embedded in user-facing error messages and local tokens are only kept in memory.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

REPOSITORY = "JudgePeach/math-question-bank"
STATE_DIR_NAME = ".system_generated"
DESKTOP_EXE_NAME = "QSmith Studio.exe"
WINDOWS_LAUNCHER_NAME = "启动题库系统.bat"
DEFAULT_PORT = 8000
MAX_PORT_ATTEMPTS = 20
DEFAULT_WAIT_TIMEOUT = 60.0
SHUTDOWN_WAIT_TIMEOUT = 30.0
UPDATE_WAIT_TIMEOUT = 180.0
LOCAL_REQUEST_TIMEOUT = 2.0
MAX_LOCAL_RESPONSE_BYTES = 1024 * 1024
MAX_JSON_RECORD_BYTES = 8192
MAX_TOKEN_BYTES = 4096
LAUNCH_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
PROJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")
HOMEPAGE_TOKEN_PATTERN = re.compile(
    r'window\.__localToken\s*=\s*("(?:[^"\\]|\\.)*")\s*;'
)

OWNER_MARKER_NAME = "desktop-owner.json"
DESKTOP_STATE_NAME = "desktop-state.json"
PENDING_RESTART_NAME = "pending-restart.json"
UPDATER_READY_NAME = "updater-ready.json"
LAUNCHER_SETTINGS_NAME = "launcher-settings.json"
SERVER_STATE_NAME = "server-state.json"
UPDATE_STATE_NAME = "state.json"
UPDATE_LOG_NAME = "update.log"
UPDATE_RUNNER_DIR_NAME = "runner-python"
UPDATE_ACTIVE_PHASES = frozenset(
    {"prepared", "backed-up", "replacing", "verifying", "rollback"}
)
# The recovery runner may wait for update.lock (90s), the runtime lock
# (UPDATE_WAIT_TIMEOUT) and then roll back files. Give it enough time to
# finish or report failure instead of killing a rollback mid-copy.
UPDATE_RECOVERY_TIMEOUT = UPDATE_WAIT_TIMEOUT + 90.0 + 150.0
MAX_UPDATE_STATE_BYTES = 1024 * 1024
SHORTCUT_MARKER_NAME = "shortcuts-created"
SHORTCUT_MARKER_VERSION = 2
DESKTOP_SHORTCUTS_TIMEOUT = 30.0


class LauncherError(RuntimeError):
    """A safe, user-facing lifecycle failure."""


class PortBusyError(LauncherError):
    """A confirmed bind failure of an already exited child child permits a retry."""


class ServiceProbeError(LauncherError):
    """A local HTTP probe could not produce a usable response."""

    def __init__(self, message: str, *, code: str = "probe_error"):
        super().__init__(message)
        self.code = code


class ShutdownError(LauncherError):
    """A graceful shutdown request could not be delivered or accepted."""


class RuntimeLockError(LauncherError):
    """The service runtime lock is held."""


class DesktopLockError(LauncherError):
    """Another desktop host holds the per-project desktop lock."""


class UpdateLockError(LauncherError):
    """Another update transaction holds the update lock."""


class UpdateRecoveryError(LauncherError):
    """An unfinished update could not be safely rolled back before startup."""


def _env_value(
    name: str, environ: Mapping[str, str] | None = None, default: Any = None
) -> Any:
    environment = os.environ if environ is None else environ
    if name in environment:
        return environment[name]
    if name.startswith("QSMITH_"):
        legacy = "MATHBANK_" + name[len("QSMITH_"):]
        if legacy in environment:
            return environment[legacy]
    return default


def project_instance_id(root: Path) -> str:
    """Identify a project directory; matches ``qsmith.paths.project_instance_id``."""
    canonical = os.path.normcase(str(Path(root).resolve()))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def valid_port(value: Any) -> bool:
    return type(value) is int and 1 <= value <= 65535


def _state_dir(root: Path) -> Path:
    return Path(root) / STATE_DIR_NAME


def configured_port(root: Path, *, warn: Callable[[str], Any] = print) -> tuple[int, bool]:
    """Return ``(port, fixed)``; QSMITH_PORT is fixed, memory is a preference."""
    root = Path(root)
    override = _env_value("QSMITH_PORT", os.environ)
    if override is not None:
        if (
            not 1 <= len(override) <= 5
            or not override.isascii()
            or not override.isdecimal()
            or not valid_port(int(override))
        ):
            raise LauncherError("QSMITH_PORT 必须是 1 至 65535 的整数。")
        return int(override), True
    try:
        with (_state_dir(root) / LAUNCHER_SETTINGS_NAME).open(
            encoding="utf-8-sig"
        ) as handle:
            raw = handle.read(MAX_JSON_RECORD_BYTES + 1)
        if len(raw) > MAX_JSON_RECORD_BYTES:
            raise ValueError("oversized settings")
        settings = json.loads(raw)
        if not isinstance(settings, dict) or not valid_port(settings.get("port")):
            raise ValueError("invalid port")
        return settings["port"], False
    except FileNotFoundError:
        return DEFAULT_PORT, False
    except (OSError, ValueError):
        warn("启动端口记忆不可用，将从 8000 开始检查；原有题库和浏览器数据保持不变。")
        return DEFAULT_PORT, False


def remember_port(
    root: Path, port: int, *, warn: Callable[[str], Any] = print
) -> bool:
    """Best-effort atomic cache; a failure must not undo a ready service."""
    try:
        path = Path(root) / STATE_DIR_NAME / LAUNCHER_SETTINGS_NAME
        temporary = path.parent / f"launcher-settings-{uuid.uuid4().hex}.tmp"
    except (OSError, TypeError):
        warn("题库已可用，但未能记住端口；请保留当前访问地址并检查程序目录的写入权限。")
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"port": port}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        warn("题库已可用，但未能记住端口；请保留当前访问地址并检查程序目录的写入权限。")
        return False
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def candidate_ports(
    preferred: int, fixed: bool, *, max_attempts: int = MAX_PORT_ATTEMPTS
) -> list[int]:
    if fixed:
        return [preferred]
    return list(
        dict.fromkeys([preferred, *range(DEFAULT_PORT, DEFAULT_PORT + max_attempts)])
    )[:max_attempts]


def _store_remembered_port(root: Path, port: int) -> None:
    # Keep the module-level name patchable in tests.
    remember_port(root, port)


# ---------------------------------------------------------------------------
# File locks and durable small JSON records
# ---------------------------------------------------------------------------


def _lock_handle(handle, *, unlock: bool = False) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(
            handle.fileno(), msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1
        )
    else:
        import fcntl

        fcntl.flock(
            handle.fileno(),
            fcntl.LOCK_UN if unlock else (fcntl.LOCK_EX | fcntl.LOCK_NB),
        )


@contextlib.contextmanager
def _exclusive_lock(
    path: Path,
    *,
    timeout: float,
    message: str,
    error_class: type[LauncherError],
    poll_interval: float = 0.05,
    on_acquired: Callable[[], Any] | None = None,
    on_release: Callable[[], Any] | None = None,
):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+b")
    except OSError as exc:
        raise error_class("无法访问程序运行状态目录，请检查程序目录的写入权限。") from exc
    locked = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                _lock_handle(handle)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise error_class(message)
                time.sleep(poll_interval)
        if on_acquired is not None:
            on_acquired()
        yield handle
    finally:
        try:
            if locked and on_release is not None:
                on_release()
        finally:
            try:
                if locked:
                    try:
                        _lock_handle(handle, unlock=True)
                    except OSError as exc:
                        raise LauncherError("未能释放文件锁；请关闭程序后重试。") from exc
            finally:
                handle.close()


@contextlib.contextmanager
def launcher_lock(
    state_dir: Path, timeout: float = 60, *, filename: str = "launcher.lock"
):
    """Serialize double clicks; the file itself is never treated as stale state."""
    with _exclusive_lock(
        Path(state_dir) / filename,
        timeout=timeout,
        message="另一窗口还在准备运行环境，请等待该窗口完成后再试。",
        error_class=LauncherError,
        poll_interval=0.25,
    ):
        yield


@contextlib.contextmanager
def runtime_lock(root: Path, *, timeout: float = 0, poll_interval: float = 0.05):
    """Exclusive lock shared with the running service's ``runtime.lock``."""
    with _exclusive_lock(
        _state_dir(root) / "runtime.lock",
        timeout=timeout,
        message="本目录的题库服务仍在运行或启动，请先正常关闭服务后再试。",
        error_class=RuntimeLockError,
        poll_interval=poll_interval,
    ):
        yield


def _file_lock_busy(path: Path) -> bool:
    path = Path(path)
    if not path.exists():
        return False
    try:
        handle = path.open("a+b")
    except OSError:
        return True
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        try:
            _lock_handle(handle)
        except OSError:
            return True
        try:
            _lock_handle(handle, unlock=True)
        except OSError as exc:
            raise LauncherError("未能释放文件锁；请关闭程序后重试。") from exc
        return False
    finally:
        handle.close()


def runtime_is_busy(root: Path) -> bool:
    """Check the database guard without inventing PID or process-identity rules."""
    return _file_lock_busy(_state_dir(root) / "runtime.lock")


@contextlib.contextmanager
def update_lock(root: Path, timeout: float = 0, *, poll_interval: float = 0.1):
    """Serialize update transactions through ``updates/update.lock``."""
    with _exclusive_lock(
        _state_dir(root) / "updates" / "update.lock",
        timeout=timeout,
        message="另一个更新任务正在进行，请稍后重试。",
        error_class=UpdateLockError,
        poll_interval=poll_interval,
    ):
        yield


def _atomic_write_json(path: Path, payload: Mapping[str, Any], *, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f"{path.name}-{uuid.uuid4().hex}.tmp"
    try:
        descriptor = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def _read_small_json(path: Path, *, limit: int = MAX_JSON_RECORD_BYTES) -> Any:
    with Path(path).open(encoding="utf-8") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("oversized record")
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Desktop lock / ownership marker / pending restart
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def desktop_lock(
    root: Path,
    *,
    pid: int | None = None,
    timeout: float = 0,
    poll_interval: float = 0.1,
):
    """Hold the per-project desktop lock and record PID/root (never a token)."""
    root = Path(root)
    state_dir = _state_dir(root)
    state_path = state_dir / DESKTOP_STATE_NAME
    state = {"pid": int(pid if pid is not None else os.getpid()), "root": str(root.resolve())}

    def _write_state() -> None:
        try:
            _atomic_write_json(state_path, state)
        except OSError as exc:
            raise DesktopLockError("未能写入桌面运行状态。") from exc

    def _remove_state() -> None:
        try:
            state_path.unlink()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise LauncherError("未能清除桌面运行状态。") from exc

    with _exclusive_lock(
        state_dir / "desktop.lock",
        timeout=timeout,
        message="另一个 QSmith Studio 桌面实例正在运行。",
        error_class=DesktopLockError,
        poll_interval=poll_interval,
        on_acquired=_write_state,
        on_release=_remove_state,
    ):
        yield state


def desktop_lock_busy(root: Path) -> bool:
    return _file_lock_busy(_state_dir(root) / "desktop.lock")


def read_desktop_state(root: Path) -> dict | None:
    try:
        data = _read_small_json(_state_dir(root) / DESKTOP_STATE_NAME)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    root_value = data.get("root")
    state: dict[str, Any] = {}
    if type(pid) is int and pid > 0:
        state["pid"] = pid
    if isinstance(root_value, str) and root_value:
        state["root"] = root_value
    return state or None


def owner_marker_path(root: Path) -> Path:
    return _state_dir(root) / OWNER_MARKER_NAME


def _valid_identifier(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 256
        and all(32 < ord(character) < 127 for character in value)
    )


def read_owner_marker(root: Path) -> dict | None:
    try:
        data = _read_small_json(owner_marker_path(root))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    server_instance_id = data.get("server_instance_id")
    launch_id = data.get("launch_id")
    if not _valid_identifier(server_instance_id) or not _valid_identifier(launch_id):
        return None
    marker: dict[str, Any] = {
        "server_instance_id": server_instance_id,
        "launch_id": launch_id,
    }
    if type(data.get("pid")) is int and data["pid"] > 0:
        marker["pid"] = data["pid"]
    if valid_port(data.get("port")):
        marker["port"] = data["port"]
    return marker


def write_owner_marker(
    root: Path,
    *,
    server_instance_id: str,
    launch_id: str,
    pid: int | None = None,
    port: int | None = None,
) -> dict:
    """Record desktop ownership of a service; never stores a token."""
    if not _valid_identifier(server_instance_id) or not _valid_identifier(launch_id):
        raise LauncherError("服务实例信息无效，未写入桌面所有权标记。")
    marker: dict[str, Any] = {
        "server_instance_id": server_instance_id,
        "launch_id": launch_id,
    }
    if pid is not None:
        if type(pid) is not int or pid <= 0:
            raise LauncherError("进程信息无效，未写入桌面所有权标记。")
        marker["pid"] = pid
    if port is not None:
        if not valid_port(port):
            raise LauncherError("端口信息无效，未写入桌面所有权标记。")
        marker["port"] = port
    try:
        _atomic_write_json(owner_marker_path(root), marker)
    except OSError as exc:
        raise LauncherError("未能写入桌面所有权标记。") from exc
    return dict(marker)


def clear_owner_marker(root: Path) -> bool:
    try:
        owner_marker_path(root).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise LauncherError("未能清除桌面所有权标记。") from exc
    return True


def owner_marker_matches(
    root: Path, server_instance_id: str, launch_id: str | None = None
) -> bool:
    marker = read_owner_marker(root)
    if marker is None or not _valid_identifier(server_instance_id):
        return False
    if not secrets.compare_digest(marker["server_instance_id"], server_instance_id):
        return False
    if launch_id is not None:
        if not _valid_identifier(launch_id):
            return False
        if not secrets.compare_digest(marker["launch_id"], launch_id):
            return False
    return True


def pending_restart_path(root: Path) -> Path:
    return _state_dir(root) / "updates" / PENDING_RESTART_NAME


def read_pending_restart(root: Path) -> dict | None:
    """Read the update handoff marker, tolerating extra metadata fields."""
    try:
        data = _read_small_json(pending_restart_path(root))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    mode = data.get("source_mode")
    if mode not in ("desktop", "browser"):
        desktop_hint = data.get("desktop")
        mode = "desktop" if desktop_hint is True else "browser"
    result: dict[str, Any] = {
        "v": data["v"] if type(data.get("v")) is int else 1,
        "source_mode": mode,
        "version": data["version"][:64] if isinstance(data.get("version"), str) else "",
        "target": data["target"][:256] if isinstance(data.get("target"), str) else "",
        "desktop": mode == "desktop",
    }
    timestamp = data.get("timestamp")
    if type(timestamp) in (int, float) and not isinstance(timestamp, bool):
        result["timestamp"] = timestamp
    elif isinstance(timestamp, str):
        result["timestamp"] = timestamp[:64]
    if type(data.get("pid")) is int and data["pid"] > 0:
        result["pid"] = data["pid"]
    if isinstance(data.get("desktop"), bool):
        result["desktop"] = data["desktop"]
    return result


def write_pending_restart(
    root: Path,
    *,
    source_mode: str,
    version: str = "",
    target: str = "",
    desktop: bool | None = None,
    pid: int | None = None,
) -> dict:
    if source_mode not in ("desktop", "browser"):
        raise LauncherError("更新重启来源无效。")
    payload: dict[str, Any] = {
        "v": 1,
        "source_mode": source_mode,
        "version": str(version)[:64],
        "target": str(target)[:256],
        "desktop": source_mode == "desktop" if desktop is None else bool(desktop),
        "timestamp": time.time(),
    }
    if pid is not None:
        if type(pid) is not int or pid <= 0:
            raise LauncherError("进程信息无效，未写入更新重启标记。")
        payload["pid"] = pid
    try:
        _atomic_write_json(pending_restart_path(root), payload)
    except OSError as exc:
        raise LauncherError("未能写入更新重启标记。") from exc
    return dict(payload)


def clear_pending_restart(root: Path) -> bool:
    try:
        pending_restart_path(root).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise LauncherError("未能清除更新重启标记。") from exc
    return True


def updater_ready_path(root: Path) -> Path:
    return _state_dir(root) / "updates" / UPDATER_READY_NAME


def read_updater_ready(root: Path) -> dict[str, Any] | None:
    """Read the updater handshake record without trusting its metadata."""
    try:
        data = _read_small_json(updater_ready_path(root))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if type(pid) is not int or pid <= 0:
        return None
    return data


def updater_ready_alive(root: Path) -> bool:
    """Return whether the updater that wrote the handshake is still running."""
    ready = read_updater_ready(root)
    if ready is None:
        return False
    return bool(pid_alive(ready["pid"]))


def clear_stale_update_handoff(root: Path) -> bool:
    """Remove a stale/corrupt handoff marker and its updater-ready record."""
    removed = False
    for path in (pending_restart_path(root), updater_ready_path(root)):
        try:
            path.unlink()
            removed = True
        except FileNotFoundError:
            continue
        except OSError:
            continue
    return removed


# ---------------------------------------------------------------------------
# Recovery of an unfinished update before the service starts
# ---------------------------------------------------------------------------


def update_state_path(root: Path) -> Path:
    return _state_dir(root) / "updates" / UPDATE_STATE_NAME


def update_log_path(root: Path) -> Path:
    return _state_dir(root) / "updates" / UPDATE_LOG_NAME


def _read_update_recovery_state(
    root: Path,
) -> tuple[dict[str, Any] | None, str]:
    """Read state.json defensively; corrupted or foreign records are noops."""
    path = update_state_path(root)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_UPDATE_STATE_BYTES:
        return None, "unreadable"
    try:
        raw = path.read_bytes()
    except OSError:
        return None, "unreadable"
    if len(raw) > MAX_UPDATE_STATE_BYTES:
        return None, "unreadable"
    try:
        state = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "unreadable"
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        return None, "unreadable"
    return state, ""


def _update_state_active(state: Mapping[str, Any] | None) -> bool:
    if not isinstance(state, Mapping):
        return False
    phase = state.get("phase")
    if phase in UPDATE_ACTIVE_PHASES:
        return True
    # Mirrors apply_update._state_active: a failed transaction whose rollback
    # did not complete is still unsafe to start.
    return phase == "failed" and not bool(state.get("rolled_back"))


def update_recovery_pending(root: Path) -> bool:
    """Return whether startup must run the update recovery runner first."""
    state, reason = _read_update_recovery_state(Path(root))
    if reason == "unreadable":
        # Fail closed: an unreadable state file might describe a half-applied
        # transaction, so startup must not proceed as if no update happened.
        return True
    return _update_state_active(state)


def _regular_file(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(metadata.st_mode)


def _interpreter_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _select_update_recovery(
    root: Path,
    python: Path | str | None = None,
) -> tuple[str, Path, Path] | None:
    updates = _state_dir(root) / "updates"
    runner_dir = updates / UPDATE_RUNNER_DIR_NAME
    candidates: list[tuple[str, Path, Path]] = []
    runner_python = next(
        (
            candidate
            for candidate in (runner_dir / "python.exe", runner_dir / "python")
            if _regular_file(candidate)
        ),
        None,
    )
    if runner_python is not None:
        for runner_script in (
            runner_dir / "apply_update.py",
            updates / "apply_update.py",
        ):
            if _regular_file(runner_script):
                candidates.append(("runner", runner_python, runner_script))
                break
    install_script = root / "scripts" / "apply_update.py"
    if _regular_file(install_script):
        install_python = next(
            (
                candidate
                for candidate in (
                    root / "python" / "python.exe",
                    root / "python" / "python",
                )
                if _regular_file(candidate)
            ),
            None,
        )
        if install_python is not None:
            candidates.append(("install", install_python, install_script))
        for label, value in (("current", python), ("source", sys.executable)):
            if not value:
                continue
            interpreter = Path(value)
            if not _interpreter_file(interpreter):
                continue
            candidates.append((label, interpreter, install_script))
    seen: set[tuple[str, str]] = set()
    for label, interpreter, script in candidates:
        try:
            key = (
                os.path.normcase(str(interpreter.resolve())),
                os.path.normcase(str(script.resolve())),
            )
        except OSError:
            key = (os.path.normcase(str(interpreter)), os.path.normcase(str(script)))
        if key in seen:
            continue
        seen.add(key)
        return label, interpreter, script
    return None


def recover_pending_update(
    root: Path,
    *,
    timeout: float = UPDATE_RECOVERY_TIMEOUT,
    log: Callable[[str], Any] | None = None,
    python: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    run: Callable[..., Any] | None = None,
    wait_for_desktop: bool = False,
) -> dict[str, Any]:
    """Roll back an interrupted update through the isolated updater runner.

    ``apply_update.py --recover`` acquires the update and runtime locks itself.
    A no-op is returned when no active transaction exists; active recovery
    failures raise :class:`UpdateRecoveryError` so startup never proceeds on a
    half-updated installation. Token values and child output are never logged
    or included in raised errors.
    """
    root = Path(root).resolve()
    log_path = update_log_path(root)
    state, reason = _read_update_recovery_state(root)
    if state is None and reason == "unreadable":
        raise UpdateRecoveryError(
            "检测到损坏或无法读取的更新状态，已拒绝启动题库服务，"
            f"以免运行半更新版本。请根据更新日志处理后重试。详细日志：{log_path}"
        )
    if not _update_state_active(state):
        if state is not None and state.get("phase") == "committed":
            detail = "committed"
        elif state is not None:
            detail = "inactive"
        else:
            detail = reason or "missing"
        return {
            "status": "noop",
            "recovered": False,
            "detail": detail,
            "log_path": str(log_path),
            "source": "",
            "python": "",
            "script": "",
            "exit_code": None,
        }
    selection = _select_update_recovery(root, python)
    if selection is None:
        raise UpdateRecoveryError(
            "检测到未完成的更新事务，但找不到可用的更新恢复程序，已拒绝启动题库服务。"
            f"请重新安装 QSmith Studio。详细日志：{log_path}"
        )
    source, interpreter, script = selection
    command = [
        str(interpreter),
        "-B",
        str(script),
        "--recover",
        "--root",
        str(root),
        "--no-dialog",
    ]
    if not wait_for_desktop:
        # Desktop hosts hold desktop.lock while their sidecar starts the
        # service; waiting for that lock here would deadlock startup.
        command.append("--no-desktop-wait")
    environment = dict(os.environ if env is None else env)
    for key in [name for name in environment if name.upper() == "PYTHONPATH"]:
        environment.pop(key, None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["QSMITH_UPDATER_NO_DIALOG"] = "1"
    environment["QSMITH_NO_DIALOG"] = "1"
    options: dict[str, Any] = {
        "cwd": str(script.parent),
        "env": environment,
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if creationflags:
        options["creationflags"] = creationflags
    if log is not None:
        with contextlib.suppress(Exception):
            log("检测到未完成的更新事务，正在恢复旧版本...")

    def timeout_error() -> UpdateRecoveryError:
        return UpdateRecoveryError(
            f"更新恢复超时（超过 {int(timeout)} 秒），已停止等待且未启动题库服务。"
            f"请根据更新日志手动处理后重试。详细日志：{log_path}"
        )

    runner = subprocess.run if run is None else run
    try:
        completed = runner(command, **options)
    except subprocess.TimeoutExpired as exc:
        raise timeout_error() from exc
    except TimeoutError as exc:
        raise timeout_error() from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateRecoveryError(
            "无法启动更新恢复程序，已停止启动题库服务。请重新安装 QSmith Studio。"
            f"详细日志：{log_path}"
        ) from exc
    returncode = getattr(completed, "returncode", None)
    if returncode != 0:
        code_text = f"（退出码 {returncode}）" if isinstance(returncode, int) else ""
        raise UpdateRecoveryError(
            f"旧版本恢复失败，已拒绝启动题库服务{code_text}。"
            f"请根据更新日志处理后重试。详细日志：{log_path}"
        )
    post_state, post_reason = _read_update_recovery_state(root)
    if post_reason == "unreadable":
        raise UpdateRecoveryError(
            "更新恢复程序已退出，但更新状态文件损坏或无法读取，已拒绝启动题库服务。"
            f"请根据更新日志处理后重试。详细日志：{log_path}"
        )
    if _update_state_active(post_state):
        raise UpdateRecoveryError(
            "更新恢复程序已退出，但更新事务仍未恢复完成，已拒绝启动题库服务。"
            f"请根据更新日志处理后重试。详细日志：{log_path}"
        )
    if log is not None:
        with contextlib.suppress(Exception):
            log("旧版本已恢复，继续启动题库服务。")
    return {
        "status": "recovered",
        "recovered": True,
        "detail": "recovered",
        "log_path": str(log_path),
        "source": source,
        "python": str(interpreter),
        "script": str(script),
        "exit_code": returncode,
    }


# ---------------------------------------------------------------------------
# Desktop shortcut migration
# ---------------------------------------------------------------------------


def shortcut_marker_state(marker: Path) -> tuple[int, str]:
    """Parse legacy path markers and versioned JSON shortcut markers."""
    try:
        raw = Path(marker).read_text(encoding="utf-8")[:4096].strip()
    except OSError:
        return 0, ""
    if not raw:
        return 0, ""
    try:
        data = json.loads(raw)
    except ValueError:
        return 1, "bat"
    if not isinstance(data, dict):
        return 1, "bat"
    version = data.get("version")
    target = data.get("target")
    if version == SHORTCUT_MARKER_VERSION and target in {"exe", "bat"}:
        return SHORTCUT_MARKER_VERSION, target
    return 1, target if target in {"exe", "bat"} else "bat"


def shortcut_target_kind(root: Path) -> str | None:
    root = Path(root)
    if (root / DESKTOP_EXE_NAME).is_file():
        return "exe"
    if (root / WINDOWS_LAUNCHER_NAME).is_file():
        return "bat"
    return None


def desktop_shortcuts_current(root: Path) -> bool:
    """Return whether the marker already matches the available entry point."""
    target = shortcut_target_kind(root)
    if target is None:
        return False
    version, marker_target = shortcut_marker_state(
        _state_dir(root) / SHORTCUT_MARKER_NAME
    )
    return version >= SHORTCUT_MARKER_VERSION and marker_target == target


def ensure_desktop_shortcuts(
    root: Path,
    *,
    python: Path | str | None = None,
) -> bool:
    """Best-effort shortcut migration for desktop launches; never fatal."""
    if os.name != "nt":
        return False
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    if str(_env_value("QSMITH_NO_SHORTCUT", os.environ, "")) == "1":
        return False
    root = Path(root)
    script = root / "scripts" / "local_launcher.py"
    if not _regular_file(script):
        return False
    if desktop_shortcuts_current(root):
        return False
    interpreter: Path | None = None
    if python is not None:
        candidate = Path(python)
        if _interpreter_file(candidate):
            interpreter = candidate
    if interpreter is None:
        for candidate in (
            root / "python" / "python.exe",
            root / "python" / "python",
            root / "venv" / "Scripts" / "python.exe",
            root / "venv" / "bin" / "python",
        ):
            if _interpreter_file(candidate):
                interpreter = candidate
                break
    if interpreter is None:
        current = Path(sys.executable)
        if _interpreter_file(current):
            interpreter = current
    if interpreter is None:
        return False
    command = [str(interpreter), str(script), "--ensure-shortcut"]
    environment = dict(os.environ)
    for key in [name for name in environment if name.upper() == "PYTHONPATH"]:
        environment.pop(key, None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    options: dict[str, Any] = {
        "cwd": str(root),
        "env": environment,
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": DESKTOP_SHORTCUTS_TIMEOUT,
        "check": False,
    }
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if creationflags:
        options["creationflags"] = creationflags
    try:
        completed = subprocess.run(command, **options)
    except Exception:
        return False
    return getattr(completed, "returncode", None) == 0


@dataclass(frozen=True)
class RestartEntry:
    path: Path
    kind: str
    source_mode: str
    fallback_used: bool
    desktop: bool
    exists: bool = True


def resolve_restart_entry(
    root: Path,
    source_mode: str | None = None,
    pending_restart: Mapping[str, Any] | None = None,
) -> RestartEntry:
    """Resolve (but never start) the restart target for an update.

    Desktop or unspecified source mode prefers the root ``QSmith Studio.exe``
    and falls back to the batch launcher for old packages without the exe.
    Browser mode keeps the batch launcher preference and falls back to the exe.
    """
    root = Path(root)
    pending = pending_restart
    if pending is None:
        pending = read_pending_restart(root)
    mode = source_mode
    if mode is None and isinstance(pending, Mapping):
        pending_mode = pending.get("source_mode")
        if pending_mode in ("desktop", "browser"):
            mode = pending_mode
        elif isinstance(pending.get("desktop"), bool):
            mode = "desktop" if pending["desktop"] else "browser"
    normalized = "browser" if mode == "browser" else "desktop"
    executable = root / DESKTOP_EXE_NAME
    batch = root / WINDOWS_LAUNCHER_NAME
    exe_exists = executable.is_file()
    bat_exists = batch.is_file()
    if normalized == "desktop":
        if exe_exists:
            return RestartEntry(executable, "exe", normalized, False, True, True)
        return RestartEntry(batch, "bat", normalized, True, False, bat_exists)
    if bat_exists:
        return RestartEntry(batch, "bat", normalized, False, False, True)
    return RestartEntry(executable, "exe", normalized, True, True, exe_exists)


# ---------------------------------------------------------------------------
# Ports and local HTTP
# ---------------------------------------------------------------------------


def port_in_use(
    port: int,
    *,
    socket_module: Any | None = None,
    os_module: Any | None = None,
) -> bool:
    sock = socket if socket_module is None else socket_module
    osmod = os if os_module is None else os_module
    try:
        # Match Uvicorn's bind semantics: POSIX permits restarting after
        # TIME_WAIT. Windows must keep exclusive ownership (no SO_REUSEADDR).
        with sock.socket(sock.AF_INET, sock.SOCK_STREAM) as probe:
            if osmod.name != "nt":
                probe.setsockopt(sock.SOL_SOCKET, sock.SO_REUSEADDR, 1)
            elif hasattr(sock, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(sock.SOL_SOCKET, sock.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True


def choose_available_port(
    candidates: list[int],
    *,
    unavailable: set[int] | None = None,
    port_in_use_fn: Callable[[int], bool] | None = None,
    set_port: Callable[[int], Any] | None = None,
    confirm: Callable[[int, int], bool] | None = None,
    previous: int | None = None,
    exhaustion_message: str | None = None,
) -> int:
    """Pick the first free candidate, optionally asking a callback to confirm.

    ``confirm(previous, proposed)`` returns ``True`` to accept or ``False`` to
    cancel.  It never reads stdin; terminal adapters live in local_launcher.
    """
    blocked = set() if unavailable is None else unavailable
    is_busy = (lambda port: port_in_use(port)) if port_in_use_fn is None else port_in_use_fn
    for port in candidates:
        if port in blocked:
            continue
        if set_port is not None:
            set_port(port)
        if not is_busy(port):
            if confirm is not None and previous is not None:
                if not confirm(previous, port):
                    raise LauncherError("已取消换端口，未启动新的题库服务。")
            return port
        blocked.add(port)
    if exhaustion_message is None:
        anchor = previous if previous is not None else (
            candidates[0] if candidates else DEFAULT_PORT
        )
        exhaustion_message = (
            f"端口 {anchor} 不可用，候选端口已用尽。请先关闭占用应用，"
            "或通过 QSMITH_PORT 指定其他端口。"
        )
    raise LauncherError(exhaustion_message)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def fetch_local(
    port: int,
    route: str,
    *,
    timeout: float = LOCAL_REQUEST_TIMEOUT,
    max_bytes: int = MAX_LOCAL_RESPONSE_BYTES,
    opener: Any | None = None,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
) -> tuple[int, bytes]:
    """Read a loopback response directly, without proxies or redirects.

    Returns ``(status, body)`` including HTTP error statuses.  Network errors
    raise :class:`ServiceProbeError` with a safe message (never headers or
    tokens).  Callers must bound body handling the same way.
    """
    client = (
        urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )
        if opener is None
        else opener
    )
    url = f"http://127.0.0.1:{int(port)}{route}"
    request = urllib.request.Request(
        url,
        data=data,
        headers=dict(headers) if headers else {},
        method="POST" if data is not None else "GET",
    )
    try:
        with client.open(request, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ServiceProbeError("本地服务响应过大。", code="response_too_large")
            return response.status, body
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(max_bytes + 1)
        except OSError:
            body = b""
        if len(body) > max_bytes:
            raise ServiceProbeError("本地服务响应过大。", code="response_too_large") from exc
        return exc.code, body
    except ServiceProbeError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            message = "本地服务响应超时。"
            code = "timeout"
        elif isinstance(reason, ConnectionRefusedError):
            message = "本地服务未响应。"
            code = "unreachable"
        else:
            message = f"无法连接本地服务：{reason}"
            code = "unreachable"
        raise ServiceProbeError(message, code=code) from exc


def _read_local_token(root: Path) -> str | None:
    path = _state_dir(root) / "local_token"
    try:
        with path.open(encoding="utf-8") as handle:
            token = handle.read(MAX_TOKEN_BYTES + 1).strip()
    except (OSError, UnicodeError):
        return None
    if not 16 <= len(token) <= MAX_TOKEN_BYTES:
        return None
    return token


# ---------------------------------------------------------------------------
# Structured probing / ownership
# ---------------------------------------------------------------------------


@dataclass
class ServiceProbe:
    port: int
    reachable: bool = False
    ready: bool = False
    owned: bool = False
    legacy: bool = False
    foreign: bool = False
    unverified: bool = False
    starting: bool = False
    ownership: str = "none"
    version: dict | None = None
    health: dict | None = None
    health_status: int | None = None
    server_instance_id: str | None = None
    project_instance_id: str | None = None
    current_version: str | None = None
    error: str | None = None
    error_code: str | None = None

    @property
    def matches_root(self) -> bool:
        return self.owned

    def as_dict(self) -> dict:
        return {
            "port": self.port,
            "reachable": self.reachable,
            "ready": self.ready,
            "owned": self.owned,
            "matches_root": self.matches_root,
            "legacy": self.legacy,
            "foreign": self.foreign,
            "unverified": self.unverified,
            "starting": self.starting,
            "ownership": self.ownership,
            "version": self.version,
            "health": self.health,
            "health_status": self.health_status,
            "server_instance_id": self.server_instance_id,
            "project_instance_id": self.project_instance_id,
            "current_version": self.current_version,
            "error": self.error,
            "error_code": self.error_code,
        }


def _legacy_service_matches(
    root: Path,
    port: int,
    version: Mapping[str, Any],
    *,
    timeout: float,
    max_bytes: int,
    opener: Any | None,
) -> bool:
    """Verify a pre-project-ID server using local evidence only.

    The token is compared locally against the homepage and never sent, logged
    or changed.
    """
    root = Path(root)
    if not runtime_is_busy(root):
        return False
    try:
        state = _read_small_json(_state_dir(root) / SERVER_STATE_NAME, limit=8192)
        state_launch_id = state.get("launch_id") if isinstance(state, dict) else None
        if (
            not isinstance(state_launch_id, str)
            or not LAUNCH_ID_PATTERN.fullmatch(state_launch_id)
            or state_launch_id != version.get("server_instance_id")
        ):
            return False
        with (_state_dir(root) / "local_token").open(encoding="utf-8") as handle:
            expected = handle.read(MAX_TOKEN_BYTES + 1).strip()
        if not 16 <= len(expected) <= MAX_TOKEN_BYTES:
            return False
        status, body = fetch_local(
            port,
            "/",
            timeout=timeout,
            max_bytes=max_bytes,
            opener=opener,
        )
        if status != 200:
            return False
        try:
            html = body.decode("utf-8")
        except UnicodeError:
            return False
        match = HOMEPAGE_TOKEN_PATTERN.search(html)
        if not match:
            return False
        try:
            page_token = json.loads(match.group(1))
        except (ValueError, TypeError):
            return False
        if not isinstance(page_token, str):
            return False
        return secrets.compare_digest(
            page_token.encode("utf-8"), expected.encode("utf-8")
        )
    except (OSError, ValueError, ServiceProbeError, UnicodeError):
        return False


def _parse_json_object(body: bytes) -> dict | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def probe_service(
    root: Path,
    port: int,
    *,
    timeout: float = LOCAL_REQUEST_TIMEOUT,
    max_bytes: int = MAX_LOCAL_RESPONSE_BYTES,
    opener: Any | None = None,
) -> ServiceProbe:
    """Probe ``/api/version`` and ``/healthz`` and classify the service."""
    root = Path(root)
    result = ServiceProbe(port=int(port))
    try:
        status, body = fetch_local(
            port,
            "/api/version",
            timeout=timeout,
            max_bytes=max_bytes,
            opener=opener,
        )
    except ServiceProbeError as exc:
        result.error = str(exc)
        result.error_code = exc.code
        return result
    if status != 200:
        result.error = f"HTTP {status}"
        result.error_code = "http"
        return result
    version = _parse_json_object(body)
    if version is None:
        result.error = "服务版本信息无效。"
        result.error_code = "invalid_json"
        return result
    result.reachable = True
    result.version = dict(version)
    server_instance_id = version.get("server_instance_id")
    if isinstance(server_instance_id, str) and server_instance_id:
        result.server_instance_id = server_instance_id
    current_version = version.get("current_version")
    if isinstance(current_version, str):
        result.current_version = current_version

    expected_project = project_instance_id(root)
    if "project_instance_id" in version:
        project_id = version.get("project_instance_id")
        result.legacy = False
        if isinstance(project_id, str):
            result.project_instance_id = project_id
        if not isinstance(project_id, str) or not PROJECT_ID_PATTERN.fullmatch(project_id):
            result.unverified = True
            result.ownership = "unverified"
            result.error = "无法确认服务归属。"
            result.error_code = "unverified"
            return result
        if project_id != expected_project:
            result.foreign = True
            result.ownership = "foreign"
            return result
        result.owned = True
    else:
        result.legacy = True
        if version.get("repo") != REPOSITORY:
            result.foreign = True
            result.ownership = "foreign"
            return result
        if not _legacy_service_matches(
            root,
            port,
            version,
            timeout=timeout,
            max_bytes=max_bytes,
            opener=opener,
        ):
            result.unverified = True
            result.ownership = "unverified"
            result.error = "无法确认旧版服务归属。"
            result.error_code = "unverified"
            return result
        result.owned = True

    try:
        health_status, health_body = fetch_local(
            port,
            "/healthz",
            timeout=timeout,
            max_bytes=max_bytes,
            opener=opener,
        )
    except ServiceProbeError as exc:
        result.starting = True
        result.ownership = "starting"
        result.error = str(exc)
        result.error_code = exc.code
        return result
    result.health_status = health_status
    if health_status not in (200, 503):
        result.starting = True
        result.ownership = "starting"
        result.error = f"HTTP {health_status}"
        result.error_code = "http"
        return result
    health = _parse_json_object(health_body)
    if health is None:
        result.starting = True
        result.ownership = "starting"
        result.error = "服务健康信息无效。"
        result.error_code = "invalid_json"
        return result
    result.health = dict(health)
    version_server_id = version.get("server_instance_id")
    identity_consistent = (
        isinstance(version_server_id, str)
        and bool(version_server_id)
        and health.get("server_instance_id") == version_server_id
    )
    if not result.legacy:
        identity_consistent = identity_consistent and (
            health.get("project_instance_id") == version.get("project_instance_id")
        )
    if health.get("ready") is True and identity_consistent:
        result.ready = True
        result.starting = False
        result.ownership = "legacy" if result.legacy else "owned"
    else:
        result.starting = True
        result.ownership = "starting"
    return result


def existing_service_ready(
    root: Path, port: int, *, timeout: float = LOCAL_REQUEST_TIMEOUT
) -> bool:
    """Compatibility wrapper around :func:`probe_service`."""
    probe = probe_service(root, port, timeout=timeout)
    return bool(probe.ready and probe.owned)


@dataclass
class OwnershipAssessment:
    mode: str
    probe: ServiceProbe
    marker: dict | None
    marker_matches: bool
    desktop_locked: bool


def assess_service(
    root: Path,
    port: int,
    *,
    probe: ServiceProbe | None = None,
    desktop_locked: bool | None = None,
) -> OwnershipAssessment:
    """Classify an existing service as owned/external/orphan for the desktop host."""
    root = Path(root)
    if probe is None:
        probe = probe_service(root, port)
    marker = read_owner_marker(root)
    marker_matches = bool(
        marker is not None
        and probe.server_instance_id
        and _valid_identifier(marker.get("server_instance_id"))
        and secrets.compare_digest(
            marker["server_instance_id"], probe.server_instance_id
        )
    )
    if desktop_locked is None:
        desktop_locked = desktop_lock_busy(root)
    if not probe.reachable or probe.ownership == "none":
        mode = "none"
    elif probe.foreign:
        mode = "foreign"
    elif probe.unverified:
        mode = "unverified"
    elif probe.owned:
        if not probe.ready:
            mode = "starting"
        elif marker_matches:
            mode = "owned" if desktop_locked else "orphan"
        else:
            mode = "external"
    else:
        mode = "none"
    return OwnershipAssessment(
        mode=mode,
        probe=probe,
        marker=marker,
        marker_matches=marker_matches,
        desktop_locked=bool(desktop_locked),
    )


# ---------------------------------------------------------------------------
# Starting and waiting for readiness
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ServerCommand:
    command: list[str]
    env: dict[str, str]
    cwd: Path
    creationflags: int
    start_new_session: bool


def build_server_command(
    python: Path | str,
    root: Path,
    port: int,
    *,
    launch_id: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> ServerCommand:
    if not valid_port(port):
        raise LauncherError("端口必须是 1 至 65535 的整数。")
    root = Path(root)
    launch_id = launch_id or uuid.uuid4().hex
    command = [str(python), "-u", "-m", "uvicorn", "main:app"]
    environment = dict(os.environ if environ is None else environ)
    environment["QSMITH_LAUNCH_ID"] = launch_id
    environment["MATHBANK_LAUNCH_ID"] = launch_id
    creationflags = 0
    start_new_session = False
    if os.name == "nt":
        # A reset on Windows Proactor transports can skip server._detach()
        # and leave Uvicorn waiting indefinitely in server.wait_closed().
        command.extend(["--loop", "asyncio:SelectorEventLoop"])
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        start_new_session = True
    command.extend(["--host", "127.0.0.1", "--port", str(port)])
    return ServerCommand(
        command=command,
        env=environment,
        cwd=root,
        creationflags=creationflags,
        start_new_session=start_new_session,
    )


@dataclass
class ServiceHandle:
    child: Any
    launch_id: str
    url: str
    port: int
    log_path: Path
    mode: str = "owned"
    root: Path | None = None
    remember_port: bool = False

    @property
    def pid(self) -> int | None:
        pid = getattr(self.child, "pid", None)
        return pid if type(pid) is int else None


def start_service(
    root: Path,
    python: Path | str,
    port: int,
    *,
    launch_id: str | None = None,
    log_name: str = "server.log",
    mode: str = "owned",
    extra_env: Mapping[str, str] | None = None,
    popen: Callable[..., Any] | None = None,
    remember_port: bool = False,
    auto_recover: bool = True,
) -> ServiceHandle:
    """Recover interrupted updates, then spawn uvicorn without waiting."""
    root = Path(root)
    if auto_recover:
        recover_pending_update(root, python=python)
    state_dir = _state_dir(root)
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LauncherError("无法写入程序运行状态目录，请检查程序目录的写入权限。") from exc
    log_path = state_dir / log_name
    launch_id = launch_id or uuid.uuid4().hex
    config = build_server_command(python, root, port, launch_id=launch_id)
    if extra_env:
        config.env.update({str(key): str(value) for key, value in extra_env.items()})
    spawn = subprocess.Popen if popen is None else popen
    options: dict[str, Any] = {
        "cwd": config.cwd,
        "env": config.env,
        "stdin": subprocess.DEVNULL,
    }
    if config.creationflags:
        options["creationflags"] = config.creationflags
    if config.start_new_session:
        options["start_new_session"] = True
    try:
        with log_path.open("wb") as output:
            child = spawn(config.command, stdout=output, stderr=output, **options)
    except OSError as exc:
        raise LauncherError("无法启动题库服务进程，请检查 Python 环境和程序目录。") from exc
    # Optional support information only; never read or use it to control a PID.
    with contextlib.suppress(OSError, TypeError, AttributeError):
        (_state_dir(root) / SERVER_STATE_NAME).write_text(
            json.dumps({"pid": child.pid, "launch_id": launch_id}),
            encoding="utf-8",
        )
    return ServiceHandle(
        child=child,
        launch_id=launch_id,
        url=f"http://127.0.0.1:{port}",
        port=port,
        log_path=log_path,
        mode=mode,
        root=root,
        remember_port=remember_port,
    )


@dataclass
class ReadyResult:
    ok: bool
    detail: str
    probe: ServiceProbe | None = None
    child_exited: bool = False
    exit_code: int | None = None
    cancelled: bool = False
    timed_out: bool = False


def wait_until_ready(
    handle: ServiceHandle,
    timeout: float = DEFAULT_WAIT_TIMEOUT,
    *,
    cancel_event: Any | None = None,
    remember_port: bool = False,
    poll_interval: float = 0.5,
) -> ReadyResult:
    """Wait for ``handle.launch_id`` to answer ready; never stops the child."""
    root = Path(handle.root) if handle.root is not None else Path(".")
    deadline = time.monotonic() + max(0.0, float(timeout))
    detail = "服务尚未响应"
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return ReadyResult(False, "已取消等待服务启动。", cancelled=True)
        probe = probe_service(root, handle.port)
        if probe.ready and probe.server_instance_id == handle.launch_id:
            if remember_port or getattr(handle, "remember_port", False):
                _store_remembered_port(root, handle.port)
            return ReadyResult(True, "ready", probe=probe)
        if probe.ready and probe.server_instance_id != handle.launch_id:
            detail = "端口上已有另一份题库服务"
        elif probe.error:
            detail = probe.error
        elif probe.starting:
            detail = "服务尚未就绪"
        else:
            detail = "服务尚未响应"
        poll = getattr(handle.child, "poll", None)
        code = poll() if callable(poll) else None
        if code not in (None, 0):
            return ReadyResult(
                False,
                f"服务进程已退出（退出码 {code}）：{detail}",
                probe=probe,
                child_exited=True,
                exit_code=code,
            )
        if time.monotonic() >= deadline:
            return ReadyResult(
                False,
                f"等待服务启动超过 {int(timeout)} 秒：{detail}",
                probe=probe,
                timed_out=True,
            )
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, remaining) if remaining > 0 else 0)


# ---------------------------------------------------------------------------
# Graceful shutdown and waiting
# ---------------------------------------------------------------------------


@dataclass
class ShutdownResult:
    ok: bool
    status: str
    http_status: int
    detail: str
    response: dict | None = None


def request_shutdown(
    handle: ServiceHandle,
    root: Path,
    timeout: float = 10.0,
    *,
    opener: Any | None = None,
) -> ShutdownResult:
    """POST ``/api/shutdown`` with the in-memory token and both launch headers."""
    root = Path(root)
    token = _read_local_token(root)
    if token is None:
        raise ShutdownError("无法读取本地关闭凭据，未发送关闭请求。")
    launch_id = getattr(handle, "launch_id", None)
    if not _valid_identifier(launch_id):
        raise ShutdownError("缺少服务实例标识，未发送关闭请求。")
    headers = {
        "X-Local-Token": token,
        "X-QSmith-Launch-ID": launch_id,
        "X-MathBank-Launch-ID": launch_id,
    }
    try:
        status, body = fetch_local(
            handle.port,
            "/api/shutdown",
            timeout=timeout,
            opener=opener,
            headers=headers,
            data=b"",
        )
    except ServiceProbeError as exc:
        raise ShutdownError(str(exc)) from exc
    if status != 200:
        if status == 403:
            detail = "关闭服务请求被拒绝（HTTP 403），请检查服务实例是否一致。"
        elif status == 409:
            detail = "服务实例已变化（HTTP 409），关闭请求未生效。"
        else:
            detail = f"关闭服务请求失败（HTTP {status}）。"
        raise ShutdownError(detail)
    payload = _parse_json_object(body)
    status_name = ""
    detail = "关闭请求已接受。"
    if payload is not None:
        if isinstance(payload.get("status"), str):
            status_name = payload["status"]
        if isinstance(payload.get("message"), str):
            detail = payload["message"]
    return ShutdownResult(
        ok=True,
        status=status_name,
        http_status=status,
        detail=detail,
        response=payload,
    )


@dataclass
class ShutdownWaitResult:
    ok: bool
    child_exited: bool
    lock_released: bool
    port_released: bool
    cancelled: bool
    timed_out: bool
    waited_ms: int
    exit_code: int | None = None
    detail: str = ""


def _child_exited(child: Any) -> tuple[bool, int | None]:
    if child is None:
        return True, None
    poll = getattr(child, "poll", None)
    code = poll() if callable(poll) else None
    return code is not None, code


def wait_for_shutdown(
    root: Path,
    handle: ServiceHandle | None = None,
    timeout: float = SHUTDOWN_WAIT_TIMEOUT,
    *,
    port: int | None = None,
    cancel_event: Any | None = None,
    poll_interval: float = 0.1,
) -> ShutdownWaitResult:
    """Wait for the child to exit, ``runtime.lock`` to clear and the port to free."""
    root = Path(root)
    child = None if handle is None else getattr(handle, "child", None)
    target_port = handle.port if handle is not None else port
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout))
    while True:
        exited, exit_code = _child_exited(child)
        lock_released = not runtime_is_busy(root)
        port_released = True if target_port is None else not port_in_use(target_port)
        ok = exited and lock_released and port_released
        waited_ms = int((time.monotonic() - started) * 1000)
        if ok:
            return ShutdownWaitResult(
                True,
                exited,
                lock_released,
                port_released,
                False,
                False,
                waited_ms,
                exit_code,
                "服务已停止。",
            )
        if cancel_event is not None and cancel_event.is_set():
            return ShutdownWaitResult(
                False,
                exited,
                lock_released,
                port_released,
                True,
                False,
                waited_ms,
                exit_code,
                "已取消等待服务关闭。",
            )
        if time.monotonic() >= deadline:
            pending = []
            if not exited:
                pending.append("服务进程未退出")
            if not lock_released:
                pending.append("运行锁仍被占用")
            if not port_released:
                pending.append(f"端口 {target_port} 仍被占用")
            return ShutdownWaitResult(
                False,
                exited,
                lock_released,
                port_released,
                False,
                True,
                waited_ms,
                exit_code,
                "等待服务关闭超时：" + "，".join(pending),
            )
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, remaining) if remaining > 0 else 0)


def pid_alive(pid: int) -> bool:
    """Check process liveness; updater use only, never a launcher control input."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@dataclass
class ServiceExitResult:
    ok: bool
    pid_exited: bool
    lock_released: bool
    waited_ms: int
    timed_out: bool
    cancelled: bool
    detail: str = ""


def wait_for_service_exit(
    root: Path,
    timeout: float = UPDATE_WAIT_TIMEOUT,
    pid: int = 0,
    *,
    cancel_event: Any | None = None,
    poll_interval: float = 0.5,
) -> ServiceExitResult:
    """Wait until the updater may replace files: service PID gone, lock free.

    This check is for the updater transaction only; the launcher never reads or
    controls old PIDs.  The lock is probed and released, not held here.
    """
    root = Path(root)
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout))
    while True:
        pid_exited = True if not pid else not pid_alive(pid)
        lock_released = not runtime_is_busy(root)
        waited_ms = int((time.monotonic() - started) * 1000)
        if pid_exited and lock_released:
            return ServiceExitResult(
                True, True, True, waited_ms, False, False, "服务已退出且运行锁已释放。"
            )
        if cancel_event is not None and cancel_event.is_set():
            return ServiceExitResult(
                False,
                pid_exited,
                lock_released,
                waited_ms,
                False,
                True,
                "已取消等待服务退出。",
            )
        if time.monotonic() >= deadline:
            pending = []
            if not pid_exited:
                pending.append("服务进程仍在运行")
            if not lock_released:
                pending.append("运行锁仍被占用")
            return ServiceExitResult(
                False,
                pid_exited,
                lock_released,
                waited_ms,
                True,
                False,
                "等待服务退出超时：" + "，".join(pending),
            )
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, remaining) if remaining > 0 else 0)
