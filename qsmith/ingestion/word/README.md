# qsmith.ingestion.word

Word（DOCX）领域负责安全保真拆分、原生 OMML/MathML/MathType MTEF 与旧 EQ 公式域提取、来源证据/资产证明、来源元数据与混合请求、题目依赖分析。

`docx_helper` 本地提取不执行 OCR、不裁图片、不选择图框，也不把提取后的 Markdown 当作原始页面；只有 `docx_text_images` 会在拆分前对“独立段落中的小图”做一次有界识图，判断它是否纯文字/公式。来源核验只提供证明/复核结果，不自动把题目标记为已确认。

## 已知限制（2026-12 提取准确性）

- **视觉复核**：依赖本机 LibreOffice；未安装时返回 `unavailable`，不会冒充已核验。
- **公式锁**：缺失项并入题卡 `source_review.reasons`；极少数只出现在答案段、无法归属的锁仅保留全局诊断。
- **区块冲突**：模型给出的区块与本地分节冲突时以本地为准，`section_path_conflicts` 保留诊断噪音。

## 职责

- `doc_convert.py`：旧版 Word（`.doc`、RTF/HTML 伪装 `.doc` 及伪装后缀的 `.docx`）识别与隔离临时目录转换，禁用宏后优先调用本机 Microsoft Word（Windows）或 LibreOffice 转为无宏 `.docx`，保持 `docx_helper` 无子进程契约。
- `docx_helper.py`：DOCX ZIP 安全校验、段落/表格/文本框/编号与图片提取；原生 OMML 结构化转换；无法安全转换的 MathType 对象保留 Word 预览图并标记复核，不猜测公式。
- `docx_text_images.py`：只检查独立成段的小图，由视觉模型判定是否纯文字/公式并转录；示意图、表格、照片和任何不确定结果都保留原图，不无差别 OCR。
- `docx_source_assets.py`：为确有需要的空白小栅格资产记录进程内来源证明和图片上下文；不生成或替换用户图片。
- `docx_source_evidence.py`：在隔离 LibreOffice profile 中把未修改的私有 DOCX 副本渲染为有界页 PNG，并对 body-only 渲染签名；不调用模型或外部资源读取器。导入审核可按需复用这些渲染页，从原 Word 截图重新识别题干、答案与解析或公式；裁剪和 OCR 由共享导入层执行。
- `docx_source_scopes.py`：保存进程内、源绑定的 Word 复核范围 HMAC；只在源、诊断和资产仍匹配时返回 `ready`，不消除全局诊断，也不签认题目独立。该模块导入时向共享层注册 verifier。
- `docx_source_verify.py`：用原始渲染页有界复核拆分结果；检索只提出来源候选，必须取得完整视觉裁决才可释放题目。失败传输不自动重试，修正稿仍需新的视觉裁决。
- `mtef_helper.py`：MathType OLE/MTEF 的结构化提取、字符与数据表解码；未知结构返回可诊断失败，不伪造公式。
- `omml_helper.py`：OMML 元素到 LaTeX 的结构转换、Word 私有字符规整和线性公式边界规整；不下载字体、不调用 Word。
- `eq_field_helper.py` 对旧 EQ 域的分式、根式、上下标、有限叠印、括号、大算子和数组做有界结构转换。未知开关、残缺结构和超限指令由提取器保留缓存与来源说明。
- `source_hybrid_request.py`：Word 来源保留字段、重复图片标注、风险分组和有界来源混合请求的共享实现；不签认模型输出质量。
- `source_metadata.py`：仅在本地来源证明成立时准备/应用 Word 题目元数据；校验来源身份、消息预算、填空题结构和题目分组，不直接发 HTTP。
- `source_metadata_request.py`：对已核验 Word 来源正文执行一次有界云端元数据请求；永久 HTTP 错误单独抛出，失败不降级为伪造元数据。
- `word_classification_scope.py`：计算活动教材阶段允许的窄范围 Word 分类；不签认文档提取或题目内容。
- `word_hybrid_plan.py`：按来源风险与分组构建 Word 元数据/整卷混合请求计划；不重置提取诊断，不越过未绑定范围。
- `word_hybrid_request.py`：把共享来源混合请求适配为 Word 入口；保持既有结果/错误类型和提示词构造。
- `word_source_dependencies.py`：只根据可见 Word 来源中的明确题号建立保守依赖边；歧义保留不确定性，不修改来源或题目。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.ingestion.word.doc_convert` | `is_docx_bytes`, `is_supported_legacy_doc_bytes`, `find_doc_converter`, `convert_doc_bytes_to_docx` | 旧版 `.doc` 安全转 `.docx` |
| `qsmith.ingestion.word.docx_helper` | `extract_docx_markdown` | DOCX 保真提取 |
| `qsmith.ingestion.word.docx_source_assets` | `record_empty_raster`, `finalize_word_asset_evidence`, `verified_empty_asset_urls` | 空白小资产证明 |
| `qsmith.ingestion.word.docx_source_evidence` | `find_docx_renderer`, `prepare_docx_source_evidence`, `validate_docx_body_render_evidence` | 原生页证据 |
| `qsmith.ingestion.word.docx_source_scopes` | `verify_source_review_evidence` | 源绑定复核范围 |
| `qsmith.ingestion.word.docx_source_verify` | `verify_docx_source_suspicions` | Word 来源视觉复核 |
| `qsmith.ingestion.word.mtef_helper` | `extract_mtef_from_ole`, `decode_mtef_formula`, `mtef_to_latex` | MTEF 公式 |
| `qsmith.ingestion.word.omml_helper` | `omml_to_latex`, `omml_element_to_latex`, `normalize_word_formula_latex` | OMML/私有字符 |
| `qsmith.ingestion.word.eq_field_helper` | `eq_field_to_latex` | 旧 EQ 公式域结构转换 |
| `qsmith.ingestion.word.source_hybrid_request` | `build_source_hybrid_messages`, `request_source_hybrid`, `annotate_duplicate_figures` | 来源混合请求 |
| `qsmith.ingestion.word.source_metadata` | `prepare_word_source_metadata`, `prepare_word_source_group`, `apply_source_metadata_response` | 来源元数据准备/应用 |
| `qsmith.ingestion.word.source_metadata_request` | `request_word_source_metadata` | 有界元数据 HTTP |
| `qsmith.ingestion.word.word_classification_scope` | `build_word_classification_scope`, `word_category_allowed` | 窄分类范围 |
| `qsmith.ingestion.word.word_hybrid_plan` | `build_word_hybrid_plan`, `require_word_hybrid_plan` | 混合请求计划 |
| `qsmith.ingestion.word.word_hybrid_request` | `request_word_hybrid` | Word 混合适配 |
| `qsmith.ingestion.word.word_source_dependencies` | `analyze_word_source_dependencies` | 可见来源依赖 |

## 依赖

- Word 允许导入共享层 `document_requests`、`import_classification`、`import_review`、`paper_parse` 及 `qsmith.ai`、`qsmith.questions`、`qsmith.storage`、`qsmith.paths`、`qsmith.ai.prompts_business` 等只读/业务边界；不导入 `qsmith.ingestion.image`。
- `docx_source_scopes` 只向共享层注册 verifier；共享层不反向导入本包。`docx_helper` 直接导入本包 `mathml_helper`。
- `source_metadata` 依赖 `qsmith.ingestion.pdf.pdf_source_metadata` 和渲染侧 `qsmith.rendering.paper_helper`。
- 不导入 `main`、`agent_api`、`scripts`；不在 import 时启动服务、迁移数据库、调用 Word/LibreOffice、OCR 或付费模型。

## 验证

在隔离源码副本运行 Word/公式/来源相关测试：

```text
python -m pytest tests/test_docx_*.py tests/test_mtef_*.py tests/test_omml_*.py \
  tests/test_source_hybrid_message_budget.py tests/test_source_metadata*.py \
  tests/test_word_*.py tests/test_import_review_advisory.py \
  tests/test_architecture.py tests/test_release_hardening.py -q
