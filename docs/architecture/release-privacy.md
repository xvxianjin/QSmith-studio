# 发布与隐私边界

## 哪些文档进 Git

`docs/` 默认忽略，只精确放行三类内容：

- `docs/user/agent-read-api.md`
- `docs/images/`
- `docs/user/` 与 `docs/architecture/`

内部计划、升级记录、社区问答整理和 `.工作区/` 下的过程材料只在本地保留，不进入公开 Git。README 需要引用的图片放在 `docs/images/`；不要为了“文档齐全”把本机记录一起放行。

## 哪些本机内容必须忽略

以下内容不能进入公开 Git 或便携包：

- 真实数据库 `.db`、`.sqlite`、`.sqlite3` 及其日志、备份后缀。
- 实际 `.env`、API 密钥、Token。
- `static/uploads/` 中的真实上传图片。
- 完整备份、构建产物、Release 临时目录和本地导出归档（`.zip`、`.tar`、`.tar.gz`、`.tgz`、`.7z` 等）。
- 桌面宿主根目录生成物（`QSmith Studio.exe`、`desktop-runtime/`、`*.pdb`）、`.build_cache/desktop/` 与 `dist/` 输出；源码 `desktop/` 也不进入便携包。
- 本机批处理工具、`scripts/resources/` 协议资料、旧迁移脚本和各自专用测试，按 `.gitignore` 的精确路径保留在本机。

`.gitignore` 不用宽泛的 JSON 或图片规则屏蔽正常运行资源与产品 fixtures。`.env`、`.env.*` 及任何模板文件都由 Git 忽略；用户配置通过设置页写入本地 `.env`，不进入版本库。

发布前用下面两条命令复核：

```bash
git check-ignore --no-index -v docs/user/x.md docs/architecture/x.md docs/plan.md .env qsmith.db
git ls-files -ci --exclude-standard
```

第二条必须没有输出。`docs/user/` 和 `docs/architecture/` 应显示为未忽略，`docs/plan.md`、`.env`、真实数据库应显示为忽略。

## 发布包

`scripts/build_release.py` 维护根文件白名单和 `COURSE_RUNTIME_FILES`，路径与 ZIP 安全规则集中在 `qsmith/runtime/release_policy.py`。发布采用显式正向白名单，而不是只过滤几个已知坏名字：

- **分层放行**：根文件按平台白名单复制；`qsmith/` 只收审查过的 Python 模块和 `qsmith/resources/` 下的已审 JSON/TXT 资源，`README.md`/`contract.md` 不进包；`scripts/` 使用显式清单，运行期需要的 `local_lifecycle.py`、`desktop_service.py`、`apply_update.py`、`release_overlay.py` 在清单内，`build_desktop_host.py`、`build_release.py`、`build_tailwind.py`、`governance/` 和脚本 README 等开发工具排除；`static/` 按审查过的目录与后缀分层放行，`templates/` 只收审查过的模板后缀。Windows 包额外包含 `QSmith Studio.exe` 与 `desktop-runtime/` 的固定文件（WebView2 SDK DLL、`WEBVIEW2-LICENSE.txt`、`WEBVIEW2-NOTICE.txt` 等）；macOS 包不得出现 Windows 宿主。
- **链接与敏感变体**：拒绝符号链接、目录联接/Windows 重解析点、越界路径和 Windows 保留/非法名称；按大小写不敏感规则拒绝 `.env`/`.env.*`/`*.env.local`、数据库及 `-wal`/`-shm`/`-journal` 变体、`*.log`、`*.failed_attempt`、本地导出归档（`.pdf`、`.zip`、`.tar`、`.tar.gz`、`.tgz`、`.7z`）、`*.pyc`/`*.pyo`、隐藏状态文件和未审查上传目录；拒绝重复、大小写冲突及文件/目录前缀冲突。
- **ZIP 与压缩边界**：解压前校验成员路径、拒绝符号链接/特殊成员、检查成员数、单成员与总解压大小、压缩比（限制压缩炸弹）和 CRC；暂存树和最终 ZIP 都校验，最终 ZIP 还复验清单内全部文件哈希与桌面宿主文件元数据。测试使用合成敏感文件、canary 内容和临时构建树确认它们不会进入产物。
- **清单与校验**：构建时校验固定 SHA-256 的官方运行时、Release 白名单、运行时布局和源码 smoke，写入包内 `RELEASE-MANIFEST.json`（含应用版本、平台、清单文件、受保护路径策略、桌面宿主版本/IPC/构建配置哈希/宿主文件），并生成包外 `.zip.sha256`。Windows 正式构建入口要求 `QSmith Studio.exe` 与 `desktop-runtime/` 齐全；宿主可跨应用版本复用校验通过的缓存，IPC 版本不匹配时明确报错。

