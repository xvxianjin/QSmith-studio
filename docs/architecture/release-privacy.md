# 发布与隐私边界

## 哪些文档进 Git

`docs/` 默认忽略，只精确放行三类内容：

- `docs/AI_DATABASE_GUIDE.md`
- `docs/images/`
- `docs/user/` 与 `docs/architecture/`

内部计划、升级记录、社区问答整理和 `.工作区/` 下的过程材料只在本地保留，不进入公开 Git。README 需要引用的图片放在 `docs/images/`；不要为了“文档齐全”把本机记录一起放行。

## 哪些本机内容必须忽略

以下内容不能进入公开 Git 或便携包：

- 真实数据库 `.db`、`.sqlite`、`.sqlite3` 及其日志、备份后缀。
- 实际 `.env`、API 密钥、Token。
- `static/uploads/` 中的真实上传图片。
- 完整备份、构建产物、Release 临时目录和 ZIP。
- 本机批处理工具、`scripts/resources/` 协议资料、旧迁移脚本和各自专用测试，按 `.gitignore` 的精确路径保留在本机。

`.gitignore` 不用宽泛的 JSON 或图片规则屏蔽正常运行资源与产品 fixtures。`.env`、`.env.*` 及任何模板文件都由 Git 忽略；用户配置通过设置页写入本地 `.env`，不进入版本库。

发布前用下面两条命令复核：

```bash
git check-ignore --no-index -v docs/user/x.md docs/architecture/x.md docs/plan.md .env data/qsmith.db
git ls-files -ci --exclude-standard
```

第二条必须没有输出。`docs/user/` 和 `docs/architecture/` 应显示为未忽略，`docs/plan.md`、`.env`、真实数据库应显示为忽略。

## 发布包

`scripts/build_release.py` 维护根文件白名单和 `COURSE_RUNTIME_FILES`。构建时校验固定 SHA-256 的官方运行时、Release 白名单、运行时布局和源码 smoke，生成包内 `RELEASE-MANIFEST.json` 与包外 `.zip.sha256`。

便携包保留运行、启动、备份恢复和检索所需组件；不包含 `tests/`、`docs/`、测试产物、内部批处理工具或 `scripts/build_release.py`。`docs/` 不进入便携包，不等于用户文档不能发布到网页或仓库；这是两个不同的分发面。

发布暂存树和最终 ZIP 都必须包含课程注册、课程目录、物理目录与省份组、卷结构校验、更新源模块、前端课程脚本和课程资源。任何模块移动都要同批修改白名单、`COURSE_RUNTIME_FILES` 和相关 CI 测试，避免出现“CI 绿但发布缺文件”。

## 发布权限

Git Tag、GitHub Release、Release 草稿和附件在维护者明确要求时可由 AI 代理创建、修改或上传；删除已发布的 Tag 或 Release 仍须维护者逐次确认。发版时必须同时上传 ZIP 与同名 `.sha256` 校验文件，供应用内一键更新校验使用。

## 验证与数据

测试和文档示例使用脱敏数据、临时目录或 fixtures，不读取真实题库、密钥，也不调用付费模型来生成示例。完整备份恢复、分享包和发布校验可以证明清单、哈希和路径边界，不证明真实用户数据一定完整；涉及真实数据的操作仍要先备份。