python -m scripts.governance.check all
```

重点核对 DOCX 安全边界、原生 OMML 与 MTEF 回退、来源页签名、视觉裁决释放条件、元数据来源绑定和混合请求预算。

## 历史备注

<!-- S5 id=265 source=AGENTS.md L322 owner=ingestion/word action=证 type=历史证据 -->
### L322 · 历史证据

- **OMML 可见花括号证据**：裸 `m:r/m:t` 中无法证实属于显式线性 TeX 参数/上下标的花括号保留原转换输出并登记 `literalVisibleBraces` 待核对，不能以源字符串一致将其认证为可靠题文；标准 `m:d` 分隔符、已转义括号及已支持的明确线性控制串保留既有处理。证据扫描按 8192 字符/256 括号预算有界，超限保持疑点，不猜数学含义。专项 `tests/test_omml_literal_brace_evidence.py`。

<!-- S5 id=272 source=AGENTS.md L329 owner=ingestion/word action=证 type=历史证据 -->
### L329 · 历史证据

- **前置近白占位图证据**：`qsmith.ingestion.word.docx_source_assets` 仅由本次原生提取生成私有来源证据；只接受小型、不透明 PNG 的白色或单通道一级白噪，加上明确无公式/OLE、文本框、图表、线框、背景或绘制效应的纯图片载体。未知数学 alt、颜色/profile、透明、多帧及图像元数据均拒；自动图片名或完整声明式资源门户说明须保留来源记录。图片必须唯一位于首个确定题号前，题内/选项/重复引用及源图指代不作题外资产；原图、源区间及描述保留，不删除、不伪造题图归属。源文本与归一化文件 SHA 在使用前后复核；无私有证据或字节变化回原路径。提取器只有任务明确请求时返回私有证据，不改变默认可序列化结果。专项 `tests/test_docx_empty_asset_evidence.py`。

<!-- S5 id=276 source=AGENTS.md L333 owner=ingestion/word action=证 type=历史证据 -->
### L333 · 历史证据

- **Word原生公式语义兼容**：OMML重音按显式字符转换，省略`accPr/chr`时采用标准默认帽，不猜成向量或点；分式`bar/noBar/skw/lin`、角/双竖线/取整括号、数学字母样式与支持的隐藏占位分别保留源语义，普通`eqArr`不得新增左花括号。明确正体数字及已知运算符不逐字套冗余`\mathrm`，保证原生Word导出回读；`m:nor`仅在已证纯数字/运算符或单一ASCII变量且OMML/Word两套斜体与完整Times New Roman字体证据一致时免误核对，未知字体、普通normal字母、混合literal及未证组合仍核对。未知类型/属性/字体组合仍登记核对。统一公式归一化须保护已知完整命令，包括`\cdots`，禁止被短前缀拆成`\cdot s`。专项 `tests/test_omml_structural_compatibility.py`、`tests/test_word_export.py`。

<!-- S5 id=277 source=AGENTS.md L334 owner=ingestion/word action=证 type=历史证据 -->
### L334 · 历史证据

- **Word其它公式表示的边界**：`w:sym`仅在明确Symbol字体时使用对应旧字体码表，`C6`为空集、`D8`为逻辑非；其它受支持Unicode字体仅转换有效非私用Unicode，不能把Wingdings或未知字体的同码认成希腊字母。旧 `EQ` 公式域在结构可识别时转为 LaTeX，支持跨 run 指令与嵌套 EQ 域。未支持或边界残缺的域保存可见缓存和有界指令证据，登记复核。嵌入Presentation MathML由`qsmith.ingestion.word.mathml_helper`有界处理基础行、分式、根式、上下标和矩形矩阵；无横线分式不凭空增加括号，未知结构/属性/编码拒绝整式并保留有界XML证据，不扁平拼接操作数。OMML未知token与未知tag同样触发核对。旧MTEF3/4仅识别合法入口头并明确格式、保留原预览，不能将版本字节改为5冒充结构支持；没有真实旧样本时不声称端到端覆盖。MTEF未给MTCode时，typeface是可重定义样式槽，不能单凭字符位置猜为Symbol或ASCII；没有确认字体编码绑定则保留核对。专项 `tests/test_mtef_legacy_format_boundary.py`、`tests/test_docx_other_formula_representations.py`。

<!-- S5 id=278 source=AGENTS.md L335 owner=ingestion/word action=证 type=历史证据 -->
### L335 · 历史证据

- **原Word页脚缓存图的有限核验**：普通原件继续使用`original_docx_render` v2。只有已引用页脚中的微小绝对定位缓存PNG、明确成对包内图与外链关系、布局和正文全部可验证不变时，私有渲染副本可仅移除外链属性及对应关系，保留内缓存、所有shape/段落和其他ZIP部件字节；不读取外部文件、不安装依赖、不改原件。此路径标为`docx_embedded_footer_cache_render` v1、`body_only`，记录原件/副本SHA、部件收据及页图，并以进程私HMAC校验缓存与模型调用前后的完整证据。只核正文题干和原解，不确认页脚原像素；提示必须说明限定范围。正文/表头/脚注外链、无缓存、未知用途/布局、宏和动态字段仍拒；单纯公共布尔值或重算manifest不能认证衍生证据。专项 `tests/test_docx_footer_cache_render_evidence.py` 与 `tests/test_docx_source_verify.py`。

<!-- S5 id=291 source=AGENTS.md L348 owner=ingestion/word action=证 type=历史证据 -->
### L348 · 历史证据

- **公式结构化转换**：`qsmith/omml_helper.py` 处理 OMML，`qsmith/mtef_helper.py` 解析 MathType/MTEF。统一经 `normalize_word_formula_latex` 规范化。用户要求公式显示干净：未知私用字符及无法统一渲染的字形不插入问号或待核对占位，识别出的部分继续显示；未知分式等无法保持结构的内容留空，不将操作数拼成另一算式。原文真正的`?`与历史文本不批量改写；原编码、有效原图和有界XML/域指令证据保留于提取说明。无可用原图时省略的字形/结构记录`native_missing_glyphs`并签入原生来源区间；`main`在任何来源后处理前保存原诊断快照和私有证据，拆题后据此把风险映射到对应题目的折叠说明，不能靠正文词面标记定位。仅模型称等价不能把缺字清洁正文认证为恢复完整，完整图片回退继续允许正常视觉确认；题目仍为可直接导入的advisory提示，不新增审批流程。MTEF 节点拼接自动增加字母边界空格，防止控制词粘连。专项`tests/test_docx_import.py`、`tests/test_mtef_space_mtcode.py`、`tests/test_docx_source_verify.py`。

<!-- S5 id=294 source=AGENTS.md L351 owner=ingestion/word action=证 type=历史证据 -->
### L351 · 历史证据

- **Word 语义保真**：解析 `word/numbering.xml` 恢复自动编号；普通段落上标、下标、下划线转化为 LaTeX/Markdown 表达；表格转为 `tabular`（支持合并单元格转义）；图片校验格式与大小。`mc:AlternateContent` 的原生与备用表示只能择一提取，不能将同一图片重复插入，或在原生公式成功后再读取备用 OLE 制造待核对提示；不支持的结构仍使用可用备用表示，真正无法解析的公式继续保留证据与提示。专项 `tests/test_docx_import.py`。

## 验证与执行约束

<!-- S5 id=266 source=AGENTS.md L323 owner=ingestion/word action=检 type=脚本化 -->
### L323 · 脚本化

- **Word 文本框段落边界**：`txbxContent` 是块容器，内部段落和表格须按原 XML 次序保留边界，不能按 inline 连成一个字符串而合并外题号或数值。仍复用既有编号、公式与图片提取；`AlternateContent` 单表示边界保持。专项 `tests/test_docx_textbox_paragraphs.py`。

<!-- S5 id=267 source=AGENTS.md L324 owner=ingestion/word action=检 type=脚本化 -->
### L324 · 脚本化

- **Word 结构化容器与自动编号**：在文档块、表行、表单元格和文本框的对应逻辑层透明读取 `sdtContent` / `customXml` / 可见 `ins` / `moveTo`；不将嵌套表格行提升为外表行，不读取 SDT 元数据或删除修订。编号按 `num` 实例的完整 `lvlOverride` 覆盖对应抽象级别，`startOverride` 优先；按 OOXML 的一基级别解析 `lvlRestart`，`0` 保留“不重启”语义，各实例计数独立。专项 `tests/test_docx_structured_containers.py`、`tests/test_docx_numbering_overrides.py`；LibreOffice 不等同于 Microsoft Word 的完整编号验收。

<!-- S5 id=268 source=AGENTS.md L325 owner=ingestion/word action=检 type=脚本化 -->
### L325 · 脚本化

- **整卷可靠范围的证据扩展**：相邻的明确学校/学年/考试标题与年级数学科目行可组成题头，连续 `textbf` 包装不改变其声明；未知说明、共享数学条件仍不算标题。分节说明只按完整计分/题数/作答格式白名单消费，单选/多选声明强制约束模型题型。源题序检查仅排除未处于行首且有明确数值角色的句末值、图号、比例及数据列尾值，不关闭未知粘连题号检查。跨题函数、配图、共用条件及未解析前文指代、扫描超限均不认证整卷，不按未完备分组生成局部证书。专项 `tests/test_word_reliability_titles.py`、`tests/test_word_zero_heading_census.py`、`tests/test_word_collection_source_rules.py`、`tests/test_word_source_dependencies.py`。

<!-- S5 id=269 source=AGENTS.md L326 owner=ingestion/word action=检 type=脚本化 -->
### L326 · 脚本化

- **原答案与选项边界**：显式答案标签的完整字体/Markdown包装归于答案，行首裸 `解析：` / `详解：` 同样可证明答案起点；代码、TeX字面及公式不提供角色证据。仅在D选项后独立且位于题干尾部的明确公众号段落可原样放到choices外，后续存在条件/正文则保持疑点。所有支持的表格环境中的跨题答案汇总仍须走整卷路径，不机械分给首题。模型新增的冗余答案总结与原版已有数值答案必须分别核对，不能删除原版答案后将其误报为缺失。专项 `tests/test_word_answer_label_boundaries.py`、`tests/test_word_original_numeric_answers.py`、`tests/test_word_collection_source_rules.py`。

<!-- S5 id=270 source=AGENTS.md L327 owner=ingestion/word action=检 type=脚本化 -->
### L327 · 脚本化

- **题首与答案首浮图归属**：仅当原w:p首载荷为唯一纯位图、后续有可分离明确题号或答案标签、完整非负段落相对anchor且无自动编号/复合载体/图文冲突时，在提取副本将题号或完整答案标签放到该图前；图、其余文字/公式/图注的相对顺序及图像字节不改，不跨段挪图。源图可能指向下一题、anchor不完整、多个可见图（含嵌套VML）或格式不能安全分离时登记待核对并阻断整卷认证。专项 `tests/test_docx_question_heading_images.py`。

<!-- S5 id=271 source=AGENTS.md L328 owner=ingestion/word action=检 type=脚本化 -->
### L328 · 脚本化

- **明确本题数据表指代**：只有题干内本题明确引入“数据…如下”、紧前唯一完整简单数据表、表后连续“由/根据以上（上述）数据”且无跨题/共享/答案角色证据时，可认定为本题指代；不删除其他依赖记录。表在前题、双表、合并/残缺/错配表、未知中间正文及“上述函数/条件”等继续保留疑点。专项 `tests/test_word_local_data_references.py`。

<!-- S5 id=273 source=AGENTS.md L330 owner=ingestion/word action=检 type=脚本化 -->
### L330 · 脚本化

- **圈号选项与小问分段**：只对结构完整且明确的 A/B/C/D 选项保护圈号内容和选项句点，防止 `A.①` 等被小问分段器吞点；残缺、重复标签、数学/代码/URL内字面示例不据此补标签。专项 `tests/test_word_choice_circle_boundaries.py`。

<!-- S5 id=274 source=AGENTS.md L331 owner=ingestion/word action=检 type=脚本化 -->
### L331 · 脚本化

- **MathType字符修饰列表**：MTEF v5 的 CHAR 修饰列表可包含已解析的 SIZE/COLOR 等样式记录与合法 EMBELL；样式不当作装饰字形，未知定义、未来记录、嵌套可见结构或截断仍拒绝，不能丢未知结构后拼公式。专项 `tests/test_mtef_embellishment_style_records.py`；北京第13题两向量表达式有原MTEF及WMF嵌入流/路径和官方规则证据，不把缺MT Extra的整页渲染当完整字形验收。

<!-- S5 id=275 source=AGENTS.md L332 owner=ingestion/word action=检 type=脚本化 -->
### L332 · 脚本化

- **MathType间距与未知公式保图**：只有实际MTEF CHAR、`fnSPACE` typeface24且无编码冲突/函数起始/修饰时，`EF02`按窄间距`\,`、`EF03`按`\;`、`EF04`按分组控制空格`{\ }`、`EF05`按`\quad`、`EF06`按`\qquad`、`EF22`按`\!`兼容；不映任意Word/OMML私用字。用户已指定未知间距不影响题干显示：实际CHAR、fnSPACE24、EF00–EFFF私有码且无字体位置/函数标记/修饰时，未收录的间距码（包括EF0A）按自然排版忽略，不猜精确宽度；`ignored_spacing_codes`及Word诊断`mtef_ignored_spacing_codes`保留非风险记录，不因此将整式改为不可用。已知间距宽度不宣称为已核官方精确物理宽度；已知或被忽略的空间码与同式未来记录并存仍拒绝。明确Unicode运算符按语义转换，不以font-position覆盖MTCode；不支持的升序对角省略号`U+22F0`保持原预览核对，不能换成方向相反的`\ddots`。结构解析成功但仍有未知非间距字形的公式优先在原位置保留有效原预览，正文不附核对标注；无可用原图时保留已识别部分或空输出，并在提取说明及原生来源诊断中记录省略，不生成问号；计数仅对实际接受的LaTeX记转换。一个可见载体有多个真实OLE时不采用首式代替全部，按原出现顺序保全预览并保持核对，`AlternateContent`仍先选单一表示。专项 `tests/test_mtef_space_mtcode.py`、`tests/test_mtef_extended_characters.py`、`tests/test_docx_mtef_unknown_preview_fallback.py`。

<!-- S5 id=280 source=AGENTS.md L337 owner=ingestion/word action=检 type=脚本化 -->
### L337 · 脚本化

- **元数据分类的语义与目录范围**：元数据请求保留完整已声明题头/年级上下文，允许分析各小问实际解法以判断模块，但不输出解答或改写正文；按既有融合题顺序规则选后置实质模块，不以首问/关键词代替全题分析。`qsmith.ingestion.word.word_classification_scope` 仅从逐字绑定的已确认考试题头提取唯一年级。当前目录明确不覆盖原卷阶段时，只接收该原年级及受限中文考点建议，拒绝强配高中目录；未知、冲突或自定义覆盖不猜，继续严格当前目录。保持旧全文拆题的目录外推荐语义，不写入新目录/schema，不让模型自造图路径/正文；导入卡目录不包含该年级时仍为空选择，须教师正常选分类。来源保真、分类建议与目录适配是独立状态，合法字符串不等于分类正确。专项 `tests/test_word_classification_scope.py`、`tests/test_word_reliability_titles.py`。

<!-- S5 id=281 source=AGENTS.md L338 owner=ingestion/word action=检 type=脚本化 -->
### L338 · 脚本化

- **元数据请求与回退边界**：`qsmith.ingestion.word.source_metadata_request` 复用统一供应商解析、思考策略和 HTTP 层，仍用 1800 秒超时；最多一次元数据 POST，未知/重复/缺失 ID、违反本任务分类范围/题型/难度或失败时最多再发一次原整卷拆题 POST，回退关闭底层连接重试及重定向。取消优先于回退，网络异常后和回退前都检查取消。模型不能返回或改写题文、答案、图片路径或 `source_review`；既有来源核对、原答案保护、诊断与可选视觉复核继续执行，未知 token 用量不得当 0。可信源后处理保护原有数学/代码/图片字面，不将源代码中的 `\n` 当模型双重转义清理。专项 `tests/test_source_metadata.py`、`tests/test_word_source_metadata_flow.py`。

<!-- S5 id=282 source=AGENTS.md L339 owner=ingestion/word action=检 type=脚本化 -->
### L339 · 脚本化

- **Word元数据与PDF诊断局部容错（2026-10-25）**：冻结原文/原解/图与来源ID完整时，缺失或错误题型、难度只影响该题元数据，留空/None并给待选择诊断；明确原卷分节题型优先，只有这一确定性修正时仅警告，不新增确认门。既有册章小节仍走唯一目录规范化。附加confidence/reason/rationale/explanation/notes/warnings仅按白名单忽略，不接收正文、答案、路径或source_review改写。未知/重复/缺失ID、源范围/原答案或跨组图片冲突为SourceMetadataNoFallbackError，停止，不追加整卷或失败组付费重抄；原文档及诊断保留，不能按返回顺序猜配。普通与hybrid共用规则。PDF页面warnings及已知诊断扩展在本地有界清洗，正文和核心图位/完整性/截断检查保留，不因警告类型错误重识图；原上游模块SHA和已审阅增量SHA分别记录。专项`tests/test_source_metadata_review.py`、Word/hybrid源scope、PDF page vision及普通partial回归。

<!-- S5 id=283 source=AGENTS.md L340 owner=ingestion/word action=检 type=脚本化 -->
### L340 · 脚本化

- **元数据输入与JSON约束**：长于512字符的相同分节上下文在document_context中完整发送一次，题目只引用索引；系统提示与用户JSON总长度超过500000字符时，在POST前回原路径，不截断来源。回复只接受完整JSON对象或完整JSON代码围栏，重复键、非有限数值、夹带前后文字、截断及额外题文均拒绝；复用已有严格JSON工具，不放宽全局解析器。专项 `tests/test_word_collection_source_rules.py`、`tests/test_word_metadata_strict_json.py`。

<!-- S5 id=284 source=AGENTS.md L341 owner=ingestion/word action=检 type=脚本化 -->
### L341 · 脚本化

- **可靠原文的下划线内容保护**：可靠路径的本地填空格式处理保留原有underline组内文字/符号、fillin参数、转义宏样片段、TeX字面及原闭合花括号，不凭“有下划线”将其抹成空白；仅上述完整的正文三角填空占位簇在受保护原文恢复后归一化。不完整或错配参数保持整份源值，数学、代码、图片与原版答案继续保护。纯文本连续空划线仍走既有fillin转换，不通过清除核对诊断掩盖格式改写。专项 `tests/test_word_collection_source_rules.py`、`tests/test_source_metadata.py`；真实metadata回包可离线重放验证默认自动核验下没有新请求，离线回放不重复计真实usage。

<!-- S5 id=287 source=AGENTS.md L344 owner=ingestion/word action=检 type=脚本化 -->
### L344 · 脚本化

- **混合请求与结果归并**：`word_hybrid_request`在一次既有供应商POST中返回可靠组五字段元数据及风险组完整原题/原解；风险`source_id/group_id`只定位，不作来源可信凭据。未知/重复ID、JSON根/截断等全合同失败最多一次原整卷回退；已成功题组不重复请求，局部错误最多一次仅失败组补请求，最终按原题源位置排序（包含非连续依赖组）。取消或源/资产/私证变化硬停止，不能变付费回退。第二次仍失败时保留成功题组，任务标partial并保留原文缓存/未匹配源，不造空题或静默遗漏。全源核对在副本执行，已认证题文不被跨组恢复改写；后处理仅按本地认可的索引保真，不接受模型`source_body_preserved`标记，不将其他题图分给风险组。原有可选视觉核验及其独立额度保持。专项`tests/test_word_hybrid_plan.py`、`tests/test_word_hybrid_safety.py`、`tests/test_word_hybrid_flow.py`、`tests/test_docx_source_scopes.py`。

<!-- S5 id=288 source=AGENTS.md L345 owner=ingestion/word action=检 type=脚本化 -->
### L345 · 脚本化

- **新增有限原生兼容**：MathType实际CHAR的显式MTCode E98F按已核实对应转为`\centerdot`，不扩到OMML/普通文本PUA，不忽略EF0A或空OLE未知节点。题首明确“本小题满分N分”的完整评分壳只用于原同段图片归属判据，未知或数学条件括号不消费。数值题号排除补充明确的“取得最大/最小值”“分位数为第N个数字”及同题完整“以下三种情况＋1/2/3”枚举，不能跨真实题头隐藏数字；本题唯一完整简单表后紧接“根据上表”可认本题指代，其他依赖继续保留。专项`tests/test_mtef_private_mtcode.py`、`tests/test_word_hybrid_reliability_extensions.py`、`tests/test_word_local_table_references.py`及题首图专项。

<!-- S5 id=289 source=AGENTS.md L346 owner=ingestion/word action=检 type=脚本化 -->
### L346 · 脚本化

- **外题号与首小问相邻**：`normalize_subquestions_double_newlines` 处理行首 `15.(1)` 等写法时保留外题号的点，再分段首小问；不得把已知 Word 原题号变成无法定位的裸数字。专项 `tests/test_word_question_number_boundary.py`。

<!-- S5 id=290 source=AGENTS.md L347 owner=ingestion/word action=检 type=脚本化 -->
### L347 · 脚本化

- **原版答案协议与字面数据**：原答案收尾仅消费一次开头的 `[EXTRACTED_ORIGINAL]` 协议前缀；代码、文本宏或原文内部同名标记保留，不能由字面标记冒认原答案。可信源快速路径跳过模型专用双转义清洗，并以正文/答案实际可见图片引用重建生命周期；代码示例里的上传路径不登记为资产、不触发整页图片重合度猜配。专项 `tests/test_word_source_metadata_flow.py`。

<!-- S5 id=292 source=AGENTS.md L349 owner=ingestion/word action=检 type=脚本化 -->
### L349 · 脚本化

- **MathType求和0x70实物兼容**：仅对`tmSUM/tmSUMOP`（selector16/22）、variation`0x70`、template_options`0`，按原MTEF记录及同对象WMF字形坐标证据读取main/lower/upper，修正上下限倒置；其余selector、variation和options保持既有读取契约，不能把此实物规则宣称为所有大算子已核验或用数学题意猜上下限。专项`tests/test_mtef_big_operator_source_order.py`；两份真实公式及6231对象差异核对只覆盖已证变体。

<!-- S5 id=295 source=AGENTS.md L352 owner=ingestion/word action=检 type=脚本化 -->
### L352 · 脚本化

- **图片选项与原位图片**：PDF/Word 拆题后处理必须保留 `content` / `answer_markdown` 中的图片引用，尤其是 `choices` 各选项、表格单元格、正文和公式待核对位置；`image_paths` 只登记资源，不得据此删除正文图片，按首次出现顺序去重。图片选项预览按可见内容而非文件路径长度选择列数，四个纯图片选项优先四列、窄栏自动两列或一列，图片加载后重新测量并等比例限制在选项内部；已在正文渲染的图片不得再追加为缩略图。PDF 默认四个纯图片选项保持 3cm 紧凑横排；有独立尺寸/对齐设置时交由 choices 正常测量列数，图像及 TikZ 在选项内用有界盒子排版，不得用固定四列上限覆盖设置，也不得向 choices 的水平测量盒中插入 center/flushleft/flushright 段落环境。

<!-- S5 id=296 source=AGENTS.md L353 owner=ingestion/word action=检 type=脚本化 -->
### L353 · 脚本化

- **公式来源核对 (`lock_visible_math` / `reconcile_visible_math`)**：Word 与 TeX/粘贴拆卷保留本地原文及带唯一 ID 的可见公式，模型优先返回 ID，也兼容直接返回原公式。完整唯一 ID 且属于当前来源题段时直接认证；题干身份明显不符时该题所有 `by_id` 降级为 missing。禁止按全卷公式计数、模糊相似度或数学等价推导自动放行。缺 ID 本身不得使整卷失败，公式变化、重复/未知 ID、位置歧义等以每题 `source_review` 保留原因与原文对照；缺失锁同时写入 `formula_lock_review` 和用户可见的 `source_review.reasons`，并在 `math_lock_review` 记录 `created/restored/missing/by_id/by_content`。未匹配的整题或原文片段必须进入 `unmatched_source` 展示，不得静默遗漏。恢复须先在副本完成分析，再提交替换，严格校验失败不得遗留部分修改。

<!-- S5 id=297 source=AGENTS.md L354 owner=ingestion/word action=检 type=脚本化 -->
### L354 · 脚本化

- **已知公式ID的纯数学外壳兼容**：完整唯一已知ID本身已代表原公式及其定界符，`$[[ID]]$`、`$$[[ID]]$$`、`\([[ID]]\)`、`\[[[ID]]\]`只能在实际恢复时整体替换为原完整片段，避免双重数学模式；适用于规范XML及现有ref表示。未知/重复ID、多个ID、带其他算式的复合外壳、字面代码及错字段/位置不借此放宽；原XML被改写的overwritten计数、全局exact-once与strict副本原子提交保留。`reconcile_visible_math`的数学key、来源定位、图片位置和语义比较不变。专项 `tests/test_content_lock_reference_shells.py`。

<!-- S5 id=298 source=AGENTS.md L355 owner=ingestion/word action=检 type=脚本化 -->
### L355 · 脚本化

- **原生裸数学的定界排版比较**：`content_locks` 可在比较副本中核对原生裸数学被额外包成 `$...$` 等数学片段的情况，只承认字面及有限 Unicode/LaTeX 编码一致；原有锁公式仍按完整公式、局部槽位及顺序核验。数字原子、符号、上下标、可见集合括号、条件、选项和图片前缀必须保留，不能以公式值消除来源歧义，也不能把 TeX 隐形分组当可见花括号。未知宏、跨定界符脚标、模型推断或改写继续核对，不改源文与偏移。专项 `tests/test_word_source_matching.py`。

<!-- S5 id=302 source=AGENTS.md L359 owner=ingestion/word action=检 type=脚本化 -->
### L359 · 脚本化

- **数域字形与单格答案包装**：仅对模型额外加定界符的片段，且同题题干及解析中的每个独立 `R` 都已明确用于 `∈/∉R` 或“定义域/值域为R”时，允许对应位置的 `\mathbf{R}` 排版；另有定义、向量/矩阵语境、上下标、撇号或函数调用则拒绝。已有 OMML 锁和其他粗体变量不放宽。完整单行单列单格 `tabular` 若仅包装以答案/解析标签开头的内容，可在比较副本中按原偏移遮蔽外壳；多列、多行、合并、嵌套、题干表格及含下一题题号的表格均不适用，内部文字、公式和顺序仍严格核对。

<!-- S5 id=307 source=AGENTS.md L364 owner=ingestion/word action=检 type=脚本化 -->
### L364 · 脚本化

- **视觉核验差异焦点**：Word/PDF提示统一由纯函数 `source_review_focus.build_review_focus` 提供有界公式/文字差异及短上下文；重复公式不任意配对，增删公式不按槽位硬对齐。焦点只引导模型定位，原页及完整候选始终保留；前后文为明确标记是否截短的局部窗口，`alignment_ambiguous`、`truncated`、`omitted`、`coarse`、`unavailable` 必须明确提示摘要边界，不能据摘要自动放行。先核对焦点再复查完整题干/选项/小问/答案，原有六项判断、完整响应、页图哈希及快照保护不变。Word核验因失败停止时须逐题报告尚未请求的后续批次，不伪称已检查、不自动追加重试；若早批已有有效结论，总状态为 `partial` 并保留早批结果。Word首次核验的完整响应格式错误、截断或未知ID只隔离本批，在重新核对全部题文/原页/候选图片快照后继续后续独立批；失败批不重发、不采纳其中结论，`failed_batches`记录批号、题索引和是否已请求。任一非200服务响应、网络/准备异常、来源或资产变化仍停止后续核验，取消继续传播；后批成功不得覆盖已有失败的partial状态，8批与修正额度不增加。专项 `tests/test_source_review_focus.py`、`tests/test_docx_source_verify_batch_resilience.py`。

<!-- S5 id=308 source=AGENTS.md L365 owner=ingestion/word action=检 type=脚本化 -->
### L365 · 脚本化

- **Word 原文页视觉复核**：网页默认开启 `docx_verify_suspicions`，上传 API/内部调用缺参默认开启，用户显式关闭仍有效。确定性核对及最终后处理完成后，对剩余疑点（包括本地公式内容差异及原生公式提取标记）先由 `qsmith.ingestion.word.docx_source_evidence` 使用本机 LibreOffice 直接渲染未改写的原 DOCX 临时副本，再由 `qsmith.ingestion.word.docx_source_verify` 调用既有 OCR 模型对照候选题文与原页；不重拆整卷，不把提取 Markdown 重排成页面作为原文证据。缺少渲染器、页面缺字、含未解析原公式证据或无法完整展示来源时保留人工，并给出具体原因；页码以本次渲染为准，可能不同于 Microsoft Word。每份任务最多8批调用，每批最多6题、4页、24000字符请求文字和4096输出token；复用同次任务的原页，不提供跨上传任务的识图缓存。受取消与既有 OCR 并发上限约束，每个候选首次核验最多进入一批，HTTP连接重试须关闭；明确差异可进入下述有界修正与独立复核。

<!-- S5 id=309 source=AGENTS.md L366 owner=ingestion/word action=检 type=脚本化 -->
### L366 · 脚本化

- **Word 分离答案页定位**：超过4页的文档分别从原题干及原答案提取可见中文精确锚点，在本次原Word渲染页的同题号区间内唯一定位；保留从题号到下一顺序题号或明确答案分节边界的完整页段，再合并题干/答案页。仅忽略渲染换行空白，不用公式值或相似度猜页；纯短答案、全公式无可靠文字锚点、重复题号不能消歧、缺页或合计超过4页时保留说明。含图片的区间保守保留下一题起始页，防止浮图丢失。小文档仍可完整展示。专项 `tests/test_docx_source_page_locator.py`。

<!-- S5 id=310 source=AGENTS.md L367 owner=ingestion/word action=检 type=脚本化 -->
### L367 · 脚本化

- **Word 视觉结论与失效**：检索到候选原题不等于来源已验证。只有完整且明确的等价结论、原页证据及请求前后快照均通过校验，才能解除相应 `source_review`；记录原 DOCX 的 SHA-256、原页、模型依据与题干/答案快照。单次核验只允许在完整可读公式紧随固定 `[公式结构待核对]` 标记，或固定 `[公式待核对]` 与 `![MathType 公式待核对](路径)` 组合有真实完整非单色预览图时，制作去诊断标签的比较副本。原页逐项确认且请求前后快照一致后才采纳标签/alt清理，公式字节与图片路径/像素保持不变并记录前后题文哈希。代码或字面环境内标记不清理；独立占位、缺字、纯色/全透明公式预览及无输出图片证据时，即使模型误回等价也保留未确认。编辑后确认失效，不能靠撤销或重绘恢复旧确认；不同结论先尝试下述有界修正；不确定、截断或失败保留说明，模型给出的具体差异/不确定依据保存在结果中，不能只重复泛化位置提示。原页资产按任务生命周期登记回收。专项为 `tests/test_docx_source_verify.py`、`tests/test_docx_source_verify_flow.py`。

<!-- S5 id=311 source=AGENTS.md L368 owner=ingestion/word action=检 type=脚本化 -->
### L368 · 脚本化

- **视觉发现差异后的自动修正**：Word及智能图文PDF默认随自动核验启用，复用同次原页与图片证据，`source_review_repair` 共用流程。仅完整有效的 `different` 且确认同一道原题才尝试修正；`uncertain`、来源不清或原图证据缺失不猜补。修正模型只返回有原页依据、可唯一定位且不重叠的局部替换，不解题、不校正原卷印刷错误、不生成原卷没有的答案；完全空白的答案字段仅在已有唯一原答案来源时可补回。图片可在同字段内调整位置，但不得增删、替换或跨题干/答案移动引用。候选在副本上经来源、占位、私用字符、协议标记、图片与额度校验，再单独请求视觉模型以完整候选对照原页；复核提示不携带修正模型的通过结论。只有六项全部通过且原题/来源/页图/候选图片快照未变化才采用修正，否则保留原题文。每题最多3轮修正加复核，整份文档共享最多12次额外模型调用（每轮预留修正与复核两次），首次核验仍最多8批；不自动重试HTTP失败、截断或无效响应，无变化/循环/不确定时提前停止。诊断分别记录真实 `repair_calls`、`recheck_calls`、`repaired` 及供应商用量，取消继续传播。`source_review.repair` 保留状态、轮次、局部前后文和每轮依据，未采纳草稿不冒充当前题文；修正只发生在初次导入任务，人工编辑后不自动付费。专项 `tests/test_source_review_repair.py`、`tests/test_source_review_repair_flow.py`。

<!-- S5 id=313 source=AGENTS.md L370 owner=ingestion/word action=检 type=脚本化 -->
### L370 · 脚本化

- **Word 原生提取与核验边界**：Word 仍以原有 XML/OMML/图片本地提取为主，不使用 PDF 的逐页识图或配图定位来替代提取；没有剩余疑点时不得为核验额外渲染或请求模型。模型完成后、进入本地核对前，在任务内以 `docx_source_cache` 保存完整来源 Markdown、拆题结果及文件哈希（序列化字符数不超过500000才保存），供定位后处理故障；不得落普通日志或截断后冒充完整基线。视觉服务返回根数组时仅兼容为 `items` 包装，完整ID集合、题号、逐项布尔判断和依据仍严格校验；无效输出不能靠自动付费重试处理。可选核验的准备、模块加载或请求失败均须保留已拆题文、插图及原疑点，取消仍按取消处理。原生公式及特殊字符待核对标记按精确来源范围绑定到题目，即使来源比对通过也要进入视觉核验。`review_required` 和 `word_extraction_warnings_original` 保留原始审计；`word_extraction_review_count`、`word_extraction_warnings` 仅统计及展示最终未解决项。只有唯一归属且明确视觉通过的公式诊断可消除，缺图、未知归属和其他提取问题保持；不能按警告中含“公式/MathType”等宽泛文字误删图片错误，也不得将全局警告广播到全部题卡。

<!-- S5 id=315 source=AGENTS.md L372 owner=ingestion/word action=检 type=脚本化 -->
### L372 · 脚本化

- **拆卷分类容错**：PDF、Word、TeX/Markdown 的普通拆题与保留原文的元数据/混合路径共用 `qsmith.ingestion.import_classification`。精确目录项优先；明确册别全称别名、空白/全角编号格式，以及同册章名省略编号，仅在当前父级范围内唯一对应且无明确编号冲突时规范化，不跨册或跨版本猜测。无法确认的层及下级留空，保留可靠父级、题文、公式、图片及原解，写独立 `classification_review`（含原始三字段和具体原因），不因分类错误退回付费整卷重抄；小节缺省/空串继续表示整章定位。来源ID、题型、题数、答案归属和正文完整性仍严格校验，Word 已核验的目录外原卷学段建议沿用其专用边界。单次普通拆题提示与返回校验绑定同一教材快照。题卡区分自动规范化和待人工确认；待确认卡默认不勾选、全选跳过，用户选择有效路径或明确按整章保留后才可导入，原建议仍保留；换父级清空子级，目录变化撤销旧确认并更新真实选项，旧值仅作为目录外建议保留，不能自动选择首项。`classification_review` 与 `source_review` 独立；模型自报确认不可采信，可信任务JSON恢复保留本地诊断，不重复当作模型输入规范化。统计写入 `diagnostics.import_classification`。专项为 `tests/test_import_classification.py`、`tests/test_import_classification_flows.py`、`tests/test_import_classification_frontend.py`；真实浏览器使用 `MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_import_classification_browser.py`，以source-only临时副本核对桌面/375px选择、临时库保存、恢复和目录更新，并复查原拆题、元数据与混合来源回归。

<!-- S5 id=317 source=AGENTS.md L375 owner=ingestion/word action=检 type=脚本化 -->
### L375 · 脚本化

- **乱表基线不能冒充可靠原文**：原生Markdown将题号/选项跨单元格折叠时，结合原PDF物理文字位置与线框表区域核对题号顺序、长正文跨题边界及被竖线隔开的角/不等号字体错解；真实表格内编号和多栏歧义不能仅因表格存在而拒绝。发现明确错排后，在进入图文识别前放弃该原生基线；智能模式改用同一次联合识别返回正文与配图，不再先付费定位配图后拿错乱文字切题。专项 `tests/test_pdf_native_table_positions.py`。
