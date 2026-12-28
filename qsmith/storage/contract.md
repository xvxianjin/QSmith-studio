# storage 契约

本文件约定存储模块的数据边界和失败处理方式。日常用法见 [README](README.md)。

## 路径与初始化

- 数据库、备份、上传目录、外置存储配置和元数据路径全部从 `qsmith.paths` 读取；禁止使用 `os.getcwd()` 或模块文件位置推导数据目录。
- import 模块可以创建 SQLAlchemy `engine` 对象，但只有显式 `init_db`、迁移、备份或恢复才能创建或改写正式文件。
- 测试和冒烟必须使用独立源码副本；`PROJECT_ROOT`、`DATABASE_FILE` 和元数据路径都要断言落在副本内。

## 数据库与迁移

- `database.py` 持有 ORM 模型、`SessionLocal`、`engine` 和 `get_db`。业务代码只在请求边界创建会话，不跨线程复用会话。
- `db_migrations.py` 的迁移必须幂等，按版本顺序执行；改表前先创建可恢复的 schema 快照。
- 当前版本以 `db_migrations.LATEST_SCHEMA_VERSION` 为准。迁移失败必须保留原数据库和快照，不得先删除旧表再等待重建。
- schema 版本、表集合和列集合以迁移模块的常量为唯一来源，其他模块不复制版本号。

### 教学标注存储

`KnowledgePoint.course_id` 表示目录身份的课程归属；`code` 仍是全库唯一身份。升级保留原有数学点码，不依据题文猜测课程。

`QuestionAnnotationState` 只保存修订号、摘要和审核身份，不复制题文或知识点数组。`QuestionTeachingFacet` 保存题级教学信息，与 `QuestionKnowledgePoint` 分表；条件、方法、易错点不作为目录身份。

