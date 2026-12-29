# QSmith Studio 桌面宿主（Windows）

把本机题库以原生 Windows 窗口运行：C# WinForms + WebView2 外部窗口 + Python 边车（sidecar）管理 uvicorn 服务。桌面宿主只负责窗口、WebView2 安全边界、单实例、服务启停与更新交接；业务、题库数据和本地 Token 仍由现有 Python 服务处理。

## 文件与职责

| 文件 | 作用 |
|---|---|
| `desktop/QSmithStudio.cs` | C# 5 宿主源码（WinForms 窗口、WebView2、侧车 JSON-lines 客户端、Job Object、关闭确认、更新交接） |
| `desktop/app.manifest` | `asInvoker`、Windows 8.1/10/11、PerMonitorV2 DPI、longPathAware |
| `desktop/build-config.json` | 唯一构建配置：宿主版本、IPC 协议版本、编译器/引用、WebView2 SDK 版本/URL/SHA-256、图标尺寸、缓存/输出目录 |
| `desktop/README.md` | 本文档 |
| `scripts/build_desktop_host.py` | 标准库构建脚本：校验配置、下载并校验固定 WebView2 SDK、生成图标/版本资源、增量缓存编译、发布供体打包 |
| `scripts/desktop_service.py` | 标准库边车：JSON-lines 协议，调用 `scripts/local_lifecycle.py` 启动/复用/停止服务 |
| `tests/test_build_desktop_host.py`、`tests/test_desktop_service.py` | 构建脚本与边车的自动化测试（仅临时目录/合成数据） |

宿主版本（`build-config.json: host_version`，当前 `1.0.0`）与题库应用版本解耦；状态协议版本为 `ipc_protocol_version: 1`。

## 构建

需要 Windows、.NET Framework 4.8 的 `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`，以及一次网络下载（或已缓存的安装包）。

```powershell
python scripts\build_desktop_host.py --check     # 校验配置、编译器、SDK 缓存与产物
python scripts\build_desktop_host.py             # 发布版 -> dist/desktop-host/
python scripts\build_desktop_host.py --dev       # 开发版 -> dist/desktop-host-dev/（允许 --dev-url/--devtools）
```

- 构建配置和 C# 源码只从 `desktop/` 读取；修改源码、配置、清单或图标会自动改变构建键并重编译，缓存位于 `.build_cache/desktop/`。
- WebView2 SDK 固定为 NuGet `Microsoft.Web.WebView2 1.0.4402.50`，URL 与 SHA-256 在 `build-config.json` 中固定，下载后逐次校验；`--pin-sdk` 仅用于维护时重新计算/写入校验值。
- 编译命令：`/target:winexe /platform:x64 /optimize+ /debug- /codepage:65001 /win32icon:... /win32manifest:...`；开发版额外定义 `QSMITH_DEV_BUILD`。不产生 `.pdb`。
- 版本资源：`FileVersion 1.0.0.0`、`ProductVersion 1.0.0`、`ProductName QSmith Studio`、`FileDescription QSmith Studio Desktop Host`。
- 图标：从 `static/favicon.png` 用纯 Python 解码/缩放生成多尺寸 `.ico`（16/24/32/48/64/128/256）。

发布目录内容（根目录放入应用 ZIP 根）：

```
QSmith Studio.exe
desktop-runtime/
  Microsoft.Web.WebView2.Core.dll
  Microsoft.Web.WebView2.WinForms.dll
  WebView2Loader.dll
  WEBVIEW2-LICENSE.txt
  WEBVIEW2-NOTICE.txt
```

发布集成使用 `scripts.build_desktop_host.ensure_host_for_release(staging_root, force=False, root=None, config_path=None, cache_dir=None)`：只复制上述 exe 与 `desktop-runtime/` 到 `staging_root`，不会把 `desktop/` 源码、构建脚本、测试或 `.pdb` 放进发布包。工具链或 SDK 不可用时明确报错，不产出半成品。

## 运行

