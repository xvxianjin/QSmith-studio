# 仓库级边界

本文件承载不归属于单个 `qsmith` 子包的仓库级规则：项目维护目标、技术栈边界和仓库级读写范围。模块内部的契约仍由各模块 `contract.md` 维护。

## 职责

说明仓库作为独立项目的维护边界，以及后端、数据库和文档体系的基本选型。

## 入口

根目录 `README.md` 面向使用者，`AGENTS.md` 面向代理和维护者；本文件是从根规范迁出的仓库级契约。

## 依赖

无运行时依赖；内容以仓库实际结构、`qsmith/paths.py` 和发布清单为准。

## 验证

由治理检查覆盖文档链接和仓库边界；命令与退出码见[治理检查用法](governance.md)，本文件不复制命令。

## S5 迁移契约（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=3 source=AGENTS.md L5 owner=repo:docs action=迁 type=契约 -->
### L5 · 契约

- 本仓库作为用户自己的独立项目维护，面向用户自己的代码库与发布目标；不以给上游提交 PR 为开发目标，不自动向上游推送、提交 PR 或同步。保留原许可证与必要署名，提交、推送和发布继续遵守用户授权边界。

<!-- S5 id=17 source=AGENTS.md L25 owner=repo:docs action=迁 type=契约 -->
### L25 · 契约

- **后端**：Python + FastAPI。

<!-- S5 id=19 source=AGENTS.md L27 owner=repo:docs action=迁 type=契约 -->
### L27 · 契约

- **数据库**：SQLite + SQLAlchemy（轻量级，数据存储在本地 `.db` 文件中）。
