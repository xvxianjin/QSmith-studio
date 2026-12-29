"""Build verified Windows and macOS release archives for QSmith Studio.

The release builder deliberately fails closed: downloaded runtimes must match
their pinned SHA-256 values, cached downloads are rechecked on every build, and
only an explicit application allowlist is copied into staging directories.
"""

import hashlib
import hmac
import importlib
import inspect
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from qsmith import __version__
from qsmith.curriculum.curriculums import CURRICULUM_NAMES
from qsmith.paths import BUILD_CACHE_DIR, DIST_DIR as PROJECT_DIST_DIR, PROJECT_ROOT
from qsmith.runtime import release_policy


# Paths
BASE_DIR = str(PROJECT_ROOT)
DIST_DIR = str(PROJECT_DIST_DIR)
BUILD_DIR = os.path.join(DIST_DIR, "qsmith-studio-windows")
PYTHON_DIR = os.path.join(BUILD_DIR, "python")
WHEELS_DIR = os.path.join(DIST_DIR, "wheels")
SITE_PACKAGES = os.path.join(PYTHON_DIR, "site-packages")
CACHE_DIR = str(BUILD_CACHE_DIR)
CACHE_WHEELS_DIR = os.path.join(CACHE_DIR, "wheels")
MACOS_BUILD_DIR = os.path.join(DIST_DIR, "qsmith-studio-macos")

PYTHON_ZIP_URL = (
    "https://www.python.org/ftp/python/3.10.11/"
    "python-3.10.11-embed-amd64.zip"
)
PYTHON_ZIP_SHA256 = "608619f8619075629c9c69f361352a0da6ed7e62f83a0e19c63e0ea32eb7629d"
NUGET_ZIP_URL = (
    "https://api.nuget.org/v3-flatcontainer/python/3.10.11/"
    "python.3.10.11.nupkg"
)
NUGET_ZIP_SHA256 = "7c6f99b160a36a7e09492dfcff2b0a3a60bb5229ca44cdcc3ecb32871a6144d0"

# Microsoft Visual C++ Runtime used by the pinned Windows wheels.  The
# production DLLs below come from the Visual Studio 2026 Stable VC\Redist
# payload, not from debug_nonredist and not from an unversioned third-party
# DLL mirror.  Microsoft requires the deployed Runtime to be at least as new
# as the MSVC tools used to build an application; current greenlet/Pillow
# wheels use linker 14.51.
MSVC_REDIST_VSIX_URL = (
    "https://download.visualstudio.microsoft.com/download/pr/"
    "3984a6ef-2ffc-4c07-962e-bf9e9b862819/"
    "24a1c8dba0376d9b008ac2ba430d13c06664fc6f163511fd7866485030e289af/"
    "Microsoft.VC.14.51.CRT.Redist.X64.base.vsix"
)
MSVC_REDIST_VSIX_SHA256 = (
    "24a1c8dba0376d9b008ac2ba430d13c06664fc6f163511fd7866485030e289af"
)
MSVC_REDIST_PACKAGE_ID = "Microsoft.VC.14.51.CRT.Redist.X64.base"
MSVC_REDIST_PACKAGE_VERSION = "14.51.36247"
MSVC_REDIST_MEMBER_ROOT = (
    "Contents/VC/Redist/MSVC/14.51.36231/x64/Microsoft.VC145.CRT"
)
MSVC_RUNTIME_DLLS = {
    "msvcp140.dll": (
        f"{MSVC_REDIST_MEMBER_ROOT}/msvcp140.dll",
        "7c26614e1d733892c2deac7e245ce115504b1d80592dd0a01b08e3e5a55f89ca",
    ),
    "vcruntime140.dll": (
        f"{MSVC_REDIST_MEMBER_ROOT}/vcruntime140.dll",
        "d1f4225df2cd877dbf130d5668a021dce3f94118455ff5ec952061c30afc9ce7",
    ),
    "vcruntime140_1.dll": (
        f"{MSVC_REDIST_MEMBER_ROOT}/vcruntime140_1.dll",
        "a7146c08f89fe5b04541ab507cdb59ff7b44534d4ba3c668a426c6450a03434e",
    ),
}
MSVC_RUNTIME_NOTICE_NAME = "MICROSOFT-VC-RUNTIME-SOURCE.txt"
MSVC_RUNTIME_NOTICE = f"""Microsoft Visual C++ x64 Runtime files

Package: {MSVC_REDIST_PACKAGE_ID} {MSVC_REDIST_PACKAGE_VERSION}
Source: {MSVC_REDIST_VSIX_URL}
Archive SHA-256: {MSVC_REDIST_VSIX_SHA256}
Files: {', '.join(MSVC_RUNTIME_DLLS)}
Supported QSmith Studio target: Windows 10/11 x64

The DLLs are copied unmodified from the production VC\\Redist directory.
Redistribution is subject to the Microsoft Visual Studio license terms:
https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution
"""

