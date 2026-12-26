# qsmith.papers

本包负责选题、课标对齐和试卷结构校验。

本包只处理“选什么题、卷面结构是否合法、课标依据是否可追溯”。它不生成 LaTeX/PDF/Word，不编译文档，不提供 HTTP 路由，也不在导入时启动服务或初始化数据库。

## 职责

- **本地选题**：`paper_selection` 从数据库读取候选，解析题型、专题和真题范围，生成有界候选集与真题参考上下文；只读，不写题目或试卷。
- **蓝图组卷**：`paper_blueprint` 保存跨课程的试卷配方，`paper_assembly` 将紧凑题卡转换为候选并调用离线求解器；`AgentReader` 在一个只读快照内分页宽召回并返回组卷诊断。
- **自定义细目表**：工作台按当前课程提供题型 × 复杂度档位编辑器，配方保存在本机浏览器并经过服务端边界校验后参与同一离线组卷流程。
- **AI 选题输入/输出**：`paper_selection_ai` 生成有界模型输入、缩略长题结构、准备图片复核，并在本地校验模型返回的题号、题型配额与候选修订；模型 HTTP 调用由调用方负责，本模块不联网、不写库。
- **对话式组卷规划**：`paper_selection` 将当前课程目录解析为可引用的册、章、知识点范围，并为常见整卷、加题、删题、替换和澄清语句提供本地回退规划；`paper_selection_ai` 解析有界的动作与范围计划。真正的题库检索、模型调用、原子应用和 HTTP 响应由 `qsmith/app/routes/papers.py` 的 `/api/paper/agent` 负责。
- **模板默认蓝图**：AI 整卷重组默认使用当前模板的固定题量、题型配额与满分赋分；教师在消息中明确题量时覆盖模板默认蓝图。国内高中物理 `physics_exam`（以及指定省份组的 `exam`）按对应省份组或通用 100 分标准物理卷（如 7 单选 + 3 多选 + 2 实验 + 3 计算 = 15 题 / 100 分）组卷，优先在填空位选实验题；数学 `exam_19` 按新高考 19 题 / 150 分（8 单选 + 3 多选 + 3 填空 + 5 解答）组卷；AP 2027 结构从课程目录读取。候选单题型不足但总量足够时，在同大类内顺延补足并给出明确提示、同时保持满分；无固定结构的常规/小练模板才使用设置中的默认题量。
- **课标上下文**：`paper_standards` 读取捆绑资源 `qsmith/resources/paper_curriculum_standards.json`，生成有长度上限、来源可追溯的课标上下文；`paper_standard_alignment` 只把模型建议绑定到真实选中的题干和来源摘录，拒绝无依据的主张。
- **卷结构校验**：`paper_exam_profile.validate_paper_structure` 按课程与模板返回可持久化的结构 profile。数学保留历史模板；国内物理禁止 19 题数学模板，并支持 `physics_custom` 手动知识点分组；AP Physics C 的 2027 仿真卷必须是 42 道选择题 + 4 道自由作答题，且两部分各占 50%；面向专题课的 `ap_practice` 不限制题数和题型，但仍只用于 AP 课程。
- **版面共享常量**：`paper_layout` 只提供解答留白的规范化与上下限，供组卷预览和可编辑导出共同使用，不承担排版生成。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `paper_selection` | `collect_candidates`, `select_local_candidates`, `list_reference_exams`, `build_reference_context`, `paper_agent_scopes`, `local_paper_agent_plan`, `template_paper_blueprint`, `template_type_counts`, `resolve_blueprint_type_counts`, `assign_blueprint_scores` | 本地候选、真题参考、模板蓝图、满分赋分与对话式组卷的只读规划 |
| `paper_blueprint` | `list_blueprints`, `get_blueprint`, `blueprint_slots` | 数学、国内物理和 AP Physics C 试卷配方 |
| `paper_assembly` | `card_to_candidate`, `assemble_cards` | 紧凑题卡适配与离线组卷 |
| `paper_selection_ai` | `candidate_prompt_items`, `prepare_full_review`, `parse_selection_response`, `parse_paper_agent_plan_response`, `checked_selection` | 有界 AI 选题输入、对话计划解析与本地结果校验 |
| `paper_standards` | `build_paper_standard_context` | 读取并裁剪捆绑课标资源 |
| `paper_standard_alignment` | `validate_standard_alignment`, `standard_analysis_text` | 将课标建议绑定到真实题文/来源 |
| `paper_exam_profile` | `validate_paper_structure`, `normalize_custom_sections`, `PaperStructureError` | 数学/国内物理/AP 卷结构校验与自定义分组归一化 |
| `paper_layout` | `normalize_solution_space_cm`, `item_solution_space_cm` | 解答留白常量与题项取值 |

