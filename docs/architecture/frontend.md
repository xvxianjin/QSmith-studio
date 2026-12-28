# 前端脚本职责与加载顺序

本页说明 `static/index.html` 与 `static/js/` 的经典脚本边界。它们是按页面顺序执行的普通 `<script>`，不是 ES module，也没有打包、转译或构建步骤；脚本之间通过 `window` 上的全局对象协作。`templates/exam-zh/` 是第三方 LaTeX 类与样式文件，不属于前端脚本链，保持原样。

## 实际加载顺序

首页按下表顺序加载业务脚本。`read_index()` 在页面末尾追加 `storage-status.js`。页头的 `studio-icons.js` 使用 `defer`，在文档解析完成后执行。

## 职责与依赖边界

| 顺序 | 文件 | 主要职责 | 对前序脚本的依赖 |
|---:|---|---|---|
| 1 | `api.js` | 公共请求与安全边界：`QSmithSafe` 转义/净化、请求超时与容量常量、主题与浅/深色切换、提示、编辑器与知识点等共享状态对象 | 无；必须最先加载 |
| 2 | `desktop.js` | 桌面宿主的唯一适配层：识别 WebView、暴露 `window.QSmithDesktop`、汇总关闭状态与保存钩子、转发关闭/更新消息；浏览器模式为空操作 | `api.js`；必须先于所有业务脚本加载 |
| 3 | `image-resize.js` | 编辑器与导入题卡内插图的等比缩放与排版手柄交互，同步写入 `image_layouts` | `api.js` |
| 4 | `course.js` | 当前课程、课程目录与 `course_id`/`curriculum_id` 请求范围的唯一前端来源；持久化活跃课程并更新顶栏面包屑 | `api.js`；向后续功能脚本提供 `QSmithCourse` |
| 5 | `editor.js` | 题库/草稿的搜索、筛选、分页、`卡片/紧凑/表格` 视图切换、批量操作、编辑、预览与保存会话 | `api.js`、`course.js` 的共享状态 |
| 6 | `ocr.js` | 图片上传/粘贴/拖放、单题 OCR、插图徽标与编辑器图片布局预览 | `api.js`、`editor.js` 的编辑器与图片状态 |
| 7 | `import-formula-review.js` | 导入题卡的逐公式交互审核、原位标红与 PDF 原页重框选回填 | `api.js`、`editor.js`、`ocr.js` |
| 8 | `import.js` | 文档、Word、PDF、TeX/Markdown 导入，拆题任务、分类、TikZ 工作台与导入结果编辑 | 紧接 `ocr.js` / `import-formula-review.js` 之后；复用编辑器状态 |
| 9 | `document-import-session.js` | 浏览器端导入会话的持久化、恢复与服务端草稿保存；恢复中断任务状态，不自动重发 | `import.js` 与编辑器/任务状态 |
| 10 | `paper.js` | 组卷、试卷篮、试卷记录、预览与 PDF/Word/TeX 导出入口 | `api.js`、`course.js`、编辑器共享状态 |
| 11 | `teaching-search.js` | 教学检索与课程切换后的检索状态同步 | `course.js`、`editor.js` |
| 12 | `dashboard.js` | 教学准备工作台，只读题库统计与试卷记录，不改变业务数据 | `api.js`、`course.js` 及前序渲染入口 |
| 13 | `workspace.js` | 工作区导航、顶栏面包屑同步、显示/隐藏与启动落点；调用各工作区开关与渲染入口 | 前序功能脚本；必须最后加载主功能块 |
| 14 | `command-palette.js` | `Ctrl+K` 全局命令面板，提供工作区跳转、常用操作与分页题号/关键词直达检索 | `workspace.js`、`api.js`、`editor.js` |
| 15 | `dev-hot-reload.js` | 源码开发模式下轮询 CSS 版本并无刷新热替换样式表 | 独立运行，读取 `window.__qsmithDevHotReload` |
| 16 | `storage-status.js` | 读取 `/api/storage/status` 并显示可选资料盘提示；每 60 秒刷新一次 | 无；由服务器追加在页面末尾 |

加载顺序的含义是“前序脚本先定义后序脚本在启动或回调时使用的全局对象”，而不是把所有依赖都变成同步调用。后序脚本可以注册事件或在 `DOMContentLoaded` 后调用前序入口；前序脚本不得在顶层同步依赖尚未加载的后序脚本。

## 明确边界

- 不引入 webpack、Vite、Rollup、`package.json`、`node_modules` 或 `dist/`，也不把脚本改成 `type="module"`。
- 不使用正则后行断言（lookbehind）；旧浏览器/WebView 遇到会在解析阶段抛错并中断后续脚本。
- `api.js` 是 HTML 净化的公共入口；功能脚本插入题干、OCR、导入或 AI 输出前必须复用 `QSmithSafe`，不要各自另造转义规则。
- `desktop.js` 是唯一允许访问 `window.chrome.webview` 的脚本；业务脚本通过 `window.QSmithDesktop` 注册关闭/保存状态并请求关闭或更新流程，浏览器模式下保持普通网页行为。
- `course.js` 是活跃课程与课程目录的前端唯一来源；请求参数和页面切换不得另存一套课程状态。
- 拆分 `import.js`、`paper.js` 或 `editor.js` 时，同步核对全局命名空间、加载顺序和调用方。

## 验证

逐文件检查语法，不使用通配符：

```powershell
Get-ChildItem static/js -File -Filter *.js | ForEach-Object { node --check $_.FullName }
```

用 `node --check` 检查语法。涉及布局、拖放、OCR 或导出的改动还需运行相应的浏览器测试。
