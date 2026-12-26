# qsmith.papers contract

## 范围

本包是组卷领域层：选题候选、AI 选题输入/输出校验、课标上下文与对齐、卷结构校验，以及组卷/导出共用的解答留白常量。它不生成任何 `.tex`、PDF、DOCX 或 ZIP，不编译文档，也不提供 HTTP 端点。

渲染层可从 `qsmith.papers.paper_layout` 导入共享布局常量。

## 行为契约

### 卷结构

`validate_paper_structure(course, curriculum_id, paper_type, items, metadata=None)` 的判定顺序与结果必须保持：

1. `paper_type` 必须属于 `PAPER_TYPES`；未知模板抛 `PaperStructureError`。
2. 数学课程返回 `{"kind": "math", "paper_type": ...}`；数学不能使用 `physics_exam` / `physics_custom` / `ap_exam` / `ap_practice`。
3. 国内物理（`cn_hs_physics`）不能使用 `exam_19`，也不能使用 AP 模板；可使用 `physics_custom`，其 `custom_sections` 必须是题本内有效题目 ID 组成的有序分组。提供 `province_group_id` 时，组必须存在且其 `curriculum_id` 与请求一致；返回省份组与 `exam_profile_id`。
4. AP Physics C 接受 `ap_exam` 与 `ap_practice`。`ap_exam` 从课程目录读取 2027 的 `multiple_choice` 与 `free_response` 题数，必须精确匹配；两部分分值都必须大于 0 且相等，即各占 50%。`ap_practice` 用于专题练习，不限制题型、题数或两部分比例。
5. 返回值必须是 JSON 可序列化的 profile；不修改 `items`，不写数据库。

这些规则由 `main.py` 的保存与 tex/bundle/pdf/word 导出共用；迁移只改导入路径，不得复制第二套校验。

### 选题

- `paper_selection` 只读数据库候选与真题元数据；查询有上限，缺字段或异常输入不伪造题目。
- 对话式整卷重建优先采用当前模板的固定蓝图与满分赋分。AP 2027 从课程目录读取选择题与自由作答题总量，按本地题库的实际单选/多选候选分配选择题名额；候选无法满足整卷时拒绝应用。国内高中物理 `physics_exam`（及指定省份组的 `exam`）按省份组或通用 100 分标准卷配置单选/多选/实验(填空)/计算题量并按梯度赋分至 100 分；数学 `exam_19` 按 8 单选 + 3 多选 + 3 填空 + 5 解答配置 19 题并赋分至 150 分；若某单题型候选不足但总候选满足整卷题量，则在同大类内补足并明确提示，同时保持满分。教师在消息中明确的总题量或题型配额优先于模板默认题量，最终卷仍须通过模板结构校验。没有固定结构的常规/小练模板使用界面默认题量。
- `paper_selection_ai` 只构造有界 prompt 输入、准备本地图片复核、解析模型响应并在本地做二次校验。它不发起模型 HTTP 请求，不写数据库，不把模型返回的 id 直接当作已选结果。
- 组卷筛选与 AI 选题共用 `exam_type` 和精确附加章节条件；附加章节支持命中任一或同时包含全部。候选 prompt 和最终题卡使用当前课程、教材版本对应的主分类、附加章节与真题标签，不能读取其他版本的分类镜像。
- `paper_standards` 只读取 `qsmith/resources/paper_curriculum_standards.json`，对文件大小、条目数和上下文长度设上限；资源缺失/损坏按既有错误路径处理，不静默编造课标。
- `paper_standard_alignment` 只接受能绑定到真实选中题干或来源摘录的建议；未被支持的声明必须被拒绝或降级，不冒充已验证结论。

### 蓝图与离线组卷

