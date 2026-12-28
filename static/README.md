# static

## 职责

`static/` 保存网页入口、预编译离线样式、字体、第三方浏览器库和按顺序加载的前端脚本。Tailwind CSS 在源码维护阶段通过 `python -m scripts.build_tailwind` 编译到 `static/css/tailwind.css`；页面不使用 ESM 或前端框架。

## 入口

`static/index.html` 是主页面；`static/js/` 的脚本由它按依赖顺序加载。接口调用统一走 `static/js/api.js`；`static/js/desktop.js` 是桌面宿主的唯一适配层，在 `api.js` 之后、所有业务脚本之前加载。

`classification-review.js` 在 `api.js` 之前加载，负责题卡复核、单题分类预览、结构复杂度和教学角色控件。`import.js` 负责原文校对和保存，`document-import-session.js` 在恢复工程或合并后续识别结果时保留人工修改。

`import-formula-review.js` 在 `editor.js` 之后、`import.js` 之前加载，负责导入题卡的逐公式审核。所有解析出的数学公式和单独符号均可点击接受、编辑并预览，或通过现有 PDF 原页裁剪窗口重新识别，不以自动疑点判断作为操作门槛。待审核公式在正文原位标红，普通公式保持正常颜色；可点击不代表识别正确，主动检查也不自动新增错误警告。公式按字段、清理后原文快照和字符范围绑定，同一公式的多次出现分别处理。旧提示缺少可靠位置时，由用户点击正文公式建立绑定。截图结果先预览、允许修改，再替换指定公式继续审核。

导入题卡另提供“整题重识别”和仅选择题显示的“选项重识别”：两者复用原 PDF 裁剪弹窗，整题结果只替换题干并保留答案与解析，选项重识别只替换唯一 `choices` 环境。识别结果先在弹窗中可编辑预览，确认后才写入；题卡内容、导入代次或工程会话变化时丢弃迟到结果。

长题干可用“展开题文”切换为题卡全宽预览，“返回编辑”恢复编辑区并保留校对内容。截图识别完成后，弹窗显示原页截图、识别公式和确认操作；“重新框选”返回原页裁剪。

导入中心顶部不再重复展示标题与说明，将四步流程条与“收起步骤 / 收起设置”合并为单行；收起步骤后桌面端把这两个按钮停靠到顶部导航栏右侧，直接隐藏流程条为拆解结果腾出高度。PDF 高级参数（转录方式、配图定位、DPI、拆题 API 与自动核对）默认折叠在“高级设置”内；拆解出题目或恢复已有拆解题稿后自动收起左侧设置面板，并清零左侧残留边距与列间距使题卡与步骤条左右对齐。两种收起都只影响布局，文件、页码范围、解析策略和已提取题卡都保持不变，清空重置后恢复展开。导入中心任意区域均可拖入单个 `.tex`、`.md`、`.pdf`、`.docx` 或 `.doc` 试卷文件并复用现有格式校验与读取流程；选择任意受支持格式的试卷或粘贴试卷正文后都会显示独立的“答案文档”入口，可附加 PDF、Word、TeX 或 Markdown 答案并与试卷跨格式组合。答案区支持点击选择和直接拖入，已选文件显示文件名、格式与大小，可点击更换或移除；拆解完成后导入日志会汇总答案匹配题数与仍需人工补答的数量；拖入答案区不会触发整卷更换，拖拽悬停时只高亮答案区，键盘可用 Enter / 空格打开选择。同格式文本答案按“参考答案与解析”合并；跨格式或 PDF / Word 答案由后端提取后按题号或受控模型对齐，只补充空白答案并保留试卷已有答案。切换主文件或清空时会移除配对；配套图片仍拖入图片上传区域。

源码检出环境会自动监听 `app.css` 的资源版本。样式变化时只替换样式表，不刷新页面，因此当前导入解析和题卡校对状态不会被清空；正式打包环境不启用。JavaScript 或 HTML 修改仍需刷新页面。

侧栏宽度随窗口在 184px 到 236px 之间调整，可收起为 76px 的图标栏。窄屏改用底部导航，同一个课程切换器移至页头。`static/js/studio-icons.js` 提供导航和主要操作的线性图标。课程切换器使用完整课程名，`AP Physics C: E&M` 使用官方常见短名，悬停仍显示完整名称。只有只读课程显示“只读”。

