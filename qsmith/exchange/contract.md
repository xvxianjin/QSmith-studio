# qsmith.exchange 契约

## 导出

本包公开的 B5 模块是 `background_export`、`content_sources`、`library_transfer`、`library_transfer_tasks`、`library_transfer_upload` 和 `sync_helper`。包 `__init__.py` 不集中重导出这些模块，调用方使用完整模块路径，避免把 SQLAlchemy、FastAPI、图像或数据库依赖带进每次 import。

每个模块的完整导出清单以 `.工作区/项目治理/B5/registry/shims.json` 为准；旧顶层路径的 shim 必须逐符号 re-export 同名对象，并维护 `__all__`。shim 不得复制状态、缓存或实现；shim 暴露的每个导出符号必须与 canonical 模块中的同名对象是同一个对象。

## 声明快照边界

- `qsmith/resources/content_sources.json` 是公开声明快照的唯一源，B5 不移动、不复制、不改写它；`CONTENT_SOURCES_PATH` 仍指向该文件。
- `load_content_sources()` 默认读取公开表并合并可选的 `paths.LOCAL_CONTENT_SOURCES_PATH`；显式传入 `path` 时只读取该文件。合并结果整体重新校验，私有表重复 ID、非法结构或超出 `MAX_CATALOG_BYTES` 必须明确失败，不能静默丢失来源。
- `content_sources_json_bytes`、`content_sources_notice` 和 `content_source_export_files` 从同一份已验证快照生成包级 JSON/TXT 声明。`content_source_export_files` 的一次调用必须让两个文件来自同一快照，不产生两次独立读取。
- `content_sources` 只依赖标准库与 `qsmith.paths`。`qsmith.storage.backup` 和渲染侧的 `qsmith.word_export_helper` 可以向下读取该快照；`content_sources` 不反向导入它们，`exchange` 不导入 `storage.backup` 或 `word_export_helper`，包依赖保持无环。

## 交换与包边界

- `sync_helper` 的 JSON 顶层数组、字段集合、课程归属、引用与知识点证据、图片布局和声明旁置文件保持既有格式；Markdown 只作为 AI 可读导出，不是灾难恢复备份。写 JSON、Markdown 和声明文件继续使用临时文件、fsync 与原子替换。
- 分享包继续使用 `mathbank-library-transfer` 格式和 v1 清单；`manifest.json`、`questions.json`、`assets/` 的成员上限、路径规范化、逐项字节数与 SHA-256、总大小、JSON 大小、题数与课程范围校验不得放宽或改名。`assets/` 只包含包内实际引用的光栅图片，不包含密钥、Token、系统设置或已保存试卷；分享包不是完整恢复包。
- 备份包、完整恢复包和分享包的清单哈希与 JSON 交换字段由既有测试锁定；B5 只改变模块路径，不改变哈希算法、成员顺序语义、旧包可读性或导入失败时的回执语义。
- `library_transfer.import_library_zip` 使用调用方 Session 与事务；提交结果不确定时继续抛出 `LibraryImportCommitUncertain`，不得把未知提交伪装成可安全重试。`prepare_library_import` 的预检、暂存、摘要和一次性消费边界保持原样。
- `library_transfer_tasks` 的 UUID 规范化、重复上传回放、冲突、队列上限、错误分类与回执字段保持原样；import 时不启动后台 worker。
- `library_transfer_upload` 只在专用路由内执行接收门，鉴权仍由应用中间件先行；文件上限 512 MiB、multipart 开销上限 1 MiB、最多 3 个上传槽，解析拒绝、断连、取消和磁盘失败先关闭全部 spool 再清理私有目录。
- `background_export.DatabaseExportQueue` 的最多一个工作线程、一个待处理快照、正常关闭等待待处理导出完成的语义不变；导出函数仍由应用层注入。

## 导入与兼容

