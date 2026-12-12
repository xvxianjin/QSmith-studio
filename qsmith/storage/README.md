# qsmith.storage

数据库、迁移、备份、资产持久化与外置存储的实现。B2 把这些模块从 `qsmith/` 顶层迁入本包，旧路径继续提供 re-export shim。

## 职责

- `database.py`：SQLAlchemy 模型、会话工厂、SQLite 连接配置和显式 `init_db`。
- `db_migrations.py`：按版本顺序迁移 schema，先备份再改表；版本以 `LATEST_SCHEMA_VERSION` 为准。
- `backup.py`：带清单、SHA-256、成员边界和恢复校验的完整备份；同时提供运行时锁和保留策略。
- `asset_security.py`：上传资产的内容校验、路径包含检查、符号链接拒绝、原子写入与图像规范化。
- `asset_lifecycle.py`：上传资产的注册、隔离、恢复和生命周期元数据；不替业务判断图片是否仍被引用。
- `question_assets.py`：在不改写字面代码的前提下发现和重写题目图片引用。
- `storage_access.py`：启动前和导出前的目录/文件写权限探针，只操作私有临时文件。
- `tiered_storage.py`：外置数据盘的内容寻址缓存、catalog、回填和可逆恢复。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.storage.database` | `Base`, `Question`, `SessionLocal`, `engine`, `get_db`, `init_db` | ORM 与会话 |
| `qsmith.storage.database` | `QuestionAnnotationState`, `QuestionTeachingFacet` | 教学标注修订状态与题级教学信息；写入入口见 [questions 契约](../questions/contract.md#教学标注) |
| `qsmith.storage.db_migrations` | `migrate_database`, `schema_version`, `LATEST_SCHEMA_VERSION` | schema 迁移 |
| `qsmith.storage.backup` | `create_full_backup`, `verify_full_backup`, `restore_full_backup` | 完整备份与恢复 |
| `qsmith.storage.asset_security` | `resolve_upload_asset`, `normalize_raster_image`, `write_private_text_atomic` | 上传安全 |
| `qsmith.storage.asset_lifecycle` | `register_asset_store`, `quarantine_asset`, `restore_asset` | 资产生命周期 |
| `qsmith.storage.question_assets` | `embedded_question_assets`, `rewrite_question_asset_paths` | 题目图片引用 |
| `qsmith.storage.storage_access` | `check_startup_storage`, `check_directory_access` | 写权限预检 |
| `qsmith.storage.tiered_storage` | `get_storage`, `initialize`, `StorageActivityMiddleware` | 外置存储 |

## 依赖

- 标准库、SQLAlchemy、Pillow 等运行依赖。
- 路径一律来自 `qsmith.paths`，不读取当前工作目录。
- `database` 复用 `qsmith.questions.question_types`、`qsmith.questions.question_ordering` 和 `qsmith.image_layout`；`asset_security` 复用 `qsmith.runtime.processing_limits`；`db_migrations` 通过 `qsmith.storage.database` 获取连接。
- 本包不导入 `main`，也不在模块 import 时创建正式数据库文件。`init_db`、迁移、备份和恢复都需要显式调用。
- 依赖方向是 `app → storage → runtime/paths`；存储实现不反向导入 API 路由。

## 验证

在独立源码副本执行，确认 `PROJECT_ROOT`、`DATABASE_FILE` 和元数据路径都落在副本内：

```text
python -m pytest tests/test_database.py tests/test_database_migrations.py \
  tests/test_full_backup.py tests/test_asset_security.py \
  tests/test_asset_lifecycle.py tests/test_tiered_storage.py \
  tests/test_storage_access.py tests/test_question_asset_references.py -q
