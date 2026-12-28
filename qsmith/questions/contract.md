# qsmith.questions 契约

## 导出

本包公开的模块是 `agent_reads`、`complexity`、`content_locks`、`derived_profile`、`fts_search`、`inventory`、`question_cards`、`question_duplicate_service`、`question_duplicates`、`question_queries`、`question_reads`、`question_references`、`question_search`、`question_topics`、`source_profile`、`source_review_focus`、`source_review_images`、`source_review_repair` 和 `source_review_results`。`question_topics` 是四门课程（`cn_hs_math`、`cn_hs_physics`、`ap_physics_c_mechanics`、`ap_physics_c_em`）共用的静态专题透镜目录与解析模块。包 `__init__.py` 不集中重导出这些模块，调用方使用完整模块路径，避免把 SQLAlchemy、AI 请求或图像依赖带进每次 import。

## 读取边界

- `question_duplicates`、`question_search` 的搜索副本函数和 `content_locks` 的锁/投影函数是纯计算入口，不写数据库，不初始化应用，不读取当前工作目录。
- `question_queries`、`question_reads`、`question_references` 和 `question_duplicate_service` 的读写必须使用调用方传入的 Session，并沿用调用方的事务、课程范围和教材版本锁；不得在模块内新建全局 Session 或跨请求缓存。
- `agent_reads.AgentReader` 只以 SQLite `mode=ro`、`PRAGMA query_only=ON` 和显式只读事务读取现有库。它不调用应用初始化、迁移、目录播种或写回分类；HTTP 适配器 `qsmith.app.agent_api` 属于应用层，不是本包的只读实现。
- `source_review_focus`、`source_review_images`、`source_review_results` 和 `source_review_repair` 只处理来源核验的片段、候选图、回包和修复；不在 import 时发起 AI 请求，实际模型调用仍由调用方传入配置和预算。

## 行为约束

- 题目 CRUD、查重、关联、统计、引用同步和课程过滤的签名、返回结构和语义由既有调用方与测试锁定。修改时须保留指纹版本、查重等级、候选上限、课程隔离或引用同步行为。
- 题目的 `exam_type` 固定为 `real_exam`、`practice`、`unknown`。未提供或未判定时，只在来源、题干开头或试卷标题出现明确真题/练习证据时自动判定；调用方显式选择的值优先，不用普通年份或学科名猜测。schema 18 为旧库补字段并只回填能确定的标签。
- 教材分类以 `category_*` 为主分类，`QuestionCurriculum.sub_knowledge` 保存同一课程版本下的附加路径。路径的 `knowledge` 可以为空：数学课程表示整章，AP 物理等只有单元/主题两级的课程表示整个主题。按学段、章节或小节筛选时，主分类和任一附加路径任一命中即可；附加路径精确筛选支持 `any` / `all`，重复主分类和无目录依据的路径不写入。
- 批量删除按当前课程完整校验全部题目 ID，并在同一事务内复用单题删除的引用刷新、试卷分值回算和图片清理规则；任一 ID 不存在或不属于当前课程时整批拒绝，不产生部分删除。
- 查重先由纯逻辑建立指纹和候选排序，再由 `question_duplicate_service` 绑定数据库召回；批量查重的 `client_key`、`exclude_id`、截断诊断和候选上限保持原契约。
- 搜索只在副本中遮蔽题干、解析和评析里完整图片引用的目标地址；保留可见替代文字、公式、代码、来源和标签，不回写数据库或图片引用。
- 专题标签复用 `Question.tags`，按中英文逗号、分号、顿号或换行拆分，保存时规范为去空、去重的逗号列表。物理课程还从已保存知识点和教学标注自动生成规范专题。
- 题库、组卷候选和 AI 选题共用 `question_topics` 的课程内筛选。规范名、别名、至少三字的少字写法、单字近似错写和无目录命中后的标注回退使用同一解析结果；过滤在标签、知识点与教学标注之间取并集，不调用模型。响应中的 `topic_matches` 提供自动专题名与命中来源。
- `content_locks` 只恢复受信公式锁，不匹配的锁保持原文；公式锁恢复、来源比较和知识点证据恢复的信任边界不得放宽。知识点证据恢复分支按需导入 `qsmith.ai.ai_knowledge_points`，不改变包 import 的副作用边界。
- 课程范围继续由 `course_id`、`curriculum_id` 和教材 revision 校验；本包不把数学题借给其他课程，也不在读取时切换全局教材版本。

