"""Formula screenshot review can jump to the source page instead of page one."""

from qsmith.app import _find_source_focus, _find_source_page_number
import qsmith.app as app_module


def test_word_page_locator_matches_formula_surrounding_text():
    task = {
        "page_numbers": [1, 2, 3],
        "source_page_texts": [
            "速度选择器与磁场的复习内容",
            "粒子做圆周运动对应的圆心角为 2α，则粒子在磁场中的运动时间为 t=πR/2v。",
            "质谱仪可以分析碘的各种同位素。",
        ],
    }

    search = "粒子做圆周运动对应的圆心角为 2α，则粒子在磁场中的运动时间为"

    assert _find_source_page_number(task, search) == 2


def test_pdf_page_locator_uses_retained_page_markdown():
    task = {
        "pdf_source_pages": [
            {"page_number": 4, "markdown": "第一页内容"},
            {"page_number": 5, "markdown": "如图所示，磁场半径为 r，磁感应强度大小为 B。"},
        ],
    }

    assert _find_source_page_number(task, "如图所示，磁场半径为 r，磁感应强度大小为 B") == 5


def test_page_locator_rejects_ambiguous_or_empty_matches():
    task = {
        "page_numbers": [1, 2],
        "source_page_texts": ["相同公式与条件", "相同公式与条件"],
    }

    assert _find_source_page_number(task, "相同公式与条件") is None
    assert _find_source_page_number(task, "") is None


def test_source_focus_estimates_the_formula_band_between_prose():
    task = {
        "document_type": "docx",
        "page_numbers": [1],
        "source_page_texts": [
            "第一段说明。\n第二段前置文字。\n目标公式所在行。\n第三段后置文字。\n第四段结尾。"
        ],
    }

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "第二段前置文字。\x00第三段后置文字。",
    )

    assert page_number == 1
    assert box and len(box) == 4
    assert 0 <= box[1] < box[3] <= 1000
    center = (box[1] + box[3]) / 2
    assert 200 <= center <= 800


def test_sparse_source_text_still_produces_a_zoomable_focus_band():
    task = {
        "document_type": "pdf",
        "pdf_source_pages": [
            {"page_number": 1, "markdown": "Before formula prose d2 d1 After formula prose"},
        ],
    }

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "Before formula prose\x00After formula prose\x00$d_2 < d_1$",
    )

    assert page_number == 1
    assert box and len(box) == 4
    assert box[3] - box[1] <= 300


def test_word_focus_prefers_the_formula_line_when_prose_anchors_are_short():
    task = {
        "document_type": "docx",
        "page_numbers": [1],
        "source_page_texts": [
            "标题行\n"
            "普通说明文字\n"
            "答案  由qv0B=mv02\n"
            "R\n"
            "得R=mv0\n"
            "qB\n"
            "如图所示\n"
            "后续解析内容"
        ],
    }

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "答案  由\x00得\x00$qv_{0}$",
    )

    assert page_number == 1
    center = (box[1] + box[3]) / 2
    assert 280 <= center <= 470

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "\x00\x00$qv_{0}$",
    )
    assert page_number == 1
    center = (box[1] + box[3]) / 2
    assert 280 <= center <= 470


def test_pdf_source_focus_uses_text_word_boxes(monkeypatch):
    import pymupdf as fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 200), "Before formula prose", fontsize=12)
    page.insert_text((72, 240), "After formula prose", fontsize=12)
    payload = document.tobytes()
    document.close()

    class Store:
        def source(self, task_id):
            return payload

    monkeypatch.setattr(app_module, "DOCUMENT_TASK_STORE", Store())
    task = {
        "document_type": "pdf",
        "pdf_source_pages": [{"page_number": 1, "markdown": "Before formula prose After formula prose"}],
    }

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "Before formula prose\x00After formula prose",
    )

    assert page_number == 1
    assert box and len(box) == 4
    center = (box[1] + box[3]) / 2
    assert 200 <= center <= 330


def test_pdf_source_focus_matches_two_character_formula_exactly(monkeypatch):
    import pymupdf as fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 120), "Before prose line", fontsize=12)
    page.insert_text((72, 300), "qvB equals something", fontsize=12)
    page.insert_text((72, 500), "After prose line", fontsize=12)
    payload = document.tobytes()
    document.close()

    class Store:
        def source(self, task_id):
            return payload

    monkeypatch.setattr(app_module, "DOCUMENT_TASK_STORE", Store())
    task = {
        "document_type": "pdf",
        "pdf_source_pages": [{"page_number": 1, "markdown": "Before prose line qvB equals something After prose line"}],
    }

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "Before prose line\x00After prose line\x00$qv$",
    )

    assert page_number == 1
    center = (box[1] + box[3]) / 2
    assert 300 <= center <= 420
    assert box[3] - box[1] < 120


def test_known_source_page_recovers_focus_without_a_retained_text_map(monkeypatch):
    import pymupdf as fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 180), "Before formula prose", fontsize=12)
    page.insert_text((72, 240), "qvB equals something", fontsize=12)
    page.insert_text((72, 420), "After formula prose", fontsize=12)
    payload = document.tobytes()
    document.close()

    class Store:
        def source(self, task_id):
            return payload

    monkeypatch.setattr(app_module, "DOCUMENT_TASK_STORE", Store())
    task = {"document_type": "pdf"}

    page_number, box = _find_source_focus(
        "00000000-0000-0000-0000-000000000000",
        task,
        "Before formula prose\x00After formula prose\x00$qv$",
        page_number_hint=1,
    )

    assert page_number == 1
    assert box and len(box) == 4
    center = (box[1] + box[3]) / 2
    assert 180 <= center <= 400
