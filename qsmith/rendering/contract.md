# qsmith.rendering contract

## 范围

本包只负责“把已确定的题目与卷结构生成输出”，以及生成前对源文/图片/符号的安全预处理。它不选题、不校验 AP/国内物理卷结构、不提供 HTTP API、不写数据库。

B9 迁移的 canonical 模块：

| 模块 | canonical | 原路径 shim |
| --- | --- | --- |
| `export_preflight` | `qsmith.rendering.export_preflight` | `qsmith.export_preflight` |
| `latex_diagnostics` | `qsmith.rendering.latex_diagnostics` | `qsmith.latex_diagnostics` |
| `paper_helper` | `qsmith.rendering.paper_helper` | `qsmith.paper_helper` |
| `tex_helper` | `qsmith.rendering.tex_helper` | `qsmith.tex_helper` |
| `word_export_helper` | `qsmith.rendering.word_export_helper` | `qsmith.word_export_helper` |
| `word_lists` | `qsmith.rendering.word_lists` | `qsmith.word_lists` |
| `word_math` | `qsmith.rendering.word_math` | `qsmith.word_math` |

B1 起已有的 `geometry_symbols`、`image_layout`、`markdown_helper`、`markdown_tables`、`math_markdown` 继续属于本包，不是 B9 新移动目标。`tex_helper` / `markdown_helper` 是输出前的源文预处理工具，不改变“rendering 不负责选题/卷结构”的边界。

## 输出契约

- 图片排版的 `image_layouts[path]` 保留 `align`、`size`，可选 `width_cm` 为 1–18 的有限数值，保留两位小数。自定义宽度优先于尺寸档位，保持原图比例，实际输出受页面或表格可用范围约束；不能输入任意 CSS/TeX。题末图含自定义宽度时保留正文锚点，不再被题末图组的统一尺寸覆盖。网页、Word 和 LaTeX 共用此含义；专项为 `tests/test_image_layout.py`。

### LaTeX / PDF

- `build_latex_document` 生成 exam-zh 兼容文档源；题型、分值、卷头、页数/题数/总分/时长来自调用方传入的卷结构，不在本包重新判定。
- 选择题末尾空括号清洗、题末/正文图片锚点、表格、公式编号、`\fillin`、特殊符号只在导出副本中处理；数据库原文不被本包改写。
- `compile_tex_to_pdf` 在受限临时环境中调用本机 XeLaTeX；缓存键包含源文/资源/策略版本，进程内最多 20 项。编译失败抛出既有异常并保留可诊断日志，不返回伪造 PDF。
- `create_tex_zip_package` / `create_full_bundle_zip_package` 只打包显式给出的源文与资源，不扫描或上传正式数据库。

### Word

- `build_word_document` 使用原生可编辑 OMML；公式优先由 Pandoc/兼容转换链生成，失败时按既有策略产生诊断或受控回退，不能把普通图片静默冒充原生公式。
- `word_math` 先识别代码、URL、TeX 字面、公式锁定与损坏边界，再划定公式；`word_lists` 只转换有完整 LaTeX 列表结构的 prose，不猜改残缺列表。
- `create_word_bundle_zip` 只打包已生成的文档及显式资源；不读取正式数据库。
- Word 导出必须保留 exam-zh 正体常量（`\iu` / `\upi` / `\eu` / `\upe`）的既定适配、平行四边形/圆弧/摄氏度/千分号等符号行为；原文与数据库不批量改写。

### 预检与诊断

- `preflight_paper_export` / `assert_tex_image_files` 是 fail-closed：缺图、越界、不可读资源必须失败；报告只包含哈希、相对资源位置和检查结论，不含题文、密钥或真实绝对路径。
- `latex_diagnostics` 只从编译输出提取缺字/文件/命令错误并生成本地诊断；AI 解释只作为可选合并结果，不把模型输出当作编译事实。
- `tex_helper` / `markdown_helper` 只做有界解码、清洗和受限展开；不执行宏、不访问网络、不写数据库，未识别结构保持原样或明确报错。
- `geometry_symbols` 只在导出副本中转换明确列出的符号；代码、URL、图片路径、TikZ、公式锁定内容必须保护。

## 依赖方向

允许：

```text
rendering -> questions, storage, paths, exchange.content_sources, runtime
rendering -> rendering.* (package siblings)
rendering.paper_helper -> papers.paper_layout
```

禁止：