ROOT_FILE_ALLOWLIST = (
    "main.py",
    "QSmith Studio 覆盖升级说明.txt",
    "requirements.txt",
    "README.md",
    "README_EN.md",
    "LICENSE",
    "NOTICE",
)
STATIC_ALLOWLIST = (
    "index.html",
    "apple-touch-icon.png",
    "favicon.ico",
    "favicon.png",
    "favicon.svg",
    "css",
    "js",
    "lib",
)
HIDDEN_FILE_ALLOWLIST = set(release_policy.ALLOWED_HIDDEN_NAMES)
STATIC_ALLOWED_SUFFIXES = frozenset(
    {
        ".css",
        ".gif",
        ".html",
        ".ico",
        ".jpeg",
        ".jpg",
        ".js",
        ".otf",
        ".png",
        ".svg",
        ".ttf",
        ".txt",
        ".webp",
        ".woff",
        ".woff2",
    }
)
TEMPLATES_ALLOWED_SUFFIXES = frozenset(
    {
        ".bib",
        ".bst",
        ".cfg",
        ".cls",
        ".clo",
        ".def",
        ".fd",
        ".ltx",
        ".sty",
        ".tex",
        ".txt",
    }
)
QSMITH_RESOURCE_ALLOWED_SUFFIXES = frozenset({".json", ".txt"})
QSMITH_DOCUMENT_NAMES = frozenset({"README.md", "contract.md"})
SCRIPTS_RELEASE_ALLOWLIST = (
    "__init__.py",
    "annotation_batches.py",
    "apply_update.py",
    "backup.py",
    "desktop_service.py",
    "local_lifecycle.py",
    "local_launcher.py",
    "migrate_choice_parentheses.py",
    "migrate_fillin.py",
    "release_overlay.py",
    "restore.py",
    "search_questions.py",
    "tiered_storage.py",
    "windows_launcher.py",
)
WINDOWS_DESKTOP_EXECUTABLE = "QSmith Studio.exe"
WINDOWS_DESKTOP_RUNTIME_DIR = "desktop-runtime"
WINDOWS_DESKTOP_MANAGED_ROOTS = (
    WINDOWS_DESKTOP_EXECUTABLE,
    WINDOWS_DESKTOP_RUNTIME_DIR,
)
WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES = frozenset(
    {
        "Microsoft.Web.WebView2.Core.dll",
        "Microsoft.Web.WebView2.WinForms.dll",
        "WebView2Loader.dll",
    }
)
WINDOWS_DESKTOP_RUNTIME_OPTIONAL_FILES = frozenset(
    {
        "LICENSE",
        "LICENSE.txt",
        "NOTICE",
        "NOTICE.txt",
        "ThirdPartyNotices.txt",
        "WebView2-LICENSE.txt",
        "MICROSOFT-WEBVIEW2-NOTICE.txt",
        "WEBVIEW2-LICENSE.txt",
        "WEBVIEW2-NOTICE.txt",
    }
)
WINDOWS_DESKTOP_RUNTIME_FILES = (
    WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES
    | WINDOWS_DESKTOP_RUNTIME_OPTIONAL_FILES
)
DESKTOP_BUILD_CONFIG_RELATIVE_PATH = "desktop/build-config.json"
DESKTOP_HOST_BUILDER_MODULE = "scripts.build_desktop_host"
COURSE_RUNTIME_FILES = frozenset({
    "qsmith/app/__init__.py",
    "qsmith/app/agent_api.py",
    "qsmith/app/routes/__init__.py",
    "qsmith/app/routes/ai.py",
    "qsmith/app/routes/curriculum.py",
    "qsmith/app/routes/exchange.py",
    "qsmith/app/routes/ingestion.py",
    "qsmith/app/routes/papers.py",
    "qsmith/app/routes/questions.py",
    "qsmith/app/routes/rendering.py",
    "qsmith/app/routes/runtime.py",
    "qsmith/curriculum/__init__.py",
    "qsmith/curriculum/courses.py",
    "qsmith/curriculum/course_api.py",
    "qsmith/curriculum/course_curriculum.py",
    "qsmith/curriculum/curriculums.py",
    "qsmith/curriculum/knowledge_points.py",
    "qsmith/curriculum/physics_curriculums.py",
    "qsmith/curriculum/physics_groups.py",
    "qsmith/curriculum/sub_knowledge.py",
    "qsmith/questions/__init__.py",
    "qsmith/questions/agent_reads.py",
    "qsmith/questions/complexity.py",
    "qsmith/questions/content_locks.py",
    "qsmith/questions/derived_profile.py",
    "qsmith/questions/fts_search.py",
    "qsmith/questions/inventory.py",
    "qsmith/questions/question_annotation_service.py",
    "qsmith/questions/question_annotations.py",
    "qsmith/questions/question_cards.py",
    "qsmith/questions/question_duplicate_service.py",
    "qsmith/questions/question_duplicates.py",
    "qsmith/questions/question_queries.py",
    "qsmith/questions/question_reads.py",
    "qsmith/questions/question_references.py",
    "qsmith/questions/question_search.py",
    "qsmith/questions/question_topics.py",
    "qsmith/questions/source_profile.py",
    "qsmith/questions/source_review_focus.py",
    "qsmith/questions/source_review_images.py",
    "qsmith/questions/source_review_repair.py",
    "qsmith/questions/source_review_results.py",
    "qsmith/exchange/__init__.py",
    "qsmith/exchange/background_export.py",
    "qsmith/exchange/content_sources.py",
    "qsmith/exchange/library_transfer.py",
    "qsmith/exchange/library_transfer_tasks.py",
    "qsmith/exchange/library_transfer_upload.py",
    "qsmith/exchange/question_file_export.py",
    "qsmith/ai/__init__.py",
    "qsmith/ai/ai_classification.py",
    "qsmith/ai/ai_http.py",
    "qsmith/ai/ai_json.py",
    "qsmith/ai/ai_knowledge_points.py",
    "qsmith/ai/ai_providers.py",
    "qsmith/ai/ai_stream.py",
    "qsmith/ai/classification_policy.py",
    "qsmith/ai/knowledge_annotation_guidance.py",
    "qsmith/ai/knowledge_annotation_targets.py",
    "qsmith/ai/knowledge_image_evidence.py",
    "qsmith/ai/knowledge_prompt_profiles.py",
    "qsmith/ai/knowledge_solution_context.py",
    "qsmith/ai/math_annotation.py",
    "qsmith/ai/physics_annotation.py",
    "qsmith/ai/teaching_metadata.py",
    "qsmith/ai/prompts.py",
    "qsmith/ai/prompts_business.py",
    "qsmith/ai/tikz_circle_review.py",
    "qsmith/ai/tikz_geometry.py",
    "qsmith/ai/tikz_geometry_protocol.py",
    "qsmith/ai/tikz_label_layout.py",
    "qsmith/ai/tikz_spatial.py",
    "qsmith/ingestion/__init__.py",
    "qsmith/ingestion/document_requests.py",
    "qsmith/ingestion/document_task_store.py",
    "qsmith/ingestion/import_classification.py",
    "qsmith/ingestion/import_review.py",
    "qsmith/ingestion/paper_parse.py",
    "qsmith/ingestion/word/__init__.py",
    "qsmith/ingestion/word/doc_convert.py",
    "qsmith/ingestion/word/docx_helper.py",
    "qsmith/ingestion/word/docx_source_assets.py",
    "qsmith/ingestion/word/docx_source_evidence.py",
    "qsmith/ingestion/word/docx_source_scopes.py",
    "qsmith/ingestion/word/docx_source_verify.py",
    "qsmith/ingestion/word/mathml_helper.py",
    "qsmith/ingestion/word/mtef_helper.py",
    "qsmith/ingestion/word/omml_helper.py",
    "qsmith/ingestion/word/source_hybrid_request.py",
    "qsmith/ingestion/word/source_metadata.py",
    "qsmith/ingestion/word/source_metadata_request.py",
    "qsmith/ingestion/word/word_classification_scope.py",
    "qsmith/ingestion/word/word_hybrid_plan.py",
    "qsmith/ingestion/word/word_hybrid_request.py",
    "qsmith/ingestion/word/word_source_dependencies.py",
    "qsmith/ingestion/image/__init__.py",
    "qsmith/ingestion/image/ocr_figure_review.py",
    "qsmith/ingestion/image/ocr_illustrations.py",
    "qsmith/ingestion/image/ocr_raster_layout.py",
    "qsmith/ingestion/pdf/__init__.py",
    "qsmith/ingestion/pdf/content_locks.py",
    "qsmith/ingestion/pdf/document_project_api.py",
    "qsmith/ingestion/pdf/document_project_draft.py",
    "qsmith/ingestion/pdf/document_project_import.py",
    "qsmith/ingestion/pdf/document_project_parse.py",
    "qsmith/ingestion/pdf/document_project_pipeline.py",
    "qsmith/ingestion/pdf/document_project_service.py",
    "qsmith/ingestion/pdf/document_projects.py",
    "qsmith/ingestion/pdf/mineru_api.py",
    "qsmith/ingestion/pdf/pdf_blank_pages.py",
    "qsmith/ingestion/pdf/pdf_draft_metadata.py",
    "qsmith/ingestion/pdf/pdf_fidelity.py",
    "qsmith/ingestion/pdf/pdf_figure_pipeline.py",
    "qsmith/ingestion/pdf/pdf_figure_recovery.py",
    "qsmith/ingestion/pdf/pdf_figure_review.py",
    "qsmith/ingestion/pdf/pdf_figures.py",
    "qsmith/ingestion/pdf/pdf_formula_review.py",
    "qsmith/ingestion/pdf/pdf_fragment_draft.py",
    "qsmith/ingestion/pdf/pdf_fragment_sources.py",
    "qsmith/ingestion/pdf/pdf_full_context_split.py",
    "qsmith/ingestion/pdf/pdf_hybrid_plan.py",
    "qsmith/ingestion/pdf/pdf_hybrid_request.py",
    "qsmith/ingestion/pdf/pdf_inspector_helper.py",
    "qsmith/ingestion/pdf/pdf_layout.py",
    "qsmith/ingestion/pdf/pdf_legacy_parse.py",
    "qsmith/ingestion/pdf/pdf_local_draft.py",
    "qsmith/ingestion/pdf/pdf_local_request.py",
    "qsmith/ingestion/pdf/pdf_local_structure.py",
    "qsmith/ingestion/pdf/pdf_mineru_source.py",
    "qsmith/ingestion/pdf/pdf_native_math.py",
    "qsmith/ingestion/pdf/pdf_native_math_quality.py",
    "qsmith/ingestion/pdf/pdf_native_regions.py",
    "qsmith/ingestion/pdf/pdf_navigation_cache.py",
    "qsmith/ingestion/pdf/pdf_ocr_archive.py",
    "qsmith/ingestion/pdf/pdf_ocr_capacity.py",
    "qsmith/ingestion/pdf/pdf_ocr_protocol_recovery.py",
    "qsmith/ingestion/pdf/pdf_page_fragments.py",
    "qsmith/ingestion/pdf/pdf_page_vision.py",
    "qsmith/ingestion/pdf/pdf_partial_recovery.py",
    "qsmith/ingestion/pdf/pdf_raster_guard.py",
    "qsmith/ingestion/pdf/pdf_region_vision.py",
    "qsmith/ingestion/pdf/pdf_request_pipeline.py",
    "qsmith/ingestion/pdf/pdf_source_metadata.py",
    "qsmith/ingestion/pdf/pdf_source_numbers.py",
    "qsmith/ingestion/pdf/pdf_source_scopes.py",
    "qsmith/ingestion/pdf/pdf_source_verify.py",
    "qsmith/ingestion/pdf/pdf_split_parallel.py",
    "qsmith/ingestion/pdf/pdf_symbol_risks.py",
    "qsmith/ingestion/pdf/pdf_task_resume.py",
    "qsmith/ingestion/pdf/pdf_transcript_quality.py",
    "qsmith/ingestion/pdf/pdf_transcript_recovery.py",
    "qsmith/ingestion/pdf/pdf_transcription_checkpoint.py",
    "qsmith/ingestion/pdf/pdf_transcription_scopes.py",
    "qsmith/ingestion/pdf/pdf_vision_details.py",
    "qsmith/ingestion/pdf/pdf_vision_request.py",
    "qsmith/papers/paper_exam_profile.py",
    "qsmith/papers/paper_selection.py",
    "qsmith/papers/paper_selection_ai.py",
    "qsmith/papers/paper_standard_alignment.py",
    "qsmith/papers/paper_standards.py",
    "qsmith/rendering/export_preflight.py",
    "qsmith/rendering/latex_diagnostics.py",
    "qsmith/rendering/markdown_exam_import.py",
    "qsmith/rendering/paper_latex_export.py",
    "qsmith/rendering/tex_exam_import.py",
    "qsmith/rendering/word_export_helper.py",
    "qsmith/rendering/word_lists.py",
    "qsmith/rendering/word_math.py",
    "qsmith/runtime/update_source.py",
    "qsmith/runtime/__init__.py",
    "qsmith/runtime/env_settings.py",
    "qsmith/runtime/pandoc_runtime.py",
    "qsmith/resources/courses.json",
    "qsmith/resources/knowledge_catalogs.json",
    "qsmith/resources/physics/ap_c_mechanics.json",
    "qsmith/resources/physics/ap_c_em.json",
    "qsmith/resources/physics/cn_physics_renjiao_2019.json",
    "qsmith/resources/physics/knowledge_points/knowledge_points_ap_mechanics.v1.json",
    "qsmith/resources/physics/knowledge_points/knowledge_points_cn_mechanics.v1.json",
    "qsmith/resources/physics/topics/topics_high_school_physics.v1.json",
    "qsmith/resources/topics/topics_cn_hs_math.v1.json",
    "qsmith/resources/topics/topics_ap_physics_c_mechanics.v1.json",
    "qsmith/resources/topics/topics_ap_physics_c_em.v1.json",
    "qsmith/resources/physics/groups/cn_physics_groups.json",
    *(f"qsmith/resources/curriculums/{code}.json" for code in CURRICULUM_NAMES),
})
# Reviewed local-only maintenance tools and the source-only release builder.
# Match project-relative paths so runtime resources and dependency names survive.
INTERNAL_TOOL_RELEASE_PATHS = frozenset({
    "qsmith/association_batch.py",
    "qsmith/classification_proposals.py",
    "qsmith/difficulty_batch.py",
    "qsmith/knowledge_backfill.py",
    "qsmith/knowledge_backfill_apply.py",
    "qsmith/question_exchange.py",
    "qsmith/zhixue_archive_conversion.py",
    "scripts/association_batch.py",
    "scripts/audit_subquestion_numbering.py",
    "scripts/backfill_question_references.py",
    "tests/test_backfill_question_references.py",
    "tests/test_question_references_exchange.py",
    "scripts/classification_proposals.py",
    "scripts/difficulty_batch.py",
    "scripts/difficulty_classify.py",
    "scripts/knowledge_backfill.py",
    "scripts/knowledge_backfill_apply.py",
    "scripts/question_exchange.py",
    "scripts/zhixue_archive_preview.py",
    "scripts/zhixue_formula_check.js",
    "tests/test_zhixue_archive_preview.py",
    "tests/test_zhixue_archive_conversion.py",
    "tests/test_zhixue_render_contract.py",
    "scripts/resources",
    "scripts/migrate_word_math_private_chars.py",
    "scripts/build_release.py",
    "scripts/build_tailwind.py",
    "scripts/build_desktop_host.py",
    "scripts/README.md",
    "scripts/governance",
    "desktop",
})
FORBIDDEN_RELEASE_PARTS = set(release_policy.FORBIDDEN_PATH_PARTS)
FORBIDDEN_RELEASE_SUFFIXES = set(release_policy.SENSITIVE_SUFFIXES)
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
RELEASE_OUTPUT_NAMES = (
    "QSmith-Studio-Windows-x64.zip",
    "QSmith-Studio-Windows-x64.zip.sha256",
    "QSmith-Studio-macOS.zip",
    "QSmith-Studio-macOS.zip.sha256",
)
# These directories are shipped by pinned wheels but are not needed at runtime.
# Keep the list explicit so a newly introduced package payload still fails the
# release allowlist review instead of being silently discarded.
DEPENDENCY_TEST_PATHS = (
    Path("certifi", "tests"),
    Path("colorama", "tests"),
    Path("fastapi", ".agents"),
    Path("greenlet", "tests"),
)
OVERLAY_PROTECTED_PATHS = release_policy.PROTECTED_DATA_PATHS
OVERLAY_MANAGED_ROOTS = (
    "main.py",
    "QSmith Studio 覆盖升级说明.txt",
    "requirements.txt",
    "README.md",
    "README_EN.md",
    "LICENSE",
    "NOTICE",
    "qsmith",
    "scripts",
    "static",
    "templates",
    *WINDOWS_DESKTOP_MANAGED_ROOTS,
)
WINDOWS_LAUNCHER_NAME = "启动QSmith Studio.bat"
WINDOWS_LAUNCHER_HELPER = "scripts/windows_launcher.py"
RUNTIME_POLICY_FILES = frozenset({"qsmith/runtime/release_policy.py"})
RUNTIME_REQUIRED_SCRIPTS = frozenset({
    "scripts/__init__.py",
    "scripts/apply_update.py",
    "scripts/desktop_service.py",
    "scripts/local_lifecycle.py",
    "scripts/local_launcher.py",
    "scripts/release_overlay.py",
})
REQUIRED_FILES = {
    "macos": frozenset(
        {
            "main.py",
            "requirements.txt",
            "QSmith Studio 覆盖升级说明.txt",
            "qsmith/__init__.py",
            *RUNTIME_REQUIRED_SCRIPTS,
            "static/index.html",
            "static/uploads/.gitkeep",
            "启动QSmith Studio.command",
            *RUNTIME_POLICY_FILES,
        }
    ),
    "windows-x64": frozenset(
        {
            "main.py",
            "requirements.txt",
            "QSmith Studio 覆盖升级说明.txt",
            "qsmith/__init__.py",
            *RUNTIME_REQUIRED_SCRIPTS,
            "scripts/windows_launcher.py",
            "static/index.html",
            "static/uploads/.gitkeep",
            "启动QSmith Studio.bat",
            "python/python.exe",
            "python/python310.zip",
            "python/_sqlite3.pyd",
            *(f"python/{name}" for name in MSVC_RUNTIME_DLLS),
            f"python/{MSVC_RUNTIME_NOTICE_NAME}",
            *RUNTIME_POLICY_FILES,
        }
    ),
}


