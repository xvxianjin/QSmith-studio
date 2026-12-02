# 前端脚本职责与加载顺序

本页说明 `static/index.html` 与 `static/js/` 的经典脚本边界。它们是按页面顺序执行的普通 `<script>`，不是 ES module，也没有打包、转译或构建步骤；脚本之间通过 `window` 上的全局对象协作。`templates/exam-zh/` 是第三方 LaTeX 类与样式文件，不属于前端脚本链，保持原样。

## 实际加载顺序

首页源文件在 `static/index.html` 中按以下顺序声明 11 个脚本：

1. `api.js`
2. `course.js`
3. `editor.js`
4. `ocr.js`
5. `import.js`
6. `document-import-session.js`
7. `paper.js`
8. `dashboard.js`
9. `workspace.js`
10. `qa-data.js`
11. `qa.js`

服务器返回首页时，`read_index()` 还会在 `</body>` 前追加第 12 个脚本：

12. `storage-status.js`

因此浏览器实际顺序是 `api → course → editor → ocr → import → document-import-session → paper → dashboard → workspace → qa-data → qa → storage-status`。`qa-data.js`/`qa.js` 位于 `render_qa_visibility()` 控制的 QA 块内，社区 QA 关闭时这两个脚本不输出；`storage-status.js` 的注入不受该开关影响。不要仅按 `static/index.html` 的 11 个 `<script>` 推断完整顺序。

## 职责与依赖边界

| 顺序 | 文件 | 主要职责 | 对前序脚本的依赖 |
|---:|---|---|---|
| 1 | `api.js` | 公共请求与安全边界：`QSmithSafe` 转义/净化、请求超时与容量常量、主题/提示、编辑器与知识点等共享状态对象 | 无；必须最先加载 |
| 2 | `course.js` | 当前课程、课程目录与 `course_id`/`curriculum_id` 请求范围的唯一前端来源；持久化活跃课程 | `api.js`；向后续功能脚本提供 `QSmithCourse` |
| 3 | `editor.js` | 题库/草稿的搜索、筛选、分页、编辑、预览、图片布局与保存会话 | `api.js`、`course.js` 的共享状态 |
| 4 | `ocr.js` | 图片上传/粘贴/拖放、单题 OCR、插图徽标与编辑器图片布局预览 | `api.js`、`editor.js` 的编辑器与图片状态 |
| 5 | `import.js` | 文档、Word、PDF、TeX/Markdown 导入，拆题任务、分类、TikZ 工作台与导入结果编辑 | 紧接 `ocr.js` 之后；包装其徽标渲染并复用编辑器状态 |
| 6 | `document-import-session.js` | 浏览器端导入会话的持久化、恢复与服务端草稿保存；恢复中断任务状态，不自动重发 | `import.js` 与编辑器/任务状态 |
| 7 | `paper.js` | 组卷、试卷篮、试卷记录、预览与 PDF/Word/TeX 导出入口 | `api.js`、`course.js`、编辑器共享状态 |
| 8 | `dashboard.js` | 教学准备工作台，只读题库统计与试卷记录，不改变业务数据 | `api.js`、`course.js` 及前序渲染入口 |
| 9 | `workspace.js` | 工作区导航、显示/隐藏与启动落点；需要调用题库、组卷、工作台的关闭/渲染入口 | 前序功能脚本；必须最后加载主功能块 |
| 10 | `qa-data.js` | 社区 QA 的纯内容数据，不绑定 DOM | 无；只向 `qa.js` 提供数据 |
| 11 | `qa.js` | QA 工作区渲染、分类与搜索；用 DOM API 构建文本，不插入聊天 HTML | `qa-data.js` |
| 12 | `storage-status.js` | 读取 `/api/storage/status` 并显示可选资料盘提示；每 60 秒刷新一次 | 无；由服务器追加在页面末尾，不依赖 QA 开关 |

加载顺序的含义是“前序脚本先定义后序脚本在启动或回调时使用的全局对象”，而不是把所有依赖都变成同步调用。后序脚本可以注册事件或在 `DOMContentLoaded` 后调用前序入口；前序脚本不得在顶层同步依赖尚未加载的后序脚本。

## 明确边界

- 不引入 webpack、Vite、Rollup、`package.json`、`node_modules` 或 `dist/`，也不把脚本改成 `type="module"`。
- 不使用正则后行断言（lookbehind）；旧浏览器/WebView 遇到会在解析阶段抛错并中断后续脚本。
- `api.js` 是 HTML 净化的公共入口；功能脚本插入题干、OCR、导入或 AI 输出前必须复用 `QSmithSafe`，不要各自另造转义规则。
- `course.js` 是活跃课程与课程目录的前端唯一来源；请求参数和页面切换不得另存一套课程状态。
- 本批不拆分 `import.js`、`paper.js`、`editor.js` 等大文件，也不调整顺序；拆分需要同时处理全局命名空间、加载顺序和所有依赖方，属于独立批次。

## 验证

逐文件检查语法，不使用通配符：

```powershell
Get-ChildItem static/js -File -Filter *.js | ForEach-Object { node --check $_.FullName }
```

`node --check` 只证明语法可解析，不证明浏览器中的布局、拖放、OCR 或导出行为。实际交互仍需对应浏览器专项；本次 B11 只做静态核验和加载顺序核对，不声称已跑真实浏览器。
