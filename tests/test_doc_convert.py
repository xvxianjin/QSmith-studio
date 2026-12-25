"""Unit and upload-contract tests for legacy Word (.doc) import support."""
from __future__ import annotations

from pathlib import Path
import subprocess

import pytest


OLE2_DOC_SAMPLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
FAKE_DOCX_SAMPLE = b"PK\x03\x04" + b"\x14\x00\x00\x00" + b"fake-docx-body"
RTF_DOC_SAMPLE = b"{\\rtf1\\ansi\\deff0 {\\fonttbl {\\f0 SimSun;}} test}"
MHTML_DOC_SAMPLE = b"MIME-Version: 1.0\r\nContent-Type: multipart/related\r\n"
HTML_DOC_SAMPLE = b"<!DOCTYPE html><html><body><p>1. test</p></body></html>"


def test_legacy_doc_signature_detection():
    from qsmith.ingestion.word.doc_convert import (
        is_docx_bytes,
        is_supported_legacy_doc_bytes,
    )

    assert is_docx_bytes(FAKE_DOCX_SAMPLE) is True
    assert is_docx_bytes(OLE2_DOC_SAMPLE) is False
    assert is_docx_bytes(b"") is False

    for valid in (
        OLE2_DOC_SAMPLE,
        FAKE_DOCX_SAMPLE,
        RTF_DOC_SAMPLE,
        b"\xef\xbb\xbf  " + RTF_DOC_SAMPLE,
        MHTML_DOC_SAMPLE,
        HTML_DOC_SAMPLE,
        b"<?xml version='1.0'?><?mso-application progid='Word.Document'?>",
    ):
        assert is_supported_legacy_doc_bytes(valid) is True

    for invalid in (
        b"",
        b"%PDF-1.7\n1 0 obj",
        b"\x89PNG\r\n\x1a\n",
        b"MZ\x90\x00\x03\x00\x00\x00",
        b"\x01\x02\x03\x04\x05\x06\x07\x08",
    ):
        assert is_supported_legacy_doc_bytes(invalid) is False


def test_convert_misnamed_docx_passes_through_without_converter(monkeypatch):
    from qsmith.ingestion.word import doc_convert

    monkeypatch.setattr(
        doc_convert,
        "find_doc_converter",
        lambda: (_ for _ in ()).throw(AssertionError("should not invoke converter")),
    )
    assert doc_convert.convert_doc_bytes_to_docx(FAKE_DOCX_SAMPLE, filename="fake.doc") == FAKE_DOCX_SAMPLE


def test_convert_rejects_invalid_bytes_and_missing_converter(monkeypatch):
    from qsmith.ingestion.word import doc_convert

    with pytest.raises(doc_convert.DocConversionError, match="无效|不是有效"):
        doc_convert.convert_doc_bytes_to_docx(b"%PDF-1.7", filename="bad.doc")

    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: None)
    with pytest.raises(doc_convert.DocConversionError, match="Word|LibreOffice"):
        doc_convert.convert_doc_bytes_to_docx(OLE2_DOC_SAMPLE, filename="legacy.doc")


def test_convert_uses_word_com_with_macros_disabled_and_cleans_temp(monkeypatch):
    from qsmith.ingestion.word import doc_convert

    recorded = {}
    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: ("word", r"C:\Office\WINWORD.EXE"))
    monkeypatch.setattr(doc_convert.shutil, "which", lambda name: r"C:\Windows\powershell.exe" if "powershell" in name.lower() else None)

    def fake_run(cmd, cwd=None, capture_output=True, timeout=None, **kwargs):
        recorded["cmd"] = cmd
        recorded["cwd"] = Path(cwd)
        script_path = Path(cmd[cmd.index("-File") + 1])
        recorded["script"] = script_path.read_text(encoding="utf-8-sig")
        target_path = Path(cmd[-1])
        target_path.write_bytes(FAKE_DOCX_SAMPLE)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    converted = doc_convert.convert_doc_bytes_to_docx(OLE2_DOC_SAMPLE, filename="exam.doc")
    assert converted == FAKE_DOCX_SAMPLE
    assert "AutomationSecurity = 3" in recorded["script"]
    assert "SaveAs2" in recorded["script"]
    assert not recorded["cwd"].exists()


def test_convert_uses_libreoffice_isolated_profile_and_checks_output(monkeypatch):
    from qsmith.ingestion.word import doc_convert

    recorded = {}
    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: ("libreoffice", "/usr/bin/soffice"))

    def fake_run(cmd, cwd=None, capture_output=True, timeout=None, **kwargs):
        recorded["cmd"] = cmd
        recorded["cwd"] = Path(cwd)
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        (outdir / "source.docx").write_bytes(FAKE_DOCX_SAMPLE)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    converted = doc_convert.convert_doc_bytes_to_docx(OLE2_DOC_SAMPLE, filename="exam.doc")
    assert converted == FAKE_DOCX_SAMPLE
    assert any(arg.startswith("-env:UserInstallation=file://") for arg in recorded["cmd"])
    assert "--headless" in recorded["cmd"]
    assert "docx" in recorded["cmd"]
    assert not recorded["cwd"].exists()


