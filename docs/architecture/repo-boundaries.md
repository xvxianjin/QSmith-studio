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

## 契约

<!-- S5 id=3 source=AGENTS.md L5 owner=repo:docs action=迁 type=契约 -->
### L5 · 契约

- 本仓库作为用户自己的独立项目维护，面向用户自己的代码库与发布目标；不以给上游提交 PR 为开发目标，不自动向上游推送、提交 PR 或同步。保留原许可证与必要署名，提交、推送和发布继续遵守用户授权边界。

<!-- S5 id=17 source=AGENTS.md L25 owner=repo:docs action=迁 type=契约 -->
### L25 · 契约

- **后端**：Python + FastAPI。

<!-- S5 id=19 source=AGENTS.md L27 owner=repo:docs action=迁 type=契约 -->
### L27 · 契约

- **数据库**：SQLite + SQLAlchemy（轻量级，数据存储在本地 `.db` 文件中）。

## 桌面宿主与本地服务边界

- **宿主与分发边界**：`desktop/` 保存 C# WinForms + WebView2 宿主源码、清单和 `desktop/build-config.json`；可执行文件由内部构建工具 `scripts/build_desktop_host.py` 生成 `QSmith Studio.exe` 与 `desktop-runtime/`，随 Windows 正式包发布，源码、构建脚本、缓存和开发产物不进入便携包。宿主使用系统已安装的 Microsoft Edge WebView2 Runtime，不捆绑 Chromium；缺失时按提示安装或回退 `启动题库系统.bat` 浏览器模式。宿主版本与 IPC 协议版本独立于应用版本，发布清单记录宿主版本、IPC 版本、构建配置与文件哈希。
- **进程与协议边界**：宿主不包含题库业务逻辑，只通过 UTF-8 JSON-lines v1 协议启动并驱动标准库边车 `scripts/desktop_service.py`；边车借助 `scripts/local_lifecycle.py` 管理 Python 服务。宿主只允许加载精确同源的本地服务来源（开发版允许指定 `--dev-url` 来源），发布版固定禁用 `--dev-url` 和远程调试。协议帧、日志、URL、命令行与错误对话框不得出现本地 Token、页面内容或题干；真实 Token 仍仅用于既有 HTTP 请求头。
- **生命周期与更新边界**：`local_lifecycle.py` 与 `qsmith/runtime/release_policy.py` 都是纯标准库模块，可被更新器扁平复制；`qsmith` 不反向导入 `scripts.*`。单实例与状态由项目根目录下的桌面锁、更新锁、运行锁和归属标记约束；启动器/更新器不以旧 PID 作为控制依据，也不自动停止已有服务。浏览器启动的服务仅在用户明确确认接管后由宿主负责关闭；更新使用独立运行目录和事务备份/回滚/中断恢复，受保护数据路径（数据库及 WAL/SHM、`.env`、上传、备份、`.system_generated` 等）不参与替换。`.system_generated/webview2/` 是桌面专属配置，不进入完整备份、恢复、发布包或更新。
- **信任与验证边界**：一键更新只接受固定仓库 GitHub Release 的 HTTPS 附件与同 Release `.sha256`，用于防止传输损坏和配置错误，不等于发布者签名；发布签名与离线信任根留作后续增强。Windows CI 在干净工作区实际编译开发版宿主、校验 PE/产物并运行桌面/边车/生命周期/发布策略与更新测试；本地宿主构建和测试使用合成数据，不能替代真实发布包与线上 Release 校验。
