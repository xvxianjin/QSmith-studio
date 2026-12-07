# qsmith.ingestion.pdf 契约

## 包边界

- canonical 模块位于 `qsmith.ingestion.pdf.<name>`；旧路径 `mathbank.<name>` 只做显式 re-export，不保存第二份状态、缓存或实现。
- 54 个迁移目标全部来自冻结的 `文件归属.json`。`content_locks.py` 是冻结模块兼容桥，不是迁移目标。
- 本包不拥有 HTTP 路由。`document_project_api` 只注册本地工程路由，权限由应用中间件负责；导入本包不会启动服务或初始化数据库。
- `pdf_figures`、`pdf_inspector_helper`、`pdf_page_vision`、`pdf_region_vision`、`pdf_source_verify`、`pdf_vision_request` 保持迁移前字节。其内部旧路径引用见 `.工作区/项目治理/B8/freeze.json`，删除旧 shim 前必须先处理这些例外。

## 工程字段与状态

`DocumentProjectStore` 的 `manifest` 是工程的持久化事实来源，主要字段：

| 字段 | 契约 |
| --- | --- |
| `schema` | 固定为 `1`；不是数据库 schema 版本 |
| `project_id` | UUID 字符串；同时是工程目录名 |
| `filename` / `title` | 原文件名与可编辑标题 |
| `source_sha256` / `source_bytes` | 来源 PDF 的内容绑定 |
| `source` / `curriculum` | `{file, sha256, bytes}` 快照回执 |
| `revision` | 工作稿单调修订号，用于并发写保护 |
| `created_at` / `last_used` / `expires_at` | 秒级时间戳；默认保留 7 天 |
| `status` | 初始为 `created`；损坏工程在列表读取时标记为 `corrupt`；任务快照可写入 runtime 的任务状态 |
| `task_id` | 可选后台任务标识 |
| `options` | 有界 JSON 选项；不保存凭据字段 |
| `question_count` | 当前题目数，最大 10,000 |
| `stages` | 阶段名到回执的映射 |
| `task_parts` | 任务快照分片回执 |
| `temp_assets` | 工程临时图片 URL 列表 |

阶段回执包含 `file`、`sha256`、`bytes`、`input_fingerprint`、`complete`。读取阶段时只有 `complete is True` 且指纹一致才返回内容；否则返回 `None`。来源、课程快照、草稿和阶段回执在每次读取时校验大小与哈希。

大小上限：来源 64 MiB、普通 JSON 64 MiB、草稿 32 MiB、manifest 2 MiB、单字段 500,000 字符。工程目录、内部目录和符号链接均经过安全检查。

`DocumentProjectStore` 的错误层级：

- `DocumentProjectError`：工程参数、JSON、大小、时钟、保留时间等通用错误。
- `ProjectNotFound`：工程不存在或已过期。
- `ProjectConflict`：修订号或并发状态冲突。
- `ProjectCorrupt`：manifest、回执或快照哈希不一致。
- `ProjectUnsafePath`：工程 ID、目录、文件或符号链接不安全。

## 转录、拆题与来源字段

