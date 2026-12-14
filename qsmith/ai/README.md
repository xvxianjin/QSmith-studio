# qsmith.ai

AI 域：供应商配置解析、AI HTTP 传输、结构化输出解析、有界 SSE、通用提示词装配、单题分类、知识点标注与 TikZ 几何辅助。B6 把原来位于 `qsmith/` 顶层的 17 个模块迁到这里；`classification_policy` 是 B6 同时纳入包内的分类质量策略模块；后续收口又把原 `qsmith/prompts_business.py` 业务提示层移入本包。旧顶层路径继续提供显式 re-export shim。

本包不是“全部纯机制”的同质目录：`ai_providers`、`ai_http`、`ai_json`、`ai_stream`、`prompts` 是机制层；`ai_classification`、`ai_knowledge_points` 及 `knowledge_*` 是 AI 业务支撑模块，会读取题目、知识点目录或图片证据；`prompts_business` 是业务提示文本层，与机制层同属本包，但不冒充纯机制。分类、解答、选题、PDF/OCR/TikZ 等任务提示文本在 `qsmith/ai/prompts_business.py`，`ai/prompts.py` 只保留不包含领域文本的通用装配函数。

## 职责

- `ai_providers.py`：解析文本/OCR/绘图供应商、`provider/model[/effort]`、模型与 reasoning effort，校验图像/流式能力，并只向请求 payload 注入 thinking、reasoning effort 与结构化输出参数；不发起 HTTP。
- `ai_http.py`：共享 `requests` 传输、连接重试、错误包装、Bearer 头和 chat-completions 提交；不解析业务模型配置。
- `request_records.py`：保存不含题文和密钥的有界 AI 请求生命周期记录，供任务诊断和状态展示使用。
- `ai_json.py`：AI 返回文本的 markdown 围栏剥离、JSON 信封提取、字符串修复、填空题命令保护、小问双换行规范化与严格 `json.loads`；不访问网络。
- `ai_stream.py`：带读取者名额、总截止时间、事件大小和总字符上限的 SSE 接收；不决定供应商。
- `prompts.py`：仅通用提示词装配助手（空段过滤、换行/首尾空白规范化）；不包含领域提示文本、模型调用或 I/O。分类、解答、选题、PDF/OCR、导入、TikZ 等业务提示文本在 `prompts_business.py`。
- `prompts_business.py`：保留迁移前的任务提示常量与纯构造器，是业务提示层；只拼接既有提示文本，不新增规则、不调用模型/网络、不读写文件。调用方使用 `qsmith.ai.prompts_business`。
- `ai_classification.py`：单题分类的只读输入、图片发送清单、严格响应解析和知识点目标提取；请求与持久化由业务调用方执行。
- `ai_knowledge_points.py`：从数据库读取题库知识点目录，构造紧凑提示，校验点码/角色/逐字证据，生成保守建议。
- `knowledge_annotation_guidance.py`、`knowledge_annotation_targets.py`、`knowledge_image_evidence.py`、`knowledge_prompt_profiles.py`、`knowledge_solution_context.py`：知识点标注的提示指导、小问锚点、覆盖诊断、图片证据校验、提示档位和答案/解析语境判断。
- `classification_policy.py`：`quick`/`precise` 分类质量档位、输出预算和思考开关；默认 `quick`。
- `tikz_circle_review.py`、`tikz_geometry.py`、`tikz_geometry_protocol.py`、`tikz_label_layout.py`、`tikz_spatial.py`：TikZ 几何协议、空间解析、圆/标签审查与渲染辅助；不调用 AI。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.ai.ai_providers` | `parse_model_and_effort`, `resolve_text_provider`, `resolve_ocr_provider`, `resolve_ocr_fallbacks`, `resolve_draw_provider`, `apply_model_thinking_policy`, `apply_structured_output_policy` | 供应商/模型解析与请求策略 |
| `qsmith.ai.ai_http` | `robust_request_post`, `robust_request_get`, `post_chat_completion`, `build_bearer_headers` | AI HTTP 传输 |
| `qsmith.ai.request_records` | `AIRequestLedger`, `AI_REQUEST_LEDGER` | 安全的 AI 请求生命周期记录 |
| `qsmith.ai.ai_json` | `parse_ai_json`, `normalize_subquestions_double_newlines`, `realign_missing_images_to_questions` | 结构化 JSON 防御性解析 |
| `qsmith.ai.ai_stream` | `reserve_stream_attempts`, `receive_completion`, `SSECompletion` | 有界 SSE 接收 |
| `qsmith.ai.prompts` | `join_prompt_sections`, `normalize_prompt_text` | 通用提示词文本装配 |
| `qsmith.ai.prompts_business` | `build_classification_system_prompt`, `build_ai_solve_prompts`, `build_paper_selection_prompts` | 业务提示文本/构造器（业务层，不是机制层） |
| `qsmith.ai.ai_classification` | `build_classification_user_message`, `parse_classification_response`, `classification_supports_images` | 单题分类输入/响应 |
| `qsmith.ai.ai_knowledge_points` | `load_ai_knowledge_catalog`, `bind_ai_knowledge_catalog`, `build_ai_knowledge_prompt`, `annotate_ai_knowledge_points` | 知识点目录与保守标注 |
| `qsmith.ai.knowledge_annotation_targets` | `extract_knowledge_annotation_targets`, `validate_target_evidence`, `diagnose_knowledge_target_coverage` | 小问锚点与覆盖诊断 |
| `qsmith.ai.knowledge_image_evidence` | `ImageEvidenceManifest`, `validate_image_step` | 图片证据校验 |
| `qsmith.ai.knowledge_prompt_profiles` | `build_conservative_knowledge_prompt`, `build_conservative_classification_prompt` | 紧凑提示档位 |
| `qsmith.ai.classification_policy` | `resolve_classification_policy`, `public_classification_policy` | 分类质量档位 |
| `qsmith.ai.tikz_geometry` | `render_geometry_reply` | TikZ 几何回复渲染 |
| `qsmith.ai.tikz_circle_review` | `circumcircles`, `review_compiled_circles` | 圆/外接圆审查 |
| `qsmith.ai.tikz_label_layout` | `review_compiled_labels` | 标签布局审查 |
| `qsmith.ai.tikz_spatial` | `render_spatial_plan`, `spatial_geometry_prompt_applicable` | 空间几何辅助 |

`ai/__init__.py` 只声明包，不集中重导出模块，避免 import 时带入 SQLAlchemy、requests 或数据库依赖。

## 依赖

- 机制层 `ai_providers`、`ai_http`、`ai_json`、`ai_stream`、`prompts` 只依赖标准库及 `requests`；不导入 `main`、FastAPI 路由、`scripts` 或业务编排模块。
- `ai_classification` 只读依赖 `storage.asset_security`、`runtime.ai_timeouts`/`processing_limits`、`paths`、`pdf_vision_request`、`questions.source_review_results` 及本包证据模块；不启动 HTTP 请求。
- `ai_knowledge_points` 通过 `storage.database` 读取知识点目录，依赖 `questions.content_locks` 的只读锁恢复接口；不写数据库。
- `knowledge_annotation_targets` 依赖 `questions.content_locks`、`questions.fillin_placeholders`、`rendering.markdown_tables`、`storage.question_assets`；`knowledge_image_evidence`/`knowledge_solution_context` 依赖 `storage.question_assets`/`asset_security`；均为只读文本/资产辅助。
- `prompts` 只依赖标准库，无业务导入；`prompts_business` 同属本包但为业务提示层，依赖 `questions.source_review_focus`、`pdf_symbol_risks` 与本包 TikZ 模块；机制层不导入它，避免把业务提示文本带入通用装配路径。
- 依赖方向保持“应用/业务 → ai → storage/runtime/questions/rendering/paths（只读）”；`ai` 不导入 `main`、`agent_api`、`scripts` 或旧兼容 shim。函数内对 `questions.content_locks`、`storage.database` 等有懒导入，模块顶层导入图无环。
- 本包不在 import 时启动服务、初始化/迁移数据库、读取当前工作目录或调用真实付费模型。

## 验证

B6 测试仍按仓库现状平铺在 `tests/`；`文件归属.json` 的 `tests/ai` 是登记归属，没有在本批新建测试目录。迁移后在独立源码副本运行：

```text
python -m pytest tests/test_ai_classification_flow.py tests/test_ai_http.py \
  tests/test_ai_json.py tests/test_ai_knowledge_evidence_locks.py \
  tests/test_ai_knowledge_points.py tests/test_ai_providers.py \
  tests/test_ai_stream.py tests/test_ai_thinking_policy.py tests/test_ai_timeouts.py \
  tests/test_knowledge_annotation_*.py tests/test_knowledge_image_evidence.py \
  tests/test_knowledge_prompt_profiles.py tests/test_knowledge_solution_context.py \
  tests/test_tikz_*.py tests/test_architecture.py -q