def sha256_file(path):
    """Return the lowercase SHA-256 digest for *path*."""
    digest = hashlib.sha256()
    with open(path, "rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path, expected_sha256, label="download"):
    """Fail closed unless *path* matches a syntactically valid pinned digest."""
    expected = str(expected_sha256).strip().lower()
    if not SHA256_PATTERN.fullmatch(expected):
        raise RuntimeError(f"{label} has no valid pinned SHA-256")
    actual = sha256_file(path)
    if not hmac.compare_digest(actual, expected):
        raise RuntimeError(
            f"{label} SHA-256 mismatch: expected {expected}, got {actual}"
        )
    return actual


def validate_zip(path, label="archive"):
    """Check ZIP structure and every member CRC before extraction."""
    release_policy.validate_zip_file(
        path, label=label, verify_crc=True, reject_sensitive=False
    )


def _validate_https_url(url, label):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise RuntimeError(f"{label} download URL must use HTTPS")


def download_verified(url, cache_path, expected_sha256, label):
    """Return a verified cache file, downloading atomically when necessary."""
    _validate_https_url(url, label)
    expected = str(expected_sha256).strip().lower()
    if not SHA256_PATTERN.fullmatch(expected):
        raise RuntimeError(f"{label} has no valid pinned SHA-256")

    cache_path = os.fspath(cache_path)
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    if os.path.isfile(cache_path):
        try:
            verify_sha256(cache_path, expected, label)
            validate_zip(cache_path, label)
            print(f"[cache] Using verified cached {label}...")
            return cache_path
        except RuntimeError as exc:
            # Keep the old cache untouched until a replacement is fully verified.
            print(f"[warning] Ignoring invalid cached {label}: {exc}")

    print(f"[download] Downloading {label} from {url}...")
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{Path(cache_path).name}.",
        suffix=".download",
        dir=os.path.dirname(cache_path),
    )
    os.close(file_descriptor)
    try:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": f"QSmith-Studio-release-builder/{__version__}"},
        )
        with urllib.request.urlopen(request, timeout=60) as response, open(
            temporary_path, "wb"
        ) as target:
            final_url = response.geturl() if hasattr(response, "geturl") else url
            _validate_https_url(final_url, label)
            shutil.copyfileobj(response, target, length=1024 * 1024)

        verify_sha256(temporary_path, expected, label)
        validate_zip(temporary_path, label)
        os.replace(temporary_path, cache_path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
    return cache_path


def _safe_zip_members(zip_ref):
    """Return members after shared path/link/size ZIP policy validation."""
    return release_policy.validate_zip_members(
        zip_ref, label="ZIP archive", reject_sensitive=False
    )


def _atomic_write_bytes(path, content):
    """Atomically replace *path* with already-validated binary content."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _pe_machine(payload, label="PE file"):
    """Return the COFF machine value from a small, already hash-pinned DLL."""

    payload = bytes(payload)
    if len(payload) < 64 or payload[:2] != b"MZ":
        raise RuntimeError(f"{label} is not a valid PE file")
    pe_offset = int.from_bytes(payload[0x3C:0x40], "little")
    if pe_offset < 0 or pe_offset + 6 > len(payload):
        raise RuntimeError(f"{label} has an invalid PE header")
    if payload[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise RuntimeError(f"{label} has no PE signature")
    return int.from_bytes(payload[pe_offset + 4 : pe_offset + 6], "little")


def validate_release_source():
    """Fail before packaging when release-critical imports or hints are broken."""
    print("[validate] Validating release source imports and type annotations...")
    validation_code = (
        "from typing import get_type_hints; "
        "from qsmith.ai.ai_json import parse_ai_json; "
        "get_type_hints(parse_ai_json)"
    )
    subprocess.check_call([sys.executable, "-c", validation_code], cwd=BASE_DIR)

    compile_code = (
        "from pathlib import Path; "
        "from scripts.build_release import _is_internal_tool_release_path; "
        "[compile(p.read_bytes(), str(p), 'exec') "
        "for root in ('qsmith', 'scripts') "
        "for p in Path(root).rglob('*.py') "
        "if not _is_internal_tool_release_path(p)]"
    )
    subprocess.check_call([sys.executable, "-c", compile_code], cwd=BASE_DIR)

    python310 = shutil.which("python3.10")
    if python310:
        subprocess.check_call(
            [python310, "-c", "import qsmith.ai.ai_json"],
            cwd=BASE_DIR,
        )


def validate_target_requirements():
    """Validate explicit CPython 3.10 pins without evaluating host markers.

    The source install supports two reviewed Pillow pins. Windows retains the
    old pin only for compatibility; this does not remediate its decoder CVEs.
    Every other pin must match so the independent target lock cannot drift.
    """
    pillow_markers = {
        'pillow==12.3.0; python_version < "3.11"',
        'pillow==13.0.0; python_version >= "3.11"',
    }

    def read_pins(name, allowed_markers=()):
        path = Path(BASE_DIR, name)
        if not path.is_file():
            raise RuntimeError(f"missing target requirements: {name}")
        pins = set()
        names = set()
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = raw.partition("#")[0].strip()
            if not line:
                continue
            if line in pins:
                raise RuntimeError(f"{name}:{number}: duplicate dependency")
            if line not in allowed_markers:
                match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([A-Za-z0-9][A-Za-z0-9.!+_-]*)", line)
                if not match:
                    raise RuntimeError(f"{name}:{number}: require an explicit pin, not host markers or includes")
                package = re.sub(r"[-_.]+", "-", match.group(1)).lower()
                if package in names:
                    raise RuntimeError(f"{name}:{number}: duplicate dependency name")
                names.add(package)
            pins.add(line)
        return pins

    runtime = read_pins("requirements.txt", pillow_markers)
    if not pillow_markers.issubset(runtime) or any(
        line.lower().startswith("pillow==") and line not in pillow_markers
        for line in runtime
    ):
        raise RuntimeError("source Pillow pins must match the reviewed Python version policy")
    expected_windows = (runtime - pillow_markers) | {"pillow==12.3.0"}
    windows = read_pins("requirements-windows.txt")
    if windows != expected_windows:
        raise RuntimeError("Windows CPython 3.10 pins differ from the reviewed runtime target lock")


def _remove_release_outputs():
    """Remove only known final archives, never unrelated dist contents."""

    for name in RELEASE_OUTPUT_NAMES:
        Path(DIST_DIR, name).unlink(missing_ok=True)


def clean_directories():
    print("[build] Cleaning old directories...")
    os.makedirs(DIST_DIR, exist_ok=True)
    for path in (BUILD_DIR, WHEELS_DIR, MACOS_BUILD_DIR):
        shutil.rmtree(path, ignore_errors=True)
    _remove_release_outputs()
    os.makedirs(PYTHON_DIR, exist_ok=True)
    os.makedirs(WHEELS_DIR, exist_ok=True)
    os.makedirs(SITE_PACKAGES, exist_ok=True)


def download_python():
    cache_path = os.path.join(CACHE_DIR, "python_embed.zip")
    download_verified(
        PYTHON_ZIP_URL,
        cache_path,
        PYTHON_ZIP_SHA256,
        "Python 3.10.11 embedded runtime",
    )
    print("[build] Extracting Python...")
    with zipfile.ZipFile(cache_path, "r") as zip_ref:
        zip_ref.extractall(PYTHON_DIR, members=_safe_zip_members(zip_ref))


def download_and_extract_sqlite():
    cache_path = os.path.join(CACHE_DIR, "python_nuget.zip")
    download_verified(
        NUGET_ZIP_URL,
        cache_path,
        NUGET_ZIP_SHA256,
        "official CPython NuGet package",
    )

    print("[build] Extracting sqlite3 binaries...")
    required_members = {
        "tools/DLLs/_sqlite3.pyd": os.path.join(PYTHON_DIR, "_sqlite3.pyd"),
        "tools/DLLs/sqlite3.dll": os.path.join(PYTHON_DIR, "sqlite3.dll"),
    }
    extracted_members = set()
    with zipfile.ZipFile(cache_path, "r") as zip_ref:
        _ = list(_safe_zip_members(zip_ref))
        for member in zip_ref.namelist():
            if member in required_members:
                target_path = required_members[member]
                with zip_ref.open(member) as source, open(target_path, "wb") as target:
                    shutil.copyfileobj(source, target)
                extracted_members.add(member)
            elif member.startswith("tools/Lib/sqlite3/") and not member.endswith("/"):
                relative_path = Path(member).relative_to("tools/Lib")
                target_path = Path(SITE_PACKAGES, relative_path)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zip_ref.open(member) as source, open(target_path, "wb") as target:
                    shutil.copyfileobj(source, target)

    missing = sorted(set(required_members) - extracted_members)
    if missing:
        raise RuntimeError(f"official CPython NuGet package is missing: {missing}")
    print("[ok] sqlite3 binaries injected successfully.")


def download_and_extract_msvc_runtime():
    """Inject the pinned production x64 MSVC Runtime from Microsoft's VSIX."""

    cache_path = os.path.join(CACHE_DIR, "msvc145_runtime_x64.vsix")
    cache_path = download_verified(
        MSVC_REDIST_VSIX_URL,
        cache_path,
        MSVC_REDIST_VSIX_SHA256,
        f"{MSVC_REDIST_PACKAGE_ID} {MSVC_REDIST_PACKAGE_VERSION}",
    )

    print("[build] Extracting verified Microsoft Visual C++ x64 Runtime DLLs...")
    with zipfile.ZipFile(cache_path, "r") as zip_ref:
        safe_members = list(_safe_zip_members(zip_ref))
        name_set = {member.filename for member in safe_members if not member.is_dir()}

        validated_payloads = {}
        for filename, (member_name, expected_hash) in MSVC_RUNTIME_DLLS.items():
            if "debug_nonredist" in member_name.casefold():
                raise RuntimeError("debug_nonredist files cannot enter a Release")
            if member_name not in name_set:
                raise RuntimeError(
                    f"Microsoft VC Runtime VSIX is missing production member: {member_name}"
                )
            payload = zip_ref.read(member_name)
            actual_hash = hashlib.sha256(payload).hexdigest()
            if not hmac.compare_digest(actual_hash, expected_hash):
                raise RuntimeError(
                    f"Microsoft VC Runtime member SHA-256 mismatch: {member_name}"
                )
            if _pe_machine(payload, member_name) != 0x8664:
                raise RuntimeError(
                    f"Microsoft VC Runtime member is not x64: {member_name}"
                )
            validated_payloads[filename] = payload

    for filename, payload in validated_payloads.items():
        _atomic_write_bytes(Path(PYTHON_DIR, filename), payload)

    _atomic_write_text(
        Path(PYTHON_DIR, MSVC_RUNTIME_NOTICE_NAME),
        MSVC_RUNTIME_NOTICE,
    )
    print("[ok] Microsoft VC Runtime injected: " + ", ".join(validated_payloads))


def configure_python_path():
    print("[build] Configuring python310._pth...")
    pth_file = os.path.join(PYTHON_DIR, "python310._pth")
    if not os.path.isfile(pth_file):
        raise RuntimeError("embedded Python archive is missing python310._pth")
    with open(pth_file, "r", encoding="utf-8") as file_handle:
        lines = file_handle.read().splitlines()

    new_lines = []
    application_root_added = False
    site_packages_added = False
    for line in lines:
        if line.strip() == "#import site":
            new_lines.append("import site")
        else:
            new_lines.append(line)
        if line.strip() == ".":
            # Entries in python310._pth are relative to python/python.exe, not
            # to the launcher's working directory.  The application modules
            # (main.py, qsmith/, scripts/) live one directory above it.
            new_lines.append("..")
            application_root_added = True
            new_lines.append("site-packages")
            site_packages_added = True
    if not application_root_added or not site_packages_added:
        raise RuntimeError("embedded Python path file has no application path entry")
    with open(pth_file, "w", encoding="utf-8", newline="\n") as file_handle:
        file_handle.write("\n".join(new_lines) + "\n")


def download_and_extract_wheels():
    print("[build] Checking and downloading Windows wheels for requirements...")
    validate_target_requirements()
    requirements_file = os.path.join(BASE_DIR, "requirements-windows.txt")
    os.makedirs(CACHE_WHEELS_DIR, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--platform",
        "win_amd64",
        "--python-version",
        "3.10",
        "--implementation",
        "cp",
        "--abi",
        "cp310",
        "--dest",
        WHEELS_DIR,
        "--find-links",
        CACHE_WHEELS_DIR,
        "--requirement",
        requirements_file,
    ]
    print(f"Running command: {subprocess.list2cmdline(cmd)}")
    subprocess.check_call(cmd, cwd=BASE_DIR)

    print("[cache] Updating local wheels cache...")
    wheel_paths = sorted(Path(WHEELS_DIR).glob("*.whl"))
    if not wheel_paths:
        raise RuntimeError("pip did not resolve any Windows wheels")
    for wheel_path in wheel_paths:
        validate_zip(wheel_path, wheel_path.name)
        destination = Path(CACHE_WHEELS_DIR, wheel_path.name)
        if not destination.exists() or sha256_file(destination) != sha256_file(wheel_path):
            temporary = destination.with_name(f".{destination.name}.tmp")
            shutil.copy2(wheel_path, temporary)
            os.replace(temporary, destination)

    print("[build] Extracting wheels into site-packages...")
    for wheel_path in wheel_paths:
        with zipfile.ZipFile(wheel_path, "r") as zip_ref:
            zip_ref.extractall(SITE_PACKAGES, members=_safe_zip_members(zip_ref))
    _prune_dependency_test_artifacts(SITE_PACKAGES)


def _prune_dependency_test_artifacts(site_packages):
    """Remove reviewed, non-runtime test payloads shipped by pinned wheels."""

    root = Path(site_packages)
    for relative_path in DEPENDENCY_TEST_PATHS:
        shutil.rmtree(root / relative_path, ignore_errors=True)


def _is_internal_tool_release_path(relative_path):
    name = PurePosixPath(Path(relative_path).as_posix()).as_posix().casefold()
    return any(
        name == excluded or name.startswith(excluded + "/")
        for excluded in INTERNAL_TOOL_RELEASE_PATHS
    )


def _release_path_violation(relative_path):
    """Return why a package member crosses a reviewed release boundary."""

    try:
        path = release_policy.validate_relative_path(
            Path(relative_path).as_posix() if isinstance(relative_path, Path) else relative_path,
            label="release path",
        )
    except release_policy.ReleasePolicyError:
        return "unsafe path"
    name = path.as_posix()
    if _is_internal_tool_release_path(path):
        return "non-runtime source tooling"
    violation = release_policy.release_path_violation(name)
    if violation:
        return violation
    parts = path.parts
    if not parts:
        return None
    if len(parts) == 1:
        if name in _RELEASE_ROOT_FILE_ALLOWLIST:
            return None
        return "unreviewed release root file"
    if parts[0].casefold() == "scripts":
        if (
            parts[0] != "scripts"
            or len(parts) != 2
            or parts[1] not in SCRIPTS_RELEASE_ALLOWLIST
        ):
            return "non-runtime script"
    elif parts[0] == "qsmith":
        suffix = path.suffix.casefold()
        reviewed_resource = (
            len(parts) >= 2
            and parts[1] == "resources"
            and suffix in QSMITH_RESOURCE_ALLOWED_SUFFIXES
        )
        if suffix != ".py" and not reviewed_resource:
            return "unreviewed qsmith release file"
    elif parts[0] == "templates":
        if path.suffix.casefold() not in TEMPLATES_ALLOWED_SUFFIXES:
            return "unreviewed template asset type"
    elif parts[0] == "static":
        if name == release_policy.ALLOWED_UPLOAD_KEEP:
            return None
        reviewed_directory = len(parts) >= 2 and parts[1] in {"css", "js", "lib"}
        reviewed_root_file = len(parts) == 2 and parts[1] in STATIC_ALLOWLIST
        if not (reviewed_directory or reviewed_root_file):
            return "static file outside the reviewed directories"
        if path.suffix.casefold() not in STATIC_ALLOWED_SUFFIXES:
            return "unreviewed static asset type"
    elif parts[0] == WINDOWS_DESKTOP_RUNTIME_DIR:
        if (
            len(parts) != 2
            or parts[1] not in WINDOWS_DESKTOP_RUNTIME_FILES
        ):
            return "unreviewed Windows desktop runtime file"
    return None


_RELEASE_ROOT_FILE_ALLOWLIST = frozenset(
    {
        *ROOT_FILE_ALLOWLIST,
        WINDOWS_LAUNCHER_NAME,
        "启动QSmith Studio.command",
        "RELEASE-MANIFEST.json",
        WINDOWS_DESKTOP_EXECUTABLE,
    }
)
_RELEASE_ROOT_DIRECTORIES = frozenset(
    {
        "qsmith",
        "scripts",
        "static",
        "templates",
        "python",
        WINDOWS_DESKTOP_RUNTIME_DIR,
    }
)
_STATIC_REVIEWED_DIRECTORIES = frozenset({"css", "js", "lib"})


def _release_directory_violation(relative_path):
    path = release_policy.validate_relative_path(
        relative_path, label="release directory"
    )
    if _is_internal_tool_release_path(path):
        return "non-runtime source tooling"
    if path.as_posix() == "static/uploads":
        return None
    violation = release_policy.release_path_violation(path.as_posix())
    if violation:
        return violation
    parts = path.parts
    if not parts:
        return "unreviewed release directory"
    if parts[0].casefold() == "scripts":
        if parts[0] != "scripts" or len(parts) != 1:
            return "non-runtime script directory"
    elif parts[0] not in _RELEASE_ROOT_DIRECTORIES:
        return "unreviewed release directory"
    elif parts[0] == "static" and len(parts) >= 2:
        if parts[1] not in _STATIC_REVIEWED_DIRECTORIES:
            return "static directory outside the reviewed directories"
    elif (
        parts[0] == WINDOWS_DESKTOP_RUNTIME_DIR and len(parts) != 1
    ):
        return "unreviewed Windows desktop runtime directory"
    return None


def _validate_desktop_relative_path(relative_path):
    path = release_policy.validate_relative_path(
        relative_path, label="desktop host path"
    )
    if path.as_posix() == WINDOWS_DESKTOP_EXECUTABLE:
        return path
    parts = path.parts
    if (
        len(parts) == 2
        and parts[0] == WINDOWS_DESKTOP_RUNTIME_DIR
        and parts[1] in WINDOWS_DESKTOP_RUNTIME_FILES
    ):
        return path
    raise RuntimeError(
        f"unreviewed Windows desktop host file: {path.as_posix()}"
    )


def _overlay_managed_roots(platform_name):
    roots = [
        root
        for root in OVERLAY_MANAGED_ROOTS
        if root not in WINDOWS_DESKTOP_MANAGED_ROOTS
    ]
    if platform_name == "windows-x64":
        roots.extend(
            (
                "启动QSmith Studio.bat",
                "python",
                *WINDOWS_DESKTOP_MANAGED_ROOTS,
            )
        )
    elif platform_name == "macos":
        roots.append("启动QSmith Studio.command")
    else:
        raise RuntimeError(f"unknown release platform: {platform_name}")
    return roots


def _source_metadata(path, label):
    try:
        metadata = os.lstat(path)
    except FileNotFoundError as exc:
        raise RuntimeError(f"required release source is missing: {label}") from exc
    except OSError as exc:
        raise RuntimeError(f"cannot inspect release source: {label}") from exc
    if release_policy.metadata_is_link_or_junction(metadata):
        raise RuntimeError(
            "release source contains a symbolic link, junction, or reparse "
            f"point: {label}"
        )
    return metadata


def _record_staged_path(seen, relative_path, label="staged release"):
    relative = release_policy.validate_relative_path(relative_path, label=label)
    key = relative.as_posix().casefold()
    if key in seen:
        raise RuntimeError(
            f"{label} contains a duplicate or case-colliding path: "
            f"{relative.as_posix()}"
        )
    for existing_key, existing_path in seen.items():
        if existing_key.startswith(key + "/") or key.startswith(
            existing_key + "/"
        ):
            raise RuntimeError(
                f"{label} contains a file/directory path conflict: "
                f"{existing_path} and {relative.as_posix()}"
            )
    seen[key] = relative.as_posix()
    return relative


def _copy_regular_file(source, destination_root, relative_path, seen):
    relative = release_policy.validate_relative_path(
        relative_path, label="release path"
    )
    violation = _release_path_violation(relative)
    if violation:
        raise RuntimeError(
            f"release source path is forbidden: {relative.as_posix()} "
            f"({violation})"
        )
    _record_staged_path(seen, relative)
    source_path = Path(source)
    destination_root = Path(destination_root)
    release_policy.assert_within_root(
        Path(BASE_DIR),
        source_path,
        label=f"release source {relative.as_posix()}",
    )
    metadata = _source_metadata(source_path, relative.as_posix())
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError(
            f"release source is not a regular file: {relative.as_posix()}"
        )
    target = destination_root.joinpath(*relative.parts)
    release_policy.assert_within_root(
        destination_root,
        target,
        label=f"release destination {relative.as_posix()}",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    release_policy.assert_within_root(
        destination_root,
        target,
        label=f"release destination {relative.as_posix()}",
    )
    shutil.copy2(source_path, target)


def _copy_qsmith_tree(destination, seen):
    qsmith_root = Path(BASE_DIR, "qsmith")
    metadata = _source_metadata(qsmith_root, "qsmith")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeError("release source qsmith is not a directory")
    for relative, source in release_policy.walk_tree_files(
        qsmith_root, label="qsmith release source"
    ):
        if "__pycache__" in relative.parts or relative.suffix.casefold() in {
            ".pyc",
            ".pyo",
        }:
            continue
        full_relative = PurePosixPath("qsmith", *relative.parts)
        if _is_internal_tool_release_path(full_relative):
            continue
        suffix = relative.suffix.casefold()
        if suffix == ".py":
            pass
        elif relative.parts and relative.parts[0] == "resources":
            if suffix in QSMITH_RESOURCE_ALLOWED_SUFFIXES:
                pass
            elif relative.name in QSMITH_DOCUMENT_NAMES and suffix == ".md":
                continue
            else:
                raise RuntimeError(
                    f"unreviewed qsmith resource type: {full_relative.as_posix()}"
                )
        elif relative.name in QSMITH_DOCUMENT_NAMES and suffix == ".md":
            continue
        else:
            raise RuntimeError(
                f"unreviewed qsmith release file: {full_relative.as_posix()}"
            )
        _copy_regular_file(source, destination, full_relative, seen)


def _copy_scripts_tree(destination, seen):
    scripts_root = Path(BASE_DIR, "scripts")
    metadata = _source_metadata(scripts_root, "scripts")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeError("release source scripts is not a directory")
    missing = [
        f"scripts/{script_name}"
        for script_name in SCRIPTS_RELEASE_ALLOWLIST
        if not os.path.lexists(scripts_root / script_name)
    ]
    if missing:
        raise RuntimeError(
            "release source is missing allowlisted runtime scripts: "
            + ", ".join(missing)
        )
    for script_name in SCRIPTS_RELEASE_ALLOWLIST:
        source = scripts_root / script_name
        _copy_regular_file(
            source, destination, f"scripts/{script_name}", seen
        )


def _copy_static_tree(destination, seen):
    static_destination = Path(destination, "static")
    static_destination.mkdir(parents=True, exist_ok=True)
    for relative_name in STATIC_ALLOWLIST:
        source = Path(BASE_DIR, "static", relative_name)
        relative_label = f"static/{relative_name}"
        metadata = _source_metadata(source, relative_label)
        if stat.S_ISDIR(metadata.st_mode):
            for relative, path in release_policy.walk_tree_files(
                source, label=f"{relative_label} release source"
            ):
                full_relative = PurePosixPath(
                    "static", relative_name, *relative.parts
                )
                if relative.suffix.casefold() not in STATIC_ALLOWED_SUFFIXES:
                    raise RuntimeError(
                        "unreviewed static asset type: "
                        f"{full_relative.as_posix()}"
                    )
                _copy_regular_file(path, destination, full_relative, seen)
        elif stat.S_ISREG(metadata.st_mode):
            if PurePosixPath(relative_name).suffix.casefold() not in STATIC_ALLOWED_SUFFIXES:
                raise RuntimeError(f"unreviewed static asset type: {relative_label}")
            _copy_regular_file(
                source, destination, f"static/{relative_name}", seen
            )
        else:
            raise RuntimeError(
                f"release source static entry is not a regular file or directory: "
                f"{relative_label}"
            )
    uploads_directory = static_destination / "uploads"
    release_policy.assert_within_root(
        Path(destination), uploads_directory, label="static uploads directory"
    )
    uploads_directory.mkdir(parents=True, exist_ok=True)
    uploads_keep = uploads_directory / ".gitkeep"
    _record_staged_path(seen, release_policy.ALLOWED_UPLOAD_KEEP)
    release_policy.assert_within_root(
        Path(destination), uploads_keep, label="static uploads placeholder"
    )
    uploads_keep.write_bytes(b"")


def _copy_templates_tree(destination, seen):
    templates_root = Path(BASE_DIR, "templates")
    if not os.path.lexists(templates_root):
        return
    metadata = _source_metadata(templates_root, "templates")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeError("release source templates is not a directory")
    for relative, path in release_policy.walk_tree_files(
        templates_root, label="templates release source"
    ):
        full_relative = PurePosixPath("templates", *relative.parts)
        if relative.suffix.casefold() not in TEMPLATES_ALLOWED_SUFFIXES:
            raise RuntimeError(
                f"unreviewed template asset type: {full_relative.as_posix()}"
            )
        _copy_regular_file(path, destination, full_relative, seen)


def _desktop_host_member_paths(root):
    root = Path(root)
    paths = []
    executable = root / WINDOWS_DESKTOP_EXECUTABLE
    runtime_directory = root / WINDOWS_DESKTOP_RUNTIME_DIR
    if os.path.lexists(executable):
        paths.append(WINDOWS_DESKTOP_EXECUTABLE)
    if os.path.lexists(runtime_directory):
        for relative, _ in release_policy.walk_tree_files(
            runtime_directory, label="Windows desktop runtime"
        ):
            paths.append(f"{WINDOWS_DESKTOP_RUNTIME_DIR}/{relative.as_posix()}")
    return sorted(paths)


def _validate_desktop_release_tree(
    root, platform_name, *, require_present=False
):
    root = Path(root)
    executable = root / WINDOWS_DESKTOP_EXECUTABLE
    runtime_directory = root / WINDOWS_DESKTOP_RUNTIME_DIR
    present = os.path.lexists(executable) or os.path.lexists(runtime_directory)
    if not present:
        if require_present:
            raise RuntimeError(
                "Windows release is missing desktop host: "
                f"{WINDOWS_DESKTOP_EXECUTABLE} and "
                f"{WINDOWS_DESKTOP_RUNTIME_DIR}/"
            )
        return False
    if platform_name != "windows-x64":
        raise RuntimeError(
            "release staging tree contains Windows desktop host artifacts on "
            f"{platform_name}"
        )
    if not os.path.lexists(executable):
        raise RuntimeError(
            f"Windows desktop host is missing root {WINDOWS_DESKTOP_EXECUTABLE}"
        )
    metadata = _source_metadata(executable, WINDOWS_DESKTOP_EXECUTABLE)
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError(
            f"Windows desktop host {WINDOWS_DESKTOP_EXECUTABLE} is not a regular file"
        )
    if not os.path.lexists(runtime_directory):
        raise RuntimeError(
            f"Windows desktop host is missing {WINDOWS_DESKTOP_RUNTIME_DIR}/"
        )
    runtime_metadata = _source_metadata(
        runtime_directory, WINDOWS_DESKTOP_RUNTIME_DIR
    )
    if not stat.S_ISDIR(runtime_metadata.st_mode):
        raise RuntimeError(
            f"{WINDOWS_DESKTOP_RUNTIME_DIR} is not a directory"
        )
    for relative, _ in release_policy.walk_tree_directories(
        runtime_directory, label="Windows desktop runtime"
    ):
        raise RuntimeError(
            "Windows desktop runtime contains an unreviewed directory: "
            f"{relative.as_posix()}"
        )
    files = release_policy.walk_tree_files(
        runtime_directory, label="Windows desktop runtime"
    )
    present_names = set()
    for relative, path in files:
        file_metadata = _source_metadata(
            path, f"{WINDOWS_DESKTOP_RUNTIME_DIR}/{relative.as_posix()}"
        )
        if not stat.S_ISREG(file_metadata.st_mode):
            raise RuntimeError(
                "Windows desktop runtime contains a non-regular file: "
                f"{relative.as_posix()}"
            )
        if (
            len(relative.parts) != 1
            or relative.parts[0] not in WINDOWS_DESKTOP_RUNTIME_FILES
        ):
            raise RuntimeError(
                "Windows desktop runtime contains an unreviewed file: "
                f"{relative.as_posix()}"
            )
        present_names.add(relative.parts[0])
    missing = sorted(
        WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES - present_names
    )
    if missing:
        raise RuntimeError(
            "Windows desktop runtime is missing required files: "
            + ", ".join(missing)
        )
    return True


def ensure_desktop_host_for_release(destination, force=False):
    """Build or reuse the Windows desktop host directly in *destination*.

    The builder module is imported lazily so non-Windows/plain copy workflows
    and tests never require a C# toolchain.  A missing builder module raises a
    clear error instead of silently producing a desktop-less Windows package.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        builder = importlib.import_module(DESKTOP_HOST_BUILDER_MODULE)
    except Exception as exc:
        raise RuntimeError(
            "Windows desktop release requires scripts/build_desktop_host.py "
            "with ensure_host_for_release(); the desktop host builder module "
            f"could not be imported: {exc}"
        ) from exc
    ensure = getattr(builder, "ensure_host_for_release", None)
    if not callable(ensure):
        raise RuntimeError(
            "scripts.build_desktop_host must expose "
            "ensure_host_for_release(staging_root, *, force=False)"
        )
    parameters = inspect.signature(ensure).parameters
    kwargs = {}
    if "force" in parameters or any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        kwargs["force"] = bool(force)
    if "root" in parameters:
        kwargs["root"] = Path(BASE_DIR)
    result = ensure(destination, **kwargs)
    if isinstance(result, dict):
        staging_root = result.get("staging_root")
    elif isinstance(result, (str, os.PathLike)):
        staging_root = result
    else:
        staging_root = None
    if staging_root is not None:
        staging_root = Path(staging_root)
        if staging_root.is_file():
            staging_root = staging_root.parent
        if staging_root.resolve() != destination.resolve():
            source_root = staging_root
            seen = {}
            for relative_path in _desktop_host_member_paths(source_root):
                _validate_desktop_relative_path(relative_path)
                _copy_regular_file(
                    source_root / relative_path,
                    destination,
                    relative_path,
                    seen,
                )
    return result


def _copy_desktop_host_from_source_root(source_root, destination, seen):
    source_root = Path(source_root)
    for relative_path in _desktop_host_member_paths(source_root):
        _validate_desktop_relative_path(relative_path)
        _copy_regular_file(
            source_root / relative_path,
            destination,
            relative_path,
            seen,
        )


def copy_app_files(destination, launcher_name, include_desktop_host=False):
    """Copy only approved application assets into a release staging tree."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    release_policy.assert_not_link_or_junction(
        destination, "release staging root"
    )
    print(f"[build] Copying allowlisted application files to {destination}...")
    seen = {}

    for relative_name in ROOT_FILE_ALLOWLIST:
        source = Path(BASE_DIR, relative_name)
        metadata = _source_metadata(source, relative_name)
        if not stat.S_ISREG(metadata.st_mode):
            raise RuntimeError(f"required release source is not a file: {relative_name}")
        _copy_regular_file(source, destination, relative_name, seen)
    launcher_source = Path(BASE_DIR, launcher_name)
    launcher_metadata = _source_metadata(launcher_source, launcher_name)
    if not stat.S_ISREG(launcher_metadata.st_mode):
        raise RuntimeError(f"required release launcher is not a file: {launcher_name}")
    _copy_regular_file(launcher_source, destination, launcher_name, seen)
    _copy_qsmith_tree(destination, seen)
    _copy_scripts_tree(destination, seen)
    _copy_static_tree(destination, seen)
    _copy_templates_tree(destination, seen)

    if launcher_name == WINDOWS_LAUNCHER_NAME:
        if include_desktop_host:
            ensure_desktop_host_for_release(destination)
        else:
            _copy_desktop_host_from_source_root(BASE_DIR, destination, seen)
        desktop_present = _validate_desktop_release_tree(
            destination, "windows-x64"
        )
        if include_desktop_host and not desktop_present:
            raise RuntimeError(
                "Windows desktop host builder did not produce "
                f"{WINDOWS_DESKTOP_EXECUTABLE} and "
                f"{WINDOWS_DESKTOP_RUNTIME_DIR}/"
            )
        for relative_path in _desktop_host_member_paths(destination):
            _validate_desktop_relative_path(relative_path)
            if relative_path.casefold() not in seen:
                _record_staged_path(seen, relative_path)


def create_launcher():
    """Write the reviewed Windows launcher with cmd.exe-safe CRLF endings."""
    launcher_source = Path(BASE_DIR, WINDOWS_LAUNCHER_NAME)
    launcher_destination = Path(BUILD_DIR, launcher_source.name)
    if not launcher_source.is_file():
        raise RuntimeError(f"missing Windows launcher: {launcher_source}")
    launcher_payload = launcher_source.read_bytes()
    if launcher_payload.startswith(b"\xef\xbb\xbf"):
        raise RuntimeError("Windows launcher must not contain a UTF-8 BOM")
    try:
        launcher_text = launcher_payload.decode("ascii")
    except UnicodeDecodeError as exc:
        raise RuntimeError("Windows launcher must contain ASCII bytes only") from exc
    launcher_destination.parent.mkdir(parents=True, exist_ok=True)
    normalized_text = launcher_text.replace("\r\n", "\n").replace("\r", "\n")
    launcher_destination.write_bytes(
        normalized_text.replace("\n", "\r\n").encode("utf-8")
    )
    validate_windows_launcher(launcher_destination)


def _validate_windows_launcher_bytes(payload, label):
    """Reject batch launchers that cmd.exe cannot parse consistently."""
    if not payload:
        raise RuntimeError(f"{label} is empty")
    if payload.startswith(b"\xef\xbb\xbf"):
        raise RuntimeError(f"{label} must not contain a UTF-8 BOM")
    if not payload.isascii():
        raise RuntimeError(f"{label} must contain ASCII bytes only")
    remaining = payload.replace(b"\r\n", b"")
    if b"\r" in remaining or b"\n" in remaining or not payload.endswith(b"\r\n"):
        raise RuntimeError(f"{label} must use CRLF line endings only")


def validate_windows_launcher(path):
    """Validate the raw bytes of a staged Windows batch launcher."""
    launcher_path = Path(path)
    if not launcher_path.is_file():
        raise RuntimeError(f"Windows launcher is missing: {launcher_path}")
    _validate_windows_launcher_bytes(
        launcher_path.read_bytes(), f"Windows launcher {launcher_path.name}"
    )


def _release_files(root):
    return [
        path
        for _, path in release_policy.walk_tree_files(
            Path(root), label="release tree"
        )
    ]


def _read_desktop_build_config():
    config_path = Path(BASE_DIR, DESKTOP_BUILD_CONFIG_RELATIVE_PATH)
    if not os.path.lexists(config_path):
        return None, None, None
    release_policy.assert_not_link_or_junction(
        config_path, "desktop build configuration"
    )
    if not config_path.is_file():
        raise RuntimeError(
            f"desktop build configuration is not a file: "
            f"{DESKTOP_BUILD_CONFIG_RELATIVE_PATH}"
        )
    payload = config_path.read_bytes()
    try:
        config = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "desktop build configuration is not valid UTF-8 JSON"
        ) from exc
    if not isinstance(config, dict):
        raise RuntimeError("desktop build configuration must be a JSON object")
    host_version = config.get("host_version", config.get("hostVersion"))
    if isinstance(host_version, str):
        host_version = host_version.strip()
    if not isinstance(host_version, str) or not host_version:
        raise RuntimeError(
            "desktop build configuration must define host_version"
        )
    ipc_protocol_version = config.get(
        "ipc_protocol_version", config.get("ipcProtocolVersion")
    )
    if isinstance(ipc_protocol_version, bool) or not isinstance(
        ipc_protocol_version, (str, int)
    ):
        raise RuntimeError(
            "desktop build configuration must define ipc_protocol_version"
        )
    if isinstance(ipc_protocol_version, str):
        ipc_protocol_version = ipc_protocol_version.strip()
        if not ipc_protocol_version:
            raise RuntimeError(
                "desktop build configuration must define ipc_protocol_version"
            )
    return host_version, ipc_protocol_version, hashlib.sha256(payload).hexdigest()


