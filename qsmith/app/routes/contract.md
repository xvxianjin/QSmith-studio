# qsmith.app.routes 契约

## 导出

每个模块公开一个 `router`，并在 `__all__` 中列出该模块的 HTTP 处理函数。`qsmith.app` 按 `runtime → curriculum → questions → ingestion → papers → rendering → ai → exchange` 顺序装配；`qsmith.app.<handler>` 的 re-export 与 router 中的处理函数是同一对象。路由表的路径、方法和注册顺序是 `uvicorn main:app` 的兼容契约，不得净删除。

## 设置模型列表端点

- `GET /api/settings/provider-models/{provider_code}` 只接受 `magpie`、`deepseek`、`siliconflow`、`bailian`、`zhongzhan_gpt`、`zhongzhan_claude`，base_url 和可选 api_key 只从服务端 `.env`/环境读取。请求 `{base}/models` 时若有 key 才带 Bearer，超时 5 秒，显式绕过代理；成功且模型列表非空才返回 `configured=true`，其余情况统一返回 `configured=false` 与空列表。
- `POST /api/settings/provider-models/{provider_code}` 供设置页读取尚未保存的模型列表，接收可选的 `api_key`、`api_base_url` 表单字段。请求只用于本次模型发现，不写 `.env`、数据库或全局配置。传入的 Key 含掩码时回退到服务端已保存值；显式中转站 Base URL 没有 Key 时允许尝试无鉴权 `/models`，方便本机代理。其余成功条件、超时、代理与返回格式同 GET。

## 公式裁图识别

`POST /api/ocr` 接收可选表单字段 `formula_only: bool=False` 与 `options_only: bool=False`。`formula_only=true` 时保留上传裁图范围，复用图片内容与大小校验、所选 OCR 供应商及 `PDF_OCR_SEMAPHORE`，只发起一次公式转写请求。独立提示词为 `qsmith.ai.prompts_business.FORMULA_ONLY_OCR_PROMPT`。成功返回 `status`、`latex`、`confidence`、`provider`，其中 `latex` 去除完整代码围栏及单层外部数学定界符，保留公式内部命令。空结果和截断结果按识别失败处理。该模式跳过配图提取、视觉复核和绘图，成功或失败均清理临时裁图，响应不包含题目图片路径。`options_only=true` 只用于已有选择题的选项重识别，仍走单题图文协议和配图处理，但提示词只转录可见选项；响应 `latex` 必须且只能保留一个 `\begin{choices}...\end{choices}` 环境，否则返回识别失败。单题 OCR（含整题和选项重识别）在视觉复核前会用本次源图中的连通墨迹把 `choices` 内的图框吸附到对应选项的图形边界，排除 `(A)/(B)` 等选项编号并保留坐标轴、曲线和轴标签；题干外的配图不改。缺省或 `false` 继续使用原单题图文流程。专项测试位于 `tests/test_formula_only_ocr.py`、`tests/test_multimodal_ai.py`、`tests/test_single_ocr_illustrations.py` 与 `tests/test_pdf_manual_crop_target_frontend.py`。

## 依赖

- 允许：标准库、FastAPI、`qsmith.storage`/`runtime`/`questions`/`ingestion`/`rendering`/`ai`/`exchange` 等既有领域包。
- 禁止：顶层 `import qsmith.app`、`import main`、`import scripts`、启动服务或创建正式数据库。共享对象只能通过 `_core = sys.modules["qsmith.app"]` 延迟取得；该模块在装配末尾才导入本包，因此导入时组合根已完成定义。
- route 模块之间不得形成新的导入环；跨领域调用走 `_core` 或既有领域 API。

## 退出条件

B10 验收后，只有同时满足以下条件才可调整本目录：

1. 路由表路径/方法 diff 无净删除，关键端点请求/响应契约不变；
2. 隔离副本全量 pytest 无候选独有确定性失败，结构守卫/发布/隐私检查通过；
3. `boundaries --strict` 无新增 high，`check all` 无 error；
4. 主 Agent 确认 `main.py` 兼容壳、lifespan、middleware、`IS_TESTING` 与静态服务语义不变。
