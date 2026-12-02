# qsmith.runtime

运行时策略、后台任务、更新源与平台文件锁的实现。B2 把这些模块从 `qsmith/` 顶层迁入本包，旧路径继续提供 re-export shim。

## 职责

- `ai_timeouts.py`：解析并冻结普通 AI 与文档 AI 的等待上限。环境变量只在启动加载 `.env` 后读取一次，取值限制在 60–7200 秒，非法值回退默认值。
- `health.py`：生成启动就绪诊断；只读取数据库版本和运行时状态，不执行迁移或写入。
- `runtime_components.py`：管理 Pandoc 的下载、校验、安装、探测与状态查询，安装目录和日志路径来自 `qsmith.paths`。
- `task_manager.py`：提供有界后台任务队列、协作取消、终态记录和已完成任务迭代，供上传、拆卷、导出等长任务使用。
- `update_source.py`：只读取显式配置的 `QSMITH_UPDATE_REPO`；旧名 `MATHBANK_UPDATE_REPO` 仅作兼容回退，缺省或非法时返回 `update_enabled=false`，不在 import 时访问网络。
- `windows_file_lock.py`：Windows 原生字节范围文件锁，供启动器实例互斥使用。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.runtime.ai_timeouts` | `AI_REQUEST_TIMEOUT_SECONDS`, `DOCUMENT_AI_TIMEOUT_SECONDS`, `resolve_ai_timeouts` | 读取 AI 等待策略 |
| `qsmith.runtime.health` | `readiness_report` | 启动就绪诊断 |
| `qsmith.runtime.runtime_components` | `PANDOC_INSTALL_MANAGER`, `pandoc_status`, `find_usable_pandoc` | Pandoc 生命周期 |
| `qsmith.runtime.task_manager` | `TaskManager`, `TaskCancelled`, `TaskQueueFull`, `iter_completed_futures` | 后台任务管理 |
| `qsmith.runtime.update_source` | `get_update_source` | 校验更新仓库配置 |
| `qsmith.runtime.windows_file_lock` | `lock`, `unlock` | 平台文件锁 |

生产入口仍从 `main.py` 或 `scripts/` 调用；本包不导入 `main`，也不在 import 时启动服务。

## 依赖

- 标准库，以及 `qsmith.paths` 提供的绝对路径。
- `runtime_components` 复用 `qsmith.processing_limits` 的下载和安装上限。
- `health` 只从 `qsmith.storage.db_migrations` 读取 `LATEST_SCHEMA_VERSION` 这个纯常量，不持有数据库会话。
- 除这个常量外，runtime 不导入存储实现、`main` 或 API 路由；依赖方向是 `app → runtime`。

## 验证

在独立源码副本执行，禁止在工作树根导入 `main` 或触发正式初始化：

```text
python -m pytest tests/test_ai_timeouts.py tests/test_health.py \
  tests/test_runtime_components.py tests/test_task_manager.py \
  tests/test_update_source.py -q