- `paper_blueprint` 是跨课程试卷结构的单一来源。蓝图只描述有序分节、题型、复杂度目标、必需教学角色和专题重复上限，不把学校层级或试卷风格写入题目属性。
- `paper_solver.solve_paper(blueprint, candidates, excluded_ids=())` 必须保持确定性。题型、分节角色、重复题、相同题干和相同 `association_group_id` 是硬约束，复杂度、角色覆盖、专题/知识点分散和使用次数参与目标函数。
- `paper_assembly.card_to_candidate` 只读取紧凑题卡中的结构信号。题卡不含答案正文，`structure.content_key` 使用题干内容指纹支持相同题干去重。
- `AgentReader.assemble_candidates` 在一个只读事务中按页读取最多 2000 张紧凑题卡，然后返回候选、蓝图、选题结果和缺额诊断。候选数量不足时保留短缺项，不伪造题目，不写数据库。
- 宽召回按蓝图题型与目标复杂度分配有界配额，并从稳定 ID 顺序两端取样，再用未分层的宽查询补足剩余预算。相同题目只保留一次；`candidate_limit` 是整个召回池的硬上限。
- `/api/paper/blueprint-arbitrate` 由应用层在教师点击组卷后最多调用一次已配置文本模型。输入只含离线求解器为各题位给出的当前候选和备选紧凑题卡；本地解析器拒绝越位题号、题型不符和重复题目。无凭据、调用失败或回包无效时保留离线求解结果，不自动重试。
- `GET /api/agent/paper-blueprints` 返回可用蓝图摘要。`POST /api/agent/assemble-candidates` 接收 `blueprint_id`、可选 `course_id`、`version_code`、`filters`、`candidate_limit` 和 `excluded_ids`，只读返回组卷计划。
- 自定义蓝图可在 `assemble-candidates` 与 `blueprint-arbitrate` 请求中附带 `blueprint` 对象。服务端校验课程、题型、区块/题位数量、复杂度档位、角色、分值和专题上限；内置 ID 始终以服务端目录为准。自定义蓝图不写题库或共享数据库。
- 组卷工作台的自定义双向细目表按课程保存在当前浏览器 `localStorage`，用户可编辑各题型 × T1–T4 题数、分值和角色最低数。最多 100 个题位；浏览器存储清理或换设备不会同步该配方。

### 对话式组卷助手

- `POST /api/paper/agent` 接收一条教师消息、有界历史、当前完整卷面（含逐题分值及可选留白）、当前筛选/模板/参考卷设置和默认题量，返回一次性的动作结果。结果只有 `assistant_message`、`action`、`applied`、`warnings`、完整 `paper_plan` 与说明/选题摘要，不写数据库、不新增表、不自动保存为正式试卷。
- 助手只能选择模型从服务端下发的真实题目 ID 和目录范围；服务端重新校验课程、教材版本、题库范围、题型、配额、重复题和题目修订。教材册与章节短语解析为同一目录中的范围，单轮最多 12 个范围；单条消息最多 4000 字，历史最多保留 30 条，单轮新增最多 60 题。
- 重建、替换或删除必须保持原子性：目标题量没有凑齐时不删除原题、不留下半份替换，而保持原卷并返回 `applied=false` 与缺额说明；普通追加可以用实际找到的题并如实报告 `shortfall`。替换题回填原位置，未触及题目保留原分值、显式 0 分及逐题 `solution_space`。
- 多教材范围补题必须先进入同一轮的短名单与长题/图题复读，禁止在复核结束后从未经复核的完整候选池偷换题目；本地补选必须调整 `selection_engine` 并留下说明。本地回退不得把“不要重建/不要加题”等否定语句当作操作，被排除的教材范围也不得成为备选。
- 明确要求“不限题型/难度/关系范围”等时，计划通过受限的 `clear_filters` 解除对应界面硬约束；只有 `applied=true` 后前端才同步清除相应控件，范围排除不能靠编造新范围实现。
- 支持只改标题/副标题、回复操作方式、信息不足时追问、明确题型/难度/专题和现有卷面增删改。仅改标题时保留原副标题。后端继续复用初筛、长题/图题复读、本地补选、参考卷和课标校验流程，并在应用前校验当前课程模板与最终不超 200 题；AP Physics C 2027 整卷会为新增题分配满足选择题/自由作答题各占 50% 的整数分值，现有保留题分值不改写。
- 旧接口 `POST /api/paper/ai-select` 及其 1–30 题、一次性追加语义保持不变，用于兼容已有调用方。

