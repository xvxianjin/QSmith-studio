# qsmith.curriculum 契约

## 导出

本包的公开模块是 `courses`、`curriculums`、`course_curriculum`、`course_api`、`knowledge_points`、`physics_curriculums`、`physics_groups` 和 `sub_knowledge`。包 `__init__.py` 不集中重导出这些模块，调用方应使用完整模块路径，避免把可选依赖带进每次 import。

每个模块的完整导出清单以 `.工作区/项目治理/B3/registry/shims.json` 为准；旧顶层路径的 shim 必须逐符号 re-export 同名对象，并维护 `__all__`。shim 不得复制状态、缓存或实现。

## 资源边界

- 课程和目录资源仍只位于 `qsmith/resources/`。`COURSES_FILE`、`CURRICULUMS_DIR`、`PHYSICS_CURRICULUMS_DIR` 和知识点资源路径不因 B3 移动而改变。
- 本包只读取和校验资源。资源文件的增删改属于独立的数据变更，不能靠移动 Python 模块完成。
- 不建立 `qsmith/curriculum/resources/` 或第二套教材目录；发布清单和外部脚本继续按 `qsmith/resources/...` 引用。
- 课程 `revision` 是捆绑资源内容的摘要，不表示本机自定义教材版本。课程范围校验必须同时核对 `subject`、`course_id`、`curriculum_id` 和 `revision`。

## 行为约束

- `/api/courses` 只返回课程发现信息；`/api/courses/{course_id}` 只读取课程；目录端点只返回已核验的捆绑目录；`/api/courses/resolve` 不修改当前课程、数据库或本机元数据。
- 未开放课程返回 409，未知课程返回 400；跨课程目录、教材位置和知识点路径不能互相借用。
- 数学仍只从六套 `curriculums/{A,B,H,N,S,X}.json` 读取，不复制第二套数学目录。
- 物理省份组严格校验 31 个省份代码、跨组省份唯一性、`official` / `provisional` / `pending` 三态和来源类型；`pending` 组不能作为题目教材映射入口。
- `knowledge_points.seed_catalog` 只做幂等播种，不覆盖用户目录，也不在启动时猜测题目标注；题目主／辅知识点和旧小节关系分别保存。
- `sub_knowledge` 的单值小节是教材定位入口，旧 `question_sub_knowledge` 关系只保留为历史证据；读取和写入都不能把两者混为同一筛选条件。

## 导入与兼容

- 生产代码、脚本和测试使用 `qsmith.curriculum.<module>`。
- 旧路径 `mathbank.<module>` 在 B10 前保留兼容 shim；shim 导入后必须与 canonical 模块是同一个 `sys.modules` 对象。
- 本包模块不得在 import 时导入 `main`、启动 uvicorn、创建正式数据库或读取当前工作目录。
- 资源路径失败应抛出明确的校验错误，不能静默退回空目录、猜测其他教材或改写数据库。

## 退出条件

B10 验收后，只有同时满足以下条件才可删除旧路径：

1. 全仓生产代码、脚本、测试和发布说明不再导入旧路径；
2. canonical 模块的导出符号已经稳定，且没有调用方依赖 shim 的模块身份；
3. 主 Agent 确认发布树、资源路径和隐私边界不因删除而变化。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=4 source=AGENTS.md L6 owner=curriculum action=迁 type=契约 -->
### L6 · 契约

- `qsmith/resources/courses.json` 维护学科与课程稳定身份；`qsmith.courses` 以完整 `subject/course_id/curriculum_id/revision` 校验范围。六套数学教材名称与内容仍只从 `curriculums.py` 及其 JSON 资源读取，不复制第二套数学目录。revision 是捆绑资源内容摘要，进程内固定；不表示本机自定义教材版本。

<!-- S5 id=7 source=AGENTS.md L9 owner=curriculum action=迁 type=契约 -->
### L9 · 契约

- 物理分类、拆题与解答提示词已按课程目录接线；`tests/fixtures/physics_engineering_sample.json` 只证明 120 题工程样本的结构、公式、图表、分问、单位和课程路径可保存，不证明真实模型精度。分类 precision/recall、主知识点 F1 必须在独立留出集上实际调用所配模型并记录版本、数据集和失败样本后才能声明；未配置凭据或未执行真实调用时保持“未验证”，不得用单元测试、模拟回包或工程样本冒充已达 95%/90%/0.90 门槛。

