# qsmith.ingestion.word 契约

## 导出

本包公开模块为 `doc_convert`、`docx_helper`、`docx_source_assets`、`docx_source_evidence`、`docx_source_scopes`、`docx_source_verify`、`eq_field_helper`、`mathml_helper`、`mtef_helper`、`omml_helper`、`source_hybrid_request`、`source_metadata`、`source_metadata_request`、`word_classification_scope`、`word_hybrid_plan`、`word_hybrid_request`、`word_source_dependencies`。

## DOCX 拆分与公式

- `doc_convert` 只在明确调用转换时使用隔离临时目录，强制禁用宏并只读打开旧版 `.doc` 转为无宏 `.docx`；不修改原文件、不将客户端文件名拼入系统路径、不在 import 时启动外部进程。

- `extract_docx_markdown` 必须先做 ZIP/路径/大小/符号链接/外部关系安全校验，再按原文档结构提取段落、表格、编号、文本框、公式和图片；保留来源文本、图片锚点和诊断。不得执行宏、外部链接、Word 或任意子进程。
- 原生 OMML 通过 `omml_helper` 做结构转换；MathML 通过 `mathml_helper`；MathType OLE 优先 `mtef_helper`。无法安全解码的公式保留可核对的预览图/原文并标记复核，不得猜测公式内容或把失败静默当作成功。
- 旧 EQ 域通过 `eq_field_helper` 做本地结构转换，指令长度和嵌套深度分别由 `MAX_EQ_FIELD_CHARS`、`MAX_EQ_DEPTH` 限定。成功计入 `equation_fields_converted`。未知开关、非法字形、残缺边界或超限时保留可见缓存与有界原指令证据，计入 `equation_fields_unsupported`、`native_missing_glyphs` 和 `review_required`。
- `mtef_helper` 的 OLE 解析、MTEF 字符/数据表/边界处理和失败类型保持迁移前行为；`omml_helper` 的私有字符规整、线性边界和 LaTeX 输出保持迁移前行为。
- `docx_source_assets` 只记录能证明为空白的小栅格资产；不得把普通图片、用户上传或缺失文件伪造成空资产。
- Word 教师版拆题 JSON 使用可空整数 `source_number` 和字符串 `section_path` 记录题号与区块；落库前由 `word_structure.apply_teacher_structure` 拼入 `source`，不新增数据库列。
- `章节导学`、`情境导入`、`微思考`、`方法总结`、`实验探究`、`素养目标` 不生成题目；`易错辨析` 中的判断题组和讨论小问保留；`知识点填空` 合并为一条 `fill_in_blank`。真实选择题、填空题、解答题和求合力/求大小推导题按原题号保留。
- 本地来源与模型字段冲突时以本地题号/区块为准，并写入 `source_number_conflicts`、`section_path_conflicts`。拆题结果未覆盖明显题目段时写入 `uncovered_source_segments`。
- `reconcile_visible_math` 对来源题段内唯一完整 ID 独立认证；题干身份明显不符时该题所有 `by_id` 降级为 missing。缺失锁写入 `source_review.formula_lock_review`，可见原因写入 `source_review.reasons`，并在 `math_lock_review` 记录 `created/restored/missing/by_id/by_content`；外层仍由 advisory 标记，不阻断导入。

## 来源证据与复核

- `docx_source_evidence` 只读取未修改的私有 DOCX 副本，在隔离 LibreOffice profile 中渲染有界页 PNG；不得读取外部资源、调用模型、改写源文件或用提取后的 Markdown 冒充原始页。body-only 签名路径必须继续校验源字节、页面与输出哈希。
- `docx_source_scopes` 的 `verify_source_review_evidence` 只有在私有 HMAC 证明、源 SHA、诊断 SHA、资产和可选源文档 SHA 全部匹配时才可返回 `ready`；任何不匹配返回 `uncertain` 和原因，不得清除全局诊断或签认题目独立。该函数在模块导入时注册到共享 verifier 表。
- `docx_source_verify` 的检索/视觉复核只能提议来源；必须取得完整视觉裁决并绑定源字节、页面和未变输出才可释放题目。传输失败不自动重试；修正稿采纳前必须重新取得视觉裁决。