## 结构复杂度、派生索引与库存投影

- `complexity` 维护偶数四档结构复杂度 `T1..T4`（由 `reasoning_depth`、`calc_load`、`synthesis_span`、`condition_opacity` 四项 `0/1/2` 特征经 `L∞+L1` 确定性合成）、兼容的五维旧教学角色位掩码（`routine`、`pitfall`、`synthesis`、`novel_extension`、`experiment`），以及独立可选的训练目标（`training_goals`：`concept`/`basic`/`combined` 多选）与解法常规性（`solution_style`：`standard`/`variation`/`unconventional` 单选）。派生优先级固定为 `manual > rubric_ai > provenance_prior > legacy_mapped > unknown`；`easy_error` 不强制映射为低难度档，且不再为缺少角色的 T1/T2/未知档题目自动补填 `routine`。
- `source_profile` 在不改写原始 `Question.source` 的前提下提取年份、考试类型、层级、题位与改编标记；AP Physics C FRQ 保留 `source_slot_band='unknown'`。
- `derived_profile` 与 `fts_search` 维护可随时丢弃重建的 `question_derived_profile`、`question_derived_topics` 和普通 CJK-Bigram FTS5 虚表 `question_fts`（≥3 字中文编译为有序短语，1 字中文回退 `LIKE`）。写入与删除入口在旧库缺少派生表或 FTS 表时安全跳过。
- `inventory` 接收原始 SQLite 连接，供 `GET /api/questions/inventory` 与 `GET /api/agent/inventory` 共用同一套统计口径；当 `topic_catalog_digest` 不一致或索引缺失时，只读会话透明回退实时 SQL 计算并标记 `derived_index_stale: true`。
- 库存响应的 `by_complexity_tier`、`by_role`、`by_training_goal` 与 `by_solution_style` 为课程、教材和主分类筛选下的计数投影，前端用作多选筛选项计数；它们不写回题目，也不把未知档位或推断来源伪装成人工确认。
- `question_cards.project_compact_card` 是纯函数读时投影，生成 `profile="card"` 紧凑题卡（含 `roles`、`training_goals`、`solution_style`），不向数据库持久化冗余题卡摘要列。

## 导入与兼容

- 生产代码、脚本和测试使用 `qsmith.questions.<module>`。
- 本包模块不得在 import 时导入 `main`、启动 uvicorn、创建正式数据库或读取当前工作目录。

## 教学标注

### 入口与事务

| 入口 | 输入与返回 |
| --- | --- |
| `prepare_annotation_state(db, question, *, uploads_dir=...)` | 从已持久题目准备状态，返回状态字典；未提交的题目先由调用方加入 Session |
| `apply_reviewed_annotation(db, proposal, review, *, uploads_dir=...)` | 应用精确审核提案，返回状态字典及 `applied`；重复提案返回 `False` |
| `save_suggested_facets(db, question, facets, *, uploads_dir=...)` | 保存导入建议，返回状态字典及新增数 `saved`；不声明独立审核 |

三个入口都不提交事务。调用方负责成功提交、失败回滚；读取快照不代替准备步骤。准备后，将返回的身份字段绑定到提案，再交另一名审核人审核完整提案摘要。

导入建议不覆盖教师确认或独立审核结果。源题或人工标注变化后，必须重新准备提案；审核通过的空数组表示已分析且未选中项目，与未标注不同。

### 数据协议

`proposal` 包含 `question_id`、`generation`、`course_id`、`source_fingerprint`、`catalog_digest`、`policy_version`、`batch_id`、`annotator_id`、`knowledge_points` 和 `facets`。

- 可选 `complexity_rubric` 必须含四个完整 `0/1/2` 轴值，可选 `basis` 只能沿用复杂度模块定义的值域。审核摘要绑定此字段。审核应用在同一事务中写入 rubric、重算档位并同步派生画像；当前题目 `complexity_source='manual'` 时完整保留人工 rubric、档位和来源。