- `pdf_hybrid_plan` 的计划 `schema` 为 `qsmith.pdf-hybrid-plan.v1`，`mode` 取 `original`、`whole_metadata` 或 `hybrid`。计划携带 `source`、`groups`、题目范围、图框/页面证据和 `scope_proof_sha256`；`require_pdf_hybrid_plan` 校验任务 ID、generation、来源模式和证明哈希，失败抛 `PdfHybridPlanError`。
- `pdf_hybrid_plan` 的上限为 32 组、1,000 题、80 页、2,048 图、500,000 源字符；这些是拒绝输入的上限，不是目标用量。
- `pdf_page_vision` / `pdf_region_vision` 返回页面文本、诊断和图框候选。页面复核状态使用 `checked` / `skipped`；未完成视觉裁决的页面不得被当成已核验。
- `pdf_layout.inspect_pdf_page` 的 `label_boxes` 按字符记录可见短标签，`thin_vectors` 记录低于普通矢量候选阈值的细线簇。`refine_figure_bbox` 返回 `labels`，列出裁图实际包含的轴标签；`strip_duplicate_figure_labels` 只删除紧邻该图片且同名的短标签，正文中其他变量不删除。细线吸附只在唯一细线簇与原框充分重叠时生效。
- `pdf_source_verify` 的调用预算为最多 8 次、8 个条目、4 页、24,000 总字符；单条证据最多 400 字符。它只提出/核实来源疑点，不自动把题目标记为已确认。
- `pdf_transcription_scopes` 的证明只在源、转录和范围仍匹配时返回 `ready`；不匹配时明确失败，不返回伪证明。
- `document_project_parse` 的报告状态包括 `reused`、`executing`、`completed`、`partial`、`partial_manual_review`、`cancelled`、`cached_acceptance_error`。`partial` 表示仍需人工复核，不表示完整成功。
- `pdf_legacy_parse` / `pdf_local_structure` 的阶段名与 schema 由各模块常量固定；调用方不得用自由字符串替代。
- `pdf_formula_structure` 是纯函数模块，只做结构判定：`validate_structure(latex, block, produced_alnum=None)` 返回 `(ok, reason, status)`，`status` 取 `verified` / `uncertain` / `rejected` / `not_formula`。判定必须同时看 LaTeX 结构和原页几何证据（`kind`、`rows`、`fraction_bar`、`scripts`、`glyphs`）：没有横线的候选不能产出 `\frac`/`\dfrac`，可见 `√` 必须对应 `\sqrt`，分式与根号的参数不能是英文短语，题号不能当分子。`not_formula` 表示按原样本就不是公式，调用方保留原文且不加标记；`rejected` 表示像公式但结构不成立，调用方保留原文并追加 `[公式待核对]`。两种状态都不允许删除或改写原文。
- `pdf_question_groups.detect_question_groups(source)` 只识别「Questions 24-25」「第 24～25 题」这类范围小标题，要求首个子题题号等于区间起点、材料非空、材料内不含本组题号。`expand_shared_pdf_groups(...)` 把材料补到组内每个还缺它的题目前面，报告 `groups_detected` / `groups_expanded` / `questions_updated` / `groups` / `skipped` / `validation`。约束：补入文本逐字取自原文；共用材料里的公式编号先还原成可见 LaTeX 再复制，同一编号不得出现在两道题；不删除上一题的原文，只在 `adjacent_with_stimulus` 记录；同组可定位的题目不足 2 道时整组跳过（`children_not_found`）。已有至少一个可靠来源映射时，缺少映射的子题可以用题干与原文子题段的唯一匹配补回；完全没有可靠映射时直接返回，不按题号猜。该阶段在 `enforce_source_fields` 之后、`apply_pdf_layout_reviews` 之前执行，异常只写 `diagnostics["pdf_question_groups"]`，不改变原拆分结果。
- `pdf_fidelity.normalize_tabular_choice_options(questions)` 处理拆题后仍是「表头 `tabular` + 每个选项 `tabular`」或「独立多列表头行 + 间距分列选项（`\quad`/`\qquad`/`\hspace`/宽空格）」的选择题：所有选项列数一致时，把每项改写成 `列名: 值; 列名: 值`，并删除只重复列名的表头。该函数幂等，不修改答案；执行结果写入 `diagnostics["pdf_tabular_choice_options"]`。

## 错误契约

| 错误 | 来源 | 语义 |
| --- | --- | --- |
| `DocumentProjectError` 及四个子类 | `document_projects` | 工程参数/状态/路径/完整性失败 |
| `PdfHybridPlanError` | `pdf_hybrid_plan` | 计划模式、范围、证明或任务绑定无效 |
| `PDFVisionRequestError` | `pdf_vision_request` | 视觉请求不可重试或预算耗尽 |
| `PDFVisionResponseError` | `pdf_vision_request` | 响应结构/内容不满足协议 |
| `MineruAPIError` | `mineru_api` | MinerU 配置、HTTP 或响应失败 |
| `PdfFigureRecoveryError` | `pdf_figure_recovery` | 历史页恢复输入不满足条件 |
| `TaskCancelled` | runtime 任务管理 | 协作取消；调用方应停止后续页面/请求 |
| `TaskQueueFull` | runtime 任务管理 | 有界队列无容量 |

错误不得被吞掉后返回成功状态；可选能力失败只能降级为明确诊断或 `partial`，不能伪造 `ready`、`completed` 或已核验来源。

## 重试、取消与预算

