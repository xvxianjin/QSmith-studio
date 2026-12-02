# qsmith.ingestion

文档导入共享层：请求边界、可续跑断点、AI 导入分类修复、来源复核建议和拆卷响应收尾。B7 把原来位于 `qsmith/` 顶层的 5 个共享模块迁到这里；B8 把 54 个 PDF 模块迁入 `qsmith.ingestion.pdf`。旧路径继续提供显式 re-export shim。Word、图像和 PDF 领域分别位于 `qsmith.ingestion.word`、`qsmith.ingestion.image`、`qsmith.ingestion.pdf`，共享层不解析 DOCX、OMML/MTEF、图片、OCR 结果或 PDF 页面。

## 职责

- `document_requests.py`：判断文档/来源请求的 HTTP 状态是否属于可重试的瞬时错误；只分类状态，不自行发起重试、不改变调用方预算。`DOCUMENT_AI_TIMEOUT_SECONDS` 仍从 `qsmith.ai_timeouts` 读取。
- `document_task_store.py`：为显式续跑的文档导入保存私有、原子、受限大小的检查点；使用现有任务管理器的终态和存储接口，不提供公开任务入口。
- `import_classification.py`：在展示导入卡片前保守修复 AI 分类；普通 dict 的 `classification_review` 一律视为不可信并丢弃，只信任本进程产生的私有评审对象，JSON 往返后不恢复信任。
- `import_review.py`：生成来源比较的只读建议和 Word 提取复核项；不把来源比较当作导入许可，不改变上传、查重、数据库或模型响应校验，也不自动替用户确认。
- `paper_parse.py`：拆卷响应的严格解析、有限重试和来源答案收尾；重试只针对已准备的文本请求，不重复页面抽取或图片/OCR 工作。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.ingestion.document_requests` | `is_retryable_document_http_status` | 瞬时文档 HTTP 状态分类 |
| `qsmith.ingestion.document_task_store` | `DocumentTaskStore`, `DurableDocumentTasks` | 私有文档任务断点 |
| `qsmith.ingestion.import_classification` | `normalize_import_classifications`, `summarize_import_classifications` | AI 导入分类修复与摘要 |
| `qsmith.ingestion.import_review` | `prepare_word_extraction_reviews`, `finalize_word_extraction_reviews`, `make_source_review_advisory` | Word 提取复核项与只读建议 |
| `qsmith.ingestion.paper_parse` | `request_pdf_paper_completion`, `parse_paper_completion`, `finalize_source_answers` | 拆卷请求/解析/答案收尾 |

## 依赖

- 共享层只依赖 AI 传输/超时/JSON、任务管理、PDF 视觉请求和既有错误类型；不导入 `main`、FastAPI 路由、`scripts`、旧 B7 shim 或 Web 层。
- 共享层顶层不导入 `qsmith.ingestion.word` / `image`。`import_review` 通过本包 `__init__` 的 verifier 注册表调用 Word 证据校验；Word 在加载 `docx_source_scopes` 时注册实现。未注册时只会在真正需要 Word 证明的调用上明确失败，不会伪造“已核验”。
- `paper_parse` 对 `qsmith.ingestion.pdf.pdf_vision_request` 的依赖属于共享拆卷传输边界；B8 只改路径和导入，不改变请求/重试行为。
- 包 `__init__.py` 只声明包和 verifier 注册表，不集中重导出业务模块，避免 import 时带入 DOCX/OCR 依赖。

## 验证

B7 测试按仓库现状平铺在 `tests/`；`文件归属.json` 登记的 `tests/ingestion` 是目标归属，本批未新建测试目录。在隔离源码副本运行：

```text
python -m pytest tests/test_document_task_store.py tests/test_import_classification.py \
  tests/test_import_classification_flows.py tests/test_import_review_advisory.py \
  tests/test_pdf_legacy_parse.py tests/test_transient_document_tasks.py \
  tests/test_architecture.py tests/test_release_hardening.py -q
