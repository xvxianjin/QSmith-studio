# qsmith.exchange

题库交换域：同步 JSON/Markdown 导出、完整交换数据序列化、题库分享包、后台库迁移任务、分享上传路由和 `content_sources` 声明快照。B5 把原来位于 `qsmith/` 顶层的 6 个模块迁到这里；旧路径继续提供显式 re-export shim。`qsmith/resources/content_sources.json` 是声明快照的公开数据文件，仍留在原路径，不属于 B5 移动项，也不复制第二份。

## 职责

- `content_sources.py`：声明快照的唯一读取、校验和序列化入口。默认合并公开资源与可选的 `.system_generated/content_sources.local.json`，从同一快照生成 JSON/TXT 包级声明；显式 `path` 只读指定文件。
- `sync_helper.py`：题库 JSON 交换序列化、同步导出、AI Markdown 导出和 Markdown 题库生成；写文件时使用临时文件与原子替换，调用方传入 Session 和教材版本。
- `library_transfer.py`：题库分享包（`mathbank-library-transfer` v1）的筛选、导出、检查、预检和导入；锁定 `manifest.json`、`questions.json`、`assets/` 的大小与 SHA-256，校验记录、图片引用、课程范围和知识点定义，导入使用调用方 Session 和事务。
- `library_transfer_tasks.py`：后台库迁移任务的 UUID、回执、去重、冲突、错误分类和有界队列；不在 import 时启动 worker。
- `library_transfer_upload.py`：分享导入/导出上传专用 FastAPI 路由、multipart 接收门和 spool 清理，由应用层注入根路径和鉴权顺序。
- `background_export.py`：提交后 JSON/Markdown 导出队列，合并短时间连续请求，单工作线程加一个待处理快照；导出函数由调用方注入。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.exchange.content_sources` | `load_content_sources`, `validate_content_sources`, `content_source_export_files`, `content_sources_json_bytes`, `content_sources_notice` | 声明快照读取、校验与包级附件 |
| `qsmith.exchange.sync_helper` | `serialize_exchange_questions`, `export_database_to_files`, `clean_latex_to_markdown_for_ai`, `generate_markdown_library` | JSON/Markdown 交换与同步导出 |
| `qsmith.exchange.library_transfer` | `prepare_library_import`, `inspect_library_zip`, `export_library_zip`, `import_library_zip`, `preview_library_questions` | 分享包与库迁移 |
| `qsmith.exchange.library_transfer_tasks` | `LibraryTransferTasks`, `transfer_error`, `normalize_transfer_task_id` | 后台迁移任务与回执 |
| `qsmith.exchange.library_transfer_upload` | `create_library_transfer_upload_router` | 分享上传 HTTP 适配 |
| `qsmith.exchange.background_export` | `DatabaseExportQueue` | 提交后导出队列 |

`exchange/__init__.py` 不集中重导出这些模块，调用方使用完整模块路径，避免把 SQLAlchemy、FastAPI 或图像依赖带进每次 import。

## 依赖

- `content_sources` 只依赖标准库和 `qsmith.paths`；它是声明快照唯一源，不依赖 `exchange` 内其他模块。
- `sync_helper` 依赖 `qsmith.exchange.content_sources`、`qsmith.database`、`qsmith.storage_access`、`qsmith.asset_security`、`qsmith.curriculum.sub_knowledge` 和 `qsmith.paths`；写文件目标来自 `qsmith.paths.DATA_BACKUP_DIR`。
- `library_transfer` 依赖 `exchange.content_sources`、`exchange.sync_helper`、`qsmith.database`、`qsmith.asset_security`、`qsmith.storage_access`、`qsmith.curriculum.*`、`qsmith.questions.question_references`、`qsmith.question_assets` 和 `qsmith.image_layout`。`library_transfer_upload` 依赖 `exchange.library_transfer_tasks`、`qsmith.asset_security`、`qsmith.storage_access` 以及 FastAPI/Starlette 上传类型。
- 依赖方向保持 `应用/脚本 → exchange → storage/curriculum/questions/paths`；`qsmith.storage.backup` 和渲染侧的 `qsmith.word_export_helper` 可以读取 `exchange.content_sources` 的同一快照，但 `content_sources` 不反向导入它们，`exchange` 也不导入 `storage.backup` 或 `word_export_helper`，因此不形成模块环。
- 本包不在 import 时导入 `main`、启动服务、初始化数据库、迁移、播种资源或读取当前工作目录。

## 验证

B5 测试仍按仓库现状平铺在 `tests/`，没有新建 `tests/exchange/`；`文件归属.json` 的 `tests/exchange` 只是登记归属。迁移后在独立源码副本运行：

```text
python -m pytest tests/test_background_export.py tests/test_content_sources.py \
  tests/test_content_source_exports.py tests/test_content_sources_docx.py \
  tests/test_sync.py tests/test_sync_batch_export.py tests/test_sync_exchange_catalog_memory.py \
  tests/test_library_transfer.py tests/test_library_transfer_api.py \
  tests/test_library_transfer_tasks.py tests/test_library_transfer_tasks_api.py \
  tests/test_library_transfer_upload.py tests/test_library_transfer_batch_export.py \
  tests/test_library_transfer_batch_import.py tests/test_library_transfer_windows.py \
  tests/test_full_backup.py tests/test_architecture.py -q
