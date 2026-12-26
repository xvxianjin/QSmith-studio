# 知识分层、结构复杂度、派生索引与智能组卷架构规范

本文记录 QSmith Studio 面向全部四门课程（国内高中数学 `cn_hs_math`、国内高中物理 `cn_hs_physics`、AP Physics C: Mechanics `ap_physics_c_mechanics`、AP Physics C: Electricity and Magnetism `ap_physics_c_em`）的题库检索与组卷底座设计决策、契约边界和分阶段推进状态。

## 1. 核心设计原则

1. **不在查询期硬读原始 LaTeX**：把“理解题目特征”前移到入库/离线索引与可重建派生层；查询与组卷优先走 SQL 覆盖索引、窄表专题、FTS5 与紧凑题卡。
2. **相对性归蓝图，客观特征归题目**：“省重点高一期末水平”不是单个题目的属性，而是试卷配方（Blueprint / Profile）的属性。题目只保存与学校/学段无关的结构特征与客观来源事实。
3. **单一事实来源（SSOT）与旧库零破坏**：不修改 `Question.difficulty`、`Question.exam_type`、`Question.source` 的历史契约，不破坏 v1 分享包（`mathbank-library-transfer`）与旧备份读取。派生索引和 FTS5 一律可随时丢弃重建，不进入分享包导出 JSON。
4. **冷启动可用与认识论诚实**：零新标注的历史题库当天就能筛选和组卷；推断值明确标注来源（`provenance_prior` / `legacy_mapped` / `stem_only`），绝不伪造未经实测的学生得分率或通过率。

## 2. 总体架构

```mermaid
flowchart LR
    Q["权威业务层\nquestions + curriculum\n+ knowledge_points + facets"] --> D["可重建派生层\nquestion_derived_profile\nquestion_derived_topics\nquestion_fts (CJK-bigram)"]
    D --> I["共享库存聚合\n/api/questions/inventory\n/api/agent/inventory"]
    D --> C["派生紧凑题卡\nprofile=card\n(~150-200 tok/题)"]
    I --> B["Phase 2 蓝图与求解器\n分层宽召回 + MRV/2-opt\n+ 单次 LLM 题卡仲裁"]
    C --> B
```

## 3. 权威持久层增量（Schema v20）

在 `questions` 表仅新增 4 个可空/带安全默认值的权威列（随备份与分享包 v1 兼容传递，缺省时保留兼容）：

| 列名 | 类型与约束 | 含义 |
| --- | --- | --- |
| `complexity_tier` | `INTEGER NULL`（`1..4`） | 显式确认或 AI 评估的结构复杂度（`1` 保底基础 / `2` 常规通法 / `3` 综合变式 / `4` 压轴拔高） |
| `complexity_source` | `VARCHAR(20)` 默认 `'unknown'` | `manual` / `rubric_ai` / `unknown`；`manual` 永不被 AI 覆盖 |
| `complexity_rubric_json` | `TEXT` 默认 `'{}'` | 4 项 `0/1/2` 可观测打分明细 `{reasoning_depth, calc_load, synthesis_span, condition_opacity, basis}` |
| `pedagogical_roles_json` | `TEXT` 默认 `'[]'` | 显式多选教学角色数组（`routine` / `pitfall` / `synthesis` / `novel_extension` / `experiment`） |

`QuestionTeachingFacet`（`core` / `condition` / `method` / `pitfall`）保持现有结构，Phase 3 将把 AI 产出通道从物理扩展至数学与 AP 课程。

## 4. 四档偶数结构复杂度与 `L∞ + L1` 映射

为防止 LLM 在 `1–5` 绝对打分上向中间档坍缩，同时避免单轴极值（如纯繁杂圆锥曲线联立或短小概念陷阱单选）被平均分压扁，复杂度由 4 项 `0/1/2` 可观测特征确定性合成（代码入口：`qsmith/questions/complexity.py`）：

- `h`（`reasoning_depth` 推理深度）：`0` 单步/直套公式；`1` 2–3 步标准转化；`2` 多阶段递进/逆向构造/反证。
- `c`（`calc_load` 运算与讨论负荷）：`0` 定性或口算；`1` 常规代数/联立方程；`2` 含参分类讨论/繁杂联立或多字母运算。
- `s`（`synthesis_span` 综合跨度，由主辅知识点跨章数与小问数确定性算出）：`0` 单小节单点；`1` 同章跨节/2 点结合；`2` 跨章/跨模块融合。
- `o`（`condition_opacity` 表征隐蔽度，锚定可核验转化）：`0` 条件显式直给；`1` 标准表征转译（切线→导数、斜率/面积）；`2` 非显然构造、隐含定义域或临界脱离条件。

令 $S = h + c + s + o \in [0, 8]$，$M = \max(h, c, o)$，`twos` 为四个特征中取 `2` 的个数：

