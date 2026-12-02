# qsmith.rendering

渲染与导出领域包。B9 把原来位于 `qsmith/` 顶层的 7 个导出模块迁到这里，与 B1 起已有的 `geometry_symbols`、`image_layout`、`markdown_helper`、`markdown_tables`、`math_markdown` 共同组成输出生成与输出前源文预处理层；旧路径保留显式 re-export shim，模块对象不变。完整导出、迁移前调用方和 shim 退出条件见 `.工作区/项目治理/B9/registry/shims.json` 与 `shims.md`。

本包负责把已选题目与卷结构生成可下载产物，或为导入/导出准备安全的源文副本。它不选题、不决定卷结构、不写数据库、不启动服务。

## 职责

- **LaTeX/PDF**：`paper_helper` 负责 exam-zh 文档源、图片锚点与尺寸、选择题括号、Markdown 表格、公式/符号副本、答案页、TeX ZIP、完整包 ZIP，以及有界 PDF 编译缓存；`latex_diagnostics` 只提取/解释 XeLaTeX 错误与缺字；`export_preflight` 在生成前后核对图片引用并写本地预检报告。
- **Word**：`word_export_helper` 负责原生可编辑 OMML、Word 文档与 ZIP；`word_lists` 识别可安全转为 Word 列表的 LaTeX prose 列表；`word_math` 识别混合文本中的公式边界与损坏边界。Word 导出不靠图片冒充公式，失败时保留诊断。
- **几何与公式适配**：`geometry_symbols` 只在导出副本中处理平行四边形、圆弧、摄氏度、千分号、因为/所以等符号；`math_markdown`、`markdown_tables` 负责混合中文/数学文本与表格的有界规范化；`image_layout` 提供题末图组/正文图锚点与尺寸常量。
- **源文预处理**：`tex_helper` 对单文件 TeX 做有界解码、去注释、受限宏展开与资源引用准备；`markdown_helper` 对单文件 Markdown 做保守导入准备。它们不编译、不写库、不把未识别内容猜改成题目。
- **预检**：`export_preflight` 生成 fail-closed 的图片检查报告；报告只含哈希和资源位置，不含题文或密钥。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `paper_helper` | `build_latex_document`, `compile_tex_to_pdf`, `build_answer_sheet_latex`, `create_tex_zip_package`, `create_full_bundle_zip_package` | LaTeX 源、PDF 编译、答案页与 ZIP |
| `word_export_helper` | `build_word_document`, `create_word_bundle_zip`, `WordExamBuilder` | 原生 OMML Word 导出与打包 |
| `word_math` | `iter_word_math_spans`, `mask_word_math_literals` | Word 公式/字面边界 |
| `word_lists` | `find_latex_lists`, `LatexList` | 可安全转换的 prose 列表 |
| `export_preflight` | `preflight_paper_export`, `assert_tex_image_files`, `read_export_preflight` | 图片引用预检与报告 |
| `latex_diagnostics` | `build_local_latex_diagnostic`, `extract_missing_glyphs` | 编译错误与缺字诊断 |
| `tex_helper` | `prepare_tex_source`, `decode_and_prepare_tex` | 单文件 TeX 安全预处理 |
| `markdown_helper` | `prepare_markdown_source`, `map_markdown_question_images` | 单文件 Markdown 导入准备 |
| `geometry_symbols` | `normalize_school_math_symbols` | 导出副本的中学符号适配 |
| `image_layout` | `split_image_anchors`, `normalize_image_layouts` | 图片锚点与尺寸规范化 |
| `markdown_tables` | `find_markdown_tables`, `replace_markdown_tables_for_latex` | Markdown 表格的严格识别与 TeX 转换 |
| `math_markdown` | `normalize_question_math_markdown` | 混合文本的保守数学规范化 |

## 依赖

- 允许依赖 `qsmith.questions` 的只读文本/公式辅助、`qsmith.storage` 的资产安全与图片辅助、`qsmith.paths`、`qsmith.exchange.content_sources`、`qsmith.runtime` 的处理时限，以及 `qsmith.papers.paper_layout` 的共享留白常量。
- 包内模块可互相导入；`paper_helper` 对 `papers.paper_layout` 的依赖是单向的，papers 不反向导入 rendering。
- 外部工具：LaTeX 路径使用本机 XeLaTeX 和捆绑 `templates/`；Word 原生公式使用本机 Pandoc/Word 兼容链。未安装时明确失败或由调用方报告不可用，不伪装成功。
- 导入本包不启动 FastAPI、不初始化数据库、不自动写上传目录、不调用付费模型，也不联网下载依赖。
- `paper_helper` 的 PDF 缓存只在进程内，最多 20 项，按锁保护；临时编译目录来自显式受限环境。

## 验证

在隔离源码副本运行现有导出/渲染关联测试：

```powershell
python -B -m pytest -p no:cacheprovider -q tests/test_paper.py tests/test_export_preflight.py tests/test_latex_diagnostics.py tests/test_word_export.py tests/test_word_export_lists.py tests/test_word_lists.py tests/test_math_markdown.py tests/test_markdown_table_exports.py tests/test_parallelogram_export.py tests/test_reasoning_symbol_export.py
```

