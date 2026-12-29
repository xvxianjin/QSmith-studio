"""Safely reconcile a Release extracted over an existing installation.

Release/update path safety, link detection, sensitive suffix variants and ZIP
rules come from the single shared ``qsmith/runtime/release_policy.py`` module.
In a standalone updater runner the same file is copied flat beside this script
and imported as ``release_policy``.
"""

import argparse
import contextlib
import errno
import hashlib
import hmac
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path, PurePosixPath

try:  # Standalone updater runner (flat layout).
    import release_policy as policy
except ImportError:  # Repository / installed package layout.
    from qsmith.runtime import release_policy as policy


PLATFORMS = {"macos", "windows-x64"}
MANIFEST_NAME = "RELEASE-MANIFEST.json"
STATE_DIRECTORY = ".system_generated"
INSTALLED_MANIFEST_NAME = "installed-release-manifest.json"
INSTALLED_DIGEST_NAME = "installed-release-manifest.sha256"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
HARD_PROTECTED_PATHS = frozenset(
    PurePosixPath(path) for path in policy.PROTECTED_DATA_PATHS
)
HISTORICAL_TOMBSTONES = frozenset({
    ".DS_Store", "build_release.py", "database.py", "migrate_choice_parentheses.py",
    "migrate_fillin.py", "paper_helper.py", "search_questions.py", "sync_helper.py",
    "qsmith/exchange/sync_helper.py",
    "qsmith/ingestion/pdf/pdf_partial.py",
    "qsmith/rendering/markdown_helper.py",
    "qsmith/rendering/paper_helper.py",
    "qsmith/rendering/tex_helper.py",
    "qsmith/runtime/env_compat.py",
    "qsmith/runtime/runtime_components.py",
    "static/.DS_Store",
    "static/test_uploads/tmp/pdf_page_test-force-ocr-task_0.png",
})
DESKTOP_REQUIRED_FILES = frozenset({
    "QSmith Studio.exe",
    "desktop-runtime/Microsoft.Web.WebView2.Core.dll",
    "desktop-runtime/Microsoft.Web.WebView2.WinForms.dll",
    "desktop-runtime/WebView2Loader.dll",
    "desktop-runtime/WEBVIEW2-LICENSE.txt",
    "desktop-runtime/WEBVIEW2-NOTICE.txt",
})
REQUIRED_FILES = {
    "macos": {
        "main.py",
        "scripts/apply_update.py",
        "scripts/desktop_service.py",
        "scripts/local_lifecycle.py",
        "scripts/local_launcher.py",
        "scripts/release_overlay.py",
        "static/index.html",
        "启动QSmith Studio.command",
    },
    "windows-x64": {
        "main.py",
        "scripts/apply_update.py",
        "scripts/desktop_service.py",
        "scripts/local_lifecycle.py",
        "scripts/local_launcher.py",
        "scripts/release_overlay.py",
        "scripts/windows_launcher.py",
        "static/index.html",
        "启动QSmith Studio.bat",
        "python/python.exe",
        "python/python310.zip",
        *DESKTOP_REQUIRED_FILES,
    },
}
DATABASE_SUFFIXES = policy.DATABASE_SUFFIXES
SENSITIVE_SUFFIXES = policy.SENSITIVE_SUFFIXES
RUNTIME_LOCK_TIMEOUT = 0.0
RUNTIME_LOCK_POLL_INTERVAL = 0.05
_PROTECTED_SENSITIVE_REASONS = frozenset({
    "local environment or secret file",
    "persistent database or companion file",
    "runtime log",
    "failed attempt artifact",
    "local export or archive",
})


class ReleaseOverlayError(RuntimeError):
    pass


class RuntimeLockBusy(ReleaseOverlayError):
    """The running QSmith service still owns ``.system_generated/runtime.lock``."""


def _require(condition, message):
    if not condition:
        raise ReleaseOverlayError(message)


def _sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_link_metadata(metadata):
    return policy.metadata_is_link_or_junction(metadata)


def _is_link_or_junction(path):
    try:
        return policy.is_link_or_junction(path)
    except policy.ReleasePolicyError as exc:
        raise ReleaseOverlayError(f"cannot inspect path: {path}") from exc


def _relative_path(value, label):
    try:
        return policy.validate_relative_path(value, label)
    except policy.ReleasePolicyError as exc:
        raise ReleaseOverlayError(f"{label} contains an unsafe path: {value!r}") from exc


