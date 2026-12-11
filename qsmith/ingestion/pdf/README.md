# qsmith.ingestion.pdf

PDF 导入领域包。B8 把原来位于 `qsmith/` 顶层的 54 个 PDF 模块迁到这里；旧路径保留显式 re-export shim，实现对象不变。

本包覆盖 PDF 三策略分流（`native_preferred`、`layout_aware`、`force_ocr`）、页面转录、拆题与题卡、图像提取/复核、来源核验、工程持久化、断点续跑、取消与有界重试。模块导入时不启动服务、不初始化数据库、不读取正式上传目录，也不调用付费模型。

## 已知限制（2026-12 提取准确性）

- **扫描件配图**：`native_preferred` 的整页视觉回退页会补做图位识别与裁图；OCR 完全没给出图位或图线索的页仍可能漏图，裁图边缘警告需人工抽查。
- **跨文件答案**：上传契约只接收一份文档；答案在独立答案册时不会自动配对，题卡答案为空，需人工补齐。
- **字符误识**：OCR 把 `G` 认成 `C` 这类错误不自动纠正，只保证 `[公式待核对]` 复核提示可见。
- **题号**：拆题结果仍以正文剥离为主，尚未把 `source_number` 写入 `source`；跨文件配答案前需要先补齐题号。

## 职责

- **工程与持久化**：`document_projects` 保存私有 PDF 工程、来源快照、阶段结果和任务快照；`document_project_*` 负责解析缓存、本地结构、初稿、修订导入、后台任务接线和本地路由。
- **页面转录**：`pdf_page_vision`、`pdf_region_vision`、`pdf_vision_request`、`pdf_vision_details`、`pdf_request_pipeline`、`pdf_ocr_capacity`、`pdf_ocr_archive`、`pdf_navigation_cache` 处理单页/区域识别、详情视图、并发名额、原始 OCR 归档和导航缓存。
- **拆题与题卡**：`pdf_hybrid_plan`、`pdf_hybrid_request`、`pdf_full_context_split`、`pdf_fragment_draft`、`pdf_fragment_sources`、`pdf_local_draft`、`pdf_local_structure`、`pdf_legacy_parse` 把原生文本和机器转录整理成可编辑题目。
- **图形与公式**：`pdf_figures`、`pdf_layout`、`pdf_figure_pipeline`、`pdf_figure_review`、`pdf_figure_recovery`、`pdf_native_regions`、`pdf_raster_guard`、`pdf_formula_review`、`pdf_formula_structure` 负责图框定位、裁图、复核和公式修复；`pdf_formula_structure` 单独承担「LaTeX 结构 vs 原页几何证据」的判定，不发起请求。
- **题组共用材料**：`pdf_question_groups` 识别「Questions 24-25」「第 24～25 题」这类范围小标题及其共用文字、共用插图，并把材料补到组内每道缺它的题目之前。纯文本规则，不调用模型。
- **表格选项归属与还原**：选项行按最近的上方题号归属，允许比题号缩进不超过页面宽度的 22%，避免 AP 两列表格被拆到题外。拆题后如果仍是「表头 `tabular` + 每个选项 `tabular`」或「独立多列表头行 + `\quad`/`\qquad`/`\hspace`/宽空格分列选项」，统一改写为「列名: 值; 列名: 值」，并删除重复表头，不改变答案。
- **来源与质量**：`pdf_source_verify`、`pdf_source_scopes`、`pdf_source_metadata`、`pdf_source_numbers`、`pdf_symbol_risks`、`pdf_fidelity`、`pdf_transcript_quality`、`pdf_transcript_recovery`、`pdf_transcription_checkpoint`、`pdf_transcription_scopes` 维护来源证据、符号风险、转录质量和复核范围。
- **原生符号编码检查**：`pdf_inspector_helper` 同时检查原页字体与原始字符。Symbol 字体含私用编码或缺失字形时，即使归一化文本已变成可读的 `q`、`m` 等普通字母，也不能判为可靠原生页；该页进入现有视觉识别流程，本地结构修复不能绕过此检查。正常 Unicode 希腊字母和普通字体不因此转入视觉。此策略增加风险页的识图请求，不按题意全局替换字母。专项为 `tests/test_pdf_native_quality.py`。
- **断点与恢复**：`pdf_task_resume`、`pdf_partial`、`pdf_ocr_protocol_recovery`、`pdf_split_parallel`、`pdf_blank_pages` 保留可续跑边界、部分页恢复、空页判定和同任务拆题重试。
- **MinerU 适配**：`mineru_api`、`pdf_mineru_source` 只在显式启用时调用 MinerU 精度接口，并校验来源绑定。
- **兼容桥**：`content_locks.py` 不是 B8 迁移目标，只把字节冻结的 `pdf_inspector_helper` 所需 `_next_math_span` 指向 B2 实现。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `document_projects` | `DocumentProjectStore` | 私有工程、阶段快照、草稿修订 |
| `document_project_service` | `DocumentProjectService`, `project_dispatch_guard` | 工程与有界后台任务接线 |
| `document_project_pipeline` | `parse_project_pdf` | 本地结构结果的持久化/复用 |
| `document_project_parse` | `run_project_legacy_parse`, `LegacyParseCache` | 原拆题算法的外层缓存 |
| `pdf_page_vision` | `request_pdf_page` | 单页视觉转录 |
| `pdf_region_vision` | `request_pdf_regions` | 区域视觉转录 |
| `pdf_hybrid_plan` | `build_pdf_hybrid_plan`, `require_pdf_hybrid_plan` | 原生/转录混合拆题计划 |
| `pdf_hybrid_request` | `prepare_pdf_task_plan`, `request_pdf_hybrid` | PDF 混合请求适配 |
| `pdf_figures` | `describe_figure_slots` | 图框候选与插图槽 |
| `pdf_formula_structure` | `validate_structure`, `audit_inline_formulas` | 公式结构与几何证据核对 |
| `pdf_question_groups` | `detect_question_groups`, `expand_shared_pdf_groups` | 题组共用材料的识别与逐题补齐 |
| `pdf_figure_pipeline` | `review_pdf_layout_figures` | 像素复核与图像锚定 |
| `pdf_source_verify` | `verify_pdf_source_suspicions` | 来源疑点视觉复核 |
| `pdf_task_resume` | `prepare_pdf_checkpoint`, `seal_pdf_checkpoint` | 断点准备与密封 |
| `pdf_vision_request` | `request_pdf_vision` | 有界视觉 HTTP 重试 |
| `mineru_api` | `request_mineru_pdf_figures` | 可选 MinerU 图提议 |

完整 54 个模块的导出、调用方和退出条件见 `.工作区/项目治理/B8/registry/shims.json` 与 `shims.md`。

## 依赖

- 允许依赖 `qsmith.ai`、`qsmith.storage`、`qsmith.questions`、`qsmith.paths`、`qsmith.runtime`、`qsmith.ingestion` 共享层及本包其他模块。
- 不导入 `main`、`qsmith.agent_api`、`scripts`，也不在 import 时执行数据库初始化或服务启动。
- 非冻结模块的跨包相对导入已改为 `mathbank.*` 绝对导入；包内兄弟模块继续使用相对导入。
- 六个上游字节冻结模块（`pdf_figures`、`pdf_inspector_helper`、`pdf_page_vision`、`pdf_region_vision`、`pdf_source_verify`、`pdf_vision_request`）原样迁入，未改一个字节。它们内部仍有 15 条 B6 时代旧 AI 路径导入和 20 处旧 PDF 路径引用，作为已登记例外保留，不冒充已清理。
- `content_locks.py` 是冻结模块相对导入的兼容桥，只转出 `_next_math_span`，不复制实现。

## 验证

在隔离源码副本运行：

```text
python -m pytest tests/test_pdf_*.py tests/test_document_project_*.py \
  tests/test_math_key_equivalence.py tests/test_source_review_repair*.py \
  tests/test_architecture.py tests/test_release_hardening.py \
  tests/test_gitignore_privacy.py -q
python -m scripts.governance.check all
python -m scripts.governance.check boundaries --strict
```

重点核对三策略分流、页面/区域转录、拆题与图框、来源核验、断点/重试/取消/预算边界，以及 54 个 shim 的模块身份。完整基线对照、隔离冒烟、未验证项和证据哈希见 `.工作区/项目治理/B8/`。

公式与题组的专项测试不调用模型：

```text
python -m pytest tests/test_pdf_formula_structure.py tests/test_pdf_formula_review.py \
  tests/test_pdf_option_formulas.py tests/test_pdf_question_groups.py \
  tests/test_pdf_group_integration.py tests/test_pdf_extraction_e2e.py -q
```

`tests/test_pdf_formula_structure.py` 用固定回执检查「没有横线不能成分式」「题号不能当分子」「可见 √ 必须对应 `\sqrt`」「OCR 页只做自洽检查」；`tests/test_pdf_option_formulas.py` 用合成 A-E 五选一页面检查叠层分式的分子分母、上下标、Symbol 字体 ω、同一行五个选项的边界，以及 0/o、O/0、I/l、v/ν、θ/0、ω/w 不会被当成同形字放过；`tests/test_pdf_question_groups.py`、`tests/test_pdf_group_integration.py`、`tests/test_pdf_extraction_e2e.py` 用合成试卷检查范围小标题识别、逐题补齐、公式编号不重复、共用图各复制一份，以及「模型只把材料写进第一个子题」时的补齐结果。`tests/test_pdf_fidelity.py` 还覆盖缩进表格选项的题号归属和拆题后的表格选项规范化。诊断入口为 `diagnostics["pdf_formula_ocr_audit"]`、`diagnostics["pdf_question_groups"]` 与 `diagnostics["pdf_tabular_choice_options"]`。

## B8 兼容 shim

54 个旧顶层路径全部保留显式 re-export shim，带 docstring、唯一一条显式导入和字符串 `__all__`；导出符号与 canonical 同名对象相同。旧路径在 B10 验收前只供外部兼容，生产代码、`main.py`、`scripts/` 已优先使用 `qsmith.ingestion.pdf.*`；六个字节冻结模块内部的旧路径引用是上一节列出的登记例外。

测试通常也使用 canonical 路径；但字节冻结模块内部仍按旧路径延迟导入依赖，相关测试必须显式 monkeypatch 旧 shim（如 `qsmith.pdf_raster_guard`、`qsmith.pdf_native_math`），否则替换 canonical 模块不会影响冻结模块已绑定的旧模块对象。这是 B8 的已知兼容边界，不是第二份实现。

退出条件统一为：B10 最终验收后由主 Agent 裁定删除；删除前全仓搜索旧导入并按批次单独执行。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=121 source=AGENTS.md L165 owner=ingestion/pdf action=证 type=历史证据 -->
### L165 · 历史证据