- 知识点项：`code`、`role`、`evidence_source`、`evidence_quote`、`reason`。引文存入既有关系的 `evidence` JSON 字段。
- 知识点证据来源按 `role` 收紧：`main` 保持现有四种来源；`auxiliary` 只允许 `answer_markdown` 或 `review`，`content` 与 `inferred` 一律拒绝。
- 教学信息项：`facet_type`、`content`、`evidence_source`、`evidence_quote`、可选 `confidence`。无校准值为 `null`，不用于准确率或审核阈值。
- `review`：`question_id`、`generation`、`proposal_digest`、`reviewer_id`、`status`、`note`。审核标识由受信调用方绑定，字符串身份不替代外部鉴权。
- 外部 `review` 文件必须显式携带 `proposal_digest`；`normalize_external_review` 不回填缺失摘要，缺失即拒绝。受信绑定步骤在提案冻结后生成摘要并写回 `review`。
- `review.status` 当前只有 `approved` 会进入写入路径；`rejected` 由状态表值域保留给将来非 approve 的审核记录使用，`apply_reviewed_annotation` 不产生 `rejected`，调用方不得用 `approved` 伪造拒绝结果。

字段值域和校验由 `question_annotations.py` 维护。导入入口只取教学信息白名单字段；客户端状态和来源声明不构成审核依据。提案中的知识点与题级教学信息独立保存，具体语义由标注者与独立审核人判断。

### 摘要与读取

纯模块接受字典，不读取数据库或图片。`source_fingerprint(question, image_manifest)` 绑定原始题文、课程、TikZ 源及结构化资产；字段列表以 `SOURCE_TEXT_FIELDS`、`SOURCE_JSON_FIELDS` 为准。`SOURCE_JSON_FIELDS` 缺失、显式 `null` 与空数组同义，均按空数组参与摘要，避免后台升级因字段缺失或置空差异造成无意义 stale。`build_image_manifest` 在服务层安全读取全部引用资产，缺图会阻止审核应用。

`catalog_digest(points)` 接受当前课程的全部目录点。`proposal_digest(proposal)` 绑定完整提案；`annotation_digest(knowledge_points, facets)` 绑定当前关系与教学信息。`annotation_stale_reasons` 供读取层比较当前摘要并生成过期原因，不修改数据库。

图片清单使用无前导斜杠的 `static/uploads/...` 路径和文件 SHA-256。知识点关系传入 `annotation_digest` 前须将证据等 JSON 列解码；状态表不保存题文副本。

### 离线批处理

`scripts/annotation_batches.py` 提供 `export`、`prepare`、`validate`、`review`、`apply`、`assemble`、`verify` 子命令；变更命令默认 dry-run，加 `--write` 才提交，失败整体回滚。所有 `--write` 在打开写会话前持有与服务共用的运行锁、创建完整备份并调用 `verify_full_backup`；锁或备份任一步失败都不得开始数据库写入。离线写入期间应关闭服务。备份保留，不由标注 CLI 清理。

`qsmith.questions.question_annotation_batch.assemble_proposals` 接受 raw 输出数组（字段仅 `question_id`、`course_id`、`annotator_id`、`state`、`note`、`knowledge_points`、`facets` 及可选 `complexity_rubric`），逐题调用 `prepare_annotation_state`，丢弃 `state`/`note`，生成字段精确的 proposal。`bind_review` 与 `bind_reviews` 在提案冻结后绑定真实 reviewer 并生成 `proposal_digest`；只允许 `approved`/`pass`，`needs_fix`/`needs_evidence` 不写入。review manifest 每项必须恰好提供一个白名单决策字段；缺失、多值或未知值一律拒绝，不得默认放行。

## 契约

<!-- S5 id=38 source=AGENTS.md L80 owner=questions action=迁 type=契约 -->
### L80 · 契约

- **题干录入**：支持多行纯文本与 LaTeX 代码混合输入，界面配备实时 KaTeX 渲染预览区。

<!-- S5 id=41 source=AGENTS.md L83 owner=questions action=迁 type=契约 -->
### L83 · 契约

