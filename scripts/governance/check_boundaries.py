"""导入边界、循环依赖候选与前端规范检查。

用 AST 识别本项目内部的绝对/相对导入：循环与禁止方向记 high，动态导入只记
info（未验证，不猜测运行时行为）。新增平铺模块以 Git HEAD 为基线比较；
前端只检查现有规范明确禁止的后行断言、ESM 与新增构建配置。
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

from scripts.governance import Finding

JS_LOOKBEHIND_RE = re.compile(r"\(\?<[=!]")
JS_ESM_RE = re.compile(r"^\s*(?:import|export)\s", re.MULTILINE)
DYNAMIC_RE = re.compile(r"\b(?:__import__|importlib\.import_module)\s*\(")
BUILD_FILES = ("package.json", "vite.config.js", "vite.config.ts", "webpack.config.js", "rollup.config.js")


def _module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _scan_paths(root: Path) -> list[Path]:
    paths: list[Path] = []
    main = root / "main.py"
    if main.is_file():
        paths.append(main)
    for base in (root / "qsmith", root / "scripts"):
        if base.is_dir():
            paths.extend(sorted(p for p in base.rglob("*.py") if p.is_file()))
    return paths


class _ImportCollector(ast.NodeVisitor):
    """收集导入并区分模块级与函数内（延迟）导入。"""

    def __init__(self, module: str, is_package: bool) -> None:
        self.module = module
        self.is_package = is_package
        self.depth = 0
        self.found: list[tuple[str, int, bool]] = []

    def _visit_function(self, node: ast.AST) -> None:
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function
    visit_Lambda = _visit_function

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.found.append((alias.name, node.lineno, self.depth == 0))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        base = node.module or ""
        if node.level:
            package_parts = self.module.split(".") if self.is_package else self.module.split(".")[:-1]
            up = node.level - 1
            if up:
                package_parts = package_parts[: len(package_parts) - up] if up <= len(package_parts) else []
            base = ".".join([*package_parts, base]) if base else ".".join(package_parts)
        if base:
            self.found.append((base, node.lineno, self.depth == 0))
        for alias in node.names:
            if base and alias.name != "*":
                self.found.append((f"{base}.{alias.name}", node.lineno, self.depth == 0))


def _imports(tree: ast.AST, module: str, is_package: bool) -> list[tuple[str, int, bool]]:
    collector = _ImportCollector(module, is_package)
    collector.visit(tree)
    return collector.found


def _graph(
    root: Path,
) -> tuple[dict[str, Path], set[tuple[str, str]], set[tuple[str, str]], dict[tuple[str, str], int]]:
    modules: dict[str, Path] = {}
    trees: dict[str, ast.AST] = {}
    for path in _scan_paths(root):
        module = _module_name(root, path)
        modules[module] = path
        try:
            trees[module] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            raise RuntimeError(f"无法解析 {path}: {exc}") from exc

    edges: set[tuple[str, str]] = set()
    top_edges: set[tuple[str, str]] = set()
    lines: dict[tuple[str, str], int] = {}
    for module, tree in trees.items():
        for name, line, top_level in _imports(tree, module, modules[module].name == "__init__.py"):
            target = name if name in modules else None
            if target is None:
                # ``import qsmith.questions`` 的父包也可能已存在
                parts = name.split(".")
                for end in range(len(parts), 0, -1):
                    candidate = ".".join(parts[:end])
                    if candidate in modules:
                        target = candidate
                        break
            if target and target != module:
                edges.add((module, target))
                lines.setdefault((module, target), line)
                if top_level:
                    top_edges.add((module, target))
    return modules, edges, top_edges, lines


def _cycles(modules: dict[str, Path], edges: set[tuple[str, str]]) -> list[set[str]]:
    adjacency: dict[str, list[str]] = {name: [] for name in modules}
    for source, target in edges:
        adjacency.setdefault(source, []).append(target)
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[set[str]] = []
    counter = 0

    def visit(node: str) -> None:
        nonlocal counter
        index[node] = low[node] = counter
        counter += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in adjacency.get(node, []):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            component: set[str] = set()
            while True:
                item = stack.pop()
                on_stack.discard(item)
                component.add(item)
                if item == node:
                    break
            if len(component) > 1:
                components.append(component)

    for name in modules:
        if name not in index:
            visit(name)
    return components


def _new_flat_modules(root: Path) -> tuple[list[str], bool]:
    """返回 (新增平铺模块, 基线是否可用)。基线取 Git HEAD，避免把数量当阈值。"""
    try:
        result = subprocess.run(
            [
                "git", "-C", str(root), "ls-tree", "-r", "--name-only", "HEAD",
                "--", "qsmith", "mathbank",
            ],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return [], False
    baseline = {
        name.replace("mathbank/", "qsmith/", 1)
        for name in result.stdout.decode("utf-8", "replace").splitlines()
        if (
            (name.startswith("qsmith/") or name.startswith("mathbank/"))
            and name.count("/") == 1
            and name.endswith(".py")
        )
    }
    current = {f"qsmith/{p.name}" for p in (root / "qsmith").glob("*.py")}
    return sorted(current - baseline), True


def _strip_js_comments(text: str) -> str:
    """去掉 // 与 /* */ 注释，保留字符串与换行，避免把说明文字当代码。"""
    out: list[str] = []
    index = 0
    length = len(text)
    mode: str | None = None
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
        if mode is None:
            if char == "/" and nxt == "/":
                mode, index = "line", index + 2
                out.append("  ")
            elif char == "/" and nxt == "*":
                mode, index = "block", index + 2
                out.append("  ")
            elif char in "'\"`":
                mode, index = char, index + 1
                out.append(char)
            else:
                out.append(char)
                index += 1
        elif mode == "line":
            out.append("\n" if char == "\n" else " ")
            if char == "\n":
                mode = None
            index += 1
        elif mode == "block":
            if char == "*" and nxt == "/":
                mode, index = None, index + 2
                out.append("  ")
            else:
                out.append("\n" if char == "\n" else " ")
                index += 1
        else:
            out.append(char)
            if char == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 2
                continue
            if char == mode:
                mode = None
            index += 1
    return "".join(out)