def test_convert_enforces_output_size_and_timeout(monkeypatch):
    from qsmith.ingestion.word import doc_convert

    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: ("libreoffice", "/usr/bin/soffice"))

    def fake_oversize(cmd, cwd=None, capture_output=True, timeout=None, **kwargs):
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        (outdir / "source.docx").write_bytes(b"PK\x03\x04" + b"x" * 2048)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_oversize)
    with pytest.raises(doc_convert.DocConversionError, match="过大|上限"):
        doc_convert.convert_doc_bytes_to_docx(OLE2_DOC_SAMPLE, max_output_bytes=512)

    def fake_timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", fake_timeout)
    with pytest.raises(doc_convert.DocConversionError, match="超时"):
        doc_convert.convert_doc_bytes_to_docx(OLE2_DOC_SAMPLE, timeout_seconds=1)


def test_frontend_accepts_legacy_doc_extension():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "static" / "index.html").read_text(encoding="utf-8")
    import_js = (root / "static" / "js" / "import.js").read_text(encoding="utf-8")

    assert ".doc," in index_html or ".doc\"" in index_html
    assert "application/msword" in index_html
    assert "endsWith('.doc')" in import_js


def test_upload_docx_route_accepts_legacy_doc_and_converts_in_task(client, monkeypatch):
    import uuid
    import qsmith.app as main
    from qsmith.ingestion.word import doc_convert

    headers = {"X-Local-Token": main.LOCAL_TOKEN}

    # 1. Bogus .doc rejected with 400
    bad = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("bad.doc", b"%PDF-1.7 fake", "application/msword")},
        data={"client_request_id": str(uuid.uuid4())},
    )
    assert bad.status_code == 400

    # 2. Real OLE2 .doc rejected early when no converter available
    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: None)
    no_conv = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("legacy.doc", OLE2_DOC_SAMPLE, "application/msword")},
        data={"client_request_id": str(uuid.uuid4())},
    )
    assert no_conv.status_code == 400
    assert "Word" in no_conv.json()["message"] or "LibreOffice" in no_conv.json()["message"]

    # 3. Real OLE2 .doc accepted when converter exists, and idempotent retry returns same task_id
    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: ("word", r"C:\Office\WINWORD.EXE"))
    dispatched = []

    def fake_queue(content, filename, document_type, client_request_id, options, fn, args, function_kwargs=None):
        dispatched.append((content, filename, document_type, client_request_id))
        return {"status": "success", "task_id": "doc-task-1", "client_request_id": client_request_id}

    monkeypatch.setattr(main, "_queue_document_upload", fake_queue)
    req_id = str(uuid.uuid4())
    ok = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("chapter1.doc", OLE2_DOC_SAMPLE, "application/msword")},
        data={"client_request_id": req_id},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["task_id"] == "doc-task-1"
    assert dispatched[-1][0] == OLE2_DOC_SAMPLE
    assert dispatched[-1][1] == "chapter1.doc"
    assert dispatched[-1][2] == "docx"

    # 4. Misnamed .doc (actually .docx ZIP) works even when no converter is installed
    monkeypatch.setattr(doc_convert, "find_doc_converter", lambda: None)
    ok_fake = client.post(
        "/api/upload/docx-task",
        headers=headers,
        files={"file": ("misnamed.doc", FAKE_DOCX_SAMPLE, "application/msword")},
        data={"client_request_id": str(uuid.uuid4())},
    )
    assert ok_fake.status_code == 200, ok_fake.text


def test_run_docx_parsing_task_converts_legacy_doc_before_extraction(client, monkeypatch):
    import qsmith.app as main
    from qsmith.ingestion.word import doc_convert

    seen = {}

    def fake_convert(data, *, filename="source.doc", **kwargs):
        seen["convert_input"] = (data, filename)
        return FAKE_DOCX_SAMPLE

    def fake_extract(data, **kwargs):
        seen["extract_input"] = data
        return {"success": False, "error": "STOP_AFTER_CONVERT"}

    monkeypatch.setattr(doc_convert, "convert_doc_bytes_to_docx", fake_convert)
    monkeypatch.setattr(main, "extract_docx_markdown", fake_extract)

    task_id = "legacy-doc-task-test"
    main.DOCUMENT_TASKS.create(task_id, status="queued", document_type="docx")
    try:
        main.run_docx_parsing_task(
            task_id,
            OLE2_DOC_SAMPLE,
            "legacy_exam.doc",
            generate_answers=False,
            docx_verify_suspicions=False,
        )
        snapshot = main.DOCUMENT_TASKS.snapshot(task_id)
        assert seen["convert_input"] == (OLE2_DOC_SAMPLE, "legacy_exam.doc")
        assert seen["extract_input"] == FAKE_DOCX_SAMPLE
        assert snapshot["status"] == "error"
        assert "STOP_AFTER_CONVERT" in snapshot["error"]
    finally:
        with main.DOCUMENT_TASKS._lock:
            main.DOCUMENT_TASKS._records.pop(task_id, None)