## 依赖

- 允许依赖 `qsmith.curriculum`、`qsmith.storage.database` 的只读查询、`qsmith.questions` 的来源/知识点辅助、`qsmith.ai` 的供应商能力判断，以及 `qsmith.ingestion.pdf.pdf_vision_request` 的单条 completion 提取辅助。`paper_assembly` 只依赖蓝图、题卡和求解器，不访问数据库或 HTTP。
- `paper_selection_ai` 依赖 `qsmith.storage` 的安全图片规范化与 `qsmith.paths.UPLOADS_DIR`，但只读校验，不写上传目录。
- 本包不导入 `qsmith.rendering`。反方向允许 `rendering.paper_helper` 使用 `papers.paper_layout` 的共享留白常量，因此 papers 与 rendering 之间是单向依赖，不存在 `papers ↔ rendering` 环。
- 导入本包不启动 FastAPI、不初始化数据库、不读取正式数据库、不调用付费模型，也不写题目/试卷。`POST /api/agent/assemble-candidates` 通过 `AgentReader` 执行同一只读快照内的候选召回与离线求解。
- 课标选摘资源位于 `qsmith/resources/paper_curriculum_standards.json`。

## 验证

在隔离源码副本运行现有组卷/课标/导出关联测试，重点覆盖卷结构校验与选题边界：

```powershell
python -B -m pytest -p no:cacheprovider -q tests/test_paper_agent.py tests/test_paper_agent_frontend.py tests/test_paper_exam_profile.py tests/test_paper.py tests/test_paper_selection.py tests/test_paper_selection_api.py tests/test_paper_selection_full_reading.py tests/test_paper_standards.py tests/test_paper_standards_api.py tests/test_paper_solution_space.py
python -B -m pytest -p no:cacheprovider -q tests/test_paper_blueprint_solver.py tests/test_paper_blueprint_arbitration.py tests/test_agent_read_api.py
$env:QSMITH_TEST_BROWSER='1'
python -B -m pytest --noconftest -p no:cacheprovider -q tests/test_paper_source_browser.py
```

浏览器专项需要本机可用的可选 `agent-browser` 命令；缺少时 pytest 会在 fixture 初始化阶段报错。

## 历史备注

<!-- S5 id=6 source=AGENTS.md L8 owner=papers action=证 type=历史证据 -->
### L8 · 历史证据

