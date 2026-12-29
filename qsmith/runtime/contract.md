# runtime 契约

本文件固定 `qsmith.runtime` 的导入边界和可观察行为。包内模块的日常用法见 `README.md`。

## 导入与副作用

- 任意 runtime 模块都不得导入 `main`、`uvicorn`、API 路由或 `qsmith.storage` 的具体实现；唯一例外是 `health.py` 读取 `LATEST_SCHEMA_VERSION` 这个纯常量。
- import 时不启动后台线程、不下载 Pandoc、不访问网络、不创建运行时目录，也不打开数据库会话。
- 环境变量只从 `QSMITH_*` 读取；改名前的旧环境变量不读取、不回退。`env_settings` 是名称校验和读取的统一入口。
- `ai_timeouts` 的配置在首次读取时冻结；同一进程后续 import 不重新读取环境变量。
- `update_source` 只在调用 `get_update_source` 时读取 `QSMITH_UPDATE_REPO`；缺省或格式非法时返回禁用状态；调用方可传入 `default_repo`，仅正式便携包（有 `RELEASE-MANIFEST.json` 且无 `.git`）传入 `PROJECT_REPOSITORY`。
- `self_update` 只接受 GitHub 主机的 HTTPS 附件，必须通过 `.sha256` 与清单平台/版本校验才启动更新器；`POST /api/version/apply-update` 需要当前 `X-QSmith-Launch-ID`。更新只写清单内程序文件，受保护的数据路径不得改动，失败须恢复原文件。

## 发布策略与桌面生命周期

- `release_policy.py` 是发布/更新路径与 ZIP 安全策略的唯一来源，只依赖标准库，无 import 副作用，不读取环境变量、不访问网络、不创建目录；`build_release`、`release_overlay`、`self_update` 与 `apply_update` 必须复用该模块，更新器运行目录以扁平文件复制并独立导入，不能从旧安装目录加载策略模块。
- 策略拒绝符号链接、目录联接/Windows 重解析点、越界路径与不安全名称；按大小写不敏感规则拒绝 `.env`/`.env.*`/`*.env.local`、数据库及 WAL/SHM/journal 变体、日志、失败尝试记录、本地导出归档（`.pdf`/`.zip`/`.tar`/`.tgz`/`.7z` 等）、编译产物、隐藏状态文件和未审上传目录；拒绝重复、大小写冲突及文件/目录前缀冲突；ZIP 校验成员数、单成员/总解压大小、压缩比和 CRC，并在解压前完成成员校验。受保护数据路径至少包含 `.env`、`.system_generated`（含 `webview2/`）、`data_backup`、数据库及 WAL/SHM、`static/uploads` 与 `venv`，发布树和更新目标都不得改动这些路径。
- `qsmith` 不导入 `scripts.*`。`scripts/local_lifecycle.py` 是标准库本地生命周期模块，可被更新器扁平复制；它与 `desktop_service.py` 不导入应用业务实现，调用方传入项目根并自行持有本地 Token。启动器和更新器不读取旧 PID 作为控制或停止依据，不自动停止现有服务；桌面锁、更新锁与运行锁分别限制重复宿主、并发更新和服务状态，锁忙或慢启动超时不得另起第二份；健康检查以 `/healthz` 就绪和实例标识核对为准。
- 桌面宿主与服务所有权通过 `desktop.lock`/`desktop-state.json` 与不含 Token 的 `desktop-owner.json` 标记协调，区分 `owned`/`external`/`orphan` 等状态；外部服务必须由用户明确确认接管后才在桌面关闭时停止。`pending-restart.json` 只用于有效更新交接（须同时有存活更新器的 `updater-ready.json` 握手），宿主检测到后停止自有服务并释放桌面锁；损坏标记或已退出更新器的陈旧标记会被清理后继续启动。更新失败或中断由更新器事务状态回滚/恢复，恢复失败、恢复后仍活跃或状态文件损坏/不可读时必须保留备份并拒绝启动半更新状态。
- 更新信任边界为固定仓库 GitHub Release 的 HTTPS 附件与同 Release `.sha256` 校验，只能防传输损坏、错误附件或仓库配置错误，不是发布者签名；签名与离线信任根留作后续增强，不得在用户文档中宣称已具备发布者认证。宿主版本（`desktop/build-config.json`，当前 `1.0.0`）与应用版本（`qsmith.__version__`，当前 `4.0.1`）独立；清单记录宿主版本、IPC 协议版本、构建配置哈希与宿主文件哈希，应用版本变化不强制重建宿主，但宿主↔边车 IPC 协议必须严格匹配。
- 宿主/边车协议、日志和异常只记录阶段、错误码和受控路径，不记录 Token、页面内容、localStorage、题干或完整命令行；真实 `local_token` 只用于既有 `X-Local-Token` 请求头，任何日志、文档、发布清单和命令行都不得出现 Token 值。

## 任务与锁