界面共用 `static/css/app.css` 中的 `--ui-*` 变量。`static/index.html` 的 `data-default-theme` 指定默认配色“松墨”，样式和题库选题篮布局见 `static/css/ink.css`。浏览器已保存的配色优先，明暗模式初次跟随系统。组卷 `.a4-paper-sheet` 在两种模式下均为白纸深色字。`static/js/command-palette.js` 在 `workspace.js` 之后加载，提供 `Ctrl+K` 全局命令面板，支持页面导航、快捷操作和分页题目跳转（`page=1&page_size=6`）。

题库管理工具栏提供“卡片 / 紧凑 / 表格”列表视图切换与“批量”模式：可跨页勾选题目、全选或取消本页、清空选择，并通过确认后一次提交批量删除。批量删除按当前课程校验全部 ID，任何一道不存在或不属于当前课程时整批拒绝，不产生部分删除。

题库、草稿、导入题卡和组卷题卡显示主分类、附加章节与真题类型。题库和组卷筛选支持 `真题`、`非真题`、`未判定`，并共用一个可输入的“专题”控件和建议列表；可键入规范名、教师常用别名、少字写法或单字错写，按 Enter 立即检索。编辑器用中英文逗号、分号、顿号或换行录入多个专题；物理课程还会从已保存知识点和教学标注生成自动专题标签。题库、组卷列表和 AI 选题共用同一课程内专题解析。附加章节使用带搜索、分组和可删除标签的多选器，并可选“命中任一”或“同时包含全部”；编辑器、导入题卡和 AI 分类结果都可调整附加章节。“全部智能分类”会为尚未附加章节的未入库题同时补全主分类、附加章节和知识点。导入题卡保存时与非选择题一致提交 `exam_type` 和 `sub_knowledge`。

组卷工作台的“AI 选题”面板是多轮对话式组卷助手。每轮发送消息、当前卷面、筛选条件、参考设置和默认题量快照；国内物理默认使用 `physics_exam`（100 分标准卷，可选省份组结构），数学 `exam_19` 为 19 题 150 分结构，AP `ap_exam` 为 46 题 50%/50% 结构；面板顶部直接展示当前模板题型与满分结构并提供一键切换，固定结构模板隐藏手动默认题量输入，教师明确给出的题量仍覆盖默认蓝图。成功计划通过一次 `paper_plan` 应用，保留未改动题目的分值、显式 0 分与逐题留白，并自动收起助手面板显示卷面。未应用或失败时恢复本轮输入，保留对话及参考设置。AI 难度梯度沿用题库现有标签与题文判断，不自动补造每种难度的固定比例。对话按课程和教材版本保存在浏览器 `LocalStorage`，最多 80 条，服务端最多接收最近 30 条有效对话；重置对话、切换课程、清空卷面和载入历史试卷会取消在途请求并清除旧分析元数据。`AbortController`、请求代次与卷面签名共同隔离迟到响应，模型文字只通过 `textContent` 写入消息节点。

导入题卡、题目编辑器和试卷 A4 预览的插图支持右下角拖拽等比缩放。桌面悬停或键盘聚焦显示细选框与白底角点，触屏显示角点；方向键微调，双击角点恢复默认。`image-resize.js` 复用 `image_layouts` 保存宽度，渲染时限制在容器内，缩窗不改保存值。点击图片仍走原有排版或 PDF 截图入口；打印不显示手柄。浏览器专项为 `tests/test_image_resize_browser.py`。

浏览器专项使用可选 Playwright 与 Chromium，运行 `MATHBANK_TEST_BROWSER=1 python -m pytest --noconftest tests/test_formula_review_browser.py`，可通过 `MATHBANK_BROWSER_EXECUTABLE` 指定浏览器。测试在独立源码副本运行本地裁剪和 OCR 接口，以固定模型回复验收操作流程，并检查桌面、窄屏和深色模式截图。

## 桌面适配与认证

