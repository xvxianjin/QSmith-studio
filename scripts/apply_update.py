"""Apply a downloaded QSmith Studio Windows release over the installation.

Started by ``qsmith.runtime.self_update`` from a copied Python runtime after
the service has been asked to stop. Standard library only, so it can run
outside the application tree while ``python/`` is being replaced.

The updater loads ``release_overlay.py``, ``release_policy.py`` and (when
present) ``local_lifecycle.py`` only from its own runner directory or the
staged release. The old installation directory is never added to the import
path, so a stale copy of a helper module there cannot hijack an update.

Transaction outline (all while holding ``update.lock`` and, once the service
has exited, ``runtime.lock`` until the state is committed or rolled back):

1. verify the staged manifest and every staged file hash;
2. wait for ``--wait-pid`` to exit, acquire ``runtime.lock`` and wait for the
   desktop host lock/PID to be released;
3. back up every file that will be replaced or deleted (overlay deletions are
   reported through ``before_delete``) into a unique
   ``.system_generated/updates/backups/<uuid>`` directory;
4. atomically replace files one by one, then run the release overlay to verify
   the installed manifest and remove obsolete files;
5. mark ``state.json`` committed and clean up. Any failure restores replaced
   files, removes created files and restores deleted files.

``--recover --root <dir>`` resumes/rolls back an unfinished transaction from
``state.json``. If restoration fails, the backup is kept and a clear error is
returned; the updater refuses to start a half-updated installation.

Usage (internal):
    python apply_update.py --root <安装目录> --staged <已解压新版目录>
    python apply_update.py --recover --root <安装目录> [--no-dialog] [--no-desktop-wait]
    python apply_update.py --self-check

Headless contract for ``--recover``: exit code 0 means no active transaction
remains (or it was rolled back); exit code 1 means recovery failed and the
installation must not be started.  With ``--no-dialog`` (or environment
``QSMITH_UPDATER_NO_DIALOG=1`` / ``QSMITH_NO_DIALOG=1``) no native dialog is
opened; a sanitized Chinese error summary and the update log path are written
to stderr.  Progress and error lines on stdout are always sanitized.  The
pending-restart marker is cleared on success and on failure before exit.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _datetime
import errno
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path, PurePosixPath

PLATFORM = "windows-x64"
MANIFEST_NAME = "RELEASE-MANIFEST.json"
STATE_DIRECTORY = ".system_generated"
UPDATES_RELATIVE = PurePosixPath(STATE_DIRECTORY) / "updates"
STATE_NAME = "state.json"
UPDATE_LOG_NAME = "update.log"
READY_NAME = "updater-ready.json"
PENDING_RESTART_NAME = "pending-restart.json"
BACKUPS_DIRECTORY_NAME = "backups"
OVERLAY_STATE_FILES = (
    "installed-release-manifest.json",
    "installed-release-manifest.sha256",
)
OVERLAY_STATE_BACKUP_DIRECTORY = "_overlay_state"
LAUNCHER_BAT = "启动QSmith Studio.bat"
DESKTOP_EXE = "QSmith Studio.exe"
WAIT_SECONDS = 180
LOCK_TIMEOUT_SECONDS = 90
COPY_RETRIES = 20
COPY_RETRY_DELAY = 0.5
POLL_INTERVAL = 0.1
MAX_JSON_BYTES = 1024 * 1024
LEGACY_SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")
LEGACY_UPGRADE_MESSAGE = (
    "检测到旧版 3.x 安装目录，QSmith Studio 4.0.0 不能原地一键更新。\n\n"
    "本次更新已取消，未修改程序文件或题库数据。\n"
    "请先完整备份旧目录并关闭旧版服务，再把新版安装包解压到全新的空目录运行；"
    "旧目录请原样保留用于回滚。"
)
ACTIVE_PHASES = frozenset(
    {"prepared", "backed-up", "replacing", "verifying", "rollback"}
)

_TOKEN_PATTERN = re.compile(
    r"(?i)(X-Local-Token\s*[:=]\s*|Bearer\s+)([A-Za-z0-9._~+/=-]{8,})"
)


class UpdateError(RuntimeError):
    """An expected update failure that should be reported to the user."""


class UpdateRollbackError(UpdateError):
    """The old version could not be restored; the backup path is kept."""


class LegacyUpdateBlocked(UpdateError):
    """A pre-4.0 installation cannot be updated in place."""


def _now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat(
        timespec="seconds"
    )


def updates_directory(root: Path) -> Path:
    return Path(root) / STATE_DIRECTORY / "updates"


def state_path(root: Path) -> Path:
    return updates_directory(root) / STATE_NAME


def update_log_path(root: Path) -> Path:
    return updates_directory(root) / UPDATE_LOG_NAME


def pending_restart_path(root: Path) -> Path:
    return updates_directory(root) / PENDING_RESTART_NAME


def ready_path(root: Path) -> Path:
    return updates_directory(root) / READY_NAME


# ---------------------------------------------------------------------------
# Logging and user notification (never logs tokens, command lines or content)


def _load_redaction_secrets(root: Path | None) -> tuple[str, ...]:
    """Read the local token only so it can be redacted from logs.

    The value is kept in memory for the sanitizer and is never written,
    returned, or passed to subprocesses.
    """
    if root is None:
        return ()
    token_path = Path(root) / STATE_DIRECTORY / "local_token"
    try:
        metadata = token_path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 8192:
            return ()
        value = token_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ()
    return (value,) if len(value) >= 8 else ()


def _sanitize_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, "[REDACTED]")
    return _TOKEN_PATTERN.sub(r"\1[REDACTED]", result)


def _redact_for_root(root: Path, text: str) -> str:
    return _sanitize_text(text, _load_redaction_secrets(root))


class UpdateLogger:
    """Plain-text, redacted updater log at a fixed documented path."""

    def __init__(self, log_path: Path, secrets: tuple[str, ...] = ()):
        self.log_path = Path(log_path)
        self.secrets = tuple(secret for secret in secrets if secret)

    def sanitize(self, message) -> str:
        return _sanitize_text(message, self.secrets)

    def __call__(self, message) -> None:
        text = self.sanitize(message)
        try:
            print(text, flush=True)
        except (OSError, ValueError):
            pass
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(
                    time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n"
                )
        except OSError:
            pass

    def exception(self) -> None:
        formatted = traceback.format_exc()
        for line in self.sanitize(formatted).rstrip().splitlines():
            self(line)


def _log_message(log, message) -> None:
    sanitize = getattr(log, "sanitize", None)
    text = sanitize(message) if callable(sanitize) else str(message)
    try:
        log(text)
    except Exception:
        pass


def _show_error_dialog(message: str, root: Path | None = None) -> bool:
    """Show a native error dialog without ``input()``; degrade safely."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        text = str(message)[:4000]
        ctypes.windll.user32.MessageBoxW(
            None, text, "QSmith Studio 更新", 0x00000010
        )
        return True
    except Exception:
        return False


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _dialogs_suppressed(no_dialog: bool = False) -> bool:
    return bool(no_dialog) or _env_flag("QSMITH_UPDATER_NO_DIALOG") or _env_flag(
        "QSMITH_NO_DIALOG"
    )