```text
rendering -> main, scripts, FastAPI app startup
rendering -> 数据库初始化/写入、正式上传目录写入、付费模型调用
rendering -> 选题或卷结构判定（这些属于 papers）
```

`papers` 不导入 `rendering`；本包对 `papers.paper_layout` 的依赖是单向边，因此 papers 与 rendering 之间无环。`questions` 对 `math_markdown` / `tex_helper` 的既有只读依赖保持不变，不在本批扩展为新的双向业务边界。

## 兼容 shim

B9 为 7 个旧平铺路径生成显式 shim：文档字符串 + 一条 `from qsmith.rendering.<module> import (...)` + 字符串 `__all__`。每个 shim 导出的对象与 canonical 模块是同一对象，不复制实现。12 个 B9 shim 共导出 495 个名字，逐模块导出、迁移前调用方和退出条件见 `.工作区/项目治理/B9/registry/shims.json`。

**退出条件**：B10 最终验收后由主 Agent 裁定删除；删除前必须全仓搜索旧导入并按批次单独执行，不得在本批提前删除或改写为隐式动态导入。

## 非目标

- 不在本包决定“选哪些题”或“是否满足 42+4 / 各 50%”等卷结构规则。
- 不把 XeLaTeX、Pandoc、Word 的安装或真实服务可用性写成已保证；隔离测试只在具备工具时做真实编译，否则明确记录跳过。
- 不改变版本号、数据库 schema、API 路径、题目原文或 B7/B8 已验收模块。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=23 source=AGENTS.md L31 owner=rendering action=迁 type=契约 -->
### L31 · 契约

- **公式渲染**：KaTeX（已下载至本地支持 100% 离线数学公式渲染），必须支持题干与解析框实时解析、秒级渲染。

<!-- S5 id=44 source=AGENTS.md L86 owner=rendering action=迁 type=契约 -->
### L86 · 契约

  - **插图锚点与预览同步**：题末单图或连续图片簇继续由 `figure_align` 控制题干右侧、下方居左、下方居中或下方居右排版；必须逐段区分正文锚定图片和位于完整题干末尾的连续图片组，不得因前面已有正文图片而禁用题末图片组。图片后仍有正文、表格闭合结构、标题或说明时，该图片保留原始正文锚点；未闭合的表格或选项环境也不得抽取其图片。Python 共用 `qsmith.image_layout.split_image_anchors`，前端共用 `ImageLayoutTools.split`。`tabular`、`tabular*`、`tabularx`、`longtable`、`tblr`、`longtblr`、`talltblr` 单元格内图片不得抽取到题末，多图复杂题的网页与 PDF 顺序必须和题库详情一致。

<!-- S5 id=52 source=AGENTS.md L94 owner=rendering action=迁 type=契约 -->
### L94 · 契约

  - **各预览区选项一致性**：题干、解析、评析及编辑器解析预览都必须在 KaTeX 完成后调用 `adaptChoicesGridLayout`，避免长文字与公式在默认四列中重叠；文字选项标号对齐首行，只有纯图片选项标号居中。公式上下留白需按真实字形边界验证，超宽公式须验证实际可滚动到中央分母和末端。

<!-- S5 id=54 source=AGENTS.md L96 owner=rendering action=迁 type=契约 -->
### L96 · 契约

  - **美元符号预览**：预览副本将高置信度正文金额（包括行末金额后换行续写正文，如 `$90.00 price`、`$5 and $10`）、孤立美元与文本态 `\textdollar` 渲染为独立的可见美元符号，避免跨句/选项配成数学定界符；`$5$`、`$2+3$`、跨行公式、代码、TikZ、图片路径与公式锁保留。KaTeX 提供 `\textdollar` 兼容宏；不回写题目或修改导出源码。闭合数字×变量表达式（如 `$2 xy+3$`）优先保留数学；文本态TeX空格只消费未配对单反斜杠，`\\` 后空格不得破坏硬换行。代码、URL、链接目标与TeX字面片段在预览副本中用安全 `code.mb-preview-literal` 节点，沿用KaTeX默认忽略code，防止其中美元吞掉后续公式；字体继承主题。验证 `tests/test_math_preview_regressions.py`、`tests/test_currency_preview_browser.py`。

<!-- S5 id=58 source=AGENTS.md L100 owner=rendering action=迁 type=契约 -->
### L100 · 契约

  - **exam-zh `\paren` 预览兼容**：试题教研工作台将文本态 `\paren` 转换为靠右的 HTML 空括号，数学环境保持原样交给 KaTeX；A4 组卷预览仍按题型生成括号，最终 PDF 仍交由 exam-zh 的 `\paren` 宏排版。

