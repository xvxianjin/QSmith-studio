# qsmith 包契约

本文件规定 `qsmith/` 的包边界和迁移期兼容规则；单包细节见各子包的 `README.md` 与 `contract.md`。

## 包边界

- `main.py` 是唯一的 `uvicorn main:app` 入口，负责加载 `.env`、装配 FastAPI、注册路由和启动生命周期；业务实现放在 `qsmith/`。
- `paths.py` 和 `__init__.py` 固定在顶层：前者锚定所有持久化和捆绑路径，后者持有版本号与仓库常量。
- 每个领域包拥有自己的实现、`README.md`、必要时 `contract.md` 和专项测试。包之间不复制供应商判断、迁移版本、路径常量或业务规则。
- `resources/` 是只读捆绑资源；运行时代码通过加载器读取，不把用户数据写回资源目录。

## 导入方向

- 允许：`main.py → 领域包 → paths`；领域包之间按职责单向依赖。
- 禁止：领域包导入 `main` 或 `uvicorn`；`paths.py` 导入业务模块；测试通过导入 `main` 来间接初始化正式数据库。
- `runtime` 与 `storage` 的依赖例外仅为纯常量：`runtime.health` 读取 `storage.db_migrations.LATEST_SCHEMA_VERSION`，`storage` 读取 `runtime.processing_limits` 的容量策略。
- import 不应启动服务、下载外部资源、创建正式数据库或写用户目录。

## 兼容 shim 与退出条件

B1–B10 期间，旧顶层路径保留显式 re-export shim。每个 shim 必须满足：

1. 从新路径按名称导入，不在 shim 内复制实现或维护第二份可变状态；
2. 声明 `__all__`，覆盖原模块的公开和测试所需导出；
3. 在所属包的 `README.md` 登记导出符号、当前调用方和退出条件，并在 shim 文档字符串中写明迁移批次。

退出条件统一为：B10 验收后，旧路径的生产、脚本、测试和发布引用归零，新路径导出稳定，主 Agent 才可裁定删除。删除前不得先移除 shim 再等待调用方修复。

## 数据路径与测试隔离

- 所有持久化路径从 `qsmith.paths` 获取，以 `PROJECT_ROOT` 为锚点；禁止 `os.getcwd()`、`./data_backup` 或“脚本目录即数据目录”的隐式假设。
- 工作树根禁止 import `main`/`uvicorn`，禁止触发正式 `init_db`、迁移或元数据初始化。
- 冒烟和全量测试在独立源码副本执行，并显式断言 `PROJECT_ROOT`、`DATABASE_FILE` 和元数据路径落在副本内；副本使用独立 `TEMP`。
- 发布树和隐私检查分别验证文件白名单与 `.gitignore`，不能用同一份规则互相替代。

## 文档与治理

- 包级 `README.md` 必须包含“职责、入口、依赖、验证”四节；模块 docstring 说明静态职责。
- 文档只保留一个事实来源：路径、版本、schema 版本和发布清单分别由代码常量与治理脚本维护，文档引用而不复制。
- 治理检查入口为 `python -m scripts.governance.check all`；新增包或改变导入方向时同步更新本文件和对应包文档。