def _desktop_manifest_metadata(root, platform_name):
    if platform_name != "windows-x64":
        return {
            "build_config_sha256": None,
            "host_files": {},
            "host_version": None,
            "ipc_protocol_version": None,
        }
    host_version, ipc_protocol_version, config_sha256 = (
        _read_desktop_build_config()
    )
    root = Path(root)
    host_files = {
        relative_path: sha256_file(
            root.joinpath(*PurePosixPath(relative_path).parts)
        )
        for relative_path in _desktop_host_member_paths(root)
    }
    return {
        "build_config_sha256": config_sha256,
        "host_files": host_files,
        "host_version": host_version,
        "ipc_protocol_version": ipc_protocol_version,
    }


def _validate_release_tree(root, platform_name, *, require_complete):
    root = Path(root)
    if platform_name not in REQUIRED_FILES:
        raise RuntimeError(f"unknown release platform: {platform_name}")
    required = set(REQUIRED_FILES[platform_name])
    required.update(COURSE_RUNTIME_FILES)
    files = release_policy.walk_tree_files(
        root, label="release staging tree"
    )
    directories = release_policy.walk_tree_directories(
        root, label="release staging tree"
    )
    relative_files = {relative.as_posix() for relative, _ in files}
    release_policy.assert_unique_paths(
        sorted(relative_files), label="release staging tree"
    )
    folded_tree_paths = {}
    for relative in [
        relative for relative, _ in directories
    ] + [relative for relative, _ in files]:
        text = relative.as_posix()
        key = text.casefold()
        previous = folded_tree_paths.get(key)
        if previous is not None and previous != text:
            raise RuntimeError(
                "release staging tree contains a case-insensitive path "
                f"collision: {previous} and {text}"
            )
        folded_tree_paths[key] = text
    if require_complete:
        missing = sorted(required - relative_files)
        if missing:
            raise RuntimeError(
                f"release staging tree is missing required files: {missing}"
            )

    violations = []
    for relative, _ in directories:
        try:
            violation = _release_directory_violation(relative)
        except release_policy.ReleasePolicyError:
            violation = "unsafe path"
        if violation:
            violations.append(
                f"{relative.as_posix()} ({violation})"
            )
    for relative, _ in files:
        violation = _release_path_violation(relative)
        if violation:
            violations.append(f"{relative.as_posix()} ({violation})")
    desktop_present = os.path.lexists(
        root / WINDOWS_DESKTOP_EXECUTABLE
    ) or os.path.lexists(root / WINDOWS_DESKTOP_RUNTIME_DIR)
    if desktop_present and platform_name != "windows-x64":
        for relative_path in _desktop_host_member_paths(root):
            violations.append(
                f"{relative_path} (Windows desktop host is windows-only)"
            )
    if violations:
        raise RuntimeError(
            "release staging tree contains forbidden artifacts: "
            + ", ".join(sorted(set(violations))[:20])
        )
    if platform_name == "windows-x64":
        _validate_desktop_release_tree(
            root, platform_name, require_present=require_complete
        )


