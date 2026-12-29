"""One-click self update for formal Windows release packages.

Flow: ``prepare_update`` acquires the update singleton lock, downloads the
latest Release's Windows ZIP and its ``.sha256`` asset (following redirects
one hop at a time with protocol/host/size checks), verifies the digest,
extracts it safely under ``.system_generated/updates/`` using the shared
release policy, validates the staged manifest and every file hash, and copies
the current embedded Python plus the updater scripts flat into a runner
directory. ``launch_updater`` starts that copy without a console window, waits
for the updater ready/locked handshake, writes ``pending-restart.json`` only
once the updater owns the update lock, then returns so the caller can shut the
service down. Data paths are protected by the release manifest. Source
checkouts and macOS keep the manual download flow.
"""
from __future__ import annotations

from collections import deque
import contextlib
import datetime as _datetime
import hashlib
import hmac
import inspect
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

from qsmith import PROJECT_REPOSITORY
from qsmith.paths import PROJECT_ROOT, SYSTEM_GENERATED_DIR
from qsmith.runtime import release_policy

WINDOWS_ASSET = "QSmith-Studio-Windows-x64.zip"
UPDATES_DIR = SYSTEM_GENERATED_DIR / "updates"
MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024
DOWNLOAD_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
DOWNLOAD_TIMEOUT = (10, 60)
DOWNLOAD_CHUNK_BYTES = 64 * 1024
PROGRESS_EMIT_INTERVAL = 0.2
MAX_REDIRECTS = 8
READY_TIMEOUT_SECONDS = 90
READY_POLL_INTERVAL = 0.05
READY_NAME = "updater-ready.json"
PENDING_RESTART_NAME = "pending-restart.json"
MANIFEST_NAME = "RELEASE-MANIFEST.json"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
RUNNER_DIRECTORY = "runner-python"
RUNNER_MODULES = (
    ("scripts/apply_update.py", "apply_update.py", True),
    ("scripts/release_overlay.py", "release_overlay.py", True),
    ("scripts/local_lifecycle.py", "local_lifecycle.py", False),
    ("qsmith/runtime/release_policy.py", "release_policy.py", True),
)
REQUIRED_STAGED_FILES = (
    "main.py",
    "scripts/desktop_service.py",
    "scripts/local_lifecycle.py",
    "scripts/local_launcher.py",
    "scripts/apply_update.py",
    "scripts/windows_launcher.py",
    "scripts/release_overlay.py",
    "static/index.html",
    "启动QSmith Studio.bat",
    "python/python.exe",
    "python/python310.zip",
)
DESKTOP_REQUIRED_FILES = (
    "QSmith Studio.exe",
    "desktop-runtime/Microsoft.Web.WebView2.Core.dll",
    "desktop-runtime/Microsoft.Web.WebView2.WinForms.dll",
    "desktop-runtime/WebView2Loader.dll",
    "desktop-runtime/WEBVIEW2-LICENSE.txt",
    "desktop-runtime/WEBVIEW2-NOTICE.txt",
)
DESKTOP_DIRECTORY = "desktop-runtime/"
REMOVED_UPDATER_ENV = frozenset({
    "QSMITH_UPDATER_NO_DIALOG",
    "QSMITH_NO_DIALOG",
})
requests = None  # optional injectable module/namespace for HTTP tests


class SelfUpdateError(RuntimeError):
    pass


def is_release_install(root: Path = PROJECT_ROOT) -> bool:
    return (root / "RELEASE-MANIFEST.json").is_file() and not (root / ".git").exists()


def default_update_repo(root: Path = PROJECT_ROOT) -> str:
    """Formal packages follow the project repository unless .env overrides it."""
    return PROJECT_REPOSITORY if is_release_install(root) else ""


def update_capability(root: Path = PROJECT_ROOT) -> dict:
    if os.name != "nt":
        return {"supported": False, "reason": "macOS 请下载新版 ZIP 后按 QSmith Studio 覆盖升级说明操作。"}
    if not is_release_install(root) or not (root / "python" / "python.exe").is_file():
        return {"supported": False, "reason": "源码运行请使用 git pull 更新；一键更新仅用于正式 Windows 便携包。"}
    return {"supported": True, "reason": ""}