- **单题配图返回前的视觉核验**：复用 PDF 的原图与实际候选图片对照、图框/资源上限、不可变来源与资产哈希绑定原则；普通截图没有 PDF 原生候选、文字框或矢量端点证据，不得伪造这类证据或盲目扩框。首次识图仅提议图框；核对输入必须说明原图与裁片的像素宽高、原图像素框及全图 0–1000 坐标的换算。逐图附带有边界映射和 SHA-256 的局部原图上下文；短边不超过 256px 且宽高比不小于 4 的横向长条图保留完整短轴作为上下文，辅助模型看清完整轮廓与邻文，不能将上下文图当作交付裁片。`qsmith.ocr_raster_layout` 在有界灰度图上计算 8 邻接墨迹连通块，只提供唯一、局部兼容的图形边界提示，不冒充 PDF 原生证据、不自动授予通过。随后使用当前已解析的 OCR 视觉供应商独立核对原截图与实际裁片，严格绑定服务器图位 ID、图号、来源/裁片 SHA-256，并逐项确认图形、标注、边界完整性、无题文/邻图混入及原位归属。模型只允许判定或提出命名坐标修正，不得重写题文、路径、图位或 TikZ 源码；修框须经本地坐标、资源、原框相对扩张及邻图约束；每轴修正上限取原框跨度 35% 与原图 24px 中的较大者，单轴尺寸增长不得超过 1.5 倍、面积不超过 2.2 倍，避免统一归一化余量在短条图上过小，也不能大范围跨图移动。随后重新裁图和核验实际新 PNG，不能把修正建议直接视为通过。裁图核验最多两次批量 POST，禁用 TikZ 时也必须执行；无图不增加请求。开启 TikZ 后另以一批请求核对生成的预览，不通过或不可用时退回已核验的原图裁片。核验响应必须正常结束，被采用的逐图记录须 ID/图号/哈希完整对应且必要检查均为真；缺失记录、截断、失败、来源变化或仍不确定时保留原位手动补图入口并明确提示，不输出未通过的自动裁图。复核调用不自动重发超时请求；前端仅依据真实 `review` / `preview_review` 字段显示已核对状态。接口返回逐图核验记录和 `illustration_review` 汇总，失败记录须区分网络/超时、HTTP 状态、响应截断、协议无效及图框被拒绝等安全原因码；日志仅记录核对阶段与判定计数，不输出原始题文、模型响应、凭据或请求头。专项为 `tests/test_ocr_raster_layout.py`、`tests/test_single_ocr_figure_review.py` 及单题 OCR API/浏览器回归。

<!-- S5 id=194 source=AGENTS.md L248 owner=ingestion/pdf action=证 type=历史证据 -->
### L248 · 历史证据

- **分离矢量标签补框证据**：只有唯一候选、原框充分覆盖、可见原生短 ASCII 单字母及实际矢量端点能共同确认归属时，才有限补回边缘字母；箭头端点只自动认 `x/y/z`，不猜选项 A–D。与正文/相邻候选竞争、缺少可见证据或超预算时保留边界和疑点。线段6000、匹配20000、端点24、距离0.7em、每边增长1.3em、边距0.3pt及原框面积2.2倍均有界，原模型bbox保留；旧/局部资料缺少端点字段时仍走原refine。该几何证据只用于服务端裁框校验；联合页面与独立图位请求均只发送既有候选字段，不把 `_label_geometry` 等私有细节加入云端提示。不得为完善本地裁图而额外发送页面、图块或发起模型调用。专项 `tests/test_pdf_detached_figure_labels.py`、`tests/test_pdf_detached_label_prompt.py`。

<!-- S5 id=207 source=AGENTS.md L261 owner=ingestion/pdf action=证 type=历史证据 -->
### L261 · 历史证据

- **PDF MinerU 来源试验接口**：仅隔离试验可向既有智能图文处理任务显式传入 MinerU 精准解析结果对象。适配器校验有界 ZIP、原件的逐页像素/页码及候选图框，按物理页恢复文本和已有图位，不引用服务方图片路径；配图从本地原件回裁。仅替换本来需要识图且适配成功的页，仍由 DeepSeek 拆题及原页核对；无法适配的页保留原分流。归档块可读不证明识别完整。源码版「系统设置 → API」保存可选 `MINERU_API_TOKEN` 和 `MINERU_PDF_FIGURES`，回显固定遮罩，默认关闭；官方 HTTPS API、上传、轮询、回包下载有界，Token 仅发官方 API，同原件像素验证通过后才使用图框。智能图文导入提供本次配图策略、转录方式与整页识图分辨率，可选择 MinerU 先 OCR（只优先替换需识图且有可用回包的页，其余沿原路线），也可单独指定拆题 API 和模型；选项随原文档回执和补做或拆题重试保持。默认仍为现行原生与视觉识别。配图专用模式不采用 MinerU 的题文和原答案。仅有一个图位及一个同页 MinerU 图片候选的线图，现有框具备原页线图证据时，MinerU 框须与该证据重叠至少较小框的一半，并通过同图及标注校验，随后优先采用 MinerU 定位。原框被本地判为有疑点或校验不适用且未找到可归属的线图时，只有同一唯一图位、绑定结果包唯一图片及其原页墨迹证明页上仅有一个完整线图时，才可纠正明显错位的初始框。保留原模型坐标、核验与回包绑定。缺少候选或同图证据时沿用原流程。照片、多图页、表格及已确认的原生位图边界不按此规则替换。专项 tests/test_pdf_mineru_source.py 及实卷回放。 智能图文可显式选用 `whole_page_ocr_dpi=300`，默认仍为 150 DPI 整页及高清辅助图。仅整页视觉请求改发同物理页的单张 300 DPI PNG，原页导航和 MinerU 图框校验仍用 150 DPI，从原 PDF 回裁。局部识图、原生通过页及空页分流照常。300 DPI 文件走原任务资产和请求容量预算，无法安全准备则沿用整页及辅助图。恢复首轮证据时只认同任务同原页、与已封存回执一致的实际识图 PNG。

<!-- S5 id=210 source=AGENTS.md L264 owner=ingestion/pdf action=证 type=历史证据 -->
### L264 · 历史证据

- **PDF 原卷保真修正（隔离分支）**：首次识图与最终题卡只剥除内容为完整内层分式、分母为空的冗余外壳，不猜补单独缺分母；无法恢复者保留原式与核对提示。原生伪表出现三标号浮在同一格并紧邻空第四选项时，走原页视觉。智能图文仅在真实页码、中心页脚字框、无注释和原页像素共同证实只含浅色页眉及孤立页码时保留原页并跳过视觉；模型返回空白不能作为证明。独立矩形网格须有同一物理行选项标号、唯一题首、至少两行完整单元格，并以原页裁片绑定同题、同选项；成品用唯一题首再次保护。已明确为选择题而整组选项被拆题遗漏时，只有唯一编号来源、题干精确同义标记和一组完整非空四选项可补回；不能覆盖已存在选项或猜配重题。原答案与解析分列且唯一归属时，保留首次转录的两段原文，验证流程不能用解释覆盖印刷答案。扫描及图象语境中的原页裁框可由单一图形、轴刻度和正文分离的局部像素证据重框，原模型坐标继续留作记录。专项为 tests/test_pdf_fidelity.py 和 PDF 版面、图框、原版流程回归。

<!-- S5 id=218 source=AGENTS.md L272 owner=ingestion/pdf action=证 type=历史证据 -->
### L272 · 历史证据

- **旧v1本地拆题的页家具前置与局部保留**：`pdf_local_draft` 的 `rules_version` 显式记录本地规则；先在有物理页绑定且排除公式、代码及完整TeX结构的视图中识别页尾家具，再扫描答案标题和题号。页尾最多6条非空行、16次换行内，只有完整页码或明确分裂的答案页脚加页码证据（页序不大于总页数）才可移除；单独“数学参考答案”、缺总页数或后有正文不得当页脚，首次合法独立答案标题仍保留。所有排除范围记录页码、依据、逐字原文及偏移，原source和首次OCR不改写，题卡抽取共用这些精确回执。真正多个答案区无法判定时保留可证明的唯一题干卡，冲突原答案整段保留为manual/unassigned并给出具体物理页，不任取第一份答案、不因局部冲突清成0题；题区本身未证明则保留逐页稿。旧partial缓存显式重新分析时通过既有`resume_partial=True`重进本地规则，旧完整题卡/人工稿继续复用，不全局更换accepted指纹或再次生成正文。`pdf_local_draft.persisted` 表示原稿阶段已落盘，和人工工作稿dirty/CAS状态分开；fresh0卡显示“原文件和逐页识图稿已保存，题卡尚未整理”，真实本地阻塞及页码优先于旧缓存泛化提示，进度轮询不为消除文案而向空baseline或draft发PUT。专项为 `tests/test_pdf_local_draft.py`、`tests/test_pdf_fresh_recovery_http.py`、`tests/test_pdf_local_draft_frontend.py` 和 `tests/test_pdf_local_draft_browser.py`，须同时覆盖首次上传、新旧识图排版变体、partial恢复、完整缓存零调用以及保存冲突。

<!-- S5 id=227 source=AGENTS.md L281 owner=ingestion/pdf action=证 type=历史证据 -->
### L281 · 历史证据

- **原生提取质量门**：`native_text_quality_reasons` 在逐页、旧 API 与 PyMuPDF 兜底路径统一检测私用/缺字符号、数学上下文的字体乱码，以及有题号错序/小问混排/长正文碎片证据的伪宽表。`qsmith.pdf_native_math_quality` 补查明确的数学空运算项、题号前漂浮分子、无基底上标和分母跨正文脱离；幂次拆成正文数字仅在原页小字号上浮 span 与保留文本不足共同证实时拒绝，单独 `L 2` 不成立。检查只拒绝不完整的原生依据，不猜数字、补公式或改原始 Markdown；代码、URL、链接目标、HTML元数据、合法裸数学及正常英文须有反例保护。普通独立重音字母不能仅因同一行存在数学表达式而判乱码，仍检测已知乱码序列及成对包围数学项的乱码字形。分段括号须有局部完整组件或原页同位置上下邻接证据；不同题段的独立符号不得按整页字符集合合并，原页位置不可得或字符对应不完整时保留核对。坏页保留原始 Markdown 和 `quality_reasons`，转原有局部/整页 OCR 后再进入图位锚定；不得把错排表格交给拆题模型猜恢复，也不得将已乱码的公式当作保真基线。旧工程按当前质量门复核未修改的原生页，归档旧缓存后只补识新发现坏页，成功OCR页与真实人工页稿继续复用；识图未全部完成不得采纳混合的新prepared。宽度/稀疏本身不构成拒绝真实表格的理由，正常统计表、外语重音和货币符号须有反例保护。专项 `tests/test_pdf_native_quality.py`、`tests/test_pdf_native_math_quality.py` 与 `tests/test_pdf_project_repair_flow.py`。

<!-- S5 id=231 source=AGENTS.md L285 owner=ingestion/pdf action=证 type=历史证据 -->
### L285 · 历史证据

  - **整页导航与高清精读视图**：智能图文中仍需整页联合识图的页面由 `qsmith.pdf_vision_details` 在原任务线程从原PDF重新渲染最多2张重叠详情，竖页上下、横页左右各56%且中间重叠12%；原150DPI整页图始终保留为唯一题序、slot及0–1000图框坐标基准，正文只转录一次，详情不参加原生文字替换或跨区域拼接。详情目标300DPI，单图2400px边长/400万像素/10MiB、单页800万像素/20MiB、全任务80MiB；限幅后不高于150DPI或本地准备失败则在POST前完整回退整页，不开新付费链。页号与真实page.number、任务文件名、PNG尺寸/哈希及登记资产须绑定；取消传播，失败只回滚自身新文件；回滚必须核对写入所得的文件身份、大小、mtime/ctime及内容哈希快照，避免inode复用或原地改写后误删替换内容，无法确认归属时保留文件。Windows 下同一文件经 descriptor 与路径取得的 `ctime_ns` 允许跨接口微小差异，但 dev、inode、size、mtime 与内容哈希仍须一致；非 Windows 继续严格比较 ctime。所有PDF对象本地串行：`pdf_request_pipeline` 只在任务线程推进/关闭逐页准备生成器，一页详情准备好即启动HTTP，后续渲染与在途识图重叠，默认最多4页在途，`PDF_OCR_CONCURRENCY` 可在1至12之间调整，所有文档任务共享同一个总名额；单题OCR、独立图位及原页核验的辅助lane仍最多4路且计入总数，逐页重试预算不变；取消或准备失败关闭生成器、停止排队并拒收迟到响应，worker只接路径/字典，同一原请求最多3图且总PNG不超过24MiB，重试复用相同附件。可靠原生页、已有替代转录区域及显式全页识图不新增辅助图；详情不进入题目image_paths，按任务资产生命周期保留/回收。`pdf_detail_views`只记准备/成功输入与实际像素DPI，不冒充独立核验、区域转录页数或节费证据；原自动核验开关语义保持。专项 `tests/test_pdf_vision_details.py`、`tests/test_pdf_detail_flow.py`、`tests/test_pdf_page_vision.py`。