def assert_release_tree_clean(root, platform_name):
    """Enforce release allowlist invariants before an archive can be created."""
    _validate_release_tree(root, platform_name, require_complete=True)


def write_release_manifest(root, platform_name):
    """Write a deterministic per-file SHA-256 manifest inside the release."""
    root = Path(root)
    # A standalone manifest may describe an older installed tree (for example
    # during an upgrade test), so enforce path/link/artifact safety here but
    # leave required-file completeness to the final archive preflight.
    _validate_release_tree(root, platform_name, require_complete=False)
    manifest_path = root / "RELEASE-MANIFEST.json"
    entries = []
    for file_path in _release_files(root):
        if file_path == manifest_path:
            continue
        entries.append(
            {
                "path": file_path.relative_to(root).as_posix(),
                "sha256": sha256_file(file_path),
                "size": file_path.stat().st_size,
            }
        )
    manifest = {
        "app_version": __version__,
        "desktop": _desktop_manifest_metadata(root, platform_name),
        "files": entries,
        "overlay": {
            "managed_roots": _overlay_managed_roots(platform_name),
            "protected_paths": list(OVERLAY_PROTECTED_PATHS),
            "schema_version": 1,
        },
        "platform": platform_name,
        "schema_version": 1,
    }
    _atomic_write_text(
        manifest_path,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return manifest_path


def _atomic_write_text(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def validate_staged_python_sources(root):
    """Compile staged Python sources without importing data-bearing modules."""
    smoke_code = (
        "from pathlib import Path; "
        "files=list(Path('.').joinpath('qsmith').rglob('*.py'))"
        "+list(Path('.').joinpath('scripts').rglob('*.py'))+[Path('main.py')]; "
        "[compile(p.read_bytes(), str(p), 'exec') for p in files]"
    )
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    subprocess.check_call(
        [sys.executable, "-c", smoke_code], cwd=root, env=environment
    )


def validate_windows_runtime(root):
    """Run the embedded runtime on Windows, otherwise verify its critical layout."""
    root = Path(root)
    python_executable = root / "python" / "python.exe"
    required = (
        python_executable,
        root / "python" / "python310._pth",
        root / "python" / "python310.zip",
        root / "python" / "_sqlite3.pyd",
        root / "python" / "sqlite3.dll",
        root / "python" / "site-packages" / "fastapi",
        root / "python" / "site-packages" / "uvicorn",
        root / "python" / "site-packages" / "sqlalchemy",
        root / "python" / "site-packages" / "greenlet",
        root / "python" / "site-packages" / "colorama",
        root / "python" / "site-packages" / "pymupdf",
        root / "python" / "site-packages" / "pdf_inspector",
        root / "python" / MSVC_RUNTIME_NOTICE_NAME,
        *(root / "python" / name for name in MSVC_RUNTIME_DLLS),
    )
    missing = [str(path.relative_to(root)) for path in required if not path.exists()]
    if missing:
        raise RuntimeError(f"Windows runtime smoke check is missing: {missing}")
    path_lines = {
        line.strip()
        for line in (root / "python" / "python310._pth").read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    required_path_lines = {".", "..", "site-packages", "import site"}
    missing_path_lines = sorted(required_path_lines - path_lines)
    if missing_path_lines:
        raise RuntimeError(
            "Windows embedded runtime cannot import the application root; "
            f"python310._pth is missing: {missing_path_lines}"
        )
    if os.name == "nt":
        smoke_code = (
            "import ctypes, pathlib, sys; "
            "runtime=pathlib.Path(sys.executable).with_name('msvcp140.dll').resolve(); "
            "ctypes.WinDLL(str(runtime)); "
            "import sqlite3, fastapi, uvicorn, sqlalchemy, greenlet, colorama; "
            "import pymupdf, pdf_inspector, qsmith.ai.ai_json, scripts"
        )
        subprocess.check_call(
            [
                str(python_executable),
                "-B",  # Smoke imports must not dirty the release staging tree.
                "-c",
                smoke_code,
            ],
            cwd=root,
        )


def verify_zip_archive(zip_path, required_members):
    """Verify a finished archive against its embedded per-file manifest."""
    release_policy.validate_zip_file(
        zip_path,
        label=Path(zip_path).name,
        verify_crc=True,
        reject_sensitive=False,
    )
    with zipfile.ZipFile(zip_path, "r") as zip_ref:
        file_infos = {}
        member_names = set()
        violations = []
        for info in zip_ref.infolist():
            try:
                name, is_directory = release_policy.validate_zip_member_name(
                    info.filename, label="finished release archive member"
                )
            except release_policy.ReleasePolicyError as exc:
                raise RuntimeError(
                    "finished release archive contains an unsafe path: "
                    f"{info.filename}"
                ) from exc
            member_names.add(name)
            if is_directory:
                directory_violation = _release_directory_violation(name)
                if directory_violation:
                    violations.append(
                        f"{name} ({directory_violation})"
                    )
                continue
            file_infos[name] = info

        names = set(file_infos)
        missing = sorted(set(required_members) - names)
        if missing:
            raise RuntimeError(f"finished release archive is missing: {missing}")

        for name in names:
            path_violation = _release_path_violation(name)
            if path_violation:
                violations.append(f"{name} ({path_violation})")
        if violations:
            raise RuntimeError(
                "finished release archive contains forbidden artifacts: "
                + ", ".join(sorted(set(violations))[:20])
            )

        manifest_info = file_infos.get("RELEASE-MANIFEST.json")
        if manifest_info is None:
            raise RuntimeError("finished release archive has no RELEASE-MANIFEST.json")
        if manifest_info.file_size > 8 * 1024 * 1024:
            raise RuntimeError("finished release manifest is unexpectedly large")
        try:
            with zip_ref.open(manifest_info, "r") as manifest_stream:
                manifest_bytes = manifest_stream.read(8 * 1024 * 1024 + 1)
            if len(manifest_bytes) > 8 * 1024 * 1024:
                raise RuntimeError("finished release manifest is unexpectedly large")
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("finished release manifest is invalid JSON") from exc
        if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
            raise RuntimeError("finished release manifest schema is unsupported")
        if manifest.get("app_version") != __version__:
            raise RuntimeError("finished release manifest version does not match the app")
        if manifest.get("platform") not in {"macos", "windows-x64"}:
            raise RuntimeError("finished release manifest platform is invalid")
        platform_name = manifest.get("platform")
        overlay = manifest.get("overlay")
        expected_managed_roots = _overlay_managed_roots(platform_name)
        if overlay != {
            "managed_roots": expected_managed_roots,
            "protected_paths": list(OVERLAY_PROTECTED_PATHS),
            "schema_version": 1,
        }:
            raise RuntimeError("finished release overlay contract is invalid")
        runtime_required = (
            set(REQUIRED_FILES[platform_name])
            | set(COURSE_RUNTIME_FILES)
            | set(RUNTIME_POLICY_FILES)
        )
        missing_runtime_required = sorted(runtime_required - names)
        if missing_runtime_required:
            raise RuntimeError(
                "finished release archive is missing runtime required files: "
                + ", ".join(missing_runtime_required)
            )
        desktop = manifest.get("desktop")
        if not isinstance(desktop, dict):
            raise RuntimeError("finished release manifest has no desktop metadata")
        host_files = desktop.get("host_files")
        host_version = desktop.get("host_version")
        ipc_protocol_version = desktop.get("ipc_protocol_version")
        config_sha256 = desktop.get("build_config_sha256")
        if not isinstance(host_files, dict):
            raise RuntimeError("finished release desktop host file map is invalid")
        if host_version is not None and (
            not isinstance(host_version, str) or not host_version.strip()
        ):
            raise RuntimeError("finished release desktop host version is invalid")
        if ipc_protocol_version is not None and (
            isinstance(ipc_protocol_version, bool)
            or not isinstance(ipc_protocol_version, (str, int))
            or (
                isinstance(ipc_protocol_version, str)
                and not ipc_protocol_version.strip()
            )
        ):
            raise RuntimeError(
                "finished release desktop IPC protocol version is invalid"
            )
        if config_sha256 is not None and (
            not isinstance(config_sha256, str)
            or not SHA256_PATTERN.fullmatch(config_sha256)
        ):
            raise RuntimeError(
                "finished release desktop build configuration hash is invalid"
            )
        validated_host_files = {}
        for relative_path, expected_hash in host_files.items():
            try:
                _validate_desktop_relative_path(relative_path)
            except RuntimeError as exc:
                raise RuntimeError(
                    "finished release desktop host file map contains an "
                    f"unreviewed path: {relative_path}"
                ) from exc
            if not isinstance(expected_hash, str) or not SHA256_PATTERN.fullmatch(
                expected_hash
            ):
                raise RuntimeError(
                    "finished release desktop host file map contains an "
                    f"invalid SHA-256: {relative_path}"
                )
            validated_host_files[relative_path] = expected_hash
        actual_desktop_files = {
            name
            for name in names
            if name == WINDOWS_DESKTOP_EXECUTABLE
            or name.startswith(WINDOWS_DESKTOP_RUNTIME_DIR + "/")
        }
        if platform_name == "macos":
            desktop_presence = [
                name
                for name in member_names
                if name == WINDOWS_DESKTOP_EXECUTABLE
                or name == WINDOWS_DESKTOP_RUNTIME_DIR
                or name.startswith(WINDOWS_DESKTOP_RUNTIME_DIR + "/")
            ]
            if desktop_presence or validated_host_files or host_version is not None \
                    or ipc_protocol_version is not None or config_sha256 is not None:
                raise RuntimeError(
                    "finished release archive contains forbidden artifacts: "
                    "Windows desktop host data on macOS"
                )
        else:
            required_desktop_files = {
                WINDOWS_DESKTOP_EXECUTABLE,
                *(
                    f"{WINDOWS_DESKTOP_RUNTIME_DIR}/{name}"
                    for name in WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES
                ),
            }
            missing_desktop_files = sorted(
                required_desktop_files - names
            )
            if missing_desktop_files:
                raise RuntimeError(
                    "finished Windows release is missing desktop host files: "
                    + ", ".join(missing_desktop_files)
                )
            if set(validated_host_files) != actual_desktop_files:
                raise RuntimeError(
                    "finished release archive desktop host files do not match "
                    "its manifest"
                )

        if platform_name == "macos":
            launcher_info = file_infos.get("启动QSmith Studio.command")
            if launcher_info is None:
                raise RuntimeError("finished macOS release has no launcher")
            unix_mode = launcher_info.external_attr >> 16
            if launcher_info.create_system == 3 and not unix_mode & 0o111:
                raise RuntimeError("finished macOS launcher is not executable")
        else:
            if WINDOWS_LAUNCHER_HELPER not in names:
                raise RuntimeError(
                    "finished Windows release has no launcher helper: "
                    + WINDOWS_LAUNCHER_HELPER
                )
            runtime_members = {
                *(f"python/{name}" for name in MSVC_RUNTIME_DLLS),
                f"python/{MSVC_RUNTIME_NOTICE_NAME}",
            }
            missing_runtime = sorted(runtime_members - names)
            if missing_runtime:
                raise RuntimeError(
                    "finished Windows release is missing app-local VC Runtime: "
                    + ", ".join(missing_runtime)
                )
            launcher_info = file_infos.get(WINDOWS_LAUNCHER_NAME)
            if launcher_info is None:
                raise RuntimeError("finished Windows release has no launcher")
            if launcher_info.file_size > 1024 * 1024:
                raise RuntimeError("finished Windows launcher is unexpectedly large")
            with zip_ref.open(launcher_info, "r") as launcher_stream:
                launcher_payload = launcher_stream.read(1024 * 1024 + 1)
            if len(launcher_payload) > 1024 * 1024:
                raise RuntimeError("finished Windows launcher is unexpectedly large")
            _validate_windows_launcher_bytes(
                launcher_payload, "finished Windows launcher"
            )

        entries = manifest.get("files")
        if not isinstance(entries, list) or len(entries) > 100_000:
            raise RuntimeError("finished release manifest file list is invalid")
        expected_files = {}
        expected_collision_keys = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise RuntimeError("finished release manifest contains an invalid entry")
            name = entry.get("path")
            expected_size = entry.get("size")
            expected_hash = entry.get("sha256")
            if not isinstance(name, str) or name == "RELEASE-MANIFEST.json":
                raise RuntimeError("finished release manifest contains an invalid path")
            try:
                release_policy.validate_relative_path(
                    name, label="finished release manifest path"
                )
            except release_policy.ReleasePolicyError as exc:
                raise RuntimeError(
                    f"finished release manifest contains a duplicate or unsafe path: {name}"
                ) from exc
            if name.casefold() in expected_collision_keys:
                raise RuntimeError(
                    f"finished release manifest contains a duplicate or unsafe path: {name}"
                )
            if type(expected_size) is not int or expected_size < 0:
                raise RuntimeError(
                    f"finished release manifest has an invalid size for: {name}"
                )
            if not isinstance(expected_hash, str) or not SHA256_PATTERN.fullmatch(
                expected_hash
            ):
                raise RuntimeError(
                    f"finished release manifest has an invalid SHA-256 for: {name}"
                )
            expected_files[name] = (expected_size, expected_hash)
            expected_collision_keys.add(name.casefold())

        for relative_path, expected_hash in validated_host_files.items():
            manifest_entry = expected_files.get(relative_path)
            if manifest_entry is None or manifest_entry[1] != expected_hash:
                raise RuntimeError(
                    "finished release desktop host file metadata does not match "
                    f"the manifest files: {relative_path}"
                )

        expected_names = set(expected_files) | {"RELEASE-MANIFEST.json"}
        if names != expected_names:
            missing_from_zip = sorted(expected_names - names)
            extra_in_zip = sorted(names - expected_names)
            raise RuntimeError(
                "finished release archive does not match its manifest: "
                f"missing={missing_from_zip[:10]}, extra={extra_in_zip[:10]}"
            )

        for name, (expected_size, expected_hash) in expected_files.items():
            info = file_infos[name]
            if info.file_size != expected_size:
                raise RuntimeError(
                    f"finished release member size does not match manifest: {name}"
                )
            actual_size = 0
            digest = hashlib.sha256()
            with zip_ref.open(info, "r") as member_stream:
                for chunk in iter(lambda: member_stream.read(1024 * 1024), b""):
                    actual_size += len(chunk)
                    if actual_size > expected_size:
                        raise RuntimeError(
                            f"finished release member exceeds manifest size: {name}"
                        )
                    digest.update(chunk)
            if actual_size != expected_size or not hmac.compare_digest(
                digest.hexdigest(), expected_hash
            ):
                raise RuntimeError(
                    f"finished release member SHA-256 does not match manifest: {name}"
                )


def _write_archive_checksum(zip_path):
    zip_path = Path(zip_path)
    checksum_path = zip_path.with_name(zip_path.name + ".sha256")
    _atomic_write_text(
        checksum_path, f"{sha256_file(zip_path)}  {zip_path.name}\n"
    )
    return checksum_path


def _omit_uploads_directory_entry(archive_path):
    """Drop the empty ``static/uploads/`` directory record from a release ZIP.

    ``shutil.make_archive`` records every directory entry, including the
    protected uploads directory. The updater's strict extraction policy only
    accepts the reviewed ``static/uploads/.gitkeep`` placeholder, so older
    installed updaters would reject a release ZIP containing that directory
    entry. The placeholder file recreates its parent directory on extraction.
    """
    archive_path = Path(archive_path)
    temporary_path = archive_path.with_name(archive_path.name + ".rewrite")
    try:
        with zipfile.ZipFile(archive_path, "r") as source, zipfile.ZipFile(
            temporary_path, "w"
        ) as destination:
            for info in source.infolist():
                name, is_directory = release_policy.validate_zip_member_name(
                    info.filename, label="release archive member"
                )
                if is_directory and name.casefold() == "static/uploads":
                    continue
                cloned = zipfile.ZipInfo(
                    info.filename, date_time=info.date_time
                )
                cloned.compress_type = info.compress_type
                cloned.external_attr = info.external_attr
                cloned.internal_attr = info.internal_attr
                cloned.create_system = info.create_system
                cloned.comment = info.comment
                destination.writestr(cloned, source.read(info.filename))
        os.replace(temporary_path, archive_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return archive_path


def _build_archive(staging_root, archive_stem, platform_name, launcher_name):
    archive_path = Path(f"{archive_stem}.zip")
    checksum_path = archive_path.with_name(archive_path.name + ".sha256")
    archive_path.unlink(missing_ok=True)
    checksum_path.unlink(missing_ok=True)
    try:
        assert_release_tree_clean(staging_root, platform_name)
        if platform_name == "windows-x64":
            validate_windows_launcher(Path(staging_root, WINDOWS_LAUNCHER_NAME))
        validate_staged_python_sources(staging_root)
        write_release_manifest(staging_root, platform_name)
        archive_path = Path(shutil.make_archive(archive_stem, "zip", staging_root))
        archive_path = _omit_uploads_directory_entry(archive_path)
        required_members = {
            "RELEASE-MANIFEST.json",
            "main.py",
            launcher_name,
            "QSmith Studio 覆盖升级说明.txt",
        }
        required_members.update(RUNTIME_REQUIRED_SCRIPTS)
        required_members.update(COURSE_RUNTIME_FILES)
        required_members.update(RUNTIME_POLICY_FILES)
        if platform_name == "windows-x64":
            required_members.add(WINDOWS_LAUNCHER_HELPER)
            required_members.update(
                f"python/{name}" for name in MSVC_RUNTIME_DLLS
            )
            required_members.add(f"python/{MSVC_RUNTIME_NOTICE_NAME}")
            required_members.add(WINDOWS_DESKTOP_EXECUTABLE)
            required_members.update(
                f"{WINDOWS_DESKTOP_RUNTIME_DIR}/{name}"
                for name in WINDOWS_DESKTOP_RUNTIME_REQUIRED_FILES
            )
            required_members.update(
                _desktop_host_member_paths(staging_root)
            )
        verify_zip_archive(archive_path, required_members)
        checksum_path = _write_archive_checksum(archive_path)
    except Exception:
        archive_path.unlink(missing_ok=True)
        checksum_path.unlink(missing_ok=True)
        raise
    print(f"[ok] Release archive created: {archive_path}")
    print(f"[ok] Archive checksum created: {checksum_path}")
    return os.fspath(archive_path)


def zip_release():
    print("[build] Zipping Windows release package...")
    validate_windows_runtime(BUILD_DIR)
    return _build_archive(
        BUILD_DIR,
        os.path.join(DIST_DIR, "QSmith-Studio-Windows-x64"),
        "windows-x64",
        WINDOWS_LAUNCHER_NAME,
    )


def zip_macos_release():
    print("[build] Zipping macOS release package...")
    macos_build_dir = MACOS_BUILD_DIR
    copy_app_files(macos_build_dir, "启动QSmith Studio.command")
    launcher_path = os.path.join(macos_build_dir, "启动QSmith Studio.command")
    os.chmod(launcher_path, 0o755)
    try:
        return _build_archive(
            macos_build_dir,
            os.path.join(DIST_DIR, "QSmith-Studio-macOS"),
            "macos",
            "启动QSmith Studio.command",
        )
    finally:
        shutil.rmtree(macos_build_dir, ignore_errors=True)


def cleanup_temp():
    print("[build] Cleaning up temporary files...")
    shutil.rmtree(WHEELS_DIR, ignore_errors=True)
    shutil.rmtree(BUILD_DIR, ignore_errors=True)


def main():
    try:
        # Clear stale finals before even the earliest preflight.  A failed
        # invocation must never leave an older package looking newly valid.
        _remove_release_outputs()
        validate_release_source()
        validate_target_requirements()
        clean_directories()
        download_python()
        download_and_extract_sqlite()
        download_and_extract_msvc_runtime()
        configure_python_path()
        download_and_extract_wheels()
        copy_app_files(BUILD_DIR, "启动QSmith Studio.bat", True)
        create_launcher()
        zip_release()
        zip_macos_release()
        cleanup_temp()
        print("[ok] Windows and macOS Release packages built successfully.")
    except Exception as exc:
        # The two platform archives are one release set.  If either side fails,
        # remove both known outputs while preserving every unrelated dist file.
        _remove_release_outputs()
        print(f"[error] Error during packaging: {exc}")
        raise


if __name__ == "__main__":
    main()