python -m scripts.governance.check all
```

重点核对供应商解析与 effort 提取、请求参数注入、结构化 JSON 边界、流式名额/截止时间、分类响应封装、知识点逐字证据和 TikZ 协议；不调用真实付费模型。完整基线对照、隔离冒烟和证据哈希记录在 `.工作区/项目治理/B6/`。

## B6 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现；17 个 shim 均带 `__all__`，导出符号与对应 canonical 是同一批对象。`classification_policy` 的旧 shim 也保留。`prompts` 因拆分，旧 `qsmith.prompts` shim 聚合 `qsmith.ai.prompts_business` 的业务符号；`qsmith.ai.prompts` 只保留通用装配助手。原平铺 `qsmith/prompts_business.py` 已移入本包，不再保留平铺实现或 shim。除 `pdf_figures`、`pdf_page_vision`、`pdf_region_vision`、`pdf_source_verify` 四个按上游字节哈希冻结的 PDF 模块外，生产代码、`main.py`、`scripts/` 和测试已改为 canonical 导入；这四个模块保留旧路径导入，以维持 `test_pdf_original_cloud_flow.py` 的冻结字节（清单见 `.工作区/项目治理/B6/registry/frozen-exceptions.json`）。其余旧路径只供外部兼容，逐文件调用方和导出清单见 `.工作区/项目治理/B6/registry/shims.md` 与 `shims.json`。

| 旧路径 | 新实现 | 导出符号 | 迁移前调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/ai_classification.py` | `qsmith/ai/ai_classification.py` | 27 | 3 个文件（测试 2 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/ai_http.py` | `qsmith/ai/ai_http.py` | 11 | 13 个文件（测试 3 个） | 同上 |
| `qsmith/ai_json.py` | `qsmith/ai/ai_json.py` | 14 | 14 个文件（测试 4 个） | 同上 |
| `qsmith/ai_knowledge_points.py` | `qsmith/ai/ai_knowledge_points.py` | 16 | 18 个文件（测试 11 个） | 同上 |
| `qsmith/ai_providers.py` | `qsmith/ai/ai_providers.py` | 35 | 48 个文件（测试 30 个） | 同上 |
| `qsmith/ai_stream.py` | `qsmith/ai/ai_stream.py` | 16 | 3 个文件（测试 2 个） | 同上 |
| `qsmith/knowledge_annotation_guidance.py` | `qsmith/ai/knowledge_annotation_guidance.py` | 11 | 3 个文件（测试 1 个） | 同上 |
| `qsmith/knowledge_annotation_targets.py` | `qsmith/ai/knowledge_annotation_targets.py` | 38 | 5 个文件（测试 2 个） | 同上 |
| `qsmith/knowledge_image_evidence.py` | `qsmith/ai/knowledge_image_evidence.py` | 21 | 3 个文件（测试 1 个） | 同上 |
| `qsmith/knowledge_prompt_profiles.py` | `qsmith/ai/knowledge_prompt_profiles.py` | 16 | 2 个文件（测试 0 个） | 同上 |
| `qsmith/knowledge_solution_context.py` | `qsmith/ai/knowledge_solution_context.py` | 30 | 4 个文件（测试 1 个） | 同上 |
| `qsmith/prompts.py` | `qsmith/ai/prompts_business.py`（业务文本）+ `qsmith/ai/prompts.py`（通用装配） | 36 | 27 个文件（测试 20 个） | 同上 |
| `qsmith/tikz_circle_review.py` | `qsmith/ai/tikz_circle_review.py` | 18 | 4 个文件（测试 1 个） | 同上 |
| `qsmith/tikz_geometry.py` | `qsmith/ai/tikz_geometry.py` | 40 | 4 个文件（测试 3 个） | 同上 |
| `qsmith/tikz_geometry_protocol.py` | `qsmith/ai/tikz_geometry_protocol.py` | 14 | 3 个文件（测试 0 个） | 同上 |
| `qsmith/tikz_label_layout.py` | `qsmith/ai/tikz_label_layout.py` | 18 | 2 个文件（测试 0 个） | 同上 |
| `qsmith/tikz_spatial.py` | `qsmith/ai/tikz_spatial.py` | 70 | 4 个文件（测试 1 个） | 同上 |

退出条件统一为：B10 最终验收后由主 Agent 裁定删除；删除前全仓搜索旧导入、monkeypatch 字符串、发布树路径和隐私边界，并按批次单独执行，不把 shim 删除混入普通功能改动。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=84 source=AGENTS.md L126 owner=ai action=证 type=历史证据 -->
### L126 · 历史证据

  - **知识点标注流程与提示约束（2026-10-25）**：单题响应以`placement_valid`独立表示教材定位可用性，册章失败仍返回已校验知识点和分类诊断；前端可“只应用知识点”并等待正常保存，不改教材和题型。已有同码标注的全部字段保留，主辅/依据差异仅提示，不自动复标或移除历史点。保存缺分类转AI必须先释放保存锁，再检查原会话、字段、版本和点修订；全部应用的延迟保存同样受过期保护。`qsmith.ai_classification`复用严格完整JSON解析，拒绝重复键/非JSON常量/截断结果，记录不含题文的用量与耗时；附图只使用`ai_providers.supports_classification_images`已明确认可的身份及安全上传路径，最多4张、每张输入/规范化输出4MiB，不下载外链、不恢复缺失文件、不改原图；中转B仅另放行已实测接收相同图像的精确`gemini-3.8-flash-high`身份，其他未知中转型号仍按文字处理。单题分类统一读取普通AI等待策略（默认900秒），读取超时不自动重发；其余情况明确图像不可见。全文、可靠来源和混合请求贯穿请求时冻结目录，公式锁恢复后才校验证据；Word先按冻结原文验引用，再仅对唯一位置通过哨兵全文重放证明规范化后的引文，不能模糊匹配或借程序追加标记作证。Prompt逐小问识别并合并点码，同一目标具体点优先、避免宽窄重复，区别直接目标与实际辅助方法；无解析/评析不推测辅助方法，理由非空；有效理由超过1000字符时保留去除前置空白后最多1000字符的连续原文，并在diagnostics.adjusted_items记录原长度和SHA256；空、非法类型或含NUL的理由仍拒绝。可选`scope`非短有效字符串时仅忽略该字段并警告，不丢弃编码/角色/证据均有效的建议；调整诊断只在实际采用或合并后记入，重入计数和警告保持稳定。`knowledge_point_diagnostics`区分缺字段、主动弃权、格式错误、校验拒绝和目录不可用，旧PDF四列/缺字段只作批次诊断、不清除题卡现有点。所有变化只作用于今后主动分类，不迁移已有题目标注。新增专项`tests/test_ai_classification_flow.py`、`tests/test_source_metadata_knowledge.py`、`tests/test_ai_knowledge_points_actions_frontend.py`及隔离桌面/375px浏览器`tests/test_ai_knowledge_points_actions_browser.py`；原PDF冻结协议仅放行已审阅的目录快照和小节字段命名增量，其余题文/OCR/并发基线继续校验。

<!-- S5 id=106 source=AGENTS.md L149 owner=ai action=证 type=历史证据 -->
### L149 · 历史证据

- **分式样式规范**：OCR、AI 解答与拆卷共用 `qsmith.prompts.FRACTION_STYLE_RULE`，新生成的主体分式使用 `\dfrac`，上下标与分子/分母内层小分式使用 `\frac`，锁定公式必须逐字保留。题干及答案编辑框提供“规范分式”，通过 `POST /api/format/fractions` 调用 `qsmith.fraction_style.normalize_fraction_style`；只处理明确数学环境中的标准分式，将已注册的 `\eu` / `\upe` / `\iu` / `\upi` 作为无参数常数原子识别（包括不带花括号的分式及上下标参数），常数命令原样保留；保护代码、TikZ、文本宏、公式锁及显式 `\tfrac` / `\cfrac`，未知命令、不完整或不确定结构原样保留。专项为 `tests/test_fraction_style.py`、`tests/test_fraction_editor.py` 和 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_fraction_browser.py`。编辑器操作只改变当前内容并触发预览/Dirty，随正常保存写库，默认不批量迁移历史题；请求期间编辑或切题后拒绝旧响应，不重置保存基线。用户另行明确授权的本机批次须冻结完整原值、图片和精确提案，经完整备份及隔离演练后在运行锁内单事务应用；现有知识点原文证据只按整字段实际排版编辑的位置映射同步，不独立规范截断片段，不更改主辅、状态或依据。隐藏来源注释、图片和 TikZ 保真，查重按正常函数复核，仅更新实际变化的持久字段。