<!-- S5 id=241 source=AGENTS.md L295 owner=ingestion/pdf action=证 type=历史证据 -->
### L295 · 历史证据

- **PDF 实际裁片核验与局部重定位**：智能图文路径由 `pdf_figure_pipeline` / `pdf_figure_review` 在首次转录后独立处理配图。先将首次正文、原答案及本地题卡预览写入私有工程，再等待可选视觉核验；模型不能返回或改写题文、答案、路径与图位。原生位图和水印候选也必须对照原页及实际裁片，逐图绑定稳定图位、整页/裁片 SHA-256、全页 `full_page_0_1000` 坐标及五项检查。失败时另发完整原页独立重定位，附上上一轮真实拒绝检查/理由及错误裁片作为负面证据，第一张完整原页仍为唯一0–1000坐标基准，失败裁片不得作为坐标参考；不沿错误旧框盲目扩张；新框仍须合法、有界且不碰已证实正文/邻图，再从原 PDF 重裁，并核验实际新 PNG 后才能采纳。独立新框最多补两个导航像素的安全留边，碰到邻图、已证实正文或资源边界时让步；实际图框、重裁 PNG 与复核回执必须一致，不以图片外加白边冒充补全，也不因新留边规则重跑已有真实通过回执。重定位允许纠正远离真图的水印框，不套用单题截图局部微调的旧框面积倍率。三个 HTTP 阶段各自最多4路并发，共享现有视觉名额；PyMuPDF始终在原调用线程串行。每图页最多首次、重定位、重裁复核三次请求，工程内同一文档及同一核验模型策略累计最多12次实际POST，显式切换模型独立计额且不混用通过回执；无图不增加调用，已用额度与失败原因可见。核验通过且唯一安全归位的图片才附正文；未通过候选保留在 `pending_figures`，原位继续显示待补，单图失败不能丢正文或其他通过图。关闭自动核验或已修改逐页稿时不发新付费核验，可复用已有通过回执。历史坏页恢复先于配图核验完成，恢复页的自有旧图片引用须在独立副本精确还原图位，不能在核验之后恢复旧图并沿用通过诊断；歧义不自动采纳。首次候选布局与首次识图证据保持，核验阶段 JSON 在发请求前写入派发票据、回复到达先存原始返回，成功回执按来源、模型策略、图位、上下文和真实裁片哈希复用，退役资产按受保护的原地址恢复；未知网络结果不自动重发，明确重新分析仅允许重试已知失败图。配图引用变化须精确证明正文保真并封存旧拆题输入后才失效派生缓存，不能触发整卷正文重生成。网页独立显示真实通过/重裁/待补/复用/新增调用数与原页入口，人工编辑不伪造 AI 通过；图框定位与实际视觉通过须明确区分。专项为 `tests/test_pdf_figure_review.py`、`tests/test_pdf_figure_pipeline.py`、`tests/test_pdf_figure_recovery.py`、`tests/test_pdf_figure_review_frontend.py` 及本地工程 HTTP/CAS/恢复回归。

- **轴标签与细线轴图补框**：图框修复把同一文字 span 里的轴标签按字符拆成独立字形框，`ax` 这类相邻字母不会因为共享 span 而漏补。选择题的 `(A)`–`(E)` 原生标记用于划分选项图单元，补入 `a`、`x`、`O` 等轴标签，同时排除选项编号本身。没有普通矢量候选的细线轴图，只有在唯一原生细线簇与原框充分重叠时才吸附到该轴线范围，防止把下一行正文带进裁图。图片已经包含某标签时，只删除紧邻图片的重复短标签；正文中的同名变量保持不动。专项为 `tests/test_pdf_layout.py`。

<!-- S5 id=243 source=AGENTS.md L297 owner=ingestion/pdf action=证 type=历史证据 -->
### L297 · 历史证据

- **视觉调用与报告**：智能图文复用统一供应商解析、思考参数及 HTTP 层，受现有 OCR 全局并发上限约束；PDF逐页整页联合识别、局部识别、独立配图定位及普通OCR统一由 `qsmith.pdf_vision_request` 使用 `qsmith.document_requests.DOCUMENT_AI_TIMEOUT_SECONDS` 的1800秒单次HTTP超时、最多2次实际POST（失败重试1次），禁用底层连接重试、自动HTTP重定向与PDF跨供应商fallback，避免预算叠加。仅重试瞬态网络/408/425/429/5xx与无效或截断输出；取消、未配置、无视觉能力及除408/425/429外的永久4xx错误不重试；429/503若提供Retry-After，至多等待30秒，重试前及等待间检查取消。1800秒是HTTP超时设置，不是整个任务的墙钟上限。已有可用正文仅图位协议不完整时保留正文/占位，不新增付费回退，最终截断响应不得采用。`diagnostics.pdf_vision`记录各页各阶段尝试、实际调用/重试数、可得用量及完整性，不把未知用量当0；结构化失败只附加回复/候选字符数与SHA256、固定结构类型和JSON错误代码/行列位置，不保存回复正文或片段、不伪造已解析结果；失败先收集已发页面结果并保留成功页正文（合计500000字符以内）、原页与失败页证据；仅上文“PDF 局部失败与本页补做”的受控路径可交付局部题稿，其余失败保持任务error，缺页不继续整卷拆题。失败资产由任务现有保留/回收流程处理，不立即删除；逐页有界重试与下述PDF整卷拆题重试各自独立，不扩展到最终疑点核验或其他AI任务。专项 `tests/test_pdf_vision_request.py`、`tests/test_pdf_page_vision.py`、`tests/test_pdf_region_vision.py`、`tests/test_pdf_figures.py`、`tests/test_pdf_inspector_flow.py`。`diagnostics.pdf_layout.joint_visual_calls` 与 `visual_calls` 分别记录联合识图和单独配图核对，`pdf_joint_usage` 只汇总实际可得的完整用量字段，缺失不能伪报为 0。核对报告通过 `pdf_review_items` 列出具体原题号/页码/原因并可跳转题卡；清单缺失或不全时从当前题卡的 `source_review.required` 补齐，只有唯一 `source_matches` 或显式来源元数据才可补原题号，未知或冲突时显示题卡序号，不凭数组次序虚构原题号。局部对照 `affected_questions` / `scope` 区分确定题、可能涉及多题和尚未确定题号的页面。内部候选 ID、覆盖百分比留在诊断数据，不直接代替教师可理解的说明。专项为 `tests/test_pdf_layout.py`、`tests/test_pdf_figures.py`、`tests/test_pdf_layout_frontend.py`。

<!-- S5 id=246 source=AGENTS.md L300 owner=ingestion/pdf action=证 type=历史证据 -->
### L300 · 历史证据

- **默认原页疑点核验**：智能图文默认开启“自动核对疑点”，网页、上传 API 及内部任务的 `pdf_verify_suspicions` 缺省均为 `true`，显式关闭仍有效，文字优先和全页识图保持原流程。最终后处理完成后，来源唯一且原页完整的题干及原版答案公式差异、文字位置疑点先交 `qsmith.pdf_source_verify` 对照原 PDF 页面；提取 Markdown 仅作索引，不能要求公式文字已经相同才允许视觉检查。原版答案须有独立精确来源范围及完整页图；来源冲突、未知公式编号、残留缺失占位、图量变化及裁剪风险继续保留说明。候选图片证据完整且来源唯一时，同图量的路径/位置疑点可交模型逐图对照。每批最多8题/4页、单题源文与结果合计8000字符、每批24000字符及4096输出token，每份最多8批；每题首次核验最多进入一批、不重试失败请求。新本地题稿传 `allow_repair=False`，明确差异保留给用户就地校对，不能自动改写首次稿；下述有界修正仅保留给已允许修正的历史兼容路径。失败不丢弃题卡，不伪造通过；未核验原因须可查看。

<!-- S5 id=249 source=AGENTS.md L303 owner=ingestion/pdf action=证 type=历史证据 -->
### L303 · 历史证据

- **自动核验通过与失效**：模型必须逐项返回题目ID、原题号、原页号、等价/不同/不确定及具体原页依据，并明确核对题目身份、完整性、数学条件、选项小问、配图和答案六项；响应须正常结束且为完整严格JSON（可有完整代码围栏，兼容完整根数组）；重复JSON字段、截断、未知/无法归属ID或全局证据变化整批拒绝。明确归属的单题漏项、字段错误或重复ID只保留该题，其他有效结论逐题采纳，记录 `invalid_items`；混合结果为 `partial`，`checked` 仅计有效结论。ID、快照与本地证据再次校验后，六项全部为真才可解除对应题目的已核验疑点。单次核验不得直接改写题干/答案；修正必须经过下述独立复核，不得因提取文和结果相似而覆盖原页真实差异、图位问题、来源歧义及原答案来源保护。原 `source_review` 理由/摘录继续保留，并记 `verified_by=vision` 与核验模型/依据/快照；`pdf_source_verification` 单独记录调用和真实用量，不并入首次联合识图用量。最终待核对数量和题卡提示须按视觉核验后的 `source_review.required` 计算，已通过项仅留默认折叠记录，不再播报旧的公式缺失诊断。前端用独立WeakMap绑定收到的当前题干/解析；任意编辑后失效，撤销编辑或重绘不能复活旧确认，无input事件的静默变更也须撤销旧核验标签。核验标签失效不阻止选择或导入；批量补答仍由用户原有独立开关控制，默认关闭；来源提示不拦截用户已选择的批量或单题生成，不自动再次付费核验。专项为 `tests/test_pdf_source_verify.py`、`tests/test_pdf_source_verify_flow.py` 与 `tests/test_pdf_layout_frontend.py`。

<!-- S5 id=254 source=AGENTS.md L308 owner=ingestion/pdf action=证 type=历史证据 -->
### L308 · 历史证据

- **任务资源生命周期**：运行任务记录的完成结果默认保留 1 小时供前端导入；PDF 工程另外按上文七天保留并保护工程引用资产。仍在使用且有未保存题目的前端结果通过 `POST /api/tasks/{task_id}/retain` 每 60 秒续期。续期独立记录，不改变终态、进度、updated_at 或结果证据；取消/失败任务不能续期，容量淘汰不得移除有效租期内的完成结果。停止续期后到期或无租约容量淘汰时，登记的 PDF 页面、截图等临时资产转入可恢复保留区，原图片地址仍可恢复，但已过期任务的裁图/结果接口不保证保留。手动裁图生成的新资产必须追加到同一任务记录。

<!-- S5 id=259 source=AGENTS.md L315 owner=ingestion/pdf action=证 type=历史证据 -->
### L315 · 历史证据