### 自定义知识点分组

- `normalize_custom_sections(value, question_ids)` 只接受列表；返回按输入顺序保存的 `{id, title, question_ids, collapsed}`，`collapsed` 仅接受布尔真值并归一化为布尔值。
- 分组 `id` 在当前试卷内唯一，空标题回退为“知识点分组”，标题最长 100 字。
- 题目 ID 必须属于本卷；重复 ID 只保留首次出现，跨卷或已删除 ID 直接报错。
- 未放入任何分组的题目由渲染层归入“未分组题目”，不得静默丢失。
- `collapsed` 只控制编辑器内的分组折叠，不参与卷面渲染；折叠状态随草稿和已保存试卷保留。

## 依赖方向

允许：

```text
papers -> curriculum, database(read only), questions, ai, storage, paths
papers -> ingestion.pdf.pdf_vision_request (completion_content only)
rendering.paper_helper -> papers.paper_layout (shared layout constants)
```

禁止：

```text
papers -> rendering.*
papers -> main, scripts, FastAPI app startup
papers -> 数据库写入 / 服务启动 / 付费模型调用 / 文档编译
```

`papers` 与 `rendering` 之间只有 `rendering -> papers.paper_layout` 这一条单向边；`paper_selection_ai` 对 PDF helper 的依赖是已有的只读 completion 提取，不形成 papers/rendering 环。

## 非目标

- 不把 LaTeX/Word/PDF 生成逻辑搬进 papers。
- 不改变教材/物理省份组资源、数据库 schema、版本号或 API 路径。
- 不声称 AI 选题准确率、课标覆盖率达到未实测的指标；本包只保证输入边界和本地校验。

## 契约

<!-- S5 id=304 source=AGENTS.md L361 owner=papers action=迁 type=契约 -->
### L361 · 契约

- **卷面附加信息的比较边界**：题号紧接的 `(13分)` 等分值标签、独立标准数学试卷页脚（含“数学/数试”等有界科目标记、单个间隔点及数学定界的 `\cdot`）使用同一元信息范围处理；公式锁定、公式缺失统计及正文/数字/图片位置比较必须一致排除，原文及来源offset不改。真正算式中的乘号及代码/公式里的类似页脚不能忽略。卷首编号行政说明只在明确“注意事项/考生须知/答题须知→首个正式题型分节头”双边界内，且完整匹配试卷构成/满分时长、作答规范或交卷要求时排除；纯正整数的数学定界只视为行政数字排版，算式/变量、追加求解语句、未知说明、无双边界的普通题目和正式题区内容不得忽略。`ignored_source_notes`仅作折叠说明，不进入未匹配题或警告。不因题数一致就关闭漏题检测。

<!-- S5 id=328 source=AGENTS.md L387 owner=papers action=迁 type=契约 -->
### L387 · 契约

- **逐卷大题排序**：常规卷与日常小练的大题标题提供上移／下移，操作只改变该卷 `section_order`，保留各题型内部的购物车顺序。顺序随 LocalStorage 草稿及 `Paper.metadata_json` 保存，详情以 `section_order` 返回；载入无此字段的旧卷必须清空上一卷顺序。网页、全部导出端点（含历史卷快捷 PDF）共用该顺序，缺失／新增题型按默认规则补齐，重复及非字符串项规范化后不得漏题。移除后重加的题型恢复已存位置；高考模板忽略自定义顺序，切回普通模板可恢复。异步保存／导出的卷面快照必须包含模板及大题顺序，等待期间更改顺序应停止旧请求。