python -m scripts.governance.check boundaries
```

修改教学标注表、迁移或备份链路后，在同一隔离副本运行：

```text
python -m pytest --noconftest tests/test_annotation_schema.py tests/test_question_annotations.py tests/test_database_migrations.py tests/test_full_backup.py -q
```

重点核对迁移前备份、备份清单哈希、符号链接拒绝、资产路径不发生越界，以及外置存储停用后的 restore-local 可逆性。

## B2 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现。导出符号与 `qsmith.storage.<module>` 是同一批对象；调用方计数来自 B2 迁移前的静态扫描，逐文件清单保存在 `.工作区/项目治理/B2/registry/shims.md`。

| 旧路径 | 新实现 | 导出符号 | 调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/asset_lifecycle.py` | `qsmith/storage/asset_lifecycle.py` | 16 个：`ASSET_LIFECYCLE_LOCK`, `AssetLifecycleError`, `RetainedUploadStaticFiles`, `_SAFE_COMPONENT`, `_STORES`, `_contained`, `_digest`, `_exclusive_move`, `_reject_links_below`, `_store_paths`, `_sync_directory`, `_write_metadata`, `quarantine_asset`, `register_asset_store`, `restore_asset`, `serialize_asset_lifecycle` | 10 个文件（其中测试 7 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/asset_security.py` | `qsmith/storage/asset_security.py` | 30 个：`AssetSecurityError`, `InvalidImageError`, `MAX_IMAGE_PIXELS`, `MAX_NORMALIZED_IMAGE_BYTES`, `MAX_OCR_IMAGE_BYTES`, `MAX_PDF_BYTES`, `MAX_SINGLE_IMAGE_BYTES`, `NormalizedImage`, `SAFE_IMAGE_EXTENSIONS`, `UploadTooLargeError`, `_ImageOutputTooLargeError`, `_SAFE_ASSET_COMPONENT`, `_TIKZ_ASSET_ID`, `_URI_SCHEME`, `_normalize_raster_image`, `_normalize_tikz_assets`, `_reference_parts`, `fsync_writable_file`, `harden_private_path`, `normalize_answer_tikz_assets`, `normalize_content_tikz_assets`, `normalize_optional_upload_asset_reference`, `normalize_raster_image`, `normalize_upload_asset_reference`, `normalize_upload_asset_references`, `read_stream_limited`, `replace_file_atomic`, `resolve_upload_asset`, `validate_raster_image`, `write_private_text_atomic` | 18 个文件（其中测试 5 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/backup.py` | `qsmith/storage/backup.py` | 53 个：`BACKUP_BUSY_RETRY_SECONDS`, `BACKUP_BUSY_TIMEOUT_SECONDS`, `BACKUP_FORMAT_VERSION`, `BACKUP_PAGES_PER_STEP`, `BackupBusyError`, `DEFAULT_RETENTION`, `MAX_BACKUP_MEMBERS`, `MAX_BACKUP_UNCOMPRESSED_BYTES`, `MAX_CONTENT_SOURCE_BYTES`, `MAX_MANIFEST_BYTES`, `MAX_MEMBER_NAME_BYTES`, `MISSING_UPLOAD_BACKUP_FORMAT_VERSION`, `RuntimeLock`, `RuntimeLockError`, `SUPPORTED_BACKUP_FORMAT_VERSIONS`, `_CONTENT_SOURCE_MEMBERS`, `_SAFE_UPLOAD_COMPONENT`, `_SQLITE_BUSY_CODES`, `_UPLOAD_URL_PATTERN`, `_absolute_path`, `_asset_warnings_from_manifest`, `_automatic_backup_lock`, `_backup_count_tables`, `_check_database_can_be_replaced`, `_copy_all_files`, `_copy_referenced_uploads`, `_create_raw_recovery_archive`, `_database_upload_references`, `_fsync_directory`, `_hash_archive_member`, `_lock_runtime_file`, `_manifest_files`, `_prune_backups`, `_read_member_limited`, `_remove_restore_path`, `_restore_full_backup_unlocked`, `_safe_extract`, `_sha256_file`, `_snapshot_database`, `_unlock_runtime_file`, `_upload_archive_name`, `_validate_member_name`, `_validate_restore_target`, `_validated_archive_files`, `_validated_manifest`, `_validated_missing_uploads`, `_write_zip_atomic`, `acquire_runtime_lock`, `backup_asset_warnings`, `create_full_backup`, `create_full_backup_if_due`, `restore_full_backup`, `verify_full_backup` | 14 个文件（其中测试 10 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/database.py` | `qsmith/storage/database.py` | 26 个：`Base`, `DocumentImportReceipt`, `FIGURE_ALIGN_VALUES`, `FIGURE_SIZE_VALUES`, `KnowledgePoint`, `KnowledgePointCurriculum`, `LibraryImportReceipt`, `Paper`, `PaperQuestion`, `Question`, `QuestionCurriculum`, `QuestionFingerprint`, `QuestionKnowledgePoint`, `QuestionReference`, `QuestionSourceLabel`, `QuestionSubKnowledge`, `SQLALCHEMY_DATABASE_URL`, `SessionLocal`, `_append_question_to_display_order`, `_configure_sqlite_connection`, `_utcnow_naive`, `configure_sqlite_wal`, `engine`, `get_db`, `init_db`, `normalize_figure_size` | 67 个文件（其中测试 52 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/db_migrations.py` | `qsmith/storage/db_migrations.py` | 42 个：`COURSE_COLUMNS`, `KNOWLEDGE_POINT_TABLES`, `LATEST_SCHEMA_VERSION`, `LEGACY_REQUIRED_TABLES`, `QUESTION_FINGERPRINT_COLUMNS`, `QUESTION_FINGERPRINT_INDEXES`, `QUESTION_REFERENCE_TABLES`, `QUESTION_SORT_INDEX_NAME`, `REQUIRED_TABLES`, `V6_QUESTION_FINGERPRINT_COLUMNS`, `V6_QUESTION_FINGERPRINT_INDEXES`, `V7_QUESTION_FINGERPRINT_COLUMNS`, `V7_QUESTION_FINGERPRINT_INDEXES`, `_database_path`, `_ensure_course_columns`, `_ensure_document_import_receipts`, `_ensure_figure_layout_columns`, `_ensure_knowledge_point_tables`, `_ensure_library_import_receipts`, `_ensure_question_fingerprint_table`, `_ensure_question_order_schema`, `_ensure_question_reference_tables`, `_ensure_sub_knowledge_columns`, `_ensure_tikz_asset_columns`, `_question_sort_index_name`, `_rebuild_relationship_tables`, `_sha256`, `_upgrade_derived_schema`, `_upgrade_v6_or_v7_fingerprint_schema`, `_validate_course_schema`, `_validate_document_import_receipts`, `_validate_figure_layout_schema`, `_validate_knowledge_point_schema`, `_validate_library_import_receipts`, `_validate_question_fingerprint_schema`, `_validate_question_order_schema`, `_validate_question_reference_schema`, `_validate_sub_knowledge_schema`, `create_pre_migration_backup`, `ensure_question_sort_index`, `migrate_database`, `schema_version` | 14 个文件（其中测试 14 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/question_assets.py` | `qsmith/storage/question_assets.py` | 19 个：`_HTML_IMAGE_ATTRIBUTE`, `_HTML_IMAGE_TAG`, `_IMAGE`, `_LITERAL_START`, `_LOCAL`, `_brace_end`, `_escaped`, `_markdown_masked_image_source`, `_mask_literals`, `embedded_question_assets`, `image_reference_spans`, `image_search_spans`, `markdown_literal_ranges`, `rewrite_image_layout_paths`, `rewrite_question_asset_paths`, `rewrite_structured_asset_paths`, `structured_question_assets`, `unsupported_markdown_image_references`, `without_review_only_assets` | 32 个文件（其中测试 6 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/storage_access.py` | `qsmith/storage/storage_access.py` | 6 个：`StorageAccessError`, `_retry_file_operation`, `check_database_write_access`, `check_directory_access`, `check_file_write_access`, `check_startup_storage` | 10 个文件（其中测试 4 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/tiered_storage.py` | `qsmith/storage/tiered_storage.py` | 21 个：`StorageActivityMiddleware`, `TieredStorage`, `TieredStorageError`, `_CONFIG_CHECKED`, `_STORAGE`, `_STORAGE_ERROR`, `_fingerprint`, `_hash`, `_identity`, `_mkdir_on_volume`, `_regular`, `_safe_path`, `_sync`, `document_workers_busy`, `forget`, `get_storage`, `hydrate`, `initialize`, `mounted_volume`, `readable_path`, `storage_status` | 10 个文件（其中测试 1 个） | B10 验收后由主 Agent 裁定删除 |

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=75 source=AGENTS.md L117 owner=storage action=证 type=历史证据 -->
### L117 · 历史证据

  - **单值小节是教材定位入口（旧关系表保留作证据）**：`question_curriculums.knowledge` 是每教材版本的单值小节，`questions.category_knowledge` 是当前活跃版本镜像；章节始终只写在 `chapter`。编辑、题库筛选、草稿筛选、组卷与 AI 选题保留这一教材定位路径；下述独立考查知识点另作精确筛选，二者以 AND 组合。空 `knowledge` 明确表示整章定位/待细分，保存或导入不得自动复制章节名到小节；历史章节级值、自定义值和独立 `tags` 均原样保留。schema v11 引入的 `question_sub_knowledge`、外键、ORM/序列化、题库交换 JSON 与完整备份恢复完整保留为历史证据；普通编辑端省略 PUT 参数以免清空旧关系。禁止把旧关系表路径当作 `knowledge` 的筛选 OR 条件，或在 UI 重复呈现旧多选关系。

<!-- S5 id=85 source=AGENTS.md L127 owner=storage action=证 type=历史证据 -->
### L127 · 历史证据

  - **目标与实际解法双重依据（2026-10-25实测后续）**：`knowledge_annotation_guidance`按逐小问目标、同领域具体候选对比和少量经稳定码/原名双核对的语义边界构建提示；语义说明不按关键词强删或替换点码，不绑定测试题号、旧标签或答案。新模型输出每项`target_evidence`为本题题干逐字短句或最多12条数组，主要考查须锚定直接目标；旧content依据继续兼容，原解中的核心手段不能无题干目标依据升级为main。辅助项仅可引用`answer_markdown`/`review_markdown`的实际步骤，由`knowledge_solution_context`区分absent/answer_only/reasoning/uncertain；仅答案、选项字母、图片、协议前缀、代码字面、否定方法及假设改题说明不能支撑辅助项。补充短公式的双边非赋值结构变形且紧随实际结论的识别，同题字段仍须先有可见推导；单独因式分解答案、结果列表、方程等于零、代码及假设/替代解法不借标题或符号放行。此本地判据只证明可见步骤存在，不证明点码的数学语义一定正确。容错专项为`tests/test_knowledge_annotation_resilience.py`，图片解析证据通道不在本轮范围。`knowledge_annotation_targets`仅在受保护的数学/代码/choices/表格外识别明确小问，支持受控的混合/嵌套编号与同小问多个显式动作；本地最多扫描48个编号/目标，单点target_evidence仍最多12条，不改变48候选/12个点的采用协议。并列产物的局部引文不能冒充全组覆盖，“求A与B的和”等单个关系产物不强拆；“求导后”等过程条件不作待求任务。重算目标原文范围，scope或条件引用不算目标覆盖；未覆盖明确小问只警告，不猜造知识点、不新增付费复核或回退。`target_evidence`只参与本次候选校验、公式锁恢复和可信规范化映射，不批量迁移历史记录；保存仍沿用原知识点证据与角色协议。`knowledge_point_diagnostics`包含实际解法状态、覆盖诊断及安全的拒绝索引/编码/原因。专项新增`tests/test_knowledge_annotation_guidance.py`、`tests/test_knowledge_solution_context.py`、`tests/test_knowledge_annotation_targets.py`、`tests/test_knowledge_annotation_validation.py`，并回归来源保真、公式锁、前端保存和旧缓存兼容；实测仅调用只读分类端点，结果与题库逐表哈希分别留存，不自动写回。

<!-- S5 id=89 source=AGENTS.md L131 owner=storage action=证 type=历史证据 -->
### L131 · 历史证据

  - **保真与验证**：完整备份恢复保留三表，并继续支持旧schema档案。同步JSON保持顶层数组，知识点项携带目录定义、状态、主辅及证据；旧JSON省略保留，显式空数组清关系。AI只读Markdown将全部已有知识点分主辅展示，保留原有JSON状态与依据以便追溯；不自动将知识点印入PDF/Word题文。专项为 `tests/test_knowledge_points.py`、`tests/test_knowledge_points_api.py`、`tests/test_knowledge_points_frontend.py`、`tests/test_knowledge_points_exports.py`、`tests/test_database_migrations.py`、`tests/test_full_backup.py`；浏览器使用 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_knowledge_points_browser.py` 的无真实数据库/图片/凭据临时副本。本次本机已审阅结果的批量应用须精确绑定题目与图片哈希、人类批准状态、运行锁、完整备份和单事务，不借迁移改写原题或旧分类。