<!-- S5 id=170 source=AGENTS.md L221 owner=ai action=证 type=历史证据 -->
### L221 · 历史证据

- **AI 智能拆卷 (`/api/ai/parse-paper`) 与两阶段解答**：阶段一完成切片、分类与提取；解析格式统一经 `qsmith.ai_json.parse_ai_json` 处理。合法 JSON 中的单反斜杠完整 `\fillin` 须在解码前保留为命令，避免被 `\f` 解码成换页符；不得因此对所有合法 JSON 提前执行通用 LaTeX 修复或改写正常换行/制表转义。历史 U+000C 加 `illin` 仅在来源比较副本中按同一填空排版命令处理，原始证据与数学公式不改写。勾选自动生成解答时，阶段二由前端并发队列（上限 3）调用 `/api/ai/solve` 推导无答案题目。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=83 source=AGENTS.md L125 owner=ai action=检 type=脚本化 -->
### L125 · 脚本化

  - **同请求AI知识点分类**：单题`POST /api/ai/classify`复用现有分类模型，接收题干及可选解析、评析，同时返回教材位置、粗题型和`knowledge_points`；编辑器即使定位完整也可主动触发。AI试卷导入的全文拆题、Word可靠来源/混合元数据和PDF本地题卡分类在各自既有请求内携带同一稳定知识点目录，不逐题追加分类请求。知识点与教材定位相互独立，按直接考查目标区分`main`和`auxiliary`，不因一种可替代解法就把方法列为主点；禁止自造点码、篡改题文或宣称教师复核。共享`qsmith.ai_knowledge_points`从当前数据库读取包含自定义点的完整紧凑目录，校验点码、角色和逐字依据，程序生成AI来源；公式锁恢复时仅把当前题目/字段实际归属的可信ID同步恢复到知识点依据副本，未知ID或跨题引用继续拒绝，不能采信模型标签内改写的公式；可选知识点错误仅给出提示并保留可用结果，不能因此重拆题文或触发付费回退。保存及导入卡片保留已有标注，新点可调主辅、移除和查看依据；回包绑定编辑会话/版本/题文/知识点修订，导入快照、工程修订和晚到元数据合并必须同步携带点码。PDF缓存绑定目录快照与新协议，防止复用旧缓存漏掉知识点。历史`suggested`无需批量改写数据库，正常展示、题库/组卷/AI选题/分享筛选和AI只读导出均视为可用标注。专项为`tests/test_ai_knowledge_points.py`、`tests/test_pdf_draft_knowledge_points.py`、`tests/test_ai_knowledge_points_frontend.py`及`MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_ai_knowledge_points_browser.py`，验证同次请求、严格编码/逐字依据、默认筛选和单题/导入保存；不得向正式题库写测试题。