- **历史混合/全文并发协议与共享名额**：新本地题稿分类复用 `pdf_split_request_slot` 的全局及同供应商最多2个文字请求名额，但不启用题文重生成。旧 `pdf_hybrid_plan` / `pdf_split_parallel` 保留完整题干、原答案及跨页/跨题/共图闭包证明，最多32组；只有至少2个已认证闭包、待拆正文不少于256字符的混合计划才启用两路，最多2次首请求及全卷共享1次修补，开始并发后无额外全文付费回退。`pdf_full_context_split` 的历史完整上下文路径要求明确正文分区、唯一答案分区及1..N原题号证据，每次仍发送完整来源，只限制返回题号；不等于本地正文复用，也不能称为token减量。成功范围可缓存，最终按原源位置排序，`completed_groups`包含`reused_groups`；取消、来源/教材/私证/资产变化停止采纳。以上保留协议不得因新题稿本地边界或分类失败而自动启用。Word共用 `source_hybrid_request` 保持原预算与保真规则。实际usage须区分首次识图、分类及历史题文生成，不按字符估算节省。专项保留 `tests/test_pdf_source_scopes.py`、`tests/test_pdf_hybrid_plan.py`、`tests/test_pdf_transcription_scopes.py`、`tests/test_pdf_hybrid_safety.py`、`tests/test_pdf_split_parallel.py`、`tests/test_pdf_full_context_split.py`，并回归Word混合链路。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=166 source=AGENTS.md L217 owner=ingestion/pdf action=检 type=脚本化 -->
### L217 · 脚本化

- **Word结构完整性与PDF空白页**：Word按段落样式及 `basedOn` 继承恢复自动编号，直接格式与显式禁用优先；原生绘图、图表、组合图或未消费的可见载荷必须保留范围诊断，全部可提取位图组件保留，未转换整体布局不能认证为完整。结构风险与公式风险分开，未归属风险仅显示全局说明，原件可通过任务绑定下载。PDF仅在本地结构与实际像素共同证明确为空白时跳过该页，并保留原页码；OCR空文本不能作为空白证明。永久HTTP/认证/配置错误不追加整卷回退；明确异常结束状态不得接受为完整拆题，缺少结束字段的既有兼容另行保留。专项为 `tests/test_document_task_store.py`、`tests/test_document_task_recovery_api.py`、`tests/test_formula_notices.py`、`tests/test_docx_style_numbering.py`、`tests/test_docx_visual_payloads.py`、`tests/test_pdf_pipeline_resilience.py` 与导入恢复前端/浏览器专项，集成与浏览器测试必须在无正式数据或凭据的源码副本执行。

<!-- S5 id=171 source=AGENTS.md L222 owner=ingestion/pdf action=检 type=脚本化 -->
### L222 · 脚本化

- **PDF 解答生成一致性**：PDF 拆卷阶段仅提取原版答案；任务结果携带 `generate_answers`，前端在勾选时以最多 3 并发逐题调用 `/api/ai/solve` 补齐空答案，任何非空原版答案（含单字母/数字）均保留。PDF 卡片与自动补全使用单题编辑器相同的解题模型、思考开关和 `build_ai_solve_prompts`；接口未传模型时读取 `PREFER_SOLVE_MODEL`。批量失败须逐题提示并汇总真实成功/失败数，不得误报全部成功。

<!-- S5 id=190 source=AGENTS.md L244 owner=ingestion/pdf action=检 type=脚本化 -->
### L244 · 脚本化

- **物理文字证据完整性**：本地数学恢复和局部识别规划不得静默跳过缺失/空/无效的文字块 `lines`、行 `spans` 或原生字符证据后仍声明完整；证据残缺时沿用既有整页视觉路径，不能按 bbox 猜补正文。合法非文字图片块保持既有处理边界。专项 `tests/test_pdf_missing_line_evidence.py`。

<!-- S5 id=191 source=AGENTS.md L245 owner=ingestion/pdf action=检 type=脚本化 -->
### L245 · 脚本化

- **非排版控制字符证据**：原生 PDF 文本含 C0、DEL 或 C1 控制码时（保留 Tab/LF/CR）不认证为可靠正文，保留原文字和内容无关原因，转现有 OCR；不把源码字面 `\x00` 当实际控制码，不删除或猜补数学字符。专项 `tests/test_pdf_native_control_evidence.py`；这属于故障注入证实的防御边界，不代表用户真实PDF已复现该缺陷。

<!-- S5 id=192 source=AGENTS.md L246 owner=ingestion/pdf action=检 type=脚本化 -->
### L246 · 脚本化

- **双栏假表质量门**：只有唯一原页题号与正文前缀、两个明确独立物理栏、各栏真实上下次序都被原生 Markdown 的跨题 pipe 表逆转等共同证据成立时，才标记坏页并交已有 OCR；不要求题号数值升序，不凭多栏、稀疏或行宽拒绝真表、合法逆序题表或正常 row-major/column-major 排版。不改原生正文，保留原因。专项 `tests/test_pdf_multicolumn_native_order.py`。

<!-- S5 id=193 source=AGENTS.md L247 owner=ingestion/pdf action=检 type=脚本化 -->
### L247 · 脚本化

- **被覆盖旧字的原生诊断**：仅对无旋转、默认 CropBox、绘制资源和裁剪关系可明确证明的页面，按真实绘制 `seqno`、单一完整不透明轴对齐填色矩形、完整包含的文字 span 及其原文唯一出现共同识别“原生文字包含后绘制覆盖的旧字”。发现后转既有 OCR，原文及原因保留，不删字、不猜替换值；数学叠印、透明/部分覆盖、先绘底色、Form/可选层/未知资源及复杂 clip/group 不参与推断。路径、框、文字、比较次数与单页 0.1 秒预算有界，未适用/资源不足不代表全面可见性检查通过。原生几何文档在本次提取阶段复用并正常关闭，数学修复后仍须复查，不能重新认证已证明遮盖的旧字。专项 `tests/test_pdf_native_paint_visibility.py`。

<!-- S5 id=196 source=AGENTS.md L250 owner=ingestion/pdf action=检 type=脚本化 -->
### L250 · 脚本化

  - **原生引擎版本与边界**：`requirements.txt` 固定 `pdf-inspector==1.26.1`；`/healthz` 的 `pdf_inspector_version` 为服务进程载入时版本，用于区分已安装与已重启生效。仅调用原生提取 API，不启用上游 `process_pdf_with_ocr` 或下载其 OCR 模型/运行时；继续沿用本项目已有视觉服务。逐页结果的 `ocr_reason` 保存为 `inspector_ocr_reason`，不能把上游拒绝原生提取与本地质量检查混为一谈。

<!-- S5 id=203 source=AGENTS.md L257 owner=ingestion/pdf action=检 type=脚本化 -->
### L257 · 脚本化

- **当前 PDF 流程的受控增量与验证**：在上述原版主路由上接入同请求知识点分类、用户标题优先、协作取消/资源回收保护及下述用户授权的局部失败处理；有输入标题时按原样作为题目来源，空标题才采用识别标题或文件名。OCR 收集线程用有界轮询检查取消，及时释放导入工作槽；已发出的网络请求继续遵守既有超时与并发名额，不声称网络请求已被强制中断。`TaskManager.record_cleanup` 在 TTL、容量驱逐及显式移除时独立释放任务持有的上传原文，不依赖是否生成临时图片。新增专项 `tests/test_document_runtime_cleanup.py`。原版流程验证使用 Python 3.10/3.14 一致的 AST 序列化（仅忽略空 `type_params` 等无语义版本差异），保留主路由、默认并发与配置容量、提示及模块边界检查，仅允许上述明确增量；停用的工程/v2/恢复集成测试由 `tests/pdf_feature_contract.py` 按实际功能开关区分，仍可用的组件单元测试及当前上传/保存路径继续执行，不为通过测试重新启用实验流程。

<!-- S5 id=204 source=AGENTS.md L258 owner=ingestion/pdf action=检 type=脚本化 -->
### L258 · 脚本化

- **PDF 解析容错（2026-10-28）**：在现有主路由上增加正文优先的局部容错，不重新启用实验工程或增加请求额度。联合页面及智能图文区域返回的 JSON 中，安全非空 `markdown` 独立有效时，缺失或类型不规范的 `figures` / `ignored_candidates` 置为空列表，`page_complete` 缺失或异常置 `false`；辅助合同不完整时保留正文、合法图位及明确核对提示，不猜框、不认证完整。此容错仅适用于当前普通识图入口；历史归档恢复与 v2 片段协议仍要求 `page_complete` 为严格布尔值，缺失、字符串、数字及其他类型均拒绝。仅缺省 `finish_reason` 可在后续 JSON/正文校验成功时兼容，明确截断、未知结束状态、过滤、无效 JSON、正文图片路径和未知字段继续拒绝；区域 ID 仍须唯一且完整覆盖。`request_pdf_paper_completion` 的默认解析器单独启用逐题接收：完整回包中的非对象、空题干或非法答案项不拖掉其他有效题卡；`pdf_question_validation` 仅记录回包序号、固定原因和接收/拒收计数，整批标为 `partial`，界面显示未生成题卡数并提示对照原页检查漏题，不把回包序号当原题号。全部无效仍失败，Word/TeX 默认解析器及显式截断/取消/来源与图片校验保持原规则；局部成功不自动重拆或追加模型调用。原版来源基准继续保留，本次模块与主路由增量须经精确冻结契约及行为回归验证；专项为 `tests/test_pdf_page_vision.py`、`tests/test_pdf_region_vision.py`、`tests/test_pdf_paper_completion.py`、`tests/test_pdf_partial_question_http.py`、`tests/test_pdf_layout_frontend.py` 与 `tests/test_pdf_original_cloud_flow.py`，HTTP 测试仅在无真实库/凭据的临时源码副本运行。

<!-- S5 id=205 source=AGENTS.md L259 owner=ingestion/pdf action=检 type=脚本化 -->
### L259 · 脚本化

- **PDF 局部失败与本页补做（2026-10-25）**：普通成功主路由与4路并发不变；全部选页识别失败时保持`error`并记录失败页，不拆题、不追加请求，不能冒充局部成功。`qsmith.pdf_partial`只在确有成功页且部分页识别失败时提取同一成功页内、前后题号及现有严格结构解析能封闭的内部原文题块；页首尾、图片依赖、共享题干/跨题引用、结构不闭合及其他歧义留在逐页原文隔离范围，不跨缺页拼题、不猜答案或知识点。题稿保留原文与源范围SHA，`source_review`为advisory并明确尚未视觉核验；题型/难度/教材位置未确定时须正常选择后入库。检查点仅留在当前进程任务内存，绑定原文件、选页、设置与教材目录，不写工程或PDF持久草稿；公共状态隐藏私有检查点。`can_resume`仅对有失败页的真实检查点放行同任务显式补做，复用成功页面并验证转录哈希，不自动重发未知请求；取消、源/目录变化及重复运行继续拒绝。补做后沿用原完整拆题与来源核对，累计机器稿以稳定源卡ID合并，重复/歧义题号隔离；前端按同任务ID保留人工编辑、勾选与已导入回执，仅追加新卡，合并前等待保存完成并阻止过期回包。此窄路径不重新启用停用工程/本地组题模式，不提供跨刷新或重启恢复。专项为`tests/test_pdf_partial_recovery.py`及原版PDF/云会话、任务取消与隔离浏览器回归；原版AST与本次明确增量采用固定已审阅快照，不动态生成期望。

<!-- S5 id=206 source=AGENTS.md L260 owner=ingestion/pdf action=检 type=脚本化 -->
### L260 · 脚本化

- **PDF 测试分支的调度、拆题续跑与提前校对（2026-11-17）**：先预检选页和原生分流，原页 PNG 与详情图按页准备并接 `pdf_request_pipeline`，PyMuPDF 由任务线程持有，视觉请求沿用现有的全局名额、权重预算、原页序及提示。整卷文字请求可恢复失败时，在原任务保留私有阶段数据，拆题材料上限为 4MiB，显式「重试拆题」校验 PDF、选项、教材及原页和配图的哈希，单次只补发同一阶段的一个文字请求；该检查点受任务生命周期约束，不写本地工程，不处理永久 HTTP 或内容过滤错误。题卡已整理而原页核验仍在运行时，同一任务可先编辑；入库在核验结束或显式停止后开放。最终结果按服务器发出的题卡身份对照机器稿，人工修改保留，相关修正作为候选。原页与已注册裁图在提前校对期间及停止核验后按任务正常回收。验收对照文字卷、扫描卷和混排卷，记录首个视觉请求、首次可校对及全部完成，并检查公式、原答案、原页序和裁片。专项为 `tests/test_pdf_original_cloud_flow.py`、`tests/test_pdf_cloud_upload_http.py`、`tests/test_pdf_source_verify_flow.py` 和 opt-in 浏览器的 `tests/test_pdf_cloud_session_browser.py`。

