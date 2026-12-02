# qsmith.curriculum

课程注册、教材目录、知识点路径与物理省份组的校验和只读读取层。B3 把原来位于 `qsmith/` 顶层的 8 个课程模块迁到这里，旧路径继续提供显式 re-export shim。

## 职责

- `courses.py`：读取课程注册，校验 `subject`、`course_id`、`curriculum_id`、`revision` 四个范围字段，并拒绝未开放的课程。
- `curriculums.py`：加载六套数学教材 JSON，提供默认题型、难度预设和小节路由索引。
- `course_curriculum.py`：把数学教材和物理官方目录转换成统一的册次／章节／小节树，校验题目所属课程与目录位置。
- `course_api.py`：提供 `/api/courses` 系列只读路由；只发现课程、读取已核验目录和省份组，不修改当前课程或数据库。
- `knowledge_points.py`：校验知识点目录、来源目录和教材层级，幂等播种，并处理题目主／辅知识点关联。
- `physics_curriculums.py`：校验 AP 物理与国内人教版物理目录，检查单元、实验技能和考试结构。
- `physics_groups.py`：校验 31 个省份代码、省份组三态、教材与考试引用以及来源类型。
- `sub_knowledge.py`：规范化旧的小节关系，并解析当前活跃教材版本；旧关系表只作为历史证据保留。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.curriculum.courses` | `course_catalog`, `get_course`, `resolve_course_scope`, `require_available_course` | 课程发现与范围校验 |
| `qsmith.curriculum.curriculums` | `CURRICULUM_NAMES`, `load_curriculum`, `get_curriculum_preset`, `route_curriculum_location` | 数学教材目录与路由 |
| `qsmith.curriculum.course_curriculum` | `curriculum_tree`, `curriculum_catalog`, `validate_question_location` | 课程目录树与位置校验 |
| `qsmith.curriculum.course_api` | `router` | `/api/courses` 路由 |
| `qsmith.curriculum.knowledge_points` | `seed_catalog`, `list_catalog`, `normalize_question_points`, `replace_question_points` | 知识点目录与题目标注 |
| `qsmith.curriculum.physics_curriculums` | `load_physics_curriculum`, `validate_physics_curriculum`, `physics_curriculum_catalog` | 物理目录校验与读取 |
| `qsmith.curriculum.physics_groups` | `load_physics_groups`, `validate_physics_groups`, `physics_group_catalog` | 物理省份组校验与读取 |
| `qsmith.curriculum.sub_knowledge` | `normalize_sub_knowledge`, `dump_sub_knowledge`, `detect_curriculum_version` | 旧小节关系与版本解析 |

## 依赖

- 路径统一来自 `qsmith.paths`：`COURSES_FILE`、`CURRICULUMS_DIR`、`PHYSICS_CURRICULUMS_DIR` 和 `PROJECT_ROOT`；这些常量仍指向 `qsmith/resources/`。
- `qsmith/resources/courses.json`、`qsmith/resources/curriculums/{A,B,H,N,S,X}.json`、`qsmith/resources/physics/*.json`、`qsmith/resources/physics/groups/cn_physics_groups.json` 和 `qsmith/resources/knowledge_points.json` 是唯一捆绑资源源。B3 没有复制第二套目录，也没有改变这些文件的物理路径。
- 本包不导入 `main`，不在 import 时初始化数据库；`seed_catalog` 等写操作需要调用方显式传入 Session。
- 依赖方向是 `app → curriculum → paths/resources`。`paper_exam_profile`、`library_transfer`、`sync_helper` 等调用方按需读取本包，不反向成为本包的运行时依赖。

## 验证

在独立源码副本执行，确保 `PROJECT_ROOT`、数据库和临时目录都落在副本内：

```text
python -m pytest tests/test_courses.py tests/test_curriculum_versions.py \
  tests/test_curriculum_coexistence.py tests/test_physics_curriculums.py \
  tests/test_physics_groups.py tests/test_knowledge_points.py \
  tests/test_knowledge_points_api.py tests/test_sub_knowledge.py \
  tests/test_startup_knowledge_preservation.py tests/test_zxxk_catalog_sources.py -q
python -m scripts.governance.check boundaries
```

重点核对课程与目录端点、省份组唯一性、知识点路径、资源文件哈希，以及旧 shim 与新模块是否导出同一批对象。B3 的完整基线对照、隔离冒烟和证据哈希记录在 `.工作区/项目治理/B3/`。

## B3 兼容 shim 登记

旧路径是显式 re-export，不是第二份实现。8 个 shim 均带 `__all__`，导出符号与 `qsmith.curriculum.*` 是同一批对象；B3 后生产代码和测试已改为 canonical 导入，旧路径只供外部兼容，逐文件清单保存在 `.工作区/项目治理/B3/registry/shims.md`。

| 旧路径 | 新实现 | 导出符号 | 迁移前调用方 | 退出条件 |
| --- | --- | --- | --- | --- |
| `qsmith/course_api.py` | `qsmith/curriculum/course_api.py` | 21 | 3 个文件（测试 2 个） | B10 验收后由主 Agent 裁定删除 |
| `qsmith/course_curriculum.py` | `qsmith/curriculum/course_curriculum.py` | 19 | 7 个文件（测试 1 个） | 同上 |
| `qsmith/courses.py` | `qsmith/curriculum/courses.py` | 31 | 8 个文件（测试 3 个） | 同上 |
| `qsmith/curriculums.py` | `qsmith/curriculum/curriculums.py` | 16 | 19 个文件（测试 10 个） | 同上 |
| `qsmith/knowledge_points.py` | `qsmith/curriculum/knowledge_points.py` | 39 | 8 个文件（测试 5 个） | 同上 |
| `qsmith/physics_curriculums.py` | `qsmith/curriculum/physics_curriculums.py` | 28 | 4 个文件（测试 1 个） | 同上 |
| `qsmith/physics_groups.py` | `qsmith/curriculum/physics_groups.py` | 27 | 4 个文件（测试 1 个） | 同上 |
| `qsmith/sub_knowledge.py` | `qsmith/curriculum/sub_knowledge.py` | 12 | 9 个文件（测试 3 个） | 同上 |

## S5 迁移：历史备注（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=72 source=AGENTS.md L114 owner=curriculum action=证 type=历史证据 -->
### L114 · 历史证据

  - **活跃-镜像模式 (`question_curriculums`)**：每版教材位置独立保存，主表字段反映活跃版本。切换优先恢复已存目标镜像，包括空定位、`NULL`、用户自定义及目录外历史值，不能因新版目录名称变化重算；缺源镜像时先精确保留当前主表位置，保证回切。知识点稳定编码、主辅、历史状态、顺序和原文证据跨版本共用，不借切换重标题目或改题文。相同版本更新目录也不得清空无镜像的旧主表定位。

<!-- S5 id=73 source=AGENTS.md L115 owner=curriculum action=证 type=历史证据 -->
### L115 · 历史证据

  - **首次切换定位**：只为缺失目标镜像建立位置，按主要知识点的真实目标路径、共享稳定编码的源目标目录对照及完整精确路径判断，不按展示名相似、关键词或异版章节编号猜测，不兜底归入集合。不同主要点各自明确指向多个章节时，按目标目录真实顺序选靠后章；单点多用途跨章不能冒充融合题，多小节保留章级待细分，无法可靠定位则留空。仅有源章对照时最多定位到目标章，已知未映射源节不得借用邻节。真正末节由正常运行资源的真实祖先关系确认，父节/章级路径只支持待细分；同编码冗余父级仅凭明确祖先证据去除，父叶三元组相同则按本地可保存的真实小节精度处理，不虚构人教 A 目录外的细叶。

<!-- S5 id=76 source=AGENTS.md L118 owner=curriculum action=证 type=历史证据 -->
### L118 · 历史证据

  - **本机旧 knowledge 回填审批边界**：此流程仅适用于 Git 忽略的本机内部工具，不是公开产品入口。先生成含原三字段、目标三字段、题干/关系 SHA-256、教材顺序及回滚值的只读提案；父任务审阅后另行生成绑定精确提案哈希和批准目标的审批清单，预检通过且显式确认才可写入。写入须持有运行锁、验证 v11/完整性/外键/题干/版本镜像/关系哈希、创建完整备份并在单事务完成；保留同章非空历史值与目录外自定义值，空小节目标也须核验真实册次/章节。仅更新获批版本的单值分类及活跃主表镜像，不改 tags 或关系证据。

<!-- S5 id=78 source=AGENTS.md L120 owner=curriculum action=证 type=历史证据 -->
### L120 · 历史证据

  - **启动分类保真**：`heal_database_curriculum_names()` 仅规范有明确对应关系的教材册名别称，保留主表及各版本镜像中的全部已有知识点，包括章节级、历史、自定义和其他版本标签。标签不在当前预设小节名单中不等于无效，启动不得据此清空或强制改写；分类修改由用户主动编辑或经审查的数据迁移执行。下拉菜单仍按对应版本的小节名单组织，编辑器依既有历史值保护规则保留当前值。专项验证为 `tests/test_startup_knowledge_preservation.py`。

<!-- S5 id=79 source=AGENTS.md L121 owner=curriculum action=证 type=历史证据 -->
### L121 · 历史证据

- **独立考查知识点（schema v12）**：`knowledge_points` 保存稳定编码、原名、来源和别名，`knowledge_point_curriculums` 保存各教材位置的推荐关联，`question_knowledge_points` 保存题目的主/辅角色、顺序及原文证据；`confirmed` / `suggested` 字段仅保留旧文件与接口兼容，日常使用不再区分待确认状态。`name` 用于界面展示，可按用户批准采用简洁名称；`original_name` 保留来源原名，名称调整不改变编码、来源、教材关联或题目标注，搜索继续匹配两种名称。三表与旧小节和自由 `tags` 分开；迁移须备份优先且保留旧业务表。正常运行资源为 `qsmith/resources/knowledge_points.json`，由 `qsmith.knowledge_points` 校验和幂等播种目录，不依赖忽略的 `docs/`，不在启动时猜测题目标注或覆盖用户目录。

<!-- S5 id=82 source=AGENTS.md L124 owner=curriculum action=证 type=历史证据 -->
### L124 · 历史证据

  - **录入与生命周期**：编辑器小节下使用一个多选栏，手动新增默认主要考查；AI分类直接采用并保存为`confirmed`，保留AI来源和理由。界面不再提供待确认标记、采用按钮或确认状态筛选；历史`suggested`与其他标注一样参与默认筛选和展示，不通过启动迁移批量改写历史数据。录入、题库和组卷的知识点栏按“知识点、选择入口、已选小标签”靠左排列，入口不随选点数量移动；已选长名称使用单行省略并保留完整提示与无障碍名称，窄屏容器至少能完整显示两行44px标签，其余仍可滚动。候选面板向入口左侧锚定，宽度上限520px，全库树高度上限660px、目录区使用剩余可用高度；本节推荐和搜索仍按内容收紧（上限430px），均按可视区域翻转/收敛，不撑高原筛选栏；搜索与底部筛选设置保留在独立滚动候选区之外；窄屏选择可用空间更大的展开方向，候选区至少120px，短视口允许整个浮层滚动以保证底部控件可达。本节推荐和搜索结果仅显示紧凑知识点名称并保留分页；全库目录按当前教材的真实关联与目录顺序展开册/章/小节树，只在原始参考小节明确更细时增加相应层级。父节点只展开/收起，叶子才勾选，不能改动上方教材筛选。相同编码多处出现共用状态；去除同编码的冗余父级映射，保留真实多小节关联，未关联当前教材及自定义点仍可查找。不得将未核验的其他教材关联冒充人教A。默认按名称、来源原名和别名搜索，`#完整编码` 精确查找编码，不按隐藏编码片段模糊匹配。主辅设置及来源依据通过点击已选名称访问，自定义入口继续保留。`KnowledgePointState` 是前端唯一知识点状态，纳入题目/草稿加载、Dirty、保存快照、清空与过期请求保护。`POST/PUT /api/questions` 以 `knowledge_points` JSON数组保存，PUT省略时保留、显式 `[]` 才清空；题目和关联在同一事务提交。保存期间晚到回调不得覆盖新会话或后续选择。

<!-- S5 id=88 source=AGENTS.md L130 owner=curriculum action=证 type=历史证据 -->
### L130 · 历史证据

  - **本机补充点的目录关联与复核**：在用户授权范围内先冻结代码、名称、原名、全部已有路径及关联题目证据；逐点抽样题干、解析和标注理由，覆盖典型用途与反例，可结合只读高中数学知识图谱校验概念与方法边界，并如实记录抽样范围。不能只凭名称、现有题目章节或某一步偶然使用的工具判断归属。归属须落到真实最末小节，存在更细参考子节时使用该叶节的`reference_section`和`level=leaf`，有实证的多处典型用途可关联多个叶节，不以章级或父级代替未完成的核对；初中、目录外及含义不明确者不强配。名称应明确对象或方法，获准更名只改展示名并保留旧名搜索别名，稳定编码、来源原名和证据继续保留。目录推荐不等于教材正文列有该拓展定理，图谱缺项也不独自作为排除依据。写入前须有已验证完整备份、绑定精确提案及教材目录SHA的父任务审阅清单与隔离演练，持同一运行锁在单事务内精确更正获批名称/别名和关联，不改未获批行；逐表校验题文、教材分类、题目标注与其他业务数据不变，保留原值、精确回滚行与提交回执。抽样发现题目标注疑点时单独保留诊断，不借目录关联维护自动改写标注或题文。除上一项明确列出的同义身份推广外，本机点不进入公共种子，不靠启动播种覆盖用户目录；提交后的同步导出另行报告，失败不能反向删除已提交关联。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=77 source=AGENTS.md L119 owner=curriculum action=检 type=脚本化 -->
### L119 · 脚本化

  - **教材分类 AI 与导入协议**：通用分类、PDF 解析、TeX/Markdown 导入和 Word 来源元数据提示均提供当前教材版本下有序的册次／章节／小节树。融合题先按当前版本目录顺序（册次在前、册内章节在后）选择最靠后实际使用的章节，不按字符串、章节编号或异版章节比较；只有选定章节内唯一且有依据的小节才返回该小节，多小节无法确定唯一主项时返回空字符串。服务端拒绝不属于所选版本、册次、章节的非空小节；前端将空值显示为整章定位并回填旧 `editKnowledge` 控件，不虚构章节名小节。

<!-- S5 id=80 source=AGENTS.md L122 owner=curriculum action=检 type=脚本化 -->
### L122 · 脚本化

  - **目录与教材**：公共种子现为773点（678个智学网稳定点、92个学科网目录来源点及3个获准本地点），保留原630个平台编码和2个本地编码；人教A的149个最细参考小节映射到本地73个小节，包括数学归纳法。人教B、苏教、北师大及湘教使用各自实际来源目录及知识点关联。沪教使用学科网七册真实教材细目：196条来源细目映射到既有80个数学小节、187个稳定知识点，H.json原7册29章/部分106节不改；建模活动和附录没有明确来源映射时保持空。学科网目录身份必须用`zxxk:catalog:<正整数>`与`source=zxxk`，不能把其数字目录ID冒充智学网编码或网站独立知识点ID；仅有语义与范围经审阅的同义表述才复用既有稳定码，原名和已有题目标注保留。资源`source_catalogs.zxxk_hujiao`绑定采集SHA、七册身份、真实原文/完整祖先路径/来源URL以及逐条canonical映射；正常资源校验、分享及目录检索均保留来源边界。`curriculum_hierarchies`保存已核验的本地教材祖先关系，不能按编号猜父子或将父节关联复制到全部子节；H的来源细目定位既有小节，原始更细祖先链保存在source_catalogs，不重写本地小节。空节不补造归属。`source_code_aliases`保留12个智学网同义来源码，另含104个经审阅的学科网命名空间同义来源码；原名/新表述保留为搜索别名，`#完整编码`也支持这些来源码。题目标注继续保存原稳定码，不隐式重写旧标注；来源别名不得覆盖旧码、形成链或指向未知点。首批同义合并仅将通用的`local:function-graph-symmetry`身份及新增湘教来源路径纳入公共种子，不含其本机A路径、题文或依据，其他本机点仍不进入公共资源。目录GET支持`offset`/`limit`，前端核验总数、页偏移、版本和编码唯一性，全部页面成功后才发布完整缓存。选择或更换教材位置只刷新推荐，不清除已选点，也不反向改写题目章节。来源专项为`tests/test_zxxk_catalog_sources.py`。

<!-- S5 id=86 source=AGENTS.md L128 owner=curriculum action=检 type=脚本化 -->
### L128 · 脚本化

  - **标注策略v4与独立验证（2026-10-25）**：AI目录主体保留当前安装目录全部稳定编码与规范展示名，原名/别名继续保存在数据库、目录API和搜索，不作为AI适用范围的扩张标签。提示先按每个待求/待证产物覆盖main，再选择少量实际重要aux，最后独立定位教材；导数值等直接运算任务本身可为main，普通先备求导不重复贴辅助点，不能把待证明性质反当成已经成立的工具。只修改今后主动分类的提示/候选校验，不批量重标历史题。后端最多扫描48候选，逐项验证后采用12个有效唯一码；同码仅角色和依据字段一致、两组target_evidence均有效时合并目标引文，保留首项evidence/reason/scope，不拼接原文；角色/字段冲突及旧无目标引文重复仍拒绝，超过12目标不截断合并。diagnostics分别记录merged/invalid/over_budget，程序lineage支持重复本地规范化，不信任模型自报计数；公式锁恢复同样扫描48候选。正文和导出保存协议不加新的目标字段，target_evidence仍仅作本次校验。未启用PDF题稿组件的逐卡缓存另绑定完整知识点提示SHA，不能将旧策略缓存冒充新策略结果；不启用停用工程路径、不自动重跑已存题。新增tests/test_knowledge_annotation_candidate_merge.py验证配额/合并/锁/重入，原AI点、来源保真、前端保存和缓存专项继续通过。评测先冻结Git工作区/只读库/目录/图片，新旧同模型同条件成对调用，调参题、已见验证/困难回归与最终独立留出分开；参考由独立盲审和仲裁冻结，原始与校验后结果、粒度粗化、目标漏标、辅助误标、延迟和失败分别报告。若看留出后再调参，该集降为已见验证并启用未见备用题，不能宣称全库准确率。

<!-- S5 id=87 source=AGENTS.md L129 owner=curriculum action=检 type=脚本化 -->
### L129 · 脚本化

  - **目录接口与精确筛选**：`GET /api/knowledge-points` 提供原名、来源、别名和推荐路径，`POST /api/knowledge-points` 明确新建本地点并拒绝同名/同义重复，不伪造平台码。前端目录加载显式使用接口已支持的 `limit=1000`，覆盖含本地补充点的720点目录，避免旧700条上限使候选项静默缺失；候选列表继续按既有分页显示。题库、组卷与 AI 选题共用 `knowledge_point_codes`、`knowledge_point_mode=any/all`、`knowledge_point_role=main/all`、`knowledge_point_status=confirmed/all`，默认全部状态的主要考查；显式`knowledge_point_status=confirmed`仍兼容旧客户端，普通界面固定使用`all`。SQL索引匹配且与教材条件AND，禁止全库Python逐题扫描。无选点不限制普通题库；`knowledge_point_unlabeled` 默认按全部现有标注判断、与选点互斥。筛选改变回第一页，最后请求胜出，组卷已选题保留。普通关键词检索与考点选择入口分开，显示生效条件及命中角色。

<!-- S5 id=123 source=AGENTS.md L169 owner=curriculum action=检 type=脚本化 -->
### L169 · 脚本化

- **快速结果的按题精细复核（2026-10-25）**：当前生产分类继续使用既有conservative提示；未通过独立对照质量门的新提示/检索实验只留本机审计，不凭输入token下降替换默认。快速结果预览仅在程序返回policy.mode=quick且题文/教材/知识点上下文仍有效时显示“本题精细复核”；用户点击后用原题干、原解、评析及版本向同一分类端点显式quality=precise发一次请求，不改全局模式或模型，不自动触发或直接写库。等待期间旧建议暂时只读，应用及重复复核禁用；可取消等待并保留原快速建议，不宣称远端已撤销。精细响应须明确precise、同版本、合法字段及boolean placement_valid，false仍可只应用合法知识点，choice仍按原人工确认规则。完整渲染成功后才提交新建议；失败、缺字段或渲染异常恢复原快速节点/事件/勾选/主辅/题型及disabled状态，不冒充精细成功。源编辑/切题/关闭/目录或点修订使旧回包失效，服务器409也不得使旧册章建议重新可应用。原同码标签保留、只补知识点不保存及全部应用后既有保存授权保持；新动作不增加默认请求。中转B的`gemini-3.8-flash-high`别名原样传递，不猜思考开关；该身份的快/精细请求仅输出预算4096/8192不同，不能把按题复核宣传为进一步提高high推理强度。专项`tests/test_classification_refine_actions_frontend.py`及同名browser，在隔离源副本用模拟模型验证桌面/375px、取消/迟到/部分定位/渲染回滚。

<!-- S5 id=425 source=AGENTS.md L493 owner=curriculum action=检 type=脚本化 -->
### L493 · 脚本化

- **题库筛选去重与密度**：已生效条件在工具栏下方用单行紧凑摘要呈现，保留逐项移除与筛选计数，窄屏可横向滚动且不得撑宽页面。浮层内提供清除筛选入口。摘要显隐不能修改真实条件、分页、草稿或购物车；教材条件与独立知识点仍以AND组合。知识点及摘要在大于640px且精细指针的桌面可使用28–32px紧凑视觉控件，触屏和窄屏保留至少44px主要点击行，文字不靠过度缩小取得密度。专项为 `tests/test_bank_filter_summary.py`、`tests/test_knowledge_points_tree_frontend.py` 与 `MATHBANK_TEST_BROWSER=1 python3 -m pytest --noconftest tests/test_knowledge_points_compact_browser.py tests/test_knowledge_points_browser.py`。
