"""治理检查命令行入口。

用法::

    python -m scripts.governance.check [docs|readmes|boundaries|all] [--root .] [--strict]

退出码：

* ``0``：检查完成，没有 ``error``；默认报告模式不因存量 ``high``/``medium`` 失败。
* ``1``：``--strict`` 下存在 ``high``（``error`` 始终走退出码 2）。
* ``2``：参数、解析、IO 或配置错误；无论是否 ``--strict`` 都非零。

默认报告模式只陈述存量问题，不代表架构合格；``--strict`` 只把明确违规转为
非零退出码，不改变检查范围。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scripts.governance import Finding

CHECKS = ("docs", "readmes", "boundaries")


def _load(name: str):
    if name == "docs":
        from scripts.governance import check_docs

        return check_docs
    if name == "readmes":
        from scripts.governance import check_readmes

        return check_readmes
    if name == "boundaries":
        from scripts.governance import check_boundaries

        return check_boundaries
    raise ValueError(f"unknown check: {name}")


def collect(root: Path, names: tuple[str, ...]) -> tuple[list[Finding], list[Finding]]:
    findings: list[Finding] = []
    errors: list[Finding] = []
    for name in names:
        try:
            module = _load(name)
            findings.extend(module.collect(root))
        except Exception as exc:  # noqa: BLE001 - 检查器错误必须显式变成非零
            errors.append(
                Finding(
                    path=".",
                    line=1,
                    severity="error",
                    category="internal-error",
                    message=f"{name} 检查失败：{type(exc).__name__}: {exc}",
                )
            )
    return findings, errors


def _print(findings: list[Finding], stream) -> None:
    for item in sorted(findings, key=lambda f: (f.path, f.line, f.severity, f.category)):
        stream.write(f"{item.path}:{item.line}: {item.severity}: {item.category}: {item.message}\n")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        prog="python -m scripts.governance.check",
        description="只读治理检查；默认报告存量，--strict 对明确违规返回非零。",
    )
    parser.add_argument("check", choices=(*CHECKS, "all"), nargs="?", default="all")
    parser.add_argument("--root", default=".", help="仓库根目录，默认当前目录")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="存在 high 时退出码 1；error 始终退出码 2",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: 根目录不存在或不是目录：{root}", file=sys.stderr)
        return 2

    names = CHECKS if args.check == "all" else (args.check,)
    findings, errors = collect(root, names)
    all_findings = findings + errors
    _print(all_findings, sys.stdout)

    counts = {name: 0 for name in ("error", "high", "medium", "info")}
    for item in all_findings:
        counts[item.severity] = counts.get(item.severity, 0) + 1
    print(
        "summary: "
        f"{counts['error']} error, {counts['high']} high, "
        f"{counts['medium']} medium, {counts['info']} info"
    )
    if not args.strict:
        print("mode: report（默认报告存量，不代表架构合格；--strict 才对明确违规非零）")
    else:
        print("mode: strict")

    if counts["error"]:
        return 2
    if args.strict and counts["high"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