<!-- S5 id=208 source=AGENTS.md L262 owner=ingestion/pdf action=检 type=脚本化 -->
### L262 · 脚本化

- **PDF 原生二维公式质量门**：常规原生分流接通 pdf_native_math_quality 的空运算项、游离分式碎片和同一数学行孤立上标检查；有原页小字号上浮字形且原生稿把幂次拆为正文数字时同样分流。HTML 上下标只在诊断副本转为探针字形，保护代码、URL、TeX 字面及可信数学内容。即使 pdf-inspector 认可文字层，该页也须沿现有局部或整页识图路径处理。原始文字和原因保留，合法本地恢复仍须通过相同质量门。专项 tests/test_pdf_native_math_quality.py。

<!-- S5 id=209 source=AGENTS.md L263 owner=ingestion/pdf action=检 type=脚本化 -->
### L263 · 脚本化

- **PDF 原生行级跨栏融合质量门**：`qsmith.pdf_inspector_helper` 在原生 Markdown 上增加行级跨栏检查，直接使用原页水平文本行的几何位置。两类证据会进入 `needs_full_vision`：同一水平行上左右分离的物理文本行被合并进同一条 Markdown；单条物理行中间出现靠近页面中线的栏间大空隙，且两侧都包含实质文字。只有同一条 Markdown 行确实同时包含两侧文字时才判定，题号或题组标题是强证据，纯正文证据至少需要两组独立配对。页眉页脚、页码、填空横线拆出的标点碎片以及 `find_tables(use_layout=False)` 识别到的真实表格不参与判定。命中后跳过区域补丁，直接整页识图；本地公式修复也不能清除该路由。专项为 `tests/test_pdf_native_quality.py`，覆盖双栏融合、单栏填空碎片、真实表格和正常单栏页。

<!-- S5 id=212 source=AGENTS.md L266 owner=ingestion/pdf action=检 type=脚本化 -->
### L266 · 脚本化

- **PDF工程删除与即时刷新**：显式删除在共用5秒预算内等待短暂打开/保存租约，等待时不得持有阻止原读写完成的线程锁；取得排他租约后重新读取活跃任务，等待期间新绑定的任务同样禁止删除。终态已发布但future尚未结束的落盘收尾仍受保护，真正运行中的解析不得强删；定期过期清理继续非阻塞跳过占用工程。工程目录安全删除成功即返回，图片引用核查在响应后的后台执行，保留原有跨工程、正式题库及资产锁保护；清理失败不得反报工程删除失败。前端删除中禁重复并协调同工程在途保存，成功立即移除条目、清理本机对应副本，迟到列表不得恢复已确认删除项；失败保留工作稿与条目并恢复正常保存，不清除已切换到的其他工程。专项为 `tests/test_document_project_delete_concurrency.py`、`tests/test_document_project_delete_http.py` 与 `tests/test_document_project_delete_frontend.py`；真实页面反馈使用 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_document_project_delete_browser.py`，仅在无用户数据的源码副本中模拟临时工程。

<!-- S5 id=213 source=AGENTS.md L267 owner=ingestion/pdf action=检 type=脚本化 -->
### L267 · 脚本化

- **首次机器稿修订与截图字段锚点**：服务器首次自动物化工作稿的CAS 0→1必须保存受工程清单哈希验证的 `mathbank.document-project-initial-revision.v1` 凭证，绑定工程/任务/当前完整稿SHA；状态与打开接口仅在当前稿仍匹配时返回。前端仅凭同工程、同任务且本地修订仍为0的有效凭证更新到1，保留本地正文/原答/插图和Dirty；在途旧PUT至多据此重试一次，普通人工保存后凭证失效，不能盲信任意新修订或409.current_revision。手裁按 `content` / `answer_markdown` 独立绑定目标；待补配图仅由精确唯一来源范围推导题卡、字段和唯一占位，字段内原位替换，不跨题干/答案按同名“图1”猜配。无唯一占位时由用户选择字段和原文光标位置，不删除所选文字。重复裁同一槽位替换此前手工图，人工记录不冒充AI通过；回包须匹配题卡ID、工程/任务、导入代次、弹窗会话、原页及两字段编辑快照，已切换/编辑时不覆盖。专项为 `tests/test_document_project_initial_revision.py`、`tests/test_pdf_figure_field_binding.py`、`tests/test_pdf_manual_crop_target_frontend.py`，真实页面用 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_pdf_manual_crop_target_browser.py`。

<!-- S5 id=214 source=AGENTS.md L268 owner=ingestion/pdf action=检 type=脚本化 -->
### L268 · 脚本化

- **工程磁盘格式与导航复用**：原文件保存在私有工程的 `source.bin`，`manifest.json` 记录原文件名、SHA-256、有效版本、阶段回执及到期时间；教材、识图稿、不可变题卡基线和可编辑工作稿均为有界 UTF-8 JSON，题干/原答案字段保留 Markdown/LaTeX，PNG 资产独立保存并以URL和哈希引用，不内嵌base64。正常修改经页面编辑和修订号校验原子保存（临时文件、fsync、replace），先提交新manifest再回收不再引用的旧工作稿；不手工覆盖带哈希的首次来源。原页PNG复用必须在完整检查点、原PDF/设置及所有资产字节哈希校验之后，绑定物理页号、150DPI及原PDF SHA；历史工程仅允许明确layout页图或唯一规范导航名，歧义则本地重渲染。补识缺页时高清详情文件名沿用已验证导航的任务/页号绑定，不能因新运行task_id而静默退回低清图，也不能放宽跨任务详情校验。专项为 `tests/test_pdf_navigation_cache.py`、`tests/test_pdf_navigation_flow.py` 与 `tests/test_pdf_request_pipeline.py`。`pdf_navigation_cache` 记录本轮复用/渲染页数，`pdf_request_pipeline` 记录本轮实际准备/提交，不能从旧accepted缓存覆盖本轮诊断。工程目录不常驻内存，最后打开/保存/处理续期7天，到期清理继续保护正式题库引用资产。

<!-- S5 id=216 source=AGENTS.md L270 owner=ingestion/pdf action=检 type=脚本化 -->
### L270 · 脚本化

- **PDF 首轮结构化识图题稿**：新上传的智能图文工程在所选非空页全部需要视觉转录时，检查点固定 `transcription_protocol=qsmith.pdf-page-fragments.v2`。同一次视觉请求仅输出一份有序 `blocks[].text`，同时声明题干、原答案、答案表、说明、页脚或附录角色、原题号及跨页关系，不再重复输出全页 Markdown；该协议仅接完整页视觉请求，不能混入v1局部识图结果。`pdf_page_fragments` 校验后按原文顺序拼接，服务端侧车仅存块ID、范围、文字SHA、题号/角色和图槽归属；原始回复先归档，块级公式、选项或控制字符问题只保留本块疑点，不能遮住后续题或触发全卷文字重生成。`pdf_fragment_sources` 只在唯一图槽、真实PNG哈希和已通过的裁片回执同时成立时派生替换，原稿不改；`pdf_fragment_draft` 根据明确块关系组装标准题卡，逐项保存来源范围与仅去题号前缀的回执，不重新用全卷数学遮罩猜题号。跨页续接须同角色、同号兼容、唯一页边关系及相邻物理页（可跨服务器确认空页）；缺页、冲突、无法证明的续文保留在 `unresolved_ranges`，不得并入最后一题。完整可见且唯一的新题号与错误 incoming 标记冲突时可独立成卡并保留元数据疑点，不能据此强拼前题。首次接受页立即落盘。已取得答案页且其之前所有选中物理页均到达时，可先将已到达来源保存为标准partial题卡开放校对，明确列出仍在识别的页；不能等慢答案页才保存题干，也不能把部分稿报完成。该早期预览每任务只展示一次，后续分类/完整来源结果继续按原CAS和候选保护人工修改。明确原答案块混入一个或多个连续新原题号时，仅在独立唯一原题干、无重复原答头、块内非公式/代码范围及真实页边关系共同证明后派生子范围与SHA回执；原块不改并保留待核对。单侧跨页提示还须由下一连续独立原答头证明，严格同页连续的无号原答尾可派生续接；缺页、context阻断、重复号或边界歧义均不推断。合法编号头的错误续页标记不能让整题丢失，已证明部分保留为partial，未知续文单独保留。先落原稿与可编辑预览，再核验配图/补分类；`new_body_generation_calls=0`。本地片段规则升级仅重建机器候选，可复用仍匹配的分类缓存，不重新识图或生成题文。`pdf-fragment-draft.rules.v4` 可将完整标准栏目说明且紧邻同页可靠题头的误标块派生为context；同页唯一答案头N、紧邻无号尾和独立头N+1共同证明时接回答案尾，明确同页下一独立头还可纠正错误出页标记。所有派生保留原块SHA/范围/原edge和回执，不改首次文字；重复号、context阻断、跨页/缺页、未知角色或范围不邻接不得据此拼文，歧义尾仅联动候选题卡待核对。专项 `tests/test_pdf_fragment_local_repairs.py`。原生/混合页及旧v1工程保持原协议，不自动升级或重识图；恢复v2必须复用已接受的v2块与原页，不由新版原生提取覆盖。人工逐页稿不伪造块身份，人工题卡及CAS保护继续有效。专项为 `tests/test_pdf_page_fragments.py`、`tests/test_pdf_page_fragment_request.py`、`tests/test_pdf_fragment_draft.py` 与隔离主路由 `tests/test_pdf_fragment_draft_http.py`；协议/题数通过不能代替原PDF数学和真实裁片核对。

<!-- S5 id=219 source=AGENTS.md L273 owner=ingestion/pdf action=检 type=脚本化 -->
### L273 · 脚本化

- **旧v1独立结构普查与数学定界符串配保护**：`pdf_local_draft.rules.v3` 在代码、完整TeX原子结构和合法独立/多行数学保护下独立普查题型分节、声明题数、原题号及答案分区，再与全卷数学遮罩对账；不能只因可见1..N连续就认定全卷完整。只有声明题数与原题号、或题号与原答案互相证明边界时，才在结构副本按已证明边界重新扫描行内数学，防止单个多余`$`跨题串配遮住后续题号与答案标题；原文、答案及定界符逐字保留，单题源公式疑点作advisory。不能证明时保留精确manual范围并标partial，不能把后续整卷吞进最后题卡再报完成。`structure_census`记录独立/遮罩/最终题号、声明题数和是否恢复边界。旧local完整缓存若规则版本较旧，先用纯本地普查复核；已证明题号/答案覆盖缺失才拒绝该机器缓存重建，历史完整稿及不同legacy工作流继续直接复用，原始回包/范围缓存身份不变，校验异常不触发付费重试。结构修复后无人工工作稿时用CAS另存修正工作稿、保留原机器baseline；已有工作稿或并发编辑一律保留并提供候选。前端只有新正文/答案/来源/图片与上一机器基线一致时才仅合并分类，规则重建的未编辑卡可更新，人工卡保留完整候选；不能把结构重建永远当作元数据更新留下旧吞卷正文。专项包含 `tests/test_pdf_local_draft.py`、`tests/test_pdf_fresh_recovery_http.py`、`tests/test_document_project_parse.py`、`tests/test_document_project_rebuilt_working_draft.py` 及本地题稿前端/浏览器回归。