## 元数据、混合请求与分类范围

- `source_metadata` 只在本地来源证明成立时准备/应用元数据；先校验冻结来源、题目分组、填空题结构、消息预算和知识点目录，再允许模型响应进入应用路径。来源不一致、身份不匹配或预算越界必须明确失败，不得回退到猜测元数据。
- `source_metadata_request` 只执行一次有界请求；永久 HTTP 错误抛出专用异常，普通失败不得伪造响应或自动无限重试。
- `source_hybrid_request`、`word_hybrid_plan`、`word_hybrid_request` 保持现有来源分组、风险边界和结果/错误类型；提示词可增加本地来源字段，但不得放宽身份校验。不得把未绑定风险的范围送入混合请求，也不得因重试重置提取诊断。
- `word_classification_scope` 只限制活动教材阶段的分类候选；不得据此外推题目内容已核验。
- `word_source_dependencies` 只使用唯一、明确的题号建立保守依赖；歧义不得猜测目标，不得修改来源文本或题目字典。

## 依赖方向与导入

- 允许方向：`word` → 共享 `qsmith.ingestion` → `ai` / `storage` / `tasks` / `pdf` 只读边界；Word 不导入 `qsmith.ingestion.image`，不导入`main`、`agent_api` 或 `scripts`。
- `docx_helper` 直接导入 `qsmith.ingestion.word.mathml_helper`；`docx_source_scopes` 只向共享层注册 verifier，共享层不反向导入本包。
- `source_metadata` 对 `qsmith.ingestion.pdf.pdf_source_metadata`、`qsmith.rendering.paper_helper` 的依赖保持既有行为。
- 不在 import 时启动服务、初始化数据库、运行 Word/LibreOffice/Pandoc、读取正式上传或调用付费模型。

## 契约

<!-- S5 id=279 source=AGENTS.md L336 owner=ingestion/word action=迁 type=契约 -->
### L336 · 契约

- **可信原生题段的云端元数据路径**：`qsmith.ingestion.word.source_metadata` 仅由 Word 任务内部的原生提取诊断与完整、无歧义来源分段签发不可序列化的任务内来源证书，绑定源 SHA 和完整题段快照；API 布尔值、模型 `page_complete` 或样本的可靠性不能认证整卷。没有原生疑点、题干/答案归属唯一、全部来源范围完整且选择题结构无歧义时，可本地保留题文、公式、图片及原版答案，由既有拆题模型只返回完整 ID 对应的题型/章节/难度。共享条件、未知标题/图片、重号、残缺原式、非标准选项及不明确答案保持原整卷路径，不拿小样可用宣称整卷可用。

<!-- S5 id=285 source=AGENTS.md L342 owner=ingestion/word action=迁 type=契约 -->
### L342 · 契约

- **Word完整题组混合路径**：原任务可由`qsmith.ingestion.word.docx_source_scopes`按原XML顶层块的诊断增量生成私有范围证据，完整计入去重警告对应的counter、相邻图号及全部资产字节；跨段规范化只合并可逐字重建的相邻原子窗口，不能把其origins拆成可靠子窗。未知前置/空输出/归位外风险、浮表、不完整图锚或源/资产变化不得认证局部。Word页码不作为拆组边界。`word_hybrid_plan`签任务ID/generation、原源SHA、所有完整题干和唯一原答范围及上下文的私有HMAC；跨题依赖闭包和所有风险相交题一起走旧拆题，连续独立可靠题聚合走元数据，最多32组，复用文字不足256字符时保留原路径。这些字符策略不冒充实测token。

<!-- S5 id=286 source=AGENTS.md L343 owner=ingestion/word action=迁 type=契约 -->
### L343 · 契约