真实 PDF/Word 编译只能在具备 XeLaTeX/Pandoc 的环境验证；B9 隔离副本的实际命令、通过/失败/跳过计数、与同 HEAD 基线的对照和 flaky 证据记录在 `.工作区/项目治理/B9/evidence.md`。本 README 不把未执行的编译或未安装工具的路径写成已通过。

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=120 source=AGENTS.md L163 owner=rendering action=证 type=历史证据 -->
### L163 · 历史证据

- **单题 OCR 逐图识别与截图**：`POST /api/ocr` 在同一次识图请求中返回结构化转录及逐图定位；题干、选项和表格单元格中的 `[插图待补: 图1]` 使用唯一图号绑定 `figures`，图框采用当前截图左上原点的 0–1000 命名坐标 `left/top/right/bottom`。逐图候选先经独立视觉核验，开启 TikZ 时仅对核验通过的参考图调用 `PREFER_DRAW_MODEL` 并编译，只在对应原位替换占位；重绘或编译失败时保留有效原图裁片并明确提示核对，图框无效、占位重复或归属不明时保留占位供手动处理，不将多图统一追加到题末。`skip_tikz=true` 仍按核验通过的图框自动截取原图并在题干、对应选项或表格单元格的原位替换占位，仅跳过绘图模型和 TikZ 编译，不产生绘图资产或私有参考图；逐图尺寸/对齐与普通插图一致。不可靠、重复或无法唯一归属的图框继续保留原位占位与原截图，前端“手动截图”可框选并经已有安全上传入口替换指定占位。手动补图窗口始终从无预选框的原图开始，首次识图及未通过复核的 `bbox` 仅保留作诊断，不得自动画成可确认的选框；原图加载完成且用户实际框选后才启用确认。新响应字段 `illustrations` / `tikz_assets` / `image_layouts` / `warnings` 与旧字段兼容；绘图源码及各自参考图注册到 `TikzState`，参考图不进入可见插图或导出。选项、表格内的图保持锚点并使用 `FigureLayoutState.imageLayouts` 的独立尺寸/对齐；截图及 OCR 旧响应在切题、重新识图或请求期间编辑后不得覆盖当前内容。核对失败时前端显示安全原因码对应的中文原因（超时、网络、协议、图框被拒等），并提供“重新核对”；`POST /api/ocr/figures/review` 复用原图与当前编辑正文，只重跑视觉核对与裁图、不重新 OCR，成功仅替换核对通过的占位，未通过仍保留手动截图，重试固定跳过 TikZ 重绘。专项验证为 `tests/test_single_ocr_illustrations.py`、`tests/test_single_ocr_frontend.py`、`tests/test_single_ocr_export.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_single_ocr_browser.py`。

<!-- S5 id=167 source=AGENTS.md L218 owner=rendering action=证 type=历史证据 -->
### L218 · 历史证据

- **Markdown 试卷文本导入**：导入中心支持 `.md`（扩展名不区分大小写），选择/拖放文件或在源码区选择 Markdown 后粘贴；`POST /api/upload/markdown-source` 使用与 TeX 相同的 5MB 上限和编码读取策略，`qsmith.markdown_helper` 保留 Markdown 正文及百分号，不使用 TeX 注释清除或宏展开。`POST /api/ai/parse-paper` 的 `source_format` 支持 `tex`（兼容默认）与 `markdown`，后者使用专用提示并复用公式锁、来源核对、原答案保留和拆题后审查；诊断继续以 `tex_diagnostics` 返回兼容现有客户端，并标明 `source_format`。配套图片经既有批量上传入口按文件名绑定，只在题干/答案原锚点替换，保留 alt/title，不改代码字面，不自动读取本地图片或下载外链；缺图、无法归属的图保留说明，不凭模型元数据追加图。Markdown 支持尚不完善、结果可能有误，预检/拆卷诊断与 QA 的 `currentNote` 均提示谨慎使用、入库前逐题核对。专项为 `tests/test_markdown_import.py`、`tests/test_markdown_import_frontend.py`、`tests/test_markdown_image_literals.py`，原 TeX、公式锁及资产引用专项继续执行。 新 Markdown 候选在来源核对后仅对保存副本适配：正文裸百分号转为可见等价的 `\%`，旧资产扫描不识别的缩进及 HTML 代码改为动态安全围栏/反引号包装，代码正文与路径保留；源文件、原文证据、已有公式、URL、TeX 字面宏及 TikZ 不改。原数学内未转义百分号保留并提示核对，兼容转换计数写入 `markdown_storage_compatibility`；旧 TeX 与题库全局资产扫描默认不放宽。Markdown 字面区以等长扫描副本排除，数学锁不能穿越代码或链接边界，代码内的答案示例标记不能切分正式答案。预览的反引号/波浪线围栏按实际长度及同字符纯空白关闭行判定，短围栏不能让字面图片或公式提前外泄。

