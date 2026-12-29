# 路径、版本与资源单一来源

同一事实只在一个地方维护。文档可以引用，但不能复制出第二份会各自漂移的定义。

## 路径

所有持久化文件和捆绑资源路径都从 `qsmith.paths` 获取，并以 `PROJECT_ROOT` 为锚点。禁止新增依赖当前工作目录的 `./data_backup`、`os.getcwd()`，或“脚本所在目录就是数据库目录”的隐式假设。这样从任意目录启动服务和 CLI，访问的仍是同一份数据。

模块搬迁时，`qsmith/paths.py` 和 `qsmith/__init__.py` 保留在顶层，不随领域子包下沉。

## 版本

全局版本号只定义在 `qsmith/__init__.py` 的 `__version__`。README、文档和发布说明引用版本时要和它核对，但不要另建一份版本常量。

Windows 桌面宿主版本（当前 `1.0.0`）与 IPC 协议版本只定义在 `desktop/build-config.json`，由 `scripts/build_desktop_host.py` 编译进宿主并写入发布清单；它们与应用版本独立，不另建第二份常量，也不要求每次应用发版都重建宿主。

修改版本号必须有明确需求。Git Tag、GitHub Release、Release 草稿和附件由维护者按发布流程管理，不随意移动、删除或覆盖已发布版本。

## 课程与教材资源

- 学科与课程的稳定身份在 `qsmith/resources/courses.json`，由 `qsmith.curriculum.courses` 按完整的 `subject/course_id/curriculum_id/revision` 校验。
- 六套数学教材名称和内容只从 `curriculums.py` 及其 JSON 资源读取，不复制第二套数学目录。
- 物理目录、省份组和知识点资源都在 `qsmith/resources/` 下；物理路径保持不动。
- 课程的 revision 是捆绑资源的内容摘要，进程内固定，不表示本机自定义教材版本。

这层的具体字段和校验规则以 `qsmith/curriculum/README.md` 与 `contract.md` 为准。文档只解释资源位置和边界，不重抄目录数据。

## 配置

配置项分两层：网页“设置 → 高级设置”可修改的容量、并发与超时，由 `qsmith/runtime/processing_limits.py` 和 `qsmith/runtime/ai_timeouts.py` 提供可选值与范围；其余维护者参数只写在 `docs/user/quickstart.md` 的表格里。实际 `.env` 由用户在本机维护，所有 `.env` 文件（含模板）都不进入 Git；默认值以代码中的 `LIMIT_SPECS`、`TIMEOUT_FIELDS` 为准，不在多处重复。

## 文档

- 仓库级边界、路径单一来源和跨模块维护约定见[仓库级边界](repo-boundaries.md)与[模块职责与分包](modules.md)。
- 模块内部规则只写在 `qsmith/<模块>/README.md` 或 `contract.md`；同一规则不另建平行说明。
- 根 `README.md` / `README_EN.md` 只做项目介绍、最短启动和导航。
- 用户操作在 `docs/user/`，架构边界在 `docs/architecture/`，AI 只读取题在 `docs/user/agent-read-api.md`。
- 便携包新目录安装、Python 环境迁移和数据库回退的流程与顺序只写在[QSmith Studio 覆盖升级说明.txt](../../QSmith%20Studio%20覆盖升级说明.txt)；`docs/user/cli.md` 只列命令，不复述流程。源码 Git 更新只列必要命令，不复制 txt 的升级步骤。