python -m scripts.governance.check all
```

重点核对断点原子性/恢复、分类评审信任边界、来源建议不阻断导入、拆卷有限重试和旧 shim 身份；完整基线对照、隔离冒烟与证据哈希见 `.工作区/项目治理/B7/`。

## B7 兼容 shim

旧顶层 22 个路径全部保留显式 re-export shim，带 docstring、唯一一条显式导入和字符串 `__all__`；导出符号与 canonical 同名对象相同。共享层的 5 个 shim 是：

| 旧路径 | 新实现 | 退出条件 |
| --- | --- | --- |
| `qsmith/document_requests.py` | `qsmith/ingestion/document_requests.py` | B10 验收后由主 Agent 裁定删除 |
| `qsmith/document_task_store.py` | `qsmith/ingestion/document_task_store.py` | 同上 |
| `qsmith/import_classification.py` | `qsmith/ingestion/import_classification.py` | 同上 |
| `qsmith/import_review.py` | `qsmith/ingestion/import_review.py` | 同上 |
| `qsmith/paper_parse.py` | `qsmith/ingestion/paper_parse.py` | 同上 |

逐文件导出清单和调用方见 `.工作区/项目治理/B7/registry/shims.json`。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=164 source=AGENTS.md L215 owner=ingestion action=证 type=历史证据 -->
### L215 · 历史证据

- **公式提示与内容隔离**：`qsmith.formula_notices` 仅在新导入结果副本中将明确的协议诊断标记移至 `source_review.formula_notices`，不改真实数学片段、原始提取源、公式锁、代码、URL、图片路径、TikZ或历史数据库。具体未解决的公式/字符缺失在对应正文位置显示红色 `!` 标记，点击后进入核对、修改或原页截图；没有可用定位时只在题干预览前保留一个红色标记，不显示整句定位提示。单纯结构未支持、未完成可选核验及已核验正确项只保留折叠说明，不能据此宣称数学错误。编辑后的旧提示与核验不得冒充当前结论。转录提示仅对原图确实模糊或缺失的内容标记，不因记号复杂或少见而泛化提醒。

<!-- S5 id=215 source=AGENTS.md L269 owner=ingestion action=证 type=历史证据 -->
### L269 · 历史证据

- **PDF 工作稿与阶段复用**：`qsmith.document_project_service` / `document_project_api` 提供 `/api/document-projects` 摘要列表、单工程打开、工作稿保存、继续、重新分析、另存副本与删除；打开只恢复，模型调用由继续/分析明确触发。带题卡的快速继续必须保留工作稿的partial标记；旧稿无布尔标记时从原任务及本地诊断恢复，不能把仍待核对的稿件显示为完整。恢复人工工作副本必须显式标记 `pdf_draft_restore.working_copy`，前端只确认恢复，不将其提升为机器基线、不产生候选或额外保存；真实新分析清除此标记，人工正文、原答、配图和分类仍按原机器基线保护。v2工程尚缺选中非空页的首次来源时，已有题卡不能短路继续任务；仅补缺页，复用成功页，保留人工稿与首次基线。浏览器保留离线副本，并串行防抖保存到本地服务；修订号冲突返回 409，保留当前编辑并允许重载或另存，不能静默覆盖。逐页校对使用 `page_edits` 工作副本，首次识图证据不改写；分析只复用已完成页面，不自动把人工修改重识图。新结果只替换未人工编辑的题卡；编辑过的卡保留原值并提供候选采纳。已有合法题卡 ID 与入库回执保持；新结果优先按唯一可靠原题号对应旧机器基线，其次仅允许唯一且不冲突的完整原题文/原答/图片对应。未知或歧义题卡使用结果作用域 ID，禁止跨局部/完整结果按数组下标复用身份；不能证明对应时保留人工稿供核对。另存工程重绑独立身份并清入库映射。迟到结果不能写进其他工程；手动裁图带 `project_id`，任务过期后从保存的原 PDF 本地重建像素，不调用模型。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=163 source=AGENTS.md L214 owner=ingestion action=检 type=脚本化 -->
### L214 · 脚本化

- **上传取消与轮询**：上传使用 `client_request_id` 绑定取消意图；任务创建回包晚到也须补发取消，同请求幂等复用、不同源拒绝。取消未得到服务端确认时不得提示已安全中止。状态轮询同一时刻只允许一次请求，单次有界超时；暂时网络失败持续有界退避查询同一任务，明确显示连接中断/重连中，恢复后接回原任务，不因累计3次失败停止查询；404/410确认任务不存在或已过期时停止并保留本页题稿，不自动重新上传、建任务或重发模型POST。手动截图请求绑定原task、题对象、导入代次及弹窗会话，旧回包不能加到新题、覆盖新编辑或关闭新弹窗。

<!-- S5 id=165 source=AGENTS.md L216 owner=ingestion action=检 type=脚本化 -->
### L216 · 脚本化

- **逐题查重选择与编辑保留**：整批入库先按题验证正文、题型与当前教材分类；不合格题保留在会话并记录跳过原因，不阻止其他合格题。仅对全部合格候选完成同批查重，在疑似题列表逐题勾选需要保留的新题，明确保留作为独立题，其余非重复题正常导入；未选择的疑似题留在导入会话，不删除或覆盖库内题目。选择继续绑定代次与查重快照。已导入题卡保留确认保存快照，前端在成功入库且无后续修改后将其从待处理列表隐藏，只展示未导入或再次修改待导入的题目，任何后续编辑重新计算待保存状态；题号范围 `12-30,34-40` 复用同一分类、查重和逐题处理流程，批量完成后保留工作区，只有用户显式清空才重置，不用延迟自动清空丢弃新输入或仍在途的AI解答。批次与单题保存保留成功/失败/跳过的逐题处理记录，保存期间新编辑继续待保存；不确定提交结果须先核对后台，不能自动再发写入。500题上限、3并发及原查重/快照规则不变。专项增加`tests/test_processing_resilience_browser.py`。

<!-- S5 id=211 source=AGENTS.md L265 owner=ingestion action=检 type=脚本化 -->
### L265 · 脚本化

- **PDF 本地工程稿与七天保留**：正式 PDF 上传由 `qsmith.document_projects` 在 `qsmith.paths.DOCUMENT_PROJECTS_DIR` 下保存私有工程：原 PDF、教材快照、首次逐页转录/图位、阶段计划与结果、不可变初稿和可编辑工作稿。最后一次打开、保存或处理后保留 7 天；列表仅读摘要并显示到期时间与磁盘占用，不能因后台列举而续期。读取目录不常驻全卷内存；JSON/文件尺寸有界、原子写入、哈希绑定，凭据不得进入工程。后台每分钟清理到期工程，进行中的任务、跨进程操作租约及其他工程/正式题库引用保护资产；普通启动孤儿清理与运行任务回收同样尊重工程引用，不能提前将七天工程页面转出；页面导航/高清详情缓存到期可真正删除，题图仍遵守既有可恢复保留区。损坏或归属不明的文件保留并报错，不能借清理删除用户原 PDF。原有任务记录的一小时 TTL 与工程七天期限分开；服务重启和任务淘汰不丢工程。旧 PDF 任务可就地收编为工程，不自动启动模型；继续/分析时从既有保留区按原缓存哈希恢复已退役的原页/配图，列表和打开操作不搬动文件，无题卡初稿时仍恢复持久原页预览与逐页识图稿。

<!-- S5 id=217 source=AGENTS.md L271 owner=ingestion action=检 type=脚本化 -->
### L271 · 脚本化

- **PDF 首次识图本地题稿与分类缓存**：正式 PDF 工程的新执行路径由 `qsmith.document_project_draft` 编排：首轮结构化页由 `pdf_fragment_draft` 组装，旧v1页及原生/混合页继续由 `pdf_local_draft` 在本地按明确题区、原题号、原答案和完整结构绑定题卡，先保存原稿计划与已准备的预览，再发布 `local_draft` / `ai_metadata`。题干、原版答案、公式和配图来自本地识图稿；AI 只返回题型、难度和教材分类，不能返回题干/答案/图片或改写来源。`source_basis=first_pass_transcription`、`source_preserved=true` 只表示复用首次机器稿，不等于已核对原 PDF 数学。`pdf_draft_metadata` 对真实不可靠或目录外的分类保留独立 `classification_review`，分类回复使用严格的整数短行（题卡序号、题型码、难度码、当前教材真实路径码），只在本地恢复完整标签字段；题干和上下文不截断。默认小卷单请求，大卷至少32张待分类卡且题干/上下文合计不少于12000字符时按完整题卡长度均衡为两组、每组至少6题；共享全局/同供应商最多2个文字名额。小卷最多1次首请求和1次局部修补，大卷最多2次并发首请求和1次全卷共享局部修补（最多3个真实POST）；成功组立即逐卡缓存，失败只补未完成ID，不重发成功组。短行传输升级保留旧合法逐卡标签缓存，原始回包仍按实际payload严格隔离；Qwen思考关闭，其他模型的显式推理预算不因短行压缩。失败仍交付全部本地题卡供手工补分类、微调并入库；禁止自动回退到整卷题文生成、来源块重建或自动修正正文。只有可能属于题目的未归属范围标为 partial 并保留逐页编辑；封面、行政说明、答案标题和附录原样保存，不冒充缺题。分类缓存按实际分类输入的题干与上下文、稳定题卡/文档身份、教材、有效供应商/模型/提示协议绑定；只有由冻结来源范围逐字重建的原解才进入同次分类输入，并明确首次转录不等于已核对原PDF。已提供原解变化须失效对应卡缓存，未提供给分类的原答或来源疑点变化不自行失效标签；旧仅题干缓存不能冒充新原解上下文结果。C题稿仅题干边界阻塞分类，原答案待分配不阻止独立标签建议；旧v1保持原保守入口。旧单卡签名仅从有界、哈希校验的原预览重建，须精确命中旧标签并证明新旧分类输入相同后派生迁移回执，不伪造原始回包匹配；新增或真正改变的题干单独请求。完整原始响应仍按真实请求严格复用；缓存保存失败不能追加付费重试，不存凭据。`pdf_draft_metadata.calls/new_calls` 只计本次真实分类HTTP，命中为0；首次识图、分类和旧拆题调用分开展示。可选原页核验明确传 `allow_repair=False`，只保留核验记录和具体疑点，不改写本地题文。专项为 `tests/test_pdf_local_draft.py`、`tests/test_pdf_draft_metadata.py`、`tests/test_pdf_local_draft_frontend.py` 和隔离浏览器 `tests/test_pdf_local_draft_browser.py`。

<!-- S5 id=222 source=AGENTS.md L276 owner=ingestion action=检 type=脚本化 -->
### L276 · 脚本化

- **历史拆题工程与外层缓存兼容**：`qsmith.document_project_parse` 保留按原 PDF SHA、逐页正文与顺序、教材快照、资产字节及算法/提示/校验版本绑定的 accepted 缓存；已有完整旧结果优先复用以保护人工稿，不重新生成正文。`pdf_legacy_parse`、混合拆题与完整上下文并发模块继续保留既有协议、原答/配图/公式检查及回归，供历史结果和非新工程链路兼容，不作为新本地题稿整理或分类失败后的付费回退。`diagnostics.pdf_project_legacy_parse.new_calls` 与 `executor_calls` 分别表示真实新文字请求和执行器次数；缓存中的历史 `pdf_parallel_split.calls` 不可当成本次请求。打开工程只恢复；普通同输入重开不发模型。专项保留 `tests/test_document_project_identity.py`、`tests/test_document_project_parse.py`、`tests/test_pdf_legacy_parse.py`、`tests/test_pdf_project_result_frontend.py` 与 `tests/test_pdf_project_result_browser.py`。

<!-- S5 id=245 source=AGENTS.md L299 owner=ingestion action=检 type=脚本化 -->
### L299 · 脚本化

- **整卷拆题超时与PDF重试**：`qsmith.paper_parse.PAPER_SPLIT_TIMEOUT_SECONDS` 统一PDF/Word内部拆题及TeX/手工LaTeX入口的单次HTTP超时为1800秒。PDF逐页提取完成后的整卷文字拆题显式启用最多2次实际POST，重试复用完全相同的已提取/公式锁定输入，不重复识页或定位配图；取消、任务移除、配置/永久HTTP错误及内容过滤不重试，瞬态错误与无效/截断输出可重试1次。禁用底层连接重试和HTTP重定向，限流等待沿用有界取消检查；已接受完整拆题结果后的来源后处理失败不再次请求。`diagnostics.pdf_splitting`单独记录实际尝试、超时、重试与可得用量，不计入`pdf_vision`逐页统计；只有成功尝试的完成诊断可推进正文处理。拆题前可保留总量不超过500000字符的输入诊断缓存，失败保留完整原页来源字段；此缓存不代表支持跨任务或重启后续跑，前端重新开始仍会创建新任务。Word/TeX仅统一超时，保持原有不自动重试行为。PDF和Word后续原页疑点核验、修正及独立复核统一读取同一1800秒常量；共享修正助手默认使用该常量并仍接受调用方超时，不增加Word自动重试或调用额度。轮询、取消检查、并发名额等待、任务租期和启动诊断不使用模型超时。专项 `tests/test_pdf_retry_flow.py`、`tests/test_import_integrity_flow.py`、`tests/test_pdf_layout_frontend.py`、`tests/test_docx_source_verify.py`、`tests/test_source_review_repair_flow.py`。

<!-- S5 id=314 source=AGENTS.md L371 owner=ingestion action=检 type=脚本化 -->
### L371 · 脚本化

- **拆卷响应诊断**：`qsmith.paper_parse` 统一校验非空题目列表、题干与答案类型，并记录完成原因、输出字符数和数字用量字段；即使 JSON 完整，`finish_reason=length` 等截断返回仍须明确拒绝。可选 `source` 非字符串时留空以回退文档标题，`referenced_images` 仅接受非空字符串并按序去重，不猜测对象或数字中的路径；异常元数据不能导致完整题文与正文图片整卷丢失，正文/公式/图片的来源核对不放宽。诊断分别显示编号恢复、原文核对和待核对数量，不声称公式总数一致即可保证题目位置正确；除上述PDF显式有界重试外，不自动追加付费重试；普通日志不落模型原始回复或凭据。
