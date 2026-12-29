# 升级、备份与回退

> **权威步骤**：4.0.0 的新目录安装、旧目录备份、后续版本更新和回退的操作顺序，只写在根目录[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)。本页解释版本关系和风险边界，不复制步骤正文。

## 版本与更新检查

应用当前版本是 **4.0.2**；Windows 正式包中的桌面宿主版本是 **1.0.0**，两者独立演进，宿主与 IPC 协议版本记录在 `desktop/build-config.json` 和包内 `RELEASE-MANIFEST.json`。正式便携包与校验文件发布在 [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest)。

4.0.0 是破坏性命名升级：数据库改为 `qsmith.db`，备份改为 `qsmith-backup-*.zip`，环境变量、内容锁、LaTeX/KaTeX 宏、前端事件和启动器统一为 QSmith 命名，浏览器 localStorage 使用新的 `qsmith_v4_*` 命名空间。新版不读取也不自动迁移旧数据库、旧备份、旧分享包、旧 localStorage 草稿/选题篮/导入会话/主题/模型偏好和旧环境变量；旧版本中的题目不会迁入新库。请先完整备份旧目录与旧库并离线保留用于回滚，再把 4.0.0 安装到新目录，旧目录保持原样，不要删除或覆盖。3.x 旧版界面的“一键更新”会被新版更新器拒绝且不改动旧目录，请改用完整包新目录安装。

3.2.1 修复 3.1.0 在线更新到 3.2.x 时发布包内 `static/uploads/` 目录项被更新校验拒绝的问题；发布包不再包含该目录项，更新策略也兼容仅含占位目录的目录项。数据库结构与既有题库数据不变。

3.2.0 新增 Windows 原生桌面宿主 `QSmith Studio.exe`（WebView2）：支持单实例、桌面服务生命周期、关闭前保存确认、浏览器启动器回退入口，以及带校验、事务备份、失败回滚、中断恢复和自动重启的应用内一键更新。

3.1.0 增加了 PDF 拆题恢复、可选 MinerU 配图定位、TikZ 几何验算、包含/排除关键词筛选和 ZIP 重复导入确认，并改进了 Word 公式与列表导出。