python -m scripts.governance.check boundaries
```

重点核对备份/分享/库迁移的清单哈希、JSON 交换格式、包边界、声明快照一致性、旧 shim 的导出符号身份和上传/任务错误语义。完整基线对照、隔离冒烟、flaky 分类和证据哈希记录在 `.工作区/项目治理/B5/`。

## B5 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现。6 个 shim 均带 `__all__`，导出符号与 `qsmith.exchange.*` 是同一批对象；B5 后生产代码、脚本和测试已改为 canonical 导入，旧路径只供外部兼容。逐文件调用方和导出清单保存在 `.工作区/项目治理/B5/registry/shims.md` 与 `shims.json`。

| 旧路径 | 新实现 | 导出符号 | 迁移前调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/background_export.py` | `qsmith/exchange/background_export.py` | 5 | 2 个文件（测试 1 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/content_sources.py` | `qsmith/exchange/content_sources.py` | 15 | 11 个文件（测试 6 个） | 同上 |
| `qsmith/library_transfer.py` | `qsmith/exchange/library_transfer.py` | 123 | 12 个文件（测试 11 个） | 同上 |
| `qsmith/library_transfer_tasks.py` | `qsmith/exchange/library_transfer_tasks.py` | 39 | 4 个文件（测试 2 个） | 同上 |
| `qsmith/library_transfer_upload.py` | `qsmith/exchange/library_transfer_upload.py` | 27 | 3 个文件（测试 2 个） | 同上 |
| `qsmith/sync_helper.py` | `qsmith/exchange/sync_helper.py` | 33 | 17 个文件（测试 13 个） | 同上 |

退出条件统一为：B10 最终验收后由主 Agent 裁定删除；删除前全仓搜索旧导入、monkeypatch 字符串和发布树路径，并按批次单独执行，不把 shim 删除混入普通功能改动。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=39 source=AGENTS.md L81 owner=exchange action=证 type=历史证据 -->
### L81 · 历史证据

- **统一资料来源总表与历史注释兼容**：公开上游作者、仓库、许可适用范围及通用整理说明维护在 `qsmith/resources/content_sources.json`；个人收录批次的具体来源与处理记录只保存在 `qsmith.paths.LOCAL_CONTENT_SOURCES_PATH`（`.system_generated/content_sources.local.json`），不进入公开 Git 或程序便携包。默认读取时由 `qsmith.content_sources` 分别校验并合并公开表与可选本机表，再从同一快照生成 JSON/TXT 声明；显式指定文件时仅读取该文件，私有表重复 ID、非法结构或合并越限须明确失败，不能静默丢失来源；它是收录资料的来源总表，不按题目 ID 或卷名推断许可，不表示程序或全库题目采用同一许可。每题 `source` 继续记录具体卷名、年份和题号，逐题核对记录与待确认项继续保留。完整备份、题库分享包及试卷 ZIP 导出在包级各附一份 `content_sources.json` / `CONTENT_SOURCES.txt`，不向每题正文追加重复说明；历史 JSON 顶层数组继续兼容，并与旁置声明一起保存，Markdown 与 TeX 源文只在文件级注明一次，PDF 与独立 Word 的说明放入文档级元数据，不改变正文或试卷版面。备份与分享包严格校验新增可选声明成员及清单哈希，旧包可继续读取；恢复备份时将所带声明快照保留在目标数据库旁的 `restored_content_sources/<本次安全备份名>/`（可显式指定独立目录），不用旧声明覆盖当前程序资源；默认恢复声明目录由 Git 忽略。

<!-- S5 id=127 source=AGENTS.md L174 owner=exchange action=证 type=历史证据 -->
### L174 · 历史证据

  - 列表每页10题且滚动高度有界，摘要默认复用 `parseMarkdownWithMath`／`renderQuestionPreviewContent` 的安全预处理、KaTeX 及选项自适应规则；不得显示裸 LaTeX 或先截断公式源码。摘要采用有界盒子、完整预览按需展开，不对 KaTeX 内部使用 line-clamp 或缩小字号。只在选择界面的安全解析副本中将真实图片替为配图提示（先保护代码等字面内容，再以 DOM 处理图片），原题、公式、图片资源及 ZIP 不改；预览渲染时容器须已挂载，切回导出后复测选项宽度；“全选本页”“全选筛选结果”和“已选”视图区分，跨页／更换筛选保留勾选并始终显示已选数量。默认只导出显式 `question_ids` 快照，保留选择顺序；空、重复、无效或任一已删除 ID 均拒绝整次导出，严禁静默跳过。旧来源导出 API 保持兼容，但网页不再以不可见的来源范围直接打包。全选结果请求、分页、目录和筛选晚响应须绑定代次／筛选签名／选择修订，不能覆盖后续操作；全选在途禁用导出。导出前重新核验全部勾选 ID，成功响应确认已删除的题可显式移除，网络失败不能作为删除证据。导出选题与导入分享包通过顶部固定并列入口切换，导入不得藏在长列表底部；切换复位设置滚动体并保留筛选、页码、勾选及文件，忙碌时仍可查看另一面板但不得重复提交，重新打开时优先显示当前任务对应面板。压缩重复标题与数量说明，分页与导出按钮共用紧凑底栏，更多筛选为锚定浮层，点击外部收起；完成提示只显示在所属面板，进行中的提示保持全局可见。导入成功须刷新分享知识点目录及列表，同时保留勾选和已选考点。

<!-- S5 id=132 source=AGENTS.md L179 owner=exchange action=证 type=历史证据 -->
### L179 · 历史证据

  - **旧库缺图的导入前备份容错**：分享导入的自动备份显式使用 `create_full_backup(allow_missing_uploads=True)`，仅将实际不存在的旧题图片记录为缺失；数据库及原图片引用保真，其余可读图片逐文件归档并验证。不把目录、符号链接、越界引用、权限/空间/读写错误、数据库损坏或归档哈希失败视为缺图。手动及每日备份默认严格，CLI `scripts.backup --allow-missing-images` 可显式选择容错。图片完整时继续输出 v2；实际缺图使用 v3，清单 `assets_complete=false` 与 `database.missing_uploads` 必须和真实数据库引用、已归档图片严格对应且互不重叠；v1/v2 不得借缺图字段放宽验证。新程序可验证并恢复 v3，保留原文、引用和缺图事实并告警；旧版本不保证可读 v3。缺图摘要由 `backup_asset_warnings` 只返回计数与安全提示，详细相对清单留在备份；任务阶段、成功及后续失败回执保留 `backup_warnings`，网页在刷新/重连后仍显示警告。专项为完整备份、分享 API/任务/存储与真实浏览器回归；所有导入及恢复测试仅使用无正式库和凭据的隔离副本。

<!-- S5 id=136 source=AGENTS.md L183 owner=exchange action=证 type=历史证据 -->
### L183 · 历史证据

  - **万题分享性能边界**：分享图片在完整首帧解码、格式/像素及原图20MiB上限验证后，用快速安全编码检查同一20MiB输出上限，超限才回退原优化编码；不返回或写入该编码副本，普通上传/OCR的优化编码及图片原字节保真不变。相同指纹结果使用精确SimHash计数槽加速（总权重超过65535时回退原任意精度算法），不改指纹版本或候选语义；指纹按128行DBAPI executemany写入，旧版退役与失败回滚仍在本次事务内，兼容SQLite999绑定限制。分享导出先冻结有序轻量ID，再每128题于同一读快照读取、序列化、严格校验并逐题写出JSON，不把全量题文/依据与ORM图同时驻留；显式选择顺序、跨批引用、所有v1字段和JSON字节规则保留。提交后的JSON/Markdown同步导出也按128题使用同一读快照写出，JSON完整保留每题依据与历史字节格式，Markdown仅驻留需要的显示字段；不expunge调用方对象、不删审核字段。引用序列化中源题、来源标签及目标题统一每500个ID查询，兼容旧SQLite999参数限制。专项新增 `tests/test_library_transfer_batch_import.py`、`tests/test_library_transfer_batch_export.py`、`tests/test_library_transfer_record_memory.py`、`tests/test_raster_validation.py`、`tests/test_question_fingerprint_batches.py`、`tests/test_sync_exchange_catalog_memory.py`、`tests/test_sync_batch_export.py` 与 `tests/test_question_reference_batches.py`；真实大包验证须在隔离库检查题文、全部依据、ready指纹、图片哈希及完整性，并区分空库/已有库、直接模块/真实HTTP、Windows实机与本机证据。

<!-- S5 id=141 source=AGENTS.md L188 owner=exchange action=证 type=历史证据 -->
### L188 · 历史证据

  - 同步 JSON 保留顶层题目数组及旧字段，新增活跃 `sub_knowledge`、`active_version_code` 与全部版本 `curriculum_mappings`，用于关系证据和版本分类保真。AI 只读 Markdown 可展示补充路径，但普通筛选和 AI 选题仍以单值小节为准。Git 忽略的本机 JSON 交换工具属于内部维护流程，旧格式省略关系字段时保留原关系，显式空列表才清空；JSON 不包含图片字节，跨机器完整恢复须用完整备份。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=128 source=AGENTS.md L175 owner=exchange action=检 type=脚本化 -->
### L175 · 脚本化

  - 导入只接受符合版本、清单、哈希、图片及路径验证的分享 ZIP；不得使用 `extractall`，拒绝目录穿越、符号链接、重复或额外成员、无效图片及超限压缩内容。ZIP 上限 512 MiB，题目 JSON 512 MiB，展开合计 1 GiB；超限须按来源拆包，单图沿用已规范化图片的安全上限。导出在同一真实 SQLite 读快照中读取题目与关系，并验证生成包可被同版本读取。

<!-- S5 id=130 source=AGENTS.md L177 owner=exchange action=检 type=脚本化 -->
### L177 · 脚本化

  - **分享与启动校验一致**：分享预检在写入前验证规范书名/题号、引用文字与跨度、24字符前后锚点及知识点目录路径的层级，不能接受启动校验会拒绝的关系。历史主表及各教材镜像的 `NULL` 定位须与空字符串区分并在分享往返中原样保留，不为分享导出回写旧题。专项继续使用 `tests/test_library_transfer.py`。

<!-- S5 id=131 source=AGENTS.md L178 owner=exchange action=检 type=脚本化 -->
### L178 · 脚本化

  - 分享导入与现有图片生命周期写入共用进程锁；上传及完整预检在锁外完成，`prepare_library_import` 只解析、校验与暂存一次，通过私有单次能力绑定原包 SHA-256 和暂存图片哈希，备份成功后由同次导入复用，修改/伪造/过期能力均拒绝。题目 JSON 以 UTF-8 分块逐记录解析并流式校验哈希，保留重复字段、非法数值、尾部和大小限制，不让全量字节与 Unicode 副本同时驻留；每条解码后立即做同等严格校验；相同code且定义完全一致的知识点目录字段在本次任务驻留一份，每题角色、状态、顺序和依据保持独立。导入每128题flush并在原事务内写入预计算的完整指纹，只释放这些新题的ORM对象及已转存JSON后的私有解析依据副本；用户原包和数据库持久化依据不改、不提前commit。空图片布局立即返回，规范化图片映射按包构建一次；导出教材镜像只读取选中稳定 ID 的分块关系。完整预检后先创建可验证完整备份，再在单事务中追加全部数据，失败回滚本次新增记录和图片。提交后的临时文件清理或后台同步导出失败不得被报告为导入失败，也不得删除已提交图片。上传工作区退出清理同样为非致命：即使Windows临时目录仍被占用，也不得覆盖已受理任务的202/200回执或遮蔽原始上传/校验异常；接收槽必须正常释放，残留交由后续启动清理。

<!-- S5 id=135 source=AGENTS.md L182 owner=exchange action=检 type=脚本化 -->
### L182 · 脚本化

  - 浏览器仅持久化小型任务ID/操作及文件说明；刷新或断连只查询原任务，单次轮询超时与退避后提供“重新连接”。导出前置ID核验与其JSON读取也必须有界超时并释放执行门。未确认结果时不得自动重传或新建；主动结束未知记录须先明确核实题库，主动重复同包须再次确认追加；人工核实结束标记须跨刷新与storage事件保留，迟到unknown回执不能复活已结束记录。单页面及多窗口执行门不影响编辑器、草稿或组卷。专项 `tests/test_library_transfer.py`、`tests/test_library_transfer_api.py`、`tests/test_library_transfer_tasks.py`、`tests/test_library_transfer_tasks_api.py` 及任务前端专项；隔离实际浏览器使用 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_library_transfer_browser.py`，不得向正式题库导入测试数据。