- 生产代码、`main.py`、`scripts/` 和 `tests/` 使用 `qsmith.exchange.<module>`；本批没有保留旧路径导入例外。`qsmith.paper_helper` 原有的相对导入已改为 canonical 绝对导入。
- 旧路径 `mathbank.<module>` 在 B10 前保留兼容 shim；shim 只做显式导入和 `__all__` 声明，不执行第二次初始化。`qsmith/resources/content_sources.json` 不属于 shim，路径不变。
- 本包模块不得在 import 时导入 `main`、启动 uvicorn、创建正式数据库、执行迁移、播种资源或读取当前工作目录。
- 移动后旧路径删除前，必须同时搜索 Python 导入、`monkeypatch("mathbank.<module>...")` 字符串、发布树 `COURSE_RUNTIME_FILES` 和隐私/发布守卫；不能只按静态 import 判断。

## 退出条件

B10 验收后，只有同时满足以下条件才可删除旧路径：

1. 全仓生产代码、脚本、测试和发布说明不再导入旧路径；
2. canonical 模块的导出符号已经稳定，且没有调用方依赖 shim 的模块身份；
3. 主 Agent 确认分享/备份/库迁移清单哈希、JSON 交换格式、声明快照、发布树和隐私边界不因删除而变化。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=126 source=AGENTS.md L173 owner=exchange action=迁 type=契约 -->
### L173 · 契约

  - **紧凑筛选与勾选导出**：网页默认不选题，常驻来源与关键词，册次／章节／单值小节和独立考查知识点置于“更多筛选”；两种知识点条件以 AND 组合，独立点默认匹配全部已有主要考查点，支持任意／全部。推荐点必须核对当前教材版本，切换位置不清空已选点；分享选择使用独立状态，不能改动编辑器、题库筛选或组卷。`POST /api/library-transfer/preview` 接受 `filters` 或互斥的 `question_ids`、`page`、`page_size`（最多20），在同一真实读快照返回分页题干、轻量分类／点名称、全库动态序号及明确 `missing_ids`，不加载答案、评析或知识点证据；空结果显示正常空态。`POST /api/library-transfer/select-ids` 使用同一筛选构建器，只返回匹配稳定 ID 与总数，不加载全部题干。关键词按字面匹配题干、解析、评析、来源和标签，来源关键词按字面 OR 匹配；教材筛选不 OR 历史细分关系。

<!-- S5 id=129 source=AGENTS.md L176 owner=exchange action=迁 type=契约 -->
### L176 · 契约

  - 导入按新增处理每一道题，跳过逐题查重。整包重复提醒由导入入口处理，确认继续后再次新增。题目 ID、变式组和图片文件名均独立生成，禁止覆盖接收端已有记录或图片；图片保留已验证的原始字节，正文、答案、评析、TikZ 资产与独立图片布局同步重映射。包内引用映射到本次新 ID，包外引用保持未解决，不能连到接收端同名题。保留各教材镜像，接收端活跃版本在包内没有镜像时建立空定位，不把其他教材分类冒充为当前版本。使用次数从零开始，原创建时间保留。

<!-- S5 id=134 source=AGENTS.md L181 owner=exchange action=迁 type=契约 -->
### L181 · 契约

  - **分享 ZIP 重复提醒**：同步及后台入口复用接收 ZIP 时计算的 SHA-256。schema v16 先备份后新增 `library_import_receipts`，成功记录与本次新增题目同一事务提交，并随完整备份恢复。旧后台任务回执作为本机历史提醒，旧同步导入没有可供追溯的 ZIP 摘要。同 UUID 继续查询原任务；不同 UUID 遇进行中的同包接管原任务，遇成功记录或旧提交结果未知返回 `repeat_import`。网页收到 `staged_task_id` 时可查询 `awaiting_confirmation`。ZIP 留在服务端私有暂存目录 10 分钟，默认最多三份。勾选发送无文件体的 `POST /api/library-transfer/tasks/{task_id}/confirm-import`，同 UUID 重放返回原任务。取消或换文件用同路径 DELETE，关停、重启和到期均清理未确认文件；暂存阶段不建任务回执、不备份或写库。同步兼容入口继续以 `confirm_repeat_sha256` 绑定本次 ZIP，并在导入期间占用同包摘要。写入前复查，失败回滚不留下成功记录。改名仍可识别，重新压缩后按新的 ZIP 处理。