- `static/js/desktop.js` 是唯一检查 `window.chrome.webview` 并与宿主通信的脚本，向页面暴露冻结的 `window.QSmithDesktop`（`isDesktop`、`postMessage`、`registerStateProvider`、`registerFlushHandler`、`getCloseState`、`flushBeforeClose`、`prepareUpdate`、`sendCloseApp`、`notifyUpdateStarted` 等），并定义宿主调用的 `window.__qsmithCloseState` / `window.__qsmithFlushBeforeClose`。业务脚本不得直接访问 WebView API 或自行拼装宿主消息；浏览器模式下适配层保持安全空操作/默认值，现有网页行为不变。宿主消息为扁平信封 `{v:1, type:...}`，协议版本见 `desktop/build-config.json` 与 `desktop/README.md`。
- 关闭/更新状态提供者由各业务脚本按需注册（`api-runtime`、`editor`、`paper`、`import-workspace`、`ocr`、`document-import-session`）：提供 `state()`（返回 `dirty`、`reasons`、`activeTasks`、`canFlush` 等）和/或 `flush()`。`getCloseState()` 汇总未保存状态与活动任务；`flushBeforeClose()` 在宿主关闭或更新前尝试保存可保存内容，返回 `{ok, remaining?, errors?}`。页面内“关闭题库”在桌面模式下发送 `close-app`，由宿主统一执行关闭确认与停服；更新前调用 `prepareUpdate()` 处理保存与确认，成功后发送 `update-started`。关闭协议、超时和确认对话框以 `desktop/README.md` 与 `docs/user/quickstart.md` 为准。
- `static/js/api.js` 的统一认证入口为 `window.QSmithAuth` 与 `window.getLocalToken()`：按 `window.__localToken` → Cookie → localStorage 的顺序读取 `local_token`。全局 `fetch` 对同源 `/api/` 的 `POST`/`PUT`/`PATCH`/`DELETE` 强制覆盖 `X-Local-Token` 为当前统一令牌值；遇到 403 时重新读取令牌，只有令牌变化才重试一次，仍为 403 则派发 `qsmith-auth-forbidden` 并节流提示。业务脚本需要显式写请求头时统一使用 `window.QSmithAuth?.getToken?.()`，不要各自直接读取 localStorage、复用旧令牌或把 Token 写入 URL、日志和关闭状态。

## 依赖

运行时只依赖浏览器原生能力和仓库内已下载的离线库；用户使用正式静态文件时不依赖 Node.js 运行时或包管理器。开发者修改 Tailwind 样式后通过 `python -m scripts.build_tailwind` 生成 `static/css/tailwind.css`。

## 验证

前端语法与治理边界由仓库治理检查覆盖；具体命令见 `docs/architecture/governance.md`，不在本文件复制。

桌面适配与认证的专项为 `tests/test_desktop_frontend.py`（含 `node --check static/js/desktop.js` 与静态契约检查）；涉及服务启动/关闭的浏览器验收仍使用隔离源码副本，不读取真实数据。

`tests/test_qsmith_startup_browser.py` 使用隔离空库、真实启动器和 Playwright 浏览器，验证四门课程切换、手工录题、组卷保存、网页关闭与重启回读。以 `QSMITH_TEST_BROWSER=1` 启用，使用 `--noconftest` 运行；`QSMITH_BROWSER_EXECUTABLE` 可指定浏览器，`QSMITH_ACCEPTANCE_PYTHON` 可指定已安装应用依赖的 Python。测试不读取正式题库或调用业务 AI。

课程脚本 `course.js` 和其他业务脚本一样，由首页响应追加文件修改时间作为缓存版本。关闭请求同时发送新旧实例请求头，使升级后加载的新前端仍能正常关闭尚未重启的旧后端；后端继续核验实例身份。

## 契约

<!-- S5 id=20 source=AGENTS.md L28 owner=static:core action=迁 type=契约 -->
### L28 · 契约

- **前端页面**：纯 HTML + 原生 JavaScript。

<!-- S5 id=22 source=AGENTS.md L30 owner=static:core action=迁 type=契约 -->
### L30 · 契约

- **前端样式与字体**：Tailwind CSS 在源码维护阶段通过 `python -m scripts.build_tailwind` 预编译到 `static/css/tailwind.css`，再与 FontAwesome 图标库及 Inter/Outfit 字体包一起从本地资源加载，支持 100% 离线使用与跨平台系统降级。

<!-- S5 id=28 source=AGENTS.md L36 owner=static:core action=迁 type=契约 -->
### L36 · 契约

- **全局 Tooltip 提示系统**：基于纯原生事件代理接管 `title` / `data-tooltip` 浮现（详见第 6 节交互规范）。

