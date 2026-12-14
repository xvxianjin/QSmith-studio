# QSmith Studio 架构文档

本目录说明系统边界、模块位置和跨模块约束，面向要改代码、搬迁模块或做发布检查的维护者。使用说明见[用户文档](../user/index.md)。

## 先看哪里

- 当前模块放在哪、每包规范在哪：[模块职责与分包](modules.md)。
- 前端 12 个经典脚本负责什么、按什么顺序加载：[前端脚本职责与加载顺序](frontend.md)。
- 哪些依赖方向禁止、循环怎么判：[依赖方向与反向禁止](dependencies.md)。
- 路径、版本、课程资源以谁为准：[单一来源](sources-of-truth.md)。
- 哪些文件能进 Git、哪些能进便携包：[发布与隐私边界](release-privacy.md)。
- 治理检查怎么跑、输出怎么读：[治理检查用法](governance.md)。
- 优化路线与当前实施批次：[工作流优化第一阶段计划](../superpowers/plans/2026-12-12-workflow-optimization-phase1.md)。

## 与 AGENTS.md 的分工

根目录 [`AGENTS.md`](../../AGENTS.md) 只保留跨模块边界：隐私与发布授权、路径与数据安全、跨模块依赖、按需读取顺序和模块文档指针。

模块内部的接口、字段、参数、配置和验证命令，由对应 `qsmith/<模块>/README.md` 或 `contract.md` 承载；同一规则只在一个文件里写完整定义。本目录只做结构地图和指针，不另写一套模块规范。

## 当前状态

B1–B12 的模块搬迁已经完成：

- `main.py` 只保留 `uvicorn main:app` 兼容入口。
- 业务实现位于 `qsmith/` 的领域包；顶层只保留 `__init__.py` 和 `paths.py`。
- 前端是 `static/` 下按顺序加载的经典脚本，不引入构建链。
- 运维、迁移、检索和发布工具在 `scripts/`，只调用 `qsmith` 的公开能力。

各包的四节 README、`contract.md` 和跨包依赖边界由治理检查持续核对；检查命令与退出码见[治理检查用法](governance.md)。