- **插图管理**：提供图片上传与 TikZ 绘图代码输入。图片保存在本地文件系统（`static/uploads/`），数据库存储相对路径。

<!-- S5 id=42 source=AGENTS.md L84 owner=questions action=迁 type=契约 -->
### L84 · 契约

- **插图排版位置联动与多图复合渲染**：

<!-- S5 id=49 source=AGENTS.md L91 owner=questions action=迁 type=契约 -->
### L91 · 契约

  - **解答题留白调控**：解答题支持留白高度调控。若插图设为 `bottom_left`、`center` 或 `bottom_right`，插图包含在留白空间顶侧，避免垂直叠加过长。切换为 `exam_19`（高考卷）时自动恢复紧凑布局。

<!-- S5 id=50 source=AGENTS.md L92 owner=questions action=迁 type=契约 -->
### L92 · 契约

- **选择题与填空题环境规范**：

<!-- S5 id=55 source=AGENTS.md L97 owner=questions action=迁 type=契约 -->
### L97 · 契约

  - 选择题选项统一格式化为 LaTeX `choices` 环境（`\begin{choices}` 和 `\item`），剥离原本的 A., B., C., D. 标号前缀。

<!-- S5 id=67 source=AGENTS.md L109 owner=questions action=迁 type=契约 -->
### L109 · 契约

  - **三列比较表导出约束**：OCR 常见的简单 `|c|c|c|` 比较表在 PDF 导出时必须转换为 `\noindent tabularx`，第一列使用窄 `m{4em}`，两列正文使用等宽 `X` 自动换行；表内图片宽度受单元格 `\linewidth` 限制，并保留上下各 3pt 内边距，避免白底图片覆盖横线。不得用整表 `resizebox` 将长文本压成过小字号。

<!-- S5 id=70 source=AGENTS.md L112 owner=questions action=迁 type=契约 -->
### L112 · 契约

- **教材大纲多版本预设与共存**：

<!-- S5 id=90 source=AGENTS.md L132 owner=questions action=迁 type=契约 -->
### L132 · 契约

