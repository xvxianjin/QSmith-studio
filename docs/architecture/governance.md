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

扫描根 `README.md`、`README_EN.md`、`AGENTS.md` 和 `docs/**/*.md`：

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

<!-- S5 id=436 source=AGENTS.md L505 owner=governance action=检 type=脚本化 -->
### L505 · 脚本化

- **大题库启动浏览器专项**：`QSMITH_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_large_library_browser.py tests/test_preview_browser.py::test_association_switching_and_real_unsaved_changes` 在独立临时服务中验证首屏和快速切题不发起全库请求、候选分页保留已选目标、编号精确定位及旧草稿关联恢复；真实坐标点击前须等待编辑器平滑滚动与布局稳定。

<!-- S5 id=438 source=AGENTS.md L507 owner=governance action=检 type=脚本化 -->
### L507 · 脚本化

- **Python 版本**：最低 Python 3.10。

<!-- S5 id=440 source=AGENTS.md L509 owner=governance action=检 type=脚本化 -->
### L509 · 脚本化

- **本地启动**：`uvicorn main:app --reload`

<!-- S5 id=53 source=AGENTS.md L95 owner=repo:docs action=检 type=脚本化 -->
### L95 · 脚本化

  - **独立公式编号防重叠**：所有网页预览共用 `app.css`，KaTeX 独立公式按正文与编号的完整固有宽度排版；`\tag` / `\tag*` 及多行编号参与占位并与正文至少间隔 `1em`，左侧编号 `leqno` 使用对应反向间距。超宽时整行横向滚动，保留完整首尾、编号、字号和多行基线；不修改第三方 KaTeX、输入、数据库或导出源码。专项 `QSMITH_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_equation_tag_browser.py` 覆盖缩窗、滚动到末端、短式、长编号、多行公式与各预览入口。

<!-- S5 id=133 source=AGENTS.md L180 owner=repo:docs action=检 type=脚本化 -->
### L180 · 脚本化

  - **分享后台任务与断线恢复**：网页使用 `POST /api/library-transfer/tasks/import`（multipart `file`/`client_request_id`）及 `POST /api/library-transfer/tasks/export`（JSON `client_request_id`/`question_ids` 或旧来源条件），以标准 UUID 绑定一次操作；同 UUID 同包 SHA/导出参数只返回原任务，不同意图返回409。单 worker 与有界队列、独立数据库 Session 执行，`GET /api/library-transfer/tasks/{id}` 回读阶段/计数/耗时及结果；导出完成后通过 `GET .../{id}/download` 由浏览器下载，不在页面构建完整ZIP Blob；启动时清理超过7天的旧导出文件，回执仍保留，文件过期返回410。原同步端点继续兼容。小型回执原子保存在 `qsmith.paths.SYSTEM_GENERATED_DIR/library_transfer_tasks/`，重启不自动重跑，提交窗口无法确认时明确标为unknown，不假称已回滚；旧 UUID 记录保留，用户有意再次追加须发新 UUID；同包 SHA 在已有导入 queued/running/committing 期间拒绝第二个 UUID，409返回 `active_import` 与原任务ID，网页接管查询，完成后仍可主动再次追加。关闭服务先温和等待已接受任务结束，再关闭派生同步导出队列。错误按校验、备份、数据库锁、存储及提交结果不明区分，只记录阶段、异常类及无题文/参数的栈定位。COMMIT抛错后必须用独立只读连接证明本批新ID全部不存在，才能删除本次图片；已提交或无法核实时保留图片并报告提交结果不明，不能因驱动/after_commit钩子抛错造成有题无图。