发布版从 exe 所在目录作为项目根目录运行；开发版（`--dev`）未传 `--root` 时会向上查找 `main.py` 与 `scripts/desktop_service.py`。启动顺序：

1. 检查 `desktop-runtime/WebView2Loader.dll` 与已安装的 WebView2 Runtime。缺失 Runtime 时弹原生提示，可选择用 `启动QSmith Studio.bat` 以浏览器方式打开。
2. 单实例：命名互斥量按项目根目录哈希（`Local\QSmithStudio-<hash>`）隔离；再次启动会激活已有窗口。`--dev-url` 使用独立的 `|dev` 作用域。
3. 非开发模式先取得 `.system_generated/desktop.lock`（`FileShare.None`），并写入仅含 `pid/root/host_version/ipc_protocol_version` 的 `.system_generated/desktop-state.json`。
4. 以挂起方式（`CREATE_SUSPENDED`）启动 `python -u scripts/desktop_service.py --root <root>`，加入带 `KILL_ON_JOB_CLOSE | BREAKAWAY_OK` 的 Job Object 后恢复线程；stdin/stdout 走 JSON-lines 协议，stderr 追加到 `.system_generated/desktop.log`，窗口不出现控制台。
5. 边车就绪后宿主只允许打开精确来源 `http://127.0.0.1:<port>`（开发模式为 `--dev-url` 的精确来源）。
6. 首次 `start` 请求时，边车在后台线程调用 `local_lifecycle.ensure_desktop_shortcuts()` 创建或更新指向 `QSmith Studio.exe` / `启动QSmith Studio.bat` 的桌面和开始菜单快捷方式；失败或异常不影响服务启动与协议（仅在测试或设置 `QSMITH_NO_SHORTCUT=1` 时跳过）。

### 宿主命令行参数

| 参数 | 说明 |
|---|---|
| `--root <目录>` | 指定项目根目录（测试/开发用） |
| `--dev-url <url>` | 仅开发版：直接打开本机回环地址，不启动边车/服务，不持有桌面锁 |
| `--devtools` | 仅开发版：允许 F12/DevTools；发布版拒绝该参数 |
| `--python <路径>` | 指定边车/服务使用的 Python（测试用） |
| `--self-test` | 无界面自检：检查运行时、Job Object、单实例作用域，写 `host-self-test.json`（默认在 `.system_generated/`） |
| `--smoke-test` | 无界面协议冒烟：启动边车、完成 `hello`→`query_status`→`shutdown`→退出 0 校验，写 `host-smoke.json` |
| `--smoke-report <文件>` | 指定自检/冒烟报告路径 |

发布版远程调试始终关闭，不向 WebView2 传递 `--remote-debugging-port`，也不允许 `--dev-url`/`--devtools`。

## 状态目录（`.system_generated/`）

| 路径 | 写入者 | 说明 |
|---|---|---|
| `webview2/` | 宿主/WebView2 | 固定 WebView2 用户数据目录 |
| `desktop.lock`、`desktop-state.json` | 宿主 | 桌面前台锁与状态；宿主退出时尽力删除 |
| `desktop-owner.json` | 边车（经 `local_lifecycle`） | 桌面接管服务的所有权标记，仅 `server_instance_id`/`launch_id`（可选 `pid`/`port`），不含 Token |
| `updates/pending-restart.json`、`updates/updater-ready.json` | 更新器 | 更新交接标记与更新器存活握手；损坏或更新器已退出时边车清理陈旧标记后继续启动，活跃更新才进入 UpdateHandoff |
| `desktop-host.log` | 宿主 | 仅阶段、错误码、受控路径；不含 Token、页面内容、题干或完整命令行 |
| `desktop.log` | 边车 stderr | 仅 `[desktop-service] stage=... code=...` 受控日志 |
| `server.log` | uvicorn 子进程 stdout/stderr | 服务日志 |

真实 Token 只存在于 `.system_generated/local_token` 与内存中，用于 `POST /api/shutdown` 的请求头；协议帧、日志、URL、参数和错误对话框中都不出现 Token。