- **Word混合收益门槛**：正式任务和PDF一致，已认证的完整题干/原答源范围字符须占全部题目源范围至少50%；题头及共享说明不计入分母，不能按题数替代。比例不足在模型POST前走原整卷路径，整份可靠元数据路径不受此门槛影响。`reuse_policy`比例及`is_token_measurement=false`纳入私有计划签名，取消、源/资产变化与最多一次补请求的边界不变。现有14份样本中的5份混合复用占比74%至97%，该保护策略不改变已验证的7整份/5混合/2原路径分流；比例不等于保证节省token。

<!-- S5 id=293 source=AGENTS.md L350 owner=ingestion/word action=迁 type=契约 -->
### L350 · 契约

- **MathType 制表位与降级边界**：MTEF 的 `LINE` / `PILE` 内嵌制表位按“数量 + 类型/偏移”读取，不额外消费独立 `RULER` 的记录标记；独立 `RULER` 仍按记录类型 7 处理。二进制结构失败时禁止剥离控制字节后拼接可打印字符冒充公式；兼容模式只接受头部之后明确的旧式纯文本体，其余保留原公式预览并标记待核对。

<!-- S5 id=301 source=AGENTS.md L358 owner=ingestion/word action=迁 type=契约 -->
### L358 · 契约

- **Word 标点与空白比较边界**：新增裸数学比较可识别全半角标点及 `\leqslant` / `\geqslant` 等明确字面编码，但不能删除变量、数字列表、集合或区间的分隔符。正文逗号只兼容“满足，原锁公式”的冗余分隔，以及闭合区间后、空行接明确推理新段的句末变体；公式内部和未闭合的裸数学分组不得借中文文字忽略逗号。紧接 choices/A选项的纯空答题括号可将空白命令单独包成数学片段（如 `（ $\quad$ ）`），非空括号、正文与选项内的数学内容仍保护。Unicode 空白经 `strip()` 后可能为空，比较器必须先判空，保留数字原子的边界，不得因不换行空格或全角空格使整份拆卷异常退出。

<!-- S5 id=306 source=AGENTS.md L363 owner=ingestion/word action=迁 type=契约 -->
### L363 · 契约

- **拆卷来源说明与用户导入权**：来源比较属于诊断，不再作为选择/导入权限。PDF、Word、TeX 均由 `qsmith.ingestion.import_review.make_source_review_advisory` 在最终输出时标记 `blocking=false`、`disposition=advisory`；`required`及原reasons/证据保留其“尚未自动确认”含义，不改为已通过。前端对新旧任务统一取消人工确认checkbox和来源门槛，所有未保存题可默认选择、全选、单题或批量导入；汇总和题卡说明默认折叠，不显示满屏黄色未确认框，明确未归位配图数量仍可简短显示。正文非空、分类、查重快照、请求竞态、资产安全及截断输出等原有验证保持。自动补答仍只在用户勾选原有独立开关后执行，未勾选不得调用；来源说明不再拦截用户已选择的批量或单题AI生成。任何非空原版答案继续保留，编辑/切题期间旧响应不得覆盖当前内容。Word/TeX原答案仍先做来源比较再去除 `[EXTRACTED_ORIGINAL]` 标记，未标来源的非空答案保留为未确认候选，不清空、不冒充原版。模型不得自行提供可信source_review。

<!-- S5 id=316 source=AGENTS.md L374 owner=ingestion/word action=迁 type=契约 -->
### L374 · 契约

- **题目式编号与元信息归属**：原文核对同时支持 `题目 1：`、`题目 **1**：`、数字单独强调及 Markdown 标题包装，不把裸 `1:2` 比例、时间、数学环境或代码中的标签切成题目。整段仅为“待补充”的显式题号占位进入普通说明；含公式、图片、答案或评析的段落不得忽略。题号后题型标签只有与 `question_type` 精确一致才可从比较副本中遮蔽；出处前缀须有年份分隔、学校/年级/考试结构且与 `source` 精确相同，数学条件/量词不得借元信息消失。正文、答案和评析归属与偏移均须保留。