<!-- S5 id=356 source=AGENTS.md L417 owner=rendering action=证 type=历史证据 -->
### L417 · 历史证据

  - XeLaTeX 启用 `-halt-on-error` 与严格缺字报告；每题及字段写入题库 ID、卷面题号与题干/解析归属标记；日志进行 UTF-8/GBK 进程级安全平滑解码。两遍编译均检查完整日志中的 `Missing character`，即使进程返回成功也阻断带缺字的 PDF，不缓存或交付错误结果。诊断保留实际字符、码点、字体与可靠源码行对应的位置；模板延迟到题末报告时，仅在已确认的题范围内匹配日志中的字符或命令并标为候选。生成源码同时输出有界运行期题目起止事件；仅对无行号且明确扫描 question/problem/solution 到文件末尾的未闭合环境错误，可在日志事件与源码范围交叉核对后标为题范围定位，不伪造精确行。其他无可靠证据的位置明确待核对，不猜题号，不用最近事件解释普通延迟排版错误。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=24 source=AGENTS.md L32 owner=rendering action=检 type=脚本化 -->
### L32 · 脚本化

- **exam-zh 正体数学常数兼容**：网页共用 KaTeX 注册 `\iu` / `\upi`（正体虚数单位 i）及 `\eu` / `\upe`（正体自然常数 e），覆盖题干、解析、导入和组卷预览及上下标、分式、指数。Word 在内部数学转换副本中将这四个已由捆绑模板证实的零参数别名适配为 `\mathrm{i}` / `\mathrm{e}`，供 Pandoc 原生可编辑 OMML 和必要的 PNG 回退共同使用；遵守完整控制词及转义边界，保留代码、URL 和 TeX 字面片段。正体常量保留 OMML 正体，普通变量 i/e 仍按原规则使用斜体；原文、数据库和 LaTeX/PDF 导出源码不改写，不猜测 `\du` / `\uppi` 等其他命令的兼容定义。专项为 `tests/test_examzh_math_preview.py`、`tests/test_word_examzh_constants.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_examzh_math_browser.py`；Word 验证须检查实际 OMML 字形、原生公式及失败数量，不能只以请求成功判定公式正确。

<!-- S5 id=25 source=AGENTS.md L33 owner=rendering action=检 type=脚本化 -->
### L33 · 脚本化

- **平行四边形符号**：题干、解析、导入及组卷预览统一支持 `\parallelogram` 与 Unicode `▱`，包括正文、数学环境、`\text{▱}`、上下标及分式；公式速查提供插入入口。网页由 `editor.js` 向本地 KaTeX 注册固定 SVG 字形并保留 MathML 语义，不依赖系统回退字体、不修改第三方库、不放宽 `trust`。PDF/LaTeX 与 Word 仅在导出副本中通过 `qsmith.geometry_symbols` 适配，Word 保留可编辑 OMML，数据库原文不批量改写。代码、图片路径、公式锁与 TikZ 源码不参与符号替换。专项检查为 `tests/test_math_preview_regressions.py`、`tests/test_parallelogram_export.py`，实际浏览器使用 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_parallelogram_browser.py`。

<!-- S5 id=26 source=AGENTS.md L34 owner=rendering action=检 type=脚本化 -->
### L34 · 脚本化

- **圆弧与常见中学符号兼容**：`\wideparen{AB}`、`\overparen`、`\widearc`、默认 `\overarc` 使用随内容伸缩的真实上圆弧；网页复用 KaTeX 基底布局并绘制本地 SVG，保留 MathML 上弧语义，不得替成尖帽、平顶括号或固定宽度的 `\frown`。支持 `\ang` 的默认数值角度与分号分隔度分秒、`\celsius` / `℃`、`\perthousand` / `\textperthousand` / `\permil` / `‰` 及 `\sfrac` 斜分数；`\ang` 的自定义排版选项和 `\overarc` 非默认宽度不得静默吞掉，`\overarc[1]` 与默认等价。默认 PDF 模板直接提供圆弧、摄氏度、千分号与 `\degree` 兼容，出现 `\sfrac` 时预载 `xfrac`，不依赖报错后补包或加载会改写宽帽的 `yhmath`。Word 保留原生可编辑圆弧和斜分数。`tests/fixtures/school_math_symbols.json` 保存 120 组代表性写法与修复前基线；114 组支持项和其余 6 组专用字体/自定义命令的标准替代式分别验证，不自动把 `\mathbbm` / `\mathds` 换字体，也不猜测 `\abs` / `\norm` / `\Var` / `\Cov` 的定义。专项为 `tests/test_school_math_preview.py`、`MATHBANK_TEST_SYMBOL_NATIVE=1 python3 -m pytest --noconftest tests/test_school_math_export.py` 及 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_school_math_browser.py`，需实际核对圆弧宽度、位置、PDF 缺字与形状。

<!-- S5 id=47 source=AGENTS.md L89 owner=rendering action=检 type=脚本化 -->
### L89 · 脚本化

  - **图片尺寸来源**：`qsmith.image_layout` 与前端 `ImageLayoutTools` 明确区分正文图和题末图组的物理尺寸档位，并由回归校验两端一致。显式正文小/中/大为5×4.2、8×6、10.5×7.5cm，题末图组为5×4、8×6、11×8cm；网页按96/2.54换算像素，PDF/Word从同一Python档位派生。表格图片高不超过4cm，四纯图默认紧凑选项不超过3×3cm，独立设置仍生效；右侧窄栏和当前可用宽度优先。auto保留各场景兼容行为，不批量改旧题。Word显式大正文图不得先被旧auto高度截断。专项 `tests/test_image_size_profiles.py`、`tests/test_word_image_size_profiles.py`。