- schema 17 已为 `questions.subject` / `questions.course_id`、`question_curriculums.course_id` 与 `knowledge_point_curriculums.course_id` 持久化课程归属，旧库迁移备份优先并把全部历史行回填为 `math` / `cn_hs_math`；题目创建、更新、列表、详情、统计、分类、查重、组卷与导入均按 `course_id` 校验和过滤，缺省仍是数学；未知课程返回 400，未开放 `planned` 课程返回 409。JSON 交换、完整备份与分享包保留课程归属；分享包只允许 `available` 课程，拒绝 planned 课程或跨课程不一致的教材映射和知识点路径。课程视图切换不得借用全库数学教材重分类，图片、引用与知识点仍按题目所属课程读取。物理卷结构由 `qsmith.papers.paper_exam_profile` 校验：国内物理禁止 19 题数学模板，AP 2027 仿真卷必须为 42 道选择题 + 4 道自由作答题且两部分各占 50%，AP 专题练习不套用该整卷结构；保存与 tex/bundle/pdf/word 导出共用同一校验。专项 `tests/test_courses.py`、`tests/test_course_persistence.py`、`tests/test_library_transfer.py`、`tests/test_paper_exam_profile.py`、`tests/test_physics_engineering_sample.py`；实际主应用接线在隔离源码副本运行 `tests/test_api.py`。

<!-- S5 id=324 source=AGENTS.md L383 owner=papers action=证 type=历史证据 -->
### L383 · 历史证据

- **AI组卷课标依据（2026-10-25）**：`qsmith.papers.paper_standards`从捆绑的`qsmith/resources/paper_curriculum_standards.json`读取必要原文选摘，路径遵守`qsmith.paths`，运行时不依赖桌面资料目录。来源为用户提供的《普通高中数学课程标准日常修订版（2017年版2025年修订）》PDF转录语料，保留来源快照、文档、条目和书内/PDF页码，不称已核验的最新官方正式版本。每次请求按教师明确要求、教材筛选和适用主知识点生成一次有界`standard_context`，通用命题要求与当前主题的内容/学业要求共同参与；同一冻结上下文贯穿初筛和必要的整题精读，不新增表单、模型请求或第三阶段。高考参考必修与选择性必修，学考参考必修；普通专题以指定范围和已学进度为准，未学内容、否定条件与明确拓展目标保留，不由题干中的指令改变教师要求或扩大硬筛选。难度标签、核心素养水平和学业质量水平分别处理，不自动给原题写素养等级、不声称学生已达标或难度/用时已经实测。`qsmith.papers.paper_standard_alignment`校验可选的`standards_alignment`：只采用本次已由AI完整阅读且最终选定的题、当前上下文真实引用ID及逐字题文证据，引用页码由程序生成；模型自造引用、跨题证据、失效题及本地补选不能冒充课标契合度已评估。结果返回`standard_context`与已校验`standards_alignment`，选题管理说明展示依据与未核对项，不进入A4正文、不改题文或已有标注。资源缺失、无合适条目或依据校验失败时明确提示，保留原有筛选/选题降级边界。专项为`tests/test_paper_standards.py`、`tests/test_paper_standards_api.py`和既有组卷浏览器用例；仅使用合成题库和模拟模型检查主题/课型/否定、出处、预算、跨平台读取、两阶段同源及调用次数，不写正式题库或调用付费AI。

## 验证与执行约束

<!-- S5 id=322 source=AGENTS.md L381 owner=papers action=检 type=脚本化 -->
### L381 · 脚本化

- **AI选题入围精读（2026-10-25）**：120候选池与原有筛选/配额/排除不变。初筛提供有界题干及从全文提取的小问纲要；少量入围长题/图题最多追加一次同provider/model精读，原文不截断，按24k单题/180k批次文字与有界真实图片预算处理；图像能力仍由中央已验证身份判断，不下载外链。缺必要图片、文字超预算或第二次失败不冒充完整阅读、不自动重发，明确转为本地规则结果，不继承未精读的初筛AI结论。采用前复核题文/分类修订与已提供图像SHA，变化时排除旧判断；selection_reading记录真实阶段、调用和逐题文字/图像状态，说明不写入试卷正文。普通短无图题维持一次模型请求，无凭据零次；不改变题目、使用次数或已有标注。专项AI组卷/供应商/过期回包与桌面375px浏览器验收。

<!-- S5 id=325 source=AGENTS.md L384 owner=papers action=检 type=脚本化 -->
### L384 · 脚本化