<!-- S5 id=122 source=AGENTS.md L167 owner=ai action=检 type=脚本化 -->
### L167 · 脚本化

- **分类图片解析与质量档（2026-10-25）**：单题原有一次分类请求附程序生成的image_manifest，逐图image_inputs说明是否发送及模型能力、数量、文件或大小等未提供原因；清单私有绑定原题三字段摘要、原始文件SHA、实际发送规范化像素SHA和原字段图片引用，JSON副本不能构成可信证明。point可选image_evidence含image_id/sha256/transcription/step_quote；只接受本次真正发送且属于原解/评析的图，采用前重读原文件校验，步骤引文须逐字来自有界模型OCR转录并通过实际步骤判据。题干图、纯最终值（包括“解得/可得”前缀）、假设/替代方法、未知图、跨题/跨字段或改变图像均拒绝；不新增默认独立OCR请求。持久化仍用原evidence_source枚举，evidence为原字段完整图片引用，reason注明“图片解析转录，未经独立核验”及步骤引文，临时证明只留本次诊断，不冒充数据库原有文字或数学认证。分享导入仅对原本逐字属于原解/评析、含实际图片引用的依据，按同一已确定资产映射同步导入副本引文；改后须仍逐字对应新字段，裸路径、代码、非图及旧非字符串元数据保留。`classification_policy`提供quick/precise，默认quick；设置可保存分类质量，旧客户端缺参保留原值，单题API可显式quality覆盖。默认输出预算4096/8192，已验证协议按显式档位控制思考，未知渠道不猜参数；实际生效参数随诊断返回。不自动改模型或历史标注，真实效果与耗时需独立对照。专项`tests/test_knowledge_complex_targets.py`、`tests/test_knowledge_image_evidence.py`、`tests/test_processing_policy_flow.py`及分类设置隔离浏览器。