- `TaskManager` 的并发上限、排队上限和取消状态由调用方显式配置；取消是协作式的，任务必须自行检查取消信号。
- 任务进入终态后，记录和临时资源由 `iter_completed_futures` 的调用方回收；不得依赖守护线程隐式清理。
- `windows_file_lock` 只提供平台锁原语，不负责重试和业务锁名；调用方必须保证同一路径使用同一把锁。
- 锁的获取与释放必须成对出现，释放失败不能静默吞掉，否则启动器可能重复占用同一实例。

## 验证边界

在独立源码副本运行测试，不能在工作树根 import `main`。测试至少覆盖：环境变量解析与非法值回退、就绪报告只读、任务取消与队列满、更新源缺省禁用、锁释放后可重新获取。

## 生命周期与安全边界

- `/api/version` 的 `project_repo` 和关于页项目主页均取自 `qsmith.PROJECT_REPOSITORY`。`repo` 表示配置的更新仓库。启动器通过项目实例和健康状态识别当前服务。

- **启动器设计优先级（Windows 与 macOS 统一适用）**：本项目是本地轻量工具，启动器以简单、可靠、让用户正常使用为首要目标。检查范围以 Python 版本、必需运行组件和 Python 依赖包是否齐全可用为主；缺失时尽量自动补齐，失败时显示具体原因。只保留直接服务于正常运行的端口冲突提示、重复启动协调和网页就绪等待。禁止因假设性的攻击风险重新引入 PID/进程身份、历史状态、Release 清单或文件哈希等日常启动门槛；辅助记录缺失、损坏或过时不得阻止可用环境启动。此原则不取消应用自身的数据库一致性、备份恢复保护及发布构建检查。

- **跨平台启动入口**：Windows `.bat` 保持无 BOM 的 7-bit ASCII、纯 CRLF，负责选取便携 Python 或源码项目 venv，执行 `python -B -m scripts.windows_launcher` 并返回退出码。Release 缺内置 Python/DLL 时提示补齐完整包；源码继续支持自动建立 venv。macOS `.command` 只寻找可用的项目 Python 或本机 Python 3.10+，再调用 `scripts.local_launcher`。Windows Python 入口转交同一共享启动模块；两端不引入额外三方启动依赖。仓库用 `.gitattributes` 固定 BAT CRLF，构建器须复验暂存文件与 ZIP 原始字节。

- **本地启动简化原则**：两端共享 `scripts/local_launcher.py`，只围绕 Python/依赖准备、打开现有服务和启动服务工作。正常启动不读取旧 PID、不调用 CIM、netstat、lsof，不核验进程创建时间、命令行或进程树，不自动停止任何现有服务。新服务以 `qsmith.paths.project_instance_id` 的目录摘要及实时实例 ID 核对归属后复用，不输出绝对路径；仅在识别缺少目录标识的既有服务时，可读取 `server-state.json` 的 `launch_id` 与实时实例核对，并同时要求本目录运行锁占用和本地 Token 与旧首页匹配，令牌不发送、不打印、不改写。旧记录缺失或损坏只使旧服务归属待确认，不阻止已验证的新服务或空闲环境启动。已运行旧版、启动未就绪或归属待确认的题库不得通过换端口绕过；提示从原网页正常关闭后重启。launcher lock 只防连续双击同时安装依赖；不因锁文件残留而阻塞。应用自身的数据库运行锁与备份保护保持有效。可选 server-state.json 记录 PID/launch_id 便于诊断及上述旧版正向实例核对，PID 永不作为控制依据，写入失败不阻止新服务正常使用。

- **Release 更新契约**：Windows/macOS 日常启动均不执行 Release 清单、文件哈希或历史清单核验，也不自动清理历史发布文件；`scripts.release_overlay` 保留为显式维护工具，构建时的完整性检查仍保留。4.0.0 及之后的 4.x 版本之间，Windows 通过网页设置发起一键更新，由 `qsmith.runtime.self_update` 校验 Release ZIP 与 `.sha256` 后交给 `scripts/apply_update.py` 事务备份、替换白名单程序文件并自动重启；保留 `qsmith.db` 及 WAL/SHM、`.env`、`data_backup/`、`static/uploads/`、`.system_generated/`（含 `webview2/`）与 `venv/`。从 3.x 升级到 4.0.0 必须按根目录 `QSmith Studio 覆盖升级说明.txt` 解压到全新目录安装，旧目录不原地覆盖；更新器检测到 3.x 目录或旧数据库布局时会在替换前拒绝并保持目录不变。macOS 下载完整包到新目录安装。升级后若仍打开旧服务，应先网页关闭再启动。

- 后端接口 `GET /api/version/check-update` 异步拉取 GitHub Releases，比对语义化版本号。