- **`T1`（保底基础）**：$S \le 1$ 且 $M \le 1$
- **`T4`（压轴拔高）**：$S \ge 6$，或（$S \ge 5$ 且 `twos >= 2`）
- **`T3`（综合变式）**：非 `T4`，且（$S \ge 4$ 或 $M = 2$）
- **`T2`（常规通法）**：其余情况（$S \in \{2, 3\}$ 且 $M \le 1$）

`effective_tier` 派生优先级：

1. `manual`（教师显式覆盖）
2. `rubric_ai`（4 项 rubric 完整；若无解析或 `basis='stem_only'` 且来源属于高考/省市重点/联考的 `tail` 压轴题位，则下限上抬至 `T3`）
3. `provenance_prior`（来自权威考试 `source_slot_band`，且非 `source_adapted`）
4. `legacy_mapped`（兼容旧枚举：`easy→1`、`normal/medium→2`、`challenge/hard→3`、`qiangji→4`；**`easy_error` 不强制映射为 `T2`，保留 `unknown`**）
5. `unknown`（未判定）

## 5. 正交多选教学角色

仅保留 5 个正交值（以位掩码存于派生表）：

- `routine`（常规通法）：默认无陷阱、非跨章、非拓展且非实验的基础/常规题。
- `pitfall`（易错辨析）：须满足结构性诱错依据——关联有效 `pitfall` facet、旧值 `easy_error` 或显式确认。
- `synthesis`（综合融合）：跨章主点或多点多问综合（`synthesis_span >= 2`）。
- `novel_extension`（新情境/拓展/强基）：`qiangji` 或强基/竞赛来源或显式标注。
- `experiment`（实验探究，仅物理与 AP 课程使用）：独立承接打点计时器、验证牛二、电学与 AP 实验设计题，避免实验题被错误归入常规/综合。

## 6. 三层知识体系（四门课程统一口径）

| 层级 | 职责 | 权威来源 |
| --- | --- | --- |
| L1 进度层 | 严守“未学不考”边界 | `QuestionCurriculum` + `sub_knowledge`（数学 6 版教材、国内物理人教 2019、AP 2027 CED Units） |
| L2 教研专题透镜 | 高频考法模型、蓝图抓手与去同质 | 捆绑 JSON 静态配方目录（`qsmith/resources/topics/*.v1.json` + 既有 `qsmith/resources/physics/topics/topics_high_school_physics.v1.json`），零业务关联表；运行期预计算进可重建窄表 `question_derived_topics` |
| L3 原子考点层 | 精确查漏、原文引文审计与覆盖判定 | `QuestionKnowledgePoint`（数学 773 点、国内物理能力点、AP 力学 32 点；AP 电磁预留空映射） |

专题透镜支持 `knowledge_point_slugs` / `knowledge_point_codes`（强度 3）、`tags`（强度 3）、`facet_terms`（强度 2）以及仅作冷启动召回的受控 `stem_patterns` / `negative_patterns`（强度 1），并携带 `stage_scope` 与 `is_experiment`。

## 7. 多课程来源画像解析（`qsmith/questions/source_profile.py`）

不改写原始 `Question.source`，从中规则提取 `source_year`、`source_exam_kind`、`source_tier`、`source_item_no`、`source_slot_band`、`source_adapted`、`source_region`：

- 覆盖全部 31 省/自治区/直辖市、全国甲/乙/丙/新课标/新高考卷、期末/期中/月考/联考/一二三模与小规模知名联考别名表（如九省联考、T8、名校协作体、江南十校等），不维护庞大名校白名单。
- 单独标记 `source_adapted`（改编/变式/原创/节选），组标准名校卷时默认降权或过滤。
- **AP Physics C（力学 & 电磁）**：区分 College Board 官方真题（`ap_official` / `national`）、AP Classroom / Practice Exam（`mock_exam` / `provincial`）与教辅教材（`workbook`）。MCQ（1–42）映射 `entry/mid/tail`；**FRQ（1–4）强制保留 `source_slot_band='unknown'`**，因为 2027 CED 按 4 类科学实践区分 FRQ，而非按题号递增难度。

## 8. 可重建派生索引与 CJK-Bigram FTS5（`derived_profile.py` / `fts_search.py`）

- `question_derived_profile`（1:1 宽标量缓存）：绑定 `profile_version` 与 `topic_catalog_digest`。
- `question_derived_topics`（联合主键 `(course_id, topic_id, question_id)`）：支持 `<1ms` 覆盖索引专题计数。
- `question_fts`：使用**普通可重建 FTS5 虚拟表** `CREATE VIRTUAL TABLE IF NOT EXISTS question_fts USING fts5(search_text, tokenize='unicode61')`（以 `rowid = question.id` 对齐）。纯 Python 分词器把连续中文拆为重叠 2-gram，并将 ≥3 字中文查询编译为有序短语 `"AB BC"`，避免 `trigram` 漏掉 2 字核心词（如“导数”“平抛”“动量”）；1 字超短词自动回退 B-Tree 范围 + `LIKE`。
- **只读降级**：`AgentReader`（`mode=ro`, `PRAGMA query_only=ON`）若检测到 `topic_catalog_digest` 不一致或索引缺失，自动回退实时 SQL 计算并在 `capabilities()` 与 `inventory()` 中返回 `derived_index_stale: true`。
- **分享与备份边界**：`question_derived_profile` 与 `question_derived_topics` 纳入完整备份表计数（schema v20），但**不写入**分享包 JSON；分享包导入批 flush 时在同一事务内重建新题派生索引。`question_fts` 影子表不写入备份计数清单，在启动或重建时幂等恢复。