<!-- S5 id=102 source=AGENTS.md L144 owner=storage action=证 type=历史证据 -->
### L144 · 历史证据

- **查重指纹与判定边界**：`question_fingerprints` 是 schema v6 引入、schema v7 将分桶索引扩展为 `(fingerprint_version, bandN, token_count)` 的可重建派生索引，指纹算法必须带 `fingerprint_version`。精确层使用保守规范化后的 SHA-256 普通索引（严禁 `UNIQUE`）；近似层使用 128-bit SimHash 拆成 8 个 16-bit 分桶索引召回有界候选，再对少量候选精排，不得全库逐题比较。schema v8 新增 8 个 `(fingerprint_version, text_bandN, token_count)` 文字片段索引：仅在精确/SimHash 候选精排后仍无需复核结果时启用，以 literal 与数字骨架 token 4-gram OPH 召回“多处小改+增删句子”题目；两阶段昂贵精排候选共享同一上限。规范化必须保留数字、变量、正负号、关系符、量词、定义域、区间开闭、选项及小问顺序；这些关键数学 token 不同时最高只能提示“可能是变式题”。数字骨架只能扩大候选召回，严禁影响 exact/critical 最终裁定。答案、解析、分类、难度、标签和来源不参与主指纹；答案差异只作为人工复核理由。可见配图按解码像素哈希提供证据，TikZ 按保守源码哈希提供证据；缺图、图不同或指纹不可用时必须标记配图待核对。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=32 source=AGENTS.md L63 owner=storage action=检 type=脚本化 -->
### L63 · 脚本化