源码运行默认关闭更新检查，配置 [更新仓库](courses.md#识图与更新边界) 后，可在网页右上角的**设置 → 版本更新**中查询正式版本；正式便携包未单独配置时默认查询本项目仓库。Windows 便携包（桌面窗口或 `启动QSmith Studio.bat` 浏览器模式）仅在 4.0.0 及之后的 4.x 版本之间支持在更新弹窗一键下载、校验并事务更新；从 3.x 升级到 4.0.0 必须按下面的新目录安装流程操作。更新前先保存正在编辑的内容；桌面模式会先执行页面保存检查，再停止由桌面宿主接管的服务并释放桌面锁。

## 从旧版本升级（4.0.0）

- 新版使用新的 `qsmith.db`，首次启动创建空库；旧数据库、旧备份、旧分享包、旧知识库/文档工程数据和旧内容锁标记都不会被读取。旧题如需继续使用，默认不迁移，只在离线保留的旧目录中按旧版本查看。
- 请先安全关闭旧服务，把整个旧安装目录（含旧数据库及 WAL/SHM、`static/uploads/`、`data_backup/`、`.env`、`.system_generated/` 和 `venv/`）完整备份并离线保留，作为回滚依据。
- 把新版 ZIP 解压到全新的空目录并通过新启动器打开，不要覆盖旧目录。3.x 旧版界面显示的“一键更新”会被更新器拒绝且不改动旧目录，请关闭该提示并改用完整包新目录安装。旧快捷方式不复用；需要时在新目录创建 QSmith Studio 快捷方式。
- 本地 `.env` 中的旧环境变量不会读取，请按需重新填写 `QSMITH_*` 键（如 `QSMITH_PORT`、`QSMITH_UPDATE_REPO`）后重启服务生效。
- 完整步骤和命令见[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)。

## 一键更新流程与恢复

本节适用于 4.0.0 及之后的 4.x 版本之间的一键更新；从 3.x 升级到 4.0.0 请遵循上面的新目录安装流程，不原地迁移旧库。

- **锁与交接**：更新使用 `.system_generated/updates/` 下的更新锁，禁止并发启动第二次更新；更新器等待当前服务退出并取得运行锁，桌面模式还等待宿主释放 `desktop.lock`。程序在更新请求成功后写入更新交接标记，宿主进入更新状态，停止自己拥有的服务并退出，不会在替换文件期间重新启动或弹错。
- **校验与事务**：下载的 Release ZIP 与同名 `.sha256` 先校验摘要，再按发布策略解压到 `.system_generated/updates/` 并核对 `RELEASE-MANIFEST.json` 中的文件哈希；只替换清单内的程序文件，`qsmith.db` 及 WAL/SHM、`.env`、`static/uploads/`、`data_backup/`、`.system_generated/`（含 `webview2/`）和 `venv/` 不在更新范围内。替换前把将被覆盖或删除的旧程序文件备份到 `.system_generated/updates/backups/<事务ID>`，逐文件原子替换后用 `release_overlay` 校验。
- **失败与重启**：替换失败时自动回滚到旧版本文件并弹出原生错误提示，日志写入 `.system_generated/updates/update.log`；成功后自动重启，优先启动 `QSmith Studio.exe`，没有该 exe 时回退 `启动QSmith Studio.bat`。浏览器模式更新后同样重启入口，新包若已带桌面 exe 则优先使用 exe。
- **中断恢复**：更新中途断电或进程被结束时，下次启动或恢复流程读取 `.system_generated/updates/state.json`，先恢复旧版本；若恢复失败、恢复后事务仍活跃，或状态文件损坏/不可读，程序会保留备份并拒绝启动半更新状态，需要按[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)手动恢复。更新失败且已回滚时，程序会尝试重新打开旧版本。更新交接标记损坏或更新器已退出时，程序会清理陈旧标记并继续启动。
- **信任边界**：更新源只接受固定仓库的 GitHub Release HTTPS 附件与同一 Release 的 `.sha256` 校验。这能防止传输损坏、错误附件或更新仓库配置错误，但**不等于发布者签名**；发布签名和离线信任根留作后续增强。未签名的 `QSmith Studio.exe` 可能触发 Windows SmartScreen 提示。

## 源码更新与便携包更新

源码用户走 Git 更新，不要用便携包的覆盖方式替换源码目录。4.0.0 对源码目录同样是破坏性命名升级：更新前先完整备份旧目录与旧库并安全关闭服务，更新后新版会创建全新的 `qsmith.db`，不会读取或迁移旧库，旧环境变量需按需重新设置为 `QSMITH_*` 键。进入项目目录后更新代码：

```bash
cd "/你的/QSmith Studio目录"
git pull
```

重启后程序会按需迁移 4.x 数据库结构，再核对页面版本与更新后的代码是否一致。备份与关闭顺序以[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)为准。

数据库（`qsmith.db` 及旁置 WAL/SHM）、API 密钥 `.env`、自定义配置 `data_backup/` 和插图 `static/uploads/` 都由 Git 忽略。个人收录批次的来源与处理记录保存在本机 `.system_generated/content_sources.local.json`，不进入 Git 或便携包；公开资源只保留通用来源与许可，本机备份、题库分享和试卷导出仍会附带本机来源声明。4.0.0 不读取旧备份、旧分享包或旧 localStorage，完整备份使用 `qsmith-backup-*.zip`。

4.0.0 及之后的 4.x 便携包更新/一键更新会保护根目录 `qsmith.db` 及 WAL/SHM、`.env`、`data_backup/`、`static/uploads/`、`.system_generated/` 和 `venv/`。Windows 新包中的 `QSmith Studio.exe` 与 `desktop-runtime/` 属于程序文件，更新时随新版替换；`.system_generated/webview2/` 是桌面 WebView2 的用户数据，保留在原处但不进入完整备份、恢复或发布包。从 3.x 升级到 4.0.0 不采用在原目录覆盖的方式，完整步骤见[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)。

## Pillow 与 Python 环境

3.1.0 延续 V3.0.3 的 Python 兼容策略：

- Windows 便携环境继续使用 Python 3.10。
- 源码或 macOS 项目的 `venv` 使用 Python 3.11 及以上时，依赖清单安装 Pillow 13.0.0。
- Python 3.10 继续使用 Pillow 12.3.0；**12.3.0 的已知图片解码安全问题仍然存在**。

源码和 macOS 双击启动会按依赖清单变化补齐依赖；直接用命令行启动前，要重新执行依赖安装。

macOS 启动器优先复用可用的原 `venv`；只安装新 Python 不会替换它。即使没有 `venv`，启动器也可能先找到仍指向旧版本的 `python3`。仍用 Python 3.10 的用户可以继续运行；是否迁移到 Pillow 13 由你自行决定，迁移步骤和失败恢复见[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)。

## 数据库升级与回退

4.0.0 使用全新的 `qsmith.db`，不读取旧版本数据库，也不自动迁移旧题。4.0.0 及之后的 4.x 版本在数据库结构需要更新时，程序会先在 `data_backup/schema_snapshots/` 创建并校验旧数据库快照，再执行迁移。

这个自动快照**只含数据库文件**，不含配图、API 密钥和自定义配置。升级前仍要另外创建一份包含配图与自定义元数据的完整备份；命令行方式见[命令行工具](cli.md#完整备份与恢复)。

退回旧版不能只替换旧程序文件。3.x 与 4.x 的数据库互不通用：回滚到 3.x 须使用旧目录、旧版本程序与旧数据库及升级前完整备份；在 4.x 内回退也须同时恢复升级前的完整备份并使用对应版本程序。恢复后数据回到备份时的状态，升级后新增或修改的题目要提前另存。升级过程不会自动重新分类历史题目。

## 备份边界

- 完整备份（`qsmith-backup-*.zip`）是升级前的首选保险。手动拷贝时，至少要照顾 `qsmith.db` 及旁置 WAL/SHM、`.env`、`data_backup/`、`static/uploads/`。
- 完整备份不包含 `.env`、本地 Token、API 密钥、浏览器草稿、选题篮或导入会话，也不包含 `.system_generated/webview2/` 桌面用户数据；这些要单独保管。旧系统浏览器或旧版本浏览器的 localStorage 不会自动读取或迁移，切换前请先保存需要保留的工作；原浏览器、原地址中旧版本的数据仍留在原处。
- 4.0.0 不读取旧前缀备份、旧分享包和旧环境变量；旧目录与旧库应完整备份后离线保留用于回滚。
- 便携包更新和回退的完整操作，只按[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)执行，不要凭本页的摘要操作。
