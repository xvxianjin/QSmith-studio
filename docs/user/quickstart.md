# 快速开始与依赖

可在 [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest) 下载正式便携包：Windows x64 包内置 Python 运行时，解压后双击 `QSmith Studio.exe` 启动原生窗口（使用系统 WebView2 Runtime，不捆绑 Chromium；Windows 11 通常自带，缺失时按提示安装或回退 `启动QSmith Studio.bat` 以浏览器方式运行），首次启动会在桌面和开始菜单创建指向 exe 的快捷方式。`启动QSmith Studio.bat` 继续保留为浏览器、诊断和故障回退入口。macOS 包需本机已安装 Python 3.10 及以上，解压后双击 `启动QSmith Studio.command`。也可以直接从源码运行：

从旧版本升级到 4.0.0 是破坏性命名升级：新版使用全新的 `qsmith.db` 数据库、`qsmith-backup-*.zip` 备份和 `QSMITH_*` 环境变量，不读取也不自动迁移旧库、旧备份、旧分享包、旧 localStorage 或旧环境变量。请先完整备份旧目录与旧库并离线保留用于回滚，再把新版解压到新目录安装，详见[升级、备份与回退](upgrade.md)。

## 源码运行

要求 Python 3.10 及以上。

建议在独立虚拟环境中安装依赖。

```bash
git clone https://github.com/xvxianjin/QSmith-studio.git
cd QSmith-studio
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell
# .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

参与开发或运行测试时改装开发依赖：

```bash
python -m pip install -r requirements-dev.txt
```

开发调试时可用 Uvicorn 启动并启用代码变更自动重载：

```bash
python -m uvicorn main:app --reload
```

浏览器打开 `http://127.0.0.1:8000`。也可以双击 `启动QSmith Studio.bat`（Windows，浏览器模式）或 `启动QSmith Studio.command`（macOS）。依赖版本已锁定；升级依赖后要重跑测试和 `python -m pip check`。

开发桌面宿主（仅 Windows）：先按上面启动后端并保持监听 `http://127.0.0.1:8000`，另开终端执行 `python scripts/build_desktop_host.py --dev` 构建开发版宿主（首次会下载并校验固定版本的 WebView2 SDK，缓存位于 `.build_cache/desktop/`），再运行 `dist/desktop-host-dev/QSmith Studio.exe --dev-url http://127.0.0.1:8000 --devtools`。开发版 `--dev-url` 直接连接已有服务，不启动边车，也不接管或关闭该服务。普通业务、前端或模板改动不需要重建宿主；只有修改 `desktop/` 下的 C#/宿主资源、`desktop/build-config.json`、WebView2 SDK 配置或 IPC 协议时才需重建。发布构建由 `scripts/build_release.py` 调用 `ensure_host_for_release` 复用校验通过的宿主缓存。

## 启动器与端口

V3.0.3 起的启动器默认使用 `8000`，并优先复用本目录已经运行的题库。更新后如果旧服务还在，启动器会打开旧服务，或提示你先在原网页正常关闭，不会直接再开一份。

端口被其他应用占用时，浏览器启动器会建议一个可用端口，只有明确输入 `y` 才切换并记住，下次优先使用记住的地址；桌面宿主则弹出原生确认。需要固定端口时设置环境变量 `QSMITH_PORT`：固定端口不会自动漂移，冲突时桌面提示不可切换并停止启动。4.0.0 起端口、更新、容量等配置键统一为 `QSMITH_*`，旧前缀环境变量不会读取，请在本地 `.env` 或系统环境中按需重设；直接用 Uvicorn 启动仍要写 `--port`。

浏览器草稿、选题篮和未保存的卷面按地址与浏览器配置分别保存。换端口、从系统浏览器切到桌面窗口都不会自动搬迁这些数据，原内容还在原浏览器、原地址；4.0.0 使用新的浏览器存储键，旧版本 localStorage 草稿、选题篮与导入会话也不会自动读取，切换或升级前先保存需要保留的工作。

## Windows 桌面应用