def _path_set(values, label):
    _require(isinstance(values, list) and values, f"{label} is invalid")
    try:
        policy.assert_unique_paths(values, label=label)
    except policy.ReleasePolicyError as exc:
        raise ReleaseOverlayError(str(exc)) from exc
    return frozenset(policy.validate_relative_path(value, label) for value in values)


def _under(relative, roots):
    return any(relative == root or root in relative.parents for root in roots)


def _same_location(path, resolved):
    return os.path.normcase(os.fspath(path.absolute())) == os.path.normcase(
        os.fspath(resolved)
    )


def _has_local_parent(root, target):
    try:
        return bool(policy.path_has_local_parent(root, target))
    except policy.ReleasePolicyError as exc:
        raise ReleaseOverlayError(f"linked or unsafe parent: {target}") from exc


def _is_protected(relative, extra=()):
    """Protect user data and sensitive suffix variants from overlay deletion."""
    if policy.is_protected_data_path(
        relative, extra, allow_upload_keep=False
    ):
        return True
    # Python build caches (``.pyc``) are obsolete runtime artifacts the
    # windows python reconciliation must remove; user data/export/secret and
    # database companion suffix variants are protected wherever they appear.
    name_reason = policy.sensitive_path_reason(
        relative.name, allow_upload_keep=False
    )
    return name_reason in _PROTECTED_SENSITIVE_REASONS


def _unlink_path(path):
    try:
        path.unlink()
    except PermissionError:
        # Directory symlinks/junctions on Windows are removed with rmdir.
        try:
            path.rmdir()
        except OSError as exc:
            raise exc


def _manifest_path_forbidden(relative, protected):
    if policy.is_protected_data_path(
        relative, protected, allow_upload_keep=True
    ):
        return True
    return (
        policy.sensitive_path_reason(relative, allow_upload_keep=True)
        is not None
    )


def _manifest_declares_desktop(manifest, entries):
    """Whether a Windows manifest describes a package with desktop host files.

    Synthetic/minimal manifests (including old test trees) may omit the
    desktop host entirely; their ``desktop`` metadata has an empty
    ``host_files`` map and no desktop entries.  A formal Windows manifest
    declares non-empty ``host_files`` (or desktop metadata/entries), in which
    case every desktop runtime file becomes required.
    """
    desktop = manifest.get("desktop")
    if isinstance(desktop, dict):
        host_files = desktop.get("host_files")
        if isinstance(host_files, dict) and host_files:
            return True
        if isinstance(host_files, list) and host_files:
            return True
    for name in entries:
        if name in {"QSmith Studio.exe", "desktop-runtime"} or name.startswith(
            "desktop-runtime/"
        ):
            return True
    return False


def _required_release_files(manifest, entries, platform):
    required = set(REQUIRED_FILES[platform])
    if platform == "windows-x64" and not _manifest_declares_desktop(
        manifest, entries
    ):
        required -= set(DESKTOP_REQUIRED_FILES)
    return required


def _read_regular(path, label):
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise ReleaseOverlayError(f"{label} is missing: {path}") from exc
    _require(
        stat.S_ISREG(metadata.st_mode) and not _is_link_metadata(metadata),
        f"{label} is not a regular file",
    )
    _require(metadata.st_size <= MAX_MANIFEST_BYTES, f"{label} is unexpectedly large")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ReleaseOverlayError(f"cannot read {label}") from exc


