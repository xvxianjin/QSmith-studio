"""One-click self update for formal Windows release packages.

Flow: ``prepare_update`` downloads the latest Release's Windows ZIP and its
``.sha256`` asset, verifies the digest, extracts it under
``.system_generated/updates/`` and copies the current embedded Python plus the
new ``scripts/apply_update.py`` beside it. ``launch_updater`` starts that copy
in its own console; the caller then shuts the service down so the updater can
replace program files. Data paths are protected by the release manifest.
Source checkouts and macOS keep the manual download flow.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from qsmith import PROJECT_REPOSITORY
from qsmith.paths import PROJECT_ROOT, SYSTEM_GENERATED_DIR

WINDOWS_ASSET = "QSmith-Studio-Windows-x64.zip"
UPDATES_DIR = SYSTEM_GENERATED_DIR / "updates"
MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024
DOWNLOAD_HOSTS = {"github.com", "api.github.com", "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com"}


class SelfUpdateError(RuntimeError):
    pass


def is_release_install(root: Path = PROJECT_ROOT) -> bool:
    return (root / "RELEASE-MANIFEST.json").is_file() and not (root / ".git").exists()


def default_update_repo(root: Path = PROJECT_ROOT) -> str:
    """Formal packages follow the project repository unless .env overrides it."""
    return PROJECT_REPOSITORY if is_release_install(root) else ""


def update_capability(root: Path = PROJECT_ROOT) -> dict:
    if os.name != "nt":
        return {"supported": False, "reason": "macOS 请下载新版 ZIP 后按覆盖升级说明操作。"}
    if not is_release_install(root) or not (root / "python" / "python.exe").is_file():
        return {"supported": False, "reason": "源码运行请使用 git pull 更新；一键更新仅用于正式 Windows 便携包。"}
    return {"supported": True, "reason": ""}


def _version(tag: str) -> str:
    version = str(tag or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        raise SelfUpdateError(f"Release 版本号无效：{tag!r}")
    return version


def _asset_url(release: dict, name: str) -> str:
    for asset in release.get("assets") or []:
        if asset.get("name") == name:
            url = str(asset.get("browser_download_url") or "")
            if urlparse(url).scheme == "https" and urlparse(url).hostname in DOWNLOAD_HOSTS:
                return url
    raise SelfUpdateError(f"最新 Release 缺少附件 {name}，请联系发布者补传。")


def _download(url: str, target: Path, limit: int) -> None:
    import requests

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    headers = {"User-Agent": "QSmith-Studio-Updater"}
    with requests.get(url, headers=headers, stream=True, timeout=(10, 60)) as response:
        final_host = urlparse(response.url).hostname
        if final_host not in DOWNLOAD_HOSTS:
            raise SelfUpdateError(f"下载被重定向到未知主机：{final_host}")
        response.raise_for_status()
        written = 0
        with partial.open("wb") as handle:
            for chunk in response.iter_content(1024 * 1024):
                written += len(chunk)
                if written > limit:
                    raise SelfUpdateError("下载文件超过大小上限。")
                handle.write(chunk)
    os.replace(partial, target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract(archive: Path, destination: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            relative = PurePosixPath(member.filename)
            if (relative.is_absolute() or ".." in relative.parts
                    or "\\" in member.filename or ":" in member.filename):
                raise SelfUpdateError(f"更新包包含不安全路径：{member.filename}")
        bundle.extractall(destination)


def prepare_update(release: dict, root: Path = PROJECT_ROOT,
                   updates_dir: Path = UPDATES_DIR) -> dict:
    """Download, verify and stage a release; return paths for ``launch_updater``."""
    version = _version(release.get("tag_name"))
    zip_url = _asset_url(release, WINDOWS_ASSET)
    sha_url = _asset_url(release, WINDOWS_ASSET + ".sha256")
    download_dir = updates_dir / "download"
    archive, checksum = download_dir / WINDOWS_ASSET, download_dir / (WINDOWS_ASSET + ".sha256")
    _download(sha_url, checksum, 4096)
    expected = checksum.read_text(encoding="utf-8", errors="replace").split()
    if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected[0]):
        raise SelfUpdateError("校验文件格式无效。")
    _download(zip_url, archive, MAX_DOWNLOAD_BYTES)
    if _sha256(archive) != expected[0].lower():
        archive.unlink(missing_ok=True)
        raise SelfUpdateError("更新包 SHA-256 校验失败，已删除下载文件。")

    staged = updates_dir / f"staged-{version}"
    shutil.rmtree(staged, ignore_errors=True)
    _safe_extract(archive, staged)
    import json

    manifest = json.loads((staged / "RELEASE-MANIFEST.json").read_text(encoding="utf-8"))
    if manifest.get("platform") != "windows-x64" or manifest.get("app_version") != version:
        raise SelfUpdateError("更新包的平台或版本号与 Release 不一致。")
    updater = staged / "scripts" / "apply_update.py"
    if not updater.is_file():
        raise SelfUpdateError("更新包缺少 scripts/apply_update.py。")

    runner = updates_dir / "runner-python"
    shutil.rmtree(runner, ignore_errors=True)
    shutil.copytree(root / "python", runner,
                    ignore=shutil.ignore_patterns("Lib", "site-packages", "__pycache__"))
    runner_script = updates_dir / "apply_update.py"
    shutil.copy2(updater, runner_script)
    archive.unlink(missing_ok=True)
    return {"version": version, "staged": staged, "python": runner / "python.exe",
            "script": runner_script}


def launch_updater(plan: dict, root: Path = PROJECT_ROOT, wait_pid: int | None = None) -> None:
    command = [str(plan["python"]), "-B", str(plan["script"]), "--root", str(root),
               "--staged", str(plan["staged"]), "--wait-pid", str(wait_pid or os.getpid())]
    subprocess.Popen(
        command, cwd=str(Path(plan["script"]).parent), close_fds=True,
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
