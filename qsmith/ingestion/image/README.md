# qsmith.ingestion.image

图像/OCR 领域：单题 OCR 图位、有限裁图、栅格证据和有界视觉复核。B7 把原来位于 `qsmith/` 顶层的 3 个 OCR 模块迁到这里；旧路径继续提供显式 re-export shim。

本包不解析 DOCX，不读取 Word 关系或 OMML，也不把模型给出的坐标直接当作可接受图框。路径、来源偏移和文件选择仍由调用方决定。

## 职责

- `ocr_figure_review.py`：对实际 OCR 裁图和编译后的 TikZ 预览做有界视觉比较；坐标建议只是提议，只有对实际重裁图的第二次查看才能确认修正。模型身份/哈希不能授权路径、源文修改或其他图位。
- `ocr_illustrations.py`：单题 OCR 的命名图位、有限裁图、占位符与来源绑定；模型只提出矩形和唯一占位符，不选择路径或来源偏移。`choices` 内的选项图会用源图连通墨迹校正图框，排除印刷选项编号。无效图元保留可读转写和手工裁图占位符。
- `ocr_raster_layout.py`：为 OCR 图位复核提供有界栅格/墨迹证据（边界变化、像素框、上下文框、连通墨迹与提示）；从不产出被接受的图框。

## 入口

| 模块 | 主要入口 | 用途 |
| --- | --- | --- |
| `qsmith.ingestion.image.ocr_figure_review` | `request_figure_review`, `review_single_ocr_figures`, `review_tikz_previews` | OCR/TikZ 有界视觉复核 |
| `qsmith.ingestion.image.ocr_illustrations` | `parse_single_ocr_response`, `rebuild_ocr_illustrations`, `refine_option_illustrations`, `prepare_ocr_figure_crop`, `materialize_ocr_illustrations` | OCR 图位、选项图框校正与裁图 |
| `qsmith.ingestion.image.ocr_raster_layout` | `bounded_bbox_change`, `source_pixel_bbox`, `raster_ink_components`, `compatible_ink_hint` | 栅格布局证据 |

## 依赖

- 允许导入 `qsmith.ai` 的传输/JSON/供应商/TikZ 标签辅助、`qsmith.asset_security` 的路径/内容校验、`qsmith.ingestion.pdf.pdf_vision_request` 的视觉请求边界、`qsmith.math_markdown`、`qsmith.question_assets`、`qsmith.questions.content_locks`、`qsmith.ai.prompts_business` 等只读/业务边界。
- 不导入 `qsmith.ingestion.word` 或 Word 旧顶层 shim，不导入 `main`、`agent_api`、`scripts`；不导入旧 B7 shim。
- 不启动 OCR/视觉服务、不读取正式上传、不写数据库；不在 import 时打开图片或创建线程。

## 验证

在隔离源码副本运行：

```text
python -m pytest tests/test_ocr_raster_layout.py tests/test_single_ocr_figure_review.py \
  tests/test_single_ocr_illustrations.py tests/test_pdf_figures.py \
  tests/test_architecture.py tests/test_release_hardening.py -q
python -m scripts.governance.check all
```

重点核对 OCR 图位/占位符、裁图边界、栅格墨迹证据、视觉复核的路径/源文隔离和失败保守性；完整基线对照、隔离冒烟、未验证项与证据哈希见 `.工作区/项目治理/B7/`。

## B7 兼容 shim

三个旧顶层路径均保留显式 re-export shim，带 docstring、唯一显式导入和字符串 `__all__`；完整清单见 `.工作区/项目治理/B7/registry/shims.md`。旧路径在 B10 验收前只供外部兼容，生产代码、`main.py`、`scripts/` 与测试已优先使用 canonical 路径。
