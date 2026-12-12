# qsmith.questions

题目域的读取、查重、引用、搜索、公式锁与来源复核实现。B4 把原来位于 `qsmith/` 顶层的 12 个题目模块迁到这里；旧路径继续提供显式 re-export shim。包内已有的 `fillin`、`fillin_placeholders`、`formula_notices`、`fraction_style`、`question_ordering`、`question_types` 和 `source_comments` 是前序批次迁入的题目辅助模块，不属于 B4 的 12 个移动项。

## 职责

- `question_duplicates.py`：题干预处理、指纹、SimHash、批内匹配和候选排序的纯逻辑，不访问数据库。
- `question_annotations.py`：教学标注的源摘要、目录摘要、提案摘要与独立审核校验；仅依赖标准库。
- `question_annotation_service.py`：准备修订状态、保存导入建议和应用已审核提案；使用调用方事务，不自行提交。协议见 [contract.md](contract.md#教学标注)。
- `question_annotation_batch.py`：离线批处理编排、raw 输出组装和 review 摘要绑定；使用调用方事务，不自行提交。
- `question_duplicate_service.py`：题库指纹的加载、写入、召回和索引维护；所有数据库操作使用调用方传入的 Session。
- `question_queries.py`：题库分页读取快照和稳定切页；读取边界由调用方事务和教材版本锁约束。
- `question_reads.py`：题目摘要加载选项，以及关联编辑器使用的候选查询。
- `question_references.py`：题目引用、来源标签、引用目标和交换数据的提取与同步。
- `question_search.py`：SQLite 搜索副本、图片目标遮蔽和题目列表搜索规则。
- `question_topics.py`：高中物理专题目录、教师口语解析、自动专题匹配和题库/组卷共享筛选。
- `content_locks.py`：可见公式锁、公式恢复、来源比较和数值/文本投影；不写数据库。
- `agent_reads.py`：Agent 只读题库服务，使用 `mode=ro`、`PRAGMA query_only=ON` 和显式只读事务；HTTP 适配仍在题目域之外。
- `source_review_focus.py`、`source_review_images.py`、`source_review_results.py`、`source_review_repair.py`：来源核验的聚焦片段、候选图、响应解析和有界修复。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.questions.question_duplicates` | `QuestionDuplicateInput`, `build_question_fingerprint`, `compare_questions`, `rank_duplicate_candidates` | 纯查重计算 |
| `qsmith.questions.question_duplicate_service` | `prepare_fingerprint_values`, `find_indexed_candidates`, `upsert_prepared_fingerprints`, `batch_local_matches` | 指纹存取与候选召回 |
| `qsmith.questions.question_queries` | `QuestionReadSnapshot`, `page_questions` | 题库分页读取 |
| `qsmith.questions.question_reads` | `question_summary_load_options`, `find_association_candidates` | 摘要加载与关联候选 |
| `qsmith.questions.question_references` | `sync_question_references`, `extract_references`, `reference_payloads` | 引用与来源标签同步 |
| `qsmith.questions.question_search` | `apply_question_search`, `apply_question_topic_filter`, `normalize_question_topics`, `decode_question_search_rule`, `register_search_functions` | 题目搜索与专题筛选 |
| `qsmith.questions.question_topics` | `resolve_topic_query`, `apply_question_topic_filter`, `topic_matches_for_questions`, `topic_catalog_payload` | 高中物理专题解析、自动匹配与共享筛选 |
| `qsmith.questions.content_locks` | `lock_visible_math`, `restore_visible_math`, `reconcile_visible_math` | 公式锁与来源比较 |
| `qsmith.questions.agent_reads` | `AgentReader`, `AgentReadError` | Agent 只读取题 |
| `qsmith.questions.source_review_focus` | `build_review_focus` | 来源复核聚焦 |
| `qsmith.questions.source_review_images` | `prepare_candidate_images` | 来源核验候选图 |
| `qsmith.questions.source_review_results` | `parse_review_response` | 来源核验回包解析 |
| `qsmith.questions.source_review_repair` | `repair_verified_differences`, `RepairStopped` | 有界差异修复 |

`questions/__init__.py` 不集中重导出这些模块，调用方使用完整模块路径，避免把可选依赖带进每次 import。

## 依赖

- 读取层依赖 `qsmith.database`/`qsmith.storage.database` 的 ORM 与调用方 Session；本包不在 import 时创建数据库、迁移、播种目录或启动服务。
- `question_duplicates`、`content_locks` 和 `question_search` 的纯计算入口不依赖 `main`；`question_search` 只在函数内部按需导入 `Question`，并由 `storage.database` 注册 SQLite UDF。
- `content_locks` 仅在知识点证据恢复分支内延迟导入 `qsmith.ai_knowledge_points`，不把该应用层模块带进包 import。
- `agent_reads` 只打开现有 SQLite 文件，不通过应用初始化；`qsmith.agent_api` 是后续批次的应用层 HTTP 适配器，不是本包的只读实现。
- 来源核验模块可依赖 `qsmith.prompts`、`qsmith.ai_providers`、`qsmith.document_requests` 和 `qsmith.task_manager`；不在 import 时发起 AI 请求。
- 依赖方向保持 `app/脚本 → questions → storage/curriculum/rendering/paths`；本包不反向导入 `main`。

## 验证

本批测试仍按仓库现状平铺在 `tests/`，没有新建 `tests/questions/`；`文件归属.json` 的 `tests/questions` 只是登记归属。迁移后在独立源码副本运行：

```text
python -m pytest tests/test_agent_reads.py tests/test_agent_read_api.py \
  tests/test_search_questions_cli.py tests/test_content_locks.py \
  tests/test_content_lock_reference_shells.py tests/test_question_duplicates.py \
  tests/test_question_duplicate_api.py tests/test_question_fingerprint_batches.py \
  tests/test_question_queries.py tests/test_question_query_compatibility.py \
  tests/test_question_references.py tests/test_question_references_api.py \
  tests/test_question_reference_batches.py tests/test_question_search.py \
  tests/test_question_topics.py \
  tests/test_source_review_focus.py tests/test_source_review_images.py \
  tests/test_source_review_repair.py tests/test_source_review_repair_flow.py \
  tests/test_source_review_results.py -q
python -m scripts.governance.check boundaries
```

修改教学标注后，在隔离源码副本运行：

```text
python -m pytest --noconftest tests/test_question_annotations.py tests/test_annotation_schema.py \
  tests/test_annotation_batches_cli.py tests/test_database_migrations.py -q
python -m pytest --noconftest tests/test_annotation_schema.py::test_v19_full_backup_restore_keeps_both_annotation_tables -q
```

重点核对题目 CRUD、查重、关联、统计、引用同步、课程过滤和旧 shim 的模块身份。完整基线对照、隔离冒烟、flaky 分类和证据哈希记录在 `.工作区/项目治理/B4/`。

## B4 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现。12 个 shim 均带 `__all__`，导出符号与 `qsmith.questions.*` 是同一批对象；B4 后生产代码、脚本和测试已改为 canonical 导入，只有两个字节锁定的上游 PDF 模块保留 6 处旧路径导入（登记在 B4 registry），其余旧路径只供外部兼容，逐文件清单保存在 `.工作区/项目治理/B4/registry/shims.md`。

| 旧路径 | 新实现 | 导出符号 | 迁移前调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/agent_reads.py` | `qsmith/questions/agent_reads.py` | 28 | 3 个文件（测试 1 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/content_locks.py` | `qsmith/questions/content_locks.py` | 80 | 53 个文件（测试 32 个） | 同上 |
| `qsmith/question_duplicate_service.py` | `qsmith/questions/question_duplicate_service.py` | 58 | 7 个文件（测试 5 个） | 同上 |
| `qsmith/question_duplicates.py` | `qsmith/questions/question_duplicates.py` | 91 | 8 个文件（测试 6 个） | 同上 |
| `qsmith/question_queries.py` | `qsmith/questions/question_queries.py` | 15 | 2 个文件（测试 1 个） | 同上 |
| `qsmith/question_reads.py` | `qsmith/questions/question_reads.py` | 10 | 2 个文件（测试 1 个） | 同上 |
| `qsmith/question_references.py` | `qsmith/questions/question_references.py` | 52 | 13 个文件（测试 9 个） | 同上 |
| `qsmith/question_search.py` | `qsmith/questions/question_search.py` | 20 | 4 个文件（测试 2 个） | 同上 |
| `qsmith/source_review_focus.py` | `qsmith/questions/source_review_focus.py` | 18 | 1 个文件（测试 0 个） | 同上 |
| `qsmith/source_review_images.py` | `qsmith/questions/source_review_images.py` | 44 | 3 个文件（测试 1 个） | 同上 |
| `qsmith/source_review_repair.py` | `qsmith/questions/source_review_repair.py` | 21 | 2 个文件（测试 0 个） | 同上 |
| `qsmith/source_review_results.py` | `qsmith/questions/source_review_results.py` | 3 | 10 个文件（测试 3 个） | 同上 |

退出条件统一为：B10 最终验收后由主 Agent 裁定删除；删除前全仓搜索旧导入，并按批次单独执行，不把 shim 删除混入普通功能改动。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=59 source=AGENTS.md L101 owner=questions action=证 type=历史证据 -->
### L101 · 历史证据

  - **填空题 \fillin 宏规范**：下划线统一生成与清洗规范化为 `\fillin` 宏。 后端共用 `normalize_fillin_macro` 将明确的裸连续下划线、连续转义下划线（如 `\_\_\_\_`）以及赋值/填写语境中的短转义空线规范化；只清洗内容为空白的 `\underline{...}`，保留显式 `\fillin` 的参数与闭合结构、非空数学下划线、变量下标、代码、URL、图片路径及 TeX 字面内容。新建、更新与入库查重使用同一函数，不自动迁移历史题。OCR、拆卷/源码导入及解答提示共用 `FILLIN_STYLE_RULE`，要求新生成的填空宏使用正文态（如 `$x=$\fillin`），普通公式和锁定公式仍保留各自完整定界符。`qsmith.fillin.normalize_fillin_math_wrappers` 仅去除完整 `$...$`、`$$...$$`、`\(...\)`、`\[...\]` 内只含一个或连续多个完整填空宏的外壳，保留空白、星号及至多两个完整可选参数；花括号数学组、额外参数、混合公式（如 `$x=\fillin$`）、错配或残缺结构不猜测改写。去壳可能与后继字母拼成新控制词，或吞入后继 `[` / `*`、越过 `%` 注释时保留原文；代码、URL、图片、TikZ、HTML 属性及公式锁保持原样。普通入库/OCR 后处理和 PDF/LaTeX 导出副本共用此清洗，可靠原文路径继续保真，不批量重写历史数据；当前捆绑 exam-zh 实测支持混合数学式内的宏，不据此重定义原宏。专项为 `tests/test_fillin_math_wrappers.py`、`tests/test_fillin_prompts.py`、`tests/test_fillin_normalizer_api.py`；原生 PDF 验证使用 `MATHBANK_TEST_FILLIN_NATIVE=1 python3 -m pytest --noconftest tests/test_fillin_math_wrappers.py`。前端负责数学环境感知与句末标点位置自愈；预览先保护完整的 `$...$`、`$$...$$`、`\(...\)`、`\[...\]` 边界，正文填空使用独立数学定界符，不能吞掉相邻公式的结束符或把后续比较符号、正文及表格并入公式。代码、URL和转义宏保持原样，原文与导出不因预览改写。

<!-- S5 id=60 source=AGENTS.md L102 owner=questions action=证 type=历史证据 -->
### L102 · 历史证据

  - **Word 分段三角填空占位**：正文顶层的完整 `\fillin\underline{▲}\fillin`（允许空白和两侧连续裸宏）由 `qsmith.fillin_placeholders` 合并为单个 `\fillin`，保留最后宏已有的后继分隔；单独的 `▲` / `\underline{▲}`、其他三角形、带参数或星号的宏、数学环境、花括号分组、代码、URL、HTML、图片、TikZ、公式锁及残缺结构不参与。`fillin_placeholder_edits` 返回原文有序非重叠编辑，供用户授权的本机盘点/迁移精确绑定原值和证据；无命中时不写正式库。普通入库/OCR、可靠 Word 来源后处理及 PDF/Word 导出副本共用清洗；原始提取、冻结来源和核验记录保留，来源比较仅在副本中将这一完整占位簇视为排版差异，不清除既有图片或内容待核对诊断。专项为 `tests/test_fillin_placeholders.py`、`tests/test_fillin_placeholder_integration.py`、`tests/test_fillin_normalizer_api.py`、`tests/test_word_collection_source_rules.py` 及原生填空 PDF 验证。

<!-- S5 id=91 source=AGENTS.md L133 owner=questions action=证 type=历史证据 -->
### L133 · 历史证据

  - 题库卡片与 Toast 交互统一展示连续 `seq_num`（1 ~ N）。schema v15 备份优先新增可空正整数 `questions.display_order`，由 `qsmith.question_ordering` 共用 `COALESCE(display_order,id),id` 计算序号；未指定排序时兼容旧 ID 顺序。题目稳定 `id`、试卷及交叉引用身份不因整理顺序改变。明确整理过顺序的库，列表正/倒序采用同一独立排序；未整理的库沿用创建时间与 ID 的原列表排序。按序号查找、关联候选、分享预览、动态原书引用和同步 JSON/Markdown 使用一致序号；已整理库的新题未指定排序值时由正常写入流程按最大有效排序值追加，旧库继续兼容 ID 顺序，删除后动态重新连续编号。完整备份保留排序字段，题库分享包不把来源库的全局排序值强加给接收库。专项 `tests/test_question_ordering.py`、迁移、分享、关联和原书引用回归只在隔离库验证。

<!-- S5 id=98 source=AGENTS.md L140 owner=questions action=证 type=历史证据 -->
### L140 · 历史证据

- **导入后的编辑状态保护**：导入入库或后台元数据刷新只能更新题型/难度选项，不得自动改写当前编辑值。已存题目与草稿的历史值或空值不在最新选项中时，在当前编辑器临时保留；切换题目时移除不再使用的临时选项。不得通过重置整份编辑基线清除误报，真实题干、解析及分类修改必须继续保持 Dirty。

<!-- S5 id=100 source=AGENTS.md L142 owner=questions action=证 type=历史证据 -->
### L142 · 历史证据

- **搜索读取性能与无新增迁移兼容**：`qsmith.question_queries` 在单次列表请求中建立真实 SQLite 读快照，并在教材设置锁内固定其生效版本；锁只覆盖快照建立，不覆盖完整搜索。排序状态仅在本请求内有效：全空 `display_order` 保留日期列表与 ID 序号，全非空时复用既有 `display_order` 索引，混合空值仍按 `COALESCE(display_order,id),id`；不得将有洞或重复的排序值当连续题号。分页先取 ID 后按原紧凑加载选项补载当前页，关键词页在 SQLite 3.35 及以上复用 MATERIALIZED ID CTE 同时计算总数和校正页码；能力不足使用原计数与 ID 分页路径，零命中跳过第二次读取，超大整数先收敛再绑定。题号与引用仅可在绑定 Session、真实事务、Connection、写入计数及 schema 的有效读取上下文中复用，普通外部编号字典仍不受信。此优化不新增主库表、列、索引、触发器、schema 版本或跨请求缓存，旧库仍走既有备份优先迁移；无分页完整证据、搜索转义、图片目标排除、数字与 `#序号` 规则保持。主搜索统一300ms防抖并保护中文组合输入，新输入立即作废旧请求；清空、回车、筛选、翻页及草稿切换取消待执行计时器并即时更新。专项为 `tests/test_question_queries.py`、`tests/test_question_query_compatibility.py`、`tests/test_sidebar_search_frontend.py`，完整页面使用 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_sidebar_search_browser.py`；并回归搜索、引用、紧凑读取与旧包覆盖升级，不得以热缓存或合成页面结果代替 Windows 原生升级验收。

<!-- S5 id=159 source=AGENTS.md L208 owner=questions action=证 type=历史证据 -->
### L208 · 历史证据

- 本机历史回填先生成绑定全部目标题行、图片、来源账本及精确提案哈希的清单；应用须持有运行锁、完成完整备份及一致性复验，在单事务内只写两张新表，保留旧业务全表摘要、前后引用和可复验回滚记录。专项包括 `tests/test_question_references.py`、`tests/test_question_references_api.py`、引用迁移/回填/导出测试，以及 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_question_references_browser.py` 的隔离真实浏览器验收。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=40 source=AGENTS.md L82 owner=questions action=检 type=脚本化 -->
### L82 · 脚本化

  - 历史题干仍兼容精确首块 `<!-- MathBank source attribution:\n来源文字\n-->\n\n`，网页、PDF/LaTeX 与 Word 在副本入口忽略它。`qsmith.source_comments` 的严格识别器只处理这一完整首块，普通注释、正文、代码、残缺块和非规定分隔均保留。公共注释的移除只在用户授权的精确批次中迁移：冻结当前原值和资产、生成清单与回滚值、隔离演练、完整备份、持运行锁单事务写入，并核对题文余部及全部关系不变；正常查重语义应一致，只更新实际变化的持久字段，不机械刷新未变化的指纹或时间戳。旧 JSON/备份仍可保留原始注释，不在普通读取或启动时自动清理历史题目。专项为 `tests/test_content_sources.py`、`tests/test_source_comments.py` 与备份、分享包、同步和试卷导出测试。

<!-- S5 id=46 source=AGENTS.md L88 owner=questions action=检 type=脚本化 -->
### L88 · 脚本化

  - **题库编辑器尺寸入口**：普通插图的文件徽标、文件名及两个编辑预览中的图片均可点击打开轻量菜单：正文图片只调整当前位置对齐与该图尺寸，题末图片组继续使用整组位置与尺寸。默认尺寸为 `auto`，不新增常驻面板；预览图按住 Cmd/Ctrl 点击仍可查看原图。文字改变后同步刷新图片菜单资格和文件徽标；菜单打开后题干发生变化时拒绝旧菜单操作。`FigureLayoutState.imageLayouts` 为编辑器独立图片布局的唯一状态，纳入草稿、Dirty 比较及保存期间快照。未保存题目的选择只随正常保存写库。

<!-- S5 id=51 source=AGENTS.md L93 owner=questions action=检 type=脚本化 -->
### L93 · 脚本化

  - **选项实测调度**：`adaptChoicesGridLayout` 同步入口按根节点批量进行候选列数的写后读测量，保证真实 A4 分页和滚动恢复仍能立即读取最终布局；图片加载与共享单例 ResizeObserver 的尺寸变化通过 Set 合帧、宽度去重，并清理脱离节点。自动布局以实测可用宽度选择 4/2/1 列，源码长度不构成硬上限；显式 `choices[columns=1/2/4]` 仍限制列数，图片可读宽度及完整字号、公式横滚规则保留。专项为 `tests/test_choices_grid_batch.py` 和同名浏览器专项。

<!-- S5 id=71 source=AGENTS.md L113 owner=questions action=检 type=脚本化 -->
### L113 · 脚本化

  - 快捷切换人教 A 版（`A`）、人教 B 版（`B`）、苏教版（`S`）、沪教版（`H`）、北师大版（`N`）、湘教版（`X`）六套大纲预设（`qsmith/resources/curriculums/`）。预设及新保存的自定义元数据显式保留 `curriculum_version`；缺字段的旧元数据继续兼容原识别，非法显式版本须拒绝，不能静默退回人教 A。只载入预设编辑框不写库，保存配置后才切换。

<!-- S5 id=81 source=AGENTS.md L123 owner=questions action=检 type=脚本化 -->
### L123 · 脚本化

  - **新增来源点的人教A参考关联**：上述92个学科网新增身份中，85个已逐点审阅并追加110条A版真实叶路径，覆盖原48个可保存小节；其余7个无明确归属保持未关联。知识点身份、名称、原名、别名、沪教与其他教材路径不改，A.json原73小节不扩写。一般主题可按有直接依据的典型用途推荐，审阅理由须写清局部范围及拓展性质，不能冒称A正文系统覆盖来源点全部内容。原智学网空考点返回仍按原来源保留；另外来源经审核新增关联不冒充原平台采集，不能以原来源空值一律否定独立人工关联。专项测试按source区分此边界，并验证统计案例、线性回归新关联及来源身份保真。

<!-- S5 id=92 source=AGENTS.md L134 owner=questions action=检 type=脚本化 -->
### L134 · 脚本化

  - **题库与组卷文字搜索**：`GET /api/questions` 共用 `qsmith.question_search`，仅在搜索副本中遮蔽题干、解析和评析里完整 Markdown／HTML／TeX 图片引用的目标地址；保留可见替代文字、正文、公式和字面代码，来源与标签继续参与搜索。不改数据库或图片引用；SQLite 查询内转换搜索副本，不把全库 ORM 题目加载到 Python。`#正整数` 严格按全库动态显示题号定位，不存在时返回空结果；纯数字仍兼容题号与文字的 OR 匹配，`%`／`_` 按字面搜索，原有筛选与分页继续生效。关联候选、分享包和 Agent CLI 的独立检索不因本入口调整自动改变。专项 `tests/test_question_search.py`，接口验证仅在隔离源码副本执行。

<!-- S5 id=101 source=AGENTS.md L143 owner=questions action=检 type=脚本化 -->
### L143 · 脚本化

- **入库前题目查重**：试卷 OCR/PDF/Word/TeX 识别、拆分和草稿编辑阶段不得自动查重；仅在用户点击单题【导入此题】、批量【导入选中题目】或普通编辑器保存时调用 `POST /api/questions/check-duplicates`。批量导入必须在任何一道题写库前完成整批预检，同时查批内与库内重复，确认后以最多 3 个并发任务逐题入库并保留部分成功语义。查重结果必须绑定 `parsedQuestionsGeneration`、客户题目标识及内容快照；题干、解析、题型或配图改变后旧结果立即失效。

<!-- S5 id=119 source=AGENTS.md L162 owner=questions action=检 type=脚本化 -->
### L162 · 脚本化

- **可计算的立体 TikZ 构造**：题文或绘图要求明确识别到长方体、正方体、棱柱、棱锥或四面体时，新绘图提示提供 `mathbank_geometry:2`。`qsmith.tikz_spatial` 支持单个凸立体及附加线段，使用原文立体名称核对类型、底面点数和矩形、正多边形、直棱等固有条件。先验证实际三维坐标、底面边界顺序、共面与非退化、棱柱上下底平移和引用题文的线线、线面、面面条件，再选平行投影视角。结构化方案可用 length_ratio 直接核对线段长度比，用 dihedral 核对指定棱两侧半平面的真实夹角，保留锐角与钝角差异。程序按面生成所有棱，对每条线段计算被前景面遮挡的区间，自动分段输出虚实线并给点名避让，所有图元使用同一坐标。参考图可给最多 24 条本体棱线虚实、少量左右点序和最多 6 条实际绘制线段的纸面水平或竖直提示 `reference_alignment`，辅助虚线也可指定方向。优先匹配棱线虚实和左右点序，再选择能保留参考方向且使非关联点与线段分开的视向。候选视角可由已画线段的空间方向计算，也可翻转纸面左右方向。可选 `reference_points` 接收最多 12 个原图线端或交会处的同尺度纸面坐标（图片长边为 1000），用于拟合全图共用的平行投影。至少四个采样点且空间构造非共面。拟合须保住已指明的水平、竖直、左右顺序、棱线虚实及角标可辨认性；病态、形变过大、点线近重合或匹配改善不足时沿用常规视角。原图点位只参与投影，不能当成空间条件。视角变化统一作用于全部点、线、角标与遮挡计算，空间坐标与原断言不变。提示不能同时满足时保留几何构造并在源码提示核对；视觉一致性仍须看实际渲染图。无明确题文的纯参考图、超出形体范围、复杂注记、曲面或已有源码局部修改保留常规 TikZ 输出。专项 `tests/test_tikz_spatial.py` 覆盖歪斜正方体、异面直线、遗漏线段、错误顶点顺序、部分遮挡与正常工作台接口，真实验收检查编译后锚点、虚实线与点名。

<!-- S5 id=151 source=AGENTS.md L199 owner=questions action=检 type=脚本化 -->
### L199 · 脚本化

- **本机同型题批量关联**：仅由未发布的内部工具处理父任务审阅的完整小组，通常每组 2–4 题；相似度、题号、同章或连通分量不能自动授予关联。只处理原组为空且成员不重叠的题，不拆并已有组。提案绑定题 ID、组 UUID、原组成员、完整原始题行与全部图片 SHA-256；只读预检后显式确认应用，持运行锁、完整备份和单事务，仅改关联字段。审计须保留原值及完整成员，选择性回滚也需精确哈希、当前成员复核与显式确认；提交后的导出失败作为补偿警告单独报告。

<!-- S5 id=152 source=AGENTS.md L200 owner=questions action=检 type=脚本化 -->
### L200 · 脚本化

- 关联回填与实时建立/解除关联成功后，仅同步关联字段的已保存基线，不得重置整份编辑快照或清除题干、解析等真实修改。关联列表与下拉框异步请求须校验编辑会话及请求序号，切题后拒绝旧响应；请求期间用户另选的关联目标须保留并继续提示未保存。失败响应不得推进基线。

<!-- S5 id=154 source=AGENTS.md L203 owner=questions action=检 type=脚本化 -->
### L203 · 脚本化

- `question_source_labels` 按书名、例/变式类型及完整原号建立来源索引，允许同题保留多个归并原号；不同书的同号不得混用，同书多目标须保留歧义；正文用《书名》明确限定引用时按该书名定位，不能自动套用来源题的书名。`question_references` 单独记录题干、解答及评析中的原文跨度、上下文、字段哈希与目标题 ID，不复用会传递合并整组的 `association_group_id`。

<!-- S5 id=160 source=AGENTS.md L210 owner=questions action=检 type=脚本化 -->
### L210 · 脚本化

- **单题OCR批量手裁**：追加截图提供单图、2×2、1×4、4×1（行×列），先手动框选合图边界，再按A–D阅读顺序预览和原图像素裁切；总裁片不超过3000万像素、单PNG不超过10MB，逐张上传，整批成功且编辑会话与原题文字节仍匹配才一次插入。指定单图待补槽仅支持单图原位替换；批量不改题型、不重写既有choices、不删除选中文字，部分失败/取消/迟到结果不回填。弹窗缩放监听可清理。专项 `tests/test_single_ocr_batch_crop.py` 及其浏览器专项。
