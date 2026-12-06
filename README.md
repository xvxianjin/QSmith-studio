# QSmith Studio - 本地化多学科题库与组卷排版工作台

[中文](README.md) | [English](README_EN.md)

## 项目介绍

**QSmith Studio** 是一个完全运行在自己电脑上的轻量级、半自动化多学科题库与组卷排版工作台，面向中学数学和物理教师。它把题目采集、分类、检索、AI 辅助解题、A4 组卷和 PDF/Word/LaTeX 导出放在同一个本地网页里，数据保存在本机 SQLite，无需部署云端题库服务。AI 功能会将任务所需的文字或图片发送到你配置的外部 API，并可能产生服务商费用。

默认以数学为主，同时支持国内高中物理和 AP Physics C 力学、电磁学。四门课程可在网页内切换；物理题可以录入、检索、分类、组卷、备份和分享。课程目录、省份组和版本边界见[支持的课程与范围](docs/user/courses.md)。

- **多格式导入**：Word、PDF、LaTeX、Markdown 试卷，以及单题截图；支持 OMML/MathType 公式、表格、原图和 PDF 配图定位。
- **题库与知识点**：六套数学教材独立定位，教材位置和主要/辅助考查知识点分开保存，支持组合筛选与题号检索。
- **AI 辅助**：接入 DeepSeek、硅基流动、阿里云百炼，完成识图、拆卷、分类、解题和 TikZ 几何绘图。
- **组卷排版**：A4 仿真画布，拖拽排序，解答题留白 0–30 cm，一键切换 A3 答题卡和高考 19 题预设。
- **导出与诊断**：高清 PDF、可编辑公式 Word、完整 LaTeX 源码包；导出前可查看实际 PDF 分页和缺字诊断。
- **数据与分享**：完整备份、恢复、题库分享 ZIP、命令行检索和只读 Agent 取题接口。
- **本地优先**：前端使用原生 JavaScript，无构建步骤，提供浅色与深色工作台主题及 `Ctrl+K` 命令面板；AI 任务通过你配置的外部 API 工作。

## 界面展示

截图展示 AP Physics C 力学课程下的操作界面。截图中的题目和统计数据用于演示，不随源码附带。

![QSmith Studio 工作台与课程切换](docs/images/screenshot1.png)

![QSmith Studio 题库管理与题目详情](docs/images/screenshot2.png)

![QSmith Studio 导入中心与拆题结果审查](docs/images/screenshot3.png)

![QSmith Studio 智能组卷与试卷预览](docs/images/screenshot4.png)

## 最短启动

当前仓库尚未发布 QSmith Studio 的正式便携包；不要把上游项目的 Release 或 ZIP 当作本项目下载包。请按源码方式运行：

要求 Python 3.10 及以上：

```bash
git clone https://github.com/xvxianjin/QSmith-studio.git
cd QSmith-studio
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload
```

打开 `http://127.0.0.1:8000`。开发依赖、LaTeX/Pandoc、Word 导入、端口和容量配置见[快速开始与依赖](docs/user/quickstart.md)。

## 导航

**用户文档**

| 主题 | 内容 |
|---|---|
| [用户文档总览](docs/user/index.md) | 使用路径、项目信息、许可与交流群 |
| [快速开始与依赖](docs/user/quickstart.md) | 便携包、源码、LaTeX、Pandoc、端口与容量 |
| [支持的课程与范围](docs/user/courses.md) | 数学六套教材、AP Physics C、国内物理省份组 |
| [模型与 API 配置](docs/user/ai-models.md) | 文本/识图/TikZ 模型、MinerU、中转站风险 |
| [识图与文档导入](docs/user/ocr-import.md) | 单题识图、PDF 三种策略、Word 导入与失败恢复 |
| [分类、知识点与检索](docs/user/classify-search.md) | 教材定位、主辅知识点、关键词筛选 |
| [组卷与导出](docs/user/papers-export.md) | A4 排版、AI 选题、PDF 诊断、Word/LaTeX 导出 |
| [升级、备份与回退](docs/user/upgrade.md) | 版本关系、Pillow 边界、数据库回退 |
| [命令行工具](docs/user/cli.md) | 检索、Agent 取题、备份、数据清洗、题库分享 |
| [可选外置存储](docs/user/tiered-storage.md) | macOS 外置盘、缓存、停用与回退 |

**架构文档**

| 主题 | 内容 |
|---|---|
| [架构文档总览](docs/architecture/index.md) | 当前结构与 AGENTS.md 的分工 |
| [模块职责与分包](docs/architecture/modules.md) | 现有模块、各包 README 与 contract 入口 |
| [前端脚本职责与加载顺序](docs/architecture/frontend.md) | 经典脚本的职责、实际加载顺序与依赖边界 |
| [依赖方向与反向禁止](docs/architecture/dependencies.md) | 允许方向、禁止反向依赖、循环判定 |
| [单一来源](docs/architecture/sources-of-truth.md) | 路径、版本、课程资源、文档边界 |
| [发布与隐私边界](docs/architecture/release-privacy.md) | Git 跟踪、忽略清单、便携包白名单 |
| [治理检查用法](docs/architecture/governance.md) | 命令、退出码、三类检查、CI |

**模块规范**

| 范围 | 文档 |
|---|---|
| 包根、版本、路径 | [qsmith/README.md](qsmith/README.md) · [contract](qsmith/contract.md) |
| 应用装配、运行时、存储 | [app](qsmith/app/README.md) · [runtime](qsmith/runtime/README.md) · [storage](qsmith/storage/README.md) |
| 课程、题目与导入 | [curriculum](qsmith/curriculum/README.md) · [questions](qsmith/questions/README.md) · [ingestion](qsmith/ingestion/README.md) |
| 组卷、渲染、交换、AI | [papers](qsmith/papers/README.md) · [rendering](qsmith/rendering/README.md) · [exchange](qsmith/exchange/README.md) · [ai](qsmith/ai/README.md) |
| 前端与脚本 | [static](static/README.md) · [scripts](scripts/README.md) |
| 仓库级边界与文档入口 | [repo-boundaries](docs/architecture/repo-boundaries.md) · [用户文档](docs/user/index.md) |

## 来源与许可

本项目基于 [JudgePeach/math-question-bank](https://github.com/JudgePeach/math-question-bank) 的 AGPLv3 项目独立维护。当前维护者对产品名称、代码结构、课程扩展、界面和文档进行了持续修改；保留原作者版权、许可证和必要的来源信息。本项目不代表上游，也不使用上游 Release 作为本项目发布物。

- [AI 只读取题指南](docs/AI_DATABASE_GUIDE.md)
- [项目来源与修改声明](NOTICE)
- [开源协议](LICENSE)
