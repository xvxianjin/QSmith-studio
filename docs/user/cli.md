# 命令行工具

所有命令都在项目根目录执行。部分命令带写操作，运行前先确认当前目录和数据库位置。

## 检索题库

快速搜索“导数”：

```bash
python3 -m scripts.search_questions -q "导数"
```

常用参数：

- `-q`：关键词。
- `-n`：返回数量。Markdown 默认 50；`-1` 显式返回全量，兼容旧用法。
- `-a`：携带答案解析。
- `-t`：按题型过滤。
- `-d`：按难度过滤。
- `-r`：检索关联题目。

JSON 搜索默认返回 20 条候选摘要。

## Agent 只读取题

建议先发现目录和知识点编码，再小页检索候选，最后按稳定 ID 读取完整题目和图片清单：

```bash
python3 -m scripts.search_questions --capabilities --format json
python3 -m scripts.search_questions --catalog --knowledge-query "单调性" --format json -n 10
python3 -m scripts.search_questions --knowledge-point 1136 --format json -n 10
```

确认编码并选定题目后，用实际返回的稳定 ID 读取完整材料。下面的 `123,456` 只是语法示例：

```bash
python3 -m scripts.search_questions --ids 123,456 --profile teaching --format json
python3 -m scripts.search_questions --ids 123,456 --assets --format json
```

`--profile teaching/evidence` 读取完整题干、评析和按需依据；`--assets` 返回图片用途、状态和可读路径。查询全程使用只读快照，不修改题库，也不自动调用模型。服务运行时也可以调用只读 `/api/agent/` HTTP 接口。

完整说明见 [Agent 只读取题指南](https://github.com/JudgePeach/math-question-bank/blob/main/docs/AI_DATABASE_GUIDE.md)，文档入口见[用户文档总览](index.md)。

## 数据清洗与构建

- 填空题下划线全量升级：`python3 -m scripts.migrate_fillin`。把旧下划线规范化为 `\fillin` 宏。
- 选择题题干空括号净化：`python3 -m scripts.migrate_choice_parentheses`。抹除题干末尾空括号，避免和 `\paren` 重叠。
- 构建跨平台 Release：`python3 -m scripts.build_release`。只能在源码仓库用，运行前先确认 `qsmith/__init__.py` 的版本号；便携包不带这个脚本。构建器会校验固定 SHA-256 的官方运行时、Release 白名单、运行时布局和源码 smoke，生成包内 `RELEASE-MANIFEST.json` 和包外 `.zip.sha256`。

## 完整备份与恢复

```bash
# 创建数据库 + 上传图片 + 自定义元数据的可验证完整备份
python3 -m scripts.backup

# 旧题图片已丢失时：保留数据库与引用，在清单中记录缺图并告警
python3 -m scripts.backup --allow-missing-images

# 只校验备份完整性，不改动当前数据
python3 -m scripts.restore data_backup/snapshots/mathbank-backup-时间戳.zip

# 实际恢复（替换当前数据）：必须先完全关闭题库服务
python3 -m scripts.restore data_backup/snapshots/mathbank-backup-时间戳.zip --apply --yes
```

完整备份附带逐文件 SHA-256 清单，不包含 `.env`、本地 Token 或 API 密钥。服务和恢复工具共用跨平台运行锁；服务没有完全关闭时，恢复会拒绝执行。

`questions_backup.json` 只用于兼容检索和同步，不能代替完整备份。升级和回退的整体顺序见[升级、备份与回退](upgrade.md)。

## 题库分享与批量导入

在**设置 → 题库分享**里，可以把选定题目打包成 ZIP，也可以批量导入别人分享的题目，不需要重新识别或手动配置 SQLite。

### 导出

支持按来源、关键词、教材册次/章节/小节，以及主要考查知识点筛选。知识点可以选择“包含任意一个”或“同时包含全部”。

可以勾选单题、全选本页或全选筛选结果。跨页更换筛选不会清空已经选中的题目。后台会打包题干、解析、评析、分类、知识点、TikZ 和原图；导出前检查是否含已删除题目，完成后直接下载 ZIP。

### 导入

- 导入按新增处理：每题分配新 ID，同名图片安全改名，保留包内题间关联。
- 导入保留已有题目，跳过逐题查重。
- 重复分享包提醒（当前工作区）：上传后按 ZIP 文件字节核对成功导入记录。改名后的同一份 ZIP 也会提示；确认后可以继续导入，包内题目全部新增。暂存保留 10 分钟，确认前可以取消。完整备份会保留随库提交的导入记录。
- 校验通过后，系统先自动创建完整备份，再按有界批次写入并一次性提交。关闭设置或刷新页面后会继续查询同一任务；断连时点“重新连接”，不会自动重复上传。
- 自动备份发现本地旧题引用的图片已丢失时，保留旧题原文和图片引用，在清单中记录缺图并提示数量，然后继续导入。不会补造图片或修改旧题；权限、空间或数据库校验失败仍会阻止导入。含缺图记录的备份使用 v3 格式，需要支持该格式的程序恢复。
- 分享包和题目数据上限均为 512 MiB，展开后总量上限 1 GiB。超大题库按来源分批导出。
- 分享包不包含 API 密钥、系统设置或已保存试卷，也不能代替完整备份。