def _load_manifest(path, platform, label, *, current_release=True):
    content = _read_regular(path, label)
    try:
        manifest = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseOverlayError(f"{label} is not valid UTF-8 JSON") from exc
    _require(
        isinstance(manifest, dict) and manifest.get("schema_version") == 1,
        f"{label} schema is unsupported",
    )
    _require(manifest.get("platform") == platform, f"{label} platform does not match")
    _require(
        isinstance(manifest.get("app_version"), str) and manifest["app_version"],
        f"{label} has no valid app version",
    )
    overlay = manifest.get("overlay")
    _require(
        isinstance(overlay, dict) and overlay.get("schema_version") == 1,
        f"{label} overlay policy is unsupported",
    )
    managed = _path_set(overlay.get("managed_roots"), f"{label} managed_roots")
    protected = _path_set(overlay.get("protected_paths"), f"{label} protected_paths")
    declared = {path.as_posix().casefold() for path in protected}
    required = {
        path.as_posix().casefold() for path in HARD_PROTECTED_PATHS
    }
    _require(required.issubset(declared), f"{label} omits a required protected path")
    managed_names = {path.as_posix() for path in managed}
    required_roots = {"scripts"}
    if platform == "windows-x64":
        required_roots.add("python")
    _require(required_roots.issubset(managed_names), f"{label} omits a managed root")

    raw_entries = manifest.get("files")
    _require(
        isinstance(raw_entries, list) and len(raw_entries) <= 100_000,
        f"{label} file list is invalid",
    )
    entries = {}
    names = []
    for raw in raw_entries:
        _require(isinstance(raw, dict), f"{label} contains an invalid file entry")
        relative = _relative_path(raw.get("path"), label)
        name = relative.as_posix()
        names.append(name)
        size, expected_hash = raw.get("size"), raw.get("sha256")
        _require(
            name != MANIFEST_NAME and _under(relative, managed),
            f"{label} contains an unmanaged path: {name}",
        )
        _require(
            not _manifest_path_forbidden(relative, protected),
            f"{label} lists a protected path: {name}",
        )
        _require(
            isinstance(size, int) and not isinstance(size, bool) and size >= 0,
            f"{label} has an invalid size for {name}",
        )
        _require(
            isinstance(expected_hash, str) and SHA256_PATTERN.fullmatch(expected_hash),
            f"{label} has an invalid SHA-256 for {name}",
        )
        entries[name] = (size, expected_hash)
    try:
        policy.assert_unique_paths(names, label=f"{label} file list")
    except policy.ReleasePolicyError as exc:
        raise ReleaseOverlayError(str(exc)) from exc
    # Installed manifests describe historical releases. New required files may
    # not have existed then; only the incoming release must supply them.
    if current_release:
        required_files = _required_release_files(manifest, entries, platform)
        _require(
            required_files.issubset(entries),
            f"{label} omits a required application file",
        )
    return content, entries, protected


def _verify_files(root, entries, names=None):
    for name in entries if names is None else names:
        expected_size, expected_hash = entries[name]
        target = root.joinpath(*PurePosixPath(name).parts)
        _require(_has_local_parent(root, target), f"{name} has a linked or unsafe parent")
        try:
            metadata = target.lstat()
        except OSError as exc:
            raise ReleaseOverlayError(f"release file is missing: {name}") from exc
        _require(
            stat.S_ISREG(metadata.st_mode) and not _is_link_metadata(metadata),
            f"release file is not regular: {name}",
        )
        _require(metadata.st_size == expected_size, f"release file size mismatch: {name}")
        _require(
            hmac.compare_digest(_sha256_file(target), expected_hash),
            f"release file SHA-256 mismatch: {name}",
        )


def _atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _change_lock(handle, unlock=False):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        mode = msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK
        msvcrt.locking(handle.fileno(), mode, 1)
    else:
        import fcntl

        mode = fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(handle.fileno(), mode)


def _state_directory(root, *, create=True):
    state = Path(root) / STATE_DIRECTORY
    try:
        metadata = state.lstat()
    except FileNotFoundError:
        metadata = None
    except OSError as exc:
        raise ReleaseOverlayError("cannot inspect the release state path") from exc
    if metadata is not None:
        _require(
            stat.S_ISDIR(metadata.st_mode) and not _is_link_metadata(metadata),
            "release state path is not a regular directory",
        )
    if create:
        try:
            state.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ReleaseOverlayError("cannot create the release state directory") from exc
    _require(_same_location(state, state.resolve()), "release state path is linked")
    return state


def _validate_runtime_lock_path(state):
    lock_path = state / "runtime.lock"
    try:
        metadata = lock_path.lstat()
    except FileNotFoundError:
        metadata = None
    except OSError as exc:
        raise ReleaseOverlayError("cannot inspect the runtime lock") from exc
    if metadata is not None:
        _require(
            stat.S_ISREG(metadata.st_mode) and not _is_link_metadata(metadata),
            "runtime lock path is not a regular file",
        )
    return lock_path