- **留白输入与跨页**：普通卷单题及全卷留白支持直接输入和原增减按钮，统一接受有限的0–30cm值并保留一位小数；`qsmith.papers.paper_layout` 负责导出副本的同一边界，显式0优先于旧题默认。非法/非有限数值不得进入CSS或TeX。超过当前页剩余空间的纯留白由网页拆为续页区域、PDF的可分页小空盒及Word的可分页精确行高段落承接，不能用巨大不可分页空盒挤坏题目；下方插图保持完整并计入首段留白。保存/重载/导出保留该值，切换 `exam_19` 仍按既有规则恢复紧凑默认。输入及增减后的焦点、原控件视口锚点与其他栏滚动不跳动。专项为 `tests/test_paper_solution_space.py`、`MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_paper_solution_space_browser.py`，原生编译通过 `MATHBANK_TEST_SPACING_NATIVE=1` 开启该文件中的PDF实物用例。

<!-- S5 id=326 source=AGENTS.md L385 owner=papers action=检 type=脚本化 -->
### L385 · 脚本化

- **A4预览分页预算**：按实际默认PDF的10.5pt正文校准网页14px与约21.84px基线节奏，厘米使用96dpi物理换算。0cm留白、已隐藏的绝密/注意事项恢复控件、空副标题、题卡装饰内边距和排序按钮不得占正文分页预算；控件仍须可操作，不以放大页面掩盖溢出。字体/图片加载后的重新分页保留真实内容和题序，续页留白每轮从完整原值重新分配，不累计重复。网页仍为模拟排版，须以同题同设置的真实XeLaTeX PDF逐页题号与边界核对，不能把Chromium的合成样例通过外推成Safari/Windows或任意数学内容像素一致。

<!-- S5 id=329 source=AGENTS.md L388 owner=papers action=检 type=脚本化 -->
### L388 · 脚本化

- **固定 A4 与适宽缩放**：内部卷面固定794×1123 CSS像素、四边96px，仍为滚动容器直接子节点；外层适宽通过 CSS zoom 缩放显示，保留14px/1.56行距。分页的视口矩形测量换回内部版面单位，拖拽继续统一比较 clientY 与视口矩形；不按可见缩小宽度重新折行。超长题仍明确提示并扩展页面，网页不承诺与TeX逐页相同。专项 `tests/test_paper_fixed_geometry_browser.py` 及原分页/拖拽/留白浏览器回归。

<!-- S5 id=332 source=AGENTS.md L391 owner=papers action=检 type=脚本化 -->
### L391 · 脚本化

- **有界题目缓存与分帧题流**：非购物车完整题缓存上限120题，保护当前页、当前编辑题、在途答案与图片布局写入；购物车不按该上限淘汰，答案缓存及展开状态随已淘汰题释放。翻页渲染按每帧6题处理并以列表代次取消旧回调；保留滚动的加减题仍同步完成最终排版，避免后到帧覆盖用户阅读位置。专项 `tests/test_paper_reviewed_performance.py`。

<!-- S5 id=333 source=AGENTS.md L392 owner=papers action=检 type=脚本化 -->
### L392 · 脚本化

- **题目流双页签分页**：全库试题必须使用 `GET /api/questions?page=&page_size=15&sort=desc` 的服务端分页，并以 `AbortController` 和递增请求序号保证最后一次筛选或翻页请求胜出；页签总数读取服务端 `total`，筛选变化回到全库第 1 页，加载中与失败重试状态必须明确，失败时不得把未知总数显示为 0。已选试题按完整购物车顺序在前端每页 15 题，各页签分别保留并校正当前页；购物车题目必须通过 `GET /api/paper/questions?ids=` 每批最多 50 题补载，并在每次进入组卷工作台以及保存、PDF、Word、LaTeX 导出前对完整购物车 ID 重新核验，使内存缓存不能掩盖同一会话内已删除题目。批量响应写入 `questionsMap` 前必须保护请求发出后产生的较新插图布局。服务端成功响应确认不存在的 ID 与网络或服务异常导致的“暂未核验”必须分开记录：两者都暂停完整卷面预览、保存与导出并允许重试，但“只移除失效题”只能删除已确认不存在的题目，不得删除暂未核验题目。跨页上移/下移必须操作完整购物车索引并让当前页跟随被移动题目。保存与各导出动作必须采用单次执行门，并在异步补载或运行组件准备后复核完整购物车快照，卷面已变化时停止旧请求。四个试卷导出端点必须在进入 LaTeX/PDF/Word 构建前统一拒绝空题目列表、无效或重复 ID 以及已删除或不存在的 ID，并返回 400，严禁静默跳过后生成残缺试卷。

