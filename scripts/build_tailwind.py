"""离线编译 Tailwind CSS，并检查提交的静态样式是否与源码配置同步。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "tools" / "tailwind" / "tailwind.config.js"
INPUT_PATH = PROJECT_ROOT / "tools" / "tailwind" / "input.css"
OUTPUT_PATH = PROJECT_ROOT / "static" / "css" / "tailwind.css"


def _tailwind_command(target: Path) -> list[str]:
    configured = os.environ.get("TAILWIND_BIN")
    if configured:
        executable = configured
        prefix: list[str] = [executable]
    else:
        executable = shutil.which("tailwindcss")
        if executable:
            prefix = [executable]
        else:
            npx_name = "npx.cmd" if os.name == "nt" else "npx"
            prefix = [shutil.which(npx_name) or npx_name, "--yes", "tailwindcss@3.4.17"]
    return prefix + [
        "-c",
        str(CONFIG_PATH),
        "-i",
        str(INPUT_PATH),
        "-o",
        str(target),
        "--minify",
    ]


def _compile(target: Path) -> None:
    try:
        completed = subprocess.run(_tailwind_command(target), cwd=PROJECT_ROOT, check=False)
    except FileNotFoundError as exc:
        raise SystemExit(f"无法启动 Tailwind CLI：{exc}") from exc
    if completed.returncode:
        raise SystemExit(completed.returncode)
    css = target.read_bytes().replace(b"\r\n", b"\n")
    if not css.endswith(b"\n"):
        css += b"\n"
    target.write_bytes(css)


def _temporary_target() -> tuple[Path, Path, bool]:
    workspace_dir = PROJECT_ROOT / ".工作区"
    created_workspace = not workspace_dir.exists()
    workspace_dir.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="tailwind-", suffix=".css", dir=workspace_dir)
    os.close(fd)
    return Path(name), workspace_dir, created_workspace


def _check() -> int:
    target, workspace_dir, created_workspace = _temporary_target()
    try:
        _compile(target)
        if target.read_bytes() != OUTPUT_PATH.read_bytes():
            print(f"Tailwind CSS 过期：{OUTPUT_PATH}", file=sys.stderr)
            return 1
        print(f"Tailwind CSS 已同步：{OUTPUT_PATH}")
        return 0
    finally:
        target.unlink(missing_ok=True)
        if created_workspace and not any(workspace_dir.iterdir()):
            workspace_dir.rmdir()


def main() -> int:
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] != "--check"):
        print("用法：python -m scripts.build_tailwind [--check]", file=sys.stderr)
        return 2
    if len(sys.argv) == 2:
        return _check()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _compile(OUTPUT_PATH)
    print(f"已生成 Tailwind CSS：{OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
