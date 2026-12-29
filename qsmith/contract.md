# qsmith 包契约

本文件规定 `qsmith/` 的包边界、命名与数据断代规则；单包细节见各子包的 `README.md` 与 `contract.md`。

## 命名与数据断代

- 产品标识统一使用 QSmith：数据库为 `qsmith.db`（含 `-wal`/`-shm`），完整备份为 `qsmith-backup-*.zip`，分享包格式为 `qsmith-library-transfer`，内容锁 ID 以 `QSMITH_` 开头，环境变量为 `QSMITH_*`；浏览器 localStorage 持久化键统一使用 4.0.0 新命名空间 `qsmith_v4_*`（包括令牌缓存、主题与 OCR 偏好、自定义模型、草稿、选题篮、导入会话、项目任务、更新记录和分类面板偏好）。Cookie 与服务端令牌文件仍使用 `local_token`，不属于 localStorage。
- 改名前的旧数据库、旧备份、旧分享包、旧浏览器 localStorage（包括 3.x 已使用过的 `qsmith_*` 键及主题/模型/OCR 偏好键）与旧环境变量不自动读取、写入或迁移，也不作为回退来源；升级前须先完整备份原目录和原数据库。
- 当前应用版本为 `4.0.0`，由 `qsmith.__version__` 提供；桌面宿主版本独立维护（`desktop/build-config.json`，当前 `1.0.0`）。

## 包边界

- `main.py` 保留 `uvicorn main:app` 启动入口并导出 `qsmith.app` 创建的应用；环境加载、FastAPI 装配、路由注册和生命周期由 `qsmith/app/__init__.py` 负责，业务实现放在 `qsmith/`。
- `paths.py` 和 `__init__.py` 固定在顶层：前者锚定所有持久化和捆绑路径，后者持有版本号与仓库常量。
- 每个领域包拥有自己的实现、`README.md`、必要时 `contract.md` 和专项测试。包之间不复制供应商判断、迁移版本、路径常量或业务规则。
- `resources/` 是只读捆绑资源；运行时代码通过加载器读取，不把用户数据写回资源目录。
- `.env`、`.env.*` 与 `.system_generated/` 由 Git 忽略，环境模板同样不入库；用户配置通过设置页写入本地 `.env`。

## 导入方向

- 允许：`main.py → qsmith.app → 领域包 → paths`；领域包之间按职责单向依赖。
- 禁止：领域包导入 `main` 或 `uvicorn`；`paths.py` 导入业务模块；测试通过导入 `main` 来间接初始化正式数据库。
- `runtime` 与 `storage` 的依赖例外仅为纯常量：`runtime.health` 读取 `storage.db_migrations.LATEST_SCHEMA_VERSION`，`storage` 读取 `runtime.processing_limits` 的容量策略。
- import 不应启动服务、下载外部资源、创建正式数据库或写用户目录。

## 数据路径与测试隔离

- 所有持久化路径从 `qsmith.paths` 获取，以 `PROJECT_ROOT` 为锚点；禁止 `os.getcwd()`、`./data_backup` 或“脚本目录即数据目录”的隐式假设。
- 工作树根禁止 import `main`/`uvicorn`，禁止触发正式 `init_db`、迁移或元数据初始化。
- 冒烟和全量测试在独立源码副本执行，并显式断言 `PROJECT_ROOT`、`DATABASE_FILE` 和元数据路径落在副本内；副本使用独立 `TEMP`。
- 发布树和隐私检查分别验证文件白名单与 `.gitignore`，不能用同一份规则互相替代。

## 文档与治理

- 包级 `README.md` 必须包含“职责、入口、依赖、验证”四节；模块 docstring 说明静态职责。
- 文档只保留一个事实来源：路径、版本、schema 版本和发布清单分别由代码常量与治理脚本维护，文档引用而不复制。
- 治理检查入口为 `python -m scripts.governance.check all`；新增包或改变导入方向时同步更新本文件和对应包文档。