- `pdf_vision_request` 默认最多 2 次，重试延迟从 1 秒开始、最多 30 秒；只重试已判定可重试的传输/响应错误，未知读取结果不自动重发。
- `pdf_ocr_capacity` 默认 4 路、最大 12 路；辅助视觉最多 4 路，并与页面总名额共享边界。取消或 HTTP 未结束时占用继续计数，不提前释放预算。
- 页面/区域请求、拆题重试和断点恢复都必须响应 `TaskCancelled`；取消后不启动新页面、不写成功终态。
- 图像、详情视图、响应字符和总像素均有模块内上限；不得为了通过测试扩大这些预算。
- 断点只有在校验来源、输入指纹和密封证明后才会复用；不兼容的旧断点返回不可续跑，不猜测补全。

## 兼容 shim 与退出

旧路径 shim 的 `__all__` 与 canonical 同名对象逐一对应。退出条件：B10 最终验收后由主 Agent 裁定删除；删除前必须清空全仓旧导入（含六个冻结模块的登记例外）、确认发布白名单和 CI 测试名已切换，并单独执行回滚演练。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=195 source=AGENTS.md L249 owner=ingestion/pdf action=迁 type=契约 -->
### L249 · 契约

- **双轨分流架构与解析策略 (`pdf-inspector`)**：

<!-- S5 id=197 source=AGENTS.md L251 owner=ingestion/pdf action=迁 type=契约 -->
### L251 · 契约

  - **PyMuPDF 导入规范**：统一使用 `import pymupdf as fitz` 保持既有调用兼容；禁止继续使用已弃用的 `import fitz` 入口。应用代码、测试与双平台启动器依赖自检必须保持一致。

<!-- S5 id=198 source=AGENTS.md L252 owner=ingestion/pdf action=迁 type=契约 -->
### L252 · 契约

  - **阶段 0 探测与分流**：PDF 上传后支持选择解析策略：网页默认 `layout_aware` 智能图文提取，保留 `native_preferred` 文字优先与 `force_ocr` 全图视觉 OCR。旧 API 客户端未传策略时保留 `native_preferred` 行为；未知策略在排队前返回 400。

<!-- S5 id=201 source=AGENTS.md L255 owner=ingestion/pdf action=迁 type=契约 -->
### L255 · 契约

  - **逐页可信分流与跨页合并**：按页码提取 Markdown，无需直提的页面单独调用 VLM OCR，页标使用 `<!-- MATHBANK_PDF_PAGE:N -->` 合并且不切断跨页题目。

<!-- S5 id=223 source=AGENTS.md L277 owner=ingestion/pdf action=迁 type=契约 -->
### L277 · 契约

- **工程进度与草稿保存分离**：运行状态、日志、进度诊断及时间戳仅更新浏览器会话，不标记题卡/页稿Dirty、不触发草稿PUT；草稿比较排除这些运行字段，accepted诊断与轮询诊断分开。`local_draft` / `ai_metadata` 每任务首次接收本地题卡预览一次；轮询若首次已进入配图核验 `source_verification`，只有 `pdf_local_draft.persisted=true` 且有题卡数据时也须展示已落盘稿，不能要求捕获瞬时阶段才可校对，后续进度不能重复覆盖；预览本身不PUT，真实编辑才保存。最终分类只填充相对预览基线未改的元数据；用户改过的整条分类路径保留，候选按钮仅采用分类，不得连同旧正文/答案覆盖人工稿。待分类卡默认不选中，用户补齐分类即可沿用现有入库与回执流程；原 `classification_review.original` 保留。人工修改、题卡终态采纳与保存状态仍串行防抖落盘，冲突/离线备份/迟到回复保护保持。相同可见状态复用恢复面板DOM；OCR请求按 `pdf_resume.run` 对应的 `pdf_vision.attempts.run` 显示本次次数，未知不伪造0。`completed + partial=true`与`manual_review`显式显示未完成/待校对原因及页号，自动载入保存的逐页稿；零题显示本地待整理原因，不归咎于笼统AI未识别，不自动重发模型。工程列表仅读摘要，加载终态退出loading；已保存题数同步更新列表，不额外取回整份草稿。

<!-- S5 id=230 source=AGENTS.md L284 owner=ingestion/pdf action=迁 type=契约 -->
### L284 · 契约

- **可靠原文与局部识别**：`layout_aware` 和 `native_preferred` 在坏页进入视觉前可由 `qsmith.pdf_native_regions` 规划局部区域；`force_ocr` 保持逐页整图。只从原 PDF 物理文字行保留可靠中文正文，数字、变量、数学符号、上下标及与配图相交的行均进入视觉区域；不得复用错排 Markdown 作为顺序基线。相交文字行、公式和候选图通过闭包整体纳入裁片，复杂多栏、位置警告、候选截断、区域过多/过大或可复用正文不足时保留原整页路径。混合页至少保留25个汉字，最多3个不重叠区域、总面积不超过70%；无原生正文且只有一个小候选的页面可紧裁送视觉，仍需识别其中是正文还是插图，不能自行猜测跨页归属或忽略该页。

