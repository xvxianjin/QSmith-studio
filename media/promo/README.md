# QSmith Studio 物理题宣传片

## 交付物

保持 45 秒、1920×1080、60 fps，讲述“一份试卷，从导入到交付”。
采用指定 PDF 前两页的实际解析结果，选取前三题完成入库、组卷与导出。

- `QSmith-Studio-Physics-45s.mp4`：带标题、特性标注、字幕和音乐的成片。
- `assets/operations.mp4`：干净操作素材。
- `assets/exported-paper.pdf`：实际导出的“重庆高考物理·真题精选”。
- `index.html` 与 `compositions/`：可编辑的 HyperFrames 项目。

## 复现

### 首次真实解析

从仓库根目录运行 `import_real.py`。它创建独立源码与数据副本，上传原 PDF，并将解析范围设为第 1–2 页。
录制环境需要项目 Python 虚拟环境、Playwright Chromium 和 FFmpeg；PDF 导出还需要 XeLaTeX。

```powershell
./venv/Scripts/python.exe -B media/promo/import_real.py
```

该入口使用现有 AI/OCR 配置，可能产生费用；用户已授权本次前两页的真实解析。
保存终端输出的 `Isolated session` 目录及任务状态，核对返回结果后再复录。失败或部分完成需先处理，不预置成功结果。

### 从真实任务快照复录

`PDF_CLOUD_ONLY` 使用临时任务（transient），没有持久工程。`record_real.py` 使用以下入口复录：

```powershell
./venv/Scripts/python.exe -B media/promo/record_real.py --session "<隔离目录>"
```

`<隔离目录>` 使用首次解析输出的目录。脚本读取原始 `task-state` 快照，在隔离启动流程（bootstrap）中恢复内存任务表 `DOCUMENT_TASKS`。
真实模型结果保持不变，复录无需重复解析；不要为调整镜头重跑 `import_real.py`。这是录制脚本的快照恢复方式，不是产品的持久工程恢复能力。

### 构建与验证

修改字幕、镜头或音乐后，使用包含 NumPy 的 Python 运行构建：

```powershell
python -B media/promo/build.py
```

随后在本目录执行 HyperFrames 检查、预览和渲染。当前环境的启动器为：

```powershell
$hf = 'C:/Users/xxj/.agents/skills/hyperframes/scripts/plugin-cli.mjs'
node $hf --cli-version 0.10.29 check --json
node $hf --cli-version 0.10.29 preview --background
node $hf --cli-version 0.10.29 render --fps 60 --quality delivery --workers 2 --output QSmith-Studio-Physics-45s.mp4
```

渲染完成后，在仓库根目录运行交付校验：

```powershell
./venv/Scripts/python.exe -B media/promo/verify.py
```

## 素材来源

界面来自当前 QSmith Studio 源码。原始试卷为：

`D:/补课资料/物理/重庆市高考物理真题/2012-2025重庆/2025年高考物理试卷（重庆）（解析卷）.pdf`

本次解析范围为前两页。前三题依次为无人机悬吊钢管、气袋热学、列车汽车运动；题干与图示均以原卷为准。
组卷标题统一为“重庆高考物理·真题精选”。

实际上传、解析和核对过程用于录制；长等待通过剪辑压缩，并在画面标注“等待过程剪辑压缩”。
题卡来自真实模型返回。第一题配图裁去误带的选项行，第三题交通图重新关联；第五题跨页不完整，未入库。原 PDF 仅供本地使用，不纳入公开仓库或公开打包内容。

音乐和点击声由构建脚本本地生成。
中文字体采用 Noto Sans CJK SC，许可证随 `assets/fonts/LICENSE.txt` 保存。GSAP 文件来自官方 npm 包的 jsDelivr 分发。

隔离目录及原始任务快照保留供复录使用。画面隐藏密钥、账户信息及无关个人资料。

本机 TeX 默认使用数学页脚。录制副本将它覆盖为物理页脚，正式业务源码未改动。