<!-- S5 id=330 source=AGENTS.md L389 owner=papers action=迁 type=契约 -->
### L389 · 契约

- **A4 Live Preview 渲染引擎**：结合 KaTeX + 动态 DOM 模拟 A4 试卷（210mm x 297mm）。支持密封线 (`\secret`)、大/副标题双向 WYSIWYG 编辑、注意事项 (`notice`) 显隐控制与解答题留白调控。网页分页必须在 KaTeX、选项栅格与自动插图尺寸生效后测量真实 DOM 高度，按固定 A4 正文区及页脚安全区重新分组；不得按源码字符数估算题高。正常题目整体换页，大题标题应尽量与首题同页；窗口宽度、题目块高度、标题、字体或图片加载改变布局后须合并触发再次分页，并保留卷面滚动位置与正在编辑的标题节点。任何题目不得因 `overflow-hidden` 被静默裁掉；单题超过一页容量时，网页预览须明确提示并扩展该页以完整展示，最终导出仍交由排版引擎分页。

<!-- S5 id=331 source=AGENTS.md L390 owner=papers action=迁 type=契约 -->
### L390 · 契约

- **分页稳定性与生命周期**：标准容量始终来自固定 A4 高度和实测头部/页脚占用，不能依据已扩展页的底部反推。重排复用原页面，并保持正在编辑的首页头部处于原父节点，保留焦点、选区和连续输入。每轮尺寸监听及异步回调仅管理自身资源，旧页面回调不得关闭新页面的监听；拖动期间不因占位条高度变化重排，结束后按最终卷面重新计算。

<!-- S5 id=335 source=AGENTS.md L394 owner=papers action=迁 type=契约 -->
### L394 · 契约

- **卷面重新加载恢复**：用户点击卷面或已选页签的“重新加载”时，重新核验完整购物车，并直接移除本轮成功批响应确认不存在的题目，无需额外按钮或确认；有效题目的顺序、分值、留白及本地草稿必须保留。本轮请求失败时不得自动移除历史确认失效项，其他暂未核验项也必须保留并继续阻断预览、保存与导出。重新加载使用单次执行门；核验后复核购物车签名、数组与加载状态对象，购物车已变化或其他核验仍在进行时停止自动清理。普通进入工作台、保存和导出的核验不自动移除题目。

<!-- S5 id=337 source=AGENTS.md L396 owner=papers action=迁 type=契约 -->
### L396 · 契约

- **面板架构**：右侧的总分、留白、保存与导出操作区和 A4 页面共同位于 `a4PaperPreviewSheet` 滚动容器内，操作区随卷面滚走，不固定占用预览高度；第一行直接显示“清空卷面、保存试卷”，第二行直接显示“PDF 预览、Word 导出、LaTeX 打包”，不使用二级导出菜单。高考模板另保留答题卡 PDF 预览入口；清空入口仅保留一处并沿用确认流程。实际 A4 页面仍为容器的直接子节点，操作区不得计入 A4 分页或导出内容。重绘时保留该容器滚动位置，左右两栏仍独立滚动。顶部筛选、试卷信息、AI 选题面板统一由对应工具栏按钮展开/收起，面板内不再重复收起入口，切换时保留填写值。

<!-- S5 id=338 source=AGENTS.md L397 owner=papers action=迁 type=契约 -->
### L397 · 契约

- **拖拽与管理**：支持 HTML5 原拖拽试题卡片排序及已保存试卷的数据库存档与载入管理。拖拽只在同题型内生效，以源题与目标题 ID、目标前后位置计算完整购物车中的次序，不得根据单页或单题包装的兄弟节点计数；释放到题卡或占位条均提交同一目标，取消拖动不改顺序。

<!-- S5 id=339 source=AGENTS.md L398 owner=papers action=迁 type=契约 -->
### L398 · 契约

