# 模块职责与分包

## 当前结构

`main.py` 是 `uvicorn main:app` 的兼容入口。业务实现集中在 `qsmith/`，顶层只保留 `__init__.py`（版本与稳定常量）和 `paths.py`（路径单一来源）；其余能力按域放在子包中。

| 位置 | 职责 | 规范入口 |
|---|---|---|
| `main.py` | FastAPI 兼容入口 | 根 `AGENTS.md` |
| `qsmith/app/` | 应用装配与 Agent 路由 | [README](../../qsmith/app/README.md) |
| `qsmith/runtime/` | 启动、任务、超时、运行组件、健康检查 | [README](../../qsmith/runtime/README.md) · [contract](../../qsmith/runtime/contract.md) |
| `qsmith/storage/` | ORM、迁移、备份、资产安全、外置存储 | [README](../../qsmith/storage/README.md) · [contract](../../qsmith/storage/contract.md) |
| `qsmith/curriculum/` | 课程身份、教材目录、知识点 | [README](../../qsmith/curriculum/README.md) · [contract](../../qsmith/curriculum/contract.md) |
| `qsmith/questions/` | 题目、检索、关系、Agent 只读服务 | [README](../../qsmith/questions/README.md) · [contract](../../qsmith/questions/contract.md) |
| `qsmith/ingestion/` | 导入共享流程与会话 | [README](../../qsmith/ingestion/README.md) · [contract](../../qsmith/ingestion/contract.md) |
| `qsmith/ingestion/pdf/` | PDF 解析、页识图与配图 | [README](../../qsmith/ingestion/pdf/README.md) · [contract](../../qsmith/ingestion/pdf/contract.md) |
| `qsmith/ingestion/word/` | Word 提取、OMML/MathType 与公式锁 | [README](../../qsmith/ingestion/word/README.md) · [contract](../../qsmith/ingestion/word/contract.md) |
| `qsmith/ingestion/image/` | 单题识图、裁图与 TikZ 核验 | [README](../../qsmith/ingestion/image/README.md) · [contract](../../qsmith/ingestion/image/contract.md) |
| `qsmith/papers/` | 组卷、试卷记录与卷面结构 | [README](../../qsmith/papers/README.md) · [contract](../../qsmith/papers/contract.md) |
| `qsmith/rendering/` | 公式预览、图片布局、LaTeX/PDF/Word 导出 | [README](../../qsmith/rendering/README.md) · [contract](../../qsmith/rendering/contract.md) |
| `qsmith/exchange/` | JSON 同步、分享包、来源声明 | [README](../../qsmith/exchange/README.md) · [contract](../../qsmith/exchange/contract.md) |
| `qsmith/ai/` | 供应商、提示、分类、OCR 与解题 | [README](../../qsmith/ai/README.md) · [contract](../../qsmith/ai/contract.md) |
| `qsmith/resources/` | 课程、教材、物理目录与知识点数据 | [curriculum README](../../qsmith/curriculum/README.md) |

外围目录：

| 位置 | 职责 | 规范入口 |
|---|---|---|
| `static/` | 主页面、离线样式和按顺序加载的经典脚本 | [README](../../static/README.md) |
| `scripts/` | 检索、备份、恢复、迁移、构建和治理检查等薄 CLI | [README](../../scripts/README.md) |
| `templates/` | LaTeX 试卷模板与 exam-zh 宏包库 | [rendering README](../../qsmith/rendering/README.md) |
| `docs/` | 用户文档、架构文档和 AI 取题指南 | [文档入口](../user/index.md) |
| `tests/` | Pytest 测试、浏览器支持脚本与固定 fixtures | 根 `AGENTS.md` 的验证边界 |

## 依赖与文档规则

依赖只能从入口和装配层流向领域层，禁止领域包反向导入 `main`、`scripts.*` 或 `qsmith.app`；具体判定见[依赖方向与反向禁止](dependencies.md)。

每个 Python 包必须有 README 的**职责、入口、依赖、验证**四节；包内有三个及以上 Python 模块时还要有 `contract.md`。模块的接口、参数、配置和验证命令写在 README 或 contract 中，根 `AGENTS.md` 只保留指针和跨模块边界。规划中的目录只报 `planned-gap`，不会自动创建空包。

## 仓库根与运行数据

| 位置 | 用途 |
|---|---|
| `data_backup/archive/` | 历史迁移与数据库归档 |
| `data_backup/snapshots/` | 经验证的完整恢复归档 |
| `data_backup/schema_snapshots/` | 独立迁移前快照及 SHA-256 |
| `data_backup/questions_backup.json` | 题目 JSON 同步导出，不是完整备份 |
| `data_backup/questions_library.md` | AI 只读题库，已过滤解答 |
| `static/uploads/` | 未被引用的图片进入可恢复保留区 |
| `.system_generated/` | 本机来源记录、外置存储索引与接收文档记录，Git 忽略 |
| `venv/` | 本机 Python 环境，Git 忽略 |
| `math_question_bank.db` | 本地 SQLite 数据库；保留根目录位置以兼容旧版 |
| `scripts/search_questions.py`、`backup.py`、`restore.py` | 检索、完整备份与恢复 |
| `scripts/migrate_fillin.py`、`migrate_choice_parentheses.py` | 填空与选择题的定向数据清洗 |
| `scripts/build_release.py` | 源码专用 Release 构建器，不进入便携包 |
| `启动题库系统.bat`、`启动题库系统.command` | Windows、macOS 一键启动器 |
| `requirements.txt`、`requirements-dev.txt`、`.env.example` | 运行依赖、开发依赖与环境变量模板 |

路径、版本和资源的事实来源见[单一来源](sources-of-truth.md)；本页不复制具体参数或测试命令。