> **可选外置资料与内盘缓存（2026-11-04）**：`qsmith.tiered_storage` 按 UUID 发现 macOS 数据盘；配置及独立 SQLite catalog 位于 `paths.TIERED_STORAGE_DIR`，主库/锁/状态不外置。显式初始化冻结既有文件基线，新正式图片、持久化原文档与独立 received_documents 原件先原子写本机，后台稳定两分钟后复制至内容寻址 objects，SHA/文件身份复核、本地 catalog 和外盘 receipts 持久化后，缓存闲置一小时且无 HTTP/真实文档 worker 才可清理。大文件复制/哈希不得持全局生命周期、请求计数或 catalog 锁；后台在 lifespan 启停，最终删除复核 busy 与身份。业务路径和所有 O_NOFOLLOW/符号链接守卫不变；正常读通过 catalog 校验回填原路径，AgentReader/AI 的只读路径通过 readable_path 读外置对象且不回填/恢复已保留图。quarantine 冷图可离盘标记 retained，正常 URL 显式读取可恢复，readonly 不恢复；任务删除永久退休。完整备份须回填所引用图，原始灾难备份须回填全部受管图，缺盘不能静默漏图；整上传目录替换后依父目录 inode 拒绝旧映射。配置/索引错误停止自动迁出并提示，已有本地文件仍可读。停用/代码回退前必须持 runtime OS 锁逐项 restore-local 校验；disable 成功后才可移除代码，resume 保留已有基线，禁止直接删索引/重新 baseline。专项 `tests/test_tiered_storage.py` 使用隔离盘提供器覆盖断盘/错盘/重连、损坏、安全、读写/备份/静态原URL、归档及无长全局锁；不得为测试卸载用户数据盘或操作生产题库。

