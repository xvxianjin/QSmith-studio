# qsmith.ai 契约

## 导出

本包公开的 B6 模块是 `ai_classification`、`ai_http`、`ai_json`、`ai_knowledge_points`、`ai_providers`、`ai_stream`、`knowledge_annotation_guidance`、`knowledge_annotation_targets`、`knowledge_image_evidence`、`knowledge_prompt_profiles`、`knowledge_solution_context`、`prompts`、`tikz_circle_review`、`tikz_geometry`、`tikz_geometry_protocol`、`tikz_label_layout`、`tikz_spatial`，以及 B6 同时纳入的 `classification_policy`；后续收口将原平铺 `prompts_business` 业务提示层移入本包，canonical 为 `qsmith.ai.prompts_business`。包 `__init__.py` 只声明包，不集中重导出这些模块，避免把 SQLAlchemy、`requests`、FastAPI 或数据库依赖带进每次 import。

每个模块的完整导出清单以 `.工作区/项目治理/B6/registry/shims.json` 为准；旧顶层路径的 shim 必须逐符号 re-export 同名对象，并维护 `__all__`。shim 不得复制状态、缓存或实现；shim 暴露的每个导出符号必须与对应 canonical 模块中的同名对象是同一个对象。`classification_policy` 的旧 shim 同一规则。`prompts` 是拆分例外：旧 `qsmith.prompts` shim 从 `qsmith.ai.prompts_business` 逐符号 re-export 业务提示构造器，`qsmith.ai.prompts` 只导出通用装配函数，二者不重复实现；原平铺 `qsmith/prompts_business.py` 不保留实现或 shim。

## 机制层契约

### 供应商与请求参数

- Magpie 是可选的本机 OpenAI 兼容网关，`MAGPIE_BASE_URL` 默认 `http://127.0.0.1:3425/v1`，可由 `.env` 或设置页覆盖；`MAGPIE_API_KEY` 可选，空则请求不携带 Authorization，非空则按 Bearer 发送。`MAGPIE` 的 `requires_api_key=False`，其余供应商默认要求 key；OCR 回退对无鉴权供应商只检查 API base 是否已配置。
- `parse_model_and_effort` 只把结尾的 `(high|medium|low|xhigh|max|default)`（大小写不敏感）或结尾 `:<合法 effort>` 拆为 reasoning effort；其他冒号/括号保留在模型名中。空输入返回 `("", None)`。
- `resolve_text_provider` / `resolve_ocr_provider` / `resolve_ocr_fallbacks` / `resolve_draw_provider` 只读取传入的映射或 `os.environ`，返回冻结配置；不写环境、不请求网络。`provider/model`、供应商前缀、默认 API base、凭据错误文案和 OCR 回退顺序保持迁移前行为。
- `apply_model_thinking_policy`、`apply_bailian_thinking_policy`、`inject_reasoning_effort` 只返回新的 payload 字典，不修改调用方原字典；`apply_structured_output_policy` 仅在已核实的 SiliconFlow 模型上 `setdefault("response_format")`，不猜测未知渠道。
- `supports_classification_images`、`supports_pdf_split_stream` 是能力判断；不得把未知中转模型当作已支持图像或流式 PDF。

### HTTP 与流

- `ai_http` 只做传输和错误包装，不解析供应商、不构造业务 payload、不消费响应内容。`post_chat_completion` 的 `timeout` 由调用方传入；`stream`、`check_status`、`retry_connection`、`allow_redirects` 语义保持原样。
- `robust_request_post` 只在连接建立阶段遇到 `ProxyError`/`ConnectTimeout` 时最多无代理重试一次；已经开始计费的非幂等 POST 不因普通读失败自动重发。`robust_request_get` 的既有代理绕过重试保持原样。重试失败必须继续抛出，不能伪造成功。
- `ai_stream` 的 `MAX_READERS=4`、`MAX_CONTENT_CHARACTERS=500_000`、`MAX_EVENT_BYTES=1_048_576`、名额预留/释放、取消检查、总 deadline 和“未发送请求即失败”的语义不变；不得在 import 时创建线程或读取真实流。

### JSON 与提示词

