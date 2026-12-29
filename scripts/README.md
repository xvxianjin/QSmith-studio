# scripts

## 职责

`scripts/` 放薄 CLI、本地服务生命周期、桌面边车、桌面宿主构建、发布构建和治理检查。除明确要求独立运行的模块外，它们调用 `qsmith/` 的公开能力，不复制业务实现。

## 模块

| 文件 | 职责 |
|---|---|
| `local_lifecycle.py` | 标准库本地服务生命周期：端口记忆、健康探测、所有权判定（`owned`/`external`/`orphan`）、启动/等待/优雅关闭、`launcher`/`runtime`/desktop/update 文件锁、`desktop-owner.json`、`pending-restart.json` 与重启入口解析；不导入 `qsmith` 或其他 `scripts` 模块，可被更新器扁平复制运行。 |
| `desktop_service.py` | 桌面边车（标准库）：在 stdin/stdout 上使用 JSON-lines 协议管理服务启动、接管、端口确认、关闭与更新交接；协议输出独占原 stdout，日志走 stderr/`.system_generated/desktop.log`；由 `QSmith Studio.exe` 启动，不作为用户入口。 |
| `build_desktop_host.py` | 内部桌面宿主构建工具（标准库，仅在 Windows 编译）：读取 `desktop/build-config.json`，校验并缓存固定 WebView2 SDK，编译 C# 宿主，输出 `QSmith Studio.exe` 与 `desktop-runtime/`；发布时由 `build_release` 调用 `ensure_host_for_release`。不进入便携包。 |
| `build_release.py` | 源码专用 Release 构建器：固定运行时校验、显式白名单复制、发布策略与最终 ZIP/清单/校验和验证；Windows 包含桌面宿主，macOS 不包含；不进入便携包。 |
| `apply_update.py`、`release_overlay.py` | 便携包更新器与覆盖层校验：使用共享 `release_policy` 与 `local_lifecycle`，执行事务备份、原子替换、失败回滚和中断恢复；更新器运行时从独立扁平目录加载这些模块。 |
| `build_tailwind.py`、`governance/` | 源码维护与治理检查工具，不进入便携包。 |
| `annotation_batches.py` | 公开的离线教学标注批处理 CLI（导出、预检、校验、复核绑定与应用），写入前创建并验证完整备份；属于正式功能，随源码跟踪并进入便携包脚本清单。 |

## 入口

从仓库根目录使用 `python -m scripts.<模块名>`；发布构建入口和课程运行时清单以 `scripts/build_release.py` 为准。

## 依赖

构建和发布脚本依赖项目 Python 环境与 `qsmith` 包；`local_lifecycle.py`、`desktop_service.py` 以及更新器运行所需模块只依赖标准库。`.gitignore` 中精确列出的本机批处理工具只保留在本机，不随公开仓库或便携包分发；`annotation_batches.py` 是公开的正式 CLI，随源码和便携包脚本清单发布。

## 验证

治理检查命令与退出码见 `docs/architecture/governance.md`；发布与隐私边界见 `docs/architecture/release-privacy.md`。脚本与桌面的专项验证入口为：

```bash
python scripts/build_desktop_host.py --check
python -m pytest --noconftest tests/test_build_desktop_host.py tests/test_desktop_service.py tests/test_local_lifecycle.py tests/test_windows_launcher.py tests/test_release_policy.py tests/test_update_transaction.py -q
python -m scripts.governance.check all
```

`--check` 与真实宿主编译需要 Windows、.NET Framework 4.8 编译器和已校验的 WebView2 SDK 缓存；其他平台只运行适用的标准库测试。治理与发布守卫命令不在此复制完整清单。

## 验证与执行约束

- 发布暂存树与最终 ZIP 必须包含课程注册、课程目录树、物理目录加载、物理省份组、卷结构校验、更新源模块、前端课程切换脚本、课程资源、AP 2027 物理目录、国内物理省份组资源及六套数学目录；由 `scripts.build_release.COURSE_RUNTIME_FILES` 统一声明并使用现有清单哈希验证。更新源专项为 `tests/test_update_source.py`，物理目录专项为 `tests/test_physics_curriculums.py`，省份组专项为 `tests/test_physics_groups.py`，发布专项为 `tests/test_release_hardening.py`。

## 模块维护约束