<!-- S5 id=45 source=AGENTS.md L87 owner=static:core action=迁 type=契约 -->
### L87 · 契约

  - **交互弹窗切换**：在 A4 试卷预览框中点击或右击题末可分离插图可弹出气泡菜单切换排版位置与尺寸，并通过 `POST /api/questions/{qid}/figure_layout` 同时校验、持久化 `figure_align` / `figure_size`；新旧两个布局端点成功后都必须将 `figure_align_custom` 设为 `true`。旧 `POST /api/questions/{qid}/figure_align` 仅作兼容入口且不得改写已存尺寸。小练模式只能在 `figure_align_custom` 与历史临时字段 `custom_figure_align` 均不为真时，才将旧题的 `right` 解释为默认 `bottom_right`。题干右侧是固定安全窄栏；在该位置选择 `medium` / `large` 时必须自动切换到下方居右，选择题干右侧时已有中/大尺寸必须收敛为 `small`，避免尺寸按钮看似无效。正文或表格内锚定图片不得使用整题插图控件，编辑器改用该图独立的当前位置对齐与尺寸菜单；表格图片保持在原单元格内，并受单元格宽度和 4cm 高度限制。

<!-- S5 id=61 source=AGENTS.md L103 owner=static:core action=迁 type=契约 -->
### L103 · 契约

  - **HTML 解析器小于号转义**：前端预处理 KaTeX 公式时将数学环境内的 `<` 与 `>` 安全替换为 `\lt ` 与 `\gt `（禁用后行断言），防止浏览器 `innerHTML` 解析时切割 DOM 树。

<!-- S5 id=407 source=AGENTS.md L474 owner=static:core action=迁 type=契约 -->
### L474 · 契约

- **题目详情复制按钮**：「复制题干」和「复制解析」在各自正文下方独占一行并靠右，不覆盖预览正文；收起解析时同步隐藏其复制按钮。复制内容仍为对应字段的原文。

<!-- S5 id=410 source=AGENTS.md L477 owner=static:core action=迁 type=契约 -->
### L477 · 契约

- **导入题卡操作区**：文件徽标与按钮采用独立网格行，文件名限宽省略、悬停可看全名，徽标区域最高 64px 并可滚动；初次渲染与手动截图追加配图共用该约束。手动截图/AI 生成解析/导入按钮文字不拆行、同排等高；常用桌面及 375px 布局保持同排，极窄屏按整个按钮换排，不压缩成多行文字或溢出题卡。

<!-- S5 id=411 source=AGENTS.md L478 owner=static:core action=迁 type=契约 -->
### L478 · 契约

- **视觉与色彩**：极简教研卡片风格，支持 6 套主题（默认曜石黑 `.theme-obsidian`）。图标采用平面极简设计（Flat Minimalist）。

<!-- S5 id=412 source=AGENTS.md L479 owner=static:core action=迁 type=契约 -->
### L479 · 契约

- **暗色模式规范**：高通透玻璃底 + 10% 品牌色透光微光与高对比文字；下拉菜单统一使用 `.glass-dropdown`；深色编辑器采用高对比选中样式（`selection:bg-indigo-600`）。

<!-- S5 id=413 source=AGENTS.md L480 owner=static:core action=迁 type=契约 -->
### L480 · 契约

- **全局悬浮提示 (Global Fast Tooltip)**：`api.js` 事件代理接管带 `title` 或 `data-tooltip` 的元素，移入停顿 500ms 显示提示气泡，移出立即隐藏，自动进行边缘碰撞检测。组卷来源使用同一气泡，可移入并滚动阅读。

<!-- S5 id=414 source=AGENTS.md L481 owner=static:core action=迁 type=契约 -->
### L481 · 契约

- **交互与留白**：按钮与 Tab 具备平滑过渡动画（`duration-300`），参考 Notion 注重留白与呼吸感。

<!-- S5 id=415 source=AGENTS.md L482 owner=static:core action=迁 type=契约 -->
### L482 · 契约

- **题型确认状态反馈**：单选/多选人工确认按钮以 `aria-checked` 为唯一选中状态；选中后必须同时显示高对比实色背景、白色文字和勾选图标，选中态在 hover/active 下不得被通用按钮样式覆盖或弱化，不能仅依赖颜色传达状态。