<!-- S5 id=396 source=AGENTS.md L460 owner=curriculum action=迁 type=契约 -->
### L460 · 契约

- **单题教材分类与题型确认边界**：`POST /api/ai/classify` 返回推荐学段、章节、单值 `knowledge`、粗粒度 `question_form` 及直接可用的独立 `knowledge_points`。非空 `knowledge` 必须精确属于当前版本、学段和章节的真实小节；空值表示整章待细分。单题与导入共用`normalize_import_classifications`恢复唯一对应的目录名称/既有册名别称；已确定册章但小节无效时保留整章定位并返回分类核对信息，不因可选小节丢掉有效知识点。未知或多义册章仍须人工处理，不能猜测跨章归属。后端硬规则优先：题干出现 `\begin{choices}` 判为 `choice`，出现 `\fillin` 判为 `fill_in_blank`；其余才采用 AI 的 `choice` / `fill_in_blank` / `detailed_answer` / `unknown` 建议。AI 严禁区分单选与多选；前端收到 `choice` 时必须由用户手动确认 `single_choice` 或 `multi_choice` 后才能保存，`unknown` 保留当前题型，禁止用缺失或未知值默认覆盖为解答题。

## 模块维护约束

- `GET /api/courses`、`GET /api/courses/{course_id}` 只发现课程；`GET /api/courses/{course_id}/curriculums/{curriculum_id}` 只读取已核验的捆绑目录，返回的 `writable` 来自课程能力，表示该课程可写入，不表示目录本身可编辑；`POST /api/courses/resolve` 只返回经过完整 `subject/course_id/curriculum_id/revision` 校验的捆绑目录快照，不修改当前课程、数据库或本机元数据。四门课程均为 `available`，物理录入、导入、AI、组卷和分享已接线；“课程可写”不等于可跨课程改写数学数据或绕过课程归属校验。`qsmith/resources/physics/ap_c_mechanics.json` 与 `ap_c_em.json` 已按 2027 年官方 CED 核验力学 7 单元/电磁学 6 单元及 42 道选择题+4 道自由作答题结构；考试配置同时记录 2027 年、允许计算器、3 类科学实践（10 项技能）与 4 类 FRQ 能力。国内高中物理按省份组组织：国内物理教材统一使用人教版（2019）六册正式目录 `cn_physics_renjiao_2019`（6 册、125 个小节，含六册 ISBN），版本间差异不单独建目录；省份组聚合目录 `cn_physics_core` 仍为 `pending`，不能作为题目教材映射入口。省份组只按考试方案与课标划分，同一考试方案的省份归为一组，不按 31 省重复建目录；组以命题主体（自主命题、联合命题、自治区统一命题）和物理卷面结构（时长、满分、题型、题量、分值、实验要求）为最小单位，不按省份或语数英全国 I/II 卷种划分；结构相同但命题主体不同的组不得合并，可共享 `exam_profile_id`。2027 年西藏、新疆均首次实施“3+1+2”并由自治区统一命题；物理作为选考科目不随语数英全国卷统一命题，其余省份仍需逐省核验自主/联合命题。课标基线固定为《普通高中物理课程标准日常修订版（2017年版2025年修订）》。`qsmith/resources/physics/groups/cn_physics_groups.json` 为 schema 2，已录入 4 个最新基线组（西北联合卷、东北联合卷、山东卷、上海卷，覆盖 10 省）；`provisional` 组记录最新公开卷面结构，`official` 组要求考试院或教育行政部门来源，`pending` 组不得提前声明资源；其余省份仍待逐省核验。当前每组的时长、满分与题型题量记录在 `source.document` 来源文本中，尚未拆成逐项结构化 `exam_profile`；该拆分属于 M0 深化项，未完成前不得把省份组当作可自动校验的卷面结构模板。`qsmith.physics_groups` 严格校验 31 个省份代码、跨组省份唯一性、三态边界、教材/考试引用与来源类型；不把未指定的省份高考方案伪装为完成的目录。