- **打包脚本 (`scripts/build_release.py`)**：构建 Windows (`QSmith-Studio-Windows-x64.zip`，内嵌 Python 3.10 + 依赖 + `.bat`) 与 macOS (`QSmith-Studio-macOS.zip`，含 `.command`) 发布包。Python 嵌入运行时、官方 CPython NuGet 包与 Microsoft VC++ 运行库 VSIX 必须使用默认 TLS、固定可信 SHA-256 和原子下载，缓存每次复验；VC++ 运行库固定为 Visual Studio 2026 Stable `Microsoft.VC.14.51.CRT.Redist.X64.base` 14.51.36247，仅允许从正式 `VC\\Redist` x64 目录提取未修改的 `msvcp140.dll`、`vcruntime140.dll` 与 `vcruntime140_1.dll`，禁止 `debug_nonredist`/preview 文件进包，并须遵守 Microsoft Visual Studio 再分发许可。三枚 DLL 的包级/文件级 SHA-256、x64 架构、暂存目录及最终 ZIP 缺一不可，Windows CI 须用内嵌 `python.exe -B` 实际导入 `greenlet`、PyMuPDF 与 `pdf_inspector`，禁止验证过程生成 `__pycache__` / `.pyc` 污染发布暂存目录。Windows 的 `python310._pth` 必须同时显式包含应用根目录 `..`、`site-packages` 与 `import site`。Windows 启动器必须由构建器跨平台规范化为无 BOM 的 7-bit ASCII CRLF，并在暂存目录和 ZIP 内各校验一次；`scripts/windows_launcher.py`、`scripts/apply_update.py` 与共享的 `scripts/local_launcher.py` 必须进入应用白名单和最终清单，后者同时用于 macOS。应用文件采用显式白名单，禁止测试、隐藏、数据库、日志和上传残留。打包前必须解析 Release 关键函数的类型注解，构建后执行源码/运行时 smoke，写入 `RELEASE-MANIFEST.json`，完成 ZIP CRC、清单内文件 SHA-256 与外部 `.zip.sha256` 校验。任何异常必须以非零状态退出并删除部分产物。

- **依赖运行时净化**：Release 构建仅按 `scripts/build_release.py` 中的显式审查清单移除固定依赖 wheel 携带的非运行时测试/代理文档目录（如 `certifi`、`colorama`、`fastapi`、`greenlet`）；Word 模板所需的 `.rels` 关系元数据必须保留并纳入清单校验。

- **显式白名单与隐私边界**：根文件按平台白名单复制；`qsmith/` 只收审查过的 `.py` 与 `qsmith/resources/` 下的已审 JSON/TXT 资源（`README.md`/`contract.md` 等文档不进包）；`scripts/` 使用显式清单，运行期需要的 `local_lifecycle.py`、`desktop_service.py`、更新器和发布覆盖层必须在清单内，`build_desktop_host.py`、`build_release.py`、`build_tailwind.py`、`governance/` 和 `README.md` 等内部工具不入包；`static/` 按已审目录与后缀分层放行，`templates/` 只收审查过的模板后缀。Windows 额外包含 `QSmith Studio.exe` 与 `desktop-runtime/` 下的固定 SDK 文件和许可/声明文件；macOS 不得出现 Windows 宿主文件。
- **链接、敏感变体与 ZIP 边界**：公共策略 `qsmith/runtime/release_policy.py` 拒绝符号链接、目录联接/重解析点和越界路径；按大小写不敏感规则拒绝 `.env`/`.env.*`/`*.env.local`、数据库及 `-wal`/`-shm`/`-journal` 变体、`*.log`、`*.failed_attempt`、`*.pdf`/`*.zip`/`*.tar`/`*.tar.gz`/`*.tgz`/`*.7z`、`*.pyc`/`*.pyo`、隐藏状态文件和未审上传目录；拒绝重复路径、大小写冲突和文件/目录前缀冲突；ZIP 校验拒绝绝对路径、`..`、反斜杠、符号链接成员、超量成员、超限解压尺寸/压缩比和 CRC 错误。暂存树与最终 ZIP 都要校验，测试使用合成敏感文件与 canary 内容确认不会进入产物；Git 忽略检查不能替代发布构建校验。
- **桌面宿主与开发构建**：`desktop/` 只保存 C# 源码、清单和 `build-config.json`，不进入便携包；`scripts/build_desktop_host.py --dev` 输出到被忽略的 `dist/desktop-host-dev/`，行内构建缓存位于被忽略的 `.build_cache/desktop/`。正式发布入口（`build_release.main`）要求 Windows 包包含宿主并调用 `ensure_host_for_release`，仅在 C# 源码、宿主资源、`desktop/build-config.json`、WebView2 SDK 或 IPC 协议变化且缓存失效时重编译；缓存缺失或损坏且工具链/SDK 不可用时明确失败，不产出缺少宿主的 Windows 正式包。