- `parse_ai_json` 只对 markdown 围栏、JSON 信封、字符串内换行/控制字符做窄修复；仍用 `json.loads` 的严格结构语义，失败继续抛出。不得借修复改名/补造题目字段；只在解析成功且顶层为对象/数组时规范化 `questions[*].content` 的小问双换行，并按可选 `raw_markdown` 重排缺失图片引用。
- `prompts` 只提供通用文本装配：过滤空段、统一用空行连接、规范 CR/LF 与首尾空白；不构造任何领域提示词、不导入业务模块、不调用模型、不读写文件。分类、解答、选题、PDF/OCR/TikZ、导入/修复等业务提示文本和构造器全部位于同包的 `qsmith.ai.prompts_business`；调用方直接导入该业务模块，旧 `qsmith.prompts` shim 只供冻结 PDF 模块和外部兼容使用。`prompts_business` 只保留迁移前的提示常量与纯构造器，不新增提示规则、不调用模型/网络、不读写文件；机制层与业务提示层都属 `qsmith.ai`，但不得把后者描述为纯机制。

## 分类与知识点契约

- `ai_classification` 只读取本次输入、图片证据和调用方传入的题目/评审数据；图片最多 4 张，输入/规范化输出各 4 MiB，未知供应商或未核实的图像能力按不可见处理。`parse_classification_response` 只接受严格完整 JSON，拒绝重复键、非 JSON 常量、截断结果；用量/耗时诊断不得包含题文。
- 分类质量默认 `quick`（输出预算 4096），显式 `precise` 为 8192；环境变量非法值回退默认并告警，未知渠道不猜思考参数。B6 不改变默认模型、历史标注或真实模型调用。
- `ai_knowledge_points` 读取当前数据库的完整紧凑目录（含自定义点），只返回经点码、角色和逐字 `target_evidence` 校验的建议；不写库、不伪造教师复核、不把方法自动升级为主点。目录不可用、点码未知或证据不匹配时保留可用结果并给出诊断，不重拆题文。
- `knowledge_annotation_targets` 只提取明确编号的小问锚点并诊断覆盖；`knowledge_image_evidence` 只接受本次实际发送且属于原解/评析的图片引用和逐字步骤引文；`knowledge_solution_context` 区分 absent/answer_only/reasoning/uncertain，不把纯答案或否定方法当辅助依据。
- `knowledge_prompt_profiles` 只从只读 JSON 资源构造紧凑档位；`knowledge_annotation_guidance` 的版本和指导文本保持迁移前内容。B6 不批量迁移历史标注或改写题目。
- `physics_annotation` 的纯提示与规范化入口统一使用 `content`、`answer_markdown`、`review_markdown` 三个原文字段，不接受旧内部名 `review`；main 的证据源限定 `content`，`core`/`condition` facet 限定 `content`，`method`/`pitfall` 可用 `content`、`answer_markdown`、`review_markdown` 或空引文的 `inferred`。生产接线由主整合阶段完成，不在本模块伪造数据库或模型调用。

## TikZ 契约

- `tikz_geometry_protocol` 只提供协议错误类型/共享常量；`tikz_spatial`、`tikz_circle_review`、`tikz_label_layout`、`tikz_geometry` 只做几何解析、审查和文本渲染，不调用 AI、不写数据库、不改变用户源码。
- 迁移只改变模块路径；`render_geometry_reply`、`review_compiled_circles`、`review_compiled_labels`、`render_spatial_plan` 的输入输出、错误类型和现有 `qsmith.ai.tikz_*` 内部引用保持不变。

## 导入与兼容