## 9. 共享库存聚合与派生紧凑题卡

- 共享模块 `qsmith/questions/inventory.py` 直接接收 SQLite 连接，供 `GET /api/questions/inventory` 与 `GET /api/agent/inventory` 共用同一套统计口径。
- 派生题卡 `qsmith/questions/question_cards.py` 纯函数输出 `profile="card"`，包含分类、专题、主/辅知识点、每类最多 1 条的简短教学分面、有效复杂度与角色、来源画像、结构指标和精简 `stem_brief`（无冗余 LaTeX 噪音）。

## 10. 已否决方案与原因

| 被否决方案 | 否决原因 |
| --- | --- |
| 主观 `1–5` 绝对难度分 | LLM 向 `3` 分中心坍缩，且混淆“题本身的复杂度”与“学段/校层相对难度” |
| 把 `easy_error` 硬映射为难度 `2` | 易错是教学角色而非简单程度，高难压轴题同样可能是易错题 |
| 把 L2 专题做成 L3 知识点的严格父树 | 滑块木板、传送带、恒成立、比大小等高价值模型横跨多个章节，严格父树无法表达 |
| 在 `questions` 新增持久化 `ai_card_summary` 列 | 破坏单一事实来源，题干修改后易静默过期且膨胀分享包 |
| 引入本地或远程向量 Embedding | 数理同模板题（切线基础题 vs 极值点偏移压轴）余弦相似度极高，区分度差，且破坏离线便携包体积 |
| 维护庞大的全国名校白名单 | 名校列表主观且维护成本高，改为“考试性质 + 统考范围规则推导 + 小受控联考表 + 可选本机短表” |
| 仅使用 SQLite FTS5 `trigram` | 对 2 字高频中文术语（导数/数列/零点/平抛/动量）返回 0 命中，退化为全表 `LIKE` |
| 使用 FTS5 `content='', contentless_delete=1` | Windows Python 3.10 自带 SQLite < 3.43，不支持 `contentless_delete=1`，删除更新会报 `OperationalError` |

## 11. 四阶段演进与状态追踪

| 阶段 | 核心内容 | 状态 | 验收要点 |
| --- | --- | --- | --- |
| Phase 1 | Schema v20、4 课静态专题透镜、复杂度与来源纯逻辑、派生表与 CJK-Bigram FTS5、派生题卡、共享 `/inventory` 与 `AgentReader`/CLI 升级 | `completed` | 已验证：新测试 `15 passed`、11 组回归 `728 passed`（仅跳过 1 条需 Windows 管理员权限的 `symlink` 测试）、治理测试 `20 passed`、`governance.check all --strict` 零问题；契约文档已同步 |
| Phase 2 | 多课程蓝图契约（含数学/国内物理期末与 AP 2027 42 MCQ + 4 FRQ）、分层防归零宽召回、Python MRV/2-opt 全局组合求解器、单次 LLM 题卡仲裁、只读 `POST /api/agent/assemble-candidates` 与前端接线 | `completed` | 按蓝图题型/目标档位分层并从 ID 顺序两端读取紧凑题卡，候选受上限约束；AI 只能在各题位本地解的候选与备选中仲裁一次，返回后再次校验并读取完整题目。测试使用假模型，不触发真实付费调用 |
| Phase 3 | 数学接入 `QuestionTeachingFacet` + 4 项 `0/1/2` 复杂度 rubric（同请求产出），扩展 `scripts/annotation_batches.py` 渐进回填 | `completed` | 数学分类同一次模型请求返回待建议 facets 与完整 rubric；保存端重算复杂度并保护 `manual`。离线 `--write` 共用服务运行锁，写入前创建并复验完整备份；纯逻辑、合成路由、CLI 回填及手动优先级测试覆盖，不声称标注准确率已达标 |
| Phase 4 | 复杂度/角色多选筛选、来源显示、带库存计数的可移除筛选芯片、虚/实线推断标识、双模式双向细目表 UI 与自定义配方保存 | `in_progress` | 复杂度/角色筛选、库存计数、可移除条件芯片、来源/档位证据标识及按课程保存在本机浏览器的 T1–T4 细目表已接入。桌面/375px 浏览器专项仍待完成 |
