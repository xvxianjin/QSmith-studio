# QSmith 工作流优化第一阶段实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把工作台从“展示统计”提升为“告诉用户下一步做什么”，并建立后续导入、质量状态和组卷交付优化的长期路线。

**Architecture:** 复用现有统计、题库、导入和导出边界。阶段性结果优先通过兼容响应字段、持久化预检报告和前端分域状态提供，不新增数据库表。AI 请求记录只保留安全元数据，默认使用有界内存存储。

**Tech Stack:** FastAPI、SQLAlchemy、原生 JavaScript、现有 CSS 变量、Pytest、Node `--check`。

**Spec:** 本文的“优化路线图”和第一阶段任务。

## Global Constraints

- 保持 `main.py → qsmith.app → 领域包 → paths` 的依赖方向。
- 统计接口必须按当前 `course_id` 查询，不读取或修改真实题库之外的数据。
- 前端继续使用当前经典脚本加载方式，不引入构建链、`package.json` 或 ES module。
- Python 和 JavaScript 保持 LF。
- 前端脚本修改后逐文件执行 `node --check`。
- 测试使用合成数据，不调用外部 AI，不读取真实密钥。
- 不修改数据库 schema，不改变既有题目保存、导入和导出协议。
- 不在本计划中提交、推送、修改版本号或打包发布。

## Review Focus

- 当前课程为空题库时，工作台仍显示可执行的首次操作。
- 题目只有正文但没有答案时，应进入待整理任务。
- 题目有答案但缺教材目录时，应进入待整理任务。
- 待办任务数量不能小于零，不能超过当前课程题目总数。
- 前端统计接口旧响应缺少新字段时，页面仍能显示并提供可执行入口。

## 长期优化路线

### 阶段一：工作台行动化

- 增加待整理、待复核、可组卷三个任务卡。
- 统计接口返回缺答案、缺教材位置和可组卷数量。
- 每个任务卡提供明确入口和当前课程范围。
- 统一空题库、接口失败和正常数据的工作台状态。

### 阶段二：导入任务收敛

- 将 PDF、Word、图片导入统一呈现为上传、识别、核对、入库四个用户阶段。
- 内部保留工程、草稿、片段和断点对象，界面统一称为导入任务。
- 为长任务统一显示阶段、进度、失败项、可继续动作和人工核对数量。

### 阶段三：题目质量摘要

- 为每道题展示正文、公式、配图、答案、分类、来源和入库状态。
- 统一显示“可直接使用”“建议复核”“禁止入库”三个结果。
- 继续保留当前详细证据、原页截图、哈希和失败原因。

### 阶段四：AI 请求与任务协议

- 统一记录 `request_id`、任务类型、供应商、模型、输入摘要、耗时、重试和结果状态。
- 统一取消、重试、未知结果、缓存和费用统计。
- 将 PDF、Word、OCR、分类、解题和绘图接入同一内部请求记录。

### 阶段五：组卷交付质量门

- 导出前集中检查题号、内容、公式、配图、分类、分值、页面溢出和字体缺失。
- 将分散的预检结果转换为一份教师可读的交付报告。
- 将“可导出”和“建议人工检查”明确区分。

### 阶段六：前端状态收敛

- 在现有经典脚本体系内建立 `QSmithState` 分域状态对象。
- 统一课程、工作区、编辑器、导入、组卷、任务和设置状态。
- 待状态边界稳定后，再拆分 `editor.js`、`import.js` 和 `paper.js`。

---

### Task 1: 增加课程统计字段