<!-- S5 id=220 source=AGENTS.md L274 owner=ingestion/pdf action=检 type=脚本化 -->
### L274 · 脚本化

- **首次 OCR 原始回包落盘**：`pdf_vision_request` 在HTTP200外层JSON解包后、结束原因/内层JSON/页面字段校验前调用可选 `on_response`；`pdf_ocr_archive` 把完整原响应（含截断内容或不合规字段）保存为私有内容寻址阶段，绑定原PDF、原页PNG和实际请求payload摘要。只存摘要、安全模型参数与响应，不复制请求图片base64或凭据。原始回包明确 `accepted_source=false`，不能直接冒充成功识图或原PDF已核验；归档失败仅记录错误类型，不扩大模型重试预算，取消正常传播。正式工程的联合、区域及强制整页识图均接此钩子。专项 `tests/test_pdf_ocr_archive.py`、`tests/test_pdf_vision_request.py`、`tests/test_pdf_page_vision.py`、`tests/test_pdf_region_vision.py`。

<!-- S5 id=221 source=AGENTS.md L275 owner=ingestion/pdf action=检 type=脚本化 -->
### L275 · 脚本化

- **OCR 已知诊断扩展与零识图恢复**：联合识图的五个核心字段、正文/图位/来源仍须完整校验。仅额外允许有界非空 `WARN` 字符串与严格布尔 `review_required`；后者若为精确字符串 `"true"` / `"false"`，只追加格式核对说明，不转布尔、不提升完整度、不清原警告。其他未知字段、正文别名、缺核心字段与截断回复仍拒绝。`pdf_ocr_protocol_recovery` 可在明确继续工程时，从该工程已归档的完整 HTTP200/stop 严格JSON重新验证因上述已知扩展被拒的缺页，绑定原PDF/封存检查点/物理页/导航PNG/归档来源轮次的实际失败attempt及响应SHA。来源轮次可早于当前继续轮次，但后续取消或未知请求记录必须保留，不能据此重发或伪造成功；任务重绑须保留最新历史诊断，恢复前的诊断与检查点须同次强制持久化，避免节流后读到旧记录。存在完整已知诊断扩展候选却未能安全恢复时，必须在OCR排队前停止，不能静默回退付费重识。仅写派生工作副本和恢复回执，保留原始失败、原回包及 `page_complete=false`；不把恢复稿冒充已核验原PDF或原请求成功，不认证转录私有见证，不额外请求OCR。原始截断、循环、缺字段、未知图/路径、歧义及哈希变化不得借恢复采纳。专项为 `tests/test_pdf_ocr_protocol_recovery.py`、`tests/test_pdf_page_vision.py` 与本地工程HTTP恢复验证。

<!-- S5 id=224 source=AGENTS.md L278 owner=ingestion/pdf action=检 type=脚本化 -->
### L278 · 脚本化

- **旧来源块工具与OCR质量门**：`document_project_pipeline` / `pdf_local_request` / `pdf_local_structure` 的来源块协议v2继续作为兼容工具和历史诊断读取路径，不作为正式工程默认拆题器；旧 `page_issues` / `blocked_scopes` 不能覆盖当前原算法或并发题组诊断。工具保留原题界与完整嵌套表格、跨页续文及原文，失败不按答案倒造题干。`qsmith.pdf_transcript_quality`只将明确的重复未闭合choices/空选项等列为识图质量失败；单一页末跨页choices只提示。质量错误在原先最多2次POST预算内重试，最终仍为完整stop/严格页协议而仅内容质量不合格时保留原包作人工页，attempts仍记录失败，不冒称OCR成功；截断、非法JSON、未知路径/身份或图位错误不得用这一分支采纳。

<!-- S5 id=225 source=AGENTS.md L279 owner=ingestion/pdf action=检 type=脚本化 -->
### L279 · 脚本化

- **坏页识图缓存恢复与旧拆题协议迁移**：`qsmith.pdf_transcript_recovery`只对明确坏页生成独立工作副本，优先当前好页和真实人工编辑；可读取同PDF SHA、同物理页及相同原页PNG哈希的历史工程/仍在TTL内的运行任务，封存checkpoint与所引用题图字节均须校验。旧预览已删除时，仅能用字节哈希相同的当前原页图作见证，恢复布局及后续任务重绑均指向当前导航，不能忽略缺失/已变题图。恢复清单仅登记实际题图，不得将档案中的历史导航URL全部当成当前必需资产；缺失且不在封存回执中的旧页面/详情缓存可重新渲染，已封存资产和题图仍须严格校验。恢复稿及来源回执另存，首次prepared原文不改写、不冒称原PDF已核验；本机已有逐页稿与处理前原稿完全相同不算人工编辑；须在补识图前冻结这个比较基线，不能拿新识图结果反向将未改旧稿判成人工覆盖。旧公式锁拆题输入只有在原文逐字相同、旧模型输入及哈希可由原namespace完整重建时，才允许先归档旧输入及accepted结果，再迁移至当前工程的公式锁输入；历史来源引用缓存继续保留核对，不作为新拆题的默认输入。其他差异继续明确报错并保留工程。专项增加 `tests/test_pdf_transcript_quality.py`、`tests/test_pdf_transcript_recovery.py`、`tests/test_pdf_split_protocol_upgrade.py`、`tests/test_pdf_project_repair_flow.py` 及真实轮询/人工保存/零题入口的隔离浏览器回归。

<!-- S5 id=226 source=AGENTS.md L280 owner=ingestion/pdf action=检 type=脚本化 -->
### L280 · 脚本化

- **PDF 入库回执**：schema v14 通过备份优先迁移新增 `document_import_receipts`，工程题卡 ID、规范化持久字段哈希和题目 ID 在同一 SQLite 事务提交。重复提交同一题卡同一内容返回既有题目；内容已变或草稿冲突返回 409，已删正式题返回 410，不重复新建；响应丢失后可重试。完整备份/恢复计入回执。专项为 `tests/test_document_projects.py`、`tests/test_document_project_api.py`、`tests/test_document_project_pipeline.py`、`tests/test_document_project_import.py`、`tests/test_pdf_local_structure.py`、`tests/test_pdf_local_request.py`、`tests/test_document_projects_frontend.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_document_projects_browser.py`；集成验证必须使用无真实库/图片/凭据的源码副本。

<!-- S5 id=228 source=AGENTS.md L282 owner=ingestion/pdf action=检 type=脚本化 -->
### L282 · 脚本化

- **数学图选项的伪表完整性**：宽表在明确四选项题头、至少三道独立题号、紧前图像选择题以及两格仅含互补完整ABCD标签等证据同时成立时，即使题号仍升序也拒绝原生放行。中文集合/定义域/设变量语境中的独立变量—`Î`—标准数集形状登记具体字体错码，不替换符号或猜原式；普通外语、统计表、代码和链接元数据继续保护。该页进入既有联合视觉转录/图位流程，不能从错误纯文本补造根号、分段式、绝对值或选项图片。专项 `tests/test_pdf_parallel_native_quality.py`，真实图选项仍须逐图核对原页。

<!-- S5 id=229 source=AGENTS.md L283 owner=ingestion/pdf action=检 type=脚本化 -->
### L283 · 脚本化

- **公式图片与页码判据**：`extract_pages_markdown` 使用零基页码，`extract_text_with_positions` 与旧整卷 `process_pdf` 使用一基页码，适配器必须显式转换。不能仅凭图片总数与美元符号数判公式丢失；位置证据须为多个独立行内图，且尺寸、同一文字行两侧邻文和数学语境共同成立。普通配图、装饰、小点、重复遮罩或缺少位置不能作为该判据。对行内公式图片还须按唯一左右正文锚点核查原位置内容，若每处已完整保留非空公式或图片引用则不因图片数量触发 OCR；缺失、空公式、占位符或锚点歧义继续回退，不能用全页美元数抵消缺失。此兼容不代表图片中的公式可被原生解码，必须用实际 Inspector 输出验证。空公式/空选项句式检查同样只看可见正文，按源码开始位置区分数学环境与代码/链接/HTML结构；数学环境内部的反引号、URL或属性文字不得屏蔽缺字符号，代码内部的美元字符串也不得反向当作公式。保护数学环境外的代码、链接目标及HTML属性；屏蔽代码或图片时保留非空位置，避免诊断副本反而制造缺失。英镑仅在与明确商品/价格标签直接绑定的金额位置按货币处理，其他位置的疑似关系符继续检查。专项 `tests/test_pdf_native_literal_boundaries.py`。修复页码后仍须识别跨题伪表格，不能放行实际错排原文。

<!-- S5 id=232 source=AGENTS.md L286 owner=ingestion/pdf action=检 type=脚本化 -->
### L286 · 脚本化

- **局部请求与归位**：`qsmith.pdf_region_vision` 一页多个裁片只发一次现有模型请求，可靠原文在本地按固定顺序拼回；文字优先仅请求转录，智能图文同时请求图位。结果须完整且唯一覆盖全部区域，未知/重复/缺失区域及截断明确失败，不自动追加整页付费重试。裁片坐标先还原为原页坐标，再复用全页图框验证和原生位图完整边界；配图占位按最终拼接偏移重新分配，跨区域同名图号不能串图。区域规划与失败保护专项为 `tests/test_pdf_native_regions.py`、`tests/test_pdf_region_vision.py`、`tests/test_pdf_regional_flow.py`。

<!-- S5 id=233 source=AGENTS.md L287 owner=ingestion/pdf action=检 type=脚本化 -->
### L287 · 脚本化

- **智能图文与版面证据**：`qsmith.pdf_layout` 收集原生位图显示位置、矢量聚类及文字块，统一为旋转后可见页的 0–1000 坐标；CropBox 与旋转必须通过真实 PDF 测试。可靠原生页继续保留其文字，仅在含图/疑似图时由 `qsmith.pdf_figures` 调用视觉定位。需要 OCR 的页由 `qsmith.pdf_page_vision.request_pdf_page` 在同一次请求中返回转录、占位与配图清单，后续裁图复用该布局，不得再逐页重复调用布局模型；`native_preferred`/`force_ocr` 兼容路径保持独立。联合模式仍复用现有识图模型、思考策略、HTTP 层和并发上限，不引入完整 MinerU。正文/JSON/截断无效时按逐页有界重试规则处理，最终仍无效则明确失败；仅图位协议无效时保留可用正文与待补占位，提示局部核对，不自动追加整页付费回退。任务保留 `qsmith.pdf-layout.v1`、原页号、图 ID、坐标、来源、原页预览与核对原因，不能以数量或模型自报置信度证明归属准确。

<!-- S5 id=234 source=AGENTS.md L288 owner=ingestion/pdf action=检 type=脚本化 -->
### L288 · 脚本化

- **首次PDF识图并发与输入预算**：`qsmith.pdf_ocr_capacity` 从进程环境读取 `PDF_OCR_CONCURRENCY`（默认4，1至12，非法值回退4），启动时创建唯一 `PdfOcrCapacity`。所有首次整页/局部/强制OCR在读取和编码图片前申请page lane；既有 `PDF_OCR_SEMAPHORE` 是同一对象的auxiliary facade，兼容acquire/release/with，辅助识图仍最多4路且占用同一总数，不能两卷各自再开一套总容量。并发页输入权重预算为96MiB，普通整页按导航和详情PNG实际大小，区域重编码保守至少预留24MiB且不超过预算；这是调度权重，不是总RAM硬上限，不改变单请求原图/像素校验。排队每250ms检查取消，退出和异常必须释放名额及权重；准备器仍在任务线程串行处理PyMuPDF，只把有界路径/字典交给请求线程。`pdf_ocr_capacity` 明确记录进程容量/活跃/历史峰值，不得把历史峰值当本轮HTTP实测；本轮 `pdf_request_pipeline` 记录实际worker与窗口，缓存命中不从旧结果覆盖这两项。本地修改后须用全新上传验证首次OCR，而非只测识图缓存；记录实际调用/重试/429/耗时和题卡完整性，不按排队波次推算固定倍数。专项为 `tests/test_pdf_ocr_capacity.py`、`tests/test_pdf_request_pipeline.py` 与 `tests/test_pdf_ocr_concurrency_flow.py`。

