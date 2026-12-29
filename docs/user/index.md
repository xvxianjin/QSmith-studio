# QSmith Studio 用户文档

这里面向使用 QSmith Studio 的教师和题库维护者，说明怎样启动、配置、导入题目、组卷导出，以及日常维护。开发约束和模块设计不在这里，见[架构文档](../architecture/index.md)。

## 从哪里开始

- 第一次安装或换电脑：先看[快速开始与依赖](quickstart.md)。
- 需要确认数学、物理课程范围和版本边界：看[支持的课程与范围](courses.md)。
- 要接大模型、识图或 TikZ 绘图：看[模型与 API 配置](ai-models.md)。
- 要导入 PDF、Word、LaTeX、Markdown 或单题截图：看[识图与文档导入](ocr-import.md)。
- 要分类、打知识点、检索题库：看[分类、知识点与检索](classify-search.md)。
- 要组卷并导出 PDF、Word、LaTeX：看[组卷与导出](papers-export.md)。
- 要升级、备份或回退：看[升级、备份与回退](upgrade.md)。
- 要在终端检索、备份、分享题库：看[命令行工具](cli.md)。
- 要把资料放到外置盘：看[可选外置存储](tiered-storage.md)。

## 使用约定

- 命令默认在项目根目录执行，使用 `python3 -m scripts.<模块>` 或 `python -m scripts.<模块>`，具体以本机解释器名为准。
- Windows 正式便携包优先双击 `QSmith Studio.exe` 以桌面窗口运行，`启动QSmith Studio.bat` 保留为浏览器、诊断和故障回退入口；WebView2 Runtime、快捷方式与桌面/浏览器数据边界见[快速开始](quickstart.md)。
- 从旧版本升级到 4.0.0 前先完整备份旧目录与旧库并离线保留，再把新版安装到新目录；新版使用 `qsmith.db`，不读取也不自动迁移旧库、旧备份、旧分享包、旧 localStorage 或旧环境变量，详见[升级、备份与回退](upgrade.md)。
- 网页里的 A4 画布是模拟预览，最终分页、缺字和字体效果以 PDF 预览为准。
- AI 识别、分类和解题都需要外部 API；没有配置密钥时，仍可使用本地录入、检索、组卷和本地编译诊断。
- 升级、完整备份和回退是高风险操作。新目录安装、Python 环境迁移和数据库回退的权威步骤只写在根目录[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)，本目录不复制步骤正文。

## 项目信息

项目标签：多学科题库、高中数学、高中物理、备课教研、A4 仿真排版、智能组卷、高考级导出、OCR 识图、DeepSeek AI、教育技术。

- 开源协议：[GNU AGPLv3](../../LICENSE)。
- 项目来源与修改声明：[NOTICE](../../NOTICE)。
- 当前源码仓库：[xvxianjin/QSmith-studio](https://github.com/xvxianjin/QSmith-studio)。
- 问题反馈与功能建议：使用仓库的 [Issues](https://github.com/xvxianjin/QSmith-studio/issues)；提问时请附版本、启动方式和可复现步骤，不要上传真实题库、密钥或未脱敏试卷。

欢迎使用 QQ 扫描下方二维码，加入 QSmith Studio 交流群。

<p align="center">
  <img src="../images/qq-user-group.jpg" alt="QSmith Studio QQ 交流群二维码" width="420">
</p>
