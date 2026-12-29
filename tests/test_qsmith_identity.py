from pathlib import Path

from qsmith import PROJECT_REPOSITORY, __version__
from qsmith.paths import COURSES_FILE, PROJECT_ROOT
from qsmith.runtime.env_settings import env_value
from qsmith.runtime.update_source import get_update_source


def test_qsmith_is_the_canonical_package_and_keeps_project_identity():
    assert Path(__import__("qsmith").__file__).parent.name == "qsmith"
    assert PROJECT_REPOSITORY == "xvxianjin/QSmith-studio"
    assert __version__ == "4.0.2"
    assert COURSES_FILE == PROJECT_ROOT / "qsmith" / "resources" / "courses.json"


def test_update_source_uses_only_qsmith_repository_variable():
    assert get_update_source({"QSMITH_UPDATE_REPO": "owner/new"})["repo"] == "owner/new"
    assert get_update_source({"QSMITH_UPDATE_REPO": ""})["enabled"] is False
    assert get_update_source({"OTHER_UPDATE_REPO": "owner/other"})["enabled"] is False


def test_pdf_ocr_concurrency_uses_only_qsmith_key():
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "QSMITH_PDF_OCR_CONCURRENCY": "8",
        "PDF_OCR_CONCURRENCY": "6",
    }) == "8"
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "PDF_OCR_CONCURRENCY": "6",
    }) is None
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "QSMITH_PDF_OCR_CONCURRENCY": "5",
    }) == "5"
    assert env_value("OTHER_SETTING", {"OTHER_SETTING": "7"}) is None