<!-- S5 id=145 source=AGENTS.md L192 owner=exchange action=迁 type=契约 -->
### L192 · 契约

- **恢复安全边界**：实际恢复必须完全关闭服务并显式运行 `python3 -m scripts.restore <备份.zip> --apply --yes`。服务在首次访问数据库前持有跨平台运行锁，恢复 API/CLI 必须持有同一把锁；锁被占用时必须停止，不得用 PID 信号探测替代。恢复前先创建已验证安全备份；若当前数据库已损坏或缺失而无法生成标准快照，则保留原数据库、WAL/SHM、上传和元数据的原始灾难恢复包，再原子替换并在失败时回滚。默认不带 `--apply` 只检查，不能修改现有数据。

<!-- S5 id=146 source=AGENTS.md L193 owner=exchange action=迁 type=契约 -->
### L193 · 契约

- **AI 专属只读题库 (`data_backup/questions_library.md`)**：只输出学段、章节、知识点和题干，过滤答案与点评，清洗 `\item`、`\\` 等排版命令，完全保留 `$` 公式。

<!-- S5 id=147 source=AGENTS.md L194 owner=exchange action=迁 type=契约 -->
### L194 · 契约

- **终端检索工具 (`scripts/search_questions.py`)**：提供 CLI 工具支持模糊匹配与结构化题目拉取（运行 `python3 -m scripts.search_questions -q <关键词>`）。

<!-- S5 id=148 source=AGENTS.md L195 owner=exchange action=迁 type=契约 -->
### L195 · 契约

- **填空题下划线迁移工具 (`scripts/migrate_fillin.py`)**：批量规范化旧下划线格式为 `\fillin` 并刷新备份。

<!-- S5 id=384 source=AGENTS.md L448 owner=exchange action=迁 type=契约 -->
### L448 · 契约

- **模型配置**：

<!-- S5 id=387 source=AGENTS.md L451 owner=exchange action=迁 type=契约 -->
### L451 · 契约

  - OCR 可选 DeepSeek Flash `deepseek-flash`，以及阿里百炼 `qwen3.7-flash` 或硅基流动 `Qwen/Qwen3-VL-8B-Instruct`（中转站推荐 `gpt-5.6-luna`）。

<!-- S5 id=393 source=AGENTS.md L457 owner=exchange action=迁 type=契约 -->
### L457 · 契约

  - 解答 (`PREFER_SOLVE_MODEL`)、拆卷 (`PREFER_PARSE_MODEL`)、分类 (`PREFER_CLASSIFY_MODEL`) 与绘图 (`PREFER_DRAW_MODEL`) 可单独配置。

## 模块维护约束

- **设置中的题库 ZIP 分享**：正式产品模块 `qsmith.library_transfer` 独立于忽略的本机 JSON 交换工具。设置的“题库分享”页提供 `POST /api/library-transfer/export`（JSON `source_keywords` 数组，空数组导出全库，多个字面来源关键词以 OR 匹配）与 `POST /api/library-transfer/import`（multipart `file`）。ZIP v1 采用 `mathbank-library-transfer` 格式标识，包含 `manifest.json`、`questions.json` 及只含所需光栅图片的 `assets/`，逐项记录大小与 SHA-256；题干、答案、评析、隐藏来源注释、全部教材镜像与历史细分、知识点及其依据、TikZ 源与参考图、图片排版及包内题间关联随包保留，不含密钥、Token、系统设置或已保存试卷。分享包不是完整恢复包。

- **密钥与鉴权**：读取 `.env` 密钥，修改类接口必须携带 `X-Local-Token` 头部。

- **私有配置提交边界**：`.env`、`.env.*`（包括 `.env.bak`、`.env.production` 等副本）与 `.system_generated/` 必须由 Git 忽略，仅允许根目录不含真实密钥的 `.env.example` 配置模板入库。控制令牌泄露后须在服务停止时更换本地文件，再启动服务、刷新页面；添加忽略规则不能撤回历史提交中的凭据。