<!-- S5 id=142 source=AGENTS.md L189 owner=ai action=检 type=脚本化 -->
### L189 · 脚本化

  - **本机分类提案**：只适用于未发布的内部工具。输入必须经父任务审阅并明确批准，题干与解析/图片证据哈希按固定序列化协议绑定；未批准或有不确定性的项目不得混入应用。服务正常关闭后，持运行锁、完整备份及单事务执行，并逐题校验 ID、版本、原分类/关系、原文和图片字节；幂等重跑只报告已应用，不改原单值 knowledge、普通 tags 或其他版本。工程不自动批准或应用分类猜测。

<!-- S5 id=385 source=AGENTS.md L449 owner=ai action=检 type=脚本化 -->
### L449 · 脚本化

  - **思考参数按供应商与型号隔离**：所有 OCR（含 PDF 页面）、绘图、解答（含流式）、拆卷、分类、AI 选题与 LaTeX 诊断统一通过 `qsmith.ai_providers.apply_model_thinking_policy` 构造参数。`inject_reasoning_effort` 只添加明确选中的 `reasoning_effort`，禁止连带添加 `enable_thinking`。已识别 GPT 推理型号在官方与中转站均不发送 `enable_thinking` / `thinking` / `thinking_budget`，使用 `max_completion_tokens` 并省略采样参数；Astra 还省略 `logprobs` / `top_logprobs`。DeepSeek 官方 Flash / V4 Pro 使用 `thinking.type`，硅基流动已识别 DeepSeek V4/V3.2 使用 `enable_thinking`，关闭时不携带推理强度；硅基流动 Qwen3-VL-8B/32B-Instruct 不添加思考开关。百炼当前 Qwen 保留以下任务策略。其他自定义型号不猜测思考开关；中转站 Gemini 等别名（包括 `-high` / `-medium`）原样传递，不剥离后缀或静默改名。专项验证须覆盖官方 Astra、官方/中转站 Luna、两种 DeepSeek 接入方式、百炼与 Instruct 的请求参数隔离，模拟请求通过不能替代付费 API 实测。