<!-- S5 id=235 source=AGENTS.md L289 owner=ingestion/pdf action=检 type=脚本化 -->
### L289 · 脚本化

- **独立配图定位并行**：`enrich_pdf_with_figures` 先在调用线程逐页准备纯字典版面信息（可复用 `page_layout_infos`），仅对没有联合识图布局且实际需要定位的页面并行发起HTTP请求；最多4个worker，各自获取既有全局 `PDF_OCR_SEMAPHORE`，外层不得先占名额，防止嵌套死锁。联合/局部结果直接复用，无图页不发请求。网络结果按原 `page_indices` 汇总，PyMuPDF文档/页面、图框验证、裁图与锚点归位仍在原调用线程按页序执行，不共享到请求线程。逐页诊断独立、进度单调，失败保留该页及其他已完成结果；collector每0.25秒检查取消，停止排队，观察所有在途future异常，不能因为等待一个1800秒请求而迟迟不结束任务线程。专项 `tests/test_pdf_layout_parallel.py`、`tests/test_pdf_figures.py`、`tests/test_pdf_inspector_flow.py`。

<!-- S5 id=236 source=AGENTS.md L290 owner=ingestion/pdf action=检 type=脚本化 -->
### L290 · 脚本化

- **联合模式的原生位图框**：若视觉结果为一个占位选择恰好一个已知 raster 候选，且该候选在全页仅被引用一次并由服务器确认不是扫描背景切片，使用经过校验的原生完整边界，模型框可为 `null`；保留 `native_box` 与原 `model_bbox` 供核查。候选未知、复用、多候选或矢量图仍须经过视觉框校验，不能借此放行重复图或无效边界；原生位图中的图(1)/图(2)可整体保留，避免不必要的拆图和丢图注。专项 `tests/test_pdf_page_vision.py`。

<!-- S5 id=238 source=AGENTS.md L292 owner=ingestion/pdf action=检 type=脚本化 -->
### L292 · 脚本化

- **OCR 配图占位身份**：服务端按原文为每个 `[插图待补]` 生成页内唯一 `slot_id`，视觉阶段优先选择已存在的占位；本地据原文偏移完成安全插入，不能让模型任意生成路径或偏移。同名占位、跨行四图选项仍按题意/选项上下文区分，不按候选的纵坐标序号机械对应。视觉转写可能把整页配图占位整体提到页首；只有原 PDF 文字块能证明图框位于同栏唯一编号题干或题组（`Questions N-M`）正上方附近，且题干正文明确引用“图中/上图”或间距足够近时，才把当前不在任何题目区间内的占位移动到对应题号后或题组标题后。单栏上下两题、双栏题组共享图、题组加右栏多题均按此规则处理；已经落在某个题目或题组区间内的占位视为转写阅读顺序可信，不移动；选项环境内占位不移动。题号重复、题组编号不在源文中唯一、图框与多个候选近乎等距、来源区间缺少图形引用且间距较远时保持原样并提示核对，不能按视觉顺序或数组下标猜题。视觉模型可能把某个选项的公式误报为配图；服务端用原 PDF 的 `detect_formula_blocks` 复核，只有全部声明候选均为矢量、裁框为公式尺度且与唯一公式块双向高覆盖时才判为公式片段并拒绝，不输出图片；位图或未被公式块证明的区域不得套用该拒绝。未知/重复 ID 必须拒绝或提示核对；无占位时继续精确前后锚点。只有已成功插入且明确绑定的占位才能清除。

<!-- S5 id=239 source=AGENTS.md L293 owner=ingestion/pdf action=检 type=脚本化 -->
### L293 · 脚本化

  - **配图裁剪与保守归位**：确认区域由 PyMuPDF 从原 PDF 渲染 PNG，保留组合线条和图中文字，最大 200 DPI、2400px 边长、400 万像素；拒绝非法/越界/接近整页图框。对于覆盖短句题目指令、且与任何原生矢量或位图候选均不相交的裁框，按正文误框跳过；图形候选证据缺失、扫描整页或裁框包含图形时保留原判断，避免误删图中文字。保留模型原框；模型明确指向的唯一原生候选与裁框覆盖至少55%时，可按该候选完整边界吸附，裁框落在候选内部至少70%且候选不大于原框2.5倍时同样允许吸附；模型未给候选时，仅一个覆盖至少60%且非正文的候选可自动吸附。候选覆盖多个正文段落、多候选无法唯一吸附或扩张过大时保留原框。吸附后只允许实际相交的短标注在有界增幅内补齐边缘并添加小边距，不能凭邻近关系扩到别题或用自动扩大掩盖半图错误。仅当原文前后片段精确且唯一定位时插图；题号与正文在原生阅读顺序中被倒置时，只有唯一题号标题和唯一正文前锚点共同证明才可在标题处插入；不得在公式、代码、标签、控制词或已有图片内部插入。Tagged PDF 的隐藏图片 `description` 只用于判断图片与题干对应关系，不进入正文，也不得作为正文屏障触发裁框相交告警；只有隐藏说明与相邻题干共同证明完整置换时才自动纠正图位。选项及表格内锚点必须保留，Markdown 表格图片不得用换行拆散单元格。图框重复、候选覆盖不足、较大候选被忽略、图内文字与正文可能重复、视觉请求失败或未能归位时保留原页和已裁图片，并明确待核对；不得用整页相似度猜配。专项 `tests/test_pdf_figures.py`、`tests/test_pdf_layout.py` 与 `tests/test_pdf_original_cloud_flow.py`。

<!-- S5 id=240 source=AGENTS.md L294 owner=ingestion/pdf action=检 type=脚本化 -->
### L294 · 脚本化

  - **原生公式结构复核与整页路由**：`qsmith.pdf_formula_review` 只在未走视觉转录的原生页检测可由字形几何或矢量线条证明的公式块，同页最多一次请求转录局部公式；每个块必须有唯一正文区间，字母覆盖、命令、括号、环境和区间不重叠均通过后才替换，无法确认时保留 `[公式待核对]`；原文已有可定位文本时仍保留为 `$...$` 数学片段，供导入页继续接受、修改或截图识别，不猜补缺失内容。原生页出现题号交错、正文散落在多个表格单元格或至少3个公式块无法唯一定位时，视为阅读顺序/转录结构失败，路由整页视觉识别并跳过区域局部修补，不能用局部公式补丁保留错序正文。选择题的选项公式即使没有数学字体、没有数字也要单独成为候选：同一页至少两个不同选项标号时，按标号边界切分选项槽（同一行的 A-E 也算），符号字体按 Adobe Symbol 码位还原 ω/θ，叠层分式按横线锚点取上下操作数。单个分式块的字形不超过 14 个时，回执的分子、分母必须与横线上下的可见字形逐字一致，上下颠倒、分母少字母、系数换边都会被拒绝并保留原文加 `[公式待核对]`；唯一例外是上下恰好互换的回执，按横线两侧的可见字形直接交换操作数后重新校验，通过才写回并记入 `diagnostics["pdf_formula_refinement"]["repairs"]`。操作数允许括号与正负号，横线横向容差只留 0.15 字高，紧贴分式的系数（`½Iω²` 的 `I`）不会被并进分母。题号在左页边只差千分之几磅，横向距离按整磅取整后才用“块上方最近”定位，避免浮点噪声把 Q21 的选项记到 Q20。整格都是正文以外字体排版的纯字母选项（`Fr`）同样进候选，普通文字选项保持排除。根号没有字符证据可核时状态为 `uncertain`：回执照常采用，但不打 `[公式待核对]`，只记入诊断。根号上盖的横线不再当作分式横线，否则相邻选项的字形会被并进上一个槽；同题同字母的矢量块与选项槽去重。题干锚点原来只取汉字，英文卷上所有几何守卫都是空匹配，现按拉丁字母回退，且无边框两列选项也能按列名还原成「列名: 值；列名: 值」，与有框表格同一形态。视觉转录页同样按「题号+选项字母」用几何证据改写 `\begin{choices}` 的对应项，未通过的回执保留模型原文且不插标记。`(A)` 括号式标号与 `A.` 同等作为选项边界；视觉转译把两列格抄成 `tabular` 时，按列定义之后的实参取格子，列定义里的 `@{}`、再套一层的 `@{\hspace{2em}}` 都不会混进内容。五个选项都改写后，只重复列名的独立标题行（`tabular` 块或 `##` 行）一并删除，`\begin{center}` 包住的标题表连环境一起删除，同一张表不会在选项外再显示一次；该还原只依赖原页几何与选项标号，因此文字优先与版面优先两条路由结果一致。公式复核会按整块重写选项，可能把已还原的两列选项再压平；合并最终页文本前会按同一份几何再还原一次，只处理按列名还原的选项，不重复插入带框表格的裁图。原生内容流顺序错乱时，运算符会紧贴等号而没有左操作数（`24 vt - = x Bt²`），这类页同样整页路由视觉识别，不靠事后猜公式顺序。专项 `tests/test_pdf_formula_review.py`、`tests/test_pdf_option_formulas.py`、`tests/test_pdf_native_quality.py`、`tests/test_pdf_inspector_flow.py` 与 `tests/test_pdf_original_cloud_flow.py`。

<!-- S5 id=244 source=AGENTS.md L298 owner=ingestion/pdf action=检 type=脚本化 -->
### L298 · 脚本化

- **提取方式与局部用量**：`diagnostics.pdf_extraction` 逐页记录原生/局部/整页方式、保留字符数和送识别面积；进度及结果报告明确三种页数，不将局部页描述成整页重识别。`pdf_regional_usage` 为局部请求的实际用量；智能图文时它是 `pdf_joint_usage` 的子集，不得重复相加，`regional_visual_calls` 同样是联合调用数的子集。图像面积和保留字符只作为本地规划指标，不能冒充token节省实测；没有真实供应商回包的区域验收只能声明本地/协议验证。

<!-- S5 id=247 source=AGENTS.md L301 owner=ingestion/pdf action=检 type=脚本化 -->
### L301 · 脚本化

- **首轮识图符号风险**：`qsmith.pdf_symbol_risks` 在最终PDF题干副本中保守标出圆弧语境里的裸双点符号、几何点名大小写冲突；只是可能需要看原图，不能凭词义补弧、命名惯例改字母或改答案。代码/URL/TikZ/锁协议及语境共用已有保护规则，风险绑定当前字段SHA、精确公式范围和现有唯一来源匹配快照；编辑或修正后旧提示失效。即使提取源与候选逐字相同，仍须按原页像素核看具体记号；继续使用原核验/修正预算，关闭开关不新增请求。没有唯一完整来源/原页证据时仅保留具体advisory，不造source_matches、摘录或原题号，不清其他疑点，不设强制确认。题卡后处理与图片独立复制后通过 `refresh_pdf_review_items` 只刷新说明，不能重新附图覆盖副本。专项 `tests/test_pdf_symbol_risks.py`、`tests/test_pdf_detail_flow.py`。

<!-- S5 id=248 source=AGENTS.md L302 owner=ingestion/pdf action=检 type=脚本化 -->
### L302 · 脚本化