def collect(root: Path) -> list[Finding]:
    root = root.resolve()
    modules, edges, top_edges, lines = _graph(root)
    findings: list[Finding] = []

    # 只有模块导入期（顶层）的循环才必然参与初始化；函数内延迟导入单列，不冒充运行时环。
    for component in _cycles(modules, top_edges):
        for module in sorted(component):
            path = modules[module].relative_to(root).as_posix()
            internal = next((line for (src, _), line in lines.items() if src == module), 1)
            findings.append(
                Finding(path, internal, "high", "cycle", "循环依赖：" + " ↔ ".join(sorted(component)))
            )

    for source, target in sorted(edges):
        path = modules[source].relative_to(root).as_posix()
        line = lines.get((source, target), 1)
        if (source == "qsmith" or source.startswith("qsmith.")) and target == "main":
            findings.append(Finding(path, line, "high", "forbidden-import", "qsmith 模块不得导入 main"))
        if (source == "qsmith" or source.startswith("qsmith.")) and target.startswith("scripts."):
            findings.append(Finding(path, line, "high", "forbidden-import", "qsmith 模块不得导入 scripts"))
        if source.startswith("scripts.") and target == "main":
            findings.append(
                Finding(path, line, "medium", "reverse-dependency-candidate", "scripts 导入 main，方向待复核")
            )
        if source.startswith("qsmith.") and target == "qsmith.app" and source != "qsmith.app":
            findings.append(
                Finding(path, line, "high", "reverse-dependency-candidate", "业务模块不得反向依赖 qsmith.app")
            )

    for path in _scan_paths(root):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"无法读取 {path}: {exc}") from exc
        for match in DYNAMIC_RE.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            findings.append(
                Finding(
                    path.relative_to(root).as_posix(),
                    line,
                    "info",
                    "dynamic-import",
                    "动态导入未验证，需人工确认目标模块",
                )
            )

    new_flat, baseline_ok = _new_flat_modules(root)
    for name in new_flat:
        findings.append(Finding(name, 1, "high", "new-flat-module", "新增平铺模块，应下沉到 mathbank 子包"))
    if not baseline_ok:
        findings.append(
            Finding("qsmith", 1, "info", "baseline-unavailable", "Git 基线不可用，未判定新增平铺模块")
        )

    js_root = root / "static" / "js"
    if js_root.is_dir():
        for path in sorted(js_root.rglob("*.js")):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise RuntimeError(f"无法读取 {path}: {exc}") from exc
            rel = path.relative_to(root).as_posix()
            code = _strip_js_comments(text)
            for match in JS_LOOKBEHIND_RE.finditer(code):
                line = code.count("\n", 0, match.start()) + 1
                findings.append(Finding(rel, line, "high", "js-lookbehind", "禁止正则后行断言"))
            for match in JS_ESM_RE.finditer(code):
                line = code.count("\n", 0, match.start()) + 1
                findings.append(Finding(rel, line, "high", "js-esm", "禁止 ESM import/export"))

    for html in [root / "static" / "index.html", *sorted((root / "templates").rglob("*.html"))]:
        if not html.is_file():
            continue
        text = html.read_text(encoding="utf-8")
        if re.search(r"type\s*=\s*[\"']module[\"']", text, re.IGNORECASE):
            findings.append(
                Finding(html.relative_to(root).as_posix(), 1, "high", "html-module-script", "禁止 type=module")
            )

    for name in BUILD_FILES:
        if (root / name).exists():
            findings.append(Finding(name, 1, "high", "build-system", "禁止新增前端构建配置"))
    return findings