<!-- S5 id=62 source=AGENTS.md L104 owner=rendering action=迁 type=契约 -->
### L104 · 契约

  - **LaTeX tabular 表格网格渲染**：`\begin{tabular}` 自动解析转换为现代居中、带微边框的响应式 HTML5 表格，保留 LaTeX 原生源码导出。

<!-- S5 id=65 source=AGENTS.md L107 owner=rendering action=迁 type=契约 -->
### L107 · 契约

  - **公式归一化保真**：OCR/拆卷后处理与历史题预览只补全高置信度的裸数学片段，不凭题意改写向量字形。已有跨行定界符、转义美元、嵌套数学/表格结构、公式锁定 ID、OCR 协议标记及前端内部公式占位符必须完整保护。表格单元格的裸公式与已包裹公式可混用，不得把内部占位符再次当作上下标。后端保留自带数学模式的 `equation` / `align` / `alignat` / `gather` / `multline` 等独立环境供导出，仅 `cases` / `aligned` 等子环境需要补外层定界符；前端另做 KaTeX 兼容转换，不能反向改写导出源。`multline` 的网页预览保留各行，原生导出保留原始首末行对齐。

<!-- S5 id=116 source=AGENTS.md L159 owner=rendering action=迁 type=契约 -->
### L159 · 契约

- **TikZ 点名避线**：绘图和纠错提示对照实线、虚线、曲线、坐标轴和延长线。`qsmith.tikz_label_layout` 在单页 XeLaTeX PDF 中对可定位的单字母大写点名检查字形内部框和实绘路径。AI 生成图可对末尾独立、常规样式的同名点标注试移一次，仅改文字偏移；第二次编译消除冲突后同时采用新图和源码，清理弃用预览。手工源码编译仅提示冲突。单题 OCR 明确检测到冲突且试移失败时沿用原图回退。复杂文字和无法关联的点名继续使用现有人工或视觉复核。真实 PDF 验收检查压线识别、试移结果、几何坐标及弃用预览清理。

<!-- S5 id=344 source=AGENTS.md L405 owner=rendering action=迁 type=契约 -->
### L405 · 契约

- **四图选项紧凑排版**：四个选项各只有一幅图片时，PDF/LaTeX 使用四列选项，每图受 3cm × 3cm 及当前单元格行宽限制，标号与图居中对齐；有 TikZ 源码时同样限宽且保留矢量。普通文字选项、含说明或多图的复杂选项、显式选项排版参数继续沿用原有规则，不能通过删除图片或改写题意强行凑成四列。

<!-- S5 id=345 source=AGENTS.md L406 owner=rendering action=迁 type=契约 -->
### L406 · 契约

- **试卷模板与排版**：

<!-- S5 id=346 source=AGENTS.md L407 owner=rendering action=迁 type=契约 -->
### L407 · 契约

  - 提供 `exam`（常规）、`quiz`（小练）、`exam_19`（高考 19 题跳跃）三套模板。插图自动映射 `wrapfigure` (右侧)、`figure` (居中)、`adjustbox` (右下)。

<!-- S5 id=347 source=AGENTS.md L408 owner=rendering action=迁 type=契约 -->
### L408 · 契约

  - 题干、参考答案与答题卡只要生成含 `max width` 的 `\includegraphics`，导言区必须使用 `\usepackage[export]{adjustbox}`，保证自适应图片参数可由 `graphicx` 识别。

<!-- S5 id=348 source=AGENTS.md L409 owner=rendering action=迁 type=契约 -->
### L409 · 契约

  - 含题干或本次输出答案的 TikZ 源码/绘图资产时，整卷导出须加载与绘图工作台一致的 `pgfplots`（`compat=1.16`）及 TikZ 绘图库，覆盖函数坐标系、阴影填充和节点装饰，避免预览成功而源码导出编译失败；无此类绘图的试卷不额外加载这些依赖。

<!-- S5 id=349 source=AGENTS.md L410 owner=rendering action=迁 type=契约 -->
### L410 · 契约

  - 导言区注入 `\raggedbottom` 防止大题标题下方拉伸。

<!-- S5 id=350 source=AGENTS.md L411 owner=rendering action=迁 type=契约 -->
### L411 · 契约

- **模板内置与编译缓存**：

