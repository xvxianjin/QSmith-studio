# QSmith Studio

**面向高中数学与物理教师的本地题库与智能组卷工作台**

把历次试卷整理成自己的教学资源，让好题找得到、改得动、用得上。

简体中文 · [English](README_EN.md) · [快速开始](#快速开始) · [用户手册](docs/user/index.md) · [问题反馈](https://github.com/xvxianjin/QSmith-studio/issues)

QSmith Studio 将试卷导入、图文校对、知识点分类、选题和排版放在同一套工作流程中。备课时按教学目标找题，出卷时调整题序、分值和答题空间，完成后导出 PDF、可编辑的 Word 文档或 LaTeX 源码包。题库与试卷保存在本机，可以长期积累、反复使用。

![真实物理题在题库中的展示，包含质子疗法示意图、根式与分式选项，以及选题篮](docs/images/screenshot2.png)

*当前界面实拍。题目选自维护者本地收录的《树德中学高2025级高二上学期半期测试物理试题》，保留原题图和公式。题目与数量反映截图时的本机题库，不代表源码或下载包附带题库。*

## 为日常备课解决哪些问题

| 教学中的常见需求 | 在 QSmith Studio 中完成 |
| --- | --- |
| 收藏了许多试卷，希望逐题整理、以后复用 | 导入 PDF、Word、LaTeX 或单题截图，拆成可编辑题卡，核对后保存题干、配图、解析与来源。 |
| 想找“板块模型”“动态平衡”等专题练习 | 按教材章节、知识点和教学专题检索，再组合题型、难度、来源及包含或排除的关键词。 |
| 准备不同层次的课堂练习或阶段测验 | 手动选题或让 AI 按教学要求辅助选题，在选题篮查看题数、总分和难度分布。 |
| 带图题、长公式和答题空间难以排整齐 | 在 A4 画布上预览，拖动题目与插图，调整分值、图的位置和留白，再检查实际 PDF。 |
| 下次还要改这份卷子，或交给同组老师 | 保存试卷继续编辑，导出 Word 或 LaTeX，按需通过题库分享包交换题目、配图与分类。 |

## 带图试题与复杂公式，整理后仍然可以编辑

整卷导入支持 **PDF、Word 和 LaTeX**，也提供 Markdown 导入与单题截图识别。PDF 的智能图文提取会处理文字、公式和配图，并核对图片归属。Word 导入支持 OMML 与 MathType 公式转换，保留表格和原图，无需安装 Office 或 MathType。

导入后的题卡支持逐项校对。公式可以点击修改并预览，也可以从 PDF 原页框选后重新识别。题干或选项识别不完整时，可以分别重识别，确认后再写入。不能可靠转换的 Word 公式保留预览图并提示核对，Markdown 拆题目前仍需谨慎使用。

![真实题目的编辑窗口，左侧为可编辑题干，右侧同步显示公式与原题配图](docs/images/screenshot3.png)

*题库编辑器中的同一道带图题。题干、选项与公式可继续修改，插图支持拖拽等比缩放和位置调整。*

答案和解析也可单独编辑，实时查看公式排版。需要补充解题过程时，可调用所配置的 AI 生成解析与教学反思，再由教师核对和修改。

<details>
<summary>查看真实题目的解析编辑与公式预览</summary>

![质子疗法题的解析编辑，展示向心力、类平抛运动和动能定理的分式与根式推导](docs/images/solution-preview.png)

*画面使用题库中已保存的解析，展示编辑与排版能力。*

</details>

[了解识图、整卷导入与校对](docs/user/ocr-import.md)

## 按老师的教学思路找题

**教材位置和考查知识点分别管理。** 同一道题可以对应多个章节，记录主要考查目标与辅助方法。数学提供六套教材目录，切换教材后保留各自的定位，方便跨版本备课。

- **用熟悉的专题名称检索。** 物理支持“动态平衡”“滑块与木板”“传送带问题”等专题，也识别“板块模型”等常见别名。
- **把条件组合起来。** 按章节、题型、难度、来源筛选，进一步指定题干、解析、教师评析、标签中必须包含或排除的内容。
- **边看题，边完成选题。** 卡片、紧凑和表格视图适合不同浏览习惯，已选题目保留在选题篮中，切换筛选条件后可继续选题。
- **给积累的题目留下教学经验。** 保存答案、解析、教师评析和关联题，后续备课可以直接查看和继续补充。

[了解分类、专题与组合检索](docs/user/classify-search.md)

## 从选题到成卷，随时查看排版效果

选题篮与组卷台共用同一份选题。进入组卷台后，可以拖动调整顺序、设置每题分值、修改标题与备注，并为解答题设置答题留白。带图题可调整插图大小与位置，选择题选项按宽度自动适配。

![真实物理题的组卷界面，左侧为质子疗法题，右侧为带电路图与伏安特性曲线的 A4 试卷预览](docs/images/screenshot4.png)

*从真实题库选出 3 道题，编成《电场与力学综合练习》。左侧检查题目，右侧查看 A4 模拟排版，顶部提供 PDF 预览、Word 导出和 LaTeX 打包。最终分页以 PDF 预览为准。*

**AI 选题可以围绕教学要求开展。** 指定教材范围、知识点、题型、难度梯度和题数，也可以填写考查要求、指定库内参考卷。系统结合随程序保存的课标选摘给出选题说明，保留条目、页码和题文依据，供教师审阅。AI 不可用或任务条件不足时会明确提示使用本地规则补选，最终选题由教师确认。

| 输出方式          | 适合的后续工作                     |
| ------------- | --------------------------- |
| **PDF**       | 本地 LaTeX 编译后检查实际分页与字形，用于打印。 |
| **Word**      | 导出可编辑公式，便于在文字处理软件中继续调整和协作。  |
| **LaTeX 源码包** | 保留源码，继续修改模板或在其他环境编译。        |

[了解组卷、AI 选题与导出](docs/user/papers-export.md)

## 让题库随着教学积累

工作台集中显示当前课程的题库概况、易错题、最近保存的试卷和继续编辑入口。上次的作业可以接着改，整理好的题目也能进入下一次练习。

![真实本地题库的工作台，显示题库概况、易错题和最近保存试卷的继续编辑入口](docs/images/screenshot1.png)

支持 **国内高中数学、国内高中物理、AP Physics C 力学和电磁学** 四门课程。数学内置人教 A、人教 B、苏教、沪教、北师大和湘教六套教材目录。国内物理使用人教版课程目录，并提供部分省份组配置。各课程的目录范围和组卷限制见[课程说明](docs/user/courses.md)。

题目、配图和试卷记录存储在本机。手动录入、检索与组卷无需 API 密钥。完整备份、题库分享包和外置存储支持长期维护个人教学资料，详见[升级与备份](docs/user/upgrade.md)、[题库分享](docs/user/cli.md)与[外置存储](docs/user/tiered-storage.md)。

## 快速开始

可在 [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest) 下载 Windows x64 与 macOS 正式便携包。Windows 包内置 Python，解压后双击 `QSmith Studio.exe` 以原生窗口运行（使用系统 WebView2 Runtime，不捆绑 Chromium；缺少 Runtime 时可按提示回退 `启动QSmith Studio.bat` 以浏览器方式打开），首次启动自动创建桌面与开始菜单快捷方式，4.x 版本之间支持应用内一键更新（3.x 升级到 4.0.0 须按新目录安装流程操作）；`启动QSmith Studio.bat` 继续作为浏览器、诊断与故障回退入口。以下步骤适用于当前仓库源码运行：

安装 Python 3.10 或更高版本及 Git 后运行以下命令。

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

浏览器打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，选择课程，即可开始整理题目。

**从旧版本升级（4.0.0）。** 4.0.0 是破坏性命名升级：新版使用全新的 `qsmith.db` 数据库、`qsmith-backup-*.zip` 备份和 `QSMITH_*` 环境变量，不读取也不自动迁移旧库、旧备份、旧分享包、旧 localStorage 草稿或旧环境变量。请先完整备份旧目录与旧库并离线保留用于回滚，再把新版解压到新目录安装，不要覆盖旧目录；旧库中的题目不会迁移到新库，旧环境变量需按需人工重设。步骤见[升级、备份与回退](docs/user/upgrade.md)与[QSmith Studio 覆盖升级说明.txt](QSmith%20Studio%20覆盖升级说明.txt)。

**Windows 桌面窗口与开发。** 桌面窗口使用 `.system_generated/webview2/` 独立配置，不自动继承旧系统浏览器或旧版本的 localStorage 草稿、选题篮和导入会话；切换前请先保存需要保留的工作。应用版本 **4.0.0** 与桌面宿主版本 **1.0.0** 独立，宿主/IPC 版本见 `desktop/build-config.json` 与发布清单。桌面开发在 Windows 上执行一次 `python scripts/build_desktop_host.py --dev` 构建开发版宿主，再运行 `QSmith Studio.exe --dev-url http://127.0.0.1:8000 --devtools` 连接已启动的后端；普通 Python/JS/模板改动无需重建宿主，只有修改 C#/宿主资源/`build-config.json`/WebView2/IPC 时才需要重建。详见[快速开始](docs/user/quickstart.md)与[升级、备份与回退](docs/user/upgrade.md)。

1. 点击「手动录入题目」体验编辑与公式预览，或配置模型后从「导入中心」试导入几页试卷。
2. 在「题库管理」检索题目并加入选题篮。
3. 点击「进入组卷台」，调整标题、分值和留白，保存试卷或导出。

**按需准备附加服务与工具。** 识图、智能拆题、AI 分类、选题和解题会将任务所需文字或图片发送至所配置的外部服务，可能产生费用。本地 PDF 编译需要 LaTeX，可编辑 Word 公式导出需要 Pandoc，仅导出 LaTeX 源码包无需安装 LaTeX。配置方法见[安装与依赖](docs/user/quickstart.md)和[模型与 API 配置](docs/user/ai-models.md)。

## 文档与维护

- [用户手册](docs/user/index.md) · [命令行工具](docs/user/cli.md) · [Agent 只读取题指南](docs/user/agent-read-api.md)
- [架构总览](docs/architecture/index.md) · [模块职责](docs/architecture/modules.md) · [开发检查](docs/architecture/governance.md)

反馈问题时，请提供版本、启动方式和复现步骤，并移除密钥、个人信息及未授权的试卷内容。

## 来源与许可

QSmith Studio 在 JudgePeach/math-question-bank 基础上独立开发，采用 [GNU AGPLv3](LICENSE) 许可。来源与版权说明见 [NOTICE](NOTICE)。

截图中的试题和配图版权归原权利人所有，软件许可证不覆盖这些教学内容。
