from pathlib import Path

from qsmith import PROJECT_REPOSITORY, UPSTREAM_REPO, __version__
from qsmith.paths import COURSES_FILE, PROJECT_ROOT
from qsmith.runtime.env_compat import env_value
from qsmith.runtime.update_source import get_update_source


def test_qsmith_is_the_canonical_package_and_keeps_project_identity():
    assert Path(__import__("qsmith").__file__).parent.name == "qsmith"
    assert PROJECT_REPOSITORY == "xvxianjin/physice-question-bank"
    assert UPSTREAM_REPO == "JudgePeach/math-question-bank"
    assert __version__ == "3.1.0"
    assert COURSES_FILE == PROJECT_ROOT / "qsmith" / "resources" / "courses.json"


def test_new_update_key_has_priority_over_legacy_key_even_when_empty():
    assert get_update_source({"QSMITH_UPDATE_REPO": "owner/new"})["repo"] == "owner/new"
    assert get_update_source({
        "QSMITH_UPDATE_REPO": "",
        "MATHBANK_UPDATE_REPO": "owner/legacy",
    })["enabled"] is False
    assert get_update_source({"MATHBANK_UPDATE_REPO": "owner/legacy"})["repo"] == "owner/legacy"


def test_new_pdf_concurrency_key_accepts_both_legacy_forms():
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "QSMITH_PDF_OCR_CONCURRENCY": "8",
        "PDF_OCR_CONCURRENCY": "6",
    }) == "8"
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "PDF_OCR_CONCURRENCY": "6",
    }) == "6"
    assert env_value("QSMITH_PDF_OCR_CONCURRENCY", {
        "MATHBANK_PDF_OCR_CONCURRENCY": "5",
    }) == "5"