<!-- S5 id=389 source=AGENTS.md L453 owner=ai action=检 type=脚本化 -->
### L453 · 脚本化

  - **硅基流动 DeepSeek V4.1 Flash 预设与实测参数**：公开预设使用精确模型 ID `deepseek-ai/DeepSeek-V4.1-Flash`，替代列表及切换硅基文字任务时的旧 V4 Flash 默认；已保存的 Qwen、旧型号和自定义配置继续可见，不自动迁移配置。该新型号支持图像输入，因此 OCR 列表仅对这一精确 DeepSeek ID 放行，其他硅基 DeepSeek 继续按原规则过滤，OCR 默认仍为 Qwen。同一精确型号由中心身份规则允许 TikZ 绘图接收参考图；接口接受图像不代表题文、图框或绘图语义已正确，仍执行原图与候选的核对流程。国内接口实测默认返回推理内容，不能以国际模型卡的 Reasoning No 推断思考关闭；精确 `provider_code=siliconflow` 与此完整模型 ID 的识图、拆卷、分类、选题及诊断显式 `enable_thinking=false`，解答服从原开关，绘图设为 true，并移除未经验证的 `thinking` / `reasoning_effort` / `thinking_budget`。显式旧推理强度不能重新打开识图思考；不扩展至未经实测的 Pro 前缀或同名中转模型。结构化调用按同一精确身份启用已接受的 `json_object`，不启用 `json_schema` 或流式能力；不套用旧 V4 的推理强度映射，不改写 DeepSeek 官方或中转站同名模型。专项为 `tests/test_siliconflow_flash_preset.py`、`tests/test_ai_thinking_policy.py` 与 `tests/test_ai_providers.py`。