<!-- S5 id=74 source=AGENTS.md L116 owner=storage action=检 type=脚本化 -->
### L116 · 脚本化

  - **切换事务与验证**：元数据切换与同步题目 POST/PUT 共持同一教材写入锁，题目的 `expected_version_code` 在锁内核对；ZIP 导入的上传/预检在锁外，自动备份和同步导入（含提交）在锁内绑定同一活跃版本。已有资产锁与教材锁按“资产→教材”顺序获取，不能跨异步 `await` 持线程锁。切换批量读取分类列、镜像和点码，不全量加载题文或逐题重复查询；新增镜像和主表切换在同一数据库事务，元数据文件失败或提交失败须补偿恢复文件与缓存。提交后同步导出失败单独处理，不删除已提交定位。界面显示恢复、新建、待细分和待定位数量，元数据已提交后即使后续 API 设置失败也要刷新活跃教材；未保存编辑仍按原版本保护。专项为 `tests/test_curriculum_versions.py`、`tests/test_curriculum_coexistence.py`、`tests/test_sub_knowledge.py`、`tests/test_startup_knowledge_preservation.py` 和 `tests/test_question_transactions.py`。

<!-- S5 id=96 source=AGENTS.md L138 owner=storage action=检 type=脚本化 -->
### L138 · 脚本化

  - 题干与解析的可见图片清单必须从当前正文重建，覆盖剪切后撤销、粘贴及跨字段移动；TikZ 参考图只进入资产生命周期清单，不进入可见插图列表。后端以 `qsmith.question_assets` 从正文、解析、教师评析 `review` 及结构化 TikZ 资产独立补全并校验引用，不能只信任客户端 `image_paths`。评析独有图片参与保存、草稿、清理保护和完整备份，但不得补入题干预览、题干查重配图或 AI 题库导出；同图也在题干或解析中出现时保留相应字段的可见资格，无正文锚点的历史题图继续兼容。字面代码和 TikZ 源码中的路径不参与图片登记或改写。专项为 `tests/test_image_lifecycle_api.py`、`tests/test_image_lifecycle_frontend.py`、`tests/test_full_backup.py`、`tests/test_question_duplicate_api.py`。