<!-- S5 id=48 source=AGENTS.md L90 owner=rendering action=检 type=脚本化 -->
### L90 · 脚本化

  - **尺寸安全与导出一致性**：网页、LaTeX/PDF 与 Word 对 `small` / `medium` / `large` 使用对应的有界等比例尺寸；题干右侧始终受窄栏上限保护，下方居左、居中或居右仍不得超过当前正文行宽/页面可用宽度。正文图片的独立对齐/尺寸必须同步至题库预览、组卷、PDF/LaTeX 和 Word，带 TikZ 源码时仍保留矢量绘图。`auto` 保留普通图兼容尺寸，但网页可将单张宽幅题末图自适应放大；A4 分页与解答留白必须按自动宽图上限预留，防止页底裁切。

<!-- S5 id=57 source=AGENTS.md L99 owner=rendering action=检 type=脚本化 -->
### L99 · 脚本化

  - **选择题题干末尾括号净化**：后端与前端预编译自动物理抹除题干末尾的全角/半角空括号（如 `(\quad)`、`(   )`），防止与 TeX 模板右侧 `\paren` 宏重叠。PDF/LaTeX 导出副本按选择题题干的逻辑文字末尾定位：连续题干插图前仅保留一个靠右的 `\paren`，图片、恢复的 TikZ、选项顺序及尺寸保持原锚点；末尾独立图组仍遵循整题位置设置。只移除该位置的明确空括号或旧 `\paren`，完整数学定界符一并处理，非空括号、正文表格、代码和插图源码保真；数据库原文与隐藏来源注释不改。专项为 `tests/test_choice_parentheses_export.py`。

