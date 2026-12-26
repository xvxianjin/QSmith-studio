import io
import time
import uuid
import zipfile
from types import SimpleNamespace

import pymupdf as fitz

from qsmith.ingestion.document_task_store import DurableDocumentTasks


def _docx_bytes(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>"
            + text
            + "</w:t></w:r></w:p></w:body></w:document>",
        )
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )
    return buffer.getvalue()


def _pdf_bytes() -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "1. Independent answer")
    content = document.tobytes()
    document.close()
    return content


def _install_memory_tasks(monkeypatch):
    import qsmith.app as main

    tasks = DurableDocumentTasks(store=None, max_workers=1, max_queue=4)
    monkeypatch.setattr(main, "DOCUMENT_TASKS", tasks)
    monkeypatch.setattr(main, "DOCUMENT_TASK_STORE", None)
    monkeypatch.setattr(main, "DOCUMENT_TASK_INPUTS", {})
    monkeypatch.setattr(main, "DOCUMENT_TASK_ANSWERS", {})
    return main, tasks


def _wait_for_task(client, task_id):
    for _ in range(200):
        state = client.get(f"/api/tasks/{task_id}/status").json()
        if state.get("status") in {"completed", "error"}:
            return state
        time.sleep(0.01)
    raise AssertionError("后台任务未在测试预算内结束")


