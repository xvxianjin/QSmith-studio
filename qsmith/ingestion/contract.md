# qsmith.ingestion 契约

## 导出

共享层公开模块为 `document_requests`、`document_task_store`、`import_classification`、`import_review`、`paper_parse`；完整导出清单以 `.工作区/项目治理/B7/registry/shims.json` 为准。`__init__.py` 只暴露 verifier 注册机制：

- `register_source_review_verifier(verifier)`：由 Word 证据模块在导入时注册，必须可调用，重复注册以最后一次为准。
- `verify_source_review_evidence(*args, **kwargs)`：只把调用转发给已注册实现；未注册时抛出 `RuntimeError`，不得返回伪造的 `ready` 结果。

旧顶层 shim 逐符号 re-export 同名对象并维护 `__all__`；不得复制状态、缓存或实现。

## 请求与重试边界

- `is_retryable_document_http_status` 只对 `408`、`425`、`429` 和 `500..599` 返回真；不是重试授权，调用方仍须执行自己的取消、尝试次数和请求预算。
- `paper_parse.request_pdf_paper_completion` 的 `max_attempts` 仍只接受 `1` 或 `2`；只重试已准备的文本请求，不重做页面抽取。流式/非流式判定、超时、取消检查、用量汇总和失败传播保持迁移前行为。
- `parse_paper_completion` 仍走 `qsmith.ai.ai_json` 的严格完整 JSON 解析；不得用宽松修复补造题目、答案或来源。

## 任务断点

- `DocumentTaskStore` 只在传入的私有根目录内写检查点，使用原子替换、受限状态大小和线程锁；不得把真实数据库、上传目录或正式服务当作默认根目录。
- `DurableDocumentTasks` 的终态来自 `qsmith.task_manager` 的现有常量；不新增任务调度器，不改变已有任务 ID、恢复或清理语义。

## 分类与复核

- `import_classification` 的信任只来自本进程私有评审对象；普通 dict、JSON 往返、外部提交和深拷贝后的不可信值必须丢弃。修复只规范分类字段，不改题干、答案、图片或来源。
- 单题分类和 PDF 拆题可在同一次模型回复中返回 `additional_paths`。只接受当前课程目录中的路径，`knowledge` 可以为空以表示整章或两级课程的主题；去掉与主分类重复的路径后写入 `sub_knowledge`，缺少依据或不在目录中的项不写入，也不为此追加模型调用。
- `import_review` 只产出诊断/建议：`make_source_review_advisory` 将既有复核转为 advisory，不把 `blocking` 状态当作导入许可；`prepare_word_extraction_reviews` / `finalize_word_extraction_reviews` 只维护复核项和 warning 状态，不自动确认题目。
- Word 证据校验只能通过已注册 verifier 进行。共享层不得直接导入 `qsmith.ingestion.word` 或 `image`，也不得在未取得证明时声称来源已核验。

## 依赖方向与导入

- 允许方向：`word` / `image` / `pdf` → `ingestion` 共享层 → `ai` / 任务管理；共享层只保留既有的 `paper_parse` → `pdf_vision_request` 拆卷传输依赖。
- 共享层模块顶层不得导入 `qsmith.ingestion.word`、`qsmith.ingestion.image`、旧 B7/B8 shim、`main`、`agent_api` 或 `scripts`；本批不引入 import 时数据库初始化、服务启动、正式上传读取或模型调用。
- B8 已把 PDF 实现迁入 `qsmith.ingestion.pdf`；`paper_parse` 使用 `qsmith.ingestion.pdf.pdf_vision_request`，旧路径只保留兼容 shim。六个字节冻结模块内部的旧路径例外见 `.工作区/项目治理/B8/freeze.json`。

## 退出条件

B10 验收后，只有同时满足以下条件才可删除旧路径：

1. 生产代码、脚本、测试和发布说明不再导入 `mathbank.<旧共享模块>`；
2. canonical 导出已稳定，且没有调用方依赖 shim 的模块身份；
3. 主 Agent 确认断点恢复、请求重试/取消、分类信任、来源建议、拆卷解析和发布树边界不因删除而变化。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=168 source=AGENTS.md L219 owner=ingestion action=迁 type=契约 -->
### L219 · 契约

- **批量图片上传 (`/api/upload/batch`)**：拖拽上传多张试卷截图，限制 1–20 张、单张 10MB、总计 50MB，使用 Pillow 验证真实图片。

<!-- S5 id=169 source=AGENTS.md L220 owner=ingestion action=迁 type=契约 -->
### L220 · 契约

- **TeX 安全预处理**：只接受单文件 `.tex`（≤5MB），展开无参/单参简单宏，规范 `choices` 结构，锁定 TeX 数学环境（`$...$`、`$$...$$` 等）。

<!-- S5 id=172 source=AGENTS.md L223 owner=ingestion action=迁 type=契约 -->
### L223 · 契约

- **拆卷状态高亮与重置**：拆卷日志仅当前执行步骤显示高亮 (`aria-current="step"`)，进入下一阶段自动转为灰色完成态。提供“一键清除”确认重置操作。

## 模块维护约束

- **导入会话与恢复**：`qsmith.document_task_store` 将原文件及任务检查点原子保存到 `qsmith.paths.DOCUMENT_TASKS_DIR`，单任务JSON上限64MiB；不含密钥，不公开私有恢复字段。服务重启只将未完成任务标为 `interrupted`，不得自动重新请求模型；`POST /api/tasks/{id}/resume` 经原文件、教材及阶段资产绑定复核后，在同一任务ID下显式继续。PDF复用成功页、已完成图位与已接收完整拆题结果；Word复用已接收拆题候选。普通诊断缓存上限仍独立保留，不能把诊断截断当作完整恢复依据。损坏或变化的来源拒绝复用，取消任务不能恢复；过期回收与已有图片可恢复保留策略一致。浏览器独立 `document-import-session.js` 保存导入题卡、校对修改、勾选、原页及任务标识，刷新只读重连、不自动付费，不能复活因编辑而失效的视觉核验；无法唯一对应的续跑题卡保留供核对，不静默覆盖人工编辑。