**Files:**
- Modify: `qsmith/app/routes/questions.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: 现有 `GET /api/stats` 的 `course_id` 和 `curriculum_id`。
- Produces: `missing_answer_count`、`uncategorized_count`、`ready_for_paper_count`。

- [x] **Step 1: 写统计接口回归测试**
- [x] **Step 2: 运行测试确认新字段缺失**
- [x] **Step 3: 在 `/api/stats` 增加三个按课程统计的字段**
- [x] **Step 4: 运行接口测试和治理检查**

### Task 2: 增加工作台待办面板

**Files:**
- Modify: `static/index.html`
- Modify: `static/js/dashboard.js`
- Modify: `static/css/app.css`
- Test: `tests/test_frontend_usability.py`

**Interfaces:**
- Consumes: `/api/stats` 新增字段和现有 `selectWorkspace`。
- Produces: `dashboardActionList`、`renderActions` 和三个可执行任务入口。

- [x] **Step 1: 写前端静态行为回归测试**
- [x] **Step 2: 增加待办面板和空状态**
- [x] **Step 3: 增加统计渲染与工作区跳转**
- [x] **Step 4: 增加响应式与深色模式样式**
- [x] **Step 5: 执行 Node 语法检查和前端专项测试**

### Task 3: 统一文档入口

**Files:**
- Modify: `docs/architecture/index.md`
- Modify: `qsmith/README.md`

- [x] **Step 1: 链接优化计划**
- [x] **Step 2: 修正文档中兼容 shim 状态表述不一致**
- [x] **Step 3: 运行治理文档检查**

### Task 4: 接入题目质量摘要

**Files:**
- Add: `qsmith/questions/quality.py`
- Modify: `qsmith/storage/database.py`
- Modify: `static/js/editor.js`
- Test: `tests/test_api.py`

- [x] **Step 1: 建立统一质量摘要函数**
- [x] **Step 2: 在题目详情和摘要响应中返回质量结果**
- [x] **Step 3: 在题库卡片显示三种质量状态**
- [x] **Step 4: 增加接口回归测试**

### Task 5: 收敛长任务阶段协议

**Files:**
- Modify: `qsmith/runtime/task_manager.py`
- Test: `tests/test_task_manager.py`

- [x] **Step 1: 统一阶段、阶段文案、人工核对数和可继续状态**
- [x] **Step 2: 保持旧状态字段和终态兼容**
- [x] **Step 3: 增加阶段快照测试**

### Task 6: 建立前端分域状态

**Files:**
- Modify: `static/js/api.js`
- Modify: `static/js/dashboard.js`
- Modify: `static/js/workspace.js`

- [x] **Step 1: 建立 `QSmithState` 订阅与更新接口**
- [x] **Step 2: 接入课程、工作区和工作台状态**
- [x] **Step 3: 保持经典脚本加载方式**

### Task 7: 组卷导出质量门

**Files:**
- Modify: `qsmith/rendering/export_preflight.py`
- Test: `tests/test_export_preflight.py`

- [x] **Step 1: 在既有预检报告中加入题目质量门**
- [x] **Step 2: 区分可导出、建议复核和禁止入库**
- [x] **Step 3: 保持图片缺失时的 fail-closed 行为**

### Task 8: AI 请求安全记录

**Files:**
- Add: `qsmith/ai/request_records.py`
- Modify: `qsmith/ai/ai_http.py`
- Modify: `qsmith/ai/README.md`
- Test: `tests/test_ai_http.py`

- [x] **Step 1: 记录请求 ID、供应商、模型、状态和安全用量摘要**
- [x] **Step 2: 错误路径也关闭请求记录**
- [x] **Step 3: 限制记录数量并避免保存题文、提示词和密钥**
- [x] **Step 4: 增加 HTTP 传输回归测试**

## 验收标准

- `/api/stats` 对空库、缺答案、缺分类和完整题目返回正确计数。
- 工作台能显示三个待办任务，并能跳转到已有工作区。
- 旧版统计响应缺少新字段时，前端不抛异常。
- `node --check static/js/dashboard.js` 通过。
- `python -m scripts.governance.check all` 通过。
- 实际 diff 只包含本计划范围内的文档、统计接口、工作台和测试。

## 当前进度

- 工作台、题目质量、任务阶段、导出质量门、AI 请求记录和前端分域状态已完成第一轮实现。
- 导入任务的四阶段展示已复用现有任务状态字段，PDF、Word、图片导入的独立 UI 收口仍属于后续迭代。
- `pytest` 运行环境使用仓库内 `venv`，系统 Python 未安装 pytest。
- 当前已完成专项验证。完整回归、Node 全量语法检查、治理检查和实际差异审阅在交付前执行。