<!-- S5 id=63 source=AGENTS.md L105 owner=rendering action=检 type=脚本化 -->
### L105 · 脚本化

  - **Markdown 管道表格兼容**：历史题干、解析与评析中的完整 Markdown 管道表格在共享预览中、软换行折叠前转换为安全 HTML 表格；仅处理明确表头/分隔行且各行列数一致的表块，数学、代码、链接、图片及 TeX 环境内的竖线不得拆列，残缺表格不得猜测补值。宽表保留全部单元格并支持横向滚动；表内图片保持原单元格锚点。LaTeX/PDF 与 Word 在导出副本中共用 `qsmith.markdown_tables` 严格结构解析，分别生成有界换行的原生 TeX 表格和可编辑 Word 表格，不回写数据库。专项为 `tests/test_markdown_table_preview.py`、`tests/test_markdown_table_exports.py` 和 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_markdown_table_browser.py`。

<!-- S5 id=64 source=AGENTS.md L106 owner=rendering action=检 type=脚本化 -->
### L106 · 脚本化

  - **带编号显示公式的导出兼容**：LaTeX/PDF 导出副本将完整、唯一顶层 `\tag` 的 `$$...$$` 改用 amsmath 支持的 `\[...\]` 外壳；完整独立简单 `array` 内唯一顶层编号仅移至同一显示公式的 `\end{array}` 后，标签和数学行原样保留。无编号、多编号、嵌套或残缺结构、字面代码及 TikZ 不参与；禁止删除编号或回写原文。专项纳入 `tests/test_markdown_table_exports.py`，实际验证需编译带编号和宽表的源文。

<!-- S5 id=66 source=AGENTS.md L108 owner=rendering action=检 type=脚本化 -->
### L108 · 脚本化

  - **OCR表格数学外壳纠正**：新OCR副本由 `qsmith.math_markdown.normalize_table_math_wrappers` 仅移除完整单一tabular类正文表格被错误包裹的 `$` / `$$` / `\(` / `\[` 外壳，单元格、内部数学、图引用和空白逐字保留，再进入公式锁。混合算式、array/cases、残缺或错配环境、代码/TeX字面、TikZ、HTML属性及公式锁不参与，不改数据库历史题。专项 `tests/test_ocr_table_wrappers.py`。

<!-- S5 id=68 source=AGENTS.md L110 owner=rendering action=检 type=脚本化 -->
### L110 · 脚本化

  - **LaTeX 段落与换行规范**：双回车（`\n\n+`）代表起新段落；网页预览使用 `mb-preview-paragraph-break` 的 `0.35em` 紧凑间隔，不再用连续两个 `<br>` 撑高。显式双反斜杠（`\\\\`）仍代表硬换行（`<br>`），单回车仅视为空格不打断自然段；解答题小问标号（如 `(1)`、`①`）保留段落分隔。小问自动分段必须保护完整多级公式编号、小数与逗号分隔数字列表，不能将 `式(6.9.5)` 的 `5)` 或 `2, 4, 6, 8. 两人` 的 `8.` 误判为小问，匹配到的句末标点须原样保留。此调整只改变预览间距，不改原文、数据库或 Word/LaTeX 导出的段落规则，公式、表格、代码及图片结构须继续保护。专项 `tests/test_preview_paragraph_spacing.py`。

<!-- S5 id=69 source=AGENTS.md L111 owner=rendering action=检 type=脚本化 -->
### L111 · 脚本化

  - **因为/所以符号导出**：Unicode `∵` / `∴` 仅在 LaTeX/PDF 导出副本中由 `qsmith.geometry_symbols` 转成 `\because` / `\therefore`，正文使用 `\ensuremath`，数学环境及文本宏保持各自模式，防止正文字体缺字。不回写原文，不改变 Word 分支；代码、TikZ、注释、图片路径、URL 和公式锁必须原样保留。专项 `tests/test_reasoning_symbol_export.py`，真实字形仍须通过 XeLaTeX 编译核对。

<!-- S5 id=107 source=AGENTS.md L150 owner=rendering action=检 type=脚本化 -->
### L150 · 脚本化

- **多行分式与分布列留白**：网页共享预处理仅在完整、至少两行的 `array`、矩阵、`cases`、`aligned` / `alignedat` / `gathered` 等数学环境中，为含分式的单元格使用 KaTeX 原生透明盒补充上下尺寸；必须保留原文字/显示数学样式，让行高、分布列横竖线及编号按真实高度共同排版，不得仅用 CSS 行距或缩小分式。单行、`smallmatrix`、字面代码与残缺结构不自动扩高；显式行距、注释和嵌套环境保留，顶层编号仍留在原行。数学内已有 `\strut` / `\vphantom` 是排版信息，不能全局剥离。修复只作用于预览副本，不回写输入、数据库或导出；专项 `tests/test_fraction_spacing_preview.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_fraction_spacing_browser.py` 检查真实字形间距、表格线与分子的距离、字号、窄屏、规范按钮及保存状态。

<!-- S5 id=108 source=AGENTS.md L151 owner=rendering action=检 type=脚本化 -->
### L151 · 脚本化

- **答案预览的行内分式留白**：题库详情、解析编辑、导入题卡和组卷展开答案共用 `app.css`。KaTeX 含堆叠分式的行内排版片段上下各留 `0.14em`，保留原字号、自然换行、独立公式版式和 LaTeX 原文。浏览器专项 `tests/test_fraction_spacing_browser.py` 按字形边界核对桌面和窄屏换行后的上下间距。

<!-- S5 id=112 source=AGENTS.md L155 owner=rendering action=检 type=脚本化 -->
### L155 · 脚本化

- **正文内 TikZ 矢量导出**：LaTeX/PDF 导出保留题干与选项之间、正文段落之间及表格单元格内的图片锚点，并按上传路径匹配 `content_tikz_assets.image_path`，在原位置输出对应 TikZ 源码。禁止因保留锚点而将有源码的绘图降为预览 PNG；普通图片或无对应源码的图片继续使用 `includegraphics`。源码必须在题干格式化完成后恢复，完整保留注释、换行和数学定界符；表内绘图受单元格行宽与 4cm 高度限制，正文绘图受当前行宽与 9cm × 6cm 上限限制。旧题仅有 `tikz_code` 时，只在恰有一个可识别的 TikZ 图片路径时建立兼容对应。原生验收使用 `MATHBANK_TEST_TIKZ_NATIVE=1 python3 -m pytest --noconftest tests/test_inline_tikz_export.py`，在不提供预览 PNG 的条件下实际编译并检查 PDF 矢量路径与位图对象。

<!-- S5 id=115 source=AGENTS.md L158 owner=rendering action=检 type=脚本化 -->
### L158 · 脚本化

- **TikZ 角标与实绘圆验收**：三维计划可用 `right_angle(P,D,C)`，需对应实际绘制的两条射线，三维点积验算通过后在所在平面构造小方框并统一投影。带图三维计划必须单列 `reference_right_angles`，对照其图元覆盖；只有参考原图明确可见或用户明确要求时才画，普通棱线交会不当成角标。已有 OCR 实图比对检查角标遗漏、增添或错放。题文明确写出等腰梯形等的具名外接圆时优先由 `circumcenter` 和 `circle_through` 共用模型单位。普通源码预览在 `qsmith.tikz_circle_review` 识别出可绑定题设的外接圆时，于同一次 XeLaTeX 编译记录点锚与页面边界，检查实际 PDF 中可辨认的完整矢量圆的中心、圆形与题设过圆点。不一致拒绝发布预览，未能绑定则明确提示待核对。旧源码无需新元数据，探针只存在于临时编译副本，不进入保存或导出。工作台 `/api/render_tikz` 接受可选 `context`，单题 OCR 同样传入题文并沿用原图回退。专项 `tests/test_tikz_circle_review.py` 与 `tests/test_tikz_spatial.py`，原生测试设 `MATHBANK_TEST_TIKZ_NATIVE=1`。

<!-- S5 id=118 source=AGENTS.md L161 owner=rendering action=检 type=脚本化 -->
### L161 · 脚本化

- **可计算的平面 TikZ 构造**：新绘图有题文或指令时，绘图提示允许模型一次返回结构化构造或完整 TikZ。`qsmith.tikz_geometry` 用固定 Python 公式计算中点、垂足、反射、两直线交点、三角形顶点、内心、内角平分线交点、圆切点、圆和椭圆的割线交点。不执行模型给出的算式或程序。校验有界点名和图元、依赖顺序、退化、分支、引用题文的度量断言与圆锥曲线参数一致性。`drawn_segment` 和 `on_drawn_segment` 绑定实际渲染路径的两端，后者同时验算点在线段内。点坐标、路径端点、角标与可见点名共享同一数据，并等比例转换为可编辑 TikZ。断言只覆盖提交的条件，仍需核对题意、连线、标注与排版。复杂图或原有源码修改可返回完整 TikZ。拒绝截断或不能通过校验的计划，不追加模型重试。工作台保留挂载与编译预览约束，单题 OCR 仍使用原图回退与现有视觉复核。专项为 `tests/test_tikz_geometry.py` 与 `tests/test_multimodal_ai.py`，使用隔离源码副本，真实验收需编译并查看图元与数学字形。

<!-- S5 id=299 source=AGENTS.md L356 owner=rendering action=检 type=脚本化 -->
### L356 · 脚本化

- **有限公式字形比较**：`_math_key` 仅将明确关系符别名及Unicode写法（`\le`/`\leq`/`≤`、`\ge`/`\geq`/`≥`、`\ne`/`\neq`/`≠`、`\lt`/`<`、`\gt`/`>`）及ASCII单字母/数字脚标的可选花括号作为排版差异，匹配后仍恢复原公式源码。斜关系符、字体/向量、一般或多字符分组、区间、文本宏及数学推导不放宽；包含 `verb`/`Verb`/`lstinline`/`mintinline`/`detokenize`/`url`/`path` 等字面宏时整式严格保留，不能把代码或路径内容当数学排版归一化。本地已核对的正常差异不再产生视觉核验请求。专项 `tests/test_math_key_equivalence.py`。

<!-- S5 id=303 source=AGENTS.md L360 owner=rendering action=检 type=脚本化 -->
### L360 · 脚本化

- **来源排版兼容**：题段识别包含 `题 1.`、加粗/LaTeX 包装题号及 `【题 1.】`；有界的品牌解析标题（如 `【星空解析】`）与标准页脚不能混入题干，公式环境内的同名文本不得切段。仅紧接 choices/A选项的纯空答题括号视为排版；普通数学括号、区间仍严格核对。答案前置的纯字母/数字摘要仅在原文明确“故选/答案为”同一值且解释完整保留时视为重复排版。诊断 `source_matches` 保留唯一正文/原答案片段的原文与精确偏移，重复占用来源不输出可信映射。专项 `tests/test_pdf_source_matching.py`。

<!-- S5 id=342 source=AGENTS.md L403 owner=rendering action=检 type=脚本化 -->
### L403 · 脚本化

- **Markdown 图片与混合绘图保真**：PDF/LaTeX 导出准确分离 Markdown 图片的真实路径、可选标题及尖括号语法，题末分离与独立对齐/尺寸按完整图片锚点处理；标题里的括号或环境命令不得改变题图位置。原生 TikZ 与独立普通图片按原顺序保留，不因发现 TikZ 而批量删除图片。`answer_tikz_assets` 仅凭明确的 `image_path` 在原锚点替换对应预览，未绑定图片不猜配；答案绘图使用与题干相同的宏包及库，学生卷仍不输出答案资源。不放宽受控文件名、路径、预检或打包守卫，不回写原题文及资产。专项为 `tests/test_pdf_image_integrity.py`；`MATHBANK_TEST_EXPORT_NATIVE=1 python3 -B -m pytest --noconftest tests/test_pdf_image_integrity.py` 实际编译三模板的学生/含答案卷，核对普通图内容与顺序、TikZ 矢量图、页内边界，并渲染核对图文及分页。

<!-- S5 id=343 source=AGENTS.md L404 owner=rendering action=检 type=脚本化 -->
### L404 · 脚本化

- **网页模拟与实际 PDF 边界（2026-10-26）**：网页 A4 使用 HTML/KaTeX 模拟排版，正式 PDF 以 XeLaTeX 的实际编译结果为准。普通带图题的题干与配图按实际高度测量，能容纳一页时一起换页；超过一页的长题释放回可分页正文，含浮动体、长表格、脚注或显式分页等内容沿用原排版，不用巨大不可分页盒强塞整题。导出副本仅将正文及文本参数中的裸 `△` / `∠` 适配为数学字体；已有数学环境中的 Unicode 数学类别、现有命令、邻接字母、代码、URL、图片路径、TikZ、注释与公式锁保留，Word 行为与数据库原文不变。专项为 `tests/test_export_geometry_glyphs.py`、`tests/test_pdf_export_diagnostics.py` 与原分页回归；原生编译须检查实际题图同页及长题完整性。

<!-- S5 id=353 source=AGENTS.md L414 owner=rendering action=检 type=脚本化 -->
### L414 · 脚本化

- **省略扩展名的图片引用**：PDF/LaTeX 导出允许合法 `\includegraphics{diagram}` 在已绑定受控图片中唯一解析到 `diagram.png` 等支持类型；精确引用、扩展名补全、预检资源及最终打包守卫共用同一解析。不存在、歧义、未绑定及不安全引用仍拒绝；保留区只恢复实际消费且已绑定的资源，不改题目原文或数据库。验证纳入 `tests/test_export_preflight.py`，原生专项使用 `MATHBANK_TEST_EXPORT_NATIVE=1 python3 -B -m pytest --noconftest tests/test_export_preflight.py`，须编译预检副本及解压的源码包并检查实际嵌入图片。

<!-- S5 id=354 source=AGENTS.md L415 owner=rendering action=检 type=脚本化 -->
### L415 · 脚本化

- **导出图片预检与回溯**：PDF、LaTeX源码ZIP及全套归档在构建最终TeX后逐题交叉核查实际图片引用与受控文件；缺失、不可读或不安全资源明确阻断，不能用占位图当完整正式卷。实际需要且可安全恢复的保留区资源沿用既有恢复链，未用参考图不触发恢复；编译/打包边界再次检查且复制失败不得吞掉。预检在 `.system_generated/export_preflights/` 原子保留最近100份JSON（2MiB上限），记录题ID、字段、路径、源码/题目/资源哈希及状态，不含完整题文或凭据；成功响应 `X-Export-Preflight-ID`、ZIP内 `export-preflight.json`，失败响应保留报告ID，`GET /api/paper/export/preflight/{id}` 可回读。网页仅保留最近5个报告ID并可展开核对，不把资产通过等同于PDF编译成功。专项 `tests/test_export_preflight.py`。

<!-- S5 id=357 source=AGENTS.md L418 owner=rendering action=检 type=脚本化 -->
### L418 · 脚本化

  - `qsmith.latex_diagnostics` 始终先构建本地结构化诊断；缺字直接给本地公式写法建议，不请求 AI。其他错误在 `PREFER_PARSE_MODEL` 对应的试卷智能拆解模型配置有效时可补充 AI 建议，未配置或调用失败继续显示本地结果；AI 不改写原题或替换编译器证据。网页错误页展示原因、建议、可定位题目及技术信息。专项为 `tests/test_latex_diagnostics.py`、`tests/test_pdf_export_diagnostics.py`；支持 PDF、LaTeX ZIP 源码包及 Word ZIP 导出。

<!-- S5 id=358 source=AGENTS.md L419 owner=rendering action=检 type=脚本化 -->
### L419 · 脚本化

  - 缺字门与原文保护专项为 `tests/test_pdf_compile_gate.py`、`tests/test_export_geometry_glyphs.py`，页面诊断用 `tests/test_pdf_export_ui.py`；`MATHBANK_TEST_LAYOUT_NATIVE=1 python3 -B -m pytest --noconftest tests/test_pdf_short_question_layout.py tests/test_pdf_runtime_scope.py` 验证短题图文实测同页、长题/多图/留白正常跨页及未闭合参数的题范围诊断。`MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_pdf_export_browser.py` 使用独立源码服务、合成题目与空 API 设置验证实际 PDF/打包错误页和数据库原文不变；AI 补充解释用模拟接口验证，与真实付费调用和 Windows 原生验收分别报告。

<!-- S5 id=360 source=AGENTS.md L422 owner=rendering action=检 type=脚本化 -->
### L422 · 脚本化

- **关系符号与表格内公式**：Word 公式的 `\lt` 和 `\gt` 仅按完整、未转义的 TeX 控制序列替换，保留 `\ltimes`、`\gtrsim` 等独立符号。LaTeX 表格在外层识别行、列分隔符及横线命令，保留矩阵、分段函数等嵌套环境及花括号组内的内容。专项为 `tests/test_word_export.py`，核对实际 OMML 符号、矩阵全部条目、表格行列及降级数。

<!-- S5 id=361 source=AGENTS.md L423 owner=rendering action=检 type=脚本化 -->
### L423 · 脚本化

- **公式边界与导出提示**：`qsmith.word_math` 为 Word 段落、列表、公式预转换和输出提供一致的边界。正文金额保留美元符号，紧接闭合的 `$5$` 与数值乘积仍按公式处理。配对扫描完整保留嵌套 `cases` 等环境，并接受 `\begin` / `\end` 后的空白。独立 `equation`、`gather`、`align`、`alignat` 等环境在转换副本中适配为可编辑 OMML，`align` / `alignat` 的对齐点映射为交替左右对齐的原生列。公式默认按无编号排版。代码示例、转义和金额保留为文字。已识别的残缺定界符、未闭合环境与转换失败均计入 `X-Word-Failed-Formulas`，原文以红色「公式待核对」显示，残缺边界附原因。ZIP 计数为两份文档中各处标记之和，前端显示该计数及查看提示。专项为 `tests/test_word_export.py`、`tests/test_frontend_usability.py`，核对实际 OMML 结构、失败数与红字。

<!-- S5 id=362 source=AGENTS.md L424 owner=rendering action=检 type=脚本化 -->
### L424 · 脚本化

- **Word 显式公式编号**。转换副本提取结构完整的明文 `\tag` / `\tag*`，公式主体继续生成可编辑 OMML。整式编号用同段的 Word 文本显示，独立正文公式通过制表位居中并将编号靠右。多行环境按作者指定的行绑定编号，用原生数学列保留各行基线。`\tag` 补一对圆括号，`\tag*` 保留编号文本。带 TeX 排版命令、编号归属不明或转换失败的公式沿用原始含编号源码进行 PNG 保真，无法保真时显示红色「公式待核对」。专项在 `tests/test_word_export.py` 核对主体 OMML、可见编号、行归属及降级数。

<!-- S5 id=363 source=AGENTS.md L425 owner=rendering action=检 type=脚本化 -->
### L425 · 脚本化

- **题干与答案图片分离**：`PreparedQuestion` 分别保存题干图片与答案图片，答案 Markdown 图片保留原锚点；普通学生卷不得写入或嵌入答案专用图，含答案卷只在答案解析区输出相应图片。题干/选项显式共用的图片两处保留，历史未锚定题图继续兼容；答案图片归属复用 `question_assets.image_reference_spans` 并包括 `answer_tikz_assets.image_path`，不能把无锚点答案绘图当作历史题图。Markdown 图片的标题与尖括号路径须正确识别，表格、列表及多图顺序保持不变，不回写原题。专项为 `tests/test_word_answer_images.py` 与 `tests/test_word_export.py`，检查实际媒体内容、学生 DOCX 不含答案媒体及 ZIP/单 DOCX 端点，并渲染核对图片位置。

<!-- S5 id=364 source=AGENTS.md L426 owner=rendering action=检 type=脚本化 -->
### L426 · 脚本化

- **正文列表转换**：题干和答案解析中的完整默认 `enumerate` / `itemize` 由 `qsmith.word_lists` 严格解析，再生成原生 Word 编号／项目符号段落，保留嵌套层级、独立列表从 1 开始与 `\item[标签]` 的替代标签语义。列表须在普通段落拆分与内部表格提取前定位，内部公式继续使用可编辑 OMML，表格、图片及列表后的正文保持原顺序；不能靠删除 `\begin` / `\item` 命令掩盖结构丢失。代码、数学环境、URL、图片路径、TeX 字面及 HTML 属性不作列表解析；不支持的列表参数、残缺闭合或含不明确前言的结构保留原文，不猜测吞字。仅改变导出副本，数据库及原源码保持不变。专项为 `tests/test_word_lists.py` 与 `tests/test_word_export_lists.py`，须用实际 Pandoc 核验截图类题的原生分式，并渲染 DOCX 核对编号、段落与公式。

<!-- S5 id=367 source=AGENTS.md L429 owner=rendering action=检 type=脚本化 -->
### L429 · 脚本化

- **复杂表格与图片锚点**：Word 导出必须先在完整题干中提取 `tabular`，再拆分普通段落，禁止因单元格图片周围空行而泄漏原始 LaTeX。正文与表格内 Markdown 图片按原锚点写入；只有题末可分离图片簇使用 `figure_align`，前面含正文或表格图片时也必须独立生效。三列比较表总宽固定为 9000 DXA，短标签首列窄于两列正文，`tblW`、`tblGrid` 与 `tcW` 必须一致，单元格图片同时受最大宽高约束。`\multicolumn` 与 `\multirow` 必须分别生成原生 Word 横向和纵向合并，不得以源码文字或重复空单元格代替。

<!-- S5 id=369 source=AGENTS.md L431 owner=rendering action=检 type=脚本化 -->
### L431 · 脚本化

- **Pandoc 安装收尾与诊断**：通过校验的 ZIP 保留在组件 `downloads/` 中，重试复用前必须重新核对大小和 SHA-256；校验、解压、启动验证、Word 公式验证、安装与正式位置启动复核须分别显示阶段。只有正式目录启动复核成功、安装函数返回后才能发布任务成功；发布或复核失败须恢复旧组件，恢复失败须保留备份并明示错误。日志、验证文档及暂存目录清理失败不得覆盖安装结果或阻断终态更新。安装错误须保留失败阶段、进程返回码/异常、标准错误及日志调用链；重新进入进行中的安装任务，失败后也须恢复重试、兼容导出和取消入口。macOS/Windows CI 使用 `QSMITH_TEST_PANDOC_NATIVE=1 python -m pytest --noconftest tests/test_runtime_components.py`，实际验证固定官方包、含中文空格路径、OMML 与缓存复装；隔离测试不得写入用户组件目录。

<!-- S5 id=441 source=AGENTS.md L510 owner=rendering action=检 type=脚本化 -->
### L510 · 脚本化

- **跨平台测试执行边界**：较大的 Node 行为脚本通过 UTF-8 标准输入（`node -`）执行，避免 Linux 单参数长度限制；源代码与全部断言保持完整。普通 API/来源保真单元测试不依赖本机已安装 XeLaTeX 或 Pandoc，使用受控编译/原生公式替身验证业务契约；实际编译、字形与可编辑公式继续由明确的原生专项验证，缺失组件的失败响应仍须单独覆盖，不能将失败当作成功。