<!-- S5 id=237 source=AGENTS.md L291 owner=ingestion/pdf action=迁 type=契约 -->
### L291 · 契约

- **扫描背景与包含关系复核**：已有整页扫描背景证据、至少两块接近整页长边的raster条带且真实合并覆盖率不低于85%时，`pdf_layout.scan_background_candidate_ids` 将其原生框资格标为false；模型自报不能覆盖服务器资格。联合及二次兼容入口都不得把背景整列框当独立插图，需保留有效模型框并进入现图框/原页检查；无模型框则保留正文/占位，不付费重识、不猜裁框。单张合法长图、普通小图及完整原生图组仍保留原生边界。一个框包含另一框至少95%且后者面积不大于前者80%时，增加图组重复复核提示；不自动删图/改正文，不放宽来源或导入语义。

<!-- S5 id=251 source=AGENTS.md L305 owner=ingestion/pdf action=迁 type=契约 -->
### L305 · 契约

- **手动配图与选页定位**：文字优先和全页 OCR 模式继续使用手动配图；智能图文也保留【手动截图】兜底。PDF 灯箱展示 `page_numbers` 中原 PDF 页码，向 `/api/ai/manual-crop-pdf` 发送原始零基 `page_index` 和百分比坐标，不能把选择范围中的序号误当原页号。

- **题卡整题/选项重识别**：题卡提供整题重识别，选项重识别仅对 `single_choice` / `multi_choice` 开放。两者复用原页裁剪，整题结果只替换题干并保留答案与解析；选项模式必须向 `/api/ocr` 传 `options_only=true`，服务端只返回唯一 `\begin{choices}...\end{choices}` 环境，前端只替换选项块。识别结果须先显示可编辑预览，确认后才写回；拼图失败、未形成 choices、题卡/工程/导入代次变化或迟到回包不得覆盖当前稿。

<!-- S5 id=256 source=AGENTS.md L312 owner=ingestion/pdf action=迁 type=契约 -->
### L312 · 契约

- **复用首次识图依据**：任务以 `pdf_source_pages` 保留同次解析锁定公式之前的逐页图文、原页码、提取来源和图框，供后续核验复用；总正文超过500000字符时不保存整页缓存，不截断后冒充完整依据。自动核验若收到该缓存，先按原合并规则重建基线，逐字验证题目来源区间，核验提示只发送相关摘录/候选题和相关原页，不重新转录整卷；缓存按任务现有生命周期回收，不等于跨任务模型缓存。

<!-- S5 id=257 source=AGENTS.md L313 owner=ingestion/pdf action=迁 type=契约 -->
### L313 · 契约

- **PDF完整题组的原文复用**：默认 `layout_aware` 路径先由 `pdf_source_scopes` 对原PDF实际字形、字体资源、阅读顺序和配图归属生成私有证据；`needs_ocr=false`、可复制文字及模型自报完整均不能认证原生可靠。字体缓存按本份不可变PDF的资源xref和字体名隔离；数学恢复仅接受现有受支持结构的完整消耗证明。不能证明的页保留原识图路径，不要求用户安装MinerU或本地模型。

<!-- S5 id=258 source=AGENTS.md L314 owner=ingestion/pdf action=迁 type=契约 -->
### L314 · 契约

- **首次识图草稿的保留边界**：原生可靠范围不足时，`pdf_transcription_scopes` 可绑定同次成功联合/区域识图的导航图字节、逐页输入、完整验证后的返回、最终转录及实际配图字节；它仅证明首次机器转录未被二次改写，`source_basis=first_pass_transcription`、`native_reliable=false`，不得宣称数学正确或清除原页疑点。未经私有见证的旧原生文本、失败页、残缺输出、未归属配图及具体布局警告不认证本页；原输入、页序、转录、资产变化硬停止，不能变成付费回退。

<!-- S5 id=263 source=AGENTS.md L319 owner=ingestion/pdf action=迁 type=契约 -->
### L319 · 契约

