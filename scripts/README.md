# scripts

## 职责

`scripts/` 放薄 CLI、发布构建和治理检查。它们调用 `qsmith/` 的公开能力，不复制业务实现。

## 入口

从仓库根目录使用 `python -m scripts.<模块名>`；发布构建入口和课程运行时清单以 `scripts/build_release.py` 为准。

## 依赖

依赖项目 Python 环境与 `mathbank` 包；本机批处理工具按 `.gitignore` 精确路径保留，不随公开仓库或便携包分发。

## 验证

治理检查命令与退出码见 `docs/architecture/governance.md`；发布与隐私边界见 `docs/architecture/release-privacy.md`。本文件不维护第二份命令清单。

## S5 迁移：验证与执行约束（原 AGENTS.md）

以下条款按原 `AGENTS.md` 行号迁移，一条只落在这里；参数和命令仍以代码或资源源为准。

<!-- S5 id=9 source=AGENTS.md L11 owner=scripts:release action=检 type=脚本化 -->
### L11 · 脚本化

- 发布暂存树与最终 ZIP 必须包含课程注册、课程目录树、物理目录加载、物理省份组、卷结构校验、更新源模块、前端课程切换脚本、课程资源、AP 2027 物理目录、国内物理省份组资源及六套数学目录；由 `scripts.build_release.COURSE_RUNTIME_FILES` 统一声明并使用现有清单哈希验证。更新源专项为 `tests/test_update_source.py`，物理目录专项为 `tests/test_physics_curriculums.py`，省份组专项为 `tests/test_physics_groups.py`，发布专项为 `tests/test_release_hardening.py`。

## 模块维护约束

- **打包脚本 (`scripts/build_release.py`)**：构建 Windows (`QSmith-Studio-Windows-x64.zip`，内嵌 Python 3.10 + 依赖 + `.bat`) 与 macOS (`QSmith-Studio-macOS.zip`，含 `.command`) 发布包。Python 嵌入运行时、官方 CPython NuGet 包与 Microsoft VC++ 运行库 VSIX 必须使用默认 TLS、固定可信 SHA-256 和原子下载，缓存每次复验；VC++ 运行库固定为 Visual Studio 2026 Stable `Microsoft.VC.14.51.CRT.Redist.X64.base` 14.51.36247，仅允许从正式 `VC\\Redist` x64 目录提取未修改的 `msvcp140.dll`、`vcruntime140.dll` 与 `vcruntime140_1.dll`，禁止 `debug_nonredist`/preview 文件进包，并须遵守 Microsoft Visual Studio 再分发许可。三枚 DLL 的包级/文件级 SHA-256、x64 架构、暂存目录及最终 ZIP 缺一不可，Windows CI 须用内嵌 `python.exe -B` 实际导入 `greenlet`、PyMuPDF 与 `pdf_inspector`，禁止验证过程生成 `__pycache__` / `.pyc` 污染发布暂存目录。Windows 的 `python310._pth` 必须同时显式包含应用根目录 `..`、`site-packages` 与 `import site`。Windows 启动器必须由构建器跨平台规范化为无 BOM 的 7-bit ASCII CRLF，并在暂存目录和 ZIP 内各校验一次；`scripts/windows_launcher.py` 与共享的 `scripts/local_launcher.py` 必须进入应用白名单和最终清单，后者同时用于 macOS。应用文件采用显式白名单，禁止测试、隐藏、数据库、日志和上传残留。打包前必须解析 Release 关键函数的类型注解，构建后执行源码/运行时 smoke，写入 `RELEASE-MANIFEST.json`，完成 ZIP CRC、清单内文件 SHA-256 与外部 `.zip.sha256` 校验。任何异常必须以非零状态退出并删除部分产物。

- **依赖运行时净化**：Release 构建仅按 `scripts/build_release.py` 中的显式审查清单移除固定依赖 wheel 携带的非运行时测试/代理文档目录（如 `certifi`、`colorama`、`fastapi`、`greenlet`）；Word 模板所需的 `.rels` 关系元数据必须保留并纳入清单校验。
