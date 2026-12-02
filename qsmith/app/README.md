# qsmith.app

B10 拆分后的 FastAPI 组合根。根目录 `main.py` 只保留 `from qsmith.app import app` 兼容入口；业务路由按领域移入 `qsmith/app/routes/`。

## 职责

- 完成启动预检、`.env` 加载与 `IS_TESTING` 守卫，再导入策略模块。
- 创建 `app`、lifespan、middleware、CORS 与静态文件挂载。
- 聚合 `qsmith.app.routes` 的 8 个领域 router，并保留原顶层函数/常量的 re-export 兼容。
- 不新增业务规则；路由实现位于对应领域 router。

## 入口

- 兼容入口：`main.py` 的 `app`。
- 直接入口：`from qsmith.app import app`。
- 路由器：`qsmith.app.routes.{runtime,curriculum,questions,ingestion,papers,rendering,ai,exchange}`。
- 启动方式：`uvicorn main:app` 或 `uvicorn qsmith.app:app`。

## 依赖

- 依赖 FastAPI、SQLAlchemy、`qsmith.storage`、`qsmith.runtime` 及既有领域包。
- 导入方向为 `qsmith.app → qsmith.app.routes`；route 模块只在 `sys.modules` 中延迟取得本模块，不顶层反向导入，保持依赖图无环。
- 不在 import 时启动监听、创建正式库或写正式数据；测试/隔离副本使用独立数据路径。

## 验证

在隔离源码副本中运行：

```text
python -m pytest tests/test_architecture.py tests/test_api.py tests/test_export_preflight.py -q
python -m pytest -q
python -m scripts.governance.check boundaries --strict
```

并核对 `app.routes` 路由表路径/方法无净删除、`/healthz` schema 17、`/api/version` 3.1.0 与静态服务；完整证据见 `.工作区/项目治理/B10/`。