- **文档与测试打包边界**：Git 忽略规则与 Release 打包规则独立；应用复制使用显式白名单，整个 `docs/`、`tests/` 及测试缓存/产物不得进入发布包。`docs` 与 `tests` 均纳入禁止目录，暂存树与最终 ZIP 两层校验发现误带文件时必须拒绝；专项为 `tests/test_release_hardening.py`。`tests/` 的测试源码、浏览器支持脚本及固定 fixtures 保持 Git 跟踪，仅忽略生成截图、缓存和临时产物，供 CI 和其他开发者复现。

- **验证**：运行针对改动的 `python3 -m pytest tests/`（混合插图重点执行 `tests/test_image_layout.py`；原生 PDF 用 `QSMITH_TEST_TIKZ_NATIVE=1 python3 -m pytest --noconftest tests/test_image_layout.py -k "not api"`）、`python3 -m pip check`；JS 改动逐文件执行 `node --check`，macOS 启动器执行 `bash -n 启动QSmith Studio.command`。Release 守卫继续检查 BAT ASCII/无 BOM/CRLF、Windows 平台接口缺失和 CP936 输出。启动器测试使用 `--noconftest`，覆盖旧状态/历史清单损坏仍可启动、现有服务直接打开、依赖补齐、端口冲突、实际错误日志和 Windows venv PID 转发。Windows CI 从最终 ZIP 解压至中文空格路径，放入损坏旧状态与指向无害进程的旧 PID，验证首次启动、重复打开保持同一服务且无关进程仍存活。macOS 用隔离目录和端口实测入口，不能以此替代真实 Windows 10/11 用户机验证。

- Python >=3.11 的源码安装固定 Pillow 13.0.0；Python 3.10 暂留 12.3.0，后者的已知图片解码漏洞仍未修复，不能称全平台安全升级完成。

- Windows CPython 3.10 使用无 marker、无递归 include 的独立 `requirements-windows.txt`。发布守卫必须核对其全部依赖与源码锁的目标选择一致，拒绝宿主 marker、重复依赖和版本漂移；不能仅删除旧守卫使 CI 变绿。Windows 内嵌 Python 升级需另行验证下载哈希、ABI、SQLite、路径文件及原生启动，不在这个过渡补丁中默改。

- 本次不强制 Windows/macOS 解释器迁移，也不提高 Python 3.10 最低要求。macOS 的可用旧 `venv` 继续复用；仅安装新 Python 不会替换 `venv`，无 `venv` 时 `.command` 也可能先选到旧 `python3`，不得承诺双击自动迁移或已获得 Pillow 13。源码/macOS 启动器按 requirements 变化安装依赖，直接启动用户须自行更新依赖。

- macOS Python 3.10 用户的迁移为可选手动流程：确认新解释器支持本机 macOS，保存编辑、完整备份并正常停服；保持原目录、配置、图片、`.system_generated/`、浏览器与网址（含端口）；将旧 `venv` 以未占用名称备存，用新解释器的明确安装路径在原目录创建 `venv`，再双击安装依赖。须回读实际 Python/Pillow 版本并核对题目、图片、草稿；失败保留环境并恢复旧 `venv`，不得误删用户数据或将环境回退等同于数据库降级。README 中英文与包内说明须同步，来源版本和正式下载包边界分别说明。

- 正式 `.github/workflows/ci.yml` 分别承担 Windows Python 3.11 + Pillow 13 的 Windows 应用/原生锁回归、Windows Python 3.10 分享回归及嵌入式包构建/中文空格路径首次启动和重开、Linux Python 3.10/3.14 应用回归。依赖 POSIX 目录文件描述符的外置卷专项 `tests/test_tiered_storage.py` 自行标记仅在 Windows 跳过，由 macOS 发布守卫单独执行，并纳入 Linux 全量回归；各环境结果只证明相应范围。临时验证工作流和去重跳过条件不进入正式 CI；不能把 Windows 3.11 应用通过解释成 Windows 3.10 便携包已升级解释器或修复图片解码漏洞。

- 上传静态路由接收的是 Starlette 的操作系统原生路径；匹配 URL 前缀前只转换原生分隔符，继续使用统一资产校验与恢复锁，不能放宽路径穿越或私有恢复区访问。

- 文档工程的 `.lease` 必须是真正的跨进程共享读/独占删除锁。Windows 使用 `LockFileEx`，不能把 CRT `LK_NBRLCK` 当作共享锁；须验证跨线程嵌套、跨进程读者、删除等待、异常释放和超时。

- Python/JS 源码固定 LF，BAT 固定 CRLF；源码字节契约不得通过改变预期哈希绕过。大段 Node 测试脚本走 UTF-8 stdin，长参数数据使用简短测试 ID，数据与断言不缩减。停止服务式恢复测试在替换数据库前关闭会话并释放连接池。

- Pillow 读取畸形 EXIF 的 `SyntaxError` 统一转为 `InvalidImageError`，上传和 OCR 在请求模型前返回 400；专项包含小型真实 PNG fixture 与受控异常替身，不运行无界资源耗尽样本。