@contextlib.contextmanager
def runtime_lock(
    root, *, timeout=RUNTIME_LOCK_TIMEOUT, poll_interval=RUNTIME_LOCK_POLL_INTERVAL
):
    """Acquire the server's ``.system_generated/runtime.lock`` exclusively.

    ``timeout=0`` fails immediately with :class:`RuntimeLockBusy` when the
    service still owns the lock, preserving the overlay's existing behavior.
    """
    root = Path(root).resolve()
    state = _state_directory(root)
    lock_path = _validate_runtime_lock_path(state)
    deadline = time.monotonic() + max(0.0, float(timeout))
    handle = None
    while True:
        try:
            candidate = lock_path.open("a+b")
        except OSError as exc:
            raise ReleaseOverlayError("cannot open the runtime lock") from exc
        acquired = False
        try:
            try:
                os.chmod(lock_path, stat.S_IRUSR | stat.S_IWUSR)
                candidate.seek(0, os.SEEK_END)
                if candidate.tell() == 0:
                    candidate.write(b"\0")
                    candidate.flush()
                    os.fsync(candidate.fileno())
                _change_lock(candidate)
                acquired = True
            except OSError:
                acquired = False
        finally:
            if not acquired:
                candidate.close()
        if acquired:
            handle = candidate
            break
        if time.monotonic() >= deadline:
            raise RuntimeLockBusy(
                "QSmith Studio 服务仍在运行；请完全关闭服务后再执行更新或恢复。"
            )
        time.sleep(min(poll_interval, max(0.01, deadline - time.monotonic())))
    body_failed = False
    release_error = None
    try:
        yield state
    except BaseException:
        body_failed = True
        raise
    finally:
        try:
            _change_lock(handle, unlock=True)
        except OSError as exc:
            release_error = exc
        try:
            handle.close()
        except OSError as exc:
            release_error = release_error or exc
        if not body_failed and release_error is not None:
            raise ReleaseOverlayError("cannot release the runtime lock") from release_error


# Backwards-compatible alias used by older callers/tests.
_runtime_lock = runtime_lock


def _read_digest(state):
    path = state / INSTALLED_DIGEST_NAME
    if not path.exists() and not path.is_symlink():
        return None
    try:
        value = _read_regular(path, "installed release digest").decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise ReleaseOverlayError("installed release digest is not ASCII") from exc
    return value if SHA256_PATTERN.fullmatch(value) else None


def _notify_before_delete(before_delete, relative):
    if before_delete is not None:
        before_delete(relative.as_posix())


def _delete_owned(root, relative, expected, protected, before_delete=None):
    if _is_protected(relative, protected):
        return False
    target = root.joinpath(*relative.parts)
    if not _has_local_parent(root, target):
        return False
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ReleaseOverlayError(f"cannot inspect obsolete file: {relative}") from exc
    if stat.S_ISDIR(metadata.st_mode):
        return False
    if expected is not None:
        if not stat.S_ISREG(metadata.st_mode):
            return False
        size, expected_hash = expected
        if metadata.st_size != size or not hmac.compare_digest(
            _sha256_file(target), expected_hash
        ):
            return False
    _notify_before_delete(before_delete, relative)
    try:
        _unlink_path(target)
    except OSError as exc:
        raise ReleaseOverlayError(f"cannot delete obsolete file: {relative}") from exc
    return True


def _reconcile_old(
    root, previous, current_entries, current_protected, platform, before_delete=None
):
    if previous is None:
        candidates = ((name, None) for name in HISTORICAL_TOMBSTONES - current_entries.keys())
        protected = current_protected
    else:
        old_entries, old_protected = previous
        normalize = str.casefold if platform == "windows-x64" else str
        current_names = {normalize(name) for name in current_entries}
        candidates = (
            (name, old_entries[name])
            for name in old_entries
            if normalize(name) not in current_names
        )
        protected = old_protected | current_protected
    deleted = []
    for name, expected in sorted(candidates):
        if _delete_owned(
            root,
            _relative_path(name, "obsolete path"),
            expected,
            protected,
            before_delete,
        ):
            deleted.append(name)
    return deleted, protected