<!-- S5 id=103 source=AGENTS.md L145 owner=storage action=检 type=脚本化 -->
### L145 · 脚本化

- **查重写入与故障边界**：新建/更新题目时，`Question`、`QuestionCurriculum` 与当前版本指纹必须在同一 SQLite 事务内提交。已完成预检的请求携带 `duplicate_snapshot_hash`，写入前再复查精确指纹以关闭并发窗口；仅用户明确选择“仍作为独立题保存”时接受 `duplicate_override=independent`。查重只是可解释、可忽略的“疑似已收录”提示，严禁自动删除、自动合并或复用 `association_group_id`。查重接口/图像指纹失败时必须明示“查重暂不可用”并放行正常保存，不得伪装成“未发现重复”。旧题指纹只能在服务就绪、已完成必要备份后以小批次、可中断方式后台回填；索引未完成时 UI 必须显示覆盖率，不得声称已完整查重。

<!-- S5 id=104 source=AGENTS.md L146 owner=storage action=检 type=脚本化 -->
### L146 · 脚本化

- **数据库一致性与迁移**：SQLite 连接必须启用外键与 `busy_timeout`；本地可写文件系统优先使用经验证的 WAL，若底层不支持共享内存/WAL，则明确告警并降级为单机 `DELETE + synchronous=FULL`；WAL 与 DELETE 都无法启用时才拒绝启动。当前结构版本写入 `PRAGMA user_version`。任何结构迁移必须先生成独立、通过完整性检查且带 SHA-256 的快照，再在单事务中修复并迁移；未来版本数据库必须在任何建表、加列或建索引前拒绝启动。题目及关系写入应以一次数据库事务为成功边界，文件清理和 JSON 同步属于提交后的补偿操作，不得把已提交写入误报为失败。

