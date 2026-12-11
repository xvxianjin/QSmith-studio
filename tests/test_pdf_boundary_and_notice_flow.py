"""Task-level wiring for page-start truncation and lost formula notices."""

import uuid

import pymupdf as fitz
import pytest


@pytest.fixture(autouse=True)
def no_live_models(monkeypatch):
    monkeypatch.setattr("requests.sessions.Session.request",
                        lambda *args, **kwargs: pytest.fail("No live models"))


def one_page_pdf():
    with fitz.open() as document:
        page = document.new_page(width=420, height=595)
        page.insert_text((40, 70), "synthetic scanned page", fontsize=12)
        return document.tobytes()


def install_mocks(monkeypatch, tmp_path, ocr_text, split):
    import qsmith.app as main

    monkeypatch.setattr(main, "TMP_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(
        main, "inspect_and_extract_pdf",
        lambda *args, **kwargs: {
            "pages": [{"page_index": 0, "markdown": "", "needs_ocr": True,
                       "needs_full_vision": True, "source": "pdf-inspector",
                       "quality_reasons": ["scanned"]}],
            "pdf_type": "scanned",
        },
    )
    monkeypatch.setattr(
        main, "ocr_pdf_page_image",
        lambda image_path, *, page_index=None, **kwargs:
            f"<!-- MATHBANK_PDF_PAGE:{page_index + 1} -->\n{ocr_text}",
    )
    monkeypatch.setattr(main, "parse_paper_text_internal", split)
    return main


def run_task(main, data):
    task_id = "pdf-boundary-notice-" + uuid.uuid4().hex
    main.DOCUMENT_TASKS.create(task_id, document_type="pdf", temp_assets=[])
    try:
        main.run_pdf_parsing_task(task_id, data, "scan.pdf", pdf_strategy="native_preferred")
        return main.DOCUMENT_TASKS.snapshot(task_id)
    finally:
        removed = main.DOCUMENT_TASKS.remove(task_id)
        if removed:
            main._delete_task_temp_assets(removed.get("temp_assets", []))


def test_subquestion_first_page_marks_task_partial_and_requests_previous_page(monkeypatch, tmp_path):
    ocr_text = "(iv) 按照上述方法改变夹角，重复测量多次。\n(1) 本实验采用的科学方法是____。"

    def split(text, *args, **kwargs):
        return [{"content": ocr_text, "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    assert task["partial"] is True
    review = task["data"][0]["source_review"]
    assert review["required"] is True
    assert review["page_start_incomplete"] is True
    assert any("需补" in reason for reason in review["reasons"])
    assert task["diagnostics"]["pdf_page_start_boundary"]["incomplete"] is True


def test_missing_source_formula_notice_surfaces_as_blocking_review(monkeypatch, tmp_path):
    ocr_text = "10. 细绳 AC 段的拉力 $F_{EG}$[公式待核对] 与细绳 EG 段的拉力大小之比为多少？"

    def split(text, *args, **kwargs):
        return [{"content": "10. 细绳 AC 段的拉力 $F_{EC}$ 与细绳 EG 段的拉力大小之比为多少？",
                 "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    review = task["data"][0]["source_review"]
    assert review["required"] is True
    assert review["blocking"] is True
    assert review["disposition"] == "blocking"
    assert any("公式待核对" in reason for reason in review["reasons"])
    assert "F_{EG}" in review["source_excerpt"]
    assert task["diagnostics"]["source_review_blocking_count"] == 1


def test_numbered_question_start_does_not_mark_page_incomplete(monkeypatch, tmp_path):
    ocr_text = "3. [湖北武汉华师一附中] 小明验证力的平行四边形定则。\n(i) 将弹簧固定在墙上。"

    def split(text, *args, **kwargs):
        return [{"content": ocr_text, "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    assert task["partial"] is False
    assert "pdf_page_start_boundary" not in task["diagnostics"]
    assert "source_review" not in task["data"][0]


def test_instruction_page_is_not_marked_partial(monkeypatch, tmp_path):
    ocr_text = ("考试说明：\n"
                "（1）答题前，考生先将自己的姓名填写清楚。\n"
                "1. 物块静止在水平面上。")

    def split(text, *args, **kwargs):
        return [{"content": "1. 物块静止在水平面上。", "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    assert task["partial"] is False
    assert "pdf_page_start_boundary" not in task["diagnostics"]
    assert "source_review" not in task["data"][0]


def test_numbered_short_stem_ending_in_subject_is_not_marked_partial(monkeypatch, tmp_path):
    ocr_text = "1. 什么是物理\n（1）求摩擦力大小。"

    def split(text, *args, **kwargs):
        return [{"content": ocr_text, "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    assert task["partial"] is False
    assert "pdf_page_start_boundary" not in task["diagnostics"]
    assert "source_review" not in task["data"][0]


def test_unattributed_source_notice_still_blocks_the_nearest_card(monkeypatch, tmp_path):
    filler = "说明文字" * 30
    first = "1. 第一题独有内容甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲"
    second = "2. 第二题独有内容乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙乙"
    ocr_text = f"{first}\n{filler}[公式待核对]{filler}\n{second}"

    def split(text, *args, **kwargs):
        return [{"content": first, "answer_markdown": ""},
                {"content": second, "answer_markdown": ""}]

    main = install_mocks(monkeypatch, tmp_path, ocr_text, split)
    task = run_task(main, one_page_pdf())

    assert task["status"] == "completed", task.get("error")
    assert task["diagnostics"]["source_review_blocking_count"] >= 1
    review = task["data"][0]["source_review"]
    assert review["blocking"] is True
    assert review["disposition"] == "blocking"
    assert any("未能唯一归属" in reason for reason in review["reasons"])
    assert "[公式待核对]" in review["source_excerpt"]