## 边车协议（v1）

传输：stdin/stdout 每行一个紧凑 JSON，UTF-8，`v: 1`。请求带 `id`（字符串或整数）；响应回显同一 `id`，并按 `id` 缓存幂等重发，不重复执行副作用。原始 stdout 文件描述符专用于协议，fd 1 与 `sys.stdout` 被重定向到 stderr。

宿主 → 边车：

```json
{"v":1,"id":"req-1","type":"start","payload":{"host_pid":123}}
{"v":1,"id":"req-2","type":"confirm_port","payload":{"accept":true,"port":8001}}
{"v":1,"id":"req-3","type":"shutdown","payload":{"reason":"user_close"}}
{"v":1,"id":"req-4","type":"query_status","payload":{}}
```

边车 → 宿主事件：`hello`、`ready`、`error`、`service_exited`、`updating`、`shutdown_complete`；响应帧 `type: "response"`（`query_status` 为 `type: "status"`，带 `ok`/`payload` 或 `error.code`/`error.message`）。

- `ready.payload`：`port`、`url`、`mode`（`owned`/`external`/`orphan`）、`launch_id`、`server_instance_id`、`project_instance_id`、`app_version`、`ipc_version: 1`。同一目录已有旧版/浏览器启动的服务时先发 `mode: "external"`；宿主询问用户，选择“接管”后回发 `start`（`takeover:true`），选择“取消”回发 `shutdown`（边车不会停止外部服务）。遗留且所有权标记匹配的服务自动恢复为 `orphan` 并接管。
- 端口占用：边车发 `error`（`code: "port_conflict"`，`preferred`、`proposed`、`warning`），宿主弹原生确认后回 `confirm_port`。固定端口（环境变量 `QSMITH_PORT`）不可切换；用户取消时发 `error`（`code: "port_change_cancelled"`）并退出。
- `shutdown`：优雅停止本次桌面拥有的服务：`POST /api/shutdown`（Token 只在 `local_lifecycle` 内存中使用）并等待子进程退出、`runtime.lock` 释放、端口释放，然后发 `shutdown_complete`。失败不强制结束进程，由宿主提示重试/继续等待/用户确认后强制关闭（关闭 Job Object 即结束整棵进程树）。
- 更新交接：页面在更新接口成功后发送 `{"v":1,"type":"update-started"}`；宿主确认 `updates/pending-restart.json` 合法且 `updater-ready.json` 记录的更新器进程仍存活时立即进入 UpdateHandoff，不再等待边车监控轮询。边车检测到有效交接标记且更新器存活时也会发 `updating`，停止自带服务、发 `shutdown_complete` 并退出；损坏标记或更新器已退出的陈旧标记会被清理并按无更新启动。进入交接后宿主不接受关闭、重复更新或新的弹窗，释放桌面锁后静默退出，让更新器替换文件；若标记尚未出现，宿主忽略该消息并回退到标记轮询。
- 未完成更新恢复：服务启动前由 `local_lifecycle` 的 `start_service()` 检查未完成更新事务并执行恢复；恢复失败、恢复后事务仍活跃或 `state.json` 损坏/不可读时拒绝启动半更新版本，边车通过协议 `error` 返回中文说明和更新日志路径，不把 Token 写入帧或日志。恢复等待上限覆盖更新锁、运行锁等待与回滚时间，避免在回滚途中终止恢复进程。
- 异常退出：服务子进程退出或已接管服务连续不可达时发 `service_exited`，宿主弹原生错误并提供重启/退出。

## 窗口与安全边界