<!-- S5 id=143 source=AGENTS.md L190 owner=storage action=检 type=脚本化 -->
### L190 · 脚本化

- **本机难度回填**：仅在用户明确授权的题目范围内评定和应用 `normal` / `easy_error` / `challenge`；具体陷阱但常规方法归易错，实质难度大优先挑战，历史模型答错或来源修复仅作复核线索。教学粗分允许合理小误差；高考试卷原题号和选填/解答题型段末位置作为压轴难度的重要线索，结合实际方法判断，不自动把简单末题全判挑战。冻结完整题行、题干/解析和全部图片哈希，保存逐题判定依据与父任务审阅结果；只有获批且无未解决疑点的精确提案可在服务正常关闭、同一运行锁、复验完整备份和单事务下仅更新 `difficulty`。默认保留原两书来源门禁，本批高考须显式传入精确 scope 清单及其 SHA-256，绑定原获批导入的完整稳定 ID/来源与最新题文快照；格式批次先完成再冻结分类输入。工具只验证 schema v12/v13，不执行迁移；提交异常须按真实持久化状态保留 committed/unknown 回执，不盲目重试。整库非目标字段及关系必须保持一致，提供原值回滚提案，并单独报告提交后的导出结果；不改写题干、答案、知识点和图片。

<!-- S5 id=437 source=AGENTS.md L506 owner=storage action=检 type=脚本化 -->
### L506 · 脚本化

- **排序复合索引**：schema v15 保留原日期排序索引，`init_db` 在原迁移验证后幂等核查 `(created_at,id)` 等价排序索引；已有同向BINARY非部分等价索引复用，缺失先生成并校验数据库快照，再事务补建。新库由ORM声明索引，不改题文或关系；默认及日期范围排序收益不代表任意组合筛选均免排序。专项 `tests/test_question_sort_index.py`，仅用隔离库演练。

<!-- S5 id=444 source=AGENTS.md L514 owner=storage action=检 type=脚本化 -->
### L514 · 脚本化

- **图片生命周期专项验证**：`tests/test_question_asset_references.py`、`tests/test_asset_lifecycle.py`、`tests/test_image_lifecycle_api.py`、`tests/test_image_lifecycle_frontend.py` 及 `tests/test_task_manager.py` 覆盖引用补登记、草稿跨重启、HTTP 恢复、完整性/符号链接、任务续期、共享图重复入库、失败回滚与并发保存/删除。真实页面专项为 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_image_lifecycle_browser.py`，核对草稿刷新恢复、图片实际尺寸、保存期间新输入/Dirty，以及共享图入库后的卡片预览。API/浏览器测试必须在不含真实数据库、上传文件、保留区和凭据的临时源码副本执行；不得为测试对真实图片执行清理。 并发保存/删除用例须使用隔离文件 SQLite 的独立连接及真实外键/WAL设置，统一请求与后台导出 Session 工厂；不得用共享单连接 `StaticPool` 的会话关闭回滚代替生产并发行为，也不得通过睡眠、重试或放宽外键掩盖失败。