<!-- S5 id=417 source=AGENTS.md L484 owner=static:core action=迁 type=契约 -->
### L484 · 契约

- **可访问性与移动端**：375px 宽度下编辑器、侧栏和弹窗必须可操作；主要触控目标至少 44px。统一弹窗应支持焦点陷阱、`Esc` 关闭、背景不可聚焦和关闭后焦点恢复；打开时默认将程序化焦点放在 `aria-labelledby` 标题或弹窗语境容器上，不得自动选中关闭按钮或第一个操作控件，只有显式 `autofocus` / `initialFocus` 才聚焦具体控件。加载按钮同步 `disabled` / `aria-busy`，并尊重 `prefers-reduced-motion`。

<!-- S5 id=424 source=AGENTS.md L492 owner=static:core action=迁 type=契约 -->
### L492 · 契约

- **工作区信息层级**：首页头部只保留引导文案，不重复设置导入按钮；导入入口位于侧栏与快速开始。首页仅展示“最近保存的试卷”，不得用固定100%进度表示正在执行的任务；题库列表压缩辅助信息但保留完整题干详情，移动端筛选按需展开、列表与详情可往返。新建题目及编辑已有题目或草稿时，默认进入题干内容面板并选中 OCR 图像识别；每次重新打开编辑器都恢复该入口，仍可手动切换至手动输入、分类信息或解析面板。切换入口不得清空题干、解析、OCR 结果或未保存编辑；必填提示和保存状态须绑定现有 `EditorState`/保存状态，不得平行维护脏状态。公式速查与解析辅助工具使用原生可展开控件；解析的“AI、识图与图片辅助工具”默认展开，允许手动收起。试卷信息由顶部工具栏按钮控制显隐，组卷保存/导出操作直接显示。折叠不得清空其值或改变原有保存、识图和导出契约。

<!-- S5 id=427 source=AGENTS.md L495 owner=static:core action=迁 type=契约 -->
### L495 · 契约

- **题库与组卷**。桌面题库默认在列表右侧显示选题篮，窄屏从底部展开。点击题卡打开详情，桌面可拖动分隔条。选题篮与组卷台共用 `PaperStore.cart` 和分值、难度统计，批量管理的勾选状态独立。刷新回到工作台，保留本地草稿、已选题目和试卷信息。浏览器回归见 `tests/test_bank_basket_browser.py`。
- **筛选与预览**。题库与组卷复用紧凑工具栏。题库和草稿箱按学段、章节、小节逐级筛选，通过 `GET /api/questions` 的 `knowledge` 参数精确匹配小节。修改上级条件时清除下级、重置分页，只采用最后一次请求的结果。单页列表隐藏分页栏。组卷筛选、试卷信息、AI 选题面板同时只展开一块。题库、草稿箱和组卷的筛选从工具栏左侧打开浮层，默认收起。下拉框将长选项限制在控件内，仅在高度不足时纵向滚动。关闭按钮、点外部和 Escape 收起浮层，知识点弹层操作保留筛选。窄屏切到卷面预览时收起选题工具，保留条件、试卷信息入口与卷面。用浏览器检查浮层开关前后列表和预览尺寸一致。

<!-- S5 id=432 source=AGENTS.md L500 owner=static:core action=迁 type=契约 -->
### L500 · 契约

- **首页月份统计**：“本月新增”和最近动态中的新增数量必须与 `/api/stats` 的 `daily_adds` 一致，按北京时间（UTC+8）确定月份，不能随浏览器时区变化；须覆盖月初 00:00、08:00 前后及跨年边界。

<!-- S5 id=433 source=AGENTS.md L501 owner=static:core action=迁 type=契约 -->
### L501 · 契约

- **统计数量卡**：统计大屏的总题量、常规题、易错题、挑战题和强基题五张数量卡必须分别回填 `/api/stats` 的对应计数字段，重新打开时按最新响应刷新。

## 验证与执行约束

<!-- S5 id=21 source=AGENTS.md L29 owner=static:core action=检 type=脚本化 -->
### L29 · 脚本化