def test_pdf_paper_uses_word_answer_document(client, monkeypatch):
    main, tasks = _install_memory_tasks(monkeypatch)
    try:
        def worker(task_id, _content, _filename, *_args, **_kwargs):
            questions = [{
                "source_number": 1,
                "content": "第一题",
                "answer_markdown": "",
            }]
            diagnostics = {}
            main._apply_task_independent_answer_document(
                task_id,
                questions,
                diagnostics,
                temp_assets=[],
                check_cancelled=lambda: tasks.check_cancelled(task_id),
            )
            tasks.complete(
                task_id,
                data=questions,
                diagnostics=diagnostics,
                document_type="pdf",
                generate_answers=False,
            )

        monkeypatch.setattr(main, "run_pdf_parsing_task", worker)
        response = client.post(
            "/api/upload/pdf-task",
            files={
                "file": ("paper.pdf", _pdf_bytes(), "application/pdf"),
                "answer_file": (
                    "answers.docx",
                    _docx_bytes("1. Word 独立答案"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            },
            data={"client_request_id": str(uuid.uuid4())},
            headers={"X-Local-Token": main.LOCAL_TOKEN},
        )
        assert response.status_code == 200, response.text
        state = _wait_for_task(client, response.json()["task_id"])
        assert state["status"] == "completed", state
        assert state["data"][0]["answer_markdown"] == "Word 独立答案"
    finally:
        tasks.shutdown()


def test_word_paper_uses_pdf_answer_document(client, monkeypatch):
    main, tasks = _install_memory_tasks(monkeypatch)
    monkeypatch.setattr(
        main,
        "inspect_and_extract_pdf",
        lambda *_args, **_kwargs: {
            "pdf_type": "text_based",
            "pages": [{
                "page_index": 0,
                "needs_ocr": False,
                "markdown": "1. PDF 独立答案",
            }],
        },
    )
    try:
        def worker(task_id, _content, _filename, *_args, **_kwargs):
            questions = [{
                "source_number": 1,
                "content": "第一题",
                "answer_markdown": "",
            }]
            diagnostics = {}
            main._apply_task_independent_answer_document(
                task_id,
                questions,
                diagnostics,
                temp_assets=[],
                check_cancelled=lambda: tasks.check_cancelled(task_id),
            )
            tasks.complete(
                task_id,
                data=questions,
                diagnostics=diagnostics,
                document_type="docx",
                generate_answers=False,
            )

        monkeypatch.setattr(main, "run_docx_parsing_task", worker)
        response = client.post(
            "/api/upload/docx-task",
            files={
                "file": (
                    "paper.docx",
                    _docx_bytes("第一题"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
                "answer_file": ("answers.pdf", _pdf_bytes(), "application/pdf"),
            },
            data={"client_request_id": str(uuid.uuid4())},
            headers={"X-Local-Token": main.LOCAL_TOKEN},
        )
        assert response.status_code == 200, response.text
        state = _wait_for_task(client, response.json()["task_id"])
        assert state["status"] == "completed", state
        assert state["data"][0]["answer_markdown"] == "PDF 独立答案"
    finally:
        tasks.shutdown()


def test_word_paper_uses_word_answer_document(client, monkeypatch):
    main, tasks = _install_memory_tasks(monkeypatch)
    try:
        def worker(task_id, _content, _filename, *_args, **_kwargs):
            questions = [{
                "source_number": 1,
                "content": "第一题",
                "answer_markdown": "",
            }]
            diagnostics = {}
            main._apply_task_independent_answer_document(
                task_id,
                questions,
                diagnostics,
                temp_assets=[],
                check_cancelled=lambda: tasks.check_cancelled(task_id),
            )
            tasks.complete(
                task_id,
                data=questions,
                diagnostics=diagnostics,
                document_type="docx",
                generate_answers=False,
            )

        monkeypatch.setattr(main, "run_docx_parsing_task", worker)
        response = client.post(
            "/api/upload/docx-task",
            files={
                "file": (
                    "paper.docx",
                    _docx_bytes("第一题"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
                "answer_file": (
                    "answers.docx",
                    _docx_bytes("1. Word 跨文件答案"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            },
            data={"client_request_id": str(uuid.uuid4())},
            headers={"X-Local-Token": main.LOCAL_TOKEN},
        )
        assert response.status_code == 200, response.text
        state = _wait_for_task(client, response.json()["task_id"])
        assert state["status"] == "completed", state
        assert state["data"][0]["answer_markdown"] == "Word 跨文件答案"
    finally:
        tasks.shutdown()


def test_pdf_answer_uses_ocr_when_page_needs_ocr(monkeypatch):
    import qsmith.app as main

    monkeypatch.setattr(
        main,
        "inspect_and_extract_pdf",
        lambda *_args, **_kwargs: {
            "pdf_type": "scanned",
            "pages": [{
                "page_index": 0,
                "needs_ocr": True,
                "markdown": "",
            }],
        },
    )
    monkeypatch.setattr(main, "ocr_pdf_page_image", lambda *_args, **_kwargs: "1. OCR 答案")
    text = main._extract_answer_document_text(
        _pdf_bytes(),
        "answers.pdf",
    )
    assert text == "1. OCR 答案"


def test_answer_content_and_answer_file_are_mutually_exclusive(client):
    import qsmith.app as main

    response = client.post(
        "/api/ai/parse-paper",
        files={"answer_file": ("answers.docx", _docx_bytes("1. 答案"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"latex_content": "1. 题目", "answer_content": "1. 答案", "source_format": "tex"},
        headers={"X-Local-Token": main.LOCAL_TOKEN},
    )
    assert response.status_code == 400
    assert "一次只能提供一份独立答案文档" in response.text


def test_partial_numbered_matches_continue_with_model_alignment(monkeypatch):
    import qsmith.app as main

    questions = [
        {"source_number": 1, "content": "第一题", "answer_markdown": ""},
        {"source_number": 2, "content": "第二题", "answer_markdown": ""},
        {"source_number": 3, "content": "第三题", "answer_markdown": ""},
    ]
    monkeypatch.setattr(
        main,
        "extract_numbered_answers",
        lambda _text: ([{
            "source_number": 1,
            "answer_markdown": "A",
            "alignment": "source_number",
        }], {"status": "numbered", "accepted": 1}),
    )
    provider = SimpleNamespace(
        api_key="synthetic-key",
        model_name="synthetic-model",
        provider_label="synthetic-provider",
        requires_api_key=True,
    )
    monkeypatch.setattr(main, "resolve_text_provider", lambda _model: provider)
    batches = []

    def align(_provider, _model_name, _provider_name, rows, _answer_text, **_kwargs):
        batches.append([row["question_index"] for row in rows])
        return {"answers": [
            {
                "question_index": 1,
                "source_number": 2,
                "answer_markdown": "B",
                "source_excerpt": "2. B",
            },
            {
                "question_index": 2,
                "source_number": 3,
                "answer_markdown": "C",
                "source_excerpt": "3. C",
            },
        ]}

    monkeypatch.setattr(main, "_request_answer_alignment", align)
    diagnostics = {}
    report = main._apply_independent_answer_document(
        questions,
        "1. A\n2. B\n3. C",
        "answers.docx",
        diagnostics=diagnostics,
    )

    assert batches == [[1, 2]]
    assert [question["answer_markdown"] for question in questions] == ["A", "B", "C"]
    assert report["status"] == "matched"
    assert report["matched"] == 3
    assert report["numbered_parse"]["accepted"] == 1