- **启动与单实例**：Windows 发布包以 `QSmith Studio.exe` 为主入口，程序根目录另有 `desktop-runtime/` 运行文件和 `.system_generated/webview2/` 用户数据目录。单实例按项目根目录隔离，再次启动会聚焦已有窗口。不同目录中的便携副本互不等同。
- **版本**：应用版本（当前 4.0.1）与桌面宿主版本（当前 1.0.0）独立；宿主与 IPC 协议版本见 `desktop/build-config.json` 和包内 `RELEASE-MANIFEST.json`。普通 Python/JS/模板发版可复用已校验的宿主，不必重建 exe。
- **关闭与停服**：关闭窗口或点击页面内“关闭题库”时，桌面模式统一走宿主关闭流程；有未保存编辑或活动任务时先弹出原生确认（默认“取消”），不会静默丢数据。正常关闭会优雅停止本项目服务，并等待服务进程退出、运行锁和端口释放，不留下后台服务。
- **已有服务**：如果本目录的服务已由 `启动QSmith Studio.bat` 或浏览器方式启动，桌面宿主会提示选择“接管”或取消。取消不会停止该服务，可继续在原浏览器使用；只有明确确认接管的外部服务才会在关闭桌面窗口时停止。
- **数据与 WebView2**：数据库、`.env`、`static/uploads/`、`data_backup/`、`venv/` 仍保存在程序旁边，不拆分数据目录。`.system_generated/webview2/` 是桌面 WebView2 的用户数据，不进入完整备份/恢复、发布包或更新；完整备份也不包含浏览器草稿、选题篮、导入会话和本地 Token。旧系统浏览器或旧版本的 localStorage 不会自动迁移到桌面窗口，切换前请先保存需要保留的草稿，或回到原浏览器、原地址继续使用原数据。
- **日志与排查**：宿主日志位于 `.system_generated/desktop-host.log`，边车日志位于 `.system_generated/desktop.log`，服务日志位于 `.system_generated/server.log`，更新日志位于 `.system_generated/updates/update.log`。日志只记录阶段和错误类型，请勿把含密钥、Token 或题文的文件发给他人。
- **常见故障**：缺少 WebView2 Runtime 时按提示安装 Microsoft Edge WebView2 Runtime，或改用 `启动QSmith Studio.bat` 浏览器模式；端口被占用时按提示切换候选端口，固定 `QSMITH_PORT` 则需释放端口或改配置后重启；服务启动失败先查看 `server.log`；更新失败或中断见[升级、备份与回退](upgrade.md)。

## 运行依赖

### LaTeX（按需）

只做题目录入、公式预览、题库检索、AI 解答和 LaTeX 源码包导出，不需要装 LaTeX。要用 TikZ 几何图编译预览或一键导出高清 PDF 试卷，才需要本地的 `xelatex` / `pdflatex`：

- macOS：推荐 [MacTeX](https://www.tug.org/mactex/)（安装包约 5 GB），国内可用[清华大学镜像](https://mirrors.tuna.tsinghua.edu.cn/CTAN/systems/mac/mactex/)。
- Windows：推荐 [TeX Live](https://www.tug.org/texlive/)（ISO 镜像约 5 GB），国内可用[清华大学镜像](https://mirrors.tuna.tsinghua.edu.cn/CTAN/systems/texlive/Images/)；也可以选 MiKTeX。

安装后确认终端能直接调用 `pdflatex` 和 `xelatex`，也就是已经加入 `PATH`。没有本地 LaTeX 时，TikZ 源码和 LaTeX 源码仍可保存、导出，只是后台编译 PDF 会受限。

### Word 导入

导入 `.docx` 不需要安装 Microsoft Word 或 MathType。程序会转换常见 OMML 公式，并用 `olefile` 和 MTEF v5 记录树解析 MathType 结构；普通数字 `32`、拉丁字母 `p` 不会被旧字符规则误判。超链接、修订文字、Symbol 字符、表格和原图会递归保留。拆卷报告会分别列出结构转换、内嵌 LaTeX、有限兼容和需人工核对的数量。

### Word 可编辑公式导出

导出带可编辑公式的 Word 时，优先使用本机已有的 Pandoc。首次导出若没检测到，经你确认后会从官方 GitHub Release 下载安装，SourceForge 作为备用线路；安装包通过固定 SHA-256 校验后继续导出。整个过程不需要管理员权限，也不需要手动改 `PATH`。

### 处理时限与容量

普通 AI 请求默认等待 15 分钟（900 秒），文档识图、拆卷和来源核验默认 30 分钟（1800 秒），本地 PDF 每遍编译、Word 转换和原 Word 渲染各允许 5 分钟。超时后结果未知的远端请求不会自动重发。

以下配置都能在网页“设置 → 高级设置”修改，保存后重启服务生效：

- **AI 请求超时**：普通 AI 与文档 AI 均取 `60`–`7200` 秒。
- **容量与并发**：图片/文档大小上限、图片像素、PDF 页数、文档线程与排队、PDF 识图并发。

超出范围的输入会被拒绝。PDF 识图并发取 `1`–`12`，控制普通 PDF 请求的总并发门，并与辅助核验共享名额；独立解压、渲染和图像证据的安全预算不受这些值影响。默认 PDF 上限 30 MiB、80 页。

以下配置只保留在本地 `.env`，普通用户无需修改：

| 键 | 作用 | 默认 |
|---|---|---|
| `QSMITH_UPDATE_REPO` | 更新检查仓库 `owner/repo`；源码留空不检查，正式便携包留空时使用本项目仓库 | 空 |
| `QSMITH_MAX_NORMALIZED_IMAGE_MIB` | 图片规范化后的上限 | `20` MiB |
| `QSMITH_MAX_TEXT_SOURCE_MIB` | TeX/Markdown 文本源上限 | `5` MiB |
| `QSMITH_CLASSIFY_MAX_IMAGES` | 单次分类最多图片数 | `4` |
| `QSMITH_CLASSIFY_IMAGE_MIB` | 分类单图上限 | `4` MiB |

4.0.0 起配置键统一为 `QSMITH_*`；旧前缀环境变量不会自动读取或回退，请在本地 `.env` 或系统环境中按需重设。

配置模型和密钥见[模型与 API 配置](ai-models.md)。