- **候选图片视觉证据**：PDF/Word最终核验通过 `source_review_images.prepare_candidate_images` 将候选正文/答案实际可见的Markdown或 `includegraphics` 图片作为像素附件，与原页分开标识，并绑定题目ID、字段和出现顺序。只接受本任务传入 `candidate_image_paths` 清单内的上传临时图片，禁止外链、题库其他图片、符号链接、损坏/多帧图与格式伪装。图片按资源预算接纳：每题最多64种/64处引用、12MiB、800万解码像素及12000字符图片标签；每批最多96种、24MiB、1600万解码像素及18000字符图片标签，单图仍最多10MiB/400万像素。所有图片保持原始尺寸与字节，同路径附件去重但保留全部绑定；任一图无效或超限时整题不发送且不占后题预算，不能分图部分确认。分批同时核算完整提示、原页标签和图片标签文字，超限仅拆分尚未发送的批次。发送前后复核题文及图片字节指纹，变化时本批结果全部作废。图片数量按同一可见引用解析器核对，代码/注释/已知TeX字面环境中的引用不得算作图片。每字段图量相同的路径、顺序或位置差异可交模型对照；缺图、新增图、跨题干/答案移图、未知引用及已有裁剪风险不得据此放行。专项 `tests/test_source_review_images.py`、`tests/test_source_review_results.py`。

<!-- S5 id=250 source=AGENTS.md L304 owner=ingestion/pdf action=检 type=脚本化 -->
### L304 · 脚本化

- **硅基27B PDF文字请求流式接收**：精确匹配硅基Qwen3.8-27B的本地题稿分类及历史PDF文字拆题复用公开HTTP SSE接收；Word/TeX及其他供应商沿用原路径。OCR和分类/拆题均按供应商策略发送 `enable_thinking=False`，移除思考预算；关闭思考不表示长正文输出无需耗时。每次调用墙钟最长1800秒，分类阶段依小卷/大卷最多2/3次实际POST；每轮请求最多1次，历史单路拆题逻辑保留最多2次。正文、事件和队列有界，4个全局reader名额在尝试/POST计数前可取消地按 `max_attempts` 成组预留；历史单路逻辑预留2个用于重试/清理，分类每轮预留1个，预约资源另有最多1800秒等待，不计作已发送请求。只有完整stop与DONE、终态无冲突且对应JSON/元数据/来源检查通过才采纳，EOF、截断、错误及部分对象不可冒充成功；usage仅使用实际末帧，不累计各chunk或伪造未知0。只报告实际收到的字符数，不输出原文或推理。取消/截止立即丢弃迟到结果，不等待阻塞read/close；后台公共HTTP清理可能延迟到网络超时，但daemon读/close仍占名额且数量不超过4，不调用requests私有socket。专项 `tests/test_ai_stream.py`、`tests/test_pdf_paper_completion.py`、`tests/test_pdf_draft_metadata.py`。

<!-- S5 id=252 source=AGENTS.md L306 owner=ingestion/pdf action=检 type=脚本化 -->
### L306 · 脚本化

- **PDF 结果逐图手动替换**：保有原 PDF 页面的拆题结果卡，题干与解析预览的普通图片点击或 Enter/Space 可打开手动截图弹窗；Cmd/Ctrl 点击仍查看原图。弹窗显示旧图、锁定字段及替换位置，有唯一图片来源页证据时自动定位原页，重新框选后确认才替换。复用 `QSmithImageAssets.spans` 的字面保护与原文 URL 偏移，只替换当前字段的所点一次引用，保留 alt/title、正文、选项与表格锚点；源引用与实际渲染数不一致时不猜测映射。仅在 `image_paths` 出现的附件按数组原位替换，不追加正文。新图继承独立布局，题卡预览、保存快照和导入表单共同保留 `image_layouts` / `figure_align` / `figure_size` / `figure_align_custom`；旧图仍有可见引用时保留。已替换绘图在该字段无剩余引用时解除对应 TikZ 绑定，私有参考图仍独立注册，不让旧图重新补显。取消、失败、内容变化或过期回包不覆盖当前稿；保留既有任务/工程/题卡/代次/会话保护及人工回执，不伪造 AI 核验通过，不增加模型调用。专项 `tests/test_pdf_manual_crop_target_frontend.py`、`tests/test_image_lifecycle_frontend.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_pdf_image_replacement_browser.py tests/test_pdf_manual_crop_target_browser.py`，在无真实库或凭据的隔离副本中验收。

- **PDF 题卡整题/选项重识别**：导题卡底部提供“整题重识别”，选择题另提供“选项重识别”。两者复用同一原页裁剪坐标和 `manual-crop-pdf` 裁图结果，再以裁片调用 `/api/ocr`：整题使用单题图文协议并只替换题干，答案与解析保持不变；选项模式传 `options_only=true`，服务端只返回唯一 `\begin{choices}...\end{choices}` 环境，前端只替换该选项块。识别结果先进入弹窗预览和可编辑 textarea，确认后才写回题卡；未形成完整 choices、裁片读取失败、题卡/工程/导入代次已变化或迟到回包都不得覆盖当前编辑。

<!-- S5 id=255 source=AGENTS.md L310 owner=ingestion/pdf action=检 type=脚本化 -->
### L310 · 脚本化

- **图框坐标与扫描边界验证**：模型新输出使用 `bbox={left,top,right,bottom}` 命名坐标，明确left/right为水平X、top/bottom为垂直Y、均为0–1000；兼容旧XYXY数组，但纯数值规范化不得自行猜测XY/YX。保存 `model_bbox_raw`、坐标空间及规范原页框以便审计。扫描底图缺少原生局部框时，由 `qsmith.pdf_raster_guard` 使用本地Pillow有界连通线图与短标注证据复核：仅唯一独立线图、原框覆盖不足、交换框完整覆盖且无正文冲突等条件共同成立，才纠正横纵交换；正常框只有限补边。本地算法无适用线图证据时记 `not_applicable`，资源限制未执行时记 `unavailable`，仅保留折叠处理说明，不得把“无法判断”当成裁图错误或宣称检查通过；空白裁框、可见图块截断、多图歧义、正文冲突等具体异常继续阻断。不得清除模型已提出的疑点或其他既有警告，也不得让模型自报 `review_required=false` 掩盖本地发现。校正后再查重复覆盖，问题仅绑定对应配图与题目。该检查不新增模型调用、不重新绘图、不改原PDF。专项 `tests/test_pdf_raster_guard.py`、`tests/test_pdf_raster_flow.py`。

<!-- S5 id=260 source=AGENTS.md L316 owner=ingestion/pdf action=检 type=脚本化 -->
### L316 · 脚本化

- **保留整卷上下文的题号范围并发**：原混合计划无法认证边界时，`qsmith.pdf_full_context_split` 仅在明确首个试题题型节、唯一全卷答案标题，以及数学/代码/选项/表格保护后的原题号普查严格为连续唯一 `1..N`（10–80题、原文至少8000字符）时启用两路原全文拆题。两路逐字携带同一完整公式锁原文，只以系统提示限定各自返回的原题号；不裁原文、不按页切题、不用块引用拼正文、不新增模型规划请求，也不宣称首次OCR已被原PDF核验。可按本地原文字数估算均衡分配题号，估算只影响调度，不作为来源证明或token实测。每路继续使用原完整卡片解析器、1800秒/单次请求、正常stop与流式DONE验证；返回题号必须为对应范围的唯一整数全集。系统JSON示例也须显式包含整数source_number。完整回包仅漏此元数据时，`qsmith.pdf_source_numbers`可在一次性副本上调用原内容来源匹配器；只有唯一题干位置位于已普查试题范围、原题号/位置无重复且覆盖整个请求范围时才补缺号，不按数组位置、不把字符串/布尔值强转整数、不改已有冲突号，不回写题文、原答或核对结论。旧回包仍按其真实旧提示/payload哈希读取，不能冒充新提示响应；重新做本地校验不重发已取得的正文。采用相同全局/供应商2并发与首两路加共享一次失败范围修补的总3POST预算，成功范围即时缓存，续跑仅补未完成范围。原文/模型/教材/提示/资产绑定、原答案与公式保护、配图审查和最终核验均保留，最终按原题号合并；任何范围未完成须明确partial并展示缺失题号，不能冒充整卷成功。无上述普查依据时沿用原整卷单路预算。专项 `tests/test_pdf_full_context_split.py`、`tests/test_pdf_source_numbers.py`、`tests/test_pdf_provider_snapshot.py` 与 `tests/test_pdf_project_repair_flow.py` 的隔离主路由验证。

<!-- S5 id=261 source=AGENTS.md L317 owner=ingestion/pdf action=检 type=脚本化 -->
### L317 · 脚本化

- **明确行政说明与数值句末**：共用结构判定仅扩展完整的考试时长/总分二项壳、明确单选说明省略“的”和“本小题共N小题”计分说明；单个字面 `\quad` 只作这份行政壳的分隔，其他宏、参数与数学条件不消费。题头普查仅排除完整独立“故答案为/是”数值总结，或同一行紧接已知裸TeX关系宏的数值句点；不能越过真实题头、新行或未知正文，不补数学定界符，不改原值。专项 `tests/test_source_metadata_pdf_declarations.py`。

<!-- S5 id=262 source=AGENTS.md L318 owner=ingestion/pdf action=检 type=脚本化 -->
### L318 · 脚本化

- **空答案槽与空身份栏**：结构检查复用已有数学扫描器及空选择题答案括号判据，完整平衡的空数学答案槽仅保护其结构定界符，不创建真实公式锁或改原文；残缺定界符、代码、货币及包含真实数学条件的内容不获空槽豁免。仅首题前整行明确“姓名／班级”标签和不少于3个下划线的纯空栏可认行政说明；真实姓名、班级、变量及附加条件仍拒。结构通过不表示PDF数学正确，原图/首次转录证据、图片归属及50%混合门槛继续独立校验。专项 `tests/test_source_metadata_empty_layout.py`。

<!-- S5 id=318 source=AGENTS.md L376 owner=ingestion/pdf action=检 type=脚本化 -->
### L376 · 脚本化

- **文字型 PDF 的数学结构退化**：LaTeX 生成或无位图不能证明原生公式已完整提取；可伸缩括号的分段字形、上下标错位、否定斜线与关系符拆离不能逐字猜换后放行。`pdf_native_quality` 的具体原因以普通折叠处理说明展示，不能因视觉回退新增逐题确认或把“原生直提0页”解释为扫描PDF。专项为 `tests/test_pdf_native_quality.py`、`tests/test_pdf_source_matching.py` 和 `tests/test_pdf_layout_frontend.py`。

<!-- S5 id=320 source=AGENTS.md L378 owner=ingestion/pdf action=检 type=脚本化 -->
### L378 · 脚本化

- **结构修复的完整性与报告**：仅完整repaired页且再次通过原生质量/公式缺损检查才能覆盖提取文本，原Markdown保留审计。原始字形与矢量线必须逐项唯一消费，并复查正文实际输出与单独登记页码元信息的覆盖；不能只以字符/公式总数相同放行。题号、选项、字母答案、评析和来源前缀必须保留。`pdf_extraction.repaired_pages`计入`native_pages`，`pdf_native_repair`记录本地修复/回退原因，`pdf_source_pages.origin=native_repaired`；这些均为普通处理说明，不代表模型核验通过，不新增或解除题目确认。专项为`tests/test_pdf_native_math.py`、`tests/test_pdf_native_math_validation.py`、`tests/test_pdf_native_repair_flow.py`。真实模型验收仅在显式设置`MATHBANK_LIVE_NATIVE_REPAIR=1`和`MATHBANK_NATIVE_REPAIR_PDF`时运行，使用隔离内存库、最多一次文字拆题、禁止视觉请求与自动重试。