- **前端脚本拆分**：继续通过 `static/index.html` 按顺序加载本地经典脚本，无编译或捆绑。`api.js` 加载公共就绪状态、偏好和目录，`course.js` 随后加载并作为当前课程、课程目录与 `course_id`/`curriculum_id` 请求参数的唯一来源，`editor.js` 初始化题库与草稿箱的搜索、筛选、排序及编辑预览，`ocr.js` 初始化图片和 OCR 交互，`import.js` 及 `document-import-session.js` 管理导入和会话，`paper.js` 管理组卷及试卷记录。`workspace.js` 在这些脚本与 `dashboard.js` 之后加载，统一处理导航、进入导入前的工作区和首页启动，以 `body.dataset.workspace` 记录当前工作区，`PaperStore.activeWorkspace` 只读该值。各工作区提供自己的渲染和关闭入口，统一由导航调用。

<!-- S5 id=56 source=AGENTS.md L98 owner=static:core action=检 type=脚本化 -->
### L98 · 脚本化

  - **选择题 choices 网格对齐与完整显示**：前端使用 `choices-grid` 容器与首行基线对齐，确保题干右侧括号 `（   ）` 靠右，选项独占下方 A4 栅格，且标号与首行文本基线精准对齐。按未换行的实际宽度以 4／2／1 列降级；单列长文本自然换行，显式换行继续生效。KaTeX 公式保持完整的行内盒与上下左右留白，仅宽于单列的不可分公式独立横向滚动，不缩小字号。题库和草稿中的选择题预览完整展示题干、全部选项与图片，禁止套用题干摘要的行数截断；列表及详情共用自适应排版。专项浏览器用例为 `tests/test_preview_browser.py::test_formula_choices_keep_each_option_on_one_line` 与 `tests/test_choice_visibility_browser.py`，覆盖分式、嵌套公式、根式/上下标、多行长文本、超宽公式、图片与窄屏。

<!-- S5 id=336 source=AGENTS.md L395 owner=static:core action=检 type=脚本化 -->
### L395 · 脚本化

- **留白连续微调**：单题留白微调控制条必须绝对锚定在可伸缩留白区域顶部且不参与文档流；增减留白优先只改变区域底边，不得让纯 UI 控件改变网页预览分页预算。重绘前后按题目 ID 恢复控制条的视口锚点与原按钮焦点，以覆盖嵌图在 0 cm 切换位置或临界换页；数值槽和四个增减按钮宽度保持稳定，支持鼠标原位连续点击。

<!-- S5 id=418 source=AGENTS.md L485 owner=static:core action=检 type=脚本化 -->
### L485 · 脚本化

- **统计弹窗焦点**：通过关闭按钮或 Esc 关闭时，`QSmithModal` 将焦点还给当前可见的入口。窄屏回到「更多工具」的 `summary`，桌面回到侧栏「数据统计」。专项为 `tests/test_preview_browser.py::test_stats_modal_returns_focus_to_visible_entry`。

<!-- S5 id=419 source=AGENTS.md L486 owner=static:core action=检 type=脚本化 -->
### L486 · 脚本化

- **题库编辑弹窗层级**：编辑器使用 `z-index: 49`，高于主导航的 45、低于共享确认框的 50；未保存修改与分类缺失提示必须显示在编辑器上方，并保留现有背景隔离、取消和 `Esc` 恢复流程。通过 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_preview_browser.py -k editor_confirmations` 在桌面与 375px 视口验证实际遮挡、返回编辑、取消保存和放弃修改。

<!-- S5 id=420 source=AGENTS.md L487 owner=static:core action=检 type=脚本化 -->
### L487 · 脚本化

- **题库与草稿箱页码**：跳转输入框按总页数的位数预留宽度（至少三位），包含内边距和边框，数字完整显示且宽度不随当前页变化；保留回车跳转和上一页、下一页操作。

<!-- S5 id=421 source=AGENTS.md L488 owner=static:core action=检 type=脚本化 -->
### L488 · 脚本化

- **组卷试题列表页码**：全库试题和已选试题各自保留页码。多页时可在列表底部输入有效整数页码，按回车或点击「跳转」；输入框同样按总页数预留数字宽度。跳转复用原分页逻辑，只将试题列表滚回顶部，保留筛选和卷面预览位置。

<!-- S5 id=422 source=AGENTS.md L489 owner=static:core action=检 type=脚本化 -->
### L489 · 脚本化

- **题库编辑弹窗高度兼容**：桌面、窄屏及分类面板的高度/最大高度先提供 `vh` 后备，再用 `dvh` 增强，兼容不支持动态视口单位的 Chromium 99 等旧内核。弹窗始终限制在可用视口内，顶部保存与关闭操作保留，超长内容只在主体内滚动，不整体缩小文字。专项 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_editor_viewport_browser.py` 在隔离源码副本验证现代样式与忽略 `dvh` 声明后的原始样式、桌面/375px、缩窗、三板块及输入保留；模拟兼容验证不替代用户华为浏览器实机验收。