- 除 `pdf_figures`、`pdf_page_vision`、`pdf_region_vision`、`pdf_source_verify` 四个按上游字节哈希冻结的模块外，生产代码、`main.py`、`scripts/` 和 `tests/` 使用 `qsmith.ai.<module>`；任务提示词调用方使用 `qsmith.ai.prompts_business`。这四个 PDF 模块继续从旧路径 shim 导入，`tests/test_pdf_original_cloud_flow.py` 的冻结 SHA-256 不变。旧路径 `mathbank.<module>` 在 B10 前保留显式 shim，不执行第二次初始化。
- 除上述四个冻结模块外，`qsmith/**` 中所有 `qsmith.ai_*`、`qsmith.prompts`、`qsmith.tikz_*`、`qsmith.knowledge_*` 引用和 `monkeypatch("mathbank.<module>...")` 字符串已改为 canonical；发布树 `COURSE_RUNTIME_FILES` 已加入 `qsmith/ai/` 的 19 个运行时文件。
- 本包模块不得在 import 时导入 `main`、启动 uvicorn、创建/迁移正式数据库、播种资源、读取当前工作目录或调用真实付费模型；不得从 `ai/` 反向导入旧兼容 shim。函数内对 `questions.content_locks`、`storage.database` 等的只读懒导入保留，模块顶层导入图无环。
- `ai/` 不是纯机制包的单一层：`ai_classification`、`ai_knowledge_points` 和 `knowledge_*` 是 AI 业务支撑模块，依赖 `questions`/`storage` 的只读接口；`prompts_business` 是业务提示层，依赖 `questions.source_review_focus`、`pdf_symbol_risks` 与本包 TikZ 模块；`ai_providers`/`ai_http`/`ai_json`/`ai_stream`/`prompts` 才是机制层。`prompts` 只含通用装配助手，不含业务提示文本；所有任务提示构造器在 `qsmith/ai/prompts_business.py`，机制层不导入它。

## 退出条件

B10 验收后，只有同时满足以下条件才可删除旧路径：

1. 全仓生产代码、脚本、测试和发布说明不再导入旧路径；
2. canonical 模块的导出符号已经稳定，且没有调用方依赖 shim 的模块身份；
3. 主 Agent 确认供应商解析、effort 提取、请求参数、HTTP 重试/取消、JSON 解析、流式边界、分类/知识点证据、TikZ 协议和发布树边界不因删除而变化。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=27 source=AGENTS.md L35 owner=ai action=迁 type=契约 -->
### L35 · 契约

- **设置页供应商与模型下拉**：供应商下拉只列出当前已填写 API Key 或 Base URL 的项；模型列表通过 `POST /api/settings/provider-models/{provider_code}` 使用页面当前输入读取，统一以可搜索性更好的系统下拉呈现，不再要求手工输入模型名。中转站和 Magpie 保留紧凑的推理强度选择，后端仍由 `qsmith.ai_providers.parse_model_and_effort` 提取纯净模型名并注入请求参数。

<!-- S5 id=109 source=AGENTS.md L152 owner=ai action=迁 type=契约 -->
### L152 · 契约

- **多途径解析汇总**：解答区包含手动输入、AI 智能生成（关联 OCR 上下文与引导指令）、OCR 识图、教师点评 (`review`) 与自定义标签 (`tags`) 5 个 Tab，统一汇总至编辑框。

<!-- S5 id=199 source=AGENTS.md L253 owner=ai action=迁 type=契约 -->
### L253 · 契约

  - **原生电子卷直提 (`native_preferred`)**：`TextBased` 直接毫秒级提取排版与文本流拆题（0 视觉 Token），结合 `_has_math_formula_loss` 自动校验公式完备性。若检测到 Word/MathType 特殊导出卷（公式硬转化为了内联图片导致文本丢公式），系统自动翻转 `needs_ocr = True` 平滑降级至 VLM 识图补全。

<!-- S5 id=312 source=AGENTS.md L369 owner=ai action=迁 type=契约 -->
### L369 · 契约

- **核验说明分层显示**：题卡和核对清单区分模型发现差异、模型尚无法确认、未完成视觉核验；当前有效模型依据优先，旧提取触发原因默认折叠。通过及自动修正后通过仅保留折叠记录，不继续播报旧疑点。人工编辑后成功和未成功的旧模型结论均失效，撤销/重绘不能恢复，失败修正记录明确未采纳。