def _version(tag: str) -> str:
    version = str(tag or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        raise SelfUpdateError("Release 版本号无效。")
    return version


def _asset_url(release: dict, name: str) -> str:
    if not isinstance(release, dict):
        raise SelfUpdateError("Release 信息无效。")
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("name") == name:
            url = str(asset.get("browser_download_url") or "")
            parsed = urlparse(url)
            if (
                parsed.scheme == "https"
                and (parsed.hostname or "").lower() in DOWNLOAD_HOSTS
            ):
                return url
    raise SelfUpdateError(f"最新 Release 缺少附件 {name}，请联系发布者补传。")


def _asset_size(release: dict, name: str) -> int:
    if not isinstance(release, dict):
        return 0
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("name") == name:
            size = asset.get("size")
            if isinstance(size, int) and not isinstance(size, bool) and size > 0:
                return size
    return 0


def _emit_progress(progress_callback, payload: dict) -> None:
    if progress_callback is None:
        return
    with contextlib.suppress(Exception):
        progress_callback(dict(payload))


# ---------------------------------------------------------------------------
# Update singleton lock (same path/primitive as apply_update.py)


class _UpdateLock:
    """Exclusive byte lock on ``updates/update.lock``.

    Uses the same 1-byte ``msvcrt.locking``/``fcntl.flock`` primitive as
    ``scripts/apply_update.py`` and the server's ``runtime.lock``.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._handle = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
        except OSError:
            return False
        try:
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)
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

    def __del__(self):  # pragma: no cover - defensive cleanup
        with contextlib.suppress(Exception):
            self.release()


def _acquire_update_lock(updates_dir: Path) -> _UpdateLock:
    lock = _UpdateLock(Path(updates_dir) / "update.lock")
    if not lock.acquire():
        raise SelfUpdateError("已有更新正在进行，请稍后重试。")
    return lock


# ---------------------------------------------------------------------------
# Download with per-hop redirect validation


def _validate_download_url(url: str, label: str = "下载地址") -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise SelfUpdateError(f"{label}必须使用 HTTPS。")
    host = (parsed.hostname or "").lower()
    if host not in DOWNLOAD_HOSTS:
        raise SelfUpdateError(f"{label}指向未知主机。")
    return url


def _http_get(url: str, **kwargs):
    module = requests
    if module is None:
        import requests as module
    return module.get(url, **kwargs)


def _close_response(response) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()


def _download(
    url: str,
    target: Path,
    limit: int,
    *,
    progress_callback=None,
    expected_total: int = 0,
) -> None:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    headers = {"User-Agent": "QSmith-Studio-Updater"}
    current = _validate_download_url(str(url))
    try:
        for hop in range(MAX_REDIRECTS + 1):
            response = _http_get(
                current,
                headers=headers,
                stream=True,
                timeout=DOWNLOAD_TIMEOUT,
                allow_redirects=False,
            )
            try:
                status = int(getattr(response, "status_code", 0) or 0)
                if status in {301, 302, 303, 307, 308}:
                    location = None
                    response_headers = getattr(response, "headers", None)
                    if response_headers is not None:
                        location = response_headers.get("Location") or (
                            response_headers.get("location")
                        )
                    if not location:
                        raise SelfUpdateError("下载重定向缺少目标地址。")
                    next_url = urljoin(current, str(location))
                    _validate_download_url(next_url, "重定向地址")
                    if hop >= MAX_REDIRECTS:
                        raise SelfUpdateError("下载重定向次数过多。")
                    current = next_url
                    continue
                final_url = getattr(response, "url", None) or current
                _validate_download_url(str(final_url), "下载地址")
                response.raise_for_status()
                total_bytes = int(expected_total) if isinstance(expected_total, int) and expected_total > 0 else 0
                response_headers = getattr(response, "headers", None)
                if response_headers is not None:
                    raw_len = response_headers.get("Content-Length") or response_headers.get("content-length")
                    if raw_len is not None:
                        try:
                            parsed_len = int(str(raw_len).strip())
                        except (TypeError, ValueError):
                            parsed_len = 0
                        if parsed_len > 0:
                            total_bytes = parsed_len
                written = 0
                started_at = time.monotonic()
                samples: deque[tuple[float, int]] = deque([(started_at, 0)])
                last_emit = 0.0
                _emit_progress(
                    progress_callback,
                    {
                        "stage": "downloading",
                        "stage_label": "正在下载更新包...",
                        "downloaded_bytes": 0,
                        "total_bytes": total_bytes,
                        "percent": 0.0 if total_bytes > 0 else None,
                        "speed_bps": 0.0,
                        "eta_seconds": None,
                    },
                )
                with partial.open("wb") as handle:
                    for chunk in response.iter_content(DOWNLOAD_CHUNK_BYTES):
                        if not chunk:
                            continue
                        written += len(chunk)
                        if written > limit:
                            raise SelfUpdateError("下载文件超过大小上限。")
                        handle.write(chunk)
                        if progress_callback is not None:
                            now = time.monotonic()
                            samples.append((now, written))
                            while len(samples) > 2 and now - samples[0][0] > 2.0:
                                samples.popleft()
                            if now - last_emit >= PROGRESS_EMIT_INTERVAL:
                                last_emit = now
                                window_elapsed = now - samples[0][0]
                                if window_elapsed >= 0.15:
                                    speed_bps = max(0.0, (written - samples[0][1]) / window_elapsed)
                                else:
                                    speed_bps = max(0.0, written / max(now - started_at, 0.05))
                                effective_total = max(total_bytes, written) if total_bytes > 0 else 0
                                percent = (
                                    round(min(100.0, written * 100.0 / effective_total), 1)
                                    if effective_total > 0
                                    else None
                                )
                                eta_seconds = (
                                    int(round((effective_total - written) / speed_bps))
                                    if effective_total > written and speed_bps >= 1024
                                    else None
                                )
                                _emit_progress(
                                    progress_callback,
                                    {
                                        "stage": "downloading",
                                        "stage_label": "正在下载更新包...",
                                        "downloaded_bytes": written,
                                        "total_bytes": effective_total,
                                        "percent": percent,
                                        "speed_bps": round(speed_bps, 1),
                                        "eta_seconds": eta_seconds,
                                    },
                                )
                    handle.flush()
                    os.fsync(handle.fileno())
                if progress_callback is not None:
                    now = time.monotonic()
                    window_elapsed = now - samples[0][0]
                    if window_elapsed >= 0.15:
                        speed_bps = max(0.0, (written - samples[0][1]) / window_elapsed)
                    else:
                        speed_bps = max(0.0, written / max(now - started_at, 0.05))
                    final_total = max(total_bytes, written)
                    _emit_progress(
                        progress_callback,
                        {
                            "stage": "downloading",
                            "stage_label": "正在下载更新包...",
                            "downloaded_bytes": written,
                            "total_bytes": final_total,
                            "percent": 100.0,
                            "speed_bps": round(speed_bps, 1),
                            "eta_seconds": 0,
                        },
                    )
                os.replace(partial, target)
                return
            finally:
                _close_response(response)
        raise SelfUpdateError("下载重定向次数过多。")
    except SelfUpdateError:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise
    except Exception as exc:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise SelfUpdateError("下载更新包失败，请检查网络后重试。") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Safe extraction and staged release validation


def _safe_extract(archive: Path, destination: Path) -> None:
    try:
        release_policy.extract_zip_file(
            archive,
            destination,
            label="更新包",
            reject_sensitive=True,
        )
    except release_policy.ReleasePolicyError as exc:
        raise SelfUpdateError("更新包未通过安全校验。") from exc


def _read_manifest_file(path: Path) -> tuple[bytes, dict]:
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise SelfUpdateError("更新包缺少 RELEASE-MANIFEST.json。") from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or release_policy.metadata_is_link_or_junction(metadata)
    ):
        raise SelfUpdateError("更新包清单不是普通文件。")
    if metadata.st_size > MAX_MANIFEST_BYTES:
        raise SelfUpdateError("更新包清单过大。")
    try:
        content = path.read_bytes()
        manifest = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SelfUpdateError("更新包清单不是有效的 UTF-8 JSON。") from exc
    if not isinstance(manifest, dict):
        raise SelfUpdateError("更新包清单格式无效。")
    return content, manifest


def _sha256_matches(path: Path, expected: str) -> bool:
    try:
        actual = _sha256(path)
    except OSError:
        return False
    return hmac.compare_digest(actual, expected)


def _validate_staged_release(staged: Path, version: str) -> dict:
    _, manifest = _read_manifest_file(staged / MANIFEST_NAME)
    if manifest.get("schema_version") != 1:
        raise SelfUpdateError("更新包清单格式不受支持。")
    if manifest.get("platform") != "windows-x64":
        raise SelfUpdateError("更新包的平台与当前系统不一致。")
    if manifest.get("app_version") != version:
        raise SelfUpdateError("更新包的版本号与 Release 不一致。")
    overlay = manifest.get("overlay")
    if not isinstance(overlay, dict) or overlay.get("schema_version") != 1:
        raise SelfUpdateError("更新包清单的覆盖策略无效。")
    try:
        managed_values = overlay.get("managed_roots")
        protected_values = overlay.get("protected_paths")
        if not isinstance(managed_values, list) or not managed_values:
            raise release_policy.ReleasePolicyError("清单缺少 managed_roots")
        if not isinstance(protected_values, list) or not protected_values:
            raise release_policy.ReleasePolicyError("清单缺少 protected_paths")
        managed = {
            release_policy.validate_relative_path(value, "清单 managed_roots")
            for value in managed_values
        }
        protected = {
            release_policy.validate_relative_path(value, "清单 protected_paths")
            for value in protected_values
        }
        release_policy.assert_unique_paths(
            [path.as_posix() for path in managed], label="清单 managed_roots"
        )
        release_policy.assert_unique_paths(
            [path.as_posix() for path in protected], label="清单 protected_paths"
        )
    except release_policy.ReleasePolicyError as exc:
        raise SelfUpdateError("更新包清单无效。") from exc
    declared_protected = {
        path.as_posix().casefold() for path in protected
    }
    required_protected = {
        release_policy.validate_relative_path(path).as_posix().casefold()
        for path in release_policy.PROTECTED_DATA_PATHS
    }
    if not required_protected.issubset(declared_protected):
        raise SelfUpdateError("更新包清单缺少必须保护的本地数据路径。")
    managed_folded = {path.as_posix().casefold() for path in managed}
    if not {"scripts", "python"}.issubset(managed_folded):
        raise SelfUpdateError("更新包清单缺少受管目录。")

    raw_entries = manifest.get("files")
    if not isinstance(raw_entries, list) or not raw_entries or len(raw_entries) > 100_000:
        raise SelfUpdateError("更新包清单文件列表无效。")
    entries: dict[str, tuple[int, str]] = {}
    names: list[str] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise SelfUpdateError("更新包清单包含无效文件条目。")
        try:
            relative = release_policy.validate_relative_path(
                raw.get("path"), "清单文件路径"
            )
        except release_policy.ReleasePolicyError as exc:
            raise SelfUpdateError("更新包清单包含不安全路径。") from exc
        name = relative.as_posix()
        if name == MANIFEST_NAME:
            raise SelfUpdateError("更新包清单不应列出自身。")
        if not any(
            relative == root or root in relative.parents for root in managed
        ):
            raise SelfUpdateError(f"更新包清单包含未受管路径：{name}")
        if release_policy.is_protected_data_path(
            relative, [path.as_posix() for path in protected], allow_upload_keep=True
        ) or release_policy.sensitive_path_reason(
            relative, allow_upload_keep=True
        ) is not None:
            raise SelfUpdateError(f"更新包清单包含受保护路径：{name}")
        size = raw.get("size")
        digest = raw.get("sha256")
        if (
            not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
        ):
            raise SelfUpdateError(f"更新包清单文件大小无效：{name}")
        if not isinstance(digest, str) or not SHA256_PATTERN.fullmatch(digest):
            raise SelfUpdateError(f"更新包清单 SHA-256 无效：{name}")
        entries[name] = (size, digest)
        names.append(name)
    try:
        release_policy.assert_unique_paths(names, label="更新包清单文件列表")
    except release_policy.ReleasePolicyError as exc:
        raise SelfUpdateError("更新包清单无效。") from exc

    for required in REQUIRED_STAGED_FILES:
        if required not in entries:
            raise SelfUpdateError(f"更新包缺少 {required}。")

    desktop = manifest.get("desktop")
    if not isinstance(desktop, dict):
        raise SelfUpdateError("更新包清单缺少桌面宿主信息。")
    host_files = desktop.get("host_files")
    if not isinstance(host_files, dict) or not host_files:
        raise SelfUpdateError("更新包清单缺少桌面宿主文件信息。")
    desktop_names: set[str] = set()
    for raw_name, expected_hash in host_files.items():
        try:
            relative = release_policy.validate_relative_path(
                raw_name, "桌面宿主文件"
            )
        except release_policy.ReleasePolicyError as exc:
            raise SelfUpdateError("更新包清单包含不安全的桌面宿主路径。") from exc
        name = relative.as_posix()
        if name != "QSmith Studio.exe" and not name.startswith(DESKTOP_DIRECTORY):
            raise SelfUpdateError(f"更新包清单桌面宿主路径无效：{name}")
        if (
            not isinstance(expected_hash, str)
            or not SHA256_PATTERN.fullmatch(expected_hash)
        ):
            raise SelfUpdateError(f"更新包清单桌面宿主 SHA-256 无效：{name}")
        if name not in entries:
            raise SelfUpdateError(f"更新包缺少 {name}。")
        if entries[name][1] != expected_hash:
            raise SelfUpdateError(f"更新包清单桌面宿主 SHA-256 不一致：{name}")
        desktop_names.add(name)
    for required in DESKTOP_REQUIRED_FILES:
        if required not in desktop_names:
            raise SelfUpdateError(f"更新包清单缺少桌面宿主文件：{required}。")
        if required not in entries:
            raise SelfUpdateError(f"更新包缺少 {required}。")

    try:
        staged_files = release_policy.walk_tree_files(staged, label="更新包解压目录")
    except release_policy.ReleasePolicyError as exc:
        raise SelfUpdateError("更新包解压目录不安全。") from exc
    found = {
        relative.as_posix(): path for relative, path in staged_files
    }
    expected = set(entries) | {MANIFEST_NAME}
    extra = sorted(set(found) - expected)
    missing = sorted(expected - set(found))
    if extra:
        raise SelfUpdateError(
            "更新包包含清单未列出的文件：" + ", ".join(extra[:5])
        )
    if missing:
        raise SelfUpdateError(
            "更新包缺少清单文件：" + ", ".join(missing[:5])
        )
    for name, (expected_size, expected_hash) in entries.items():
        path = found[name]
        try:
            metadata = path.lstat()
        except OSError as exc:
            raise SelfUpdateError(f"无法检查更新包文件：{name}") from exc
        if metadata.st_size != expected_size:
            raise SelfUpdateError(f"更新包文件大小不匹配：{name}")
        if not _sha256_matches(path, expected_hash):
            raise SelfUpdateError(f"更新包文件 SHA-256 校验失败：{name}")
    return manifest


# ---------------------------------------------------------------------------
# Staging and runner preparation


def _remove_stale_entries(updates_dir: Path) -> None:
    """Clean old staged/runner copies while holding the update lock."""
    try:
        children = list(updates_dir.iterdir())
    except FileNotFoundError:
        return
    except OSError as exc:
        raise SelfUpdateError("无法清理旧的更新暂存目录。") from exc
    for child in children:
        try:
            if child.name == RUNNER_DIRECTORY or child.name.startswith("staged-"):
                if release_policy.is_link_or_junction(child):
                    try:
                        child.unlink()
                    except PermissionError:
                        child.rmdir()
                elif child.is_dir():
                    shutil.rmtree(child)
                elif child.is_file():
                    child.unlink()
            elif child.name == "apply_update.py" and child.is_file():
                child.unlink()
            elif child.name == READY_NAME and child.is_file():
                child.unlink()
        except OSError as exc:
            raise SelfUpdateError("无法清理旧的更新暂存内容。") from exc
    download_dir = updates_dir / "download"
    if download_dir.is_dir() and not release_policy.is_link_or_junction(download_dir):
        for part in download_dir.glob("*.part"):
            with contextlib.suppress(OSError):
                if part.is_file() and not release_policy.is_link_or_junction(part):
                    part.unlink()


def _copy_runner_file(source: Path, destination: Path, label: str) -> bool:
    try:
        metadata = source.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise SelfUpdateError(f"无法读取 {label}") from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or release_policy.metadata_is_link_or_junction(metadata)
    ):
        raise SelfUpdateError(f"{label} 不是普通文件")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return True


def _prepare_runner(root: Path, staged: Path, updates_dir: Path) -> Path:
    runner = updates_dir / RUNNER_DIRECTORY
    try:
        runner.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SelfUpdateError("无法创建更新器运行目录。") from exc
    if release_policy.is_link_or_junction(runner):
        raise SelfUpdateError("更新器运行目录不安全。")
    source_python = root / "python"
    if not source_python.is_dir() or release_policy.is_link_or_junction(source_python):
        raise SelfUpdateError("当前安装缺少可用的内嵌 Python 运行环境。")
    try:
        shutil.copytree(
            source_python,
            runner,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                "Lib", "site-packages", "__pycache__"
            ),
        )
    except OSError as exc:
        raise SelfUpdateError("复制更新器 Python 环境失败。") from exc

    for relative_source, flat_name, required in RUNNER_MODULES:
        staged_source = staged.joinpath(*PurePosixPath(relative_source).parts)
        try:
            metadata = staged_source.lstat()
        except OSError:
            metadata = None
        if (
            metadata is None
            or not stat.S_ISREG(metadata.st_mode)
            or release_policy.metadata_is_link_or_junction(metadata)
        ):
            if required:
                raise SelfUpdateError(f"更新包缺少 {relative_source}。")
            continue
        _copy_runner_file(staged_source, runner / flat_name, relative_source)

    required_runner = (
        runner / "apply_update.py",
        runner / "release_overlay.py",
        runner / "release_policy.py",
    )
    for path in required_runner:
        if not path.is_file():
            raise SelfUpdateError(f"更新器缺少 {path.name}。")

    _verify_runner_import(runner)
    return runner


def _verify_runner_import(runner: Path) -> None:
    script = runner / "apply_update.py"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-E", "-s", str(script), "--self-check"],
            cwd=str(runner),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SelfUpdateError("更新器自检无法启动。") from exc
    if result.returncode != 0:
        raise SelfUpdateError("更新器自检失败。")
    output = (result.stdout or "").strip().splitlines()
    try:
        payload = json.loads(output[-1]) if output else {}
    except (json.JSONDecodeError, IndexError):
        payload = {}
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise SelfUpdateError("更新器自检失败。")


def _cleanup_failed_staging(
    root: Path,
    staged: Path | None,
    runner: Path | None,
    archive: Path | None,
    ready_file: Path | None = None,
) -> None:
    for directory in (staged, runner):
        if directory is None:
            continue
        with contextlib.suppress(OSError):
            if directory.is_dir() and not release_policy.is_link_or_junction(directory):
                shutil.rmtree(directory)
    if archive is not None:
        with contextlib.suppress(OSError):
            archive.unlink()
    if ready_file is not None:
        with contextlib.suppress(OSError):
            ready_file.unlink()


def _call_download(
    url: str,
    target: Path,
    limit: int,
    *,
    progress_callback=None,
    expected_total: int = 0,
) -> None:
    fn = _download
    accepts_progress = False
    try:
        sig = inspect.signature(fn)
        params = list(sig.parameters.values())
        accepts_progress = (
            "progress_callback" in sig.parameters
            or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params)
        )
    except (TypeError, ValueError):
        accepts_progress = False
    if accepts_progress:
        fn(
            url,
            target,
            limit,
            progress_callback=progress_callback,
            expected_total=expected_total,
        )
    else:
        fn(url, target, limit)


def prepare_update(
    release: dict,
    root: Path = PROJECT_ROOT,
    updates_dir: Path = UPDATES_DIR,
    progress_callback=None,
) -> dict:
    """Download, verify and stage a release; return paths for ``launch_updater``."""
    if not isinstance(release, dict):
        raise SelfUpdateError("Release 信息无效。")
    root = Path(root)
    updates_dir = Path(updates_dir)
    version = _version(release.get("tag_name"))
    zip_url = _asset_url(release, WINDOWS_ASSET)
    sha_url = _asset_url(release, WINDOWS_ASSET + ".sha256")
    expected_size = _asset_size(release, WINDOWS_ASSET)
    lock = _acquire_update_lock(updates_dir)
    staged: Path | None = None
    # The runner directory may be partially created by ``_prepare_runner``
    # before it raises, so always clean up its planned path on failure.
    runner: Path | None = updates_dir / RUNNER_DIRECTORY
    archive = updates_dir / "download" / WINDOWS_ASSET
    checksum: Path | None = None
    try:
        _remove_stale_entries(updates_dir)
        download_dir = updates_dir / "download"
        checksum = download_dir / (WINDOWS_ASSET + ".sha256")
        _emit_progress(
            progress_callback,
            {
                "stage": "fetching_checksum",
                "stage_label": "正在下载校验文件...",
                "version": version,
                "downloaded_bytes": 0,
                "total_bytes": expected_size,
                "percent": None,
                "speed_bps": 0.0,
                "eta_seconds": None,
            },
        )
        _download(sha_url, checksum, 4096)
        try:
            expected = checksum.read_text(
                encoding="utf-8", errors="replace"
            ).split()
        except OSError as exc:
            raise SelfUpdateError("无法读取更新包校验文件。") from exc
        if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected[0]):
            raise SelfUpdateError("校验文件格式无效。")

        def _on_zip_progress(payload: dict) -> None:
            merged = dict(payload)
            merged["version"] = version
            _emit_progress(progress_callback, merged)

        _call_download(
            zip_url,
            archive,
            MAX_DOWNLOAD_BYTES,
            progress_callback=_on_zip_progress if progress_callback is not None else None,
            expected_total=expected_size,
        )
        try:
            final_size = archive.stat().st_size
        except OSError:
            final_size = expected_size
        _emit_progress(
            progress_callback,
            {
                "stage": "verifying_checksum",
                "stage_label": "正在校验安装包 SHA-256...",
                "version": version,
                "downloaded_bytes": final_size,
                "total_bytes": final_size,
                "percent": 100.0,
                "speed_bps": 0.0,
                "eta_seconds": 0,
            },
        )
        expected_digest = expected[0].lower()
        if not _sha256_matches(archive, expected_digest):
            archive.unlink(missing_ok=True)
            raise SelfUpdateError("更新包 SHA-256 校验失败，已删除下载文件。")

        _emit_progress(
            progress_callback,
            {
                "stage": "extracting",
                "stage_label": "正在解压并校验更新包...",
                "version": version,
                "downloaded_bytes": final_size,
                "total_bytes": final_size,
                "percent": 100.0,
                "speed_bps": 0.0,
                "eta_seconds": 0,
            },
        )
        staged = updates_dir / f"staged-{version}"
        if staged.exists() or staged.is_symlink():
            if staged.is_dir() and not release_policy.is_link_or_junction(staged):
                shutil.rmtree(staged)
            else:
                staged.unlink()
        _safe_extract(archive, staged)
        manifest = _validate_staged_release(staged, version)
        if not (staged / "scripts" / "apply_update.py").is_file():
            raise SelfUpdateError("更新包缺少 scripts/apply_update.py。")
        _emit_progress(
            progress_callback,
            {
                "stage": "preparing_updater",
                "stage_label": "正在准备自动更新程序...",
                "version": version,
                "downloaded_bytes": final_size,
                "total_bytes": final_size,
                "percent": 100.0,
                "speed_bps": 0.0,
                "eta_seconds": 0,
            },
        )
        runner = _prepare_runner(root, staged, updates_dir)
        archive.unlink(missing_ok=True)
        plan = {
            "version": version,
            "staged": staged,
            "python": runner / "python.exe",
            "script": runner / "apply_update.py",
            "runner": runner,
            "updates_dir": updates_dir,
            "manifest": manifest,
            "_lock": lock,
        }
        return plan
    except Exception as exc:
        _cleanup_failed_staging(
            root,
            staged,
            runner,
            archive,
            updates_dir / READY_NAME,
        )
        if checksum is not None:
            with contextlib.suppress(OSError):
                checksum.unlink()
        lock.release()
        if isinstance(exc, SelfUpdateError):
            raise
        raise SelfUpdateError("准备更新失败。") from exc


def abort_update(plan: dict, root: Path = PROJECT_ROOT) -> None:
    """Release the update lock and remove staged/runner artifacts."""
    _release_plan_lock(plan)
    root = Path(root)
    staged = plan.get("staged")
    runner = plan.get("runner") or plan.get("script")
    if staged is not None:
        staged_path = Path(staged)
        if staged_path.is_dir() and not release_policy.is_link_or_junction(staged_path):
            with contextlib.suppress(OSError):
                shutil.rmtree(staged_path)
    if runner is not None:
        runner_path = Path(runner)
        if runner_path.is_dir() and not release_policy.is_link_or_junction(runner_path):
            with contextlib.suppress(OSError):
                shutil.rmtree(runner_path)
    with contextlib.suppress(OSError):
        ready_path(root).unlink()


# ---------------------------------------------------------------------------
# Updater launch, pending-restart marker and ready handshake


def _iso_now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat(
        timespec="seconds"
    )


def pending_restart_path(root: Path = PROJECT_ROOT) -> Path:
    return Path(root) / ".system_generated" / "updates" / PENDING_RESTART_NAME


def ready_path(root: Path = PROJECT_ROOT) -> Path:
    return Path(root) / ".system_generated" / "updates" / READY_NAME


def _desktop_mode() -> bool:
    if os.environ.get("QSMITH_DESKTOP") == "1":
        return True
    value = os.environ.get("QSMITH_DESKTOP_MODE", "").strip().lower()
    return value in {"1", "true", "yes", "on", "desktop"}


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink()


def _updater_environment() -> dict:
    """Copy the environment for the hidden updater without dialog overrides.

    Desktop sidecars may set ``QSMITH_UPDATER_NO_DIALOG`` for their own
    headless ``--recover`` calls; one-click update failures must still be able
    to show a native MessageBox from the updater process.
    """
    environment = os.environ.copy()
    for key in list(environment):
        if str(key).upper() in REMOVED_UPDATER_ENV:
            environment.pop(key, None)
    return environment


def _read_ready_file(path: Path) -> dict | None:
    try:
        metadata = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        return None
    if metadata.st_size > 65536:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _process_exit_code(process):
    poll = getattr(process, "poll", None)
    if callable(poll):
        with contextlib.suppress(Exception):
            return poll()
    return None


def _wait_for_ready_stage(
    path: Path,
    expected_stages: set[str],
    process,
    timeout: float,
) -> dict:
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        payload = _read_ready_file(path)
        if payload is not None and payload.get("stage") in expected_stages:
            return payload
        exit_code = _process_exit_code(process)
        if exit_code is not None:
            raise SelfUpdateError(
                f"更新器提前退出（代码 {exit_code}），无法开始更新。"
            )
        if time.monotonic() >= deadline:
            raise SelfUpdateError("等待更新器准备就绪超时。")
        time.sleep(min(READY_POLL_INTERVAL, max(0.01, deadline - time.monotonic())))


def _release_plan_lock(plan: dict) -> None:
    lock = plan.pop("_lock", None) if isinstance(plan, dict) else None
    if lock is not None:
        with contextlib.suppress(Exception):
            lock.release()


def _terminate_process(process) -> None:
    if process is None:
        return
    if _process_exit_code(process) is not None:
        return
    for method_name in ("terminate", "kill"):
        method = getattr(process, method_name, None)
        if not callable(method):
            continue
        with contextlib.suppress(Exception):
            method()
        wait = getattr(process, "wait", None)
        if callable(wait):
            with contextlib.suppress(Exception):
                wait(timeout=5)
        return


def launch_updater(
    plan: dict,
    root: Path = PROJECT_ROOT,
    wait_pid: int | None = None,
    *,
    source: str | None = None,
    ready_timeout: float | None = None,
) -> dict:
    """Start the hidden updater, await the locked handshake, then mark pending."""
    root = Path(root)
    staged = Path(plan["staged"])
    script = Path(plan["script"])
    python = Path(plan["python"])
    version = str(plan.get("version") or "")
    if source not in {"desktop", "browser"}:
        source = "desktop" if _desktop_mode() else "browser"
    desktop = source == "desktop"
    marker_path = pending_restart_path(root)
    ready_file = ready_path(root)
    if desktop:
        target = (
            "QSmith Studio.exe"
            if (root / "QSmith Studio.exe").is_file()
            else "启动QSmith Studio.bat"
        )
    else:
        target = (
            "启动QSmith Studio.bat"
            if (root / "启动QSmith Studio.bat").is_file()
            else "QSmith Studio.exe"
        )
    marker = {
        "v": 1,
        "source_mode": source,
        "version": version,
        "target": target,
        "timestamp": _iso_now(),
        "desktop": desktop,
        "pid": os.getpid(),
    }
    timeout = READY_TIMEOUT_SECONDS if ready_timeout is None else ready_timeout
    process = None
    lock_released = False
    try:
        with contextlib.suppress(OSError):
            ready_file.unlink()
        command = [
            str(python),
            "-B",
            str(script),
            "--root",
            str(root),
            "--staged",
            str(staged),
            "--wait-pid",
            str(wait_pid or os.getpid()),
            "--source",
            source,
        ]
        if desktop:
            command.append("--desktop")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        if desktop:
            flags |= getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        process = subprocess.Popen(
            command,
            cwd=str(script.parent),
            close_fds=True,
            creationflags=flags,
            env=_updater_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        plan["updater_pid"] = getattr(process, "pid", 0)
        _wait_for_ready_stage(
            ready_file, {"started", "locked"}, process, timeout
        )
        # Hand the update lock to the updater and confirm it acquired it, so
        # no concurrent request can start a second updater after we return.
        _release_plan_lock(plan)
        lock_released = True
        _wait_for_ready_stage(ready_file, {"locked"}, process, timeout)
        # Publish the restart handoff only after the updater owns the update
        # lock; the desktop sidecar stops the service when it sees this marker.
        _atomic_write_json(marker_path, marker)
        plan.update(
            {
                "ready": True,
                "updater_pid": getattr(process, "pid", 0),
                "source_mode": source,
                "desktop": desktop,
                "pending_marker": str(marker_path),
                "ready_file": str(ready_file),
            }
        )
        return plan
    except Exception as exc:
        _terminate_process(process)
        if not lock_released:
            _release_plan_lock(plan)
        with contextlib.suppress(OSError):
            marker_path.unlink()
        with contextlib.suppress(OSError):
            ready_file.unlink()
        _cleanup_failed_staging(
            root,
            staged,
            plan.get("runner") or script.parent,
            None,
        )
        if isinstance(exc, SelfUpdateError):
            raise
        raise SelfUpdateError("启动更新器失败。") from exc