- **PDF混合收益门槛**：正式任务仅在已认证可复用题干/原答范围至少占全部题目原文字符50%时启用混合拆题；复用不足时在任何分类POST之前保持全文路径，整份元数据路径不受此混合门槛影响。`reuse_policy`明确记录范围字符比例及`is_token_measurement=false`，它是保守路由策略，不是token估算或节省保证；仍须用实际usage验证。低复用学军样本的混合失败和补请求成本须保留，不能只报告成功的Word转换子样本。

<!-- S5 id=319 source=AGENTS.md L377 owner=ingestion/pdf action=迁 type=契约 -->
### L377 · 契约

- **先本地修复 PDF 数学结构**：`pdf_inspector_helper._repair_native_pages` 在逐页原生质量不可靠后、视觉区域规划之前调用 `qsmith.pdf_native_math.repair_native_page`；可靠原生页不重写，旧版API整卷聚合Markdown不得被误替换为第一页。首批处理无位图、水平单栏、已支持Computer Modern/LMRomanDemi数学字形，按原PDF逐字形坐标、字号及必要的物理文字轨迹恢复上下标、唯一两行cases、叠印不属于/非包含/不等号及有左右正文锚点的填空线；受支持 CM 字体中已正确解码的一维关系、集合、运算符使用明确 Unicode/LaTeX 对照，不能因白名单缺项而把可完成的本地结构恢复转 OCR。未知私用字形不得借用其他格式的映射无证据替换。不读相邻TeX、模型缓存或按题意猜值；不将上下标、重叠符号、数学列间空隙或分数横线简单拼接。未知字形/字体、位图、多栏、旋转、未支持分式/根号或任何歧义整页返回unsupported，继续既有局部/整页视觉路径；显式全页识图模式不调用该修复。

## 模块维护约束

- **全图视觉转译 (`force_ocr`)**：绕过文本直提，强制将所有页面渲染为 PyMuPDF 150DPI 图像并调用多模态 VLM 进行全图 OCR 识别与转译，兜底应对极端排版复杂或规则失效的试卷。

- **PDF当前启用流程：恢复原版API处理，不保存校对稿**：以 GitHub 2.7.0 基准提交 `1a6e50a4` 的PDF主处理函数、原拆题函数及PDF专用模块为准，恢复原版页识图、原生/区域分流、默认4路的有界并发、原有整卷/可信来源hybrid路由、公式与配图归位、原页疑点修正/复核；不得用后来新增的强制全文、全上下文分组、本地片段组题、独立裁图重定位阶段代替原路由。PDF OCR及拆题提示按原版绑定，单题OCR/Word的独立提示保持各自更新。`PDF_CLOUD_ONLY=True`在当前版本仅控制不创建/复用工程、不写本地校对稿/浏览器草稿及PDF持久任务快照；仅当前进程与页面内存保留任务结果，临时原页/图片供本页操作与正式入库，刷新或重启不自动恢复PDF校对内容。旧工程文件与正式题库不删除，模型选择和密钥不改。以下工程/首轮题稿条目描述已保存但停用的实验实现。原版主路由与受控增量专项为 `tests/test_pdf_original_cloud_flow.py`，实际隔离上传使用 `tests/test_pdf_cloud_upload_http.py`；无持久化验证使用 `tests/test_transient_document_tasks.py`、`tests/test_pdf_cloud_session_frontend.py` 和 `QSMITH_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_pdf_cloud_session_browser.py`。

- **拆题后来源与图片生命周期**：智能图文模式接入现有 `lock_visible_math` / `reconcile_visible_math` / 原答案来源核对，并叠加版面阶段的核对结论，不能彼此清除。禁止把页面提示广播到整卷所有题：图级问题按图引用定位；页级失败/未归位图按 `source_matches` 的正文与答案精确来源区间定位，并合并同题跨页来源；无法确定归属时只保留一次全局原页证据。实际残留插图占位保留具体提取说明，不自动删除，不设置强制逐题确认。自动补边、已识别的公式/边框、成功恢复等属于普通 `notes`，默认折叠，不能触发逐题确认；大块原生位图被忽略、裁框缺失等真正问题继续警告。`referenced_images` 不得绕过正文锚点给其他题添加图片；不同题卡共享同一已登记临时图时，所有 PDF/Word/TeX 保存路径统一复制晋升并保留源图，同名同内容目标可幂等复用，不能因首题入库让其他题失效。智能图文原有独立副本仍保留。新图写出后立即登记任务临时资产，取消/失败/过期转入可恢复保留区，入库后统一晋升；模型不能指定文件路径。