<!-- S5 id=394 source=AGENTS.md L458 owner=ai action=检 type=脚本化 -->
### L458 · 脚本化

- **硅基流动Qwen3.8-27B任务控制**：仅 `provider_code=siliconflow` 且完整模型名匹配 `Qwen/Qwen3.8-27B`（含服务前缀Pro）时，OCR、拆题、分类、选题及诊断显式关闭默认思考；解答服从原开关，绘图开启有界 `thinking_budget`。禁用时移除思考预算，清除该型号不支持的跨供应商思考字段；未知后缀、其他型号/供应商不套用。联合/局部/独立PDF图位请求通过统一 `apply_structured_output_policy` 启用已实测接受的JSON对象格式，并用固定系统层规定JSON转义、完整choices、裸tabular及图框标注边界；原题及图片仍在user数据中，不提升其权限。此规则不保证模型几何框准确，后续原生框资格、图框和来源校验保持。

<!-- S5 id=439 source=AGENTS.md L508 owner=ai action=检 type=脚本化 -->
### L508 · 脚本化

- **分类兼容专项**：`python3 -B -m pytest tests/test_knowledge_classification_contract.py tests/test_ai_json.py tests/test_source_metadata.py tests/test_word_metadata_strict_json.py tests/test_word_source_metadata_flow.py tests/test_sub_knowledge.py tests/test_sub_knowledge_frontend.py tests/test_full_backup.py tests/test_startup_knowledge_preservation.py`；真实浏览器 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_sub_knowledge_browser.py` 使用 source-only 临时副本，覆盖桌面/375px 的原单值编辑、旧章节级值与普通 tags 保真、细分关系保留、单值筛选、保存重开和取消返回。本机批处理的五个专用测试仅在工具存在时单独执行；回填 apply 只在临时 SQLite 演练，正式写入须有绑定精确提案哈希的父任务审批 JSON。不得为专项验证写正式题库或应用逐题分类猜测。
