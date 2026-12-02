# qsmith.ingestion.image 契约

## 导出

本包公开模块为 `ocr_figure_review`、`ocr_illustrations`、`ocr_raster_layout`；完整导出和旧路径 shim 以 `.工作区/项目治理/B7/registry/shims.json` 为准。旧 shim 必须逐符号 re-export 同一对象并维护 `__all__`，不得复制裁图、缓存或模型状态。

## 图位与裁图

- `parse_single_ocr_response` 只接受本次 OCR 响应中的命名矩形与唯一占位符；非法/缺失图元保留可读转写和手工裁图占位符，不猜测图框、不删除正文。
- `refine_option_illustrations` 只处理 `choices` 环境内的图框，用于整题 OCR 和选项重识别。它从本次源图的连通墨迹把每个提议图框吸附到对应选项的图形边界，排除 `(A)/(B)` 等印刷选项编号，并继续交给视觉复核确认实际裁图；题干外的图框保持原样。
- `prepare_ocr_figure_crop` / `materialize_ocr_illustrations` 的文件选择和写入必须经现有资产/路径安全校验；OCR 坐标只是提议，不得越过源图边界、改变其他图位或覆盖用户原图。
- `ocr_illustrations` 保持来源绑定：同名/重复占位符、越界矩形、非法尺寸和不可读图片必须保守失败；不得把模型身份或回执当作文件路径授权。

## 栅格证据

- `ocr_raster_layout` 只计算有界栅格证据：尺寸/边界增长上限、相对/小边修正上限、墨迹像素与 run 上限。返回值不是被接受的图框，调用方必须再走自己的裁图/复核路径。
- `bounded_bbox_change`、`source_pixel_bbox`、`normalized_bbox`、`context_bbox`、`raster_ink_components`、`compatible_ink_hint` 的边界、容差和失败语义保持迁移前行为；B7 只改路径，不改像素/坐标算法。

## 视觉复核

- `ocr_figure_review` 只比较实际 OCR 裁图与 TikZ 编译预览。坐标建议是提议；修正必须由对实际重裁图的第二次查看确认，不能仅凭模型身份、哈希或第一次回包释放。
- 复核不得授权路径、源文修改或其他图位，不得读取正式上传或外部链接；传输失败保持原失败语义，不自动重试或伪造成功。

## 依赖方向与导入

- 允许方向：`image` → `ai` / `storage` / `questions` / `pdf` / `rendering` 只读边界；`image` 不导入 `qsmith.ingestion.word`、Word 旧 shim、`main`、`agent_api` 或 `scripts`。
- `image` 与共享层之间不建立循环；本批不新增共享层对图像模块的依赖。
- 不在 import 时启动 OCR/视觉服务、读取正式上传、写数据库或调用付费模型。

## 退出条件

B10 验收后，只有同时满足以下条件才可删除旧路径：

1. 生产代码、脚本、测试和发布说明不再导入三个 OCR 旧顶层路径；
2. canonical 导出稳定，且没有调用方依赖 shim 的模块身份；
3. 主 Agent 确认 OCR 图位/裁图、栅格边界、视觉复核隔离和发布树边界不因删除而变化。
