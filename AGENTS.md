# AGENTS.md — QSmith Studio 维护规则

面向贡献者和 AI 代理。先按任务范围阅读模块文档，再做局部修改。本文只维护跨模块约束；模块接口、参数和验证步骤以对应 README 与 contract 为准。

## 文档入口

| 范围 | 现行规范 |
|---|---|
| 包根、版本、路径 | [qsmith/README.md](qsmith/README.md) · [qsmith/contract.md](qsmith/contract.md) |
| 运行时、任务、超时 | [qsmith/runtime/README.md](qsmith/runtime/README.md) · [contract](qsmith/runtime/contract.md) |
| 存储、迁移、资产、外置卷 | [qsmith/storage/README.md](qsmith/storage/README.md) · [contract](qsmith/storage/contract.md) |
| 课程、教材、知识点 | [qsmith/curriculum/README.md](qsmith/curriculum/README.md) · [contract](qsmith/curriculum/contract.md) |
| 题目、检索、关系 | [qsmith/questions/README.md](qsmith/questions/README.md) · [contract](qsmith/questions/contract.md) |
| 导入共享层 | [qsmith/ingestion/README.md](qsmith/ingestion/README.md) · [contract](qsmith/ingestion/contract.md) |
| PDF 导入 | [qsmith/ingestion/pdf/README.md](qsmith/ingestion/pdf/README.md) · [contract](qsmith/ingestion/pdf/contract.md) |
| Word 导入 | [qsmith/ingestion/word/README.md](qsmith/ingestion/word/README.md) · [contract](qsmith/ingestion/word/contract.md) |
| 图片 / OCR 导入 | [qsmith/ingestion/image/README.md](qsmith/ingestion/image/README.md) · [contract](qsmith/ingestion/image/contract.md) |
| 组卷、试卷记录 | [qsmith/papers/README.md](qsmith/papers/README.md) · [contract](qsmith/papers/contract.md) |
| 渲染、导出 | [qsmith/rendering/README.md](qsmith/rendering/README.md) · [contract](qsmith/rendering/contract.md) |
| 交换、分享、同步 | [qsmith/exchange/README.md](qsmith/exchange/README.md) · [contract](qsmith/exchange/contract.md) |
| AI 供应商、提示、分类 | [qsmith/ai/README.md](qsmith/ai/README.md) · [contract](qsmith/ai/contract.md) |
| 前端静态脚本 | [static/README.md](static/README.md) |
| 脚本与发布构建 | [scripts/README.md](scripts/README.md) |
| 仓库级边界与文档入口 | [docs/architecture/repo-boundaries.md](docs/architecture/repo-boundaries.md) · [docs/user/index.md](docs/user/index.md) |
| 架构、治理、单一来源 | [docs/architecture/index.md](docs/architecture/index.md) · [governance](docs/architecture/governance.md) · [sources](docs/architecture/sources-of-truth.md) |

## 修改与文档

- 先区分提问、审查与执行；未经要求不修改真实题库，不顺手重构无关代码。
- 根 README 负责项目介绍和使用入口，`docs/user/` 负责使用方法，`docs/architecture/` 负责架构导航。模块 README 解释职责和实现，contract 维护接口与不变量；不另建平行规范。
- 修改文件位置或接口时，同步修复调用、测试、文档和构建清单。公开说明必须区分源码能力与正式下载包能力；中英文 README 保持一致。
- 临时材料放根目录 `.工作区/`，任务完成后清理本轮文件。公开仓库不包含本机任务日志、审计产物或旧开发记录。

## 实现与数据

- `main.py` 保留启动兼容入口；后端业务集中在 `qsmith/`。包职责和依赖方向见模块文档，不在根目录新增业务实现。
- 持久化与捆绑资源路径统一从 `qsmith.paths` 获取，以 `PROJECT_ROOT` 为锚点，不依赖当前工作目录。
- 保留课程归属校验、数据迁移备份、资产路径校验和修改接口鉴权；历史协议名称不能因品牌更新而随意替换。
- 真实数据库、上传、备份、`.env`、密钥及 `.system_generated/` 不进入公开 Git 或便携包。`.env`、`.env.*` 与环境模板一律忽略；用户配置由网页设置写入本地 `.env`。具体忽略路径以 `.gitignore` 为准。
- 软件许可证、上游版权和来源声明继续保留；个人收录内容不随源码发布。

## 验证

- 运行与改动相关的检查，审阅实际差异后交付。文档和依赖边界的检查入口见 `docs/architecture/governance.md`。
- 会初始化应用或数据库的测试必须在独立源码副本运行，使用合成数据与模拟模型，不读取真实题库或凭据，不为测试调用付费 AI。
- 前端 JS 修改后逐文件执行 `node --check`；禁止正则后行断言。Python/JS 保持 LF，Windows BAT 保持无 BOM 的 ASCII CRLF。
- Git 忽略与发布 ZIP 白名单独立验证；忽略检查通过不代表发布包已经通过验收。
- 完成本地程序更新后，使用正常关闭和启动流程重启对应服务，等待 `/healthz` 就绪并回读 `/api/version`。保护未保存编辑，不强制终止服务。仅文档整理不触发服务重启。

## 发布权限

- 提交、推送、版本号修改和本地打包按用户明确授权执行。同步源码不包含 Tag 或 Release 操作。
- Git Tag、GitHub Release、Release 草稿和附件在维护者明确要求时可由 AI 代理创建、修改或上传；删除已发布的 Tag 或 Release 仍须维护者逐次确认。应用内一键更新读取最新正式 Release 的 Windows ZIP 与同名 `.sha256`，发版时二者必须一起上传。
- 独立介绍站、云题库和其他仓库不随普通源码整理自动修改或发布。
- 发布前核对中英文 README、用户文档和实际发布内容；不把本地验证说成线上验证。
