# qsmith.app.routes

B10 从根 `main.py` 拆出的 FastAPI 领域路由。每个模块只定义 `APIRouter` 与处理函数；启动状态、共享依赖和辅助函数通过 `sys.modules["qsmith.app"]` 延迟绑定为 `_core`，避免反向导入组合根。

## 职责

| 模块 | 路由范围 |
| --- | --- |
| `runtime.py` | 健康检查、版本、设置、心跳、静态入口与关闭 |
| `curriculum.py` | 课程、教材、知识点只读接口 |
| `questions.py` | 题目 CRUD、统计、查重、关联与小节 |
| `ingestion.py` | 上传、OCR/图片生命周期、PDF/Word/TeX/Markdown 导入与任务 |
| `papers.py` | 组卷、试卷记录与选题 |
| `rendering.py` | 试卷预览、TeX/PDF/Word 导出与 Pandoc |
| `ai.py` | AI 分类、解答、OCR 与 TikZ |
| `exchange.py` | 题库分享、导入导出、只读 Agent 与来源 |

## 入口

- 各模块导出 `router: APIRouter` 与处理函数 `__all__`。
- `qsmith.app` 在启动装配时按固定顺序 `include_router` 并 re-export 处理函数。
- 不提供独立的 `uvicorn` 入口；兼容入口仍是 `main:app`。

## 依赖

- 仅顶层依赖 FastAPI、标准库及既有领域模块；`_core` 是本包对组合根的延迟引用，不是模块级导入。
- 不反向依赖 `qsmith.app`、根 `main.py`、`scripts` 或真实服务。
- 处理函数只编排既有领域能力，不新增持久化路径、凭据或网络默认值。

## 验证

```text
python -m pytest tests/test_architecture.py tests/test_api.py -q
python -m pytest -q
python -m scripts.governance.check boundaries --strict
```

路由表的路径与方法属于兼容契约；新增或移动端点须同步更新发布清单和架构守卫。完整证据见 `.工作区/项目治理/B10/`。
