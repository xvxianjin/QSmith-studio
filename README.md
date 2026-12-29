<div align="center">
  <img src="docs/images/logo.svg" width="68" height="68" alt="QSmith Studio">
  <h1>QSmith Studio</h1>
  <p><strong>面向高中数学与物理教师的本地题库与 AI 智能组卷桌面工作台</strong></p>
  <p>把历次试卷整理成自己的教学资产——找得快、改得准、出卷顺手，数据始终留在本机。</p>

  <p>
    <a href="https://github.com/xvxianjin/QSmith-studio/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/xvxianjin/QSmith-studio?label=release&color=087c64"></a>
    <a href="LICENSE"><img alt="License AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-087c64"></a>
    <img alt="Platform Windows and macOS" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-1f4f45">
    <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-1f4f45">
    <img alt="Local First" src="https://img.shields.io/badge/data-local--first-2a6b5b">
  </p>

  <p>
    <a href="https://github.com/xvxianjin/QSmith-studio/releases/latest"><strong>立即下载最新版</strong></a> ·
    <a href="#3-步快速上手">3 步上手</a> ·
    <a href="#一眼看懂-qsmith-studio">核心亮点</a> ·
    <a href="#界面与功能展示">界面预览</a> ·
    <a href="docs/user/index.md">用户手册</a> ·
    <a href="README_EN.md">English</a>
  </p>
</div>

<p align="center">
  <img src="docs/images/hero-showcase.png" alt="QSmith Studio A4 智能组卷工作台总览" width="100%">
</p>
<p align="center"><sub>当前界面实拍（应用版本 4.0.1 / Windows 桌面宿主 1.0.0）。图中题目与示意图均为原创示例，源码与下载包不附带题库数据。</sub></p>

---

## 一眼看懂 QSmith Studio

```mermaid
flowchart LR
    A["整卷导入<br/>PDF · Word · TeX · MD"] --> B["逐题校对<br/>点击改公式 · 原页框选"]
    B --> C["教学分类入库<br/>教材位置 · 知识点 · T1-T4"]
    C --> D["检索与 AI 组卷<br/>选题篮 · 对话式调卷"]
    D --> E["多格式导出<br/>PDF · Word · LaTeX"]
```

- **开箱即用，数据完全本地**：Windows 便携包内置 Python 3.10，解压双击 `QSmith Studio.exe` 即开即用；题库 `qsmith.db` 与配图只存本机，无需账号。手动录题、检索、排版与组卷**不依赖 API Key**。
- **多格式整卷导入，公式配图可校对**：支持 PDF、Word（免安装 Office / MathType）、LaTeX、Markdown 整卷拆题，并可搭配跨格式独立答案文档；公式点击即改，疑难区域可在原 PDF 页面框选重识别。
- **贴合高中教研的分类与检索**：内置高中数学（6 套教材）、高中物理和 AP Physics C 四门课程；教材章节与考查知识点分离管理，支持结构复杂度 `T1–T4`、专题别名识别与 `Ctrl+K` 全局速搜。
- **A4 仿真组卷与可靠导出**：左侧审题、右侧 A4 实时预览，支持拖拽调序、逐题分值与留白（0–30 cm）、对话式 AI 选题；一键导出本地 LaTeX 编译的 **PDF**、带可编辑公式的 **Word** 或 **LaTeX 源码包**。

---

## 3 步快速上手

从 [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest) 下载对应安装包，每个 ZIP 旁附带同名 `.sha256` 校验文件。

| 运行方式 | 适合人群 | 运行环境要求 | 启动入口 | 4.x 更新方式 |
| --- | --- | --- | --- | --- |
| **Windows 便携包**（推荐） | 日常备课教师 | 内置 Python 3.10；原生窗口需系统 WebView2 Runtime | 双击 `QSmith Studio.exe`（或 `启动QSmith Studio.bat`） | 4.x 之间支持应用内一键更新（事务替换、失败回滚） |
| **macOS 便携包** | macOS 教师 | 需本机已安装 Python 3.10+ | 双击 `启动QSmith Studio.command` | 下载新版 ZIP 解压至新目录 |
| **源码运行** | 开发者 / Linux | Python 3.10+ 与 Git | `python -m uvicorn main:app` | `git pull` 并按需更新依赖 |

