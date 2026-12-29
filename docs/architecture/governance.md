# 治理检查用法

治理检查是只读的静态检查，用标准库实现。它帮助发现断链、模块文档缺口和明确的依赖方向问题，不是架构评审的替代品。

## 命令

在项目根目录运行：

```bash
python -m scripts.governance.check all
python -m scripts.governance.check docs
python -m scripts.governance.check readmes
python -m scripts.governance.check boundaries
```

可选参数：

- `--root PATH`：指定仓库根目录，默认当前目录。
- `--strict`：存在 `high` 时返回非零；`error` 始终非零。
- 不带子命令时等价于 `all`。

输出每行一个 finding，格式为：

```text
file:line: severity: category: message
```

最后一行是各级别计数，并明确打印当前模式：默认 report 只报告存量，不代表架构合格；`--strict` 才把明确违规转为非零退出码。

## 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 检查完成。默认模式下即使有 high/medium 也返回 0；strict 模式下没有 high |
| `1` | strict 模式下存在 high |
| `2` | 参数、根目录、解析、IO 或检查器内部错误；无论是否 strict 都非零 |

解析或 IO 错误不会被吞掉，也不会被当成“没有问题”。

## 三类检查

### docs

扫描仓库根目录的 `README.md`、`README_EN.md` 和 `docs/**/*.md`：

- 检查本地 Markdown 链接目标和 `#锚点`。
- 跳过代码块、行内代码、外部 URL 和纯 URL。
- 外部 URL 跳过；指向仓库目录之外的本地路径记为 `outside-root` info。
- 被 Git 忽略且未跟踪的本机材料（如 `docs/` 下的本机计划）记为 `local-only` info，不冒充断链。
- 目标文件不存在为 high；锚点不存在为 high；重复标题锚点为 medium。

它做的是启发式静态解析，不判断渲染器差异、HTML 链接或 Markdown 语义是否正确。

### readmes

扫描 `qsmith/` 下的 Python 包：

- 已存在的包缺 README，或 README 缺**职责、入口、依赖、验证**中的一节，记 medium。
- 一个包下有三个及以上 Python 模块但缺 `contract.md`，记 medium。
- 顶层模块缺 docstring，记 info。
- 检查只针对实际存在的包报告缺口，不会创建空目录或空包。

### boundaries

用 AST 分析项目内导入：

- 顶层导入形成的循环，high。
- `qsmith` 导入 `main` 或 `scripts.*`，high。
- 业务模块反向导入 `qsmith.app`，high。
- `scripts` 导入 `main`，medium 的 `reverse-dependency-candidate`，需要逐项复核。
- 动态导入只报 info，表示静态检查未验证。
- 静态脚本中的构建系统痕迹和正则后行断言会单独检查；它不是浏览器兼容性测试。

检查直接读取工作树的包和导入关系，不使用固定文件数量阈值；提交前应以当前工作树结果为准。

## 测试与 CI

专项测试：

```bash
python -m pytest --confcutdir=tests/governance tests/governance -q
```

`--confcutdir` 阻止 pytest 向上加载根 `tests/conftest.py`；否则根 conftest 会导入 `main` 和 `qsmith.storage.database`，治理测试就不再是独立进程。CI 的 `governance` job 运行同一组命令，并把发布守卫和隐私守卫放在单独步骤：

```bash
python -m pytest tests/test_release_hardening.py tests/test_gitignore_privacy.py -q
```

CI 另有 `desktop-host-windows` job，在干净的 Windows 工作区实际编译开发版桌面宿主、校验 exe 与 `desktop-runtime/` 文件，在 runner 提供 WebView2 Runtime 时运行 `--self-test`，并运行桌面/边车/生命周期/发布策略/更新测试；runner 无 WebView2 Runtime 时只跳过自检并说明，编译与产物校验仍必须通过。

本地检查通过只说明本地命令通过；远端 CI 是否运行、是否通过，要另行查看，不能用本地结果代替。

## 验证与执行约束

- **Python 版本**：最低 Python 3.10。
- **本地启动**：`uvicorn main:app --reload`
