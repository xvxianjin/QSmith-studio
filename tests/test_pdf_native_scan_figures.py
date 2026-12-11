"""Native-preferred scanned pages must still extract and bind source figures."""

import re
import uuid

import pymupdf as fitz
import pytest

from qsmith.ingestion.pdf import pdf_figures


@pytest.fixture(autouse=True)
def no_live_models(monkeypatch):
    monkeypatch.setattr("requests.sessions.Session.request",
                        lambda *args, **kwargs: pytest.fail("No live models"))


def scanned_pdf(pages):
    """Render text and one rectangle into each page as a pure image page."""
    result = fitz.open()
    for text, with_figure in pages:
        source = fitz.open()
        page = source.new_page(width=420, height=595)
        page.insert_text((40, 70), text, fontsize=12)
        if with_figure:
            page.draw_rect(fitz.Rect(40, 380, 360, 540), color=(0, 0, 0), width=2)
            page.draw_line((50, 400), (340, 520), color=(0, 0, 0), width=1)
        pixmap = page.get_pixmap(dpi=144, alpha=False)
        target = result.new_page(width=420, height=595)
        target.insert_image(target.rect, pixmap=pixmap)
        source.close()
    data = result.tobytes()
    result.close()
    return data


def install_common_mocks(monkeypatch, tmp_path, ocr_texts, layout_calls):
    import qsmith.app as main

    monkeypatch.setattr(main, "TMP_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(
        main, "inspect_and_extract_pdf",
        lambda *args, **kwargs: {
            "pages": [
                {"page_index": index, "markdown": "", "needs_ocr": True,
                 "needs_full_vision": True, "source": "pdf-inspector",
                 "quality_reasons": ["scanned"]}
                for index in range(len(ocr_texts))
            ],
            "pdf_type": "scanned",
        },
    )

    def ocr(image_path, *, page_index=None, **kwargs):
        return f"<!-- MATHBANK_PDF_PAGE:{page_index + 1} -->\n{ocr_texts[page_index]}"

    monkeypatch.setattr(main, "ocr_pdf_page_image", ocr)

    def layout(image_path, source, info, **kwargs):
        index = info["page_index"]
        layout_calls.append(index)
        slot = next((item for item in pdf_figures.describe_figure_slots(source, index)), None)
        figure = {
            "bbox": [95, 640, 855, 905],
            "review_required": False,
            "candidate_ids": [],
        }
        if slot is not None:
            figure["slot_id"] = slot["id"]
        else:
            figure["anchor_before"] = source.rstrip()[-24:]
        return {"page_complete": True, "figures": [figure],
                "notes": [f"page {index + 1} synthetic figure"]}

    monkeypatch.setattr(pdf_figures, "request_pdf_layout", layout)

    from qsmith.ingestion.pdf import pdf_raster_guard
    monkeypatch.setattr(
        pdf_raster_guard, "guard_raster_figure_bbox",
        lambda image_path, bbox, **kwargs: {
            "bbox": list(bbox), "changed": False, "method": "model_bbox",
            "warnings": [], "notes": [],
        },
    )

    def split(text, *args, **kwargs):
        return [
            {"content": part.strip(), "answer_markdown": ""}
            for part in re.split(r"<!-- MATHBANK_PDF_PAGE:\d+ -->", text)
            if part.strip()
        ]

    monkeypatch.setattr(main, "parse_paper_text_internal", split)
    return main


def run_task(main, data):
    task_id = "native-scan-figures-" + uuid.uuid4().hex
    main.DOCUMENT_TASKS.create(task_id, document_type="pdf", temp_assets=[])
    try:
        main.run_pdf_parsing_task(task_id, data, "scan.pdf", pdf_strategy="native_preferred")
        return main.DOCUMENT_TASKS.snapshot(task_id)
    finally:
        removed = main.DOCUMENT_TASKS.remove(task_id)
        if removed:
            main._delete_task_temp_assets(removed.get("temp_assets", []))


def test_scanned_native_preferred_pages_keep_cropped_figures(monkeypatch, tmp_path):
    ocr_texts = [
        "1. 如图甲，物块受两个力作用。\n[插图待补: 图甲]",
        "2. 小车的运动如图所示。\nA. 加速 B. 减速",
    ]
    layout_calls = []
    main = install_common_mocks(monkeypatch, tmp_path, ocr_texts, layout_calls)
    task = run_task(main, scanned_pdf([(ocr_texts[0], True), (ocr_texts[1], True)]))

    assert task["status"] == "completed", task.get("error")
    assert len(task["data"]) == 2
    assert layout_calls == [0, 1]
    for question in task["data"]:
        assert question["image_paths"]
        assert any("/tmp/pdf_figure_" in path for path in question["image_paths"])
        assert "[插图待补" not in question["content"]
    assert task["diagnostics"]["pdf_native_figures"]["status"] == "ready"


def test_scanned_page_without_figure_cue_does_not_request_layout(monkeypatch, tmp_path):
    ocr_texts = ["1. 已知 $x=1$，求 $x+1$ 的值。"]
    layout_calls = []
    main = install_common_mocks(monkeypatch, tmp_path, ocr_texts, layout_calls)
    task = run_task(main, scanned_pdf([(ocr_texts[0], False)]))

    assert task["status"] == "completed", task.get("error")
    assert layout_calls == []
    assert task["data"][0]["image_paths"] == []
    assert "[插图待补" not in task["data"][0]["content"]