def _report_error(message: str, root: Path, log, *, no_dialog: bool) -> None:
    """Show a native dialog, or write the sanitized summary to stderr."""
    sanitize = getattr(log, "sanitize", None)
    text = sanitize(str(message)) if callable(sanitize) else str(message)
    if not no_dialog:
        _show_error_dialog(text, root)
        return
    try:
        print(text, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------------------
# File locks, PID checks and desktop-host waiting (standard library only)


def _is_retryable_os_error(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerror = getattr(exc, "winerror", None)
    if winerror in {5, 32, 33}:
        return True
    return exc.errno in {errno.EACCES, errno.EPERM, errno.EBUSY}


class HeldFileLock:
    """Non-reentrant exclusive byte lock compatible with the app locks.

    The same 1-byte CRT/``msvcrt.locking`` lock is used by the server for
    ``runtime.lock`` and by ``self_update`` for ``update.lock``.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._handle = None

    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
        except OSError:
            return False
        try:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
                os.fsync(handle.fileno())
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()


def _unlink_any(path: Path) -> None:
    """Remove a file, symlink, or Windows directory junction without following."""
    try:
        path.unlink()
    except PermissionError:
        path.rmdir()


def _acquire_file_lock(
    path: Path, timeout: float, *, label: str, poll_interval: float = POLL_INTERVAL
) -> HeldFileLock:
    deadline = time.monotonic() + max(0.0, float(timeout))
    lock = HeldFileLock(path)
    while True:
        if lock.acquire():
            return lock
        if time.monotonic() >= deadline:
            raise UpdateError(label)
        time.sleep(min(poll_interval, max(0.01, deadline - time.monotonic())))


def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_ulong,
            ]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_json_limited(path: Path, label: str) -> dict | None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UpdateError(f"无法读取 {label}") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise UpdateError(f"{label} 不是普通文件")
    if metadata.st_size > MAX_JSON_BYTES:
        raise UpdateError(f"{label} 过大")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def read_pending_restart(root: Path) -> dict | None:
    return _read_json_limited(pending_restart_path(root), "pending-restart.json")


def clear_pending_restart(root: Path, modules=None) -> bool:
    lifecycle = getattr(modules, "lifecycle", None) if modules is not None else None
    if lifecycle is not None and hasattr(lifecycle, "clear_pending_restart"):
        try:
            return bool(lifecycle.clear_pending_restart(root))
        except Exception:
            pass
    path = pending_restart_path(root)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    if stat.S_ISDIR(metadata.st_mode):
        return False
    try:
        path.unlink()
        return True
    except OSError:
        return False


def _write_ready_file(
    root: Path,
    stage: str,
    *,
    source: str,
    version: str = "",
    ready_file: Path | None = None,
) -> None:
    path = Path(ready_file) if ready_file is not None else ready_path(root)
    payload = {
        "v": 1,
        "stage": stage,
        "pid": os.getpid(),
        "source_mode": source,
        "version": version,
        "updated_at": _now(),
    }
    _atomic_write_json(path, payload)


def _wait_for_desktop_release(
    root: Path, timeout: float, log=None, poll_interval: float = 0.5
) -> None:
    """Wait until the desktop host PID and ``desktop.lock`` are released."""
    state_file = Path(root) / STATE_DIRECTORY / "desktop-state.json"
    lock_file = Path(root) / STATE_DIRECTORY / "desktop.lock"
    deadline = time.monotonic() + max(0.0, float(timeout))
    notified = False
    while True:
        busy = False
        state = _read_json_limited(state_file, "desktop-state.json")
        if state is not None:
            try:
                host_pid = int(state.get("pid") or 0)
            except (TypeError, ValueError):
                host_pid = 0
            if host_pid > 0 and pid_alive(host_pid):
                busy = True
        try:
            metadata = lock_file.lstat()
        except FileNotFoundError:
            metadata = None
        except OSError:
            metadata = None
        if metadata is not None:
            if stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode):
                raise UpdateError("desktop.lock 不是普通文件")
            probe = HeldFileLock(lock_file)
            if probe.acquire():
                probe.release()
            else:
                busy = True
        if not busy:
            return
        if not notified:
            _log_message(log, "正在等待桌面应用退出并释放文件...")
            notified = True
        if time.monotonic() >= deadline:
            raise UpdateError(
                "等待 QSmith Studio 桌面应用退出超时，请关闭桌面窗口后重试更新。"
            )
        time.sleep(min(poll_interval, max(0.01, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# Import isolation: only the runner directory or staged release may be loaded


def _is_within(path: Path, parent: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except (OSError, ValueError):
        return False


def _module_search_paths(runner_dir: Path, staged: Path | None) -> dict[str, list[Path]]:
    runner = Path(runner_dir).resolve()
    paths: dict[str, list[Path]] = {
        "release_policy": [runner / "release_policy.py"],
        "release_overlay": [runner / "release_overlay.py"],
        "local_lifecycle": [runner / "local_lifecycle.py"],
    }
    if staged is not None:
        staged = Path(staged).resolve()
        paths["release_policy"].append(
            staged / "qsmith" / "runtime" / "release_policy.py"
        )
        paths["release_overlay"].append(
            staged / "scripts" / "release_overlay.py"
        )
        paths["local_lifecycle"].append(
            staged / "scripts" / "local_lifecycle.py"
        )
    # Repository checkout test layout: scripts/ beside qsmith/runtime/.
    # During a real runner execution the flat runner copies always exist and
    # this branch is never needed; it never resolves an old install's scripts.
    if runner.name == "scripts":
        repository = runner.parent
        for name in ("release_policy",):
            paths[name].append(
                repository / "qsmith" / "runtime" / "release_policy.py"
            )
        for name in ("release_overlay", "local_lifecycle"):
            paths[name].append(repository / "scripts" / f"{name}.py")
    return paths


def _find_module_path(name: str, runner_dir: Path, staged: Path | None) -> Path | None:
    runner_root = Path(runner_dir).resolve()
    allowed_roots = [runner_root]
    if runner_root.name == "scripts":
        # Repository checkout layout (tests/development only); never used by
        # the real flat updater runner inside the installation.
        allowed_roots.append(runner_root.parent / "qsmith" / "runtime")
    if staged is not None:
        allowed_roots.append(Path(staged).resolve())
    for candidate in _module_search_paths(runner_dir, staged).get(name, ()):  # type: ignore[union-attr]
        if not candidate.is_file():
            continue
        if not any(_is_within(candidate, root) for root in allowed_roots):
            raise UpdateError(f"更新器拒绝从不安全的位置加载 {name}")
        try:
            metadata = candidate.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            continue
        return candidate
    return None


def _load_overlay(path: Path):
    spec = importlib.util.spec_from_file_location("qsmith_release_overlay", path)
    if spec is None or spec.loader is None:
        raise UpdateError("无法加载 release_overlay.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_module_explicit(name: str, path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise UpdateError(f"无法加载 {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


class UpdaterModules:
    def __init__(self, policy, overlay, lifecycle, paths):
        self.policy = policy
        self.overlay = overlay
        self.lifecycle = lifecycle
        self.paths = paths


def _filtered_sys_path(runner_dir: Path, staged: Path | None) -> list[str]:
    runner = Path(runner_dir).resolve()
    try:
        cwd = Path.cwd().resolve()
    except OSError:
        cwd = None
    kept: list[str] = []
    for entry in sys.path:
        if not entry:
            continue
        try:
            resolved = Path(entry).resolve()
        except OSError:
            continue
        if resolved == runner:
            continue
        if staged is not None and (
            resolved == Path(staged).resolve()
            or _is_within(resolved, Path(staged))
        ):
            continue
        if cwd is not None and resolved == cwd:
            continue
        # Never let another application copy's qsmith/ or scripts/ package
        # satisfy an import while the runner is doing an update.
        if any(
            (resolved / marker).is_file()
            for marker in (
                "qsmith/__init__.py",
                "scripts/release_overlay.py",
                "release_overlay.py",
                "release_policy.py",
                "local_lifecycle.py",
                "apply_update.py",
            )
        ):
            continue
        if resolved == runner.parent and (
            resolved / "scripts" / "apply_update.py"
        ).is_file():
            continue
        kept.append(entry)
    return [str(runner), *kept]


@contextlib.contextmanager
def _isolated_modules(
    runner_dir: Path, staged: Path | None, root: Path | None = None
):
    runner_dir = Path(runner_dir).resolve()
    saved_path = list(sys.path)
    saved_dont_write_bytecode = sys.dont_write_bytecode
    managed_names = (
        "release_policy",
        "release_overlay",
        "local_lifecycle",
        "qsmith_release_overlay",
    )
    saved_modules = {name: sys.modules.get(name) for name in managed_names}
    sys.path[:] = _filtered_sys_path(runner_dir, staged)
    sys.dont_write_bytecode = True
    try:
        for name in managed_names:
            sys.modules.pop(name, None)
        policy_path = _find_module_path("release_policy", runner_dir, staged)
        if policy_path is None:
            raise UpdateError("更新器缺少 release_policy.py，无法继续。")
        policy = _load_module_explicit("release_policy", policy_path, "release_policy")
        overlay_path = _find_module_path("release_overlay", runner_dir, staged)
        if overlay_path is None:
            raise UpdateError("更新器缺少 release_overlay.py，无法继续。")
        overlay = _load_overlay(overlay_path)
        lifecycle_path = _find_module_path("local_lifecycle", runner_dir, staged)
        lifecycle = None
        if lifecycle_path is not None:
            lifecycle = _load_module_explicit(
                "local_lifecycle", lifecycle_path, "local_lifecycle"
            )
        paths = {
            "release_policy": policy_path,
            "release_overlay": overlay_path,
            "local_lifecycle": lifecycle_path,
        }
        yield UpdaterModules(policy, overlay, lifecycle, paths)
    finally:
        sys.dont_write_bytecode = saved_dont_write_bytecode
        sys.path[:] = saved_path
        for name in managed_names:
            previous = saved_modules.get(name)
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


# ---------------------------------------------------------------------------
# Relative path, parent and staged tree safety


def _validate_relative(modules: UpdaterModules, value, label: str) -> PurePosixPath:
    policy = getattr(modules, "policy", None)
    if policy is not None and hasattr(policy, "validate_relative_path"):
        return policy.validate_relative_path(value, label)
    overlay = modules.overlay
    return overlay._relative_path(value, label)


def _has_safe_parent(modules: UpdaterModules, root: Path, target: Path) -> bool:
    policy = getattr(modules, "policy", None)
    if policy is not None and hasattr(policy, "path_has_local_parent"):
        return bool(policy.path_has_local_parent(root, target))
    return bool(modules.overlay._has_local_parent(root, target))


def _is_link_path(modules: UpdaterModules, path: Path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    policy = getattr(modules, "policy", None)
    if policy is not None and hasattr(policy, "metadata_is_link_or_junction"):
        return bool(policy.metadata_is_link_or_junction(metadata))
    return stat.S_ISLNK(metadata.st_mode)


def _ensure_safe_state_directories(
    root: Path, modules: UpdaterModules, *, create: bool = True
) -> bool:
    """Validate (and optionally create) ``.system_generated/updates/backups``."""
    root = Path(root)
    current = root
    for part in (STATE_DIRECTORY, "updates", BACKUPS_DIRECTORY_NAME):
        child = current / part
        try:
            metadata = child.lstat()
        except FileNotFoundError:
            if not create:
                return False
            try:
                child.mkdir()
            except OSError as exc:
                raise UpdateError(f"无法创建更新状态目录：{part}") from exc
            current = child
            continue
        except OSError as exc:
            raise UpdateError(f"无法检查更新状态目录：{part}") from exc
        if _is_link_path(modules, child) or not stat.S_ISDIR(metadata.st_mode):
            raise UpdateError(f"程序运行状态目录不安全：{part}")
        if not _has_safe_parent(modules, root, child / "placeholder"):
            raise UpdateError(f"程序运行状态目录链接或越界：{part}")
        current = child
    return True


def _ensure_safe_parent(
    modules: UpdaterModules, root: Path, relative: PurePosixPath
) -> Path:
    current = Path(root)
    for part in relative.parts[:-1]:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            try:
                current.mkdir()
            except OSError as exc:
                raise UpdateError(f"无法创建目录：{relative}") from exc
            continue
        except OSError as exc:
            raise UpdateError(f"无法检查目录：{relative}") from exc
        if _is_link_path(modules, current) or not stat.S_ISDIR(metadata.st_mode):
            raise UpdateError(f"目标目录不安全或不是目录：{relative}")
        if not _has_safe_parent(modules, root, current / "placeholder"):
            raise UpdateError(f"目标目录链接或越界：{relative}")
    return current / relative.name


def _validate_staged_tree(
    staged: Path, entries: dict, modules: UpdaterModules
) -> None:
    expected = set(entries) | {MANIFEST_NAME}
    found: set[str] = set()
    for directory, subdirectories, filenames in os.walk(
        staged, topdown=True, followlinks=False
    ):
        directory_path = Path(directory)
        for name in list(subdirectories):
            child = directory_path / name
            relative = child.relative_to(staged).as_posix()
            if _is_link_path(modules, child):
                raise UpdateError(f"新版目录包含链接目录：{relative}")
        for name in filenames:
            child = directory_path / name
            relative = child.relative_to(staged).as_posix()
            try:
                metadata = child.lstat()
            except OSError as exc:
                raise UpdateError(f"无法检查新版文件：{relative}") from exc
            if _is_link_path(modules, child) or not stat.S_ISREG(metadata.st_mode):
                raise UpdateError(f"新版包含非普通文件：{relative}")
            found.add(relative)
    extra = sorted(found - expected)
    missing = sorted(expected - found)
    if extra:
        raise UpdateError(
            "新版目录包含清单未列出的文件：" + ", ".join(extra[:5])
        )
    if missing:
        raise UpdateError(
            "新版目录缺少清单文件：" + ", ".join(missing[:5])
        )


def _validate_staged(staged: Path, modules: UpdaterModules, log) -> tuple[bytes, dict, str]:
    overlay = modules.overlay
    try:
        content, entries, _ = overlay._load_manifest(
            staged / MANIFEST_NAME, PLATFORM, "staged manifest"
        )
        overlay._verify_files(staged, entries)
        _validate_staged_tree(staged, entries, modules)
    except Exception as exc:
        raise UpdateError(f"新版安装包校验失败：{exc}") from exc
    try:
        manifest = json.loads(content.decode("utf-8"))
        version = str(manifest.get("app_version") or "")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("新版清单无法解析") from exc
    return content, entries, version


# ---------------------------------------------------------------------------
# Transaction state and atomic writes


def _atomic_write_bytes(
    path: Path, content: bytes, *, retries: int | None = None
) -> None:
    retries = COPY_RETRIES if retries is None else retries
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    last_error: OSError | None = None
    for attempt in range(retries + 1):
        temporary = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
        try:
            with temporary.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            return
        except OSError as exc:
            last_error = exc
            with contextlib.suppress(OSError):
                temporary.unlink()
            if not _is_retryable_os_error(exc) or attempt == retries:
                raise
            time.sleep(COPY_RETRY_DELAY)
    if last_error is not None:
        raise last_error


def _atomic_write_json(path: Path, payload: dict) -> None:
    content = (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    _atomic_write_bytes(path, content)


def _read_state(root: Path) -> dict | None:
    path = state_path(root)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UpdateError("无法读取更新状态文件") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise UpdateError("更新状态文件不是普通文件")
    if metadata.st_size > MAX_JSON_BYTES:
        raise UpdateError("更新状态文件过大")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("更新状态文件已损坏，无法自动恢复") from exc
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        raise UpdateError("更新状态文件格式不受支持")
    return state


def _write_state(root: Path, state: dict) -> None:
    state["updated_at"] = _now()
    _atomic_write_json(state_path(root), state)


def _state_active(state: dict | None) -> bool:
    if not state:
        return False
    phase = state.get("phase")
    if phase in ACTIVE_PHASES:
        return True
    if phase == "failed":
        return not bool(state.get("rolled_back"))
    return False


def _backup_relative_path(state: dict, label: str) -> PurePosixPath:
    value = state.get("backup")
    if not isinstance(value, str) or not value:
        raise UpdateError(f"{label}中没有备份路径")
    relative = PurePosixPath(value)
    expected_prefix = (STATE_DIRECTORY, "updates", BACKUPS_DIRECTORY_NAME)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or "\\" in value
        or ":" in value
        or relative.parts[:3] != expected_prefix
        or len(relative.parts) < 4
    ):
        raise UpdateError("更新状态中的备份路径不安全")
    return relative


def _backup_directory(root: Path, state: dict) -> Path:
    relative = _backup_relative_path(state, "更新状态")
    return Path(root).joinpath(*relative.parts)


def _new_backup_directory(root: Path) -> tuple[str, Path]:
    backups = updates_directory(root) / BACKUPS_DIRECTORY_NAME
    backups.mkdir(parents=True, exist_ok=True)
    for _ in range(10):
        transaction_id = uuid.uuid4().hex
        candidate = backups / transaction_id
        try:
            candidate.mkdir()
            return transaction_id, candidate
        except FileExistsError:
            continue
    raise UpdateError("无法创建唯一的更新备份目录")


def _atomic_copy_file(
    source: Path,
    target: Path,
    *,
    modules: UpdaterModules | None = None,
    root: Path | None = None,
    retries: int | None = None,
) -> None:
    retries = COPY_RETRIES if retries is None else retries
    source = Path(source)
    target = Path(target)
    if modules is not None and root is not None:
        _ensure_safe_parent(modules, root, PurePosixPath(target.relative_to(root).as_posix()))
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
    last_error: OSError | None = None
    for attempt in range(retries + 1):
        temporary = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
        try:
            with source.open("rb") as source_handle, temporary.open(
                "xb"
            ) as target_handle:
                shutil.copyfileobj(source_handle, target_handle, 1024 * 1024)
                target_handle.flush()
                os.fsync(target_handle.fileno())
            os.replace(temporary, target)
            return
        except OSError as exc:
            last_error = exc
            with contextlib.suppress(OSError):
                temporary.unlink()
            if not _is_retryable_os_error(exc) or attempt == retries:
                raise
            time.sleep(COPY_RETRY_DELAY)
    if last_error is not None:
        raise last_error


def _backup_existing(
    root: Path,
    backup_dir: Path,
    relative: PurePosixPath,
    state: dict,
    modules: UpdaterModules,
):
    """Copy an existing file/link to the backup; return its kind or None."""
    target = Path(root).joinpath(*relative.parts)
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UpdateError(f"无法读取旧文件：{relative.as_posix()}") from exc
    if _is_link_path(modules, target):
        try:
            link_target = os.readlink(target)
        except OSError as exc:
            raise UpdateError(f"无法读取链接：{relative.as_posix()}") from exc
        state.setdefault("links", {})[relative.as_posix()] = link_target
        return "symlink"
    if not stat.S_ISREG(metadata.st_mode):
        raise UpdateError(f"目标路径不是普通文件：{relative.as_posix()}")
    destination = backup_dir.joinpath(*relative.parts)
    try:
        _atomic_copy_file(target, destination)
    except OSError as exc:
        raise UpdateError(f"备份旧文件失败：{relative.as_posix()}") from exc
    return "file"


def _backup_deleted(
    root: Path,
    backup_dir: Path,
    relative_value: str,
    state: dict,
    modules: UpdaterModules,
) -> None:
    relative = _validate_relative(modules, relative_value, "deleted path")
    name = relative.as_posix()
    if name in state.setdefault("deleted", []):
        return
    kind = _backup_existing(root, backup_dir, relative, state, modules)
    # The overlay only reports files/symlinks it is about to delete. A file
    # that disappeared between inspection and callback is already gone.
    if kind is not None:
        state["deleted"].append(name)


def _backup_overlay_state(
    root: Path,
    backup_dir: Path,
    state: dict,
    modules: UpdaterModules,
) -> None:
    """Back up overlay manifest/digest so rollback cannot leave a false state."""
    state_directory = Path(root) / STATE_DIRECTORY
    saved: dict[str, bool] = {}
    for name in OVERLAY_STATE_FILES:
        source = state_directory / name
        try:
            metadata = source.lstat()
        except FileNotFoundError:
            saved[name] = False
            continue
        except OSError as exc:
            raise UpdateError(f"无法检查更新状态文件：{name}") from exc
        if _is_link_path(modules, source) or not stat.S_ISREG(metadata.st_mode):
            raise UpdateError(f"更新状态文件不是普通文件：{name}")
        destination = (
            backup_dir / OVERLAY_STATE_BACKUP_DIRECTORY / name
        )
        try:
            _atomic_copy_file(source, destination)
        except OSError as exc:
            raise UpdateError(f"备份更新状态文件失败：{name}") from exc
        saved[name] = True
    state["overlay_state"] = saved


def _restore_overlay_state(
    root: Path,
    backup_dir: Path,
    state: dict,
    modules: UpdaterModules,
) -> None:
    saved = state.get("overlay_state")
    if saved is None:
        return
    if not isinstance(saved, dict):
        raise UpdateError("更新状态中的 overlay 备份记录无效")
    state_directory = Path(root) / STATE_DIRECTORY
    for name in OVERLAY_STATE_FILES:
        target = state_directory / name
        try:
            metadata = target.lstat()
        except FileNotFoundError:
            metadata = None
        except OSError as exc:
            raise UpdateError(f"无法检查更新状态文件：{name}") from exc
        if saved.get(name):
            source = backup_dir / OVERLAY_STATE_BACKUP_DIRECTORY / name
            if not source.is_file():
                raise UpdateError(f"备份中缺少更新状态文件：{name}")
            if metadata is not None and (
                _is_link_path(modules, target)
                or not stat.S_ISREG(metadata.st_mode)
            ):
                if stat.S_ISDIR(metadata.st_mode) and not _is_link_path(
                    modules, target
                ):
                    raise UpdateError(f"更新状态路径变成了目录：{name}")
                _unlink_any(target)
            _atomic_copy_file(source, target)
        elif metadata is not None:
            if stat.S_ISDIR(metadata.st_mode) and not _is_link_path(
                modules, target
            ):
                raise UpdateError(f"更新状态路径变成了目录：{name}")
            _unlink_any(target)


# ---------------------------------------------------------------------------
# Hooks for fault injection in tests


def _call_hook(hook, stage: str, context: dict | None = None) -> None:
    if hook is None:
        return
    hook(stage, context or {})


# ---------------------------------------------------------------------------
# Rollback and recovery


def _restore_backup_entry(
    root: Path,
    backup_dir: Path,
    relative: PurePosixPath,
    state: dict,
    modules: UpdaterModules,
    hook,
) -> None:
    name = relative.as_posix()
    target = Path(root).joinpath(*relative.parts)
    links = state.get("links") or {}
    _call_hook(hook, "rollback", {"path": name, "action": "restore"})
    if name in links:
        _ensure_safe_parent(modules, root, relative)
        try:
            metadata = target.lstat()
        except FileNotFoundError:
            metadata = None
        if metadata is not None:
            if stat.S_ISDIR(metadata.st_mode) and not _is_link_path(
                modules, target
            ):
                raise UpdateError(f"无法恢复链接（目标为目录）：{name}")
            _unlink_any(target)
        _create_link(target, links[name])
        return
    source = backup_dir.joinpath(*relative.parts)
    if not source.is_file():
        raise UpdateError(f"备份中缺少文件：{name}")
    _atomic_copy_file(source, target, modules=modules, root=root)


def _create_link(path: Path, link_target: str) -> None:
    """Recreate a backed-up link, including Windows directory junctions."""
    target = Path(link_target)
    probe = target if target.is_absolute() else path.parent / target
    try:
        os.symlink(
            link_target,
            path,
            target_is_directory=probe.is_dir(),
        )
        return
    except OSError as exc:
        if os.name != "nt" or not probe.is_dir():
            raise UpdateError(f"无法恢复链接：{path.name}") from exc
        try:
            result = subprocess.run(
                [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/c",
                    "mklink",
                    "/J",
                    str(path),
                    str(probe.resolve()),
                ],
                capture_output=True,
                check=False,
            )
        except OSError as command_error:
            raise UpdateError(f"无法恢复链接：{path.name}") from command_error
        if result.returncode != 0:
            raise UpdateError(f"无法恢复链接：{path.name}") from exc


def _rollback_transaction(
    root: Path,
    backup_dir: Path,
    state: dict,
    modules: UpdaterModules,
    log,
    hook=None,
) -> bool:
    state["phase"] = "rollback"
    with contextlib.suppress(OSError):
        _write_state(root, state)
    errors: list[str] = []
    # 1. restore replaced files
    for name in list(state.get("replaced") or []):
        try:
            relative = _validate_relative(modules, name, "replaced path")
            _restore_backup_entry(
                root, backup_dir, relative, state, modules, hook
            )
        except Exception as exc:
            errors.append(f"恢复替换文件失败 {name}: {exc}")
    # 2. remove files created by the new release
    for name in list(state.get("created") or []):
        try:
            relative = _validate_relative(modules, name, "created path")
            target = Path(root).joinpath(*relative.parts)
            _call_hook(hook, "rollback", {"path": name, "action": "remove-created"})
            try:
                metadata = target.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(metadata.st_mode) and not _is_link_path(modules, target):
                raise UpdateError(f"新版本创建的路径变成了目录：{name}")
            _unlink_any(target)
        except Exception as exc:
            errors.append(f"清理新增文件失败 {name}: {exc}")
    # 3. restore files deleted by the overlay / python reconciliation
    for name in list(state.get("deleted") or []):
        try:
            relative = _validate_relative(modules, name, "deleted path")
            _restore_backup_entry(
                root, backup_dir, relative, state, modules, hook
            )
        except Exception as exc:
            errors.append(f"恢复已删除文件失败 {name}: {exc}")
    # 4. restore the overlay manifest/digest so it matches the old files
    try:
        _restore_overlay_state(root, backup_dir, state, modules)
    except Exception as exc:
        errors.append(f"恢复更新状态文件失败: {exc}")
    if errors:
        state["phase"] = "failed"
        state["rolled_back"] = False
        state["rollback_error"] = _redact_for_root(
            root, "; ".join(errors[:5])
        )[:1500]
        with contextlib.suppress(OSError):
            _write_state(root, state)
        _log_message(log, f"自动恢复失败，备份已保留：{backup_dir}")
        return False
    state["phase"] = "failed"
    state["rolled_back"] = True
    state["rolled_back_at"] = _now()
    state["rollback_error"] = ""
    with contextlib.suppress(OSError):
        _write_state(root, state)
    _log_message(log, f"已恢复原版本文件，备份保留在：{backup_dir}")
    return True


def _recover_locked(
    root: Path,
    modules: UpdaterModules,
    log,
    state: dict | None = None,
    hook=None,
) -> dict:
    state = _read_state(root) if state is None else state
    if state is None:
        clear_pending_restart(root, modules)
        _log_message(log, "没有待恢复的更新事务。")
        return {"status": "noop"}
    phase = state.get("phase")
    if phase == "committed":
        clear_pending_restart(root, modules)
        _log_message(log, "上次更新已提交，无需恢复。")
        return {"status": "committed", "transaction_id": state.get("transaction_id")}
    if not _state_active(state):
        clear_pending_restart(root, modules)
        _log_message(log, "没有未完成的更新事务。")
        return {"status": "noop", "transaction_id": state.get("transaction_id")}
    backup_dir = _backup_directory(root, state)
    if (
        not backup_dir.is_dir()
        or _is_link_path(modules, backup_dir)
        or not _has_safe_parent(modules, root, backup_dir / "placeholder")
    ):
        raise UpdateRollbackError(
            f"更新备份目录缺失，无法恢复旧版本：{backup_dir}。请重新安装旧版本或联系维护者。"
        )
    _log_message(log, "检测到未完成的更新事务，正在恢复旧版本...")
    try:
        ok = _rollback_transaction(
            root, backup_dir, state, modules, log, hook=hook
        )
    except Exception as exc:
        state["phase"] = "failed"
        state["rolled_back"] = False
        state["rollback_error"] = _redact_for_root(root, str(exc))[:1500]
        with contextlib.suppress(OSError):
            _write_state(root, state)
        raise UpdateRollbackError(
            f"恢复旧版本失败，备份已保留：{backup_dir}。错误：{exc}"
        ) from exc
    if not ok:
        raise UpdateRollbackError(
            f"恢复旧版本失败，备份已保留：{backup_dir}。请先修复后再启动。"
        )
    state["recovered_at"] = _now()
    with contextlib.suppress(OSError):
        _write_state(root, state)
    clear_pending_restart(root, modules)
    return {
        "status": "recovered",
        "transaction_id": state.get("transaction_id"),
        "backup": str(backup_dir),
    }


# ---------------------------------------------------------------------------
# Locks and lifecycle adapters


@contextlib.contextmanager
def _update_lock(root: Path, modules: UpdaterModules, timeout: float):
    lifecycle = getattr(modules, "lifecycle", None)
    if lifecycle is not None and hasattr(lifecycle, "update_lock"):
        error_type = getattr(lifecycle, "UpdateLockError", Exception)
        try:
            manager = lifecycle.update_lock(
                root, timeout=timeout, poll_interval=POLL_INTERVAL
            )
        except TypeError:
            manager = lifecycle.update_lock(root, timeout=timeout)
        try:
            with manager as acquired:
                yield acquired
        except error_type as exc:
            raise UpdateError(
                "等待更新锁超时：另一个更新正在进行或尚未退出，请稍后重试。"
            ) from exc
        return
    path = updates_directory(root) / "update.lock"
    lock = _acquire_file_lock(
        path,
        timeout,
        label="等待更新锁超时：另一个更新正在进行或尚未退出，请稍后重试。",
    )
    try:
        yield lock
    finally:
        lock.release()


@contextlib.contextmanager
def _runtime_lock(root: Path, modules: UpdaterModules, timeout: float):
    lifecycle = getattr(modules, "lifecycle", None)
    if lifecycle is not None and hasattr(lifecycle, "runtime_lock"):
        error_type = getattr(lifecycle, "RuntimeLockError", Exception)
        try:
            manager = lifecycle.runtime_lock(
                root, timeout=timeout, poll_interval=POLL_INTERVAL
            )
        except TypeError:
            manager = lifecycle.runtime_lock(root, timeout=timeout)
        try:
            with manager as acquired:
                yield acquired
        except error_type as exc:
            raise UpdateError(
                "等待题库服务释放 runtime.lock 超时，请关闭服务后重试更新。"
            ) from exc
        return
    overlay = modules.overlay
    if hasattr(overlay, "runtime_lock"):
        try:
            manager = overlay.runtime_lock(root, timeout=timeout)
        except TypeError:
            manager = overlay.runtime_lock(root)
        try:
            with manager as acquired:
                yield acquired
        except Exception as exc:
            raise UpdateError(
                "等待题库服务释放 runtime.lock 超时，请关闭服务后重试更新。"
            ) from exc
        return
    path = Path(root) / STATE_DIRECTORY / "runtime.lock"
    lock = _acquire_file_lock(
        path,
        timeout,
        label="等待题库服务释放 runtime.lock 超时，请关闭服务后重试更新。",
        poll_interval=0.5,
    )
    try:
        yield lock
    finally:
        lock.release()


def _wait_for_pid_exit(pid: int, timeout: float, log) -> None:
    if not pid or pid <= 0:
        return
    deadline = time.monotonic() + max(0.0, float(timeout))
    notified = False
    while True:
        checker = pid_alive
        if not checker(pid):
            return
        if not notified:
            _log_message(log, "等待题库服务进程退出...")
            notified = True
        if time.monotonic() >= deadline:
            raise UpdateError(
                "等待题库服务关闭超时，请在网页中关闭服务后重试更新。"
            )
        time.sleep(min(0.5, max(0.01, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# Restart entry resolution and launching


class SimpleRestartEntry:
    def __init__(
        self,
        path: Path,
        kind: str,
        source_mode: str | None = None,
        fallback_used: bool = False,
        desktop: bool = False,
    ):
        self.path = Path(path)
        self.kind = kind
        self.source_mode = source_mode
        self.fallback_used = fallback_used
        self.desktop = desktop


def resolve_restart_entry(
    root: Path,
    source_mode: str | None = None,
    pending_restart: dict | None = None,
    *,
    modules: UpdaterModules | None = None,
):
    root = Path(root)
    lifecycle = getattr(modules, "lifecycle", None) if modules is not None else None
    if lifecycle is not None and hasattr(lifecycle, "resolve_restart_entry"):
        try:
            lifecycle_entry = lifecycle.resolve_restart_entry(
                root,
                source_mode=source_mode,
                pending_restart=pending_restart,
            )
        except TypeError:
            lifecycle_entry = None
        if lifecycle_entry is not None:
            if getattr(lifecycle_entry, "exists", True):
                return lifecycle_entry
            raise UpdateError(
                "找不到可启动的 QSmith Studio 入口（QSmith Studio.exe 或 启动QSmith Studio.bat）。"
            )
    effective_source = source_mode
    if pending_restart is None:
        try:
            pending_restart = read_pending_restart(root)
        except UpdateError:
            pending_restart = None
    if isinstance(pending_restart, dict):
        marker_source = pending_restart.get("source_mode") or pending_restart.get(
            "source"
        )
        if marker_source in {"desktop", "browser"}:
            effective_source = marker_source
    exe = root / DESKTOP_EXE
    bat = root / LAUNCHER_BAT
    has_exe = exe.is_file()
    has_bat = bat.is_file()
    desktop = effective_source == "desktop"
    if desktop and has_exe:
        return SimpleRestartEntry(exe, "exe", effective_source, False, True)
    if effective_source == "browser" and has_bat:
        return SimpleRestartEntry(bat, "bat", effective_source, False, False)
    if has_exe:
        return SimpleRestartEntry(
            exe, "exe", effective_source, True, True
        )
    if has_bat:
        return SimpleRestartEntry(bat, "bat", effective_source, True, False)
    raise UpdateError(
        "找不到可启动的 QSmith Studio 入口（QSmith Studio.exe 或 启动QSmith Studio.bat）。"
    )


def _launch_entry(root: Path, source_mode: str, log, modules=None, entry=None):
    root = Path(root)
    if entry is None:
        entry = resolve_restart_entry(root, source_mode, modules=modules)
    path = Path(entry.path)
    kind = getattr(entry, "kind", "exe" if path.suffix.lower() == ".exe" else "bat")
    if not getattr(entry, "exists", True) or not path.is_file():
        raise UpdateError(
            "找不到可启动的 QSmith Studio 入口（QSmith Studio.exe 或 启动QSmith Studio.bat）。"
        )
    if kind == "exe":
        command = [str(path)]
    else:
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(path)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    environment = os.environ.copy()
    environment["QSMITH_NO_PAUSE"] = "1"
    try:
        process = subprocess.Popen(
            command,
            cwd=str(root),
            close_fds=True,
            creationflags=flags,
            env=environment,
        )
    except OSError as exc:
        raise UpdateError(f"无法重新启动应用：{path.name}") from exc
    _log_message(log, f"正在重新启动：{path.name}")
    return process


# ---------------------------------------------------------------------------
# Cleanup after commit / failure


def _remove_staged_directory(staged: Path, root: Path, log) -> None:
    staged = Path(staged)
    root = Path(root)
    try:
        resolved_staged = staged.resolve()
        resolved_root = root.resolve()
    except OSError:
        return
    if resolved_staged == resolved_root or _is_within(resolved_root, resolved_staged):
        return
    state_directory = resolved_root / STATE_DIRECTORY
    protected = {
        state_directory,
        state_directory / "updates",
        state_directory / "updates" / BACKUPS_DIRECTORY_NAME,
    }
    if resolved_staged.name == STATE_DIRECTORY or any(
        resolved_staged == item or _is_within(item, resolved_staged)
        for item in protected
    ):
        return
    for internal in (
        state_directory / "updates" / BACKUPS_DIRECTORY_NAME,
        state_directory / "updates" / "download",
    ):
        if _is_within(resolved_staged, internal):
            return
    try:
        shutil.rmtree(staged)
    except FileNotFoundError:
        pass
    except OSError as exc:
        _log_message(log, f"清理临时解压目录失败（不影响更新结果）：{exc}")


def _prune_backups(root: Path, keep: Path, log) -> None:
    backups = updates_directory(root) / BACKUPS_DIRECTORY_NAME
    try:
        entries = list(backups.iterdir())
    except OSError:
        return
    keep_resolved = keep.resolve() if keep.exists() else keep
    for entry in entries:
        try:
            if entry.resolve() == keep_resolved:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
        except OSError as exc:
            _log_message(log, f"清理旧备份失败（不影响更新结果）：{exc}")


# ---------------------------------------------------------------------------
# The update transaction


def apply(
    root: Path,
    staged: Path,
    log,
    pid: int = 0,
    *,
    source: str = "browser",
    failure_hook=None,
    ready_file: Path | None = None,
    wait_timeout: float | None = None,
    lock_timeout: float | None = None,
) -> dict:
    root = Path(root).resolve()
    staged = Path(staged).resolve()
    if not root.is_dir():
        raise UpdateError(f"安装目录不存在：{root}")
    if not staged.is_dir():
        raise UpdateError(f"新版解压目录不存在：{staged}")
    if _legacy_upgrade_blocked(root):
        raise LegacyUpdateBlocked(LEGACY_UPGRADE_MESSAGE)
    wait_timeout = WAIT_SECONDS if wait_timeout is None else wait_timeout
    lock_timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    runner_dir = Path(__file__).resolve().parent
    hook = failure_hook

    with _isolated_modules(runner_dir, staged, root) as modules:
        _, entries, version_to = _validate_staged(staged, modules, log)
        _ensure_safe_state_directories(root, modules)
        if ready_file is not None:
            _write_ready_file(
                root,
                "started",
                source=source,
                version=version_to,
                ready_file=Path(ready_file),
            )
        with contextlib.ExitStack() as stack:
            stack.enter_context(_update_lock(root, modules, lock_timeout))
            if ready_file is not None:
                _write_ready_file(
                    root,
                    "locked",
                    source=source,
                    version=version_to,
                    ready_file=Path(ready_file),
                )
            _log_message(
                log,
                f"新版文件校验通过，共 {len(entries)} 个文件。等待题库服务关闭...",
            )
            _wait_for_pid_exit(pid, wait_timeout, log)
            stack.enter_context(_runtime_lock(root, modules, wait_timeout))
            _wait_for_desktop_release(root, wait_timeout, log)

            existing = _read_state(root)
            if existing is not None and _state_active(existing):
                _log_message(log, "检测到上次未完成的更新事务，先恢复旧版本...")
                _recover_locked(root, modules, log, existing, hook=hook)

            transaction_id, backup_dir = _new_backup_directory(root)
            backup_relative = backup_dir.relative_to(root).as_posix()
            state = {
                "schema_version": 1,
                "transaction_id": transaction_id,
                "phase": "prepared",
                "backup": backup_relative,
                "staged": str(staged),
                "source": source,
                "version_to": version_to,
                "version_from": _installed_version(root),
                "replaced": [],
                "created": [],
                "deleted": [],
                "links": {},
                "started_at": _now(),
            }
            _write_state(root, state)

            try:
                _call_hook(
                    hook, "prepared", {"transaction_id": transaction_id}
                )
                names = sorted(entries)
                replaced: list[str] = []
                created: list[str] = []
                for name in [*names, MANIFEST_NAME]:
                    relative = _validate_relative(modules, name, "release path")
                    kind = _backup_existing(
                        root, backup_dir, relative, state, modules
                    )
                    if kind is None:
                        created.append(name)
                    else:
                        replaced.append(name)
                state["replaced"] = sorted(replaced)
                state["created"] = sorted(created)
                state["phase"] = "backed-up"
                _write_state(root, state)
                _call_hook(
                    hook,
                    "backed-up",
                    {
                        "transaction_id": transaction_id,
                        "replaced": len(replaced),
                        "created": len(created),
                    },
                )

                state["phase"] = "replacing"
                _write_state(root, state)
                replace_order = [*names, MANIFEST_NAME]
                for index, name in enumerate(replace_order):
                    _call_hook(
                        hook,
                        "replacing",
                        {
                            "path": name,
                            "index": index,
                            "kind": "manifest"
                            if name == MANIFEST_NAME
                            else "file",
                        },
                    )
                    relative = _validate_relative(modules, name, "release path")
                    _copy_release_file(
                        modules, staged, root, relative
                    )
                    _call_hook(hook, "replaced", {"path": name})

                state["phase"] = "verifying"
                _write_state(root, state)
                _backup_overlay_state(root, backup_dir, state, modules)
                _write_state(root, state)
                _call_hook(hook, "verifying", {"transaction_id": transaction_id})

                def before_delete(relative_value):
                    _call_hook(hook, "deleting", {"path": relative_value})
                    _backup_deleted(
                        root, backup_dir, relative_value, state, modules
                    )
                    _write_state(root, state)
                    _call_hook(hook, "deleted", {"path": relative_value})

                result = modules.overlay.apply_release_overlay(
                    root,
                    PLATFORM,
                    runtime_locked=True,
                    before_delete=before_delete,
                )
                state["deleted"] = sorted(
                    set(state.get("deleted") or [])
                    | set(result.get("deleted") or [])
                )
                _call_hook(
                    hook,
                    "verified",
                    {
                        "transaction_id": transaction_id,
                        "deleted": list(result.get("deleted") or []),
                    },
                )
                _call_hook(hook, "committing", {"transaction_id": transaction_id})
                state["phase"] = "committed"
                state["committed_at"] = _now()
                state["digest"] = result.get("digest", "")
                state["version_to"] = version_to
                _write_state(root, state)
            except Exception as exc:
                _log_message(log, "更新失败，正在恢复原版本文件...")
                state["error"] = _redact_for_root(root, str(exc))[:1500]
                rollback_ok = _rollback_transaction(
                    root, backup_dir, state, modules, log, hook=hook
                )
                with contextlib.suppress(Exception):
                    setattr(exc, "_qsmith_rollback_ok", rollback_ok)
                if rollback_ok:
                    raise
                raise UpdateRollbackError(
                    "更新失败且自动恢复旧版本失败。备份已保留："
                    f"{backup_dir}。请勿继续使用当前安装，以免数据损坏。"
                ) from exc

            # Commit succeeded: clean staging and older backups. Cleanup
            # failures are logged but must not turn a committed update into a
            # rollback.
            try:
                _remove_staged_directory(staged, root, log)
            except Exception as exc:
                _log_message(log, f"清理临时解压目录失败（不影响更新结果）：{exc}")
            try:
                _prune_backups(root, backup_dir, log)
            except Exception as exc:
                _log_message(log, f"清理旧备份失败（不影响更新结果）：{exc}")
            _log_message(log, "安装校验完成，更新已提交。")
            return {
                "status": "updated",
                "transaction_id": transaction_id,
                "backup": str(backup_dir),
                "version": version_to,
                "deleted": sorted(set(state.get("deleted") or [])),
            }


def _installed_version(root: Path) -> str:
    manifest = Path(root) / MANIFEST_NAME
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return str(data.get("app_version") or "")
    except Exception:
        return ""


def _legacy_upgrade_blocked(root: Path) -> bool:
    root = Path(root)
    version = _installed_version(root).strip()
    match = re.match(r"v?(\d+)(?:[.\-+]|$)", version)
    if match and int(match.group(1)) == 3:
        return True
    # A pre-4.0 directory whose manifest is missing or unreadable still has
    # a legacy SQLite database beside the program, unlike a clean 4.x tree.
    try:
        for entry in root.iterdir():
            if (
                entry.is_file()
                and entry.name != "qsmith.db"
                and entry.suffix.lower() in LEGACY_SQLITE_SUFFIXES
            ):
                return True
    except OSError:
        pass
    return False


def _copy_release_file(
    modules: UpdaterModules,
    staged: Path,
    root: Path,
    relative: PurePosixPath,
) -> None:
    source = Path(staged).joinpath(*relative.parts)
    target = _ensure_safe_parent(modules, root, relative)
    metadata = target.lstat() if target.exists() or target.is_symlink() else None
    if metadata is not None and stat.S_ISDIR(metadata.st_mode) and not _is_link_path(
        modules, target
    ):
        raise UpdateError(f"目标路径是目录，无法替换：{relative.as_posix()}")
    if metadata is not None and _is_link_path(modules, target):
        try:
            _unlink_any(target)
        except OSError as exc:
            raise UpdateError(
                f"无法替换链接路径：{relative.as_posix()}"
            ) from exc
    try:
        _atomic_copy_file(source, target, modules=modules, root=root)
    except OSError as exc:
        raise UpdateError(
            f"写入新版文件失败：{relative.as_posix()}"
        ) from exc


def recover(
    root: Path,
    log,
    *,
    failure_hook=None,
    wait_timeout: float | None = None,
    lock_timeout: float | None = None,
    runner_dir: Path | None = None,
    wait_for_desktop: bool = True,
) -> dict:
    root = Path(root).resolve()
    if not root.is_dir():
        raise UpdateError(f"安装目录不存在：{root}")
    wait_timeout = WAIT_SECONDS if wait_timeout is None else wait_timeout
    lock_timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    selected_runner = Path(runner_dir).resolve() if runner_dir else Path(__file__).resolve().parent
    with _isolated_modules(selected_runner, None, root) as modules:
        _ensure_safe_state_directories(root, modules, create=False)
        state = _read_state(root)
        if state is None or not _state_active(state):
            return _recover_locked(root, modules, log, state, hook=failure_hook)
        with contextlib.ExitStack() as stack:
            stack.enter_context(_update_lock(root, modules, lock_timeout))
            stack.enter_context(_runtime_lock(root, modules, wait_timeout))
            if wait_for_desktop:
                _wait_for_desktop_release(root, wait_timeout, log)
            return _recover_locked(root, modules, log, None, hook=failure_hook)


# ---------------------------------------------------------------------------
# Command line entry point


def _self_check() -> int:
    runner_dir = Path(__file__).resolve().parent
    with _isolated_modules(runner_dir, None, None) as modules:
        payload = {
            "ok": True,
            "modules": {
                name: str(path)
                for name, path in modules.paths.items()
                if path is not None
            },
        }
        allowed_roots = [runner_dir]
        if runner_dir.name == "scripts":
            repository_runtime = runner_dir.parent / "qsmith" / "runtime"
            if repository_runtime.is_dir():
                allowed_roots.append(repository_runtime.resolve())
        for name, path in modules.paths.items():
            if path is None:
                continue
            if not any(_is_within(path, allowed) for allowed in allowed_roots):
                raise UpdateError(f"模块来源不在 runner 目录：{name}")
        print(json.dumps(payload, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path)
    parser.add_argument("--staged", type=Path)
    parser.add_argument("--wait-pid", type=int, default=0)
    parser.add_argument(
        "--source",
        choices=("desktop", "browser"),
        default="browser",
    )
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument(
        "--no-dialog",
        action="store_true",
        help="never open a native dialog; write failures to stderr",
    )
    parser.add_argument(
        "--no-desktop-wait",
        action="store_true",
        help="--recover only: do not wait for desktop.lock/desktop-state.json",
    )
    args = parser.parse_args(argv)
    no_dialog = _dialogs_suppressed(args.no_dialog)

    if args.self_check:
        try:
            return _self_check()
        except Exception as exc:
            print(f"self-check failed: {exc}", file=sys.stderr)
            return 1

    if args.root is None:
        parser.error("--root is required")
    root = args.root.resolve()
    source = "desktop" if args.desktop else args.source
    if not args.recover and args.staged is None:
        parser.error("--staged is required unless --recover is used")
    if not args.recover and _legacy_upgrade_blocked(root):
        # Refuse before creating an update log or touching any old 3.x file.
        _report_error(LEGACY_UPGRADE_MESSAGE, root, None, no_dialog=no_dialog)
        return 1

    log_path = update_log_path(root)
    secrets = _load_redaction_secrets(root)
    log = UpdateLogger(log_path, secrets)
    log("QSmith Studio 更新器已启动。")

    if args.recover:
        try:
            result = recover(
                root,
                log,
                wait_timeout=WAIT_SECONDS,
                lock_timeout=LOCK_TIMEOUT_SECONDS,
                wait_for_desktop=not args.no_desktop_wait,
            )
        except Exception as exc:
            # A failed recovery leaves the active transaction in place, but
            # the stale handoff marker must not keep desktop launches in the
            # "updating" state.
            clear_pending_restart(root)
            log(f"恢复旧版本失败：{exc}")
            log.exception()
            message = log.sanitize(
                f"更新恢复失败：{exc}\n\n详细日志：{log_path}"
            )
            _report_error(message, root, log, no_dialog=no_dialog)
            return 1
        if result.get("status") == "recovered":
            log("旧版本已恢复，请重新启动 QSmith Studio。")
        else:
            log("没有需要恢复的更新事务。")
        return 0

    staged = args.staged.resolve()
    runner_dir = Path(__file__).resolve().parent
    ready_file = updates_directory(root) / READY_NAME
    try:
        result = apply(
            root,
            staged,
            log,
            args.wait_pid,
            source=source,
            ready_file=ready_file,
            wait_timeout=WAIT_SECONDS,
            lock_timeout=LOCK_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        log(f"更新未完成：{exc}")
        log.exception()
        clear_pending_restart(root)
        state = None
        try:
            state = _read_state(root)
        except UpdateError:
            state = None
        if _state_active(state):
            # Rollback failed or state could not be cleaned: never start a
            # half-updated installation.
            backup = ""
            if state:
                backup = str(Path(root) / str(state.get("backup") or ""))
            message = log.sanitize(
                f"更新失败且旧版本未能自动恢复，请勿继续使用。\n"
                f"备份保留在：{backup}\n详细日志：{log_path}"
            )
            log("拒绝启动半更新状态，请根据日志和备份手动恢复。")
            _report_error(message, root, log, no_dialog=no_dialog)
            return 1
        message = log.sanitize(
            f"更新未完成，已恢复到旧版本。\n详细日志：{log_path}"
        )
        _report_error(message, root, log, no_dialog=no_dialog)
        try:
            with _isolated_modules(runner_dir, staged, root) as modules:
                _launch_entry(
                    root,
                    source,
                    log,
                    modules=modules,
                    entry=None,
                )
        except Exception:
            log("重新启动旧版本失败，请手动启动 QSmith Studio。")
            log.exception()
        return 1

    clear_pending_restart(root)
    with contextlib.suppress(OSError):
        ready_file.unlink()
    log(
        f"更新完成：版本 {result.get('version', '')}，"
        f"备份保留在 {result.get('backup', '')}。"
    )
    try:
        with _isolated_modules(runner_dir, None, root) as modules:
            _launch_entry(root, source, log, modules=modules, entry=None)
    except Exception as exc:
        log(f"启动新版本失败：{exc}")
        log.exception()
        _report_error(
            f"更新已完成，但自动启动失败，请手动打开 QSmith Studio。\n"
            f"详细日志：{log_path}",
            root,
            log,
            no_dialog=no_dialog,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