字段与约束以 `database.py` 两个模型为准。迁移、启动校验和完整备份恢复共用 `db_migrations` 的结构校验；写入及审核协议见 [questions 契约](../questions/contract.md#教学标注)。

### 结构画像与派生索引（Schema v20 / v21）

- `questions` 新增可空列 `complexity_tier`（CHECK 限定 `1..4`）、`complexity_source`、`complexity_rubric_json`、`pedagogical_roles_json`；旧 `difficulty` 保持原样不改写，保证历史备份与分享包双向兼容。
- Schema v21 在 `questions` 新增独立可选列 `training_goals_json`（TEXT NOT NULL DEFAULT `'[]'`，保存 `concept`/`basic`/`combined` 多选数组）与 `solution_style`（CHECK 限定 `NULL` 或 `'standard'`/`'variation'`/`'unconventional'`，带普通索引 `ix_questions_solution_style`）。两者均允许留空，不改写旧 `difficulty` 或 `pedagogical_roles_json`。
- `question_derived_profile` 与 `question_derived_topics` 为可随时丢弃重建的派生缓存表；`question_fts` 为按需重建的普通 FTS5 虚表，由 `Base.metadata` 的 `after_create`/`after_drop` 监听及迁移脚本共同维护（按表子集建表时跳过）。
- 完整备份在 `schema_version >= 20` 时计入 `DERIVED_PROFILE_TABLES`（两张派生表），排除 `question_fts` 影表；在 `schema_version >= 21` 时复核 `training_goals_json`、`solution_style` 及索引约束。分享包（`library_transfer`）导出包含 `training_goals` 与 `solution_style`（兼容旧包缺失时默认空值），忽略派生表与 FTS，导入提交前在同一事务内批量重建新题派生索引。

## 备份与恢复

- 完整备份必须包含清单、逐成员 SHA-256、大小边界和版本号；成员名不得越出目标目录。
- `verify_full_backup` 只验证，不改写源库或备份。`restore_full_backup` 在校验通过后替换目标，并保留恢复前的安全备份。
- 缺失上传图不能被静默忽略；备份结果要给出可核对的警告，恢复要区分“包内缺失”和“恢复目标缺失”。
- 运行时锁只保护同一数据目录的并发备份和恢复；锁文件不得写入正式数据库内容。

## 资产安全

- `asset_security` 只接受位于允许根目录内的常规文件；符号链接、目录穿越、未知 scheme 和超限内容必须拒绝。
- 图像规范化在私有临时文件中完成，校验通过后原子替换；失败不能留下半写文件。
- `asset_lifecycle` 的隔离与恢复必须保持原路径映射；恢复前重新核对父目录身份，不能把旧映射写回已替换的目录。
- `question_assets` 只改写题目中的图片引用，不触碰代码块、URL、TeX 字面量和既有公式锁。

## 外置存储

- `tiered_storage` 的 catalog 和配置位于 `paths.TIERED_STORAGE_DIR`，主数据库、锁和状态仍在本机。
- 新文件先原子写本机，再复制到内容寻址 objects；复制和哈希不持有全局生命周期锁。
- 停用或回退前必须逐项执行 restore-local 校验；校验失败时停止自动迁出，已有本地文件仍可读。
- 后台清理只在缓存空闲、没有请求或 worker 持有时执行，并再次核对文件身份。

## 契约

<!-- S5 id=43 source=AGENTS.md L85 owner=storage action=迁 type=契约 -->
### L85 · 契约

  - **多模式与多插图支持**：插图在后端存储 `figure_align` 属性（支持 `right` 题干右侧、`center` 下方居中、`bottom_left` 下方居左、`bottom_right` 下方居右）、`figure_size` 属性（支持 `auto` 自动、`small` 小、`medium` 中、`large` 大）与布尔属性 `figure_align_custom`（是否由用户明确选择位置）；旧题经 schema v9 备份优先迁移后尺寸默认为 `auto`、位置自定义默认为 `false`。schema v10 通过同一备份优先迁移新增 `image_layouts` JSON 对象，默认 `{}`，以规范化图片路径为键存储正文图片的 `align`（`left` / `center` / `right`）与 `size`（`auto` / `small` / `medium` / `large`）；同一路径复用同一设置，不向 Markdown 注入排版标记。新建、更新、详情、摘要、草稿和完整备份均保留该字段，删除正文引用后移除对应设置；旧客户端未传字段时保留仍被引用的设置。

<!-- S5 id=113 source=AGENTS.md L156 owner=storage action=迁 type=契约 -->
### L156 · 契约

- **题干/解答统一多模态 TikZ 工作台**：题干与终审解答编辑器都只常驻“新增绘图”轻入口和已插入绘图卡片；“新增绘图”必须始终打开空白工作台并追加一幅新图，已有或 OCR 自动生成的绘图只能通过对应卡片的铅笔入口携带资产 ID 修改，修改时只更新该图，禁止让新增入口隐式覆盖旧图。新增/修改共用同一按需弹出工作台，支持纯文字生成、参考图重绘、图文组合约束和基于已有源码修改。`POST /api/ai/draw_tikz` 使用 multipart 接收 `instruction` / `context` / `existing_tikz` / 可选上传 `reference_image` 或已安全登记的 `reference_image_path`；新上传参考图必须经统一图片安全转码，AI 生成失败时清理服务端临时副本但保留浏览器已选文件供重试，成功时返回唯一 `reference_image_path` 并绑定到当前绘图。每幅绘图最多保留一张参考图；替换或移除参考图后，旧文件只能在题目保存事务成功后经“无其他题目引用”复核再删除；取消未保存的新参考图由孤儿清理回收。生成源码须先经 `/api/render_tikz` 编译预览后才能新增或更新。题干与解答多幅绘图的 `id` / 渲染图路径 / TikZ 源码 / 绘图要求 / 可选参考图分别保存在 `questions.content_tikz_assets` 与 `questions.answer_tikz_assets` JSON 数组；旧 `tikz_code` / `tikz_reference_image_path` 仅作为首幅题干绘图兼容字段。题干 OCR 自动绘图必须作为一条题干资产登记，并把原题图绑定为该资产的参考图；编辑时弹窗必须自动预载对应原题参考图。渲染图与持久参考图都必须纳入数据库 `image_paths` 的生命周期管理，但题干与解答的参考图均不得进入前端 `uploadedImages`、正文 Markdown、题干普通插图列表或 Word/PDF/AI 题库导出；`Question.to_dict()` / `to_summary_dict()` 的 `image_paths` 必须过滤这些 AI 专用参考路径。这些可编辑源与参考路径仅在题目详情中返回，列表摘要不得返回。

<!-- S5 id=138 source=AGENTS.md L185 owner=storage action=迁 type=契约 -->
### L185 · 契约

  - **Windows 分享存储与任务恢复**：已生成的备份/分享ZIP、派生同步文件和恢复声明通过 `qsmith.storage.asset_security.fsync_writable_file` 使用可写句柄刷新；`replace_file_atomic` 只对 Windows 32/33 短暂占用最多5次尝试，累计退避0.75秒，其他错误原样抛出。SQLite在线备份分256页推进，仅连续BUSY/LOCKED等待超过10秒才抛 `BackupBusyError`，成功推进重置等待、不限制大库总复制时间；Python3.10缺少命名错误常量或异常错误码时须有稳定兼容分支。回执恢复落盘失败保守unknown且不阻断全站启动，同UUID不可重放；线程启动失败必须复位worker，后续提交与关闭仍可正常执行。安全日志只记录异常类、栈定位及数值errno/winerror/SQLite码，不输出原始SQL、题文和路径；错误提示区分空间、只读、权限、文件占用、内存与备份忙锁，提交窗口未知优先。

<!-- S5 id=140 source=AGENTS.md L187 owner=storage action=迁 type=契约 -->
### L187 · 契约

- **JSON 同步导出 (`data_backup/questions_backup.json`)**：后台异步导出题目字段，便于检索与兼容旧流程；它不含数据库约束和完整上传目录，**不是灾难恢复用完整备份**。

<!-- S5 id=156 source=AGENTS.md L205 owner=storage action=迁 type=契约 -->
### L205 · 契约

- 新建、更新题目时，来源索引及引用在原题事务内同步；仅提取有明确同书范围的编号，保护代码、公式、图片、URL、TeX 字面和 TikZ。并列省略编号必须有明确承接；同类、同层且最多 51 个成员的完整连续原号范围逐一保存目标外键，网页同一原文范围后显示各成员当前题号，成员删除只使该成员失效。跨层、逆序、过长或不确定范围保留未解析原因，不猜测题意。迁移备份优先且只建空表，不在启动时自动回填历史题。

<!-- S5 id=158 source=AGENTS.md L207 owner=storage action=迁 type=契约 -->
### L207 · 契约

- LaTeX/PDF/Word 只在导出副本中显示导出时的题库序号，与试卷重排题号明确区分；原文、图片和数据库题文字节不因此改写。JSON 保持顶层数组并携带来源原号与引用定义，导入按书名和原号重定位，不能相信其他数据库的物理 ID；省略新字段保持旧关系，显式空数组才清除。完整备份保留两张表并兼容旧 schema。

<!-- S5 id=174 source=AGENTS.md L226 owner=storage action=迁 type=契约 -->
### L226 · 契约

- **图片可恢复保留**：`qsmith.storage.asset_lifecycle` 统一图片保存、晋升、更新/删除后清理与启动清理的互斥边界。清理必须同时核查 `image_paths`、题干、解析、题干/答案 TikZ 渲染图及参考图；记录损坏时停止清理。暂未引用的普通图与任务临时图移入 `qsmith.paths.RETAINED_UPLOADS_DIR`（`.system_generated/retained_uploads/`），记录原相对地址、原因、大小与 SHA-256，禁止自动永久删除。原 URL 的 GET/HEAD 和合法保存引用可校验后自动恢复，确保浏览器草稿、旧导入页及重启前未保存的图片仍可使用；保留区不公开为静态目录，不支持安全搬移时保留原图。此策略不承诺释放磁盘，也不能替代完整备份；跨电脑搬迁草稿图片时须保留上传目录、保留区及浏览器草稿数据。

<!-- S5 id=175 source=AGENTS.md L227 owner=storage action=迁 type=契约 -->
### L227 · 契约

- **就绪后维护**：数据库迁移、必要目录/token 与 metadata cache 仍在就绪前完成；全库教材自愈、孤儿图片清理、引用校准、每日完整备份和 XeLaTeX/Pandoc/PyMuPDF 可选探测必须在 `FastAPI lifespan` 启动、模块完整导入后转入低优先级后台线程；维护前先保留已验证备份，再做数据自愈/清理。

## 模块维护约束

- **可验证完整备份 (`data_backup/snapshots/mathbank-backup-*.zip`)**：通过 SQLite 在线快照保存数据库、数据库引用的 `static/uploads/` 文件及自定义元数据，并在 `manifest.json` 记录逐文件 SHA-256、大小、表计数与结构版本；明确排除 `.env`、本地 Token 和 API 密钥。创建并复验使用 `python3 -m scripts.backup`，仅验证使用 `python3 -m scripts.restore <备份.zip>`。