<!-- S5 id=428 source=AGENTS.md L496 owner=static:core action=检 type=脚本化 -->
### L496 · 脚本化

- **关键词条件排版**：题库、草稿箱和组卷的筛选浮层共用关键词条件布局，默认两行，字段和匹配方式在首行，关键词输入和移除按钮在次行。通过容器查询在控件区域达到 360px 且视口宽于 640px 时启用单行，拖动桌面分栏变窄后恢复两行。旧浏览器保留可用的两行布局。专项为 `tests/test_sidebar_search_browser.py`。

<!-- S5 id=430 source=AGENTS.md L498 owner=static:core action=检 type=脚本化 -->
### L498 · 脚本化

- **已保存试卷分值恢复**：载入选题篮时保留明确的 0 分，仅缺失或 `null` 分值回退为默认 5 分；刷新恢复继续保真，不修改原草稿。专项 `tests/test_saved_paper_zero_score.py` 使用真实前端函数与合成本地存储验证。

<!-- S5 id=431 source=AGENTS.md L499 owner=static:core action=检 type=脚本化 -->
### L499 · 脚本化

- **试卷记录筛选**：标题/备注搜索、类型筛选和保存时间/标题排序在已读取的归档列表上执行；筛选不修改记录，重新加载须拒绝过期响应。首页与侧栏统一经过 `openSavedPapersModal()` 进入并加载记录。

<!-- S5 id=443 source=AGENTS.md L512 owner=static:core action=检 type=脚本化 -->
### L512 · 脚本化

- **公式与分页实物回归**：公式原生验证使用 `MATHBANK_TEST_MATH_NATIVE=1 python3 -m pytest --noconftest tests/test_math_markdown.py tests/test_math_preview_regressions.py`。实际浏览器回归使用可选的 `agent-browser` CLI 与 Chromium，执行 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_preview_browser.py`，在不复制数据库、上传文件或凭据的临时源码副本中启动服务；覆盖规范/裸公式表格、缩窗、超长页多轮重排、标题连续输入、同页/跨页拖拽及取消、三种模板和过期回调。该工具仅用于验证，不引入前端构建或运行时依赖；浏览器中须核对公式内容和题目底部边界，不能只统计 KaTeX 节点或题目 ID。

## 模块维护约束

> [!WARNING]
> **JavaScript 语法防错与浏览器兼容性警示**：前端脚本按首页中的顺序级联加载。任何人在修改 JS 代码时，必须遵循以下规则：
> 1. **确保无任何语法错误**：语法错误会导致浏览器停止解析后续脚本，挂起 `DOMContentLoaded` 事件，使界面死锁。修改后建议运行 `node -c static/js/*.js` 校验。
> 2. **禁用正则后行断言**：前端代码中**严禁使用正则后行断言 `(?<!...)` 和 `(?<=...)`**，此类语法在旧版浏览器（如 Safari < 16.4）或移动端 WebView 中会触发致命的 `SyntaxError` 中断加载。必须改用捕获组或字符串拆分逻辑。
> 3. **版本号缓存击穿 (Cache Busting)**：后端在首页路由 `read_index` 中根据前端 JS/CSS/Favicon 修改时间戳自动追加版本号后缀（如 `?v=时间戳`）。开发者无需手动修改 HTML 中的版本号。
> 4. **Tailwind 自定义色彩与透明度定义**：CSS 变量含逗号分隔符时（如 `124, 58, 237`），**严禁使用 `rgb(var(--brand-xxx-rgb) / <alpha-value>)`**。必须使用 `rgba(var(--brand-xxx-rgb), <alpha-value>)` 格式以保证所有浏览器的解析兼容。

- **API设置布局**：API设置保持原来的服务商密钥与各任务模型双列同屏布局，保留原有模型选择、推理强度及保存行为，不使用新增的服务商向导、折叠高级区或连接测试接口。