<!-- S5 id=351 source=AGENTS.md L412 owner=rendering action=迁 type=契约 -->
### L412 · 契约

  - `templates/exam-zh/` 全量内置 `exam-zh.cls` 及其依赖宏包，保障离线免配置编译。

<!-- S5 id=352 source=AGENTS.md L413 owner=rendering action=迁 type=契约 -->
### L413 · 契约

  - 后端线程安全 LRU 内存缓存（容量 20）根据源码 MD5 与配图修改时间复用 PDF 字节流。

<!-- S5 id=355 source=AGENTS.md L416 owner=rendering action=迁 type=契约 -->
### L416 · 契约

- **编译诊断与导出**：

<!-- S5 id=365 source=AGENTS.md L427 owner=rendering action=迁 type=契约 -->
### L427 · 契约

- **解耦与原生 OMML**：`qsmith.word_export_helper` 使用 python-docx 生成试卷结构，公式批量由 Pandoc 转为 Word 原生 OMML (`m:oMath`)，导出默认返回包含试卷正文与含答案解析两份文档的 `.zip` 打包。 `tests/test_omml_structural_compatibility.py` 的 XML/本地预览兼容检查始终运行；真实 Word 分式往返例沿用现有原生 Word 测试的 Pandoc 可用性入口，未安装时明确跳过，安装后保留原生公式数、分式/变量及零提取疑点的全部断言。此跳过不代表原生往返验收通过，也不改变生产导出的兼容降级行为。

<!-- S5 id=366 source=AGENTS.md L428 owner=rendering action=迁 type=契约 -->
### L428 · 契约

- **图片选项导出**：`choices` 内图片必须按原选项顺序写入带 A/B/C/D 标号的 Word 单元格，不能抽到题干旁或作为题末图片重复输出。纯图片选项使用无边框的标号/图片双单元格，让标号位于图片正左侧垂直居中，不能落在图片底部。选项渲染须传入题目图片资源与独立布局设置，图片路径不计入选项文字长度；四个纯图片或短文字图片选项优先一行四列，较长文字按内容转为两列或一列，图片始终按单元格可用宽高等比例缩放。

<!-- S5 id=370 source=AGENTS.md L432 owner=rendering action=迁 type=契约 -->
### L432 · 契约

- **降级机制**：Pandoc 缺失或转换失败时调用 XeLaTeX 栅格化为 PNG 兜底，失败显示红色 `[公式待核对：...]`。

<!-- S5 id=371 source=AGENTS.md L433 owner=rendering action=迁 type=契约 -->
### L433 · 契约

- **字体与版面规范**：

<!-- S5 id=372 source=AGENTS.md L434 owner=rendering action=迁 type=契约 -->
### L434 · 契约

  - 正文中文字体使用宋体 10.5pt，英文/数字使用 Times New Roman 10.5pt；主标题使用华文中宋，大题标题使用宋体 11pt 加粗。

<!-- S5 id=373 source=AGENTS.md L435 owner=rendering action=迁 type=契约 -->
### L435 · 契约

  - 填空题 `\fillin` 在 Word 中必须生成可编辑的本地下划线，默认宽度为 18 个不换行空格，不得将横线转为公式图片。

<!-- S5 id=374 source=AGENTS.md L436 owner=rendering action=迁 type=契约 -->
### L436 · 契约

  - OMML 变量使用 Times New Roman 斜体（加 `m:nor` 保护），数字/运算符使用正体；严禁对所有数学 run 注入 `w:sz` 防止 WPS 显示异常。

<!-- S5 id=375 source=AGENTS.md L437 owner=rendering action=迁 type=契约 -->
### L437 · 契约

  - 页面采用 A4，四边 2.54cm，正文使用至少 18pt 行距。

## 模块维护约束

- **Pandoc 按需运行组件**：Word 导出前先复用通过启动校验的用户指定、QSmith Studio 管理或系统 Pandoc；缺失时须由用户一次确认后，由 `qsmith.runtime_components` 按 Windows x64 / macOS arm64 / macOS x86_64 下载固定版本。下载顺序为 Pandoc 官方 GitHub Release 后 SourceForge 备用镜像，两者必须通过同一份固定 SHA-256、大小、安全解压、`pandoc --version` 与真实 OMML DOCX smoke 后才能原子安装到 `.system_generated/runtime/pandoc/`；安装完成后必须自动续接原 Word 导出，不得要求用户选路径、配 PATH 或重启服务。
