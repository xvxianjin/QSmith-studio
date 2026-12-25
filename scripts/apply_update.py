"""Apply a downloaded QSmith Studio Windows release over the installation.

Started by ``qsmith.runtime.self_update`` from a copied Python runtime after
the service has been asked to stop. Standard library only, so it can run
outside the application tree while ``python/`` is being replaced.

Usage (internal):
    python apply_update.py --root <安装目录> --staged <已解压新版目录>

Steps: wait until the service releases ``.system_generated/runtime.lock``;
validate the staged ``RELEASE-MANIFEST.json`` with ``release_overlay``; back
up every file that will be replaced; copy the new files in; run the release
overlay to verify hashes and remove obsolete files; restart the launcher.
Any failure restores the backup. User data paths are never touched because
the manifest rejects protected paths.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path, PurePosixPath

PLATFORM = "windows-x64"
LAUNCHER = "启动题库系统.bat"
WAIT_SECONDS = 180


def _log(log_path: Path, message: str) -> None:
    print(message, flush=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")


def _load_overlay(path: Path):
    spec = importlib.util.spec_from_file_location("qsmith_release_overlay", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _wait_for_service_exit(root: Path, overlay, log, pid: int = 0) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while _pid_alive(pid):
        if time.monotonic() > deadline:
            raise RuntimeError("等待题库服务关闭超时，请在网页中关闭服务后重试更新。")
        time.sleep(1)
    while True:
        try:
            with overlay._runtime_lock(root):
                return
        except overlay.ReleaseOverlayError:
            if time.monotonic() > deadline:
                raise RuntimeError("等待题库服务关闭超时，请在网页中关闭服务后重试更新。")
            time.sleep(1)


def _copy_with_retry(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(20):
        try:
            shutil.copy2(source, target)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def apply(root: Path, staged: Path, log, pid: int = 0) -> None:
    manifest_name = "RELEASE-MANIFEST.json"
    overlay = _load_overlay(staged / "scripts" / "release_overlay.py")
    _, entries, _ = overlay._load_manifest(staged / manifest_name, PLATFORM, "staged manifest")
    overlay._verify_files(staged, entries)
    log(f"新版文件校验通过，共 {len(entries)} 个文件。等待题库服务关闭...")
    _wait_for_service_exit(root, overlay, log, pid)

    backup = staged.parent / f"backup-{time.strftime('%Y%m%d-%H%M%S')}"
    replaced: list[str] = []
    created: list[str] = []
    names = [*entries, manifest_name]
    try:
        for name in names:
            parts = PurePosixPath(name).parts
            target = root.joinpath(*parts)
            if target.exists():
                _copy_with_retry(target, backup.joinpath(*parts))
                replaced.append(name)
            else:
                created.append(name)
            _copy_with_retry(staged.joinpath(*parts), target)
        log("新版文件已复制，正在校验安装结果并清理旧文件...")
        result = _load_overlay(root / "scripts" / "release_overlay.py").apply_release_overlay(
            root, PLATFORM
        )
        log(f"安装校验完成，清理旧文件 {len(result['deleted'])} 个。")
    except Exception:
        log("更新失败，正在恢复原版本文件...")
        for name in replaced:
            parts = PurePosixPath(name).parts
            _copy_with_retry(backup.joinpath(*parts), root.joinpath(*parts))
        for name in created:
            root.joinpath(*PurePosixPath(name).parts).unlink(missing_ok=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--staged", required=True, type=Path)
    parser.add_argument("--wait-pid", type=int, default=0)
    args = parser.parse_args(argv)
    root, staged = args.root.resolve(), args.staged.resolve()
    log_path = staged.parent / "update.log"
    log = lambda message: _log(log_path, message)  # noqa: E731
    log("QSmith Studio 正在更新，请勿关闭此窗口。")
    try:
        apply(root, staged, log, args.wait_pid)
    except Exception as exc:  # report every failure to the user window
        log(f"更新未完成：{exc}")
        with log_path.open("a", encoding="utf-8") as handle:
            traceback.print_exc(file=handle)
        log(f"原版本已保留。详细日志：{log_path}")
        input("按回车键关闭...")
        return 1
    log("更新完成，正在重新启动题库...")
    subprocess.Popen(
        ["cmd.exe", "/c", "start", "", str(root / LAUNCHER)], cwd=root,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    shutil.rmtree(staged, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