<!-- S5 id=334 source=AGENTS.md L393 owner=papers action=检 type=脚本化 -->
### L393 · 脚本化

- **题目流滚动隔离**：加入或移出试卷等触发题目流重绘时，先保存左栏滚动位置，在 KaTeX、选项栅格与自动插图同步布局完成后立即恢复，避免源码阶段的临时高度缩短导致跳顶；不得用延迟回调覆盖后续用户滚动或主动翻页。翻页、切换全库／已选页签及筛选后回到列表顶部时，只设置 `paperQuestionStream.scrollTop = 0`；不得对列表顶部调用 `scrollIntoView()`，避免连带滚动外层页面、遮住顶部配置栏并在底部露出空白。右侧试卷预览的滚动位置必须保持不变。专项浏览器验证为 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_paper_cart_scroll_browser.py`，覆盖桌面／窄屏的连续加题、移出与主动翻页。

<!-- S5 id=426 source=AGENTS.md L494 owner=papers action=检 type=脚本化 -->
### L494 · 脚本化

- **题库与组卷关键词条件**：题库、草稿箱与组卷共用可增删的包含／排除条件，每条可匹配全部文本或指定题干、解析、教师评析、来源、标签，空行不生效。最多 8 条、每条关键词最多 64 字符；关键词按字面匹配，所有条件与快捷搜索及结构化筛选取交集，命中任一排除项即剔除。快捷框 `#题号` 保留原语义，条件行按普通文本处理。正式题库使用 `GET /api/questions` 的重复 `search_rule` 参数（各为包含 `field`、`operator`、`keyword` 的 JSON 对象），在同一读取快照内先筛选再计数分页；空字段视为未命中，正文图片地址沿用字面搜索投影。草稿在本地筛选。组卷通过同一 GET 参数筛选手动列表，`POST /api/paper/ai-select` 使用 `search_rules` 对象数组，在候选、模型选题、本地补选和结果回查中沿用相同规则；改动生效规则会拒绝晚到的 AI 结果。筛选不删改已选题。条件编辑沿用防抖、输入法保护及最后请求胜出；收起时区分包含与排除，可逐条移除。专项为 `tests/test_question_search.py`、`tests/test_paper_selection_api.py` 和 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_sidebar_search_browser.py tests/test_paper_ai_selection_browser.py`。

<!-- S5 id=429 source=AGENTS.md L497 owner=papers action=检 type=脚本化 -->
### L497 · 脚本化

- **组卷题目来源**：全库试题和已选试题共用题卡在教材定位下方、题干上方显示非空`source`。题卡长来源单行省略，悬停 500ms 后仅显示一个可换行的完整来源气泡；不设置原生 `title`，鼠标命中来源行而非内部省略文本，避免 Safari 自动再展开一份。文本与提示属性统一转义，空来源隐藏。来源只作选题辅助信息，不进入A4正文、打印或PDF/Word导出，不参与分页测量。专项为`tests/test_frontend_usability.py`及`MATHBANK_TEST_BROWSER=1 python3 -B -m pytest --noconftest tests/test_paper_source_browser.py`，覆盖桌面/375px、已选切换、长来源及字面HTML。