便携包保留运行、启动、备份恢复和检索所需组件；不包含 `tests/`、`docs/`、测试产物、按 `.gitignore` 排除的本机批处理工具、源码 `desktop/`、`scripts/build_release.py`/`build_desktop_host.py` 或治理脚本。`docs/` 不进入便携包，不等于用户文档不能发布到网页或仓库；这是两个不同的分发面。

发布暂存树和最终 ZIP 都必须包含课程注册、课程目录、物理目录与省份组、卷结构校验、更新源模块、前端课程脚本和课程资源。任何模块移动都要同批修改白名单、`COURSE_RUNTIME_FILES` 和相关 CI 测试，避免出现“CI 绿但发布缺文件”。

`git check-ignore` 只验证 Git 忽略规则，不能替代发布构建；发布验收必须同时通过显式白名单、链接/敏感后缀、清单哈希和 ZIP 校验，以及 `tests/test_release_policy.py`、`tests/test_release_desktop_policy.py`、`tests/test_release_hardening.py` 等合成测试。

## 更新、备份与桌面数据边界

- **受保护数据**：`release_policy.py` 统一声明 `.env`、`.system_generated`（含 `webview2/`）、`data_backup`、`qsmith.db` 及 WAL/SHM、`static/uploads`、`venv` 等受保护路径；发布、显式维护和一键更新只替换白名单内的程序文件，不得改动这些数据。更新器在替换前将旧程序文件备份到 `.system_generated/updates/backups/<事务ID>`，失败回滚；中断恢复先读取事务状态，恢复失败时保留备份并拒绝启动半更新状态。3.x 旧目录不执行原地更新，更新器会在替换前拒绝并保持目录不变。
- **日志与 Token**：`.system_generated/local_token` 的真实值只存在于该文件和内存中；协议帧、桌面/边车/服务日志、更新日志、错误对话框、URL 与命令行都不得包含 Token、密钥、页面内容或题干。更新日志还会对 Token 模式和项目根路径做脱敏处理。完整备份不包含 `.env`、本地 Token、网关/API 密钥、浏览器草稿、选题篮、导入会话或 `.system_generated/webview2/` 桌面用户数据；这些需单独保管。
- **桌面数据隔离**：WebView2 使用 `.system_generated/webview2/` 固定配置目录，与系统浏览器隔离；旧浏览器或旧版本的 localStorage 不自动读取或迁移。该目录不进入完整备份/恢复、发布包或更新；更新时保留原目录。恢复完整备份后需重新保存或另行迁移浏览器/桌面本地草稿。
- **更新信任模型**：一键更新只接受固定仓库 GitHub Release 的 HTTPS 附件与同 Release 的 `.sha256`，并核对清单平台、版本与文件哈希。这能发现传输损坏、错误附件或更新仓库配置错误，但不构成发布者身份认证；发布签名和离线信任根留作后续增强。未签名的 `QSmith Studio.exe` 可能触发 Windows SmartScreen 提示，不能宣称已签名或已实现不可抵赖发布。

## 发布约定

Git Tag、GitHub Release、Release 草稿和附件由维护者按发布流程创建、修改或上传；删除已发布的 Tag 或 Release 前须经维护者确认。发版时必须同时上传 ZIP 与同名 `.sha256` 校验文件，供应用内一键更新校验使用。

## 验证与数据

测试和文档示例使用脱敏数据、临时目录或 fixtures，不读取真实题库、密钥，也不调用付费模型来生成示例。完整备份恢复、分享包和发布校验可以证明清单、哈希和路径边界，不证明真实用户数据一定完整；涉及真实数据的操作仍要先备份。