1. **下载并启动**：将安装包解压到**全新空目录**。Windows 双击 `QSmith Studio.exe`（首次会自动创建桌面和开始菜单快捷方式；若缺少 WebView2 Runtime，按提示安装或改用 `启动QSmith Studio.bat` 浏览器模式）。macOS 双击 `启动QSmith Studio.command`，浏览器自动打开工作台。
2. **建库与配置模型（可选）**：首次进入可直接点「新建题目」体验录题与公式实时预览。如需 PDF/Word 智能拆题、OCR、AI 分类或对话式组卷，打开**系统设置 → AI 与模型**填入服务商 Key 并保存（仅写入本机 `.env`）。
3. **检索选题并出卷导出**：在「导入中心」导入试卷并校对入库；在「题库管理」组合筛选、把题目加入右侧选题篮；进入「智能组卷」调整标题、分值和答题留白，导出 PDF、Word 或 LaTeX 源码包。

> **可选本地工具说明**：AI API 仅在调用识图、拆题、分类、解题或组卷助手时访问你配置的服务商（可能产生费用）。导出 **PDF** 和编译 TikZ 图需要本地 LaTeX（推荐 TeX Live / MacTeX）；导出**可编辑公式 Word** 需要 Pandoc（程序会优先探测本机版本，也可经确认后下载校验版本）。详见[快速开始与依赖](docs/user/quickstart.md)与[模型与 API 配置](docs/user/ai-models.md)。

<details>
<summary><strong>开发者：从源码运行（Python 3.10+）</strong></summary>

```bash
git clone https://github.com/xvxianjin/QSmith-studio.git
cd QSmith-studio
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell
# .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，选择课程即可开始。开发与测试依赖见[快速开始与依赖](docs/user/quickstart.md)。

</details>

---

## 界面与功能展示

### 1. 多格式整卷导入与逐题校对

- 拖入 **PDF、Word（`.docx` / `.doc`）、LaTeX、Markdown** 整卷拆题；Word 无需 Office / MathType 即可转换 OMML、MathML、MathType 与 `EQ` 公式域。
- 支持**跨格式独立答案文档**，只补充空白答案；遇到冲突或归属不明会保留原样并提示人工复核。
- 入库复核台集中展示公式、配图、结构复杂度 `T1–T4`、训练目标与解法常规性，支持 `Alt+↑/↓` 切换和 `Alt+Enter` 快速确认；疑难公式点击即可编辑或回原 PDF 框选重识别。

![QSmith Studio 导入中心入库复核界面，展示解析后的带图物理题、公式高亮与右侧教学分类面板](docs/images/feature-import.png)

详细用法：[识图与文档导入](docs/user/ocr-import.md)

### 2. 题库管理、教学分类与多维检索

- **教材位置与考查知识点分开维护**：同一道题可归入多个章节，区分主要考查目标与辅助方法。
- 支持按学段、章节、题型、复杂度、训练目标、解法常规性、专题别名与关键词包含/排除组合筛选；支持 `#题号` 直达、`Ctrl+K` 全局命令面板，以及卡片、紧凑、表格三种视图。
- 右侧选题篮常驻显示已选题数、总分与复杂度分布，切换筛选条件不会丢失已选题目。

![QSmith Studio 题库管理与选题篮界面，展示带矢量磁场示意图的物理题卡、KaTeX 公式与复杂度分布](docs/images/feature-bank.png)

详细用法：[分类、知识点与检索](docs/user/classify-search.md)

### 3. A4 仿真画布、AI 组卷助手与多格式导出

- 拖拽调序、逐题分值与答题留白（`0–30 cm`）、插图等比缩放与位置调整；支持高中物理/数学试卷结构及 AP Physics C 2027 整卷蓝图。
- 内置对话式 **AI 组卷助手**：直接描述需求，或说“再加两道基础题”“把最后一题换成解答题”，未改动题目的位置、分值与留白原样保留。
- 一键导出 **PDF**（检查实际分页与字形）、带可编辑公式的 **Word** 或 **LaTeX 源码包**。网页预览用于辅助排版，最终分页以 PDF 预览为准。

![QSmith Studio 智能组卷台，左侧为已选物理题，右侧为 A4 实时试卷预览与 PDF/Word/LaTeX 导出栏](docs/images/feature-paper.png)

详细用法：[组卷与导出](docs/user/papers-export.md)

### 4. 深色模式、清晰配置与可靠更新