- **全局试题序号同步 (#seq_num)**：

<!-- S5 id=93 source=AGENTS.md L135 owner=questions action=迁 type=契约 -->
### L135 · 契约

  - **编辑会话状态 (`EditorState`)**：`api.js` 的 `EditorState` 是当前题目 ID、序号、草稿 ID 与编辑模式的唯一状态来源，禁止引入平行全局变量。

<!-- S5 id=94 source=AGENTS.md L136 owner=questions action=迁 type=契约 -->
### L136 · 契约

- **草稿箱与未保存决策流**：

<!-- S5 id=95 source=AGENTS.md L137 owner=questions action=迁 type=契约 -->
### L137 · 契约

  - 草稿统一存放在 LocalStorage 键 `mathbank_local_drafts`。离开未保存 Dirty 页面时提供“存入本地库/暂存草稿/离开/返回”决策流，入库后自动从草稿箱移除。

<!-- S5 id=97 source=AGENTS.md L139 owner=questions action=迁 type=契约 -->
### L139 · 契约

  - 临时图入库采用保留源图的复制，已有永久目标仅在字节完全一致时复用；返回 `asset_path_map`。前端按编辑会话/导入 generation 将映射同步至当前正文、解析、评析、图片数组、TikZ 资产、布局键及提交基线，保留请求期间新增编辑，禁止整题覆盖。失败回滚只能清理本请求新建的副本，不能删除原图或其他题目已复用的图片。

<!-- S5 id=99 source=AGENTS.md L141 owner=questions action=迁 type=契约 -->
### L141 · 契约

- **题库列表分页契约**：`GET /api/questions` 不传 `page` 时保留历史数组响应；传入 `page` 后返回 `{items,total,page,page_size,total_pages}`，`page_size` 限制为 1–100，`sort` 仅支持 `asc` / `desc` 语义。侧栏必须使用分页响应，并以 `AbortController` 和请求序号保证最后一次请求胜出。

<!-- S5 id=110 source=AGENTS.md L153 owner=questions action=迁 type=契约 -->
### L153 · 契约

- **OCR 预览与灯箱**：支持粘贴 (`Cmd+V`/`Ctrl+V`)、上传图片发起 OCR，提供本地预览与全局放大灯箱。

<!-- S5 id=111 source=AGENTS.md L154 owner=questions action=迁 type=契约 -->
### L154 · 契约

- **TikZ 几何绘图**：编辑 TikZ 代码可调用 `/api/render_tikz` 生成 PNG 预览；结合修改意见可调用 `/api/correct_tikz` 进行 AI 闭环纠错。

<!-- S5 id=117 source=AGENTS.md L160 owner=questions action=迁 type=契约 -->
### L160 · 契约

- **TikZ 多面板尺寸一致性**：绘图提示先由题设的尺寸、角度及几何图形定义推出必然关系，再选择剩余自由量的示意值。展开与折叠等多面板应共用尺寸和角度参数，锁定折痕，反算各面板的关键边长和重合点。普通 TikZ 的多面板核对仍需结合编译预览。

<!-- S5 id=155 source=AGENTS.md L204 owner=questions action=迁 type=契约 -->
### L204 · 契约

- 引用保存目标题 ID，网页展示时批量读取当前全库 `seq_num`，保留原书编号并附可点击的“题库 #N”。目标外键删除时置空，曾经解析成功的记录显示“目标已删除”，不得因 SQLite 主键复用或重新匹配来源而指向后来新建的题。来源题删除级联清除自己的引用；目标题修改来源说明不改变已经建立的引用；文字空白调整、同题内跨字段搬移或范围展开继续沿用已有目标身份，历史多身份冲突须保留待确认，不能被再次格式调整或 JSON 往返解除。新的或待解析绑定须再次核对目标当前来源，不能仅信任旧客户端保留的历史索引。

<!-- S5 id=157 source=AGENTS.md L206 owner=questions action=迁 type=契约 -->
### L206 · 契约

- `GET /api/questions/{id}`、题目摘要、保存响应及组卷批量详情返回 `question_references`；共享预览只在原文字与已加载快照、跨度和上下文吻合时添加受控内部跳转，使用 DOM API 且不放宽全局 HTML 净化。切题、草稿、保存期间及迟到响应须遵守编辑会话保护，引用刷新不得覆盖未保存题文。成功新增、保存、删除及窗口恢复后刷新引用序号；点击前核验最新来源定义，保存前启动的迟到刷新不得覆盖保存结果。引用与目标序号的读取须使用同一个真实 SQLite 读快照，不能借外部序号缓存将已删除目标误认成复用 ID 的新题。引用触发的 A4 重绘须等待标题等输入失焦及中文组合输入结束，保留未保存文本与光标。

<!-- S5 id=327 source=AGENTS.md L386 owner=questions action=迁 type=契约 -->
### L386 · 契约

- **自定义题型组卷范围**：`exam`（常规）与 `quiz`（日常小练）的网页预览、LaTeX/PDF 和 Word 必须保留所有已选自定义题型。未调整时内置四类顺序保持稳定，其后按元数据顺序排列自定义类型，已从配置删除的历史题型按购物车首次出现顺序追加，以原标识兜底显示。自定义类型保留名称，默认使用解答题的分值、作答留白排版；题型名称按目标格式转义，题型标识不得直接拼入内联 JavaScript。后端分组规则统一放在 `qsmith.questions.question_types`，导出端点传入服务端元数据；普通模板 Word 答案须按正文题号顺序输出。`exam_19` 仍只使用内置四类及原有固定题号、答题卡规则，本次不扩展自定义题型。

## 模块维护约束

- **TikZ 前端状态单一来源**：`api.js` 的 `TikzState` 统一以 `contentAssets` / `answerAssets` 两个数组持有题干与解答的多幅可编辑绘图及参考图路径；OCR 注册、题目/草稿载入、保存、新增、替换及删除都必须读写该状态。禁止重新引入隐藏的题干/解答 TikZ 面板、隐藏源码 textarea 或 `lastOcrOriginalImagePath` / `contentLastCompiledTikzPath` 等平行全局状态；所有可见生成、修改、编译与新增操作都走统一工作台。