<!-- S5 id=137 source=AGENTS.md L184 owner=exchange action=检 type=脚本化 -->
### L184 · 脚本化

  - **分享导入的锁与事务**：ZIP 校验后在私有暂存目录为图片分配最终文件名，按题预处理素材路径、引用坐标、知识点依据和查重指纹，将写库所需字段逐行暂存。预处理发生在应用锁、完整备份和数据库写事务之前。安装时仍逐图复核大小和 SHA-256，排他创建，不覆盖旧图。包内引用在取得新题 ID 后解析。已启用自定义排序的题库在同一个写事务内一次计算批次起始序号。题目、关系和指纹按原批次写入、整包提交，失败回滚及提交结果未知的恢复规则照常执行。专项核对导入前无写事务、落库指纹与最终题文及图片重新计算的结果相同，以及后段写入失败的整体回滚。

<!-- S5 id=139 source=AGENTS.md L186 owner=exchange action=检 type=脚本化 -->
### L186 · 脚本化

  - **分享接收层保护**：两条分享导入POST继续保持multipart `File/Form`接口，由 `qsmith.library_transfer_upload` 的专用路由在解析前执行3槽非阻塞接收门，覆盖至响应发送结束；原Token中间件先鉴权。请求总量为512MiB文件加1MiB表单开销，含无Content-Length流；单文件512MiB、一个文件/一个文本字段、文本字段4KiB。仅这些路由的spool定向到 `qsmith.paths.SYSTEM_GENERATED_DIR/library_transfer_uploads/`，不改全局TEMP或其他上传；解析拒绝、断连、取消及磁盘失败必须先关闭全部spool再清理私有目录。明确发生在handler前的存储拒收附 `upload_rejected`，前端将其与未知提交分开，并以小型拒收回执跨刷新保留，不自动重传；浏览器在发请求前拒绝超过512MiB的文件。专项 `tests/test_library_transfer_upload.py`、`tests/test_asset_security.py`、`tests/test_full_backup.py` 及分享任务/浏览器测试。Windows原生CI在中文空格源码副本、Python3.10执行含图导出→自动备份→导入→回执重启→下载与失败回滚；本机语义模拟、macOS的3.10兼容结果、Windows CI实际结果与用户机验收分别报告。

