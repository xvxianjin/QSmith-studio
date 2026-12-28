"""Shared launcher adapter for local Windows and macOS installs.

Lifecycle primitives (ports, locks, service probing/startup, shutdown waiting,
ownership markers, update locks and restart entry resolution) live in
``scripts.local_lifecycle`` so the desktop sidecar and updater can reuse them.
This module keeps the batch/browser launcher behavior and its compatibility
entry points.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

if __package__ in (None, ""):
    _SCRIPT_ROOT = str(Path(__file__).resolve().parent.parent)
    if _SCRIPT_ROOT not in sys.path:
        sys.path.insert(0, _SCRIPT_ROOT)

from qsmith.paths import PROJECT_ROOT, project_instance_id
from qsmith.runtime.env_compat import env_value
from qsmith.storage.storage_access import StorageAccessError, check_startup_storage
from scripts import local_lifecycle as lifecycle

PORT = 8000
BASE_URL = f"http://127.0.0.1:{PORT}"
ACTIVE_ROOT = PROJECT_ROOT
MAX_PORT_ATTEMPTS = lifecycle.MAX_PORT_ATTEMPTS
UNVERIFIED_PORTS: set[int] = set()
# Marker used to recognize services from releases before project instance IDs.
REPOSITORY = lifecycle.REPOSITORY
IMPORT_CHECK = (
    "import fastapi,uvicorn,sqlalchemy,greenlet,colorama,multipart,dotenv,"
    "requests,PIL,docx,lxml,defusedxml,olefile,exceptiongroup,sniffio;"
    "import pymupdf as fitz;import pdf_inspector"
)

LauncherError = lifecycle.LauncherError
PortBusyError = lifecycle.PortBusyError
ServiceProbeError = lifecycle.ServiceProbeError
_NoRedirect = lifecycle._NoRedirect
launcher_lock = lifecycle.launcher_lock


def _set_port(port: int) -> None:
    global PORT, BASE_URL
    PORT = port
    BASE_URL = f"http://127.0.0.1:{port}"


def _valid_port(value) -> bool:
    return lifecycle.valid_port(value)


def configured_port(root: Path) -> tuple[int, bool]:
    """A remembered port is a preference; an explicit environment port is fixed."""
    return lifecycle.configured_port(root)


def remember_port(root: Path, port: int) -> None:
    """Best-effort atomic cache: a failure must not undo a ready service."""
    lifecycle.remember_port(root, port)


def candidate_ports(preferred: int, fixed: bool) -> list[int]:
    return lifecycle.candidate_ports(preferred, fixed)


def read_local(route: str) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(BASE_URL + route, timeout=2) as response:
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("local response too large")
        return raw


def read_json(route: str):
    # Local service requests must not go through a system/network proxy.
    return json.loads(read_local(route))


def runtime_is_busy(root: Path) -> bool:
    """Check the existing database guard; never inspect or control old PIDs."""
    return lifecycle.runtime_is_busy(root)


def _legacy_service_matches(version: dict) -> bool:
    """Reuse an older server only with this directory's held lock and token.

    No token is sent to the probed service, logged, or changed. An unverified
    older QSmith Studio instance remains a conflict and must not cause a
    second server start.
    """
    if not runtime_is_busy(ACTIVE_ROOT):
        return False
    try:
        # Optional positive evidence for pre-project-ID servers only. A copied
        # local token plus a busy lock alone cannot locate the current library.
        # Never read/use the PID, nor require this record for newer servers.
        with (ACTIVE_ROOT / ".system_generated" / "server-state.json").open(encoding="utf-8") as handle:
            raw = handle.read(8193)
        if len(raw) > 8192:
            return False
        state = json.loads(raw)
        launch_id = state.get("launch_id") if isinstance(state, dict) else None
        if (not isinstance(launch_id, str) or not re.fullmatch(r"[0-9a-f]{32}", launch_id)
                or launch_id != version.get("server_instance_id")):
            return False
        with (ACTIVE_ROOT / ".system_generated" / "local_token").open(encoding="utf-8") as handle:
            expected = handle.read(4097).strip()
        if not 16 <= len(expected) <= 4096:
            return False
        html = read_local("/").decode("utf-8")
        match = re.search(r'window\.__localToken\s*=\s*("(?:[^"\\]|\\.)*")\s*;', html)
        return bool(match and secrets.compare_digest(json.loads(match[1]).encode("utf-8"), expected.encode("utf-8")))
    except (OSError, ValueError):
        return False


def existing_service_ready() -> bool:
    try:
        version = read_json("/api/version")
        if not isinstance(version, dict):
            return False
        legacy = "project_instance_id" not in version
        if legacy:
            if version.get("repo") != REPOSITORY:
                return False
            if not _legacy_service_matches(version):
                UNVERIFIED_PORTS.add(PORT)
                return False
        elif version["project_instance_id"] != project_instance_id(ACTIVE_ROOT):
            if (not isinstance(version["project_instance_id"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", version["project_instance_id"])):
                UNVERIFIED_PORTS.add(PORT)
            return False
        UNVERIFIED_PORTS.add(PORT)
        health = read_json("/healthz")
        ready = (
            isinstance(health, dict) and health.get("ready") is True
            and (legacy or health.get("project_instance_id") == version["project_instance_id"])
            and isinstance(version.get("server_instance_id"), str)
            and bool(version["server_instance_id"])
            and health.get("server_instance_id") == version["server_instance_id"]
        )
        if ready:
            UNVERIFIED_PORTS.discard(PORT)
        return ready
    except (OSError, ValueError):
        return False


def confirm_port_change(previous: int, proposed: int) -> bool:
    print(f"端口 {previous} 被其他应用占用。可改用 http://127.0.0.1:{proposed}。")
    print(f"草稿、选题篮和未保存的卷面信息仍保留在原地址 http://127.0.0.1:{previous}；换端口不会自动搬迁。")
    if not sys.stdin or not sys.stdin.isatty():
        raise LauncherError(
            "请在终端中运行启动器并确认换端口；也可通过 QSMITH_PORT 指定端口。当前未更换地址。"
        )
    try:
        answer = input("确认切换并记住这个端口？输入 y 确认，其他输入取消：").strip().lower()
    except EOFError:
        answer = ""
    if answer not in {"y", "yes"}:
        raise LauncherError("已取消换端口，未启动新的题库服务。")
    return True


def port_in_use() -> bool:
    return lifecycle.port_in_use(PORT, socket_module=socket, os_module=os)


def open_browser() -> None:
    if str(env_value("QSMITH_NO_BROWSER", os.environ, "")) == "1":
        return
    try:
        if os.name == "nt":
            os.startfile(BASE_URL)
        else:
            subprocess.run(["open", BASE_URL], check=True)
    except (OSError, subprocess.SubprocessError):
        print(f"请在浏览器中打开 {BASE_URL}")


def run_checked(command, root: Path, message: str) -> None:
    try:
        result = subprocess.run(command, cwd=root, check=False)
    except OSError as exc:
        raise LauncherError(f"{message}：{exc}") from exc
    if result.returncode:
        raise LauncherError(message + "，请查看上方的具体错误。")


def environment_works(python: Path, code: str, root: Path) -> bool:
    try:
        return subprocess.run(
            [str(python), "-c", code], cwd=root, check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def prepare_python(root: Path) -> tuple[Path, Path | None]:
    if sys.platform != "darwin":
        # Windows BAT already selects the embedded interpreter or source venv.
        return Path(sys.executable), None
    python = root / "venv" / "bin" / "python"
    supported = "import sys;raise SystemExit(0 if sys.version_info >= (3,10) else 1)"
    if python.is_file() and environment_works(python, supported, root):
        return python, None
    backup = None
    venv = root / "venv"
    if venv.exists():
        backup = root / ".system_generated" / f"venv-python-legacy-{uuid.uuid4().hex[:8]}"
        venv.rename(backup)
    print("正在创建项目 Python 环境...")
    try:
        run_checked([sys.executable, "-m", "venv", str(venv)], root, "创建 Python 环境失败")
    except Exception:
        if venv.exists():
            venv.rename(root / ".system_generated" / f"venv-failed-{uuid.uuid4().hex[:8]}")
        if backup:
            backup.rename(venv)
        raise
    return python, backup


def ensure_dependencies(root: Path, python: Path) -> None:
    print("正在检查 Python 依赖包...")
    portable = str(env_value("QSMITH_PORTABLE_RUNTIME", os.environ, "")) == "1"
    if portable:
        if not environment_works(python, IMPORT_CHECK, root):
            run_checked([str(python), "-c", IMPORT_CHECK], root,
                        "便携包中的依赖不完整，请重新解压完整 Windows 包并替换同名文件")
        return
    requirements = root / "requirements.txt"
    if not requirements.is_file():
        raise LauncherError("缺少 requirements.txt，请补齐项目文件。")
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    stamp = root / ".system_generated" / "requirements.sha256"
    try:
        installed = stamp.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        installed = ""
    if installed == digest and environment_works(python, IMPORT_CHECK, root):
        return
    print("正在安装或更新项目需要的依赖包（需要联网）...")
    run_checked([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                 "-r", str(requirements)], root, "依赖安装失败，请检查网络后重试")
    run_checked([str(python), "-c", IMPORT_CHECK], root, "依赖包仍无法正常导入")
    # This cache is a convenience, not a prerequisite for running the app.
    with contextlib.suppress(OSError):
        stamp.write_text(digest + "\n", encoding="ascii")


def wait_until_ready(child, launch_id: str, timeout: float = 60) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    detail = "服务尚未响应"
    while time.monotonic() < deadline:
        try:
            health = read_json("/healthz")
            if isinstance(health, dict) and health.get("ready") is True:
                if health.get("server_instance_id") == launch_id:
                    # Windows venv may delegate to another Python process. The
                    # responding service is sufficient; no OS PID inspection.
                    return True, "ready"
                detail = "端口上已有另一份题库服务"
        except urllib.error.HTTPError as exc:
            detail = f"HTTP {exc.code}: {exc.read(8192).decode('utf-8', errors='replace')}"
        except (OSError, ValueError) as exc:
            detail = str(exc)
        if child.poll() not in (None, 0):
            return False, f"服务进程已退出（退出码 {child.returncode}）：{detail}"
        time.sleep(0.5)
    return False, f"等待服务启动超过 {int(timeout)} 秒：{detail}"


def build_server_command(python: Path, root: Path, port: int, launch_id: str | None = None):
    """Build the uvicorn command; QSMITH_LAUNCH_ID/MATHBANK_LAUNCH_ID come from local_lifecycle."""
    return lifecycle.build_server_command(python, root, port, launch_id=launch_id)


def start_server(root: Path, python: Path) -> None:
    state_dir = root / ".system_generated"
    log = state_dir / "server.log"
    print(f"正在启动题库：{BASE_URL}")
    handle = lifecycle.start_service(root, python, PORT, log_name="server.log", mode="owned")
    child = handle.child
    ready, detail = wait_until_ready(child, handle.launch_id)
    if not ready:
        with contextlib.suppress(OSError):
            (state_dir / "probe.log").write_text(detail, encoding="utf-8")
        print(detail)
        print(f"详细日志：{log}")
        log_text = ""
        with contextlib.suppress(OSError):
            log_text = log.read_text(encoding="utf-8", errors="replace")
            print("\n".join(log_text.splitlines()[-80:]))
        poll = getattr(child, "poll", None)
        exited = callable(poll) and poll() not in (None, 0)
        if exited and re.search(r"\[Errno (?:48|98|10048)\].*(?:address|bind)", log_text, re.I):
            raise PortBusyError(f"端口 {PORT} 在启动时被其他应用占用。")
        raise LauncherError("题库尚未启动成功，请根据上面的具体错误处理后重试。")
    # No auto-stop on timeout: a slow server can finish and be opened next time.
    with contextlib.suppress(OSError):
        (state_dir / "probe.log").unlink(missing_ok=True)
    remember_port(root, PORT)
    print(f"题库已就绪：{BASE_URL}")
    create_shortcuts(root)
    open_browser()


SHORTCUT_NAME = "QSmith Studio.lnk"
SHORTCUT_MARKER = lifecycle.SHORTCUT_MARKER_NAME
SHORTCUT_MARKER_VERSION = lifecycle.SHORTCUT_MARKER_VERSION
DESKTOP_EXE_NAME = lifecycle.DESKTOP_EXE_NAME
WINDOWS_LAUNCHER_NAME = "启动题库系统.bat"
_SHORTCUT_SCRIPT = (
    "$s=New-Object -ComObject WScript.Shell;"
    "foreach($d in @([Environment]::GetFolderPath('Desktop'),"
    "[Environment]::GetFolderPath('Programs'))){"
    "$l=$s.CreateShortcut((Join-Path $d $env:QSMITH_LNK_NAME));"
    "$l.TargetPath=$env:QSMITH_LNK_TARGET;$l.WorkingDirectory=$env:QSMITH_LNK_DIR;"
    "$l.IconLocation=$env:QSMITH_LNK_ICON;"
    "$l.WindowStyle=[int]$env:QSMITH_LNK_WINDOW_STYLE;"
    "$l.Description='QSmith Studio';$l.Save()}"
)


def _shortcut_marker_state(marker: Path) -> tuple[int, str]:
    return lifecycle.shortcut_marker_state(marker)


def _shortcut_target(root: Path, *, force: bool) -> tuple[Path, str, str] | None:
    executable = root / DESKTOP_EXE_NAME
    batch = root / WINDOWS_LAUNCHER_NAME
    if executable.is_file():
        # Windows Shell reads the icon embedded in the desktop executable.
        return executable, "exe", str(executable)
    if not force and not batch.is_file():
        return None
    return batch, "bat", str(root / "static" / "favicon.ico")


def create_shortcuts(root: Path, *, force: bool = False) -> bool:
    """Create desktop and Start menu shortcuts once on Windows; never fatal."""
    root = Path(root)
    if os.name != "nt":
        return False
    if not force:
        if "PYTEST_CURRENT_TEST" in os.environ or str(env_value("QSMITH_NO_SHORTCUT", os.environ, "")) == "1":
            return False
    else:
        _check_startup_storage(root)
    target = _shortcut_target(root, force=force)
    if target is None:
        return False
    target_path, target_kind, icon_path = target
    marker = root / ".system_generated" / SHORTCUT_MARKER
    if not force:
        marker_version, marker_target = _shortcut_marker_state(marker)
        if marker_version >= SHORTCUT_MARKER_VERSION and marker_target == target_kind:
            return False
    environment = {
        **os.environ, "QSMITH_LNK_NAME": SHORTCUT_NAME,
        "QSMITH_LNK_TARGET": str(target_path),
        "QSMITH_LNK_DIR": str(root), "QSMITH_LNK_ICON": icon_path,
        "QSMITH_LNK_WINDOW_STYLE": "1" if target_kind == "exe" else "7",
    }
    options = {
        "env": environment, "check": True, "capture_output": True, "timeout": 30,
    }
    if os.name == "nt":
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        if hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
            startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
            options["startupinfo"] = startupinfo
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SHORTCUT_SCRIPT],
            **options,
        )
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            json.dumps({"version": SHORTCUT_MARKER_VERSION, "target": target_kind}) + "\n",
            encoding="utf-8",
        )
    except (OSError, subprocess.SubprocessError):
        print("未能创建桌面快捷方式，可稍后运行：启动题库系统.bat --create-shortcut")
        return False
    print("已在桌面和开始菜单创建“QSmith Studio”快捷方式。")
    return True


def run_launcher(root: Path = PROJECT_ROOT) -> None:
    global ACTIVE_ROOT
    root = Path(root).resolve()
    ACTIVE_ROOT = root
    UNVERIFIED_PORTS.clear()
    preferred, fixed = configured_port(root)
    _set_port(preferred)
    if existing_service_ready():
        print(f"题库已经在运行：{BASE_URL}，正在打开网页。如刚更新了程序，请先在网页关闭服务再启动。")
        open_browser()
        return
    _check_startup_storage(root)
    with launcher_lock(root / ".system_generated"):
        ports = candidate_ports(preferred, fixed)
        # Find an existing copy before choosing an unused port. This also
        # recovers a missing port cache without consulting old PID records.
        for port in ports:
            _set_port(port)
            if existing_service_ready():
                remember_port(root, port)
                print(f"题库已经在运行：{BASE_URL}。如刚更新程序，请先在原网页关闭服务再启动。")
                open_browser()
                return
        if runtime_is_busy(root):
            raise LauncherError(
                "本目录的题库仍在启动、运行或关闭中；未启动第二份服务。"
                "如刚更新程序，请先在原题库网页正常关闭服务，再重新启动。"
            )
        if preferred in UNVERIFIED_PORTS:
            raise LauncherError(
                f"端口 {preferred} 上的题库服务尚未就绪或无法确认归属，未启动第二份服务。"
                "如刚更新程序，请先在原题库网页正常关闭服务，再重新启动。"
            )
        # Roll back an interrupted update before touching the environment or
        # spawning uvicorn; a failed recovery aborts startup.
        lifecycle.recover_pending_update(root, python=sys.executable)
        _set_port(preferred)
        unavailable = set()
        if port_in_use():
            unavailable.add(preferred)
            _choose_another_port(ports, unavailable, preferred)
        python, backup = prepare_python(root)
        ensure_dependencies(root, python)
        while True:
            if runtime_is_busy(root):
                raise LauncherError("本目录已有题库服务正在运行或启动，未启动第二份服务。请从原网页继续操作。")
            try:
                start_server(root, python)
                break
            except PortBusyError:
                previous = PORT
                unavailable.add(previous)
                _choose_another_port(ports, unavailable, previous)
        if backup:
            try:
                shutil.rmtree(backup)
            except OSError:
                print(f"旧 Python 环境备份保留在：{backup}")


def _choose_another_port(ports: list[int], unavailable: set[int], previous: int) -> None:
    lifecycle.choose_available_port(
        ports,
        unavailable=unavailable,
        port_in_use_fn=lambda _port: port_in_use(),
        set_port=_set_port,
        confirm=lambda old, new: confirm_port_change(old, new),
        previous=previous,
    )


def _check_startup_storage(root: Path) -> None:
    try:
        check_startup_storage(root)
    except StorageAccessError as exc:
        raise LauncherError(exc.safe_message) from exc


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if callable(getattr(stream, "reconfigure", None)):
            stream.reconfigure(encoding="utf-8", errors="replace")
    print("QSmith Studio 启动器")
    try:
        arguments = sys.argv[1:] if argv is None else argv
        if arguments == ["--check-write-access"]:
            _check_startup_storage(PROJECT_ROOT)
            return 0
        if arguments == ["--create-shortcut"]:
            return 0 if create_shortcuts(PROJECT_ROOT, force=True) else 1
        if arguments == ["--ensure-shortcut"]:
            try:
                create_shortcuts(PROJECT_ROOT, force=False)
            except Exception:
                pass
            return 0
        run_launcher()
        return 0
    except (LauncherError, OSError) as exc:
        print(f"启动未完成：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