- **按题查看答案**：题库卡片默认隐藏答案，通过 `has_answer` 轻量标志区分空答案；首次展开时调用 `GET /api/questions/{id}` 按需获取完整 `answer_markdown`，在当前会话内缓存并经 `QSmithSafe` + KaTeX 安全渲染。展开、收起、加载完成及失败重试只更新当前题的答案区域，不得重建整个列表；保留题干滚动、分值输入与焦点，并以请求完成时的可见卡片保持列表位置，用户翻页或切换工作区后不得由迟到响应重画列表。加载中仍可收起，返回结果不得强制重开。卡片将题号、题型及答案/分值/入卷操作排列为紧凑工具行，章节与引用次数作为辅助信息；窄屏可换行并保留触摸目标。展开状态不进入 LocalStorage，也不得影响右侧试卷正文、PDF 或导出结果。

<!-- S5 id=340 source=AGENTS.md L400 owner=papers action=迁 type=契约 -->
### L400 · 契约

- **无答案试题入卷**：空答案不影响题目保存、加入试卷、分值调整和移出试卷，仅禁用“查看答案”入口并显示“暂无答案”。入卷操作按钮及焦点、悬停态使用已定义的 `--brand-*-rgb` 主题变量，保证各配色及深浅模式中按钮可见。

<!-- S5 id=423 source=AGENTS.md L491 owner=papers action=迁 type=契约 -->
### L491 · 契约

- **工具入口与主题**：首页、题库、导入、组卷和试卷记录共用 48px 高的全局顶栏，首屏、页面切换与窄屏均保持一致。桌面端的统计、设置、明暗切换和关闭服务统一放在左侧工具区，窄屏由顶部入口承接；版本更新提示随设置入口移动，保持唯一ID。快速开始使用当前明暗主题表面和文字色；组卷角标表示当前已选题量，桌面显示“已选 N 题”、窄屏显示“N题”，不得呈现为含义不明的通知数字。

## 模块维护约束

- **AI选题与高考参考（2026-10-25）**：`qsmith.papers.paper_selection`集中处理题量、意图、候选池与参考卷，`qsmith.papers.paper_selection_ai`负责有界模型输入、响应及结果校验，`qsmith.ai.prompts_business.build_paper_selection_prompts`只构建提示。`GET /api/paper/reference-exams`读取库内可参考来源，`POST /api/paper/ai-select`接收1–30题的`limit`、`keyword`、`exclude_ids`、`reference_mode=recent_gaokao/none`及可选`reference_key`；自然语言明确题数优先但仍须落在1–30。候选池按题型有界扩展，教材/独立知识点/题型/难度/关键词与排除已选题共同生效，不因模型或参考风格跨越筛选。参考来源按完整的年份、卷别和原题号识别，排除讲义链接、模拟/预测和无可靠题号的散题；自动参考近期同系列最多3卷。完整卷结构可作整卷题型配额，专项练习不强套全卷比例；参考不足时只作有限依据并给出说明，不虚称完整卷。主辅知识点、题干与原题号参与覆盖和难度梯度判断；`easy_error`不等同简单，标注和来源不代表题文或官方真实性已核验。普通短无图题一次既有解题模型请求；入围长题或图题按上条最多追加一次同模型精读，不逐题追加调用、不改原题。模型仅能选择候选ID，重复/越界/失效输出不得绕过本地校验，失效或不足时以有界本地选择降级并返回`warnings`、`selection_summary`和`reference_profile`。前端提供题量、参考模式和具体卷入口，绑定卷面、筛选、教材版本与请求快照，改变目标后迟到结果不得写入新卷面。专项为`tests/test_paper_selection.py`、`tests/test_paper_selection_api.py`、`tests/test_paper_ai_selection_frontend.py`及隔离浏览器`tests/test_paper_ai_selection_browser.py`；使用合成题库与模拟模型，检查筛选约束、参考完整性、题量/去重/排除、降级和过期回包，不向正式题库写测试题。