<!-- S5 id=386 source=AGENTS.md L450 owner=ai action=迁 type=契约 -->
### L450 · 契约

  - **DeepSeek 官方接口**：当前预设使用 `deepseek-flash` 与 `deepseek-v4-pro`，其中仅 Flash 支持图像输入。默认公式识图新增 `deepseek` 引擎，使用现有 `DEEPSEEK_API_KEY`、可选 `DEEPSEEK_API_BASE` 与 `DEEPSEEK_OCR_MODEL`（默认 `deepseek-flash`）；单题及 PDF 识图统一经过供应商解析与思考策略，普通识图关闭思考，显式推理强度仍按现有规则生效。DeepSeek 官方的旧 `deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` 配置兼容转换为 `deepseek-flash`，设置中的旧选项同步规范化；硅基流动和中转站的模型标识不得按官方别名改写。V4 Pro 保留文本解题/拆卷/分类/绘图能力，不作为识图预设，带图请求须校验图像能力。新 OCR 模型字段在旧客户端未传或切换其他识图平台时保留已有值，不能改写用户现有识图平台选择。

<!-- S5 id=388 source=AGENTS.md L452 owner=ai action=迁 type=契约 -->
### L452 · 契约

  - **硅基流动 Qwen3.8-27B 预设**：`Qwen/Qwen3.8-27B` 可在解题、拆卷、分类、OCR 与 TikZ 绘图中选择；绘图供应商解析须按这一完整模型 ID 明确认可参考图输入，不能只依赖名称中的 `VL`，也不能推广到未经核实的 Qwen 型号。新增选项不改变既有默认模型或用户已保存选择，不套用百炼 Qwen 的思考参数。

<!-- S5 id=390 source=AGENTS.md L454 owner=ai action=迁 type=契约 -->
### L454 · 契约

  - OCR 提示词要求忠实转录，不输出代码块、前言或解释；无法确认的公式/符号标记 `[公式待核对]` 且不得猜补。选择题必须输出完整 `choices` 环境、去除原 A/B/C/D 标号；独立 `equation`/`align`/`gather`/`multline` 与 `tabular` 结构原样保留，`cases`/`aligned`/`array` 整体置于同一数学环境。单题结构化识图以 `markdown` 保存原文、`figures` 定位各图，转录阶段只保留原位占位；逐图重绘由后续独立绘图阶段负责，PDF 识图继续使用其原有来源核对与图位契约。

<!-- S5 id=391 source=AGENTS.md L455 owner=ai action=迁 type=契约 -->
### L455 · 契约

  - 阿里百炼预设按任务隔离：OCR、拆卷与分类默认 `qwen3.7-flash`，解答与绘图默认 `qwen3.7-plus`，`qwen3.8-max` 仅作为高性能可选项；旧型号不再列为预设，但既有配置与自定义模型必须继续可见且不得被静默改写。

<!-- S5 id=392 source=AGENTS.md L456 owner=ai action=迁 type=契约 -->
### L456 · 契约

  - **阿里百炼思考策略隔离**：仅对 `provider_code == "bailian"` 的 Qwen3.7/3.8 生效。OCR、拆卷、分类、AI 选题和 LaTeX 诊断显式关闭思考；解答服从前端开关；TikZ 绘图显式开启思考。Qwen3.7 使用 `thinking_budget`，Qwen3.8 Max 使用 `reasoning_effort=medium`，两者禁止同时发送；当前型号使用 `max_completion_tokens`，百炼专属规则不得应用到其他供应商。

<!-- S5 id=395 source=AGENTS.md L459 owner=ai action=迁 type=契约 -->
### L459 · 契约

- **融合题自动分类优先级**：单题自动定位与拆卷分类共用 `qsmith.prompts.CLASSIFICATION_PRIORITY_RULE`。若一道题实际融合多个教材模块，按当前版本大纲 JSON 插入顺序选择最靠后的模块：先比较学段顺序，同一学段再比较章节顺序；仅作背景且解题无需使用的内容不参与候选。最终章节若无法可靠确定唯一小节则留空，不能以较早模块的 `main` 路径压过目录顺序更靠后的章节。

<!-- S5 id=416 source=AGENTS.md L483 owner=ai action=迁 type=契约 -->
### L483 · 契约

- **不可信内容渲染**：题干、答案、来源、标签、AI/OCR/导入结果及图片属性都视为不可信输入；写入 `innerHTML` 前必须统一经 `QSmithSafe` 与 DOMPurify 白名单净化。可展示图片仅允许同源 `static/uploads/` 下的被动光栅格式，修改请求的 `X-Local-Token` 只能附加到同源 `/api/` 请求。