- 全站支持松墨等 6 套主题与明暗模式；系统设置采用清爽分组布局，常用直连与 MinerU 一目了然，中转站与本机网关按需展开，所有配置仅保存于本机 `.env`。
- Windows 桌面版单实例运行，自动接管同目录服务并在关闭窗口时优雅退出；**4.x 版本之间**支持带 SHA-256 校验与事务回滚的应用内一键更新。
- 完整的本地备份（`qsmith-backup-*.zip`）、题库分享包（`qsmith-library-transfer`）、外置存储、CLI 与只读 Agent 接口，方便长期积累与协作。

![QSmith Studio 深色模式下的系统设置界面，展示清爽分组的服务商密钥与任务默认模型选择](docs/images/feature-settings-dark.png)

详细用法：[模型与 API 配置](docs/user/ai-models.md) · [外置存储](docs/user/tiered-storage.md) · [命令行工具](docs/user/cli.md)

<details>
<summary><strong>查看双栏题干编辑与实时公式排版预览</strong></summary>

<p align="center">
  <img src="docs/images/feature-editor.png" alt="QSmith Studio 双栏题干编辑与实时 KaTeX 公式和插图排版预览" width="100%">
</p>

</details>

---

## 支持范围一览

| 维度 | 当前支持 |
| --- | --- |
| 内置课程 | 高中数学、高中物理、AP Physics C: Mechanics、AP Physics C: Electricity and Magnetism |
| 教材目录 | 数学 6 套（人教 A/B、苏教、沪教、北师大、湘教）；物理人教版 2019 与部分省份组 |
| 导入格式 | PDF、Word（`.docx` / `.doc`）、LaTeX、Markdown、单题截图、跨格式独立答案文档 |
| 分类与检索 | 教材位置、知识点、复杂度 T1–T4、训练目标、解法常规性、专题别名、FTS5 全文与关键词包含/排除 |
| 组卷与导出 | A4 画布、对话式 AI 组卷助手、整卷蓝图与分值、PDF / 可编辑 Word / LaTeX 源码包 |
| 数据与运维 | 本地 `qsmith.db`、完整备份、分享包、外置存储、命令行工具、Agent 只读接口、4.x 应用内更新 |
| 运行平台 | Windows x64 与 macOS 便携包；源码运行（Python 3.10+） |

---

## 从 3.x 升级到 4.x

4.0.0 是破坏性命名升级：数据库改为 `qsmith.db`，备份改为 `qsmith-backup-*.zip`，环境变量统一为 `QSMITH_*`，浏览器存储使用全新 `qsmith_v4_*` 命名空间。

- **旧数据不自动迁移**：旧数据库、旧备份、旧分享包、旧 localStorage 和旧环境变量不会被 4.0.0 读取。
- **3.x → 4.0.0**：先完整备份旧目录与旧库并离线保留用于回滚，再把 4.0.0 解压到**全新空目录**运行，不要覆盖旧目录。3.x 界面中的“一键更新”会被新版更新器拒绝且不改动旧目录。
- **4.0.0 → 后续 4.x**：Windows 便携包支持在「系统设置 → 版本更新」一键更新，源码用户使用 `git pull`。

完整操作步骤与回退流程见[升级、备份与回退](docs/user/upgrade.md)和[QSmith Studio 覆盖升级说明.txt](QSmith%20Studio%20覆盖升级说明.txt)。

---

## 文档导航与反馈

- **用户文档**：[用户手册](docs/user/index.md) · [快速开始与依赖](docs/user/quickstart.md) · [识图与文档导入](docs/user/ocr-import.md) · [分类、知识点与检索](docs/user/classify-search.md) · [组卷与导出](docs/user/papers-export.md) · [课程与范围](docs/user/courses.md)
- **维护与集成**：[升级、备份与回退](docs/user/upgrade.md) · [模型与 API 配置](docs/user/ai-models.md) · [外置存储](docs/user/tiered-storage.md) · [命令行工具](docs/user/cli.md) · [Agent 只读取题指南](docs/user/agent-read-api.md)
- **开发文档**：[架构总览](docs/architecture/index.md) · [模块职责](docs/architecture/modules.md) · [开发检查](docs/architecture/governance.md)

遇到问题欢迎提交 [Issue](https://github.com/xvxianjin/QSmith-studio/issues)，请附带版本号、启动方式与复现步骤，并移除密钥、个人信息及未获授权的试卷内容。

## 许可与致谢

QSmith Studio 在 JudgePeach/math-question-bank 基础上独立开发，采用 [GNU AGPLv3](LICENSE) 许可，来源与版权说明见 [NOTICE](NOTICE)。截图中的示例题目与矢量示意图均为本仓库原创演示内容，仅用于展示界面能力。