<!-- S5 id=380 source=AGENTS.md L444 owner=exchange action=检 type=脚本化 -->
### L444 · 脚本化

- **Agent 只读取题**：`qsmith.agent_reads.AgentReader` 为 `scripts.search_questions` 与 `GET /api/agent/*` 的共同读取层，独立以 SQLite `mode=ro`、`PRAGMA query_only=ON` 和显式读事务访问现有库；不得调用应用初始化、迁移、目录播种或写回分类。原网页 API 与 CLI 的 `-q/-t/-d/-n/-a/-r` 参数继续兼容，旧 Markdown 默认仍给完整题干，答案按 `-a` 显示，显式 `-n -1` 保留为兼容全量入口；Agent 搜索默认20题、每页最多100题，批量 ID 有界，返回总命中数、分页和 `missing_ids`，不得静默丢弃非法 ID。知识点先以名称、原名、别名发现稳定编码，再按主/辅、any/all与来源、教材路径组合检索；用户自定义难度/题型从只读元数据与实际库发现，不写死旧枚举。`candidate` 用于候选筛选，`teaching` 保留完整题文及教师评析，`evidence` 才展开知识点审核依据；`confirmed` 不代表题文或答案已核验。资产清单区分题干、解析、评析与参考图，沿用受限上传路径校验，报告缺图和尺寸，不返回图像base64；CLI可提供经校验的本地绝对路径，HTTP不暴露本机绝对路径。教材版本查询只读已有镜像，不切换全局设置；稳定ID与动态显示序号分开。使用与字段契约维护于 `docs/AI_DATABASE_GUIDE.md`；专项 `tests/test_agent_reads.py`、`tests/test_search_questions_cli.py`、`tests/test_agent_read_api.py` 必须使用隔离题库，并核对读取前后数据不变。

<!-- S5 id=381 source=AGENTS.md L445 owner=exchange action=检 type=脚本化 -->
### L445 · 脚本化

  - 同页或同批题目的知识点、教材映射和小节、正文引用及来源标签在同一快照内按返回层次批量补载，保留原有排序、引用状态和内容哈希。HTTP 与 JSON CLI 默认返回题目及引用的动态显示序号，`include_seq_num=false` 或 `--no-seq-num` 时省略 `seq_num` 并跳过全库题号映射，仍在同一快照验证引用目标题是否存在。普通 Markdown 与旧 Python 元组不需要显示序号，直接跳过映射。
