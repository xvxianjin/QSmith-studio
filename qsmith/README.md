# qsmith 包

`qsmith/` 是后端领域能力的唯一实现目录；`main.py` 只保留 `uvicorn main:app` 启动入口，不重新承载业务实现。

当前应用版本为 `4.0.1`（`qsmith.__version__`），桌面宿主版本独立维护（当前 `1.0.0`）。产品标识统一使用 QSmith；改名前的旧数据库、旧备份、旧分享包、旧浏览器 localStorage 与旧环境变量不自动读取或迁移，详见 [contract.md](contract.md#命名与数据断代)。

## 职责

- `paths.py`：项目根、数据库、上传、备份、资源和外置存储路径的唯一锚点。
- `__init__.py`：仓库版本号和稳定常量；不导入重量级业务模块。
- `app/`：应用装配与 Agent 路由；`app/routes/` 放 HTTP 端点。
- `runtime/`：AI 等待策略、就绪诊断、Pandoc 生命周期、后台任务、更新源、环境变量读取与 Windows 文件锁。
- `storage/`：ORM、schema 迁移、完整备份、资产安全、题目图片引用和外置存储。
- `curriculum/`：课程注册、教材目录、知识点路径和物理省份组校验。
- `questions/`：题目领域模型、检索、关系、内容锁和 Agent 只读服务。
- `ingestion/`：导入共享流程；`pdf/`、`word/`、`image/` 分别处理对应来源。
- `papers/`：组卷、试卷记录、卷面结构和 AI 选题。
- `rendering/`：公式预览、图片布局、LaTeX/PDF 与 Word 导出。
- `exchange/`：JSON 同步、分享包、后台库迁移和来源声明。
- `ai/`：供应商解析、AI HTTP、结构化输出、提示词和分类。
- `resources/`：课程、教材、物理目录和知识点等捆绑数据，不由运行时代码改写。

业务代码、脚本和测试直接从对应子包导入模块，例如 `from qsmith.runtime.update_source import get_update_source`。

## 入口

| 需求 | 入口 |
| --- | --- |
| 路径 | `qsmith.paths` |
| 版本 | `qsmith.__version__` |
| 应用装配 | `qsmith.app` |
| 运行时策略与任务 | `qsmith.runtime` |
| 数据库、迁移、备份 | `qsmith.storage` |
| 课程与教材 | `qsmith.curriculum` |
| 题目领域模型 | `qsmith.questions` |
| PDF/Word/图片解析 | `qsmith.ingestion` |
| 试卷选择与结构 | `qsmith.papers` |
| 题目渲染与版面 | `qsmith.rendering` |
| 同步与分享 | `qsmith.exchange` |
| AI 供应商与解析 | `qsmith.ai` |

## 依赖

- 依赖方向是 `main.py → qsmith.app → 领域包 → paths`；领域包不导入 `main`，也不反向导入 API 路由或 `scripts.*`。
- 持久化路径只能来自 `qsmith.paths`；禁止读取当前工作目录或用模块文件位置推导数据目录。
- `storage` 可以依赖 `runtime` 的纯策略常量；`runtime.health` 只读取 `storage.db_migrations.LATEST_SCHEMA_VERSION`，不打开数据库。
- 包之间共享数据时传值或传 ORM 对象，不建立第二套全局状态。

## 验证

模块和包级规则由 `scripts/governance/` 检查：

```text
python -m scripts.governance.check all
python -m scripts.governance.check boundaries
python -m scripts.governance.check readmes
```

代码测试必须在独立源码副本执行，不能在工作树根 import `main` 或触发正式 `init_db`。各包的专项测试命令见对应 `README.md`。

## 文档导航

- 各包：`<包>/README.md` 与 `<包>/contract.md`
- 导入方向、数据路径和测试隔离：`contract.md`
- 根 `README.md`：项目介绍、最短启动和用户文档入口