def _reconcile_windows_python(
    root, current_entries, protected, before_delete=None
):
    python_root = root / "python"
    _require(
        python_root.is_dir() and not _is_link_or_junction(python_root),
        "windows python runtime is not a regular directory",
    )
    resolved_root = python_root.resolve()
    _require(_same_location(python_root, resolved_root), "windows python runtime is linked")
    expected = {
        name.casefold() for name in current_entries if name.startswith("python/")
    }
    deleted, directories = [], []

    def fail_walk(exc):
        raise ReleaseOverlayError("cannot inspect the windows python runtime") from exc

    for directory, subdirectories, filenames in os.walk(
        python_root, topdown=True, followlinks=False, onerror=fail_walk
    ):
        directory = Path(directory)
        try:
            directory.resolve().relative_to(resolved_root)
        except ValueError as exc:
            raise ReleaseOverlayError("windows python directory escapes runtime") from exc
        _require(_same_location(directory, directory.resolve()), "windows runtime is linked")
        for name in list(subdirectories):
            child = directory / name
            relative = PurePosixPath(child.relative_to(root).as_posix())
            if _is_link_or_junction(child):
                subdirectories.remove(name)
                _notify_before_delete(before_delete, relative)
                try:
                    _unlink_path(child)
                except OSError as exc:
                    raise ReleaseOverlayError(f"cannot delete runtime link: {relative}") from exc
                deleted.append(relative.as_posix())
            else:
                _require(_same_location(child, child.resolve()), "windows runtime is linked")
                directories.append((child, relative))
        for name in filenames:
            child = directory / name
            relative = PurePosixPath(child.relative_to(root).as_posix())
            if relative.as_posix().casefold() in expected or _is_protected(relative, protected):
                continue
            _notify_before_delete(before_delete, relative)
            try:
                child.unlink()
            except OSError as exc:
                raise ReleaseOverlayError(f"cannot delete runtime file: {relative}") from exc
            deleted.append(relative.as_posix())
    for child, relative in reversed(directories):
        try:
            child.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                raise ReleaseOverlayError(f"cannot remove runtime directory: {relative}") from exc
    return deleted


def _apply_locked(root, platform, state, before_delete=None):
    manifest_content, entries, protected = _load_manifest(
        root / MANIFEST_NAME, platform, MANIFEST_NAME
    )
    manifest = json.loads(manifest_content.decode("utf-8"))
    digest = hashlib.sha256(manifest_content).hexdigest()
    previous = None
    installed_path = state / INSTALLED_MANIFEST_NAME
    if installed_path.exists() or installed_path.is_symlink():
        installed_content = _read_regular(installed_path, "installed release manifest")
        installed_digest = hashlib.sha256(installed_content).hexdigest()
        if hmac.compare_digest(installed_digest, digest):
            _verify_files(
                root,
                entries,
                _required_release_files(manifest, entries, platform),
            )
            if _read_digest(state) != digest:
                try:
                    _atomic_write(
                        state / INSTALLED_DIGEST_NAME, (digest + "\n").encode("ascii")
                    )
                except OSError as exc:
                    raise ReleaseOverlayError("cannot repair release digest") from exc
            return {"status": "unchanged", "deleted": [], "digest": digest}
        if _read_digest(state) != installed_digest:
            raise ReleaseOverlayError("installed release manifest digest does not match")
        _, old_entries, old_protected = _load_manifest(
            installed_path, platform, "installed release manifest", current_release=False
        )
        previous = (old_entries, old_protected)

    _verify_files(root, entries)
    deleted, protections = _reconcile_old(
        root, previous, entries, protected, platform, before_delete
    )
    if platform == "windows-x64":
        deleted.extend(
            _reconcile_windows_python(root, entries, protections, before_delete)
        )
    try:
        _atomic_write(state / INSTALLED_MANIFEST_NAME, manifest_content)
        _atomic_write(state / INSTALLED_DIGEST_NAME, (digest + "\n").encode("ascii"))
    except OSError as exc:
        raise ReleaseOverlayError("cannot save installed release manifest") from exc
    return {"status": "updated", "deleted": sorted(set(deleted)), "digest": digest}


def apply_release_overlay(
    root, platform, *, runtime_locked=False, before_delete=None
):
    _require(platform in PLATFORMS, f"unsupported release platform: {platform}")
    _require(
        before_delete is None or callable(before_delete),
        "before_delete must be callable",
    )
    root = Path(root).resolve()
    _require(root.is_dir(), f"application root is missing: {root}")
    if runtime_locked:
        state = _state_directory(root)
        _validate_runtime_lock_path(state)
        return _apply_locked(root, platform, state, before_delete)
    with runtime_lock(root) as state:
        return _apply_locked(root, platform, state, before_delete)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reconcile a QSmith Studio Release overlay")
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    args = parser.parse_args(argv)
    try:
        result = apply_release_overlay(Path(__file__).resolve().parents[1], args.platform)
    except ReleaseOverlayError as exc:
        parser.exit(1, f"Release overlay failed: {exc}\n")
    if result["status"] == "unchanged":
        print("Release overlay already reconciled.")
    else:
        print(f"Release overlay verified; removed {len(result['deleted'])} obsolete files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