- WebView2 设置：禁用状态栏、缩放控件、捏合/滑动导航、自动填充、密码保存、Host Objects；启用脚本对话框与 WebMessage（仅主窗口）以支持现有 `alert/confirm` 与关闭桥；DevTools 仅在开发版且传 `--devtools` 时启用。通过窗口消息过滤器（`HostMessageFilter`）拦截 F5/Ctrl+R/后退/前进/鼠标侧键/刷新上下文菜单，保留文本编辑与复制粘贴快捷键。
- 导航策略：主窗口与 iframe 只允许 `about:blank`、精确同源 `http(s)://<host>:<port>` 以及同源 `blob:`；其他 `http(s)` 用系统默认浏览器打开，`mailto:` 交给系统处理器，其余协议（`file:`、`javascript:`、`data:`、自定义协议等）阻止。`NavigationStarting`、`FrameNavigationStarting`、`NewWindowRequested` 统一检查。
- 新窗口：同源、`about:blank` 或同源 `blob:` 的 `window.open` 由受控 `PopupWindow` 承载，复用同一 WebView2 环境/配置目录并关联父窗口，使试卷预览的 `document.write`、blob PDF、打印与 `window.close()` 正常工作；外部链接交系统浏览器，其余阻止。主窗口退出时关闭所有子窗口。
- 下载：`DownloadStarting` 弹原生“另存为”，确认后设置保存路径并交由 WebView2 写入；取消即终止下载；中断时提示。
- 页面崩溃：浏览器进程退出时弹原生错误并可重启/退出；渲染进程退出或无响应时提示重新加载或退出。
- 最小化时保守设置 `MemoryUsageTargetLevel = Low`，恢复后还原；不强行挂起以免影响导出/打印。
- WebView2 只加载精确来源 URL；不把 Token 放进 URL 或命令行。

### 页面关闭桥（前端可选实现）

宿主调用页面脚本（缺失时按“无未保存状态”处理）：

- `window.__qsmithCloseState()`：同步返回对象，例如 `{ dirty: bool, reasons: [{message: string}], activeTasks: [{kind: string, state: string}], canFlush: bool }`。宿主最多等待约 2 秒；无响应时询问继续等待或取消。
- `window.__qsmithFlushBeforeClose()`：若 `canFlush` 为真，宿主调用并最多等待 5 秒；返回 Promise 或对象 `{ok: bool, remaining?: [], errors?: []}`。`ok` 表示保存/清理流程是否无错误或超时完成；`remaining` 列出仍需用户决定是否放弃的未保存内容或活动任务，宿主随后弹出“放弃并关闭”确认。宿主注入的包装代码会等待返回值并自动回传 `flush-result`，页面实现无需自行 `postMessage`。
- 页面可发送 `{"v":1,"type":"close-app"}` 主动请求正常关闭流程。
- 页面可发送 `{"v":1,"type":"update-started"}` 通知更新已开始；仅当 `updates/pending-restart.json` 存在时宿主立即进入 UpdateHandoff。
- 任何需要用户确认的未保存状态/运行中任务都会触发原生对话框（默认“取消”）；不会强制中断任务，只有用户在超时对话框中明确确认才强制结束。

## 开发与测试

```powershell
venv\Scripts\python.exe -m pytest tests\test_build_desktop_host.py tests\test_desktop_service.py -q
```

- 边车测试使用临时根目录、合成 HTTP 服务或最小 uvicorn 应用，不读取真实题库、上传、备份、`.env`、密钥或真实 `.system_generated`。
- 宿主 `--smoke-test --root <临时目录> --python <venv python> --smoke-report <文件>` 会真实启动边车进程、走协议并退出；不加载真实题库数据（边车在 `shutdown` 前不会启动 uvicorn）。
- 修改 C# 后先运行 `scripts\build_desktop_host.py --dev --force` 确认 `.NET Framework 4.8` 的 C# 5 编译器无警告/错误。

## 已知限制

- 需要系统已安装 Microsoft Edge WebView2 Runtime（Windows 11 通常自带；缺失时可按提示回退浏览器模式）。
- 未实现窗口级 `TrySuspend`（需要显式 `CoreWebView2Controller`）；最小化只做内存目标提示。
- 开发版 `--dev-url` 直接连接已有服务，不启动边车，也不接管/关闭该服务。