python -m scripts.governance.check readmes
```

验证重点是：环境值只解析一次、任务取消能到达终态、更新源缺省禁用、锁释放后文件仍可写。结果写入 `.工作区/项目治理/B2/`。

## B2 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现。导出符号与 `qsmith.runtime.<module>` 是同一批对象；下表的调用方计数来自 B2 迁移前的静态扫描，逐文件清单保存在 `.工作区/项目治理/B2/registry/shims.md`。

| 旧路径 | 新实现 | 导出符号 | 调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/ai_timeouts.py` | `qsmith/runtime/ai_timeouts.py` | 12 个：`AITimeoutPolicy`, `AI_REQUEST_TIMEOUT_ENV`, `AI_REQUEST_TIMEOUT_SECONDS`, `DEFAULT_AI_REQUEST_TIMEOUT_SECONDS`, `DEFAULT_DOCUMENT_AI_TIMEOUT_SECONDS`, `DOCUMENT_AI_TIMEOUT_ENV`, `DOCUMENT_AI_TIMEOUT_SECONDS`, `MAX_AI_TIMEOUT_SECONDS`, `MIN_AI_TIMEOUT_SECONDS`, `_POLICY`, `_configured_seconds`, `resolve_ai_timeouts` | 23 个文件（其中测试 19 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/health.py` | `qsmith/runtime/health.py` | 1 个：`readiness_report` | 2 个文件（其中测试 1 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/runtime_components.py` | `qsmith/runtime/runtime_components.py` | 30 个：`PANDOC_ACTIVE_STATUSES`, `PANDOC_ASSETS`, `PANDOC_DOWNLOAD_DIR`, `PANDOC_INSTALL_LOG`, `PANDOC_INSTALL_MANAGER`, `PANDOC_MAX_ARCHIVE_BYTES`, `PANDOC_MAX_EXTRACTED_BYTES`, `PANDOC_RUNTIME_DIR`, `PANDOC_STAGE_LABELS`, `PANDOC_VERSION`, `PandocInstallError`, `PandocInstallManager`, `_append_install_log`, `_asset_for_current_platform`, `_cleanup_path`, `_download`, `_install_pandoc`, `_managed_binary`, `_pandoc_candidates`, `_platform_key`, `_probe_pandoc`, `_process_output`, `_safe_members`, `_sha256`, `_smoke_pandoc`, `_source_urls`, `_verified_archive`, `find_usable_pandoc`, `pandoc_status`, `sys_platform` | 3 个文件（其中测试 1 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/task_manager.py` | `qsmith/runtime/task_manager.py` | 6 个：`TERMINAL_STATUSES`, `TaskCancelled`, `TaskManager`, `TaskQueueFull`, `_TaskRecord`, `iter_completed_futures` | 66 个文件（其中测试 43 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/update_source.py` | `qsmith/runtime/update_source.py` | 1 个：`get_update_source` | 2 个文件（其中测试 1 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/windows_file_lock.py` | `qsmith/runtime/windows_file_lock.py` | 5 个：`_Overlapped`, `_failure`, `_get_api`, `lock`, `unlock` | 2 个文件（其中测试 1 个） | B10 验收后由主 Agent 裁定删除 |

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=150 source=AGENTS.md L198 owner=runtime action=迁 type=契约 -->
### L198 · 契约

- 通过单值 `association_group_id` 进行变式题、子母题双向绑定；同组全部互相关联，连接两个不同组会合并整组，不能表达一题多组、独立两两关系或母子方向。读取/解除使用 `GET/DELETE /api/questions/{id}/associated`，建立使用 `POST /api/questions/{id}/associate`（表单 `target_id`）。

<!-- S5 id=178 source=AGENTS.md L231 owner=runtime action=迁 type=契约 -->
### L231 · 契约

- **Python 环境自愈**：macOS 包不内置 Python，运行前要求本机已安装 Python 3.10+；macOS 必须依次探测可用的 `python3` / 具名 Python 3.10+ 解释器，使用项目隔离的 `venv` 并通过 `python -m pip` 补齐锁定依赖；旧 `venv` 不兼容时先保留临时备份、自动重建，并仅在新服务通过健康检查后清理备份。Windows 便携包面向 Windows 10/11 x64，内置完整 Python 及应用本地 VC++ 运行时，无需本机另行安装。生产式双击启动不得携带 `--reload`。

<!-- S5 id=180 source=AGENTS.md L233 owner=runtime action=迁 type=契约 -->
### L233 · 契约

- **跨平台私有文件写入**：`os.fchmod` 等仅 Unix 可用的接口必须通过 `getattr` / 能力探测后调用，并保证任何失败路径都会关闭文件描述符、清理临时文件；不得只捕获 `OSError` 来假设接口在 Windows 上存在。涉及平台专用 API 的代码必须增加“接口缺失”模拟测试。

<!-- S5 id=184 source=AGENTS.md L237 owner=runtime action=迁 type=契约 -->
### L237 · 契约

- **依赖准备**：Windows 便携包只检查必需包能否导入，缺失时显示实际 import 错误并提示重新完整解压；源码与 macOS 在 requirements.txt 变化或依赖缺失时通过选定 Python 的 `-m pip install -r` 自动补齐，再验证导入。requirements.sha256 仅作缓存，不因缓存写入失败阻止启动。macOS 保留不兼容 venv 后重建，创建失败恢复旧环境，仅新服务成功后清理备份。

<!-- S5 id=185 source=AGENTS.md L238 owner=runtime action=迁 type=契约 -->
### L238 · 契约

- **服务就绪与关闭**：两端以 `-u -m uvicorn main:app` 后台启动，保留代理环境，日志统一写入 `.system_generated/server.log`。启动器等待 `/healthz` 就绪（最长 60 秒，单次 2 秒，直连本地不走代理）；以传给子进程的 `QSMITH_LAUNCH_ID` 对应 HTTP `server_instance_id` 区分本次服务，不依赖系统 PID 是否为最终监听进程。失败显示实际服务日志并写 probe.log，不自动终止启动缓慢的服务。网页 `/api/shutdown` 的本地 Token 与实例 ID 校验仍保留，以正常退出释放数据库；升级后的前端同时发送 `X-QSmith-Launch-ID` 与旧 `X-MathBank-Launch-ID`，后端仍以当前实例值核验，避免旧服务尚在运行时出现“显示已关闭但进程未退出”。

<!-- S5 id=253 source=AGENTS.md L307 owner=runtime action=迁 type=契约 -->
### L307 · 契约

- **有界任务与协作取消**：PDF/Word 导入共用 `qsmith.task_manager.TaskManager`，默认最多 2 个工作任务与 4 个排队任务，PDF 最多 80 页；首次页OCR默认4路、可配置1至12路，并与辅助视觉调用共用进程总名额，辅助lane最多4路。前端轮询 `/api/tasks/{task_id}/status`，点击【中止拆分】或按 `ESC` 调用取消；工作线程必须在阶段转换和付费 AI 调用前检查取消信号。`completed` / `error` / `cancelled` 是不可覆盖终态，取消端点必须复核最终状态，不能把刚完成任务误报为已取消。

<!-- S5 id=305 source=AGENTS.md L362 owner=runtime action=迁 type=契约 -->
### L362 · 契约

- **纯数字定界符兼容**：同一文字位置的普通数字仅增加/移除数学定界符（如 `28` 与 `$28$`）可视为排版变化；使用比较副本核对，不改写源文、不凭空增加锁。已有数字锁须保留来源及恢复计数，错误/重复 ID 仍核对。数值、正负号、小数、百分号、数字分组、上下标和插图位置不可忽略；存在未解析运算符或下标等结构时保留严格路径，不得借普通文本清洗吞掉 `−`、`⋅`、`*`、`_` 等数学信息。

<!-- S5 id=378 source=AGENTS.md L441 owner=runtime action=迁 type=契约 -->
### L441 · 契约

- 前端启动 1 秒静默检测，有新版本时设置齿轮亮起红点；提供专属【版本更新】控制台与版本忽略功能。

<!-- S5 id=398 source=AGENTS.md L464 owner=runtime action=迁 type=契约 -->
### L464 · 契约

- **便携包覆盖更新**：Windows 先备存旧内嵌 `python/`，再复制新版解压目录的内容到原目录并覆盖同名文件，避免旧原生依赖及其安装元数据与新版混用。macOS 默认用 Finder 分两次复制：第一批复制新版根目录中除 `static/` 外的内容；第二批只把新版 `static/` 中除 `uploads/` 外的内容复制到旧 `static/` 内。旧 `static/uploads/` 保留原位，禁止替换整个旧 `static/`。`/usr/bin/ditto` 合并仅作为备用，参数顺序是新版目录、原题库目录。中英文 README、包内说明和介绍站同步此步骤。审核以合成旧版题库覆盖、原路径重启、系统版本和原数据校验为准。

<!-- S5 id=399 source=AGENTS.md L465 owner=runtime action=迁 type=契约 -->
### L465 · 契约

- **题号排版盘点工具**：`scripts/audit_subquestion_numbering.py` 可为题号排版盘点导出题文证据，按精确路径留在本机，执行记录和生成报告也仅留本机。

<!-- S5 id=400 source=AGENTS.md L466 owner=runtime action=迁 type=契约 -->
### L466 · 契约

- **启动诊断**：服务启动打印 Python 环境、PDF Inspector、PyMuPDF、XeLaTeX、Pandoc 及数据库状态。

<!-- S5 id=402 source=AGENTS.md L468 owner=runtime action=迁 type=契约 -->
### L468 · 契约

- **内部工具排除**：按第 2 节“本机工具、公开 Git 与便携包边界”的唯一清单维护，正常产品模块和回归测试继续公开；Git 忽略与发布包排除分别验证，不删除本机工具或改写正式题库。

<!-- S5 id=405 source=AGENTS.md L471 owner=runtime action=迁 type=契约 -->
### L471 · 契约

- **依赖与目标平台**：`requirements.txt` 与 `requirements-dev.txt` 使用精确版本；Windows 交叉构建额外读取 `requirements-windows.txt`，目标平台依赖必须在共享运行时锁或 Windows 锁中显式固定，禁止依赖构建主机的 `sys_platform` marker。构建下载 wheel 必须使用 `sys.executable -m pip`。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=188 source=AGENTS.md L241 owner=runtime action=证 type=历史证据 -->
### L241 · 历史证据

- **大题库启动与读取边界**：顶栏就绪状态仅请求 `/healthz`，校验 HTTP 成功及 `ready`，与 `/api/settings` 偏好读取独立并设置有界超时；不得以无分页题目列表检测配置。题库与组卷列表继续服务端分页，分页摘要及已关联题列表的知识点仅返回 `code` / `name` / `role` / `status`，SQL 层不加载 `scope` / `evidence_source` / `evidence` / `reason` / `origin`；详情、保存、同步导出和完整备份继续完整保留审核数据，无分页旧接口保持兼容。关联目标通过 `GET /api/questions/association-candidates` 按需分页（最多20项）和字面关键词搜索，`seq_num` 按全库连续题号精确定位、`question_id` 按稳定ID补载；返回短题干，不加载知识点或解析。首屏和普通切题不得预取全库候选，已选目标、旧草稿及保存基线保持；切题取消旧的详情、关联和候选 GET，仍保留请求序号与编辑会话保护。使用次数校准以单条相关计数 SQL 仅修复差异，图片引用扫描分批读取并在全量核对成功后才清理，启动指纹回填不加载知识点证据。提交后的 JSON/Markdown 导出由 `qsmith.background_export.DatabaseExportQueue` 合并短时间内的连续请求，最多一个工作线程及一个待处理快照，导出期间新提交必须补做下一轮；正常关闭等待待处理导出完成。显式同步导出继续原有读快照与原子文件替换语义。本优化不提高 schema v13 版本，不清理旧浏览器数据；新运行模块必须进入两平台应用复制清单。专项为 `tests/test_large_library_api.py`、`tests/test_large_library_frontend.py`、`tests/test_large_library_maintenance.py`、`tests/test_large_library_startup.py`、`tests/test_background_export.py` 与 `tests/test_large_library_upgrade.py`，接口与浏览器验证仍使用无正式数据及凭据的隔离源码副本。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=33 source=AGENTS.md L65-67 owner=runtime action=检 type=脚本化 -->
### L65-67 · 脚本化

> **处理等待统一策略（2026-10-25）**：`qsmith.ai_timeouts`集中定义普通AI默认900秒（分类、解答、单题OCR、绘图/纠错、选题、LaTeX错误解释、单题配图复核）和文档AI默认1800秒（逐页识图、拆卷、来源核验/修复）；可在`.env`用`MATHBANK_AI_REQUEST_TIMEOUT_SECONDS`和`MATHBANK_DOCUMENT_AI_TIMEOUT_SECONDS`分别设置60至7200秒整数，非法值只报告字段名并回退默认。`main.py`在业务模块导入前加载项目路径下`.env`，重启后冻结生效。普通requests值是连接/无数据等待而非整任务墙钟；PDF流仍以文档策略控制单次总deadline与独立名额等待。取消检查、原重试次数、未知读取结果不自动重发等边界保留。`qsmith.processing_timeouts`定义TikZ/公式PNG120秒、PDF每遍编译/Word转换/原Word渲染300秒、Pandoc下载单次读120秒和探针30秒；进程终止、锁和清理时限不套用处理预算。前端`QSmithTimeouts`集中设置本地探测30秒、任务/查重/关系查询60秒、上传/分享任务提交600秒、Pandoc安装前台等待30分钟；AI等待不新增更短倒计时。网络断连和查询超时继续接回原任务/UUID，不自动新建重复任务；诊断允许显示实际配置至7200秒。专项`tests/test_ai_timeouts.py`、`tests/test_processing_timeouts.py`、`tests/test_frontend_timeouts.py`与原供应商、文档重试/取消、流接收、Word/PDF导出、分享后台任务测试均使用隔离源码副本与虚拟时钟，不能用长时间sleep或正式模型重复调用证明时限已接线。
>
> **持久化目录写入预检**：`qsmith.storage_access` 仅依赖标准库，在启动锁、运行环境准备及数据库初始化前用随机私有文件按实际用途检查创建/写入、fsync、替换、回读和删除；仅确需创建子目录的任务、上传、预检与备份位置要求建子目录权限；现有数据库/WAL/SHM及锁/日志只用不截断的`r+b`打开关闭检查文件级只读/ACL。路径仍来自`qsmith.paths`，不自动修改ACL、提权或迁移数据。已有服务就绪时启动器仍直接打开，不做探针；Windows源码首次venv创建前执行`-B -m scripts.windows_launcher --check-write-access`。检查不放入每次`/healthz`或心跳。分享接收在读取正文前检查暂存目录，新任务在旧UUID回放判断后检查回执目录，预检/备份/导出在大规模读写前检查各自输出位置；导入在完整备份前检查数据库文件/父目录和确有图片时的图片目录。导出不要求输入数据库或图片可写，纯文字包不额外探测图片写权限；派生JSON/Markdown只检查自己的输出目录，失败不反转已提交导入。权限、空间、路径过长与持续占用错误显示用途及处理方法，API使用固定逻辑/相对目录标签，不输出原始异常路径；探针后权限变化仍由原有事务与unknown回执保护。专项`tests/test_storage_access.py`、`tests/test_library_transfer_storage_api.py`、`tests/test_windows_launcher.py`与分享任务/上传/备份测试，macOS模拟和Windows原生ACL验收分别报告。

<!-- S5 id=36 source=AGENTS.md L77 owner=runtime action=检 type=脚本化 -->
### L77 · 脚本化

- **常用容量集中配置（2026-10-25）**：`qsmith.processing_limits`在主入口加载.env后解析并冻结有界整数；默认图片10MiB/3000万像素、规范化20MiB、文档30MiB、TeX/Markdown5MiB、PDF80页、文档2工作线程+4排队、分类4图/每图4MiB保持。上限与范围以LIMIT_SPECS为源，`editable_limit_options`把7项可编辑值提供给设置页，其余项只在`docs/user/quickstart.md`说明；无效值告警并回默认，不回显原输入。`/api/settings.processing_limits`及首页数值启动数据向前端提供同一有效容量，预检与错误文案随之变化；修改容量须重启，不自动扩大ZIP解压/原生渲染等独立安全预算。PDF_OCR_CONCURRENCY的1–12实际到达普通PDF工作线程和page_slot总门，辅助核验最多4并共享总名额，页面PNG/详情或区域保守权重仍受96MiB并发文件预算；取消及真实HTTP未结束的占用继续计数，不突破现有调用预算。专项`tests/test_processing_limits.py`与`tests/test_processing_limits_runtime.py`使用隔离普通云PDF真实上传线程验证6路峰值和总门，默认4路不变。

<!-- S5 id=181 source=AGENTS.md L234 owner=runtime action=检 type=脚本化 -->
### L234 · 脚本化

- **Windows 日志编码安全**：`main.py` 必须在导入可能输出日志的业务模块前将 stdout/stderr 设为 UTF-8；被导入模块不得在模块顶层打印 Emoji 或其他依赖终端编码的装饰字符，启动与后台日志优先使用 ASCII/GBK 均可表示的文本。必须保留一次 CP936 严格输出环境下的直接导入回归测试，防止重定向日志时触发 `UnicodeEncodeError`。

<!-- S5 id=186 source=AGENTS.md L239 owner=runtime action=检 type=脚本化 -->
### L239 · 脚本化

- **启动端口确认与记忆（2026-10-28）**：共享启动器默认 8000，优先复用本目录已就绪实例；其他应用占用时仅建议候选端口，最多检查 20 个（默认 8000–8019），在终端明确输入 `y` / `yes` 后才换地址。非交互环境、取消及归属待确认时均不另起服务；`QSMITH_PORT` 可固定端口且不自动漂移，旧 `MATHBANK_PORT` 仅作兼容回退。健康探测、Uvicorn 与浏览器共用地址，成功就绪后原子记忆到被忽略的 `.system_generated/launcher-settings.json`，后续优先复用；缓存损坏回默认，记忆失败不反转成功启动。运行锁忙或慢启动超时不得另起第二份；仅已退出的本次子进程日志明确表示绑定冲突时可重新提示候选。草稿、选题篮、未保存卷面信息继续保留原 LocalStorage，换端口不会自动迁移，确认提示须写明原地址与影响；不清空、覆盖或跨浏览器搬运。专项为 `tests/test_launcher_ports.py`、`tests/test_launcher_ports_integration.py`、`tests/test_windows_launcher.py`，仅用合成 HTTP/临时源码及无真实数据的端口验证，Windows 原生验收另报。

<!-- S5 id=187 source=AGENTS.md L240 owner=runtime action=检 type=脚本化 -->
### L240 · 脚本化

- **前端静默重试与 UI 兜底**：首屏抓取异常时自动重试（间隔 1.5 秒，上限 3 次），多次失败展现带有 `[重新加载]` 按钮的错误提示面板。分类填充入口设置 DOM 空值防护。

<!-- S5 id=300 source=AGENTS.md L357 owner=runtime action=检 type=脚本化 -->
### L357 · 脚本化

- **重复公式与比较预算**：兼容新增数学定界符时，按原公式所在的精确正文前缀逐步筛选配对，再限制最多32条有效路径，并限制累计投影字符预算；不能先枚举所有重复公式组合而把正常题目误报为公式缺失。来源定位仍不得依赖公式值消歧，改公式、漏公式、移动公式或插图继续提示。
