import os
import atexit
import io
import sys
import uuid
import json
import copy
import hashlib
import time
import re
import signal
import datetime
import threading
from functools import partial, wraps
import tempfile
import shutil
import requests
from contextlib import asynccontextmanager
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import secrets
from qsmith.storage.storage_access import (
    check_startup_storage, check_directory_access, check_database_write_access,
)

# Catch protected/readonly portable installs before locks, SQLite initialization
# or other domain modules create persistent runtime files. Heartbeats stay light.
IS_TESTING = "pytest" in sys.modules or any("pytest" in arg for arg in sys.argv)
if not IS_TESTING:
    check_startup_storage()

from typing import List, Optional
from PIL import Image
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks, Request, Response, Header, Query
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.background import BackgroundTask
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import and_, or_
from dotenv import load_dotenv
from qsmith.paths import ENV_FILE

# Freeze shared request policies only after the saved local environment is read.
load_dotenv(ENV_FILE)
from qsmith.runtime.ai_timeouts import (
    AI_REQUEST_TIMEOUT_SECONDS,
    editable_timeout_options,
    timeout_override_updates,
)
from qsmith.runtime.processing_timeouts import TIKZ_COMPILE_TIMEOUT_SECONDS
from qsmith.runtime.processing_limits import (
    LIMITS,
    editable_limit_options,
    limit_override_updates,
    public_processing_limits,
)
from qsmith.ai.classification_policy import resolve_classification_policy, public_classification_policy

from qsmith.storage.database import (
    FIGURE_ALIGN_VALUES,
    FIGURE_SIZE_VALUES,
    Question,
    DocumentImportReceipt,
    QuestionCurriculum,
    QuestionKnowledgePoint,
    KnowledgePointCurriculum,
    QuestionSubKnowledge,
    QuestionFingerprint as StoredQuestionFingerprint,
    Paper,
    PaperQuestion,
    engine,
    get_db,
    init_db,
    normalize_figure_size,
)
from qsmith.curriculum.sub_knowledge import detect_curriculum_version, normalize_sub_knowledge
from qsmith.questions.exam_type import (
    EXAM_TYPES,
    REAL_EXAM,
    PRACTICE,
    UNKNOWN as UNKNOWN_EXAM_TYPE,
    apply_exam_type,
    classify_exam_type,
    normalize_exam_type,
)
from qsmith.curriculum.courses import (
    CourseNotAvailable, CourseScopeError, require_available_course,
)
from qsmith.questions.question_reads import find_association_candidates, question_summary_load_options
from qsmith.questions.question_queries import QuestionReadSnapshot, page_questions
from qsmith.app.agent_api import create_agent_router
from qsmith.curriculum.knowledge_points import (
    apply_knowledge_point_filters,
    create_local_point,
    get_catalog_semantics,
    list_catalog,
    normalize_question_points,
    replace_question_points,
)
from qsmith.ai.ai_knowledge_points import (
    annotate_ai_knowledge_points, load_ai_knowledge_catalog, bind_ai_knowledge_catalog,
)
from qsmith.ai.ai_classification import (
    CLASSIFICATION_TIMEOUT_SECONDS, build_classification_user_message, parse_classification_response,
)
from qsmith.ai.physics_annotation import (
    build_physics_annotation_prompt,
    normalize_physics_annotation,
)
from qsmith.questions.question_references import (
    export_reference_text,
    reference_payloads,
    refresh_reference_targets_for_labels,
    sync_question_references,
    sync_question_source_labels,
)
from qsmith.questions.question_duplicates import (
    QuestionDuplicateInput,
    build_question_fingerprint,
)
from qsmith.ingestion.import_review import (
    make_source_review_advisory, prepare_word_extraction_reviews, finalize_word_extraction_reviews,
)
from qsmith.questions.question_duplicate_service import (
    batch_local_matches,
    exact_duplicate_ids,
    find_indexed_candidates,
    fingerprint_for_question,
    index_status as duplicate_index_status,
    rebuild_all_missing_fingerprints,
    select_answer_images,
    select_visible_question_images,
    tikz_signatures as build_tikz_signatures,
    upsert_question_fingerprint,
    visible_image_signatures as build_visible_image_signatures,
)
from qsmith.rendering.export_preflight import ExportPreflightError, preflight_paper_export, read_export_preflight
from qsmith.rendering.paper_latex_export import build_latex_document, build_answer_sheet_latex, compile_tex_to_pdf, create_tex_zip_package, create_full_bundle_zip_package, collect_referenced_images, build_restricted_tex_environment
from qsmith.rendering.word_export_helper import build_word_document, create_word_bundle_zip
from qsmith.runtime.pandoc_runtime import (
    PANDOC_INSTALL_MANAGER,
    pandoc_status,
)
from qsmith.exchange.question_file_export import export_database_to_files
from qsmith.exchange.background_export import DatabaseExportQueue
from qsmith.storage.backup import (
    acquire_runtime_lock, backup_asset_warnings, create_full_backup, create_full_backup_if_due,
)
from qsmith.exchange.library_transfer import (
    MAX_ARCHIVE_BYTES as MAX_LIBRARY_ARCHIVE_BYTES,
    MAX_QUESTIONS as MAX_LIBRARY_QUESTIONS,
    export_library_zip,
    import_library_zip,
    prepare_library_import,
    preview_library_questions,
    select_library_question_ids,
)
from qsmith.exchange.library_transfer_tasks import (
    LibraryTransferTasks, RepeatLibraryImport, SynchronousImportInProgress, TransferTaskConflict, TransferTaskError,
    TransferTaskQueueFull, log_transfer_error, normalize_transfer_task_id,
    transfer_error,
)
from qsmith.exchange.library_transfer_upload import create_library_transfer_upload_router
from qsmith.runtime.health import readiness_report
from qsmith.runtime.task_manager import (
    TaskCancelled,
    TaskManager,
    TaskQueueFull,
)
from qsmith.ingestion.word.docx_helper import extract_docx_markdown
from qsmith.questions.content_locks import lock_visible_math, reconcile_visible_math
from qsmith.ingestion.word.source_metadata import prepare_word_source_metadata, source_metadata_diagnostics, normalize_source_fillin
from qsmith.ingestion.word.source_metadata_request import request_word_source_metadata, SourceMetadataNoFallbackError
from qsmith.ingestion.document_task_store import DocumentTaskStore, DurableDocumentTasks
from qsmith.ingestion.answer_documents import (
    MAX_ANSWER_DOCUMENT_TEXT,
    answer_identity,
    apply_answer_records,
    extract_numbered_answers,
    validate_alignment_payload,
)
from qsmith.questions.formula_notices import review_missing_formula_notices, separate_formula_notices
from qsmith.ingestion.paper_parse import (
    PAPER_SPLIT_TIMEOUT_SECONDS, PAPER_SPLIT_CACHE_MAX_CHARACTERS,
    parse_paper_completion, finalize_source_answers, request_pdf_paper_completion,
)
from qsmith.rendering.math_markdown import normalize_question_math_markdown, normalize_table_math_wrappers
from qsmith.questions.fraction_style import normalize_fraction_style
from qsmith.rendering.tex_exam_import import (
    MAX_TEX_BYTES,
    decode_and_prepare_tex,
    prepare_tex_source,
    tex_asset_basename,
    tex_asset_references_match,
)
from qsmith.rendering.markdown_exam_import import (
    MAX_MARKDOWN_BYTES,
    decode_and_prepare_markdown,
    prepare_markdown_source,
    markdown_image_references,
    map_markdown_question_images,
    prepare_markdown_question_for_storage,
)
from qsmith.rendering.latex_diagnostics import (
    build_local_latex_diagnostic,
    merge_ai_latex_diagnostic,
)
from qsmith.ai.ai_json import parse_ai_json
from qsmith.ingestion.import_classification import (
    normalize_import_classifications,
    summarize_import_classifications,
)
from qsmith.ingestion.pdf.document_projects import DocumentProjectStore, DocumentProjectError, ProjectConflict
from qsmith.ingestion.pdf.document_project_service import (
    DocumentProjectService, project_question_ids, project_task_guard, project_dispatch_guard,
)
from qsmith.ingestion.pdf.document_project_pipeline import parse_project_pdf
from qsmith.ingestion.pdf.document_project_import import (
    project_import_guard, prepare_project_import, record_project_import,
)
from qsmith.ai.ai_http import (
    post_chat_completion,
)
from qsmith.ai.ai_providers import (
    MultimodalProviderConfig,
    apply_model_thinking_policy,
    apply_structured_output_policy,
    resolve_draw_provider,
    resolve_ocr_fallbacks,
    resolve_ocr_provider,
    resolve_text_provider,
)
from qsmith.curriculum.curriculums import (
    build_default_metadata,
    build_curriculum_routing_index,
    get_curriculum_preset,
    load_curriculum,
    route_curriculum_location,
)
from qsmith.curriculum.course_curriculum import (
    CourseCurriculumError,
    curriculum_catalog as course_curriculum_catalog,
    curriculum_tree as course_curriculum_tree_data,
    default_curriculum_id,
    question_curriculum_id,
    validate_question_location,
)
from qsmith.ai.prompts_business import (
    COMMON_OCR_PROMPT,
    FORMULA_ONLY_OCR_PROMPT,
    PDF_ORIGINAL_COMMON_OCR_PROMPT,
    PDF_VISUAL_FIDELITY_RULE,
    ILLUSTRATION_BOX_PROMPT,
    SINGLE_OCR_STRUCTURED_INSTRUCTIONS,
    build_options_ocr_vision_prompt,
    build_single_ocr_vision_prompt,
    build_ai_solve_prompts,
    build_classification_system_prompt,
    build_physics_classification_system_prompt,
    build_import_parse_system_prompt,
    build_latex_error_explanation_prompts,
    build_paper_selection_prompts,
    build_pdf_parse_system_prompt,
    build_tikz_correction_prompt,
    build_tikz_draw_prompt,
)
from qsmith.ingestion.image.ocr_illustrations import (
    MAX_OCR_RESPONSE_CHARS,
    materialize_ocr_illustrations,
    parse_single_ocr_response,
    rebuild_ocr_illustrations,
    refine_option_illustrations,
)
from qsmith.ingestion.image.ocr_figure_review import review_single_ocr_figures, review_tikz_previews
from qsmith.questions.question_types import (
    detect_structured_question_form,
    normalize_ai_question_form,
    normalize_section_order,
)
from qsmith.papers.paper_exam_profile import (
    PAPER_TYPES,
    PaperStructureError,
    normalize_custom_sections,
    validate_paper_structure,
)
import shutil
from qsmith.ingestion.pdf.pdf_inspector_helper import (
    is_pdf_inspector_available,
    get_pdf_inspector_version,
    inspect_and_extract_pdf,
    merge_pdf_page_texts,
)
from qsmith.ingestion.pdf.pdf_figures import (
    PDF_STRATEGIES,
    apply_pdf_layout_reviews,
    describe_figure_cues,
    describe_figure_slots,
    refresh_pdf_review_items,
    enrich_pdf_with_figures,
    isolate_shared_pdf_figures,
)
from qsmith.ingestion.pdf.pdf_layout import inspect_pdf_page
from qsmith.ingestion.document_requests import DOCUMENT_AI_TIMEOUT_SECONDS
from qsmith.ingestion.pdf.pdf_vision_request import PDFVisionResponseError, PDF_VISION_MAX_OUTPUT_TOKENS, completion_content, request_pdf_vision, collected_usage
from qsmith.ai.tikz_geometry import TikzGeometryError, render_geometry_reply
from qsmith.ai.tikz_circle_review import (
    add_anchor_probes, circumcircles, review_compiled_circles, wants_circle_review,
)
from qsmith.ai.tikz_label_layout import LabelReview, TikzPreview, review_compiled_labels
from qsmith.paths import (
    DATABASE_PATH,
    DATA_BACKUP_DIR,
    DOCUMENT_TASKS_DIR,
    DOCUMENT_PROJECTS_DIR,
    ENV_FILE,
    PROJECT_ROOT,
    STATIC_CSS_DIR,
    STATIC_DIR,
    STATIC_JS_DIR,
    SYSTEM_GENERATED_DIR,
    TEST_UPLOADS_DIR,
    UPLOADS_DIR,
)
from qsmith.storage.asset_security import (
    AssetSecurityError,
    InvalidImageError,
    MAX_OCR_IMAGE_BYTES,
    MAX_PDF_BYTES,
    MAX_SINGLE_IMAGE_BYTES,
    UploadTooLargeError,
    harden_private_path,
    normalize_answer_tikz_assets,
    normalize_content_tikz_assets,
    normalize_optional_upload_asset_reference,
    normalize_raster_image,
    normalize_upload_asset_reference,
    normalize_upload_asset_references,
    read_stream_limited,
    resolve_upload_asset,
    write_private_text_atomic,
)
from qsmith.storage.asset_lifecycle import (
    ASSET_LIFECYCLE_LOCK,
    AssetLifecycleError,
    RetainedUploadStaticFiles,
    quarantine_asset,
    register_asset_store,
    serialize_asset_lifecycle,
)
from qsmith.paths import RETAINED_UPLOADS_DIR
from qsmith.runtime.env_settings import env_value
from qsmith.storage.question_assets import (
    embedded_question_assets,
    markdown_literal_ranges,
    rewrite_image_layout_paths,
    rewrite_question_asset_paths,
    rewrite_structured_asset_paths,
    structured_question_assets,
)

# Local environment was loaded before importing business request policies.
harden_private_path(ENV_FILE)

# The Windows launcher injects an unguessable UUID hex value and binds its
# health/shutdown checks to the exact child it created.  Reject arbitrary
# environment text because this value is also embedded into the local HTML.
_ENV_LAUNCH_ID = str(env_value("QSMITH_LAUNCH_ID", os.environ, "")).strip().lower()
SERVER_INSTANCE_ID = (
    _ENV_LAUNCH_ID
    if re.fullmatch(r"[0-9a-f]{32}", _ENV_LAUNCH_ID)
    else uuid.uuid4().hex
)
_SHUTDOWN_SCHEDULED = threading.Event()
_SHUTDOWN_SCHEDULE_LOCK = threading.Lock()
_METADATA_SAVE_LOCK = threading.Lock()

# Hold an OS-backed project lock before the first database access.  The restore
# CLI takes the same lock, so a manually started uvicorn process is protected
# even when no launcher PID file exists.  Unit tests use isolated databases and
# exercise the lock helper directly instead of holding the production lock.
_RUNTIME_LOCK = None if IS_TESTING else acquire_runtime_lock()
if _RUNTIME_LOCK is not None:
    atexit.register(_RUNTIME_LOCK.close)

# Initialize DB
init_db()


def _report_database_export_error(exc: Exception, operation: str) -> None:
    print(
        f"[Database Export] Post-commit export failed for {operation} "
        f"(type={type(exc).__name__}); the next write can retry."
    )


DATABASE_EXPORT_QUEUE = DatabaseExportQueue(
    lambda: export_database_to_files(), on_error=_report_database_export_error
)


def schedule_database_export(
    background_tasks: BackgroundTasks, *, operation: str
) -> None:
    """Best-effort export scheduling after a database transaction commits."""

    def run_export_safely() -> None:
        try:
            if IS_TESTING:
                # Isolated API tests finish their export before disposing the
                # request's in-memory database; production uses one worker.
                export_database_to_files()
            else:
                DATABASE_EXPORT_QUEUE.request(operation=operation)
        except Exception as exc:
            print(
                f"[Database Export] Post-commit export failed for {operation} "
                f"(type={type(exc).__name__}); the next write/startup export can retry."
            )

    try:
        background_tasks.add_task(run_export_safely)
    except Exception as exc:
        print(
            f"[Database Export] Post-commit scheduling failed for {operation} "
            f"(type={type(exc).__name__}); the next write/startup export can retry."
        )


def schedule_question_fingerprint_retry(
    background_tasks: BackgroundTasks,
    *,
    question_id: int,
    operation: str,
) -> None:
    def retry_safely() -> None:
        from qsmith.storage.database import SessionLocal

        retry_db = SessionLocal()
        try:
            question = retry_db.query(Question).filter(Question.id == question_id).first()
            if question is None:
                return
            fingerprint = fingerprint_for_question(
                question,
                uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL,
            )
            upsert_question_fingerprint(retry_db, question, fingerprint)
            retry_db.commit()
        except Exception as exc:
            retry_db.rollback()
            print(
                f"[Duplicate Index] Post-commit retry failed for {operation} "
                f"(question_id={question_id}, type={type(exc).__name__}); "
                "startup backfill will retry."
            )
        finally:
            retry_db.close()

    try:
        background_tasks.add_task(retry_safely)
    except Exception as exc:
        print(
            f"[Duplicate Index] Retry scheduling failed for {operation} "
            f"(question_id={question_id}, type={type(exc).__name__}); "
            "startup backfill will retry."
        )


def print_startup_diagnostics():
    """打印不扫描 PATH、不阻塞就绪的基础启动诊断。"""
    is_venv = sys.prefix != sys.base_prefix
    env_type = f"虚拟环境 ({os.path.basename(sys.prefix)})" if is_venv else "全局/系统环境"
    pdf_insp_ok = is_pdf_inspector_available()

    print("=" * 64, flush=True)
    print("      QSmith Studio 多学科题库教研系统 启动自检与诊断面板", flush=True)
    print("=" * 64, flush=True)
    print(f"  • Python 运行环境   : {sys.version.split()[0]} [{env_type}]", flush=True)
    print(f"  • Python 可执行路径 : {sys.executable}", flush=True)
    if is_venv:
        print(f"  • 虚拟环境根目录   : {sys.prefix}", flush=True)
    print(f"  • PDF Inspector 引擎: {'🚀 已就绪 (原生矢量试卷毫秒级直提)' if pdf_insp_ok else '⚠️ 未安装 (已自动平滑降级至 VLM 多模态 OCR)'}", flush=True)
    print("  • 可选排版工具   : 服务就绪后后台检测", flush=True)
    print(f"  • SQLite 本地数据库 : {DATABASE_PATH}", flush=True)
    print(f"  • 项目静态与根路径 : {PROJECT_ROOT}", flush=True)
    print("=" * 64, flush=True)


print_startup_diagnostics()


def print_optional_tool_diagnostics():
    """服务就绪后再扫描可选工具，避免慢 PATH 阻断启动。"""

    latex_engine = shutil.which("xelatex") or shutil.which("pdflatex")
    pandoc_path = str(env_value("QSMITH_PANDOC_PATH", os.environ, "")).strip() or shutil.which("pandoc")
    try:
        import pymupdf  # noqa: F401

        pymupdf_status = "ready"
    except ImportError:
        pymupdf_status = "missing"
    print(
        "[Optional Tools] "
        f"latex={latex_engine or 'missing'}, "
        f"pandoc={pandoc_path or 'missing'}, "
        f"pymupdf={pymupdf_status}",
        flush=True,
    )

def heal_database_curriculum_names():
    """Normalize proven book aliases without deleting stored knowledge labels.

    Historical imports may use chapter-level or custom labels, and a mirror can
    belong to another textbook version.  Absence from the current preset is not
    evidence that a stored label is invalid.  Startup must preserve those values;
    classification changes belong to an explicit user edit or reviewed migration.

    Book aliases are course-specific: mathematics uses short names such as
    ``必修一`` while the bundled 2019 physics catalog uses ``必修第一册``.  The
    same alias therefore has opposite directions per course, and normalizing it
    globally would push one subject's rows outside its own curriculum tree.
    """
    from qsmith.storage.database import SessionLocal
    db = SessionLocal()
    try:
        # course_id -> {legacy alias: canonical name in that course's tree}
        course_mappings = {
            "cn_hs_math": {
                "选择性必修一": "选修一",
                "选择性必修二": "选修二",
                "选择性必修三": "选修三",
                "必修第一册": "必修一",
                "必修第二册": "必修二",
                "必修第三册": "必修三",
                "必修第四册": "必修四",
            },
            "cn_hs_physics": {
                "必修一": "必修第一册",
                "必修二": "必修第二册",
                "必修三": "必修第三册",
                "选修一": "选择性必修第一册",
                "选修二": "选择性必修第二册",
                "选修三": "选择性必修第三册",
            },
        }
        updated_questions = 0
        for course_id, mappings in course_mappings.items():
            for old, new in mappings.items():
                res = (
                    db.query(Question)
                    .filter(
                        Question.course_id == course_id,
                        Question.category_compulsory == old,
                    )
                    .update(
                        {Question.category_compulsory: new},
                        synchronize_session=False,
                    )
                )
                updated_questions += res

        updated_mappings = 0
        for course_id, mappings in course_mappings.items():
            for old, new in mappings.items():
                res = (
                    db.query(QuestionCurriculum)
                    .filter(
                        QuestionCurriculum.course_id == course_id,
                        QuestionCurriculum.compulsory == old,
                    )
                    .update(
                        {QuestionCurriculum.compulsory: new},
                        synchronize_session=False,
                    )
                )
                updated_mappings += res

        if updated_questions > 0 or updated_mappings > 0:
            db.commit()
            print(f"[Self-Healing DB] Migrated book aliases for {updated_questions} questions and {updated_mappings} mappings; preserved all knowledge labels.")
    except Exception as e:
        db.rollback()
        print(f"[Self-Healing DB Error] Failed to run database book names migration: {e}")
    finally:
        db.close()

UPLOAD_DIR_REL = "static/test_uploads" if IS_TESTING else "static/uploads"
UPLOAD_DIR = str(TEST_UPLOADS_DIR if IS_TESTING else UPLOADS_DIR)
register_asset_store(UPLOAD_DIR, RETAINED_UPLOADS_DIR / ("test" if IS_TESTING else "uploads"))

def load_or_create_local_token() -> str:
    token_dir = str(SYSTEM_GENERATED_DIR)
    os.makedirs(token_dir, exist_ok=True)
    harden_private_path(token_dir, directory=True)
    token_file = os.path.join(token_dir, "local_token")
    if os.path.exists(token_file):
        try:
            harden_private_path(token_file)
            with open(token_file, "r", encoding="utf-8") as f:
                token = f.read().strip()
                if token and len(token) >= 16:
                    return token
        except Exception as e:
            print(f"[Security] Failed to read persistent token: {e}")

    # Generate new token
    token = secrets.token_hex(16)
    try:
        write_private_text_atomic(token_file, token)
    except Exception as e:
        print(f"[Security] Failed to write persistent token: {e}")
    return token

LOCAL_TOKEN = load_or_create_local_token()


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    """在模块完整导入后再启动低优先级维护任务。"""

    if IS_TESTING:
        yield
        return

    from qsmith.storage.tiered_storage import get_storage
    tiered_storage = get_storage()
    if tiered_storage:
        def storage_busy():
            # Snapshot references without acquiring the task/lifecycle locks in
            # reverse order. Historical interrupted records have no live future.
            from qsmith.storage.tiered_storage import document_workers_busy
            return document_workers_busy(DOCUMENT_TASKS._records)
        tiered_storage.start(busy=storage_busy)

    if (SYSTEM_GENERATED_DIR / "library_transfer_tasks").is_dir():
        # Recover durable receipts before accepting requests, without replaying
        # any previously queued or potentially committed import.
        _library_transfer_tasks()
    DOCUMENT_TASKS.start_maintenance(interval_seconds=60.0)
    project_service = _document_project_service()
    if project_service:
        def migrated_curriculum(task):
            options = ((task.get("document_input") or {}).get("options") or {})
            course = require_question_course(options.get("course_id") or "cn_hs_math")
            _resolved, tree = course_curriculum_tree(
                course, options.get("curriculum_id"),
            )
            return tree

        project_service.migrate_tasks(
            copy.deepcopy(get_current_curriculum()), migrated_curriculum,
        )
        _DOCUMENT_PROJECT_STOP.clear()
        threading.Thread(target=_maintain_document_projects, name="qsmith-project-cleanup", daemon=True).start()
    threading.Thread(
        target=start_startup_cleanup,
        name="qsmith-post-startup-maintenance",
        daemon=True,
    ).start()
    try:
        yield
    finally:
        if tiered_storage:
            import asyncio
            await asyncio.to_thread(tiered_storage.close)
        _DOCUMENT_PROJECT_STOP.set()
        if _LIBRARY_TRANSFER_TASKS is not None:
            import asyncio

            # Accepted append operations drain before the service exits. A
            # forceful external interruption is recovered without replay.
            await asyncio.to_thread(_LIBRARY_TRANSFER_TASKS.close)
        if DATABASE_EXPORT_QUEUE.started:
            import asyncio

            await asyncio.to_thread(DATABASE_EXPORT_QUEUE.close)
        DOCUMENT_TASKS.shutdown(wait=False)


app = FastAPI(title="QSmith Studio API", lifespan=app_lifespan)
from qsmith.curriculum.course_api import router as course_router
app.include_router(course_router)
from qsmith.storage.tiered_storage import StorageActivityMiddleware
app.add_middleware(StorageActivityMiddleware)



# Enable CORS for local development (restrict allowed origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------- Heartbeat & Security Middleware -----------------
LAST_ACTIVE_TIME = time.time()

@app.middleware("http")
async def security_and_heartbeat_middleware(request: Request, call_next):
    global LAST_ACTIVE_TIME
    LAST_ACTIVE_TIME = time.time()

    # Verify local security token for modifying operations
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if request.url.path != "/api/heartbeat":
            token = request.headers.get("X-Local-Token")
            if not token or not secrets.compare_digest(token, LOCAL_TOKEN):
                print(f"[Security Alert] Blocked {request.method} {request.url.path} - invalid local token")
                return JSONResponse(
                    status_code=403,
                    content={"status": "error", "message": "Forbidden: Invalid or missing local token."}
                )

    response = await call_next(request)
    return response


def watchdog_loop():
    global LAST_ACTIVE_TIME
    # 1小时闲置超时 (3600秒)
    TIMEOUT_LIMIT = 3600
    while True:
        time.sleep(15) # 每 15 秒轻量巡检一次
        elapsed = time.time() - LAST_ACTIVE_TIME
        if elapsed > TIMEOUT_LIMIT:
            print(f"[Watchdog] 检测到网页已关闭且超过 1 小时无任何动作 (已静默 {int(elapsed)} 秒)，正在自动安全关闭 QSmith Studio...")
            # 进程内触发 SIGINT，让 uvicorn 执行正常 lifespan 关闭。
            signal.raise_signal(signal.SIGINT)
            break

# 启动看门狗后台守护线程 (daemon=True 确保主线程消亡时其也随之释放)
# threading.Thread(target=watchdog_loop, daemon=True).start()

# ----------------- 启动自愈：后台静默清理孤儿临时图片 -----------------
@serialize_asset_lifecycle
def clean_orphaned_images():
    """Retain unregistered images recoverably; old browser drafts remain usable."""
    try:
        from qsmith.storage.database import SessionLocal, Question
        db = SessionLocal()
        try:
            referenced_images = _referenced_question_assets(db)
            # A seven-day project owns its page/figure caches independently of
            # formal questions and the runtime task's shorter TTL.
            if DOCUMENT_PROJECTS:
                for url in DOCUMENT_PROJECTS.referenced_assets():
                    referenced_images.add(resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
                        url_prefix=UPLOAD_DIR_REL, require_file=False))

            # 2. 遍历本地图片目录及 tmp 子目录
            upload_dir = UPLOAD_DIR
            if not os.path.exists(upload_dir):
                return

            cleaned_count = 0
            now = time.time()
            one_hour_seconds = 3600

            # 清理 static/uploads/ 根目录下未引用的孤儿图片
            for filename in os.listdir(upload_dir):
                full_path = os.path.join(upload_dir, filename)
                if os.path.isfile(full_path) and not filename.startswith("."):
                    if Path(full_path).resolve() not in referenced_images:
                        try:
                            mtime = os.path.getmtime(full_path)
                            if now - mtime > one_hour_seconds:
                                cleaned_count += int(quarantine_asset(
                                    f"/{UPLOAD_DIR_REL}/{filename}", uploads_dir=UPLOAD_DIR,
                                    url_prefix=UPLOAD_DIR_REL, reason="startup-unregistered",
                                ))
                        except Exception:
                            pass

            # 清理 static/uploads/tmp/ 子目录下残留的所有旧拆卷/OCR临时切片图
            tmp_dir = os.path.join(upload_dir, "tmp")
            if os.path.exists(tmp_dir):
                for filename in os.listdir(tmp_dir):
                    full_path = os.path.join(tmp_dir, filename)
                    if os.path.isfile(full_path) and not filename.startswith("."):
                        if Path(full_path).resolve() not in referenced_images:
                            try:
                                mtime = os.path.getmtime(full_path)
                                if now - mtime > 600:  # 超过 10 分钟未被使用的 tmp 切片立即清理
                                    cleaned_count += int(quarantine_asset(
                                        f"/{UPLOAD_DIR_REL}/tmp/{filename}", uploads_dir=UPLOAD_DIR,
                                        url_prefix=UPLOAD_DIR_REL, reason="startup-temporary",
                                    ))
                            except Exception:
                                pass

            if cleaned_count > 0:
                print(f"[Storage Retention] 已将 {cleaned_count} 个暂未登记图片移入可恢复保留区；原地址访问时自动恢复，未永久删除。")
        finally:
            db.close()
    except Exception as e:
        print(f"[Storage Cleanup Error] 执行静默图片净化时发生异常: {str(e)}")

def recalibrate_usage_counts():
    """自动校准全库题目的引用频次 usage_count，修正由于历史删除试卷遗留的计数差异"""
    try:
        from qsmith.storage.database import SessionLocal, Question, PaperQuestion
        from sqlalchemy import func
        db = SessionLocal()
        try:
            actual_ref = db.query(func.count(PaperQuestion.id)).filter(
                PaperQuestion.question_id == Question.id
            ).correlate(Question).scalar_subquery()
            # One SQL statement sees current paper references and never loads
            # question text or the implicitly eager knowledge-point evidence.
            changed = db.query(Question).filter(
                func.coalesce(Question.usage_count, 0) != actual_ref
            ).update({Question.usage_count: actual_ref}, synchronize_session=False)
            if changed:
                db.commit()
        finally:
            db.close()
    except Exception as e:
        print(f"[Usage Calibration Error] {e}")

def start_startup_cleanup():
    # Lifespan 已确保模块完整导入；再让出短暂时间给首屏请求。
    time.sleep(2.5)
    try:
        backup_path = create_full_backup_if_due()
        if backup_path:
            print(f"[Backup] 已创建并验证每日完整备份: {backup_path.name}")
    except Exception as exc:
        print(f"[Backup Error] 每日完整备份失败: {type(exc).__name__}: {exc}")
        print_optional_tool_diagnostics()
        return
    heal_database_curriculum_names()
    clean_orphaned_images()
    recalibrate_usage_counts()
    try:
        from qsmith.storage.database import SessionLocal

        fingerprint_result = rebuild_all_missing_fingerprints(
            SessionLocal,
            uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL,
            batch_size=250,
        )
        if fingerprint_result.get("backfilled"):
            print(
                "[Duplicate Index] Backfill complete: "
                f"{fingerprint_result['indexed']}/{fingerprint_result['total']}"
            )
    except Exception as exc:
        print(
            "[Duplicate Index] Background backfill failed "
            f"(type={type(exc).__name__}); duplicate checks will report partial coverage."
        )
    try:
        from qsmith.questions.derived_profile import rebuild_stale_derived_profiles
        from qsmith.storage.database import SessionLocal

        with SessionLocal() as derived_session:
            derived_result = rebuild_stale_derived_profiles(derived_session)
            derived_session.commit()
        if derived_result.get("rebuilt"):
            print(
                "[Derived Index] Backfill complete: "
                f"{derived_result['rebuilt']}/{derived_result['stale_found']}"
            )
    except Exception as exc:
        print(
            "[Derived Index] Background backfill failed "
            f"(type={type(exc).__name__}); read paths will fall back safely."
        )
    print_optional_tool_diagnostics()


# Ensure directories exist
os.makedirs(UPLOAD_DIR, exist_ok=True)
TMP_UPLOAD_DIR = os.path.join(UPLOAD_DIR, "tmp")
os.makedirs(TMP_UPLOAD_DIR, exist_ok=True)

# Bounded document task manager shared by PDF and Word imports.
PDF_CLOUD_ONLY = True
DOCUMENT_TASK_STORE = None if IS_TESTING else DocumentTaskStore(DOCUMENT_TASKS_DIR)
DOCUMENT_PROJECTS = None if IS_TESTING else DocumentProjectStore(DOCUMENT_PROJECTS_DIR)


def _document_project_service():
    if PDF_CLOUD_ONLY or DOCUMENT_PROJECTS is None:
        return None
    return DocumentProjectService(DOCUMENT_PROJECTS, DOCUMENT_TASKS,
        source_reader=lambda task_id, task: _read_document_source(task_id, task),
        asset_resolver=lambda url: resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL, require_file=False))


def _sync_document_project(task_id, snapshot):
    service = _document_project_service()
    if service:
        service.sync(task_id, snapshot)


DOCUMENT_TASKS = DurableDocumentTasks(
    store=DOCUMENT_TASK_STORE,
    on_snapshot=_sync_document_project,
    transient_document_types={"pdf"} if PDF_CLOUD_ONLY else (),
    max_workers=LIMITS.document_workers,
    max_queue=LIMITS.document_queue,
    terminal_ttl_seconds=3600,
    temp_asset_cleanup=lambda paths: _delete_task_temp_assets(paths),
    record_cleanup=lambda task_id: (
        DOCUMENT_TASK_INPUTS.pop(task_id, None),
        DOCUMENT_TASK_ANSWERS.pop(task_id, None),
    ),
)
DOCUMENT_TASK_INPUTS = {}
DOCUMENT_TASK_ANSWERS = {}
_DOCUMENT_PROJECT_STOP = threading.Event()


def _document_request_id(value):
    value = str(value or "").strip()
    if value and not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", value):
        raise HTTPException(status_code=400, detail="文档请求标识格式无效。")
    return value


def _document_curriculum_sha256():
    # Directory order determines classification priority, so its order is part
    # of this stable serialization rather than sorting the textbook keys away.
    return hashlib.sha256(json.dumps(get_current_curriculum(), ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _register_document_input(task_id, content, document_type, filename, **options):
    from qsmith.storage.tiered_storage import get_storage
    storage = get_storage()
    if storage:
        storage.save_received(content, filename, document_type)
    persistent = DOCUMENT_TASK_STORE is not None and not (PDF_CLOUD_ONLY and document_type == "pdf")
    source = (DOCUMENT_TASK_STORE.source(task_id, content) if persistent else
              {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)})
    if not persistent:
        DOCUMENT_TASK_INPUTS[task_id] = content
    return {**source, "document_type": document_type, "filename": filename, "options": options,
            "curriculum_sha256": _document_curriculum_sha256()}


def _register_document_answer_input(task_id, content, filename, document_type):
    persistent = DOCUMENT_TASK_STORE is not None and not (
        PDF_CLOUD_ONLY and document_type == "pdf"
    )
    if persistent:
        source = DOCUMENT_TASK_STORE.answer_source(task_id, content)
    else:
        DOCUMENT_TASK_ANSWERS[task_id] = content
        source = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
    return {**source, "filename": filename}


def _document_status(task_id, task):
    result = {key: value for key, value in task.items()
              if key not in {"pdf_resume_state", "pdf_split_resume_state", "docx_resume_state", "document_input", "retained_at"}}
    result["task_id"] = task_id
    project_id = task.get("project_id")
    if project_id and DOCUMENT_PROJECTS and not PDF_CLOUD_ONLY:
        try:
            metadata = DOCUMENT_PROJECTS.get(project_id)
            result.update(project_id=project_id, project_revision=metadata["revision"],
                expires_at=metadata["expires_at"], retention_days=7)
            revision_receipt = _document_project_service().validated_initial_revision_receipt(project_id)
            if revision_receipt is not None:
                result["project_revision_receipt"] = revision_receipt
            if result.get("data"):
                result["data"] = _document_project_service().question_ids(project_id, result["data"])
        except DocumentProjectError:
            result["project_warning"] = "本地工程暂不可用，已有任务结果仍保留。"
    source_matches = (task.get("diagnostics") or {}).get("source_matches", [])
    occurrences = {}
    for index, question in enumerate(result.get("data") or []):
        scopes = sorted((str(row.get("field", "")), row["source_start"], row["source_end"])
                        for row in source_matches if row.get("question_index") == index
                        and type(row.get("source_start")) is int and type(row.get("source_end")) is int)
        identity = json.dumps(scopes or [question.get("content", ""), question.get("answer_markdown", "")], ensure_ascii=False)
        digest = hashlib.sha256(identity.encode()).hexdigest()
        occurrence = occurrences.get(digest, 0)
        occurrences[digest] = occurrence + 1
        question["import_item_id"] = question.get("project_card_id") or f"{task_id}:{digest}:{occurrence}"
    result["source_available"] = bool(task.get("document_input")) and (
        DOCUMENT_TASK_STORE.has_source(task_id) if DOCUMENT_TASK_STORE and not (
            PDF_CLOUD_ONLY and task.get("document_type") == "pdf") else task_id in DOCUMENT_TASK_INPUTS)
    pdf_partial_resume = _can_resume_cloud_pdf_partial(task_id, task)
    pdf_split_resume = _can_retry_pdf_split(task_id, task)
    result["can_resume"] = result["source_available"] and (
        pdf_partial_resume or pdf_split_resume or (task.get("status") in {"error", "interrupted"}
        and not (PDF_CLOUD_ONLY and task.get("document_type") == "pdf")))
    if result["can_resume"] and pdf_split_resume:
        result["resume_action"] = "retry_split"
    if result["can_resume"]:
        result["recovery_message"] = "已保留文档及成功阶段，可继续处理；不会重新识别已完成页面。"
    return result
from qsmith.ingestion.pdf.pdf_ocr_capacity import PdfOcrCapacity, configured_pdf_ocr_concurrency
PDF_OCR_CAPACITY = PdfOcrCapacity(configured_pdf_ocr_concurrency())
# Auxiliary OCR/verification retains its four-request lane, sharing the same
# process total with the wider first-pass PDF page lane.
PDF_OCR_SEMAPHORE = PDF_OCR_CAPACITY.auxiliary
MAX_PDF_TASK_PAGES = LIMITS.pdf_pages
PDF_SPLIT_RETRY_MAX_BYTES = 4 * 1024 * 1024

def get_seq_mapping(db: Session, question_ids=None):
    from qsmith.questions.question_ordering import sequence_mapping
    return sequence_mapping(db, question_ids)

# ----------------- Static Files & Index -----------------









# ----------------- Upload API -----------------


# ----------------- OCR API -----------------

def auto_crop_image(image):
    try:
        from PIL import ImageOps, ImageStat
        # 估算灰度均值，判断主色调（暗色背景还是亮色背景）
        gray = image.convert("L")
        stat = ImageStat.Stat(gray)
        mean_val = stat.mean[0]

        if mean_val < 100:  # 偏暗，可能含有大面积黑边背景
            bbox = image.getbbox()
            if bbox:
                # 留出 8 像素的边距以防文字贴边影响识别
                w, h = image.size
                left = max(0, bbox[0] - 8)
                upper = max(0, bbox[1] - 8)
                right = min(w, bbox[2] + 8)
                lower = min(h, bbox[3] + 8)
                return image.crop((left, upper, right, lower))
        elif mean_val > 220:  # 偏亮，可能含有大面积白边背景
            inverted = ImageOps.invert(image.convert("RGB"))
            bbox = inverted.getbbox()
            if bbox:
                w, h = image.size
                left = max(0, bbox[0] - 8)
                upper = max(0, bbox[1] - 8)
                right = min(w, bbox[2] + 8)
                lower = min(h, bbox[3] + 8)
                return image.crop((left, upper, right, lower))
    except Exception as e:
        print(f"[Auto Crop] 裁剪失败，返回原图. Error: {str(e)}")
    return image


def ocr_via_provider(
    image_path: str,
    provider: MultimodalProviderConfig,
    include_illustration_box: bool = False,
    *, pdf_page: bool = False, single_question_layout: bool = False, check_cancelled=lambda: None,
    report_attempt=lambda _event: None, page_index: int = None,
    on_response=None, formula_only: bool = False, options_only: bool = False,
) -> str:
    """Use one resolved multimodal provider for formula and text OCR."""
    import base64

    if not provider.supports_image_input:
        raise ValueError(
            f"{provider.provider_label} 模型 {provider.model_name} 不支持图像输入，"
            "请在默认公式识图模型中选择支持图片的模型。"
        )

    print(
        f"[OCR Flow] 正在向 {provider.provider_label} 提交多模态识别任务: "
        f"{image_path} (模型: {provider.model_name})..."
    )
    try:
        with open(image_path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
    except Exception as e:
        raise RuntimeError(f"读取并对图片进行 Base64 编码失败: {str(e)}")

    if formula_only and (pdf_page or single_question_layout or include_illustration_box):
        raise ValueError("公式专用识别不能混用页面或配图协议。")
    if options_only and not single_question_layout:
        raise ValueError("选项重识别必须使用单题结构协议。")
    if pdf_page and single_question_layout:
        raise ValueError("PDF 页面识别不能使用单题配图协议。")
    prompt = (FORMULA_ONLY_OCR_PROMPT if formula_only else
              build_options_ocr_vision_prompt() if options_only else
              build_single_ocr_vision_prompt() if single_question_layout else
              PDF_ORIGINAL_COMMON_OCR_PROMPT if pdf_page else COMMON_OCR_PROMPT)
    if pdf_page:
        prompt += PDF_VISUAL_FIDELITY_RULE
    if include_illustration_box and not single_question_layout:
        prompt += ILLUSTRATION_BOX_PROMPT

    payload = {
        "model": provider.model_name,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{encoded_string}"
                        }
                    }
                ]
            }
        ],
        "stream": False
    }

    if single_question_layout:
        payload["max_tokens"] = PDF_VISION_MAX_OUTPUT_TOKENS
    payload = apply_model_thinking_policy(
        payload,
        provider=provider,
        task="ocr",
    )
    if single_question_layout:
        payload = apply_structured_output_policy(
            payload, provider=provider,
            system_instruction=SINGLE_OCR_STRUCTURED_INSTRUCTIONS,
        )

    if pdf_page:
        def validate(body):
            return {"markdown": completion_content(body, "PDF 页面识别", max_chars=200_000,
                                                   allow_missing_finish=True).strip()}
        result = request_pdf_vision(
            provider, payload, post=post_chat_completion, validate=validate,
            label="PDF 页面识别", stage="page_ocr", page_index=page_index,
            check_cancelled=check_cancelled, report_attempt=report_attempt,
            **({"on_response": on_response} if on_response is not None else {}),
        )
        return result["markdown"]

    timeout = AI_REQUEST_TIMEOUT_SECONDS
    # Chat-completion POSTs are not idempotent: a read timeout can happen after
    # the provider has accepted (and billed) the request.  Do not automatically
    # send the same image two or three times.  The shared transport still
    # retries a connection-establishment failure where no response was read.
    response = post_chat_completion(
        provider,
        payload,
        timeout=timeout,
        check_status=False,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"{provider.provider_label} API 识别失败: HTTP {response.status_code}"
        )

    res_json = response.json()
    if formula_only:
        content = completion_content(res_json, "公式识别", max_chars=MAX_OCR_RESPONSE_CHARS,
                                     allow_missing_finish=True).strip()
        fence = re.fullmatch(r"```(?:latex|tex)?\s*\n(.*?)\n\s*```", content, re.DOTALL | re.IGNORECASE)
        if fence:
            content = fence.group(1).strip()
        for opening, closing in (("$$", "$$"), (r"\[", r"\]"), (r"\(", r"\)"), ("$", "$")):
            if content.startswith(opening) and content.endswith(closing) and len(content) >= len(opening) + len(closing):
                inner = content[len(opening):-len(closing)]
                if opening not in inner and closing not in inner:
                    content = inner.strip()
                break
        if not content:
            raise ValueError("公式识别返回了空内容。")
        return content
    if single_question_layout:
        return completion_content(res_json, "单题图文识别", max_chars=MAX_OCR_RESPONSE_CHARS,
                                  allow_missing_finish=True).strip()
    try:
        choices = res_json.get("choices", [])
        if choices and len(choices) > 0:
            content = choices[0].get("message", {}).get("content", "")
            return content.strip()
        else:
            raise RuntimeError(
                f"{provider.provider_label} 返回的数据中未包含 Choices 结果。"
            )
    except Exception as e:
        raise RuntimeError(
            f"解析 {provider.provider_label} 响应数据失败: {str(e)}"
        )


def extract_tikz_source(ai_message: str) -> str:
    """Extract one complete TikZ environment from a model response."""

    message = str(ai_message or "").strip()
    match = re.search(
        r"\\begin\s*\{\s*tikzpicture\s*\}.*?\\end\s*\{\s*tikzpicture\s*\}",
        message,
        re.DOTALL | re.IGNORECASE,
    )
    if match:
        return match.group(0).strip()

    match_block = re.search(
        r"```(?:(?:latex|tex|tikz)\b)?\s*([\\%].*?)```",
        message,
        re.DOTALL | re.IGNORECASE,
    )
    if match_block:
        code = match_block.group(1).strip()
        if code and "tikzpicture" not in code.lower():
            return f"\\begin{{tikzpicture}}\n{code}\n\\end{{tikzpicture}}"

    raise RuntimeError("绘图模型未返回完整的 tikzpicture 源码。")


def request_tikz_completion(
    provider, content_payload, *, timeout: int = AI_REQUEST_TIMEOUT_SECONDS,
    geometry_context: tuple[str, str] | None = None,
    geometry_reference: bool = False,
) -> str:
    """Send one TikZ model request with the shared reasoning and parser policy."""

    payload = {
        "model": provider.model_name,
        "messages": [{"role": "user", "content": content_payload}],
        "stream": False,
    }
    payload = apply_model_thinking_policy(
        payload,
        provider=provider,
        task="draw",
    )
    response = post_chat_completion(
        provider,
        payload,
        timeout=timeout,
        check_status=False,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"{provider.provider_label} 绘图接口返回 HTTP {response.status_code}"
        )
    ai_message = completion_content(
        response.json(), "绘图模型", max_chars=200_000, allow_missing_finish=True,
    )
    if geometry_context is not None:
        context, instruction = geometry_context
        computed = render_geometry_reply(
            ai_message, context=context, instruction=instruction, has_reference=geometry_reference,
        )
        if computed is not None:
            return computed
    return extract_tikz_source(ai_message)


def draw_tikz_via_high_model(
    image_path: Optional[str],
    prefer_draw: str,
    latex_content: Optional[str] = None,
    *,
    instruction: str = "",
    existing_tikz: str = "",
    require_image_support: bool = False,
) -> Optional[str]:
    """使用指定的高级绘图模型（多模态或纯文本自适应）生成 TikZ 代码。"""
    import base64
    provider = resolve_draw_provider(prefer_draw)
    if not provider.api_key and getattr(provider, 'requires_api_key', True):
        print(
            f"[High Model Draw] 未配置 {provider.credential_label}，降级跳过。"
        )
        return None

    has_reference_image = bool(image_path)
    if has_reference_image and require_image_support and not provider.supports_image_input:
        raise RuntimeError(
            f"当前绘图模型 {provider.model_name} 不支持参考图输入，"
            "请在 API 设置中选择支持图像的 TikZ 绘图模型。"
        )
    use_image_input = has_reference_image and provider.supports_image_input

    if use_image_input:
        # 多模态图文输入模式
        try:
            with open(image_path, "rb") as f:
                encoded_image = base64.b64encode(f.read()).decode("utf-8")
        except Exception as e:
            print(f"[High Model Draw] 读取裁剪小图 Base64 失败: {str(e)}")
            return None

        suffix = Path(image_path).suffix.lower()
        image_media_type = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
        }.get(suffix, "image/png")
        prompt = build_tikz_draw_prompt(
            latex_content,
            multimodal=True,
            instruction=instruction,
            existing_tikz=existing_tikz,
        )

        content_payload = [
            {"type": "text", "text": prompt},
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{image_media_type};base64,{encoded_image}"
                }
            }
        ]
    else:
        # 纯文本推理模式。带有视觉能力的模型也可以在没有参考图时走此分支。
        if not any((latex_content, instruction, existing_tikz)):
            print("[High Model Draw] 绘图模型未获得任何可用输入，跳过。")
            return None

        prompt = build_tikz_draw_prompt(
            latex_content,
            multimodal=False,
            instruction=instruction,
            existing_tikz=existing_tikz,
        )
        content_payload = prompt

    try:
        geometry_context = None
        if not (existing_tikz or "").strip() and ((latex_content or "").strip() or (instruction or "").strip()):
            geometry_context = (latex_content or "", instruction or "")
        return request_tikz_completion(
            provider,
            content_payload,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
            geometry_context=geometry_context,
            geometry_reference=use_image_input,
        )
    except (TikzGeometryError, PDFVisionResponseError):
        # The workbench can show the failing check or output error. OCR keeps the verified crop.
        raise
    except Exception as e:
        print(f"[High Model Draw Error] 大模型请求发生异常: {str(e)}")
    return None





# ----------------- DeepSeek AI Solve API -----------------


# ----------------- Save ENV Settings from UI -----------------



# ----------------- Version & Update Check API -----------------

def parse_version_tuple(v_str: str):
    """Parse version string like 'v2.0.1' or '2.0.1' into integer tuple for comparison."""
    if not v_str:
        return (0, 0, 0)
    cleaned = v_str.strip().lstrip("vV").split("-")[0].split("+")[0]
    parts = []
    for p in cleaned.split("."):
        try:
            parts.append(int(re.sub(r"\D", "", p) or "0"))
        except Exception:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])



# ----------------- TikZ Render & AI Correction API -----------------

def compile_tikz_to_png(tikz_code: str, *, context="", circle_review=None, label_review=None) -> str:
    """
    编译 TikZ 代码为 PNG 并存放在静态资源目录中。
    如果编译成功，返回相对路径（如 /static/uploads/tikz_xxx.png）。
    如果编译失败，抛出 Exception 详细说明原因。
    """
    import shutil
    import uuid
    import subprocess
    import os
    import platform

    # 1. 检查 xelatex
    # macOS 特有处理：如果系统是 macOS 且标准 MacTeX 路径存在，确保其在 PATH 中，防止 GUI/后台进程环境变量丢失
    if platform.system() == "Darwin":
        mactex_bin = "/Library/TeX/texbin"
        if os.path.exists(mactex_bin) and mactex_bin not in os.environ.get("PATH", ""):
            os.environ["PATH"] = os.environ.get("PATH", "") + os.path.pathsep + mactex_bin

    if not shutil.which("xelatex"):
        raise RuntimeError("系统未检测到 'xelatex' 编译器。请确保您的系统已安装 MacTeX/TeX Live 并将其加入 PATH。")

    # 2. 检查 PyMuPDF
    try:
        import pymupdf as fitz
    except ImportError:
        raise RuntimeError("Python 环境中未安装 'pymupdf'，无法将 PDF 转换为图像，请运行 'pip install pymupdf' 安装。")

    # 3. 创建临时文件夹
    temp_dir = os.path.join(UPLOAD_DIR, ".tikz_temp")
    os.makedirs(temp_dir, exist_ok=True)

    unique_id = uuid.uuid4().hex
    tex_path = os.path.join(temp_dir, f"{unique_id}.tex")
    pdf_path = os.path.join(temp_dir, f"{unique_id}.pdf")
    png_path = os.path.join(temp_dir, f"{unique_id}.png")
    aux_path = os.path.join(temp_dir, f"{unique_id}.aux")
    log_path = os.path.join(temp_dir, f"{unique_id}.log")
    requirements = circumcircles(context)
    token = "MBA" + unique_id[:12]
    instrumented = add_anchor_probes(tikz_code, requirements, token)

    # 拼装完整的 TeX 模板
    tex_content = f"""\\documentclass[tikz, border=2mm]{{standalone}}
\\usepackage{{ctex}}
\\usepackage{{amsmath}}
\\usepackage{{amssymb}}
\\usepackage{{tikz}}
\\usepackage{{pgfplots}}
\\pgfplotsset{{compat=1.16}}
\\usetikzlibrary{{patterns}}
\\usetikzlibrary{{calc,positioning,intersections,arrows}}
\\usetikzlibrary{{shapes.geometric,through,decorations.pathmorphing,arrows.meta,quotes,mindmap,shapes.symbols,shapes.arrows,automata,angles,3d,trees,shadows,shapes.callouts,decorations.pathreplacing,decorations.markings}}
\\begin{{document}}
{instrumented or tikz_code}
\\end{{document}}"""

    try:
        # 写入临时 tex 文件
        with open(tex_path, "w", encoding="utf-8") as f:
            f.write(tex_content)

        # 调用 xelatex 编译
        result = subprocess.run(
            [
                "xelatex",
                "-no-shell-escape",
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-file-line-error",
                "-output-directory=.",
                os.path.basename(tex_path),
            ],
            cwd=temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIKZ_COMPILE_TIMEOUT_SECONDS,
            env=build_restricted_tex_environment(temp_dir),
        )

        if result.returncode != 0:
            # 尝试提取编译错误原因
            log_content = ""
            if os.path.exists(log_path):
                try:
                    with open(log_path, "rb") as lf:
                        raw_log = lf.read()
                        try:
                            log_text = raw_log.decode("utf-8")
                        except UnicodeDecodeError:
                            log_text = raw_log.decode("gbk", errors="replace")
                        lines = log_text.splitlines()
                        # 找到包含 ! 的报错行
                        error_lines = [line.strip() for line in lines if line.startswith("!")]
                        if error_lines:
                            log_content = "\n".join(error_lines[:3])
                except Exception:
                    pass
            error_msg = log_content if log_content else "LaTeX 语法错误，编译失败。"
            raise RuntimeError(f"编译错误: {error_msg}")

        if not os.path.exists(pdf_path):
            raise RuntimeError("编译未生成 PDF 文件。")

        # 使用 PyMuPDF 将 PDF 转换成 PNG，并确保异常路径也会关闭文档。
        with fitz.open(pdf_path) as doc:
            if len(doc) == 0:
                raise RuntimeError("生成的 PDF 文件为空。")
            page = doc.load_page(0)
            if instrumented and len(doc) == 1:
                audit = review_compiled_circles(page, result.stdout.decode(errors="replace"), token, requirements)
                if circle_review is not None:
                    circle_review.update(audit)
            elif circle_review is not None and (requirements or wants_circle_review(tikz_code)):
                circle_review.update(status="unverified", message="圆未能与题设中的已知点绑定，请核对预览。")
            if label_review is not None and len(doc) == 1:
                label_review["layout"] = review_compiled_labels(page, tikz_code, suggest=label_review["suggest"])
            pix = page.get_pixmap(dpi=150)
            pix.save(png_path)

        if not os.path.exists(png_path):
            raise RuntimeError("PDF 转换 PNG 失败。")

        # 将最终生成的图片拷贝到 uploads 目录下
        final_filename = f"tikz_{unique_id}.png"
        final_dest = os.path.join(UPLOAD_DIR, final_filename)
        shutil.copy2(png_path, final_dest)

        # 返回相对路径
        return f"/{UPLOAD_DIR_REL}/{final_filename}"

    except subprocess.TimeoutExpired:
        raise RuntimeError(f"编译等待超过 {TIKZ_COMPILE_TIMEOUT_SECONDS} 秒，请检查绘图复杂度、循环或本地 LaTeX 状态。")
    except Exception as e:
        raise RuntimeError(str(e))
    finally:
        # 清理临时文件
        for temp_file in [tex_path, pdf_path, png_path, aux_path, log_path]:
            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except Exception:
                    pass

def compile_tikz_with_label_review(code, *, context="", adjust=False, circle_review=None):
    first = {"suggest": adjust}
    image_path = compile_tikz_to_png(code, context=context, circle_review=circle_review, label_review=first)
    layout = first.get("layout", LabelReview())
    if layout.adjustment:
        second = {"suggest": False}
        updated_circles = {} if circle_review is not None else None
        try:
            updated_path = compile_tikz_to_png(layout.adjustment, context=context,
                                               circle_review=updated_circles, label_review=second)
        except RuntimeError:
            return TikzPreview(image_path, code, layout.collisions)
        verified = second.get("layout")
        if verified is not None and not verified.collisions:
            (Path(UPLOAD_DIR) / Path(image_path).name).unlink(missing_ok=True)
            if circle_review is not None:
                circle_review.clear()
                circle_review.update(updated_circles)
            return TikzPreview(updated_path, layout.adjustment)
        (Path(UPLOAD_DIR) / Path(updated_path).name).unlink(missing_ok=True)
    return TikzPreview(image_path, code, layout.collisions)







# ----------------- Questions Management API -----------------

def curriculum_filter_expression(
    compulsory=None, chapter=None, knowledge=None, *,
    version_code=None,
):
    """Match a location through the primary label or any additional path."""

    fields = {"compulsory": compulsory, "chapter": chapter, "knowledge": knowledge}
    fields = {field: value for field, value in fields.items() if value}
    if not fields:
        return None
    primary = and_(
        *(getattr(Question, f"category_{field}") == value for field, value in fields.items())
    )
    version_filter = (
        [QuestionCurriculum.version_code == version_code] if version_code else []
    )
    related = Question.curriculum_mappings.any(and_(
        *version_filter,
        QuestionCurriculum.sub_knowledge_rows.any(and_(
            *(getattr(QuestionSubKnowledge, field) == value for field, value in fields.items())
        )),
    ))
    return or_(primary, related)


def apply_curriculum_filters(query, compulsory=None, chapter=None, knowledge=None, *,
                             include_sub_knowledge=None, sub_knowledge=None,
                             sub_knowledge_mode="any", version_code=None):
    """Apply primary-or-additional location filters and exact path filters.

    ``include_sub_knowledge`` is retained for older API callers but no longer
    suppresses additional paths: every location filter searches both labels.
    """

    expression = curriculum_filter_expression(
        compulsory, chapter, knowledge, version_code=version_code,
    )
    if expression is not None:
        query = query.filter(expression)
    if sub_knowledge_mode not in {"any", "all"}:
        raise HTTPException(status_code=400, detail="细分知识点筛选模式必须是 any 或 all")
    paths = normalize_sub_knowledge(sub_knowledge if sub_knowledge is not None else [])
    if paths:
        version_filter = (
            [QuestionCurriculum.version_code == version_code] if version_code else []
        )
        path_expressions = [
            Question.curriculum_mappings.any(and_(
                *version_filter,
                QuestionCurriculum.sub_knowledge_rows.any(and_(
                    QuestionSubKnowledge.compulsory == path["compulsory"],
                    QuestionSubKnowledge.chapter == path["chapter"],
                    QuestionSubKnowledge.knowledge == path["knowledge"],
                )),
            ))
            for path in paths
        ]
        query = query.filter(
            and_(*path_expressions) if sub_knowledge_mode == "all"
            else or_(*path_expressions)
        )
    return query


def normalize_course_sub_knowledge(course_tree, value, *, strict=False):
    """Validate complete additional paths and drop the primary duplicate."""

    paths = normalize_sub_knowledge(value if value is not None else [])
    validated = []
    for path in paths:
        compulsory, chapter, knowledge = validate_question_location(
            course_tree,
            path["compulsory"],
            path["chapter"],
            path["knowledge"],
            field_prefix="附加章节",
            strict=strict,
        )
        if compulsory and chapter:
            validated.append({
                "compulsory": compulsory,
                "chapter": chapter,
                "knowledge": knowledge,
            })
    return normalize_sub_knowledge(validated)


def require_expected_curriculum_version(expected_version_code):
    if expected_version_code is not None:
        expected = str(expected_version_code).strip().upper()
        if expected != get_active_version_code():
            raise HTTPException(status_code=409, detail="教材版本已切换，请重新载入分类后保存")


def resolve_course_curriculum(course, curriculum_id=None):
    """Resolve the curriculum used by one course-scoped request."""

    try:
        return question_curriculum_id(
            course, curriculum_id, math_version=get_active_version_code(),
        )
    except CourseCurriculumError as exc:
        message = str(exc)
        status = 409 if ("尚未核验" in message or "尚未开放" in message) else 400
        raise HTTPException(status_code=status, detail=message) from exc


def course_curriculum_tree(course, curriculum_id=None):
    """Return the selected course tree for listing, filtering and prompts."""

    resolved = resolve_course_curriculum(course, curriculum_id)
    if course["subject"] == "math":
        # Mathematics keeps the user's active, editable textbook tree.  The
        # bundled resource is only the factory default and must not override
        # custom metadata the teacher is currently working in.
        return resolved, copy.deepcopy(get_current_curriculum())
    try:
        return resolved, course_curriculum_tree_data(course, resolved)
    except CourseCurriculumError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def import_curriculum_tree(course, requested_curriculum_id, resolved_curriculum_id):
    """Tree used by source/PDF/Word parsing.

    A caller may explicitly request another bundled mathematics textbook; the
    ordinary course scope still follows the teacher's active editable copy.
    """

    if course["subject"] == "math" and requested_curriculum_id not in (None, ""):
        return course_curriculum_tree_data(course, resolved_curriculum_id)
    return course_curriculum_tree(course, resolved_curriculum_id)[1]


def require_course_curriculum_version(expected_version_code, course, curriculum_id=None):
    """Pin writes to the course curriculum the client actually rendered."""

    if course["subject"] == "math":
        # Keep the legacy math lock path: callers and concurrency tests depend
        # on this check running while the metadata save lock is held.
        require_expected_curriculum_version(expected_version_code)
        resolved = resolve_course_curriculum(course, curriculum_id)
        if (expected_version_code is not None
                and str(expected_version_code).strip().upper() != resolved):
            raise HTTPException(
                status_code=409,
                detail="教材版本已切换，请重新载入分类后保存",
            )
        return resolved
    resolved = resolve_course_curriculum(course, curriculum_id)
    if expected_version_code is not None:
        expected = str(expected_version_code).strip()
        if expected != resolved:
            raise HTTPException(status_code=409, detail="课程目录已切换，请重新载入分类后保存")
    return resolved


def question_serialization_curriculum(question):
    """Choose the stored curriculum used when serializing one question."""

    course_id = getattr(question, "course_id", None) or "cn_hs_math"
    if course_id == "cn_hs_math":
        return get_active_version_code()
    course = require_question_course(course_id)
    return default_curriculum_id(course)


def require_question_course(course_id=None):
    """Resolve a question's course without implicit physics fallback."""

    try:
        return require_available_course(course_id)
    except CourseNotAvailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseScopeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def serialize_curriculum_write(function):
    """Bind a synchronous question write to one active textbook version."""
    @wraps(function)
    def serialized(*args, **kwargs):
        with _METADATA_SAVE_LOCK:
            return function(*args, **kwargs)
    return serialized












_LIBRARY_TRANSFER_TASKS = None
_LIBRARY_TRANSFER_TASKS_LOCK = threading.Lock()
_LIBRARY_TRANSFER_UPLOAD_ROUTER = create_library_transfer_upload_router(
    lambda: SYSTEM_GENERATED_DIR / "library_transfer_uploads",
)


def _sharing_backup():
    try:
        return create_full_backup(
            database_path=Path(DATABASE_PATH), uploads_dir=Path(UPLOAD_DIR),
            metadata_path=DATA_BACKUP_DIR / "custom_metadata.json",
            output_dir=DATA_BACKUP_DIR / "snapshots", retention=None, allow_missing_uploads=True,
        )
    except Exception as exc:
        raise TransferTaskError("backup", "导入前自动备份失败，尚未导入题目。请检查备份目录、存储空间和现有图片。") from exc


def _sharing_post_commit_export():
    try:
        if IS_TESTING:
            export_database_to_files()
        else:
            DATABASE_EXPORT_QUEUE.request(operation="library_transfer")
    except Exception as exc:
        # A derived export failure must never invite a second append.
        log_transfer_error("post-commit", "import", "database_export", exc)


def _check_library_import_storage(prepared):
    # Do this before the full backup and any destination image/SQL writes.
    # A readonly input image directory is sufficient for export/text-only ZIPs.
    check_database_write_access(Path(DATABASE_PATH))
    if prepared.summary["image_count"]:
        check_directory_access(Path(UPLOAD_DIR), label="题目图片目录（static/uploads）")


def _run_library_import_task(directory, progress, *, confirm_repeat_sha256=None):
    from qsmith.storage.database import SessionLocal

    archive = directory / "input.zip"
    with prepare_library_import(archive, workspace_dir=directory / "prepared", progress=progress) as prepared:
        # The upload, validation and fingerprint preparation hold neither lock.
        # Keep a consistent backup and import under the mutation locks.
        progress("waiting")
        with ASSET_LIFECYCLE_LOCK, _METADATA_SAVE_LOCK:
            _library_transfer_tasks().check_import(
                prepared.archive_sha256, confirm_repeat_sha256, current_task_id=directory.name,
            )
            _check_library_import_storage(prepared)
            import_version = get_active_version_code()
            progress("backup")
            backup_path = _sharing_backup()
            backup_warnings = backup_asset_warnings(backup_path)
            progress("backup", current=1, total=1, result={
                "backup_path": str(backup_path), "active_version_code": import_version,
                "backup_warnings": backup_warnings,
            })
            with SessionLocal() as db:
                result = import_library_zip(
                    db, archive, uploads_dir=Path(UPLOAD_DIR), active_version=import_version,
                    prepared=prepared, progress=progress,
                )
    _sharing_post_commit_export()
    return {"imported_count": result["imported_count"], "image_count": result["image_count"],
            "backup_path": str(backup_path), "active_version_code": import_version,
            "backup_warnings": backup_warnings}


def _run_library_export_task(directory, payload, progress):
    from qsmith.storage.database import SessionLocal

    progress("waiting")
    with ASSET_LIFECYCLE_LOCK, _METADATA_SAVE_LOCK, SessionLocal() as db:
        result = export_library_zip(
            db, directory / "library.zip", uploads_dir=Path(UPLOAD_DIR),
            source_keywords=payload.get("source_keywords", []), question_ids=payload.get("question_ids"),
            active_version=get_active_version_code(), progress=progress,
        )
    return {"question_count": result["question_count"], "image_count": result["image_count"],
            "download_url": f"/api/library-transfer/tasks/{directory.name}/download"}


def _lookup_library_import(archive_sha256):
    from qsmith.storage.database import LibraryImportReceipt, SessionLocal

    with SessionLocal() as db:
        return db.get(LibraryImportReceipt, archive_sha256) is not None


def _library_transfer_tasks():
    global _LIBRARY_TRANSFER_TASKS
    root = SYSTEM_GENERATED_DIR / "library_transfer_tasks"
    with _LIBRARY_TRANSFER_TASKS_LOCK:
        if _LIBRARY_TRANSFER_TASKS is not None and _LIBRARY_TRANSFER_TASKS.root != root:
            # Isolated API tests replace the root without sharing sessions.
            _LIBRARY_TRANSFER_TASKS.close()
            _LIBRARY_TRANSFER_TASKS = None
        if _LIBRARY_TRANSFER_TASKS is None:
            _LIBRARY_TRANSFER_TASKS = LibraryTransferTasks(
                root, run_import=_run_library_import_task, run_export=_run_library_export_task,
                lookup_import=_lookup_library_import,
            )
        return _LIBRARY_TRANSFER_TASKS


def _receive_library_archive(file, archive):
    if Path(file.filename or "").suffix.lower() != ".zip":
        raise HTTPException(status_code=400, detail="请选择本题库导出功能生成的 ZIP 分享包。")
    digest, size = hashlib.sha256(), 0
    with archive.open("xb") as output:
        harden_private_path(archive)
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_LIBRARY_ARCHIVE_BYTES:
                raise HTTPException(status_code=413, detail="题库分享包不能超过 512 MiB，请按来源分批导出。")
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())
    return digest.hexdigest()


def _transfer_task_http_error(exc):
    if isinstance(exc, TransferTaskConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TransferTaskQueueFull):
        return HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "2"})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    log_transfer_error("request", "sharing", "submission", exc)
    error = transfer_error(exc)
    return HTTPException(status_code=500, detail=error["message"])


def _library_import_conflict_response(exc):
    if isinstance(exc, RepeatLibraryImport):
        return JSONResponse(exc.details(), status_code=409, headers={"Cache-Control": "no-store"})
    if isinstance(exc, SynchronousImportInProgress):
        return JSONResponse({"code": "import_in_progress", "detail": str(exc)}, status_code=409,
                            headers={"Cache-Control": "no-store"})
    if exc.active_task_id:
        return JSONResponse(
            {"detail": str(exc), "active_task_id": exc.active_task_id, "code": "active_import"},
            status_code=409, headers={"Cache-Control": "no-store"},
        )
    raise _transfer_task_http_error(exc) from exc


@_LIBRARY_TRANSFER_UPLOAD_ROUTER.post("/api/library-transfer/tasks/import")
def start_library_import_task(
    file: UploadFile = File(...), client_request_id: str = Form(...),
    confirm_repeat_sha256: Optional[str] = Form(None),
):
    try:
        task_id = normalize_transfer_task_id(client_request_id)
        tasks = _library_transfer_tasks()
        with tasks.upload_workspace() as workspace:
            archive = workspace / "upload.zip"
            digest = _receive_library_archive(file, archive)
            result, created = tasks.submit_import(task_id, archive, digest,
                                                  confirm_repeat_sha256=confirm_repeat_sha256, retain_repeat=True)
        return JSONResponse(result, status_code=202 if created else 200, headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except TransferTaskConflict as exc:
        return _library_import_conflict_response(exc)
    except Exception as exc:
        raise _transfer_task_http_error(exc) from exc
    finally:
        try:
            file.file.close()
        except OSError:
            pass












@_LIBRARY_TRANSFER_UPLOAD_ROUTER.post("/api/library-transfer/import")
def import_library_transfer(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    confirm_repeat_sha256: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Validate and append; a previously imported archive needs confirmation."""
    workspace = None
    try:
        transfer_root = SYSTEM_GENERATED_DIR / "library_transfer"
        transfer_root.mkdir(parents=True, exist_ok=True)
        workspace = Path(tempfile.mkdtemp(prefix="import-", dir=transfer_root))
        archive = workspace / "library.zip"
        digest = _receive_library_archive(file, archive)
        tasks = _library_transfer_tasks()
        # Invalid packages must fail before any backup or destination write.
        with tasks.reserve_synchronous_import(digest, confirm_repeat_sha256), \
                prepare_library_import(archive, workspace_dir=workspace) as prepared:
            with ASSET_LIFECYCLE_LOCK, _METADATA_SAVE_LOCK:
                if prepared.archive_sha256 != digest:
                    raise ValueError("分享包在接收后发生变化，请重新选择文件。")
                _check_library_import_storage(prepared)
                import_version = get_active_version_code()
                backup_path = _sharing_backup()
                backup_warnings = backup_asset_warnings(backup_path)
                result = import_library_zip(
                    db, archive, uploads_dir=Path(UPLOAD_DIR), active_version=import_version,
                    prepared=prepared,
                )
        # The module has committed. Follow-up exports cannot turn a successful
        # append into an error that invites an accidental second import.
        schedule_database_export(background_tasks, operation="library_transfer")
        return {
            "status": "success", "imported_count": result["imported_count"],
            "image_count": result["image_count"], "backup_path": str(backup_path),
            "active_version_code": import_version,
            "backup_warnings": backup_warnings,
        }
    except HTTPException:
        raise
    except TransferTaskConflict as exc:
        return _library_import_conflict_response(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        log_transfer_error("synchronous", "import", "importing", exc)
        error = transfer_error(exc)
        raise HTTPException(status_code=500, detail=error["message"]) from exc
    finally:
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)
        try:
            file.file.close()
        except OSError:
            pass


app.include_router(_LIBRARY_TRANSFER_UPLOAD_ROUTER)

app.include_router(create_agent_router(
    database_path=lambda: DATABASE_PATH,
    uploads_dir=lambda: UPLOAD_DIR,
    metadata_path=lambda: Path(METADATA_FILE),
    active_version_code=lambda: get_active_version_code(),
))



def _duplicate_payload_list(value, *, field_name: str, max_items: int = 50):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} 格式无效") from exc
    if not isinstance(value, list):
        raise ValueError(f"{field_name} 必须是数组")
    if len(value) > max_items:
        raise ValueError(f"{field_name} 数量超过 {max_items} 项")
    return value


def _duplicate_input_from_payload(item: dict) -> QuestionDuplicateInput:
    content = normalize_fillin_macro(str(item.get("content") or ""))
    if not content.strip():
        raise ValueError("题干内容不能为空")
    if len(content) > 200_000:
        raise ValueError("单题题干过长")
    answer_markdown = str(item.get("answer_markdown") or "")
    if len(answer_markdown) > 500_000:
        raise ValueError("单题解析过长")
    image_paths = [
        str(path or "").strip()
        for path in _duplicate_payload_list(
            item.get("image_paths"), field_name="image_paths"
        )
        if str(path or "").strip()
    ]
    content_assets = _duplicate_payload_list(
        item.get("content_tikz_assets"),
        field_name="content_tikz_assets",
    )
    answer_assets = _duplicate_payload_list(
        item.get("answer_tikz_assets"),
        field_name="answer_tikz_assets",
    )
    legacy_reference = str(item.get("tikz_reference_image_path") or "").strip()
    hidden_references = {legacy_reference}
    for asset in [*content_assets, *answer_assets]:
        if isinstance(asset, dict):
            hidden_references.add(str(asset.get("reference_image_path") or "").strip())
    hidden_references.discard("")
    evidence_image_paths = [
        path for path in image_paths if path not in hidden_references
    ]
    visible_paths = select_visible_question_images(
        content,
        answer_markdown,
        evidence_image_paths,
        content_assets,
        review=str(item.get("review") or ""),
    )
    return QuestionDuplicateInput(
        content=content,
        answer_markdown=answer_markdown,
        question_type=str(item.get("question_type") or ""),
        visible_image_signatures=build_visible_image_signatures(
            visible_paths,
            uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL,
        ),
        tikz_signatures=build_tikz_signatures(
            content_assets,
            str(item.get("tikz_code") or ""),
        ),
        answer_asset_signatures=(
            build_visible_image_signatures(
                select_answer_images(
                    answer_markdown,
                    evidence_image_paths,
                    answer_assets,
                ),
                uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL,
            )
            + build_tikz_signatures(answer_assets)
        ),
    )


def _prompt_visible_image_paths(question: Question) -> list[str]:
    return select_visible_question_images(
        question.content or "",
        question.answer_markdown or "",
        question.display_image_paths,
        question.content_tikz_assets,
        review=question.review or "",
    )







def normalize_fillin_macro(text: str) -> str:
    """Normalize proven blank lines; preserve literal TeX, subscripts and macros.

    Keep the legacy callable available to internal tools; new math-shell
    handling lives in the shared backend module and never migrates old rows.
    """
    if not text or not isinstance(text, str):
        return text or ""
    spans = []

    def escaped(position):
        previous = position - 1
        while previous >= 0 and text[previous] == "\\":
            previous -= 1
        return (position - previous - 1) % 2 == 1

    def covered(position):
        return any(start <= position < end for start, end, _ in spans)

    def group_end(position):
        stack = ["]" if text[position] == "[" else "}"]
        for index in range(position + 1, len(text)):
            if escaped(index):
                continue
            char = text[index]
            if char in "[{":
                stack.append("]" if char == "[" else "}")
            elif char in "]}":
                if char != stack[-1]:
                    return len(text)
                stack.pop()
                if not stack:
                    return index + 1
        return len(text)

    # Code/HTML literals, links, URLs and asset paths cannot supply blank lines.
    literal = re.compile(
        r"<(?P<literal_tag>code|pre|qsmith-math)\b[^>]*>[\s\S]*?</(?P=literal_tag)\s*>|<!--[\s\S]*?(?:-->|\Z)|"
        r"!?\[[^\]\n]*\]\([^\n)]*\)|(?:https?|ftp)://[^\s<>\"']+|"
        r"</?[A-Za-z][A-Za-z0-9:_-]*(?:\s+[^<>]*|/?)>", re.IGNORECASE)
    spans.extend((m.start(), m.end(), None) for m in literal.finditer(text))
    cursor = 0
    while match := re.search(r"`+|(?m:^[ \t]{0,3}~{3,})", text[cursor:]):
        start, end = cursor + match.start(), cursor + match.end()
        token = match.group().lstrip(" \t")
        if covered(start) or escaped(start):
            cursor = end
            continue
        line_start = text.rfind("\n", 0, start) + 1
        fence = len(token) >= 3 and not text[line_start:start].strip()
        if fence:
            newline = text.find("\n", end)
            body = newline + 1 if newline >= 0 else len(text)
            closing = re.search(r"(?m)^[ \t]{0,3}" + re.escape(token[0]) + "{" + str(len(token)) + r",}[ \t]*(?:\n|\Z)", text[body:])
            end = body + closing.end() if closing else len(text)
        else:
            closing = next((m for m in re.finditer(r"`+", text[end:]) if len(m.group()) == len(token)), None)
            end = end + closing.end() if closing else len(text)
        spans.append((start, end, None))
        cursor = end
    # Conservatively retain Markdown indented code. Lists' own content stays
    # active; four additional columns establish an indented literal block.
    offset, previous_blank, code_start, list_indent = 0, True, None, None
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        leading = re.match(r"[ \t]*", body).group()
        indent = len(leading.expandtabs(4))
        marker = re.match(r"(?:[-+*]|[0-9]{1,9}[.)])[ \t]+", body[len(leading):])
        threshold = list_indent + 4 if list_indent is not None else 4
        if not body.strip():
            previous_blank = True
        elif indent >= threshold and (previous_blank or code_start is not None):
            if code_start is None:
                code_start = offset
            previous_blank = False
        else:
            if code_start is not None:
                spans.append((code_start, offset, None))
                code_start = None
            if marker:
                list_indent = indent + len(marker.group().expandtabs(4))
            elif indent < 4:
                list_indent = None
            previous_blank = False
        offset += len(line)
    if code_start is not None:
        spans.append((code_start, len(text), None))

    environments = re.compile(r"\\begin\s*\{(tikzpicture|verbatim\*?|Verbatim\*?|lstlisting|minted)\}")
    for match in environments.finditer(text):
        if covered(match.start()) or escaped(match.start()):
            continue
        closing = re.search(r"\\end\s*\{" + re.escape(match.group(1)) + r"\}", text[match.end():])
        spans.append((match.start(), match.end() + closing.end() if closing else len(text), None))
    commands = re.compile(r"\\(verb|Verb|lstinline|mintinline|detokenize|texttt|url|path|includegraphics|fillin|underline)(?![A-Za-z])\*?")
    for match in commands.finditer(text):
        if covered(match.start()):
            continue
        name, cursor = match.group(1), match.end()
        while cursor < len(text) and text[cursor] in " \t":
            cursor += 1
        if name in {"verb", "Verb", "lstinline", "mintinline"}:
            if cursor < len(text) and text[cursor] == "[":
                cursor = group_end(cursor)
            if name == "mintinline" and text[cursor:cursor + 1] == "{":
                cursor = group_end(cursor)
            while cursor < len(text) and text[cursor] in " \t":
                cursor += 1
            if cursor < len(text) and not text[cursor].isspace():
                if text[cursor] == "{":
                    end = group_end(cursor)
                else:
                    closing = text.find(text[cursor], cursor + 1)
                    end = closing + 1 if closing >= 0 else len(text)
                spans.append((match.start(), end, None))
            continue
        arguments, end = [], match.end()
        while cursor < len(text) and text[cursor] in "[{":
            stop = group_end(cursor)
            arguments.append((cursor, stop))
            end = stop
            cursor = stop
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
        replacement = None
        if name == "underline" and not escaped(match.start()) and len(arguments) == 1:
            left, right = arguments[0]
            if text[left] == "{" and text[right - 1:right] == "}":
                inner = text[left + 1:right - 1]
                blank = re.fullmatch(r"(?:\s|_|\\_|~|\\(?:quad|qquad|strut)|\\hspace\{[0-9.]+(?:cm|mm|pt|em|ex|in)\})*", inner)
                if blank:
                    replacement = r"\fillin"
        # Preserve explicit fillin parameters/braces and nonblank underline.
        spans.append((match.start(), end, replacement))

    # An underscore inside a real subscript group is not an inferred blank.
    stack = []
    for index, char in enumerate(text):
        if char not in "{}" or escaped(index) or covered(index):
            continue
        if char == "{":
            stack.append((index, index > 0 and text[index - 1] == "_" and not escaped(index - 1)))
        elif stack:
            start, is_subscript = stack.pop()
            if is_subscript:
                spans.append((start + 1, index, None))
    spans.extend((start + 1, len(text), None) for start, is_subscript in stack if is_subscript)

    def normalize_segment(segment, base):
        def blank(match):
            start, end = base + match.start(), base + match.end()
            if escaped(start):
                return match.group()
            left = text[start - 1:start]
            right = text[end:end + 1]
            if re.fullmatch(r"[A-Za-z0-9_\u0370-\u03ff]", left) or re.fullmatch(r"[A-Za-z0-9_\u0370-\u03ff]", right):
                return match.group()
            if match.group().startswith("\\") and len(match.group()) < 6:
                # Single/double escaped glyphs need a declared value slot. This
                # covers the real textbook S_n = \_ without guessing literal _.
                before = text[max(0, start - 24):start].rstrip()
                after = text[end:]
                if not re.search(r"(?:=|为|是|等于|填写)\s*$", before) or not re.match(r"\s*(?:\$|\\[)\]]|[。，,；;.!?！？]|\Z)", after):
                    return match.group()
            return r"\fillin"
        return re.sub(r"(?:\\_)+|_{3,}", blank, segment)

    result, cursor = [], 0
    for start, end, replacement in sorted(spans, key=lambda row: (row[0], -row[1])):
        if start < cursor:
            continue
        result.append(normalize_segment(text[cursor:start], cursor))
        result.append(text[start:end] if replacement is None else replacement)
        cursor = end
    result.append(normalize_segment(text[cursor:], cursor))
    from qsmith.questions.fillin import normalize_fillin_math_wrappers
    from qsmith.questions.fillin_placeholders import normalize_fillin_placeholder_clusters
    return normalize_fillin_placeholder_clusters(normalize_fillin_math_wrappers("".join(result)))


def committed_question_response(
    db: Session,
    db_question: Question,
    question_id: int,
    *,
    operation: str,
) -> dict:
    """Serialize a committed write without ever misreporting it as failed."""

    try:
        db.refresh(db_question)
        seq_map = get_seq_mapping(db, [question_id])
        serialization_version = question_serialization_curriculum(db_question)
        question = db_question.to_dict(serialization_version)
        question["question_references"] = reference_payloads(db, [db_question]).get(question_id, [])
        question["version_code"] = serialization_version
        question["active_version_code"] = serialization_version
        question["curriculum_id"] = serialization_version
        question["seq_num"] = seq_map.get(question_id)
        return {"status": "success", "question": question}
    except Exception as exc:
        # The durable transaction is already complete.  End any failed read
        # transaction and return enough identity for the client to continue;
        # a later list/detail refresh can obtain the full representation.
        try:
            db.rollback()
        except Exception:
            pass
        print(
            f"[Question Write] Post-commit {operation} response degraded "
            f"(type={type(exc).__name__})."
        )
        return {"status": "success", "question": {"id": question_id}}


def prepare_question_assets(
    content: str,
    answer_markdown: str,
    image_paths: str,
    content_tikz_assets: Optional[str],
    tikz_reference_image_path: str,
    answer_tikz_assets: str,
    tikz_code: str = "",
    *,
    review: str = "",
    promotion_log: list[tuple[Path, Path]],
    path_map: dict[str, str] | None = None,
) -> tuple[
    str,
    str,
    list[str],
    str,
    str,
    list[dict[str, str]],
    list[dict[str, str]],
]:
    """Promote and validate all visible and AI-only assets in one policy path."""

    parsed_img_paths = json.loads(image_paths) if image_paths else []
    if not isinstance(parsed_img_paths, list):
        raise AssetSecurityError("image_paths 必须是插图路径数组。")
    parsed_img_paths.extend(embedded_question_assets(review))
    parsed_img_paths.extend(structured_question_assets(
        content_tikz_assets, answer_tikz_assets,
        legacy_reference=tikz_reference_image_path,
    ))
    replacements: dict[str, str] = {}
    content, answer_markdown, parsed_img_paths = promote_question_temp_assets(
        content,
        answer_markdown,
        parsed_img_paths,
        promotion_log=promotion_log,
        path_map=replacements,
    )
    if path_map is not None:
        path_map.update(replacements)
    content_tikz_assets = rewrite_structured_asset_paths(content_tikz_assets, replacements)
    answer_tikz_assets = rewrite_structured_asset_paths(answer_tikz_assets, replacements)
    tikz_reference_image_path = replacements.get(tikz_reference_image_path, tikz_reference_image_path)
    parsed_img_paths = normalize_upload_asset_references(
        parsed_img_paths,
        uploads_dir=UPLOAD_DIR,
        url_prefix=UPLOAD_DIR_REL,
    )
    parsed_answer_tikz_assets = normalize_answer_tikz_assets(
        answer_tikz_assets,
        allowed_image_paths=parsed_img_paths,
        uploads_dir=UPLOAD_DIR,
        url_prefix=UPLOAD_DIR_REL,
    )
    if content_tikz_assets is None:
        # Compatibility for clients and existing drafts created before v5.
        parsed_content_tikz_assets: list[dict[str, str]] = []
        parsed_tikz_code = str(tikz_code or "").strip()
        parsed_tikz_reference_image_path = normalize_optional_upload_asset_reference(
            tikz_reference_image_path,
            allowed_image_paths=parsed_img_paths,
            uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL,
        )
    else:
        parsed_content_tikz_assets = normalize_content_tikz_assets(
            content_tikz_assets,
            allowed_image_paths=parsed_img_paths,
            uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL,
        )
        first_content_asset = (
            parsed_content_tikz_assets[0] if parsed_content_tikz_assets else {}
        )
        parsed_tikz_code = str(first_content_asset.get("tikz_code") or "")
        parsed_tikz_reference_image_path = str(
            first_content_asset.get("reference_image_path") or ""
        )
    return (
        content,
        answer_markdown,
        parsed_img_paths,
        parsed_tikz_code,
        parsed_tikz_reference_image_path,
        parsed_content_tikz_assets,
        parsed_answer_tikz_assets,
    )


def build_prepared_question_fingerprint(
    *,
    content: str,
    answer_markdown: str,
    question_type: str,
    image_paths: list[str],
    content_tikz_assets: list[dict[str, str]],
    answer_tikz_assets: list[dict[str, str]],
    tikz_code: str,
    tikz_reference_image_path: str,
    review: str = "",
):
    hidden_references = {str(tikz_reference_image_path or "").strip()}
    for asset in [*content_tikz_assets, *answer_tikz_assets]:
        if isinstance(asset, dict):
            hidden_references.add(str(asset.get("reference_image_path") or "").strip())
    hidden_references.discard("")
    registered_visible_paths = [
        path for path in image_paths if path not in hidden_references
    ]
    visible_paths = select_visible_question_images(
        content,
        answer_markdown,
        registered_visible_paths,
        content_tikz_assets,
        review=review,
    )
    return build_question_fingerprint(
        QuestionDuplicateInput(
            content=content,
            answer_markdown=answer_markdown,
            question_type=question_type,
            visible_image_signatures=build_visible_image_signatures(
                visible_paths,
                uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL,
            ),
            tikz_signatures=build_tikz_signatures(
                content_tikz_assets,
                tikz_code,
            ),
            answer_asset_signatures=(
                build_visible_image_signatures(
                    select_answer_images(
                        answer_markdown,
                        image_paths,
                        answer_tikz_assets,
                    ),
                    uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL,
                )
                + build_tikz_signatures(answer_tikz_assets)
            ),
        )
    )


def duplicate_review_required_response(
    db: Session,
    *,
    fingerprint,
    question_ids: list[int],
    message: str,
    code: str = "duplicate_review_required",
):
    questions = db.query(Question).filter(Question.id.in_(question_ids)).all()
    seq_map = get_seq_mapping(db, question_ids)
    return JSONResponse(
        status_code=409,
        content={
            "status": "error",
            "code": code,
            "message": message,
            "snapshot_hash": fingerprint.content_revision_hash,
            "candidates": [
                {
                    "id": question.id,
                    "seq_num": seq_map.get(question.id),
                    "content": str(question.content or "")[:500],
                    "content_truncated": len(str(question.content or "")) > 500,
                    "source": question.source or "",
                    "question_type": question.question_type or "",
                    "image_paths": _prompt_visible_image_paths(question)[:4],
                }
                for question in questions
            ],
        },
    )











# ----------------- Category Hierarchy Autocomplete API -----------------

# Backward-compatible names; authoritative data lives in JSON resources.
RENJIAO_A_CURRICULUM = load_curriculum("A")
RENJIAO_B_CURRICULUM = load_curriculum("B")
SUJIAO_CURRICULUM = load_curriculum("S")
HUJIAO_CURRICULUM = load_curriculum("H")

METADATA_FILE = str(DATA_BACKUP_DIR / ("custom_metadata_test.json" if IS_TESTING else "custom_metadata.json"))
METADATA_CACHE = {}

def get_current_curriculum():
    return METADATA_CACHE.get("curriculum", RENJIAO_A_CURRICULUM)

def load_or_init_metadata():
    global METADATA_CACHE
    default_metadata = build_default_metadata("A")

    # Ensure backup directory exists
    os.makedirs(os.path.dirname(METADATA_FILE), exist_ok=True)

    if os.path.exists(METADATA_FILE):
        try:
            with open(METADATA_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                # Verify schema
                if isinstance(loaded, dict) and "question_types" in loaded and "difficulties" in loaded and "curriculum" in loaded:
                    # Self-heal metadata file (e.g. add 常规题, update simplified book names)
                    modified = False
                    has_normal = any(d.get("value") == "normal" for d in loaded.get("difficulties", []))
                    if not has_normal:
                        loaded["difficulties"].insert(1, {"value": "normal", "label": "常规题", "color": "text-blue-600 bg-blue-50 border-blue-200"})
                        modified = True

                    curriculum = loaded.get("curriculum", {})
                    mappings = {
                        "选择性必修一": "选修一",
                        "选择性必修二": "选修二",
                        "选择性必修三": "选修三",
                        "必修第一册": "必修一",
                        "必修第二册": "必修二",
                        "必修第三册": "必修三",
                        "必修第四册": "必修四",
                    }
                    new_curriculum = {}
                    for comp, chapters in curriculum.items():
                        mapped_comp = mappings.get(comp, comp)
                        if mapped_comp != comp:
                            modified = True
                        new_curriculum[mapped_comp] = chapters
                    if modified:
                        loaded["curriculum"] = new_curriculum
                        try:
                            write_private_text_atomic(
                                METADATA_FILE,
                                json.dumps(loaded, ensure_ascii=False, indent=2),
                            )
                            print(f"[Metadata Self-Heal] Upgraded {METADATA_FILE} with simplified book names and normal difficulty.")
                        except Exception as e:
                            print(f"[Metadata Self-Heal Error] Failed to write updated metadata: {e}")

                    METADATA_CACHE = loaded
                    print(f"[Metadata] Loaded custom metadata from {METADATA_FILE}")
                    return
        except Exception as e:
            print(f"[Metadata Warning] Error loading {METADATA_FILE}: {e}. Overwriting with default.")

    # Self-heal / initialize
    try:
        write_private_text_atomic(
            METADATA_FILE,
            json.dumps(default_metadata, ensure_ascii=False, indent=2),
        )
        print(f"[Metadata] Initialized default metadata at {METADATA_FILE}")
    except Exception as e:
        print(f"[Metadata Error] Could not write default metadata: {e}")

    METADATA_CACHE = default_metadata

# Load metadata on startup
load_or_init_metadata()

def get_active_version_code() -> str:
    return detect_curriculum_version(METADATA_CACHE)





def route_chapter(comp: str, chap: str, know: str, target: str, *, target_curriculum=None,
                  routing_index=None, point_codes=()) -> tuple[str, str, str]:
    """Route only through exact directories and verified shared point paths."""
    if routing_index is None:
        if target_curriculum is None:
            if target == get_active_version_code():
                target_curriculum = METADATA_CACHE.get("curriculum", {})
            else:
                try:
                    target_curriculum = load_curriculum(target)
                except ValueError:
                    return "", "", ""
        routing_index = build_curriculum_routing_index(
            [], get_active_version_code(), target, target_curriculum,
        )
    return route_curriculum_location(comp, chap, know, routing_index, point_codes=point_codes)



def _save_metadata_config(payload: dict, background_tasks: BackgroundTasks, db: Session):
    global METADATA_CACHE
    # Validation
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求 Payload 格式错误")

    for field in ["question_types", "difficulties", "curriculum"]:
        if field not in payload:
            raise HTTPException(status_code=400, detail=f"元数据配置缺少核心字段: '{field}'")

    # Simple validate question_types and difficulties lists
    if not isinstance(payload["question_types"], list) or not isinstance(payload["difficulties"], list):
        raise HTTPException(status_code=400, detail="question_types 或 difficulties 必须是数组列表")

    if not isinstance(payload["curriculum"], dict):
        raise HTTPException(status_code=400, detail="curriculum 必须是字典对象")

    try:
        target_version = detect_curriculum_version(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Newly saved customizations retain their identity even after chapter
    # titles are edited.  Existing files without it remain readable as before.
    payload = {**payload, "curriculum_version": target_version}

    old_metadata = METADATA_CACHE
    metadata_path = Path(METADATA_FILE)
    old_file_contents = (
        metadata_path.read_text(encoding="utf-8") if metadata_path.exists() else None
    )
    file_replaced = False
    transaction_committed = False
    switch_summary = None

    # Update the curriculum mirror and metadata as one compensated operation.
    try:
        source_version = get_active_version_code()
        # Incremental migration if curriculum version shifts
        if source_version != target_version:
            # Read only classification columns and batch all related evidence.
            # Loading every full question or querying mirrors per row makes a
            # first switch unnecessarily expensive for a large local library.
            locations = db.query(Question.id, Question.category_compulsory,
                                 Question.category_chapter, Question.category_knowledge).all()
            mirrors = {(row.question_id, row.version_code): row
                       for row in db.query(QuestionCurriculum).filter(
                           QuestionCurriculum.version_code.in_((source_version, target_version))).all()}
            missing_ids = {row.id for row in locations if (row.id, target_version) not in mirrors}
            codes_by_question = {}
            if missing_ids:
                for question_id, point_code in db.query(
                        QuestionKnowledgePoint.question_id, QuestionKnowledgePoint.point_code).filter(
                            QuestionKnowledgePoint.role == "main").all():
                    if question_id in missing_ids:
                        codes_by_question.setdefault(question_id, []).append(point_code)
                catalog_paths = [{"point_code": row.point_code, **row.to_dict()}
                                 for row in db.query(KnowledgePointCurriculum).filter(
                                     KnowledgePointCurriculum.version_code.in_((source_version, target_version))).all()]
                from qsmith.curriculum.knowledge_points import get_curriculum_ancestors
                routing_index = build_curriculum_routing_index(
                    catalog_paths, source_version, target_version, payload["curriculum"],
                    target_ancestors=get_curriculum_ancestors(target_version),
                )
            switch_summary = {"source_version": source_version, "target_version": target_version,
                              "restored_existing": len(locations) - len(missing_ids),
                              "created": 0, "section": 0, "chapter": 0, "unclassified": 0,
                              "preserved_source_mirrors": 0}
            source_snapshots = []
            for question in locations:
                source_map = mirrors.get((question.id, source_version))
                if source_map is None:
                    # A legacy main-table position is genuine source evidence;
                    # freeze it before leaving so a later return is lossless.
                    source_location = (question.category_compulsory, question.category_chapter, question.category_knowledge)
                    source_snapshots.append({"question_id": question.id, "version_code": source_version,
                                             **dict(zip(("compulsory", "chapter", "knowledge"), source_location))})
                    switch_summary["preserved_source_mirrors"] += 1
                else:
                    source_location = (source_map.compulsory, source_map.chapter, source_map.knowledge)
                if question.id not in missing_ids:
                    continue  # Existing empty or historical positions are user data.
                new_comp, new_chap, new_know = route_chapter(
                    *source_location, target_version,
                    routing_index=routing_index, point_codes=codes_by_question.get(question.id, ()),
                )
                db.add(QuestionCurriculum(question_id=question.id, version_code=target_version,
                                         compulsory=new_comp, chapter=new_chap, knowledge=new_know))
                switch_summary["created"] += 1
                switch_summary["section" if new_know else "chapter" if new_chap else "unclassified"] += 1
            if source_snapshots:
                # Core INSERT keeps explicit historical NULL values; ORM
                # defaults would otherwise turn those original values into "".
                db.execute(QuestionCurriculum.__table__.insert(), source_snapshots)
        # Batch update main questions table categories with target version values
        from sqlalchemy import text
        db.flush()
        db.execute(text("""
            UPDATE questions
            SET category_compulsory = (SELECT compulsory FROM question_curriculums WHERE question_id = questions.id AND version_code = :v),
                category_chapter = (SELECT chapter FROM question_curriculums WHERE question_id = questions.id AND version_code = :v),
                category_knowledge = (SELECT knowledge FROM question_curriculums WHERE question_id = questions.id AND version_code = :v)
            WHERE EXISTS (SELECT 1 FROM question_curriculums WHERE question_id = questions.id AND version_code = :v)
        """), {"v": target_version})

        write_private_text_atomic(
            metadata_path,
            json.dumps(payload, ensure_ascii=False, indent=2),
        )
        file_replaced = True
        db.commit()
        transaction_committed = True
    except Exception as e:
        db.rollback()
        if not transaction_committed:
            METADATA_CACHE = old_metadata
        if file_replaced and not transaction_committed:
            try:
                if old_file_contents is None:
                    metadata_path.unlink(missing_ok=True)
                else:
                    write_private_text_atomic(metadata_path, old_file_contents)
            except OSError as restore_error:
                print(
                    "[Metadata] Failed to restore metadata after DB rollback "
                    f"(type={type(restore_error).__name__})."
                )
        raise HTTPException(status_code=500, detail=f"保存元数据失败: {str(e)}")

    # Everything below is post-commit and must not change the successful save
    # into an error response or compensate already-durable database changes.
    METADATA_CACHE = payload
    print(
        f"[Metadata] Saved new custom metadata to {METADATA_FILE} "
        f"(Detected version: {target_version})"
    )
    schedule_database_export(background_tasks, operation="save_metadata")
    return {"status": "success", "message": "元数据配置保存成功！",
            "curriculum_version": target_version, "classification_switch": switch_summary}

# ----------------- DB Statistics API -----------------



# ----------------- AI Auto-Classification API -----------------


# ----------------- LaTeX Batch Paper Import APIs -----------------







def is_physics_annotation_course(course_id):
    """Return True only for the two registered physics annotation catalogs."""
    from qsmith.ai.physics_annotation import COURSE_CODE_PREFIXES
    return isinstance(course_id, str) and course_id in COURSE_CODE_PREFIXES


def classification_image_evidence_status(input_context):
    """Derive image delivery from the classifier's factual input context."""
    if not isinstance(input_context, dict):
        return "uncertain"
    referenced = input_context.get("referenced_image_count")
    visible = input_context.get("visible_image_count")
    if not isinstance(referenced, int) or not isinstance(visible, int):
        return "uncertain"
    if referenced <= 0:
        return "not_required"
    if visible >= referenced:
        return "provided"
    if visible <= 0:
        return "missing"
    return "uncertain"


def parse_image_evidence_status(source):
    """Paper splitting is text-only; referenced figures are never sent as pixels."""
    if not isinstance(source, str):
        return "uncertain"
    if re.search(r"\\includegraphics", source) or markdown_image_references(source):
        return "missing"
    return "not_required"


def question_image_evidence_status(question):
    """Return image evidence for one parsed question, not the whole source."""
    if not isinstance(question, dict):
        return "uncertain"
    for key in ("image_paths", "referenced_images"):
        value = question.get(key)
        if isinstance(value, list) and value:
            return "missing"
        if isinstance(value, str) and value.strip() not in {"", "[]", "null", "None"}:
            return "missing"
    for key in ("content", "answer_markdown", "review_markdown", "review"):
        if parse_image_evidence_status(question.get(key, "")) == "missing":
            return "missing"
    return "not_required"


def normalize_physics_question_annotation(question, *, course_id, catalog_semantics, image_evidence_status):
    """Attach a conservatively normalized physics annotation to one question."""
    def text(key):
        value = question.get(key)
        return value if isinstance(value, str) else ""
    normalized = normalize_physics_annotation(
        question,
        course_id=course_id,
        catalog_semantics=catalog_semantics,
        content=text("content"),
        answer_markdown=text("answer_markdown"),
        review_markdown=text("review_markdown") or text("review"),
        image_evidence_status=image_evidence_status,
    )
    def persistence_source(source):
        # The annotation service persists the source-text column as ``review``.
        return "review" if source == "review_markdown" else source
    for point in normalized["knowledge_points"]:
        point["evidence_source"] = persistence_source(point["evidence_source"])
    for facet in normalized["facets"]:
        facet["evidence_source"] = persistence_source(facet["evidence_source"])
    question["knowledge_points"] = normalized["knowledge_points"]
    question["facets"] = normalized["facets"]
    question["annotation_diagnostics"] = normalized["diagnostics"]
    question["annotation_state"] = normalized["state"]
    return normalized



def parse_paper_text_internal(
    latex_content: str,
    generate_answers_bool: bool,
    *,
    diagnostics: dict | None = None,
    preserve_source_answers: bool = False,
    pdf_retry: bool = False,
    pdf_max_attempts: int = 2,
    check_cancelled=lambda: None,
    report_attempt=lambda _event: None,
    connection_retry: bool = True,
    model_config: str = "",
    course_id: str | None = None,
    curriculum_id: str | None = None,
    extra_system_rules: str = "",
) -> list:
    """内部通用函数：调用选定的 LLM 接口，将 LaTeX 试卷内容解析拆分为结构化 JSON 卡片"""
    check_cancelled()
    parse_model = model_config or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
    provider = resolve_text_provider(parse_model)
    api_key = provider.api_key
    api_base = provider.api_base
    model_name = provider.model_name
    provider_name = provider.provider_label

    if not api_key and getattr(provider, 'requires_api_key', True):
        raise ValueError(f"未配置对应的 API Key ({provider.credential_label})，无法智能拆解试卷！请在工作台右上角设置面板进行配置。")

    course = require_question_course(course_id) if course_id else None
    physics_annotation = False
    catalog_semantics = {}
    image_evidence_status = "not_required"
    if course and course["subject"] == "physics":
        resolved_curriculum = resolve_course_curriculum(course, curriculum_id)
        _, curriculum = course_curriculum_tree(course, resolved_curriculum)
        knowledge_catalog = []
        exam = course_curriculum_catalog(course, resolved_curriculum)["exam"]
        system_instructions = build_pdf_parse_system_prompt(
            curriculum, generate_answers_bool, [],
            subject="physics", exam=exam,
            annotation_enabled=is_physics_annotation_course(course["id"]),
        )
        if is_physics_annotation_course(course["id"]):
            physics_annotation = True
            knowledge_catalog = copy.deepcopy(load_ai_knowledge_catalog(course_id=course["id"]))
            catalog_semantics = get_catalog_semantics(course_id=course["id"])
            image_evidence_status = parse_image_evidence_status(latex_content)
            system_instructions += build_physics_annotation_prompt(
                course_id=course["id"],
                catalog_semantics=catalog_semantics,
                image_evidence_status=image_evidence_status,
            )
    else:
        if course:
            resolved_curriculum = resolve_course_curriculum(course, curriculum_id)
            curriculum = import_curriculum_tree(
                course, curriculum_id, resolved_curriculum,
            )
        else:
            curriculum = copy.deepcopy(get_current_curriculum())
        knowledge_catalog = copy.deepcopy(load_ai_knowledge_catalog())
        system_instructions = build_pdf_parse_system_prompt(
            curriculum, generate_answers_bool, knowledge_catalog
        )
    if extra_system_rules:
        system_instructions = system_instructions.rstrip() + "\n" + extra_system_rules.strip() + "\n"

    max_output_tokens = PDF_VISION_MAX_OUTPUT_TOKENS

    data = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": latex_content}
        ],
        "response_format": {
            "type": "json_object"
        },
        "temperature": 0.2,
        "max_tokens": max_output_tokens
    }

    data = apply_model_thinking_policy(
        data,
        provider=provider,
        task="parse",
    )

    if pdf_retry:
        parsed_questions = request_pdf_paper_completion(
            provider, data, post=post_chat_completion,
            raw_markdown="" if preserve_source_answers else latex_content,
            diagnostics=diagnostics, max_attempts=pdf_max_attempts,
            check_cancelled=check_cancelled, report_attempt=report_attempt,
        )
    else:
        check_cancelled()
        transport_kwargs = ({"retry_connection": False, "allow_redirects": False}
                            if not connection_retry else {})
        response = post_chat_completion(
            provider,
            data,
            timeout=PAPER_SPLIT_TIMEOUT_SECONDS,
            provider_name=provider_name,
            **transport_kwargs,
        )
        check_cancelled()
        parsed_questions = parse_paper_completion(
            response.json(),
            raw_markdown="" if preserve_source_answers else latex_content,
            diagnostics=diagnostics,
        )
    for question in parsed_questions:
        if physics_annotation:
            continue
        bind_ai_knowledge_catalog(question, knowledge_catalog)
    if preserve_source_answers:
        validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)
        if physics_annotation:
            for question in parsed_questions:
                normalize_physics_question_annotation(
                    question,
                    course_id=course["id"],
                    catalog_semantics=catalog_semantics,
                    image_evidence_status=question_image_evidence_status(question),
                )
        if course and course["subject"] == "physics" and not physics_annotation:
            for question in parsed_questions:
                question["knowledge_points"] = []
                question.pop("facets", None)
                question.pop("annotation_diagnostics", None)
                question.pop("annotation_state", None)
        # Compare the original response before answer filtering or formula edits.
        return parsed_questions

    validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)
    if course and course["subject"] == "physics" and not physics_annotation:
        for question in parsed_questions:
            question["knowledge_points"] = []
            question.pop("facets", None)
            question.pop("annotation_diagnostics", None)
            question.pop("annotation_state", None)

    # 强制进行静默净化：若未勾选自动生成答案，则对于没有带有 [EXTRACTED_ORIGINAL] 的解析和解答，将其强行抹平为空。
    for q in parsed_questions:
        ans = q.get("answer_markdown", "")
        if not ans:
            q["answer_markdown"] = ""
        elif not generate_answers_bool:
            if "[EXTRACTED_ORIGINAL]" in ans:
                q["answer_markdown"] = ans.replace("[EXTRACTED_ORIGINAL]", "").strip()
            else:
                q["answer_markdown"] = ""
        else:
            q["answer_markdown"] = ans.replace("[EXTRACTED_ORIGINAL]", "").strip()

        for field in ("content", "answer_markdown"):
            value = q.get(field, "")
            if isinstance(value, str) and value:
                q[field] = normalize_question_math_markdown(value)

    if physics_annotation:
        for question in parsed_questions:
            normalize_physics_question_annotation(
                question,
                course_id=course["id"],
                catalog_semantics=catalog_semantics,
                image_evidence_status=question_image_evidence_status(question),
            )

    return parsed_questions


def validate_import_knowledge(questions: list[dict], curriculum: dict, *, diagnostics=None) -> None:
    """Preserve imported source bodies while flagging uncertain placement."""
    normalize_import_classifications(questions, curriculum, diagnostics)






# ----------------- Storage Promotion Engine -----------------

@serialize_asset_lifecycle
def rollback_question_asset_promotions(promotions: list[tuple[Path, Path]]) -> None:
    """Best-effort compensation when a DB transaction rejects promoted files."""

    for source, destination in reversed(promotions):
        try:
            # Only newly created copies are logged. Reused permanent files
            # can belong to another committed question and are never removed.
            if destination.is_file() and source.is_file():
                destination.unlink()
        except OSError as exc:
            print(f"[Storage Rollback] Failed to restore a promoted asset: {type(exc).__name__}")


def _referenced_question_assets(db: Session) -> set[Path]:
    """Resolve every stored question image reference with one database query."""

    resolved_references: set[Path] = set()
    rows = db.query(
        Question._image_paths,
        Question.content,
        Question.answer_markdown,
        Question.review,
        Question._content_tikz_assets,
        Question._answer_tikz_assets,
        Question.tikz_reference_image_path,
    ).yield_per(250)
    for raw_paths, content, answer_markdown, review, content_assets, answer_assets, legacy_reference in rows:
        references = []
        try:
            parsed = json.loads(raw_paths or "[]")
            if not isinstance(parsed, list):
                raise ValueError("题目图片清单不是数组，已停止清理")
            references.extend(parsed)
            references.extend(structured_question_assets(
                content_assets, answer_assets, legacy_reference=legacy_reference,
            ))
        except (TypeError, ValueError) as exc:
            raise ValueError("题目图片记录损坏，已停止清理") from exc
        references.extend(embedded_question_assets(content, answer_markdown, review))
        references.extend(
            re.findall(
                r'/static/(?:uploads|test_uploads)/[a-zA-Z0-9_./-]+',
                f"{content or ''}\n{answer_markdown or ''}",
            )
        )
        for reference in references:
            try:
                resolved = resolve_upload_asset(
                    reference,
                    uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL,
                    require_file=False,
                )
            except AssetSecurityError:
                continue
            resolved_references.add(resolved)
    return resolved_references


@serialize_asset_lifecycle
def delete_unreferenced_question_assets(db: Session, references) -> int:
    """Retain committed-away images recoverably after checking every reference."""

    candidates: set[Path] = set()
    for reference in set(references or []):
        try:
            candidates.add(
                resolve_upload_asset(
                    reference,
                    uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL,
                    require_file=False,
                )
            )
        except AssetSecurityError:
            print("[Storage Cleanup] Skipped an invalid legacy image path.")

    if not candidates:
        return 0
    referenced = _referenced_question_assets(db)
    removed = 0
    for candidate in candidates:
        try:
            if candidate not in referenced:
                relative = candidate.relative_to(Path(UPLOAD_DIR).resolve()).as_posix()
                removed += int(quarantine_asset(
                    f"/{UPLOAD_DIR_REL}/{relative}", uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL, reason="question-reference-removed",
                ))
        except (OSError, AssetLifecycleError):
            print("[Storage Cleanup] Skipped an unavailable legacy image path.")
    return removed


@serialize_asset_lifecycle
def promote_question_temp_assets(
    content: str,
    answer_markdown: str,
    image_paths_list: list,
    *,
    promotion_log: list[tuple[Path, Path]] | None = None,
    path_map: dict[str, str] | None = None,
) -> tuple:
    """Copy temporary images durably, preserving drafts and shared import cards."""
    import shutil

    if not isinstance(image_paths_list, list):
        raise AssetSecurityError("image_paths 必须是插图路径数组。")

    embedded_paths = embedded_question_assets(content, answer_markdown)
    all_references = [value for value in image_paths_list if value] + embedded_paths

    # Validate the complete set before moving anything.  A bad second path must
    # not leave the first path half-promoted.
    canonical_by_input: dict[str, str] = {}
    resolved_by_canonical: dict[str, Path] = {}
    for reference in all_references:
        canonical = normalize_upload_asset_reference(
            reference,
            uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL,
        )
        canonical_by_input[reference] = canonical
        resolved_by_canonical.setdefault(
            canonical,
            resolve_upload_asset(
                canonical,
                uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL,
            ),
        )

    upload_root = Path(UPLOAD_DIR).resolve()
    temp_root = Path(TMP_UPLOAD_DIR).resolve()
    promoted_by_canonical: dict[str, str] = {}
    for canonical, source in resolved_by_canonical.items():
        if source.parent == temp_root:
            destination_url = f"/{UPLOAD_DIR_REL}/{source.name}"
            destination = resolve_upload_asset(
                destination_url,
                uploads_dir=upload_root,
                url_prefix=UPLOAD_DIR_REL,
                require_file=False,
            )
            # A previous card may already have copied this same shared image.
            # Reuse only byte-identical content and never overwrite a collision.
            from qsmith.storage.asset_lifecycle import restore_asset
            restore_asset(destination, uploads_dir=upload_root)
            if destination.exists():
                with source.open("rb") as original, destination.open("rb") as existing:
                    while True:
                        left, right = original.read(1024 * 1024), existing.read(1024 * 1024)
                        if left != right:
                            raise AssetSecurityError("目标插图文件已存在且内容不同，已停止覆盖。")
                        if not left:
                            break
            else:
                # Exclusive creation plus the lifecycle lock makes rollback
                # ownership unambiguous even under concurrent batch imports.
                output = destination.open("xb")
                try:
                    with output, source.open("rb") as original:
                        shutil.copyfileobj(original, output)
                        output.flush()
                        os.fsync(output.fileno())
                except Exception:
                    destination.unlink(missing_ok=True)
                    raise
                if promotion_log is not None:
                    promotion_log.append((source, destination))
            promoted_by_canonical[canonical] = normalize_upload_asset_reference(
                destination_url,
                uploads_dir=upload_root,
                url_prefix=UPLOAD_DIR_REL,
            )
        elif source.is_relative_to(upload_root):
            promoted_by_canonical[canonical] = canonical
        else:  # Defensive; resolve_upload_asset should already make this impossible.
            raise AssetSecurityError("临时插图越出了上传目录。")

    replacements: dict[str, str] = {}
    for original, canonical in canonical_by_input.items():
        promoted = promoted_by_canonical[canonical]
        replacements[original] = promoted
        replacements[canonical] = promoted

    new_content = rewrite_question_asset_paths(content, replacements)
    new_answer = rewrite_question_asset_paths(answer_markdown, replacements)
    if path_map is not None:
        path_map.update({old: new for old, new in replacements.items() if old != new})

    updated_paths: list[str] = []
    for original in image_paths_list:
        if not original:
            continue
        promoted = promoted_by_canonical[canonical_by_input[original]]
        if promoted not in updated_paths:
            updated_paths.append(promoted)

    for embedded in embedded_paths:
        promoted = promoted_by_canonical[canonical_by_input[embedded]]
        if promoted not in updated_paths:
            updated_paths.append(promoted)

    return new_content, new_answer, updated_paths




_WORD_PAGE_RENDER_SCRIPT = r"""
param([string]$Source,[string]$Target)
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
try {
  $word.Visible = $false
  $word.DisplayAlerts = 0
  try { $word.AutomationSecurity = 3 } catch {}
  $doc = $word.Documents.Open($Source, $false, $true, $false)
  try {
    $doc.ExportAsFixedFormat($Target, 17)
  } finally {
    $doc.Close($false)
  }
} finally {
  try { $word.Quit() } catch {}
}
"""


def _find_ms_word():
    configured = str(env_value("QSMITH_WORD_PATH", os.environ, "") or "").strip()
    candidates = [
        configured,
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office16\WINWORD.EXE",
        shutil.which("WINWORD.EXE") or "",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _convert_docx_to_pdf_with_word(content, work):
    """Convert a private DOCX copy to PDF through Microsoft Word."""
    import subprocess

    if _find_ms_word() is None:
        raise ValueError("未找到本地 LibreOffice 或 Microsoft Word，无法渲染原 Word 页面。")
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh") or ""
    if not powershell:
        raise ValueError("未找到 PowerShell，无法调用 Microsoft Word 渲染原页。")
    work = Path(work)
    source = work / "source.docx"
    target = work / "source.pdf"
    script = work / "render.ps1"
    work.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    script.write_text(_WORD_PAGE_RENDER_SCRIPT, encoding="utf-8-sig")
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script), str(source), str(target)],
            cwd=str(work), capture_output=True, timeout=180, **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Microsoft Word 原页转换超时，请稍后重试。") from exc
    if result.returncode != 0 or not target.is_file():
        detail = (result.stderr or result.stdout or b"")[:300]
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        raise ValueError(f"Microsoft Word 原页转换失败：{detail.strip() or '未知错误'}")
    return target


def _render_docx_pages_with_word(content, task_id):
    """Fallback for machines without LibreOffice: Word COM -> PDF -> PNG."""

    work = Path(TMP_UPLOAD_DIR) / f"word_render_{task_id}"
    try:
        target = _convert_docx_to_pdf_with_word(content, work)
        import pymupdf as fitz

        page_images = []
        page_numbers = []
        page_texts = []
        with fitz.open(str(target)) as document:
            for page_number, page in enumerate(document, 1):
                pixmap = page.get_pixmap(matrix=fitz.Matrix(150 / 72, 150 / 72))
                filename = f"word_page_{task_id}_{page_number}.png"
                filepath = Path(TMP_UPLOAD_DIR) / filename
                pixmap.save(str(filepath))
                url = f"/{UPLOAD_DIR_REL}/tmp/{filename}"
                DOCUMENT_TASKS.add_temp_asset(task_id, url)
                page_images.append(url)
                page_numbers.append(page_number)
                page_texts.append(page.get_text("text", sort=True))
        if not page_images:
            raise ValueError("Microsoft Word 未生成可用的原页图片。")
        return page_images, page_numbers, page_texts
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _source_page_text_map(task):
    """Return page_number -> searchable source text when the task retained it."""
    page_numbers = [number for number in (task.get("page_numbers") or [])
                    if type(number) is int and number > 0]
    stored = task.get("source_page_texts")
    if (isinstance(stored, list) and len(stored) == len(page_numbers)):
        return {number: str(text or "") for number, text in zip(page_numbers, stored)}
    evidence = task.get("docx_source_evidence")
    pages = evidence.get("pages") if isinstance(evidence, dict) else None
    if isinstance(pages, list) and pages:
        result = {}
        for page in pages:
            number = page.get("page_number") if isinstance(page, dict) else None
            if type(number) is int and number > 0:
                result[number] = str(page.get("text") or "")
        if result:
            return result
    pdf_pages = task.get("pdf_source_pages")
    if isinstance(pdf_pages, list):
        result = {}
        for page in pdf_pages:
            number = page.get("page_number") if isinstance(page, dict) else None
            if type(number) is int and number > 0:
                result[number] = str(page.get("markdown") or "")
        if result:
            return result
    return {}


def _page_search_key(value):
    import re
    import unicodedata

    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\\[A-Za-z]+(?:\s*\{[^{}]*\})?", " ", text)
    text = re.sub(r"[$`{}_^\\]", " ", text)
    return "".join(char for char in text.lower() if char.isalnum() or "\u4e00" <= char <= "\u9fff")


def _find_source_page_number(task, search_text):
    """Locate one page by the formula's surrounding source text."""
    segments = str(search_text or "").split("\x00")
    query_source = segments[0] + segments[1] if len(segments) > 1 else str(search_text or "")
    query = _page_prose_key(query_source)
    if len(query) < 4:
        query = _page_search_key(query_source)
    formula = _formula_key(segments[2] if len(segments) > 2 else "")
    if len(query) < 4 and len(formula) < 3:
        return None
    texts = _source_page_text_map(task)
    if not texts:
        return None
    query_grams = {query[index:index + 4] for index in range(len(query) - 3)}
    scored = []
    for page_number, text in texts.items():
        page_key = _page_prose_key(text) or _page_search_key(text)
        if not page_key:
            continue
        page_grams = {page_key[index:index + 4] for index in range(len(page_key) - 3)}
        score = len(query_grams & page_grams) / len(query_grams) if query_grams else 0.0
        formula_score = 0.0
        if len(formula) >= 3:
            match = _longest_match(formula, page_key)
            if match:
                formula_score = match.size / len(formula)
        scored.append((score, formula_score, page_number))
    if not scored:
        return None
    best_score = max(item[0] for item in scored)
    if best_score < 0.2:
        # Short prose anchors ("答案由", "得") are common at answer starts;
        # fall back to the formula's own letters/digits when they are unique.
        candidates = [(item[1], item[2]) for item in scored if item[1] >= 0.6]
        if not candidates:
            return None
        candidates.sort(reverse=True)
        if len(candidates) > 1 and candidates[1][0] == candidates[0][0]:
            return None
        return candidates[0][1]
    contenders = [item for item in scored if item[0] >= best_score - 0.02]
    contenders.sort(key=lambda item: (item[1], item[0]), reverse=True)
    if len(contenders) > 1 and contenders[1][0] == contenders[0][0] \
            and contenders[1][1] == contenders[0][1]:
        return None
    return contenders[0][2]


def _page_prose_key(value):
    """Normalize prose while dropping formulas so PDF word search stays literal."""
    import re
    import unicodedata

    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"(?:https?://|/static/|static/|uploads/)\S*", " ", text)
    text = re.sub(r"\$\$.*?\$\$", " ", text, flags=re.S)
    text = re.sub(r"\\\[.*?\\\]", " ", text, flags=re.S)
    text = re.sub(r"\\\(.*?\\\)", " ", text, flags=re.S)
    text = re.sub(r"\$[^$]*\$", " ", text)
    text = re.sub(r"\\[A-Za-z]+", " ", text)
    text = re.sub(r"[`{}_^\\]", " ", text)
    return "".join(char for char in text.lower()
                   if char.isalnum() or "\u4e00" <= char <= "\u9fff")


def _focus_text_parts(value):
    """Split the locator payload into prose before/after plus the formula itself."""
    parts = str(value or "").split("\x00", 1)
    rest = parts[1].split("\x00", 1) if len(parts) > 1 else [""]
    return _page_prose_key(parts[0]), _page_prose_key(rest[0]), _formula_key(rest[1] if len(rest) > 1 else "")


def _formula_key(value):
    """Reduce LaTeX to the plain letters/digits that a rendered page shows."""
    import re
    import unicodedata

    text = unicodedata.normalize("NFKC", str(value or ""))
    greek = {
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "theta": "θ",
        "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ",
        "phi": "φ", "omega": "ω",
    }
    text = re.sub(r"\\(alpha|beta|gamma|delta|theta|lambda|mu|pi|rho|sigma|phi|omega)(?![A-Za-z])",
                  lambda match: greek.get(match.group(1), ""), text)
    text = re.sub(r"\\[A-Za-z]+", "", text)
    text = re.sub(r"[{}$`^_\\]", "", text)
    return "".join(char for char in text.lower()
                   if char.isalnum() or "\u4e00" <= char <= "\u9fff")


def _longest_match(query, page_key):
    from difflib import SequenceMatcher

    if not query or not page_key:
        return None
    return SequenceMatcher(None, query, page_key, autojunk=False).find_longest_match(
        0, len(query), 0, len(page_key))


def _focus_center_index(page_key, before, after):
    """Approximate where the formula sits between its before/after prose."""
    matches = []
    before_match = _longest_match(before, page_key)
    if before_match and before_match.size >= 4:
        matches.append(before_match.b + before_match.size)
    after_match = _longest_match(after, page_key)
    if after_match and after_match.size >= 4:
        matches.append(after_match.b)
    if not matches:
        return None
    return sum(matches) / len(matches)


def _focus_band_bbox(ratio):
    center = max(0.0, min(1.0, float(ratio))) * 1000
    top = max(0.0, center - 100.0)
    bottom = min(1000.0, center + 100.0)
    if bottom - top < 120:
        top = max(0.0, bottom - 120)
        bottom = min(1000.0, top + 120)
    return [90, round(top), 910, round(bottom)]


def _line_focus_bbox(page_text, before, after, formula=""):
    """Locate the visual text line containing the formula inside a Word page."""
    lines = [line for line in str(page_text or "").splitlines() if line.strip()]
    if not lines:
        return None
    line_keys = [_page_prose_key(line) for line in lines]
    line_keys = [key for key in line_keys if key]
    if not line_keys:
        return None
    page_key = ""
    line_ranges = []
    for key in line_keys:
        line_ranges.append((len(page_key), len(page_key) + len(key)))
        page_key += key

    before_match = _longest_match(before, page_key)
    after_match = _longest_match(after, page_key)
    anchor_indices = []
    for match, at_end in ((before_match, True), (after_match, False)):
        if not match or match.size < 4:
            continue
        position = match.b + match.size - 1 if at_end else match.b
        for index, (start, end) in enumerate(line_ranges):
            if start <= position < end:
                anchor_indices.append(index)
                break
    formula_candidates = []
    if len(formula) >= 3:
        for index, key in enumerate(line_keys):
            match = _longest_match(formula, key)
            if match and match.size >= 3:
                formula_candidates.append((index, match.size))
    if formula_candidates:
        if anchor_indices:
            anchor = anchor_indices[0]
            line_index = min(formula_candidates,
                             key=lambda item: (abs(item[0] - anchor), -item[1]))[0]
        else:
            line_index = max(formula_candidates,
                             key=lambda item: (item[1], -abs(item[0] - len(line_keys) / 2)))[0]
    elif anchor_indices:
        line_index = anchor_indices[0]
    else:
        return None

    # Text extracted from a PDF or Word page can collapse into one or two
    # paragraphs. Using the page height divided by that line count would mark
    # the whole page as the target and prevent the crop modal from zooming.
    line_height = min(1000.0 / len(line_keys), 160.0)
    center = (line_index + 0.5) * line_height
    half = max(9.0, line_height * 0.9)
    return [90, round(max(0.0, center - half)), 910, round(min(1000.0, center + half))]


def _page_word_focus_box(page, before, after, formula=""):
    """Return a normalized box around the matched words on one PDF page."""
    tokens = []
    spans = []
    cursor = 0
    for word in page.get_text("words"):
        key = _page_prose_key(word[4])
        if not key:
            continue
        tokens.append(key)
        spans.append((cursor, cursor + len(key), word[:4]))
        cursor += len(key)
    page_key = "".join(tokens)
    center = _focus_center_index(page_key, before, after)
    exact_positions = []
    if len(formula) >= 2:
        cursor = page_key.find(formula)
        while cursor >= 0:
            exact_positions.append(cursor)
            cursor = page_key.find(formula, cursor + 1)
    if exact_positions:
        reference = center if center is not None else exact_positions[0]
        start = min(exact_positions, key=lambda pos: abs(pos + len(formula) / 2 - reference))
        end = start + len(formula)
    elif center is None:
        return None
    else:
        formula_match = _longest_match(formula, page_key) if len(formula) >= 3 else None
        if formula_match and formula_match.size >= 3:
            start = formula_match.b
            end = formula_match.b + formula_match.size
        else:
            before_match = _longest_match(before, page_key)
            after_match = _longest_match(after, page_key)
            start = (before_match.b + before_match.size
                     if before_match and before_match.size >= 4 else center - 12)
            end = (after_match.b
                   if after_match and after_match.size >= 4 else center + 12)
    if end < start:
        start, end = center - 12, center + 12
    if end - start > 160:
        end = start + 160
    boxes = [bbox for begin, stop, bbox in spans if stop > start and begin < end]
    if not boxes:
        boxes = [bbox for begin, stop, bbox in spans
                 if begin - 12 <= center <= stop + 12]
    if not boxes:
        return None
    x0 = min(box[0] for box in boxes)
    y0 = min(box[1] for box in boxes)
    x1 = max(box[2] for box in boxes)
    y1 = max(box[3] for box in boxes)
    pad_x = max(6.0, (x1 - x0) * 0.02)
    pad_y = max(8.0, (y1 - y0) * 0.6)
    width = float(page.rect.width) or 1.0
    height = float(page.rect.height) or 1.0
    return [
        round(max(0.0, x0 - pad_x) / width * 1000),
        round(max(0.0, y0 - pad_y) / height * 1000),
        round(min(width, x1 + pad_x) / width * 1000),
        round(min(height, y1 + pad_y) / height * 1000),
    ]


def _pdf_source_focus_box(task_id, page_number, before, after, formula=""):
    """Find the formula's line box in the original PDF text layer."""
    if DOCUMENT_TASK_STORE is None:
        return None
    try:
        source = DOCUMENT_TASK_STORE.source(task_id)
    except (OSError, KeyError, ValueError):
        return None
    try:
        import pymupdf as fitz

        with fitz.open(stream=source, filetype="pdf") as document:
            if not 1 <= int(page_number) <= len(document):
                return None
            return _page_word_focus_box(document[int(page_number) - 1], before, after, formula)
    except Exception:
        return None


def _word_focus_pdf(content, task_id):
    """Return a reusable private PDF rendering of the Word source."""
    import time

    cache_dir = SYSTEM_GENERATED_DIR / "word-focus-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{task_id}.pdf"
    now = time.time()
    for item in cache_dir.glob("*.pdf"):
        try:
            if now - item.stat().st_mtime > 7 * 86400:
                item.unlink(missing_ok=True)
        except OSError:
            pass
    if target.is_file() and target.stat().st_size > 0:
        return target
    work = cache_dir / f"work_{task_id}_{uuid.uuid4().hex[:8]}"
    try:
        converted = _convert_docx_to_pdf_with_word(content, work)
        shutil.copyfile(converted, target)
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _docx_source_focus_box(task_id, task, page_number, before, after, formula=""):
    """Use the Word-rendered PDF text layer for exact line boxes."""
    if DOCUMENT_TASK_STORE is None:
        return None
    try:
        content = DOCUMENT_TASK_STORE.source(task_id)
    except (OSError, KeyError, ValueError):
        return None
    try:
        import pymupdf as fitz

        pdf_path = _word_focus_pdf(content, task_id)
        with fitz.open(str(pdf_path)) as document:
            if not 1 <= int(page_number) <= len(document):
                return None
            page = document[int(page_number) - 1]
            expected = _page_prose_key((_source_page_text_map(task)).get(int(page_number), ""))
            actual = _page_prose_key(page.get_text("text", sort=True))
            if expected and actual:
                grams = {expected[index:index + 4] for index in range(len(expected) - 3)}
                other = {actual[index:index + 4] for index in range(len(actual) - 3)}
                if grams and len(grams & other) / len(grams) < 0.3:
                    return None
            return _page_word_focus_box(page, before, after, formula)
    except Exception:
        return None


def _find_source_focus(task_id, task, search_text, page_number_hint=None):
    """Return the best page plus a normalized target focus box when possible."""
    page_number = _find_source_page_number(task, search_text)
    if not page_number and type(page_number_hint) is int and page_number_hint > 0:
        page_number = page_number_hint
    if not page_number:
        return None, None
    before, after, formula = _focus_text_parts(search_text)
    if task.get("document_type") == "pdf":
        box = _pdf_source_focus_box(task_id, page_number, before, after, formula)
        if box:
            return page_number, box
    elif task.get("document_type") == "docx" and (
            task.get("source_page_texts") or (type(page_number_hint) is int and page_number_hint > 0)):
        box = _docx_source_focus_box(task_id, task, page_number, before, after, formula)
        if box:
            return page_number, box
    texts = _source_page_text_map(task)
    page_text = texts.get(page_number, "")
    line_box = _line_focus_bbox(page_text, before, after, formula)
    if line_box:
        return page_number, line_box
    page_key = _page_prose_key(page_text)
    center = _focus_center_index(page_key, before, after)
    if center is None or not page_key:
        return page_number, None
    return page_number, _focus_band_bbox(center / len(page_key))


def _ensure_document_page_images(task_id, search_text="", page_number=None):
    """Return source page images for a Word task, rendering them on demand.

    Word imports keep the private DOCX source on disk.  Crop/re-recognition and
    formula review need the original rendered pages, but rendering every import
    up front is wasteful, so the first request renders and caches them.
    """

    try:
        task_id = str(uuid.UUID(str(task_id)))
    except (ValueError, AttributeError) as exc:
        raise ValueError("任务 ID 格式不正确。") from exc
    task = DOCUMENT_TASKS.snapshot(task_id)
    if not task:
        raise ValueError("未找到对应的文档任务。")
    try:
        page_number = int(page_number)
    except (TypeError, ValueError):
        page_number = None
    if page_number is not None and page_number < 1:
        page_number = None
    existing = task.get("page_images") or []
    if existing:
        result = {
            "status": "success",
            "page_images": list(existing),
            "page_numbers": list(task.get("page_numbers") or []),
        }
        if search_text:
            located_page, focus_box = _find_source_focus(task_id, task, search_text, page_number)
            if located_page:
                result["page_number"] = located_page
            if focus_box:
                result["focus_box"] = focus_box
        return result
    if task.get("document_type") != "docx":
        raise ValueError("该任务没有可供裁剪/识别的原页。")
    if DOCUMENT_TASK_STORE is None:
        raise ValueError("当前环境不支持从原 Word 重新渲染页面。")
    try:
        content = DOCUMENT_TASK_STORE.source(task_id)
    except (OSError, KeyError, ValueError) as exc:
        raise ValueError("原 Word 文件已不可用，请重新导入。") from exc

    from qsmith.ingestion.word import doc_convert
    if not doc_convert.is_docx_bytes(content):
        content = doc_convert.convert_doc_bytes_to_docx(
            content, filename=str(task.get("filename") or "source.doc"),
        )

    from qsmith.ingestion.word.docx_source_evidence import prepare_docx_source_evidence

    def register_asset(url):
        DOCUMENT_TASKS.add_temp_asset(task_id, url)

    evidence = prepare_docx_source_evidence(
        content,
        output_dir=Path(TMP_UPLOAD_DIR),
        url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
        task_id=task_id,
        register_asset=register_asset,
        cached_evidence=task.get("docx_source_evidence"),
    )
    if evidence.get("status") == "ready" and evidence.get("page_images"):
        page_images = list(evidence["page_images"])
        page_numbers = list(evidence.get("page_numbers") or [])
        if not DOCUMENT_TASKS.attach_source_pages(
            task_id,
            page_images=page_images,
            page_numbers=page_numbers,
            docx_source_evidence=evidence,
        ):
            raise ValueError("任务记录已过期，无法保存原页。")
        result = {"status": "success", "page_images": page_images, "page_numbers": page_numbers}
        if search_text:
            current = DOCUMENT_TASKS.snapshot(task_id) or task
            located_page, focus_box = _find_source_focus(task_id, current, search_text, page_number)
            if located_page:
                result["page_number"] = located_page
            if focus_box:
                result["focus_box"] = focus_box
        return result

    notes = "；".join(str(note) for note in (evidence.get("notes") or []) if note)
    try:
        page_images, page_numbers, page_texts = _render_docx_pages_with_word(content, task_id)
    except ValueError as exc:
        raise ValueError(f"{notes}；{exc}" if notes else str(exc)) from exc
    if not DOCUMENT_TASKS.attach_source_pages(
        task_id,
        page_images=page_images,
        page_numbers=page_numbers,
        source_page_texts=page_texts,
    ):
        raise ValueError("任务记录已过期，无法保存原页。")
    result = {"status": "success", "page_images": page_images, "page_numbers": page_numbers}
    if search_text:
        current = DOCUMENT_TASKS.snapshot(task_id) or {**task, "page_numbers": page_numbers,
                                                       "source_page_texts": page_texts}
        located_page, focus_box = _find_source_focus(task_id, current, search_text, page_number)
        if located_page:
            result["page_number"] = located_page
        if focus_box:
            result["focus_box"] = focus_box
    return result


def _manual_crop_pdf_impl(payload, project_id=None):
    try:
        import math

        if not isinstance(payload, dict):
            raise ValueError("裁剪参数格式不正确。")
        try:
            task_id = str(uuid.UUID(str(payload.get("task_id", ""))))
        except (ValueError, AttributeError) as exc:
            raise ValueError("任务 ID 格式不正确。") from exc
        task = DOCUMENT_TASKS.snapshot(task_id)
        if project_id:
            metadata = DOCUMENT_PROJECTS.get(project_id)
            task = DOCUMENT_PROJECTS.load_task(project_id)
            task_id = metadata.get("task_id") or project_id
            task = {**task, "document_type":"pdf"}
        if not task or task.get("document_type") not in {"pdf", "docx"}:
            return JSONResponse(
                content={"status": "error", "message": "未找到对应的文档任务！"},
                status_code=404,
            )
        if not project_id and task.get("status") in {"cancelled", "error"}:
            raise ValueError("已取消或失败的文档任务不能再裁剪。")
        page_index = int(payload.get("page_index", 0))
        page_images = task.get("page_images") or []
        selected_numbers = task.get("page_numbers")
        page_ceiling = max(MAX_PDF_TASK_PAGES, len(page_images))
        if page_index < 0 or (
            isinstance(selected_numbers, list) and page_index + 1 not in selected_numbers
        ) or (selected_numbers is None and page_index >= page_ceiling):
            raise ValueError("页码越界。")
        ymin = float(payload.get("ymin", 0))
        xmin = float(payload.get("xmin", 0))
        ymax = float(payload.get("ymax", 0))
        xmax = float(payload.get("xmax", 0))
        coordinates = (ymin, xmin, ymax, xmax)
        if not all(math.isfinite(value) for value in coordinates):
            raise ValueError("裁剪坐标必须是有限数值。")
        if not (
            0 <= ymin < ymax <= 100
            and 0 <= xmin < xmax <= 100
        ):
            raise ValueError("裁剪坐标必须位于 0–100，且框选区域不能为空。")

        img_filename = f"pdf_page_{task_id}_{page_index}.png"
        img_filepath = Path(TMP_UPLOAD_DIR) / img_filename
        if page_images and isinstance(selected_numbers, list) and page_index+1 in selected_numbers:
            local_index = selected_numbers.index(page_index+1)
            if local_index < len(page_images):
                img_filepath = resolve_upload_asset(page_images[local_index], uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL, require_file=False)
        if project_id and task.get("document_type") == "pdf" and not img_filepath.is_file():
            # Regenerate pixels from the saved original PDF, with zero AI calls.
            import pymupdf as fitz
            with fitz.open(stream=DOCUMENT_PROJECTS.load_source(project_id), filetype="pdf") as document:
                if page_index >= len(document):
                    raise ValueError("页码越界。")
                pixmap = document[page_index].get_pixmap(matrix=fitz.Matrix(2, 2))
                img_filepath = Path(TMP_UPLOAD_DIR) / img_filename
                pixmap.save(str(img_filepath))
                DOCUMENT_PROJECTS.register_assets(project_id, [f"/{UPLOAD_DIR_REL}/tmp/{img_filename}"])
        if not img_filepath.is_file() or img_filepath.is_symlink():
            return JSONResponse(
                content={"status": "error", "message": "未找到对应的原页图片！"},
                status_code=404
            )

        with Image.open(img_filepath) as img:
            img.load()
            w, h = img.size

            # Convert percentage to pixels.
            left = max(0, min((xmin / 100.0) * w, w - 1))
            top = max(0, min((ymin / 100.0) * h, h - 1))
            right = max(left + 1, min((xmax / 100.0) * w, w))
            bottom = max(top + 1, min((ymax / 100.0) * h, h))
            cropped = img.crop((left, top, right, bottom))

        crop_filename = f"pdf_crop_{task_id}_{uuid.uuid4().hex[:12]}.png"
        crop_filepath = Path(TMP_UPLOAD_DIR) / crop_filename
        cropped.save(crop_filepath, format="PNG")

        img_url = f"/{UPLOAD_DIR_REL}/tmp/{crop_filename}"
        if project_id:
            DOCUMENT_PROJECTS.register_assets(project_id, [img_url])
            DOCUMENT_TASKS.add_temp_asset(task_id, img_url)
        elif not DOCUMENT_TASKS.add_temp_asset(task_id, img_url):
            crop_filepath.unlink(missing_ok=True)
            raise ValueError("任务记录已过期，无法登记裁剪图片。")
        return {"status": "success", "image_path": img_url}
    except ValueError as e:
        return JSONResponse(
            content={"status": "error", "message": f"手动裁剪失败: {str(e)}"},
            status_code=400,
        )
    except Exception as e:
        return JSONResponse(
            content={"status": "error", "message": f"手动裁剪失败: {str(e)}"},
            status_code=500
        )


def extract_title_from_latex(latex: str) -> str:
    """从 LaTeX 源码中尝试自动提取试卷标题"""
    if not latex:
        return ""
    import re

    def clean_latex(txt: str) -> str:
        # 移除字体大小命令等
        txt = re.sub(r'\\(large|Large|LARGE|huge|Huge|small|bf|bfseries|it|itshape|sf|tt|heiti|kaishu|fangsong|songti)', '', txt)
        # 解包 textbf 等
        txt = re.sub(r'\\text(bf|it|sf|tt)?\s*\{([^}]+)\}', r'\2', txt)
        txt = txt.replace('{', '').replace('}', '').replace('\\\\', '\n').strip()
        lines = [line.strip() for line in txt.split('\n') if line.strip()]
        if lines:
            return lines[0][:60]
        return ""

    # 1. 尝试匹配 \title{...}
    match = re.search(r'\\title\s*\{([^}]+)\}', latex)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned:
            return cleaned

    # 2. 尝试匹配 \chead{...}
    match = re.search(r'\\chead\s*\{([^}]+)\}', latex)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned and "页" not in cleaned and "绝密" not in cleaned:
            return cleaned

    # 3. 尝试匹配 \begin{center} ... \end{center} 头部区域
    top_part = latex[:1500]
    match = re.search(r'\\begin\s*\{center\}([\s\S]*?)\\end\s*\{center\}', top_part)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned:
            return cleaned

    return ""


# ----------------- PDF Import & AI Parsing Backend Logic -----------------

def ocr_pdf_page_image(image_path: str, *, check_cancelled=lambda: None,
                       report_attempt=lambda _event: None, page_index: int = None, on_response=None) -> str:
    """PDF pages share the configured provider's bounded retry budget."""
    check_cancelled()
    prefer_engine = os.getenv("OCR_PREFER_ENGINE", "siliconflow")
    provider = resolve_ocr_provider(prefer_engine)
    if (not provider.api_key and getattr(provider, 'requires_api_key', True)) or not provider.chat_completions_url:
        raise ValueError("PDF 页面识别所用的识图服务未配置，请在系统设置中配置所选平台。")
    return ocr_via_provider(image_path, provider, pdf_page=True, check_cancelled=check_cancelled,
                            report_attempt=report_attempt, page_index=page_index,
                            **({"on_response": on_response} if on_response is not None else {}))


def process_ocr_illustrations(text: str) -> str:
    """(已关闭 AI 自动插图裁剪) 仅进行安全标签清洗，擦除任何潜在的视觉定位标签或 box 坐标标记，返回纯净 OCR 结果"""
    import re
    if not text:
        return text

    # 1. 擦除 Qwen 视觉定位标签: <|box_start|>(ymin,xmin,ymax,xmax)<|box_end|>
    cleaned = re.sub(r"(?i)<\|box_start\|>.*?<\|box_end\|>", "", text)

    # 2. 擦除 ILLUSTRATION_BOX 标签: [ILLUSTRATION_BOX: ymin, xmin, ymax, xmax]
    cleaned = re.sub(r"(?i)\[ILLUSTRATION_BOX:.*?\]", "", cleaned)
    cleaned = re.sub(r"(?i)ILLUSTRATION_BOX\s*[:：\(（\[\s]*[^\]\)\n\r]+[\s\]\)]*", "", cleaned)

    return normalize_table_math_wrappers(cleaned).strip()


_ANSWER_ALIGNMENT_SYSTEM_PROMPT = """
你是试卷答案对齐器。输入包含主试卷的候选题目摘要和一份独立答案文档。
只抄录答案文档中已有的答案并对齐到候选题目，不得解题、补写、改写公式、合并或拆分答案。

只返回 JSON 对象：
{"answers":[{"question_index":0,"source_number":1,"answer_markdown":"...","source_excerpt":"..."}]}

要求：
1. question_index 必须来自候选题目列表，每个 question_index 最多返回一次。
2. source_excerpt 必须逐字连续摘自独立答案文档；answer_markdown 可以去掉外层题号标题，但其余文字、公式和图片必须来自该摘录。
3. 优先按明确且一致的原题号匹配；没有可靠题号时，只在答案内容与题干明显对应且不存在歧义时匹配。
4. 找不到、重复或无法确定归属的题目不要返回，不要生成答案解析。
5. 多小问答案必须作为对应题目的完整答案保留，不能只抄最后一问。
""".strip()


def _extract_pdf_answer_document_text(file_bytes, *, task_id="", pdf_strategy="layout_aware",
                                      whole_page_ocr_dpi=150, check_cancelled=lambda: None,
                                      progress=lambda _message: None):
    import pymupdf as fitz

    if pdf_strategy not in PDF_STRATEGIES:
        pdf_strategy = "layout_aware"
    if whole_page_ocr_dpi not in {150, 300}:
        whole_page_ocr_dpi = 150
    page_indices = []
    inspector_pages = {}
    with fitz.open(stream=file_bytes, filetype="pdf") as document:
        if len(document) == 0:
            raise ValueError("独立答案 PDF 没有有效页面。")
        if len(document) > MAX_PDF_TASK_PAGES:
            raise ValueError(f"独立答案 PDF 超过 {MAX_PDF_TASK_PAGES} 页，请拆分后上传。")
        page_indices = list(range(len(document)))
        if pdf_strategy != "force_ocr":
            inspected = inspect_and_extract_pdf(
                file_bytes, f"answer-{task_id}" if task_id else "answer-document",
                page_indices=page_indices,
            )
            inspector_pages = {
                int(item.get("page_index")): item
                for item in inspected.get("pages", [])
                if item.get("page_index") is not None
            }
        parts = []
        for position, page_index in enumerate(page_indices):
            check_cancelled()
            page = document[page_index]
            page_info = inspector_pages.get(page_index) or {}
            native_text = str(page_info.get("markdown") or "").strip()
            if (pdf_strategy != "force_ocr" and native_text
                    and not page_info.get("needs_ocr")):
                parts.append(native_text)
                progress(f"独立答案 PDF 第 {page_index + 1}/{len(page_indices)} 页已提取原生文字。")
                continue
            progress(f"正在识别独立答案 PDF 第 {page_index + 1}/{len(page_indices)} 页...")
            image_data = page.get_pixmap(dpi=whole_page_ocr_dpi, alpha=False).tobytes("png")
            if len(image_data) > 20 * 1024 * 1024:
                raise ValueError(f"独立答案 PDF 第 {page_index + 1} 页渲染结果过大。")
            image_path = Path(TMP_UPLOAD_DIR) / (
                f"answer_pdf_{task_id or 'sync'}_{page_index}_{uuid.uuid4().hex}.png"
            )
            try:
                image_path.write_bytes(image_data)
                permit = PDF_OCR_CAPACITY.page_slot(
                    len(image_data), check_cancelled=check_cancelled,
                )
                with permit:
                    check_cancelled()
                    recognized = ocr_pdf_page_image(
                        str(image_path), check_cancelled=check_cancelled, page_index=page_index,
                    )
                recognized = process_ocr_illustrations(recognized)
                if not recognized:
                    raise ValueError(f"独立答案 PDF 第 {page_index + 1} 页未识别出文字。")
                parts.append(recognized)
            finally:
                image_path.unlink(missing_ok=True)
    text = "\n\n".join(part for part in parts if part.strip()).strip()
    if not text:
        raise ValueError("未能从独立答案 PDF 中提取出有效文字。")
    return text


def _extract_answer_document_text(file_bytes, filename, *, task_id="", pdf_strategy="layout_aware",
                                  whole_page_ocr_dpi=150, check_cancelled=lambda: None,
                                  register_asset=lambda _path: None,
                                  progress=lambda _message: None):
    lower_name = str(filename or "").lower()
    if lower_name.endswith(".tex"):
        prepared = decode_and_prepare_tex(file_bytes)
        text = str(prepared.get("model_source") or prepared.get("source") or "")
    elif lower_name.endswith(".md"):
        prepared = decode_and_prepare_markdown(file_bytes)
        text = str(prepared.get("model_source") or prepared.get("source") or "")
    elif lower_name.endswith((".docx", ".doc")):
        from qsmith.ingestion.word import doc_convert

        converted = file_bytes
        if not doc_convert.is_docx_bytes(converted):
            progress("正在将独立答案 Word 文档安全转换为 .docx...")
            converted = doc_convert.convert_doc_bytes_to_docx(converted, filename=filename)
            check_cancelled()
        extracted = extract_docx_markdown(
            converted,
            output_dir=TMP_UPLOAD_DIR,
            url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
            asset_prefix=f"word_answer_{task_id or uuid.uuid4().hex}",
        )
        if not extracted.get("success") or not extracted.get("markdown"):
            raise ValueError(extracted.get("error") or "未能从独立答案 Word 文档中提取出文字。")
        for image_path in extracted.get("image_paths", []):
            register_asset(image_path)
        text = str(extracted.get("markdown") or "")
    elif lower_name.endswith(".pdf"):
        text = _extract_pdf_answer_document_text(
            file_bytes, task_id=task_id, pdf_strategy=pdf_strategy,
            whole_page_ocr_dpi=whole_page_ocr_dpi,
            check_cancelled=check_cancelled, progress=progress,
        )
    else:
        raise ValueError("独立答案文档仅支持 .tex、.md、.pdf、.docx 和 .doc。")
    text = text.strip()
    if not text:
        raise ValueError("未能从独立答案文档中提取出有效文字。")
    if len(text) > MAX_ANSWER_DOCUMENT_TEXT:
        raise ValueError(f"独立答案文档提取结果超过 {MAX_ANSWER_DOCUMENT_TEXT} 字符，请拆分后上传。")
    return text


def _answer_question_batches(questions, candidate_indices, *, max_questions=60, max_chars=50_000):
    batch = []
    size = 0
    for index in candidate_indices:
        content = str(questions[index].get("content") or "")[:1_200]
        item_size = len(content) + 160
        if batch and (len(batch) >= max_questions or size + item_size > max_chars):
            yield batch
            batch = []
            size = 0
        batch.append({
            "question_index": index,
            "source_number": questions[index].get("source_number"),
            "content": content,
        })
        size += item_size
    if batch:
        yield batch


def _request_answer_alignment(provider, model_name, provider_name, question_rows, answer_text,
                              *, task_id="", check_cancelled=lambda: None):
    user_content = json.dumps({
        "questions": question_rows,
        "answer_document": answer_text,
    }, ensure_ascii=False, separators=(",", ":"))
    data = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": _ANSWER_ALIGNMENT_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": PDF_VISION_MAX_OUTPUT_TOKENS,
    }
    data = apply_model_thinking_policy(data, provider=provider, task="parse")
    check_cancelled()
    response = post_chat_completion(
        provider,
        data,
        timeout=PAPER_SPLIT_TIMEOUT_SECONDS,
        provider_name=provider_name,
    )
    check_cancelled()
    response_data = response.json()
    choices = response_data.get("choices") if isinstance(response_data, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
    if finish_reason not in (None, "stop"):
        raise ValueError("答案文档对齐模型未正常完成，未采纳不完整结果。")
    message = choice.get("message") if isinstance(choice, dict) else None
    raw = message.get("content") if isinstance(message, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("答案文档对齐模型返回了空结果。")
    return parse_ai_json(raw, raw_markdown=raw)


def _apply_independent_answer_document(questions, answer_text, answer_filename, *,
                                       diagnostics=None, model_config="", task_id="",
                                       check_cancelled=lambda: None):
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    numbered_records, numbered_report = extract_numbered_answers(answer_text)
    report = apply_answer_records(
        questions, numbered_records,
        source_name=answer_filename, alignment="numbered_blocks",
    )
    report["numbered_parse"] = numbered_report
    report["unmatched_questions"] = 0

    candidate_indices = [
        index for index, question in enumerate(questions)
        if not str(question.get("answer_markdown") or "").strip()
    ]
    if not candidate_indices:
        if report["matched"] and not report["unmatched_numbers"] and not report["conflicts"] and not report["rejected"]:
            report["status"] = "matched"
        elif report["matched"] or report["already_answered"] or report["conflicts"] or report["rejected"]:
            report["status"] = "partial"
        else:
            report["status"] = "already_present"
        diagnostics["independent_answer_document"] = report
        return report

    parse_model = (
        model_config or os.getenv("PREFER_PARSE_MODEL")
        or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
    )
    provider = resolve_text_provider(parse_model)
    if (not provider.api_key and getattr(provider, "requires_api_key", True)):
        message = "独立答案文档已读取，但当前未配置拆题模型，未能自动匹配到题目。"
        diagnostics["independent_answer_document"] = report
        report.update(
            status="partial" if report["matched"] or report["already_answered"] else "not_aligned",
            message=message,
            unmatched_questions=len(candidate_indices),
        )
        warnings = diagnostics.setdefault("warnings", [])
        if message not in warnings:
            warnings.append(message)
        return report

    used_answers = {
        answer_identity(str(question.get("answer_markdown") or ""))
        for question in questions
        if str(question.get("answer_markdown") or "").strip()
    }
    alignment_reports = []
    alignment_error = ""
    try:
        for batch in _answer_question_batches(questions, candidate_indices):
            check_cancelled()
            payload = _request_answer_alignment(
                provider, provider.model_name, provider.provider_label, batch, answer_text,
                task_id=task_id, check_cancelled=check_cancelled,
            )
            records, validation = validate_alignment_payload(payload, questions, answer_text)
            unique_records = []
            duplicate_answers = 0
            for record in records:
                identity = answer_identity(record["answer_markdown"])
                if identity in used_answers:
                    duplicate_answers += 1
                    continue
                used_answers.add(identity)
                unique_records.append(record)
            applied = apply_answer_records(
                questions, unique_records,
                source_name=answer_filename, alignment="model_alignment",
            )
            applied["validation"] = validation
            applied["duplicate_answers"] = duplicate_answers
            alignment_reports.append(applied)
    except TaskCancelled:
        raise
    except Exception as exc:
        alignment_error = f"独立答案文档自动匹配未完成（{type(exc).__name__}）。"
    for applied in alignment_reports:
        report["matched"] += applied["matched"]
        report["already_answered"] += applied["already_answered"]
        report["conflicts"].extend(applied["conflicts"])
        report["rejected"].extend(applied["rejected"])
        report["unmatched_numbers"].extend(applied["unmatched_numbers"])
        report["received"] += applied["received"]
    report["ai_alignment"] = alignment_reports
    still_unanswered = [
        index for index in candidate_indices
        if not str(questions[index].get("answer_markdown") or "").strip()
    ]
    report["unmatched_questions"] = len(still_unanswered)
    if alignment_error:
        report["message"] = alignment_error
        report["status"] = "match_failed" if not report["matched"] else "partial"
    elif not still_unanswered:
        report["status"] = (
            "partial"
            if report["unmatched_numbers"] or report["conflicts"] or report["rejected"]
            else "matched"
        )
    elif report["matched"] or report["already_answered"] or report["conflicts"] or report["rejected"]:
        report["status"] = "partial"
    else:
        report["status"] = "not_aligned"
    report["unmatched_numbers"] = sorted(set(report["unmatched_numbers"]))
    if still_unanswered:
        notice = f"独立答案文档已读取，仍有 {len(still_unanswered)} 道题未自动匹配，请人工补答。"
        report.setdefault("message", notice)
        warnings = diagnostics.setdefault("warnings", [])
        if alignment_error and alignment_error not in warnings:
            warnings.append(alignment_error)
        if notice not in warnings:
            warnings.append(notice)
    diagnostics["independent_answer_document"] = report
    return report


def _apply_task_independent_answer_document(task_id, questions, diagnostics, *, temp_assets,
                                            pdf_strategy="layout_aware", whole_page_ocr_dpi=150,
                                            model_config="", check_cancelled=lambda: None):
    task = DOCUMENT_TASKS.snapshot(task_id) or {}
    answer_source = (task.get("document_input") or {}).get("answer_source")
    if not answer_source:
        return None
    check_cancelled()
    answer_bytes, answer_filename = _read_document_answer_source(task_id, task)
    DOCUMENT_TASKS.update(task_id, log=f"正在处理独立答案文档 {answer_filename}...")

    def register_answer_asset(path):
        if path not in temp_assets:
            temp_assets.append(path)
        DOCUMENT_TASKS.update(task_id, temp_assets=list(temp_assets))

    try:
        answer_text = _extract_answer_document_text(
            answer_bytes,
            answer_filename,
            task_id=task_id,
            pdf_strategy=pdf_strategy,
            whole_page_ocr_dpi=whole_page_ocr_dpi,
            check_cancelled=check_cancelled,
            register_asset=register_answer_asset,
            progress=lambda message: DOCUMENT_TASKS.update(task_id, log=message),
        )
    except TaskCancelled:
        raise
    except Exception as exc:
        report = {
            "status": "extraction_failed",
            "source_filename": answer_filename,
            "message": f"独立答案文档处理失败：{exc}",
        }
        diagnostics["independent_answer_document"] = report
        diagnostics.setdefault("warnings", []).append(report["message"])
        return report
    check_cancelled()
    DOCUMENT_TASKS.update(
        task_id,
        log=f"独立答案文档已提取，正在与 {len(questions)} 道题匹配答案...",
    )
    return _apply_independent_answer_document(
        questions,
        answer_text,
        answer_filename,
        diagnostics=diagnostics,
        model_config=model_config,
        task_id=task_id,
        check_cancelled=check_cancelled,
    )


def find_source_page_by_overlap(q_text: str, ocr_results: list) -> int:
    """利用 3-shingle（三字符切片）特征重合度，计算题目最可能所属的 PDF 原始物理页码"""
    if not q_text or not ocr_results:
        return 0

    import re
    def clean_for_compare(t: str) -> str:
        # 仅保留中文字符、英文字母和数字，过滤掉干扰公式渲染的标点符号
        return "".join(re.findall(r'[\u4e00-\u9fa5a-zA-Z0-9]', t))

    cleaned_q = clean_for_compare(q_text)
    if not cleaned_q:
        return 0

    best_page = 0
    max_overlap = -1

    for idx, page_text in enumerate(ocr_results):
        if not page_text:
            continue
        cleaned_page = clean_for_compare(page_text)

        # 构建 3-shingle 切片集合
        if len(cleaned_q) >= 3:
            shingles_q = set(cleaned_q[i:i+3] for i in range(len(cleaned_q)-2))
        else:
            shingles_q = {cleaned_q}

        if len(cleaned_page) >= 3:
            shingles_page = set(cleaned_page[i:i+3] for i in range(len(cleaned_page)-2))
        else:
            shingles_page = {cleaned_page}

        overlap = len(shingles_q.intersection(shingles_page))
        if overlap > max_overlap:
            max_overlap = overlap
            best_page = idx

    return best_page





def post_process_pdf_parsed_questions(parsed_questions: list, paper_title: str, task_id: str = None, ocr_results: list = None, *, source_body_preserved: bool = False, preserved_indices=None) -> list:
    """PDF/Word 解析卡片后处理：修复图片路径并登记资产，保留正文中的图片锚点。

    image_paths 负责资产生命周期，不能替代选项、表格或正文中的图片位置。
    """
    import re
    import os
    import glob
    from qsmith.questions.math_delimiters import repair_inline_math_delimiters
    preserved = (set(range(len(parsed_questions))) if source_body_preserved else set(preserved_indices or ()))
    if any(type(index) is not int or not 0 <= index < len(parsed_questions) for index in preserved):
        raise ValueError("保真题目位置无效。")

    # 0. 规范化所有拆解题目的填空下划线为 \fillin 宏
    for index, q in enumerate(parsed_questions):
        if q.get("content"):
            q["content"] = (normalize_source_fillin(q["content"], normalize_fillin_macro)
                            if index in preserved else normalize_fillin_macro(q["content"]))
        if index not in preserved:
            for field in ("content", "answer_markdown"):
                if isinstance(q.get(field), str):
                    q[field] = repair_inline_math_delimiters(q[field])

    # 1. 搜集该 PDF 任务在 tmp 文件夹中生成的所有物理裁剪图片，按生成时间（mtime）进行排序
    task_crop_urls = []
    if task_id:
        crop_pattern = os.path.join(TMP_UPLOAD_DIR, f"pdf_crop_{task_id}_*.png")
        crop_files = glob.glob(crop_pattern)
        crop_files.sort(key=lambda x: os.path.getmtime(x))
        task_crop_urls = [f"/{UPLOAD_DIR_REL}/tmp/{os.path.basename(f)}" for f in crop_files]
        print(f"[PDF PostProcess] 发现任务 {task_id} 的实际裁剪图片 {len(task_crop_urls)} 张: {task_crop_urls}")

    # 2. 顺序提取出所有题目中未成功解析的插图占位符（例如 图1.png, 图2.png, 图1, 图2 等，特征是不以 /static/ 开头的图片引用路径）
    placeholders_in_order = []
    placeholder_seen = set()

    # 匹配 Markdown 图片格式: ![alt](url)
    md_pattern = r'!\[.*?\]\(([^)]+)\)'
    # 匹配 LaTeX 图片格式: \includegraphics[...]{path}
    latex_pattern = r'\\includegraphics(?:\[.*?\])?\{([^}]+)\}'

    for index, q in enumerate(parsed_questions):
        if index in preserved:
            continue
        for field in ["content", "answer_markdown"]:
            text_val = q.get(field, "")
            if isinstance(text_val, str):
                # 提取 Markdown 图片占位符
                for m in re.finditer(md_pattern, text_val):
                    url = m.group(1).strip()
                    if url and not url.startswith("/static/") and url not in placeholder_seen:
                        placeholder_seen.add(url)
                        placeholders_in_order.append(url)
                # 提取 LaTeX 图片占位符
                for m in re.finditer(latex_pattern, text_val):
                    url = m.group(1).strip()
                    if url and not url.startswith("/static/") and url not in placeholder_seen:
                        placeholder_seen.add(url)
                        placeholders_in_order.append(url)

    # 3. 建立占位符与物理裁剪图片路径的 1-to-1 映射关系
    mapping = {}
    for idx, ph in enumerate(placeholders_in_order):
        if idx < len(task_crop_urls):
            mapping[ph] = task_crop_urls[idx]
    if mapping:
        print(f"[PDF PostProcess] 成功建立占位符修复映射: {mapping}")

    # 4. 对每个题目卡片进行字段修补、占位符替换与资源晋升准备
    for index, q in enumerate(parsed_questions):
        q["source"] = (q.get("source") or paper_title).strip()

        # 清理多余的双重转义 \n
        if index not in preserved:
            for field in ["content", "answer_markdown"]:
                if field in q and isinstance(q[field], str):
                    text = q[field]
                    text = re.sub(r'\\n(?![a-zA-Z])', '\n', text)
                    q[field] = text

        # 智能替换 Markdown 和 LaTeX 字段中的图片占位符
        for field in ["content", "answer_markdown"]:
            if field in q and isinstance(q[field], str):
                # 替换已建立映射的非标准路径
                for ph, real_url in (() if index in preserved else mapping.items()):
                    if ph in q[field]:
                        q[field] = q[field].replace(ph, real_url)
                        # 如果是 LaTeX 的 \includegraphics 语法，顺带转换为 Markdown 图片语法以供前端预览渲染
                        latex_img_pattern = r'\\includegraphics(?:\[.*?\])?\{' + re.escape(real_url) + r'\}'
                        q[field] = re.sub(latex_img_pattern, f'![插图]({real_url})', q[field])

        # 寻找本题正文中夹带的所有临时图片 URL (注意：UUID 中含有 -，所以 regex 必须支持 [a-zA-Z0-9_-]+)
        found_crops = {}
        if index in preserved:
            # Literal source examples are not live image references. The
            # optimizer already conserves real anchors in both source fields.
            for path in embedded_question_assets(q.get("content", ""), q.get("answer_markdown", "")):
                if "/tmp/" in path:
                    found_crops[path] = None
        else:
            for field in ["content", "answer_markdown"]:
                if field in q and isinstance(q[field], str):
                    for match in re.finditer(r'/static/(?:uploads|test_uploads)/tmp/[a-zA-Z0-9_.-]+', q[field]):
                        found_crops[match.group(0)] = None

        # 顺带检查 referenced_images 属性并应用修复映射
        ref_imgs = [] if index in preserved else q.get("referenced_images", [])
        for ref in ref_imgs:
            mapped_ref = mapping.get(ref, ref)
            if "/tmp/" in mapped_ref:
                filename = os.path.basename(mapped_ref)
                found_crops[f"/{UPLOAD_DIR_REL}/tmp/{filename}"] = None

        # 按正文、解答、补充引用的首次出现顺序登记，不能用无序集合打乱图片。
        q["image_paths"] = list(found_crops)

    # 5. 极致兜底机制：如果大模型在拆题时完全删除了图片占位标记或路径，导致最终题目关联的图片为空，
    # 我们利用 3-shingle 文本重合度，将原始 PDF 物理页面产生的物理插图自动关联绑定回拆分出的题目！
    if ocr_results and task_id and len(preserved) < len(parsed_questions):
        page_crops = {}
        for p_idx, page_text in enumerate(ocr_results):
            # 获取当前页生成的所有 pdf_crop_ 临时文件 URL
            urls_on_page = re.findall(r'/static/uploads(?:_test|/test_uploads|/uploads)?/tmp/pdf_crop_[a-zA-Z0-9_-]+\.png', page_text or "")
            page_crops[p_idx] = list(dict.fromkeys(urls_on_page))

        print(f"[PDF PostProcess Failsafe] 每页识别到的插图关系: {page_crops}")

        for index, q in enumerate(parsed_questions):
            if index in preserved:
                continue
            if not q.get("image_paths"):
                p_source = find_source_page_by_overlap(q.get("content", ""), ocr_results)
                crops = page_crops.get(p_source, [])
                if crops:
                    q["image_paths"] = crops
                    print(f"[PDF PostProcess Failsafe] 成功通过重合度，将第 {p_source + 1} 页的插图 {crops} 兜底分配给题目: {q.get('content')[:40]}...")

    # Keep image markup in place. The preview already skips thumbnails for images
    # rendered in Markdown; stripping markup here empties image-only choices and
    # destroys the relationship between an option label and its graph.
    knowledge_catalog = (load_ai_knowledge_catalog() if any(
        not hasattr(question.get("knowledge_points"), "catalog") for question in parsed_questions) else [])
    for question in parsed_questions:
        if "knowledge_points" in question and not question.get("annotation_state") and not question.get("annotation_diagnostics"):
            annotate_ai_knowledge_points(question, knowledge_catalog)
    apply_exam_type(parsed_questions, paper_title)
    return parsed_questions


def _can_resume_cloud_pdf_partial(task_id, task):
    from qsmith.ingestion.pdf.pdf_partial_recovery import resumable_checkpoint
    return (PDF_CLOUD_ONLY and task.get("status") in {"completed", "error", "interrupted"}
            and resumable_checkpoint({**task, "task_id": task_id}))


def _restart_cloud_pdf_partial(task_id):
    # The original manager only restarts error/interrupted jobs.  This narrow
    # branch admits a completed partial page receipt, under the same task lock.
    # A running/queued duplicate can never transition back to pending.
    with DOCUMENT_TASKS._lock:
        record = DOCUMENT_TASKS._records.get(task_id)
        if (record is None or record.future is not None
                or not _can_resume_cloud_pdf_partial(task_id, record.state)):
            raise ValueError("该 PDF 补做任务已在处理或当前不能继续。")
        if record.state.get("status") == "completed":
            record.state["status"] = "interrupted"
        DOCUMENT_TASKS.restart(task_id)


def _can_retry_pdf_split(task_id, task):
    from qsmith.ingestion.pdf.pdf_partial_recovery import source_binding

    state = task.get("pdf_split_resume_state")
    return bool(PDF_CLOUD_ONLY and task.get("document_type") == "pdf"
                and task.get("status") == "error" and isinstance(state, dict)
                and state.get("task_id") == task_id
                and state.get("binding") == source_binding(task.get("document_input") or {}))


def _pdf_split_asset_hashes(urls, *, check_cancelled):
    hashes = {}
    for url in dict.fromkeys(urls):
        check_cancelled()
        path = resolve_upload_asset(url, uploads_dir=UPLOAD_DIR, url_prefix=UPLOAD_DIR_REL)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for data in iter(lambda: stream.read(1024 * 1024), b""):
                check_cancelled()
                digest.update(data)
        hashes[url] = digest.hexdigest()
    return hashes


def run_pdf_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    page_range: str = None,
    pdf_strategy: str = "native_preferred",
    pdf_verify_suspicions: bool = True,
    resume_state=None,
    split_retry=None,
    mineru_source=None,
    mineru_figures_only=False,
    whole_page_ocr_dpi=150,
    pdf_mineru_figures="system",
    pdf_ocr_engine="existing",
    pdf_parse_model="",
    course_id=None,
    curriculum_id=None,
):
    """PDF parsing with bounded OCR concurrency and cooperative cancellation."""

    from contextlib import closing

    from qsmith.ingestion.pdf.pdf_fidelity import (
        clean_empty_fraction_wrappers, enforce_source_fields,
        normalize_tabular_choice_options, protect_choice_grids,
    )
    from qsmith.ingestion.pdf.mineru_api import mineru_api_token, mineru_pdf_figures_enabled
    from qsmith.ingestion.pdf.pdf_request_pipeline import iter_pdf_page_requests
    from qsmith.ingestion.pdf.pdf_vision_request import PDFVisionRequestError
    from qsmith.ingestion.pdf.pdf_partial_recovery import (SCHEMA as PDF_PARTIAL_SCHEMA, source_binding,
        checkpoint_summary, complete_boundary_drafts, merge_partial_drafts,
        merge_recovered_questions)

    recovery = copy.deepcopy(resume_state) if isinstance(resume_state, dict) else None
    task_course = require_question_course(course_id) if course_id else None
    task_curriculum = None
    task_curriculum_id = None
    if task_course and task_course["subject"] == "physics":
        task_curriculum_id = resolve_course_curriculum(task_course, curriculum_id)
        _, task_curriculum = course_curriculum_tree(
            task_course, task_curriculum_id,
        )

    temp_assets: list[str] = []
    tmp_pdf_path = Path(TMP_UPLOAD_DIR) / f"{task_id}.pdf"
    diagnostics: dict = {}
    layout_result = None
    native_figure_layout = None
    page_urls = []
    target_page_indices = []
    ocr_results = []
    source_pages = None
    retry_material = None
    review_preview_published = False
    vision_lock = threading.Lock()
    use_mineru_ocr = pdf_strategy == "layout_aware" and pdf_ocr_engine == "mineru"
    mineru_api_enabled = pdf_strategy == "layout_aware" and mineru_source is None and (
        use_mineru_ocr or pdf_mineru_figures == "mineru"
        or (pdf_mineru_figures == "system" and mineru_pdf_figures_enabled())
    )
    mineru_token = mineru_api_token() if mineru_api_enabled else ""
    if recovery is not None:
        whole_page_ocr_dpi = recovery.get("whole_page_ocr_dpi", whole_page_ocr_dpi)
    if type(whole_page_ocr_dpi) is not int or whole_page_ocr_dpi not in {150, 300}:
        DOCUMENT_TASKS.fail(task_id, "整页识图分辨率无效。", document_type="pdf")
        return
    if mineru_source is not None or mineru_figures_only:
        from qsmith.ingestion.pdf.pdf_mineru_source import MineruPDFSource

        if (not isinstance(mineru_source, MineruPDFSource)
                or mineru_source.source_sha256 != hashlib.sha256(file_bytes).hexdigest()
                or pdf_strategy != "layout_aware"):
            DOCUMENT_TASKS.fail(task_id, "MinerU 结果未绑定到当前原件及智能图文任务。", document_type="pdf")
            return

    def check_pdf_cancelled():
        DOCUMENT_TASKS.check_cancelled(task_id)
        if not DOCUMENT_TASKS.exists(task_id):
            raise TaskCancelled("PDF 任务已移除。")

    def fetch_mineru_source(message):
        from qsmith.ingestion.pdf.mineru_api import request_mineru_pdf_figures

        if not mineru_token:
            diagnostics["pdf_mineru_api"] = {
                "status": "fallback", "message": "MinerU API Token 未配置，已沿用现行 PDF 流程。",
            }
            return None
        DOCUMENT_TASKS.update(task_id, log=message)
        try:
            result = request_mineru_pdf_figures(file_bytes, mineru_token, check_cancelled=check_pdf_cancelled)
        except TaskCancelled:
            raise
        except ValueError as exc:
            diagnostics["pdf_mineru_api"] = {
                "status": "fallback", "message": f"{exc} 已沿用现行 PDF 流程。",
            }
            return None
        diagnostics["pdf_mineru_api"] = {"status": "ready"}
        return result

    def report_pdf_attempt(event):
        check_pdf_cancelled()
        with vision_lock:
            report = diagnostics.setdefault("pdf_vision", {
                "timeout_seconds": DOCUMENT_AI_TIMEOUT_SECONDS, "max_attempts": 2, "attempts": [],
            })
            event = {**event, "page_number": event["page_index"] + 1}
            identity = (event["page_index"], event["stage"], event["attempt"])
            previous = next((item for item in report["attempts"]
                             if (item["page_index"], item["stage"], item["attempt"]) == identity), None)
            if previous is None:
                report["attempts"].append(event)
            else:
                previous.update(event)
            report["calls"] = len(report["attempts"])
            report["retries"] = sum(item["attempt"] > 1 for item in report["attempts"])
            report["usage"] = collected_usage(report["attempts"])
            report["usage_complete"] = all(all(key in item["usage"] for key in
                                               ("prompt_tokens", "completion_tokens", "total_tokens"))
                                           for item in report["attempts"])
            if event["status"] == "running":
                log = f"第 {event['page_number']} 页识别：第 {event['attempt']} / 2 次尝试，每次等待上限 {DOCUMENT_AI_TIMEOUT_SECONDS} 秒..."
            elif event.get("retrying"):
                log = f"第 {event['page_number']} 页识别失败，准备重试一次：{event['error']}"
            else:
                log = None
            changes = {"diagnostics": copy.deepcopy(diagnostics)}
            if log:
                changes["log"] = log
            DOCUMENT_TASKS.update(task_id, **changes)

    def report_pdf_split_attempt(event):
        check_pdf_cancelled()
        if event.get("stream_progress"):
            received = event.get("stream_content_characters", 0)
            log = f"模型已返回 {received} 个正文字符，正在接收完整拆题结果..." if received else None
        elif event["status"] == "running":
            log = f"正在拆解已识别的试卷文本：第 {event['attempt']} / {event.get('max_attempts', 2)} 次尝试，每次等待上限 {PAPER_SPLIT_TIMEOUT_SECONDS} 秒..."
        elif event.get("retrying"):
            log = f"试卷文本拆题失败，准备重试一次：{event['error']}"
        else:
            log = None
        changes = {"diagnostics": copy.deepcopy(diagnostics)}
        if log:
            changes["log"] = log
        DOCUMENT_TASKS.update(task_id, **changes)

    def retain_split_input(source_content, model_source):
        # Task-local diagnostic evidence; this is not a persistent response
        # cache or a promise that a failed upload can be resumed automatically.
        cache = {"source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                 "model_source_sha256": hashlib.sha256(model_source.encode("utf-8")).hexdigest(),
                 "input_characters": len(model_source), "status": "complete",
                 "source_markdown": source_content, "model_source": model_source}
        if len(json.dumps(cache, ensure_ascii=False)) > PAPER_SPLIT_CACHE_MAX_CHARACTERS:
            cache = {key: value for key, value in cache.items() if key not in ("source_markdown", "model_source")}
            cache["status"] = "metadata_only"
        DOCUMENT_TASKS.update(task_id, pdf_source_cache=cache)

    try:
        import pymupdf as fitz
    except ImportError:
        DOCUMENT_TASKS.fail(
            task_id,
            "本地 Python 环境未安装 PyMuPDF，请通过 pip install pymupdf 安装依赖！",
            document_type="pdf",
        )
        return

    def prepare_for_splitting():
        nonlocal temp_assets, diagnostics, target_page_indices, ocr_results, layout_result, source_pages
        nonlocal native_figure_layout
        nonlocal mineru_source, mineru_figures_only
        DOCUMENT_TASKS.check_cancelled(task_id)
        if resume_state is not None:
            original_input = (DOCUMENT_TASKS.snapshot(task_id) or {}).get("document_input") or {}
            if (not recovery or recovery.get("schema") != PDF_PARTIAL_SCHEMA
                    or recovery.get("task_id") != task_id
                    or recovery.get("binding") != source_binding(original_input)
                    or recovery.get("source_sha256") != hashlib.sha256(file_bytes).hexdigest()
                    or recovery.get("phase") != "page_retry"):
                raise ValueError("PDF 局部补做检查点与原文档不一致，请保留原文和已有题稿。")
            diagnostics = copy.deepcopy(recovery.get("diagnostics") or {})
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            temp_assets = list(recovery.get("temp_assets") or [])
        if pdf_strategy not in PDF_STRATEGIES:
            raise ValueError("不支持的 PDF 解析策略。")
        tmp_pdf_path.write_bytes(file_bytes)
        DOCUMENT_TASKS.update(
            task_id,
            status="processing_images",
            progress=10,
            log="已接收文件，正在渲染 PDF 高清页面...",
            document_type="pdf",
            temp_assets=[],
        )

        page_images: list[str] = []
        page_layout_infos: dict[int, dict] = {}
        joint_page_results: dict[int, dict] = {}
        with fitz.open(tmp_pdf_path) as document:
            total_pages = len(document)
            if total_pages == 0:
                raise ValueError("此 PDF 没有有效页面，或者格式已损坏！")
            target_page_indices = parse_page_range(page_range, total_pages)
            if len(target_page_indices) > MAX_PDF_TASK_PAGES:
                raise ValueError(
                    f"单次最多解析 {MAX_PDF_TASK_PAGES} 页，请填写较小的页码范围。"
                )

            for page_num in target_page_indices:
                check_pdf_cancelled()
                page = document[page_num]
                estimated_pixels = int(
                    (page.rect.width / 72 * 150) * (page.rect.height / 72 * 150)
                )
                if estimated_pixels > LIMITS.image_pixels:
                    raise ValueError(f"第 {page_num + 1} 页尺寸异常，已停止高清渲染。")

        DOCUMENT_TASKS.check_cancelled(task_id)
        total_target_pages = len(target_page_indices)

        if pdf_strategy == "force_ocr":
            inspector_result = {"pages": [], "pdf_type": "scanned"}
            inspector_pages = {}
        else:
            inspector_result = inspect_and_extract_pdf(
                file_bytes,
                task_id,
                page_indices=target_page_indices,
                include_source_review_evidence=True,
            )
            inspector_pages = {
                int(page.get("page_index")): page
                for page in inspector_result.get("pages", [])
                if page.get("page_index") is not None
            }
            diagnostics["pdf_native_quality"] = [
                {"page_number": index + 1, "reasons": page["quality_reasons"]}
                for index, page in inspector_pages.items() if page.get("quality_reasons")
            ]
            diagnostics["pdf_native_repair"] = [
                {"page_number": index + 1, **page["native_repair"]}
                for index, page in inspector_pages.items() if page.get("native_repair")
            ]
        DOCUMENT_TASKS.check_cancelled(task_id)

        ocr_results = [None] * total_target_pages
        pages_requiring_ocr = []
        native_page_count = 0
        for local_idx, page_num in enumerate(target_page_indices):
            page_info = inspector_pages.get(page_num)
            native_text = str((page_info or {}).get("markdown") or "").strip()
            if page_info and not page_info.get("needs_ocr") and native_text:
                ocr_results[local_idx] = (
                    f"<!-- QSMITH_PDF_PAGE:{page_num + 1} -->\n{native_text}"
                )
                native_page_count += 1
            else:
                pages_requiring_ocr.append(local_idx)

        furniture_pages = set()
        if pdf_strategy == "layout_aware":
            from qsmith.ingestion.pdf.pdf_blank_pages import is_confirmed_number_only_page

            # Exact printed number is a prefilter; pixel proof is required.
            possible = [index for index in pages_requiring_ocr
                        if str(inspector_pages.get(target_page_indices[index], {}).get("markdown") or "").strip()
                        in {"", str(target_page_indices[index] + 1)}]
            if possible:
                with fitz.open(tmp_pdf_path) as document:
                    for index in possible:
                        check_pdf_cancelled()
                        number = target_page_indices[index]
                        if is_confirmed_number_only_page(document[number]):
                            furniture_pages.add(index)
                            ocr_results[index] = f"<!-- QSMITH_PDF_PAGE:{number + 1} -->\n"
            pages_requiring_ocr = [index for index in pages_requiring_ocr if index not in furniture_pages]
        all_ocr_indices = set(pages_requiring_ocr)
        if recovery is not None:
            if recovery.get("page_indices") != target_page_indices:
                raise ValueError("PDF 补做页码范围与原任务不一致。")
            cached_texts = recovery["page_texts"]
            if len(cached_texts) != total_target_pages:
                raise ValueError("PDF 补做转录范围不完整。")
            for index, cached in enumerate(cached_texts):
                if cached is not None:
                    if (not isinstance(cached, str)
                            or hashlib.sha256(cached.encode("utf-8")).hexdigest() != recovery["page_text_hashes"][index]):
                        raise ValueError("PDF 已成功页面的转录校验失败，未重新识别。")
                    ocr_results[index] = cached
            pages_requiring_ocr = [index for index in pages_requiring_ocr if cached_texts[index] is None]
            joint_page_results.update(copy.deepcopy(recovery.get("joint_page_results") or {}))
            all_ocr_indices.update(recovery.get("ocr_indices") or [])
            diagnostics["pdf_partial_recovery"] = {"reused_pages": sum(text is not None for text in cached_texts),
                "requested_pages": [target_page_indices[index] + 1 for index in pages_requiring_ocr]}

        if use_mineru_ocr and mineru_api_enabled and pages_requiring_ocr and recovery is None:
            mineru_source = fetch_mineru_source("正在使用 MinerU 转录需要识图的 PDF 页面…")

        # Work from physical PDF rows, never from a scrambled Markdown table.
        # Planning is local and conservative; only a validated plan changes the
        # paid request. A failed paid regional request is never retried as a page.
        mineru_pending = {
            index: item for index in pages_requiring_ocr
            if mineru_source is not None and not mineru_figures_only
            and (item := mineru_source.page(target_page_indices[index]))
        }
        regional_plans: dict[int, dict] = copy.deepcopy((recovery or {}).get("regional_plans") or {})
        if pdf_strategy != "force_ocr" and pages_requiring_ocr:
            from qsmith.ingestion.pdf.pdf_native_regions import plan_pdf_regions
            with fitz.open(stream=file_bytes, filetype="pdf") as document:
                for local_idx in pages_requiring_ocr:
                    DOCUMENT_TASKS.check_cancelled(task_id)
                    if local_idx in mineru_pending:
                        continue
                    page_num = target_page_indices[local_idx]
                    if inspector_pages.get(page_num, {}).get("needs_full_vision"):
                        # Reordering errors cross prose and formulas; a
                        # regional patch keeps the bad source order.
                        continue
                    info = page_layout_infos.get(page_num)
                    if info is None:
                        info = inspect_pdf_page(document[page_num], page_num)
                        page_layout_infos[page_num] = info
                    plan = plan_pdf_regions(document[page_num], info)
                    if plan is not None:
                        regional_plans[local_idx] = plan

        # The task thread owns PyMuPDF. Workers only see registered paths,
        # immutable page evidence and the existing shared HTTP permits.
        detail_results: dict[int, dict] = {}
        full_ocr_300 = set()
        full_ocr_300_fallback = []
        ocr_indices = set(pages_requiring_ocr)

        def register_vision_asset(path):
            if path not in temp_assets:
                temp_assets.append(path)
            if not DOCUMENT_TASKS.add_temp_asset(task_id, path):
                raise TaskCancelled("PDF 任务已移除。")
            check_pdf_cancelled()

        def prepare_full_ocr_300(page, page_num):
            # Render from the same physical page as the 150 DPI navigation image.
            pixel_rect = (page.rect * fitz.Matrix(300 / 72, 300 / 72)).irect
            if pixel_rect.width * pixel_rect.height > LIMITS.image_pixels:
                return None
            path = None
            created = False
            try:
                data = page.get_pixmap(dpi=300, alpha=False).tobytes("png")
                if len(data) > 20 * 1024 * 1024:  # Existing PDF checkpoint PNG bound.
                    return None
                path = Path(TMP_UPLOAD_DIR) / f"pdf_ocr300_{task_id}_{page_num}_{uuid.uuid4().hex}.png"
                with path.open("xb") as handle:
                    created = True
                    handle.write(data)
                url = f"/{UPLOAD_DIR_REL}/tmp/{path.name}"
                register_vision_asset(url)
                return str(path), {"url": url, "dpi": 300, "sha256": hashlib.sha256(data).hexdigest()}
            except TaskCancelled:
                raise
            except (OSError, ValueError, RuntimeError):
                if created:
                    path.unlink(missing_ok=True)
                return None

        def prepared_pages():
            from qsmith.ingestion.pdf.pdf_vision_details import render_pdf_detail_views

            detail_bytes_remaining = 80 * 1024 * 1024
            with fitz.open(tmp_pdf_path) as document:
                for local_idx, page_num in enumerate(target_page_indices):
                    check_pdf_cancelled()
                    page = document[page_num]
                    if pdf_strategy == "layout_aware" and page_num not in page_layout_infos:
                        page_layout_infos[page_num] = inspect_pdf_page(page, page_num)
                        if local_idx in furniture_pages:
                            page_layout_infos[page_num].update(needs_visual=False, candidates=[], warnings=[])
                    image_filename = f"pdf_page_{task_id}_{page_num}.png"
                    image_path = str(Path(TMP_UPLOAD_DIR) / image_filename)
                    page.get_pixmap(dpi=150).save(image_path)
                    image_url = f"/{UPLOAD_DIR_REL}/tmp/{image_filename}"
                    page_images.append(image_path)
                    page_urls.append(image_url)
                    temp_assets.append(image_url)
                    DOCUMENT_TASKS.update(
                        task_id, page_images=list(page_urls),
                        page_numbers=[number + 1 for number in target_page_indices[:len(page_urls)]],
                        temp_assets=list(temp_assets),
                    )
                    if local_idx not in ocr_indices:
                        continue
                    details = {}
                    whole_page_input = None
                    if (pdf_strategy == "layout_aware" and local_idx not in regional_plans
                            and local_idx not in mineru_pending):
                        if whole_page_ocr_dpi == 300:
                            whole_page_input = prepare_full_ocr_300(page, page_num)
                            if whole_page_input:
                                full_ocr_300.add(page_num + 1)
                            else:
                                full_ocr_300_fallback.append(page_num + 1)
                        if whole_page_input:
                            yield local_idx, image_path, page_layout_infos.get(page_num), details, whole_page_input
                            continue
                        try:
                            details = render_pdf_detail_views(
                                page, page_index=page_num, output_dir=Path(TMP_UPLOAD_DIR),
                                asset_prefix=f"pdf_detail_{task_id}_{page_num}",
                                url_prefix=f"/{UPLOAD_DIR_REL}/tmp", register_asset=register_vision_asset,
                                check_cancelled=check_pdf_cancelled, byte_budget=detail_bytes_remaining,
                            )
                        except TaskCancelled:
                            raise
                        except Exception:
                            details = {"status": "skipped", "views": [], "total_png_bytes": 0,
                                       "notes": ["本页高清辅助视图无法准备，继续使用整页识图。"]}
                        detail_results[local_idx] = details
                        detail_bytes_remaining -= details["total_png_bytes"]
                    yield local_idx, image_path, page_layout_infos.get(page_num), details, whole_page_input

        def report_detail_preparation():
            if whole_page_ocr_dpi == 300:
                diagnostics["pdf_whole_page_ocr"] = {
                    "requested_dpi": 300, "navigation_dpi": 150,
                    "prepared_pages": sorted(full_ocr_300),
                    "used_pages": sorted(page + 1 for page, joint in joint_page_results.items()
                                         if joint.get("whole_page_ocr_input")),
                    "fallback_pages": list(full_ocr_300_fallback),
                }
            if not detail_results:
                return
            diagnostics["pdf_detail_views"] = {
                "prepared_pages": sum(bool(item["views"]) for item in detail_results.values()),
                "prepared_images": sum(len(item["views"]) for item in detail_results.values()),
                "separate_detail_requests": 0, "independent_verification": False,
                "pages": [{"page_number": target_page_indices[index] + 1,
                           "status": item["status"], "notes": list(item["notes"]),
                           "views": [{key: view[key] for key in
                                      ("id", "page_index", "bbox", "actualdpi", "width", "height", "sha256")}
                                     for view in item["views"]]}
                          for index, item in detail_results.items()],
            }

        extraction_pages = []
        for local_idx, page_num in enumerate(target_page_indices):
            plan = regional_plans.get(local_idx)
            extraction_pages.append({
                "page_number": page_num + 1,
                "mode": ("furniture_only" if local_idx in furniture_pages else
                         "mineru_candidate" if local_idx in mineru_pending else
                         "reused_transcription" if recovery is not None and local_idx in all_ocr_indices
                         and local_idx not in pages_requiring_ocr else
                         ("regional" if plan else "full_vision") if local_idx in pages_requiring_ocr else "native"),
                "structure_repaired": inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired",
                "native_characters": plan["native_characters"] if plan else 0,
                "region_count": len(plan["regions"]) if plan else 0,
                "image_area_ratio": plan["area_ratio"] if plan else (1 if local_idx in pages_requiring_ocr else 0),
            })
        diagnostics["pdf_extraction"] = {
            "native_pages": native_page_count,
            "repaired_pages": sum(
                inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired"
                and not inspector_pages.get(page_num, {}).get("needs_ocr")
                for page_num in target_page_indices
            ),
            "regional_pages": len(regional_plans),
            "full_vision_pages": len(pages_requiring_ocr) - len(regional_plans),
            "native_characters_reused": sum(plan["native_characters"] for plan in regional_plans.values()),
            "pages": extraction_pages,
        }
        DOCUMENT_TASKS.update(task_id, diagnostics=diagnostics)

        if native_page_count:
            print(
                f"[PDF Inspector Flow] 原生直提 {native_page_count} 页，"
                f"视觉 OCR {len(pages_requiring_ocr)} 页 "
                f"(Type: {inspector_result.get('pdf_type')})",
                flush=True,
            )

        if not pages_requiring_ocr:
            for _job in prepared_pages():
                raise AssertionError("原生 PDF 页面不应产生视觉任务。")
            DOCUMENT_TASKS.update(
                task_id,
                status="ai_splitting",
                progress=60,
                log=(
                    f"pdf-inspector 已按所选范围可靠提取 {native_page_count} 页原生文本，"
                    "正在连续拆题..."
                ),
                page_images=list(page_urls),
                temp_assets=list(temp_assets),
            )
        else:
            if pdf_strategy == "force_ocr":
                extraction_log = f"按所选全页识图模式，正在识别 {total_target_pages} 页文字与公式..."
            elif regional_plans:
                extraction_log = (
                    f"所选 {total_target_pages} 页：原生直提 {native_page_count} 页，"
                    f"局部识别 {len(regional_plans)} 页，"
                    f"整页识别 {len(pages_requiring_ocr) - len(regional_plans)} 页；"
                    "局部页保留可靠原文，仅发送需要补全的区域..."
                )
            elif native_page_count == 0:
                extraction_log = (
                    f"已尝试原生提取，所选 {total_target_pages} 页的文字或公式未通过质量检查，"
                    "改用逐页视觉识别..."
                )
            else:
                extraction_log = (
                    f"所选 {total_target_pages} 页中，{native_page_count} 页采用原生文字，"
                    f"其余 {len(pages_requiring_ocr)} 页因提取质量问题改用视觉识别..."
                )
            DOCUMENT_TASKS.update(
                task_id,
                status="ocr_extraction",
                progress=30,
                log=extraction_log,
                page_images=list(page_urls),
                temp_assets=list(temp_assets),
            )

            def ocr_worker(job, check_request_cancelled):
                local_idx, image_path, page_info, details, whole_page_input = job
                ocr_path = whole_page_input[0] if whole_page_input else image_path
                acquired = False
                permit = None
                try:
                    if local_idx in mineru_pending:
                        from qsmith.ingestion.pdf.pdf_page_vision import _prompt_page_info, _validated_page

                        try:
                            check_request_cancelled()
                            alternate = _validated_page(mineru_pending[local_idx], _prompt_page_info(page_info))
                            if alternate["layout"]["page_complete"]:
                                # Importable blocks are not proof that the
                                # service transcribed the whole page correctly.
                                alternate["layout"]["page_complete"] = False
                                alternate.update(visual_calls=0, used_mineru=True)
                                return local_idx, alternate["markdown"], None, alternate
                        except ValueError:
                            pass  # The original DeepSeek route remains available.
                    input_bytes = Path(ocr_path).stat().st_size + details.get("total_png_bytes", 0)
                    if local_idx in regional_plans:
                        input_bytes = max(input_bytes, 24 * 1024 * 1024)
                    permit = PDF_OCR_CAPACITY.page_slot(input_bytes, check_cancelled=check_request_cancelled)
                    permit.__enter__()
                    acquired = True
                    check_request_cancelled()
                    real_page_num = target_page_indices[local_idx] + 1
                    joint = None
                    if local_idx in regional_plans:
                        from qsmith.ingestion.pdf.pdf_region_vision import request_pdf_regions
                        joint = request_pdf_regions(
                            image_path, page_info, regional_plans[local_idx],
                            include_figures=pdf_strategy == "layout_aware",
                            check_cancelled=check_request_cancelled, report_attempt=report_pdf_attempt,
                            include_transcription_evidence=True,
                        )
                        raw_text = joint["markdown"]
                    elif pdf_strategy == "layout_aware":
                        from qsmith.ingestion.pdf.pdf_page_vision import request_pdf_page
                        detail_kwargs = ({"detail_views": details["views"]}
                                         if details.get("views") else {})
                        joint = request_pdf_page(
                            ocr_path, page_info,
                            check_cancelled=check_request_cancelled, report_attempt=report_pdf_attempt,
                            **detail_kwargs,
                            include_transcription_evidence=True,
                        )
                        if whole_page_input:
                            joint["whole_page_ocr_input"] = whole_page_input[1]
                        raw_text = joint["markdown"]
                    else:
                        raw_text = ocr_pdf_page_image(image_path, check_cancelled=check_request_cancelled,
                                                     report_attempt=report_pdf_attempt,
                                                     page_index=real_page_num - 1)
                    print(
                        f"[PDF OCR] 第 {real_page_num} 页识别完成 "
                        f"(characters={len(raw_text)})."
                    )
                    return local_idx, raw_text, None, joint
                except TaskCancelled:
                    raise
                except Exception as ocr_error:
                    return local_idx, "", str(ocr_error), None
                finally:
                    if acquired:
                        permit.__exit__(None, None, None)

            pipeline_report = {}
            completed = 0
            page_errors = []
            with closing(iter_pdf_page_requests(
                prepared_pages(), ocr_worker, check_cancelled=check_pdf_cancelled,
                max_workers=min(len(pages_requiring_ocr), PDF_OCR_CAPACITY.total),
                diagnostics=pipeline_report,
            )) as completed_requests:
                for future in completed_requests:
                    check_pdf_cancelled()
                    local_idx, text, error, joint = future.result()
                    if error:
                        real_page_num = target_page_indices[local_idx] + 1
                        page_errors.append({"page_number": real_page_num, "error": error})
                    else:
                        processed_text = process_ocr_illustrations(text)
                        processed_text, wrappers, empty = clean_empty_fraction_wrappers(processed_text)
                        if wrappers or empty:
                            diagnostics.setdefault("pdf_fraction_evidence", []).append({
                                "page_number": target_page_indices[local_idx]+1,
                                "redundant_wrappers_removed": wrappers, "unresolved_denominators": empty,
                            })
                        real_page_num = target_page_indices[local_idx] + 1
                        if joint is not None:
                            joint_page_results[real_page_num - 1] = joint
                        ocr_results[local_idx] = (
                            f"<!-- QSMITH_PDF_PAGE:{real_page_num} -->\n"
                            f"{processed_text.strip()}"
                        )
                    completed += 1
                    progress = 30 + int(
                        (completed / len(pages_requiring_ocr)) * 40
                    )
                    DOCUMENT_TASKS.update(
                        task_id,
                        progress=progress,
                        log=(
                            f"视觉转译进度: {completed} / "
                            f"{len(pages_requiring_ocr)} 页已处理..." +
                            (f"（局部识别 {len(regional_plans)} 页）" if regional_plans else "") +
                            (f"；{len(page_errors)} 页未完成，已保留其他页面结果。" if page_errors else "")
                        ),
                    )
            diagnostics["pdf_page_pipeline"] = pipeline_report
            report_detail_preparation()
            if page_errors:
                diagnostics["pdf_failed_pages"] = sorted(page_errors, key=lambda item: item["page_number"])
                check_pdf_cancelled()
                if not any(text is not None for text in ocr_results):
                    raise ValueError(
                        "全部选中页面识别未完成，未执行拆题: "
                        + diagnostics["pdf_failed_pages"][0]["error"]
                    )
                pages = [{"page_number": page_num + 1, "markdown": str(ocr_results[index] or ""),
                          "status": "completed" if ocr_results[index] is not None else "failed"}
                         for index, page_num in enumerate(target_page_indices)]
                original_input = (DOCUMENT_TASKS.snapshot(task_id) or {}).get("document_input") or {}
                title = str((original_input.get("options") or {}).get("paper_title") or os.path.splitext(filename)[0])
                drafts, isolated = complete_boundary_drafts(pages,
                    source_sha256=hashlib.sha256(file_bytes).hexdigest(), paper_title=title)
                cards = merge_partial_drafts((recovery or {}).get("cards") or [], drafts)
                state = {"schema": PDF_PARTIAL_SCHEMA, "task_id": task_id,
                    "binding": source_binding(original_input), "source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                    "phase": "page_retry", "failed_pages": [item["page_number"] for item in diagnostics["pdf_failed_pages"]],
                    "page_indices": list(target_page_indices), "page_texts": list(ocr_results),
                    "whole_page_ocr_dpi": whole_page_ocr_dpi,
                    "page_text_hashes": [hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None
                                         for text in ocr_results],
                    "joint_page_results": copy.deepcopy(joint_page_results),
                    "regional_plans": {index: plan for index, plan in regional_plans.items() if ocr_results[index] is not None},
                    "ocr_indices": sorted(all_ocr_indices), "cards": cards,
                    "temp_assets": list(dict.fromkeys(temp_assets)), "quarantined_ranges": isolated}
                diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(state)
                state["diagnostics"] = copy.deepcopy(diagnostics)
                DOCUMENT_TASKS.update(task_id, pdf_resume_state=state, pdf_source_pages=pages)
                completed_partial = DOCUMENT_TASKS.complete(task_id,
                    log=f"已保留 {len(cards)} 道同页完整边界题稿，{len(page_errors)} 页识别未完成；可校对题稿并显式补做失败页。未确认片段已隔离。",
                    partial=True, data=cards, generate_answers=generate_answers, document_type="pdf",
                    page_images=list(page_urls), page_numbers=[number + 1 for number in target_page_indices],
                    temp_assets=list(dict.fromkeys(temp_assets)), diagnostics=diagnostics)
                if not completed_partial:
                    _delete_task_temp_assets(temp_assets)
                return
        tmp_pdf_path.unlink(missing_ok=True)
        if mineru_source is not None and not mineru_figures_only:
            used = sorted(index + 1 for index, item in joint_page_results.items() if item.get("used_mineru"))
            diagnostics["pdf_mineru_trial"] = {
                "bundle_sha256": mineru_source.bundle_sha256,
                "candidate_pages": sorted(target_page_indices[index] + 1 for index in mineru_pending),
                "used_pages": used,
            }
        if recovery is not None:
            recovery.update(phase="split_started", failed_pages=[])
            diagnostics.pop("pdf_failed_pages", None)
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            DOCUMENT_TASKS.update(task_id, pdf_resume_state=recovery, diagnostics=diagnostics)

        regional_results = [joint_page_results[target_page_indices[index]] for index in regional_plans]
        if "pdf_detail_views" in diagnostics:
            successful_details = [item.get("detail_input", {}) for item in joint_page_results.values()
                                  if item.get("detail_input", {}).get("status") == "included"]
            diagnostics["pdf_detail_views"]["successful_input_pages"] = len(successful_details)
            diagnostics["pdf_detail_views"]["successful_input_images"] = sum(
                item["detail_count"] for item in successful_details)
            for index, details in detail_results.items():
                joint = joint_page_results.get(target_page_indices[index], {})
                for note in [*details["notes"], *joint.get("detail_input", {}).get("notes", [])]:
                    if joint.get("layout") is not None:
                        joint["layout"].setdefault("notes", []).append(note)
        if regional_results:
            diagnostics["pdf_regional_usage"] = {
                key: sum(item["usage"][key] for item in regional_results)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                if all(key in item.get("usage", {}) for item in regional_results)
            }
        DOCUMENT_TASKS.check_cancelled(task_id)
        if pdf_strategy == "native_preferred" and pages_requiring_ocr:
            # Native preference falls back to whole-page vision on scanned
            # pages. That text-only request cannot return figure geometry, so
            # reuse the existing layout/crop pipeline only for those full-page
            # vision pages that actually carry figure slots or cues.
            figure_indices = [
                index for index in pages_requiring_ocr
                if index not in regional_plans and index not in mineru_pending
                and ocr_results[index] is not None
                and (describe_figure_slots(ocr_results[index] or "", target_page_indices[index])
                     or describe_figure_cues(ocr_results[index] or ""))
            ]
            if figure_indices:
                def report_native_figure_progress(local_index, message):
                    check_pdf_cancelled()
                    overall = figure_indices[min(max(local_index, 0), len(figure_indices) - 1)]
                    DOCUMENT_TASKS.update(
                        task_id, status="layout_analysis",
                        progress=72 + int(7 * overall / max(1, total_target_pages)),
                        log=message,
                    )
                try:
                    figure_result = enrich_pdf_with_figures(
                        file_bytes,
                        [target_page_indices[index] for index in figure_indices],
                        [page_images[index] for index in figure_indices],
                        [page_urls[index] for index in figure_indices],
                        [ocr_results[index] or "" for index in figure_indices],
                        {target_page_indices[index] for index in figure_indices},
                        output_dir=Path(TMP_UPLOAD_DIR), url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
                        task_id=task_id, check_cancelled=check_pdf_cancelled,
                        register_asset=register_figure_asset,
                        report_progress=report_native_figure_progress,
                        report_attempt=report_pdf_attempt,
                        precomputed_page_infos=page_layout_infos,
                        vision_semaphore=PDF_OCR_SEMAPHORE,
                    )
                except TaskCancelled:
                    raise
                except Exception as figure_error:
                    # Figure extraction is optional enrichment. Keep the page
                    # text and placeholders instead of failing the whole import.
                    diagnostics["pdf_native_figures"] = {
                        "status": "failed",
                        "pages": [target_page_indices[index] + 1 for index in figure_indices],
                        "error": f"{type(figure_error).__name__}: {figure_error}",
                    }
                    print(f"[PDF 扫描配图] 配图定位失败，保留原文占位：{figure_error!r}")
                else:
                    texts_by_page = {
                        target_page_indices[index]: text
                        for index, text in zip(figure_indices, figure_result["page_texts"])
                    }
                    states_by_page = {
                        page["page_index"]: page for page in figure_result["pages"]
                    }
                    pages, texts = [], []
                    for local_index, page_num in enumerate(target_page_indices):
                        pages.append(states_by_page.get(page_num) or {
                            "page_index": page_num, "page_number": page_num + 1,
                            "page_image": page_urls[local_index], "figures": [],
                            "source": "ocr" if local_index in all_ocr_indices else "native",
                            "rotation": 0, "status": "skipped", "warnings": [],
                        })
                        texts.append(texts_by_page.get(page_num, ocr_results[local_index] or ""))
                    for page_num, text in texts_by_page.items():
                        target_index = target_page_indices.index(page_num)
                        ocr_results[target_index] = text
                    native_figure_layout = {
                        "schema": figure_result["schema"], "pages": pages,
                        "page_texts": texts, "diagnostics": figure_result["diagnostics"],
                        "issues": figure_result["issues"],
                    }
                    diagnostics["pdf_native_figures"] = {
                        "status": "ready",
                        "pages": [target_page_indices[index] + 1 for index in figure_indices],
                        **figure_result["diagnostics"],
                    }
        if pdf_strategy == "layout_aware":
            if mineru_api_enabled and not use_mineru_ocr:
                can_locate = any(
                    len(describe_figure_slots(ocr_results[index] or "", page_num)) == 1
                    for index, page_num in enumerate(target_page_indices)
                )
                diagnostics["pdf_mineru_api"] = {"status": "no_eligible_slot"}
                if can_locate:
                    mineru_source = fetch_mineru_source(
                        "正在向 MinerU 请求 PDF 配图位置，题文与原答案沿用已完成的转录…")
                    mineru_figures_only = mineru_source is not None

            def report_layout_progress(local_index, message):
                check_pdf_cancelled()
                DOCUMENT_TASKS.update(
                    task_id, status="layout_analysis",
                    progress=72 + int(7 * local_index / max(1, total_target_pages)),
                    log=message,
                )

            # Each independent layout request shares the process-wide vision
            # bound. Local validation/cropping never occupies an HTTP permit.
            layout_result = enrich_pdf_with_figures(
                file_bytes, target_page_indices, page_images, page_urls,
                ocr_results, {target_page_indices[index] for index in all_ocr_indices},
                output_dir=Path(TMP_UPLOAD_DIR), url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
                task_id=task_id, check_cancelled=check_pdf_cancelled,
                register_asset=register_figure_asset, report_progress=report_layout_progress,
                report_attempt=report_pdf_attempt,
                precomputed_layouts={index: item["layout"] for index, item in joint_page_results.items()},
                precomputed_page_infos=page_layout_infos,
                vision_semaphore=PDF_OCR_SEMAPHORE,
                mineru_figure_source=mineru_source if mineru_figures_only or use_mineru_ocr else None,
            )
            if "pdf_mineru_api" in diagnostics:
                diagnostics["pdf_mineru_api"]["used_figures"] = sum(
                    1 for page in layout_result["pages"] for figure in page["figures"]
                    if figure.get("mineru_crop") and figure.get("attached")
                )
                message = diagnostics["pdf_mineru_api"].get("message")
                if message:
                    layout_result["diagnostics"]["notes"].append(message)
            ocr_results = layout_result["page_texts"]
            diagnostics["pdf_layout"] = layout_result["diagnostics"]
            diagnostics["pdf_layout"]["joint_visual_calls"] = sum(item.get("visual_calls", 1) for item in joint_page_results.values())
            diagnostics["pdf_layout"]["regional_visual_calls"] = sum(item.get("visual_calls", 1) for item in regional_results)
            diagnostics["pdf_joint_usage"] = {
                key: sum(item["usage"][key] for item in joint_page_results.values())
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                if joint_page_results and all(key in item.get("usage", {}) for item in joint_page_results.values())
            }
        # 选项表格的几何证据与解析策略无关。文字优先路径没有版面对象，但仍要
        # 按原页格子还原成同一形态，否则同一道两列选择题在两条路由下渲染不同。
        from qsmith.ingestion.pdf.pdf_layout import crop_pdf_figure

        def crop_choice_grid(page, box, figure_id):
            path = crop_pdf_figure(page, box, Path(TMP_UPLOAD_DIR), f"/{UPLOAD_DIR_REL}/tmp",
                                   f"pdf_figure_{task_id}_{page.number}_{figure_id}")
            register_figure_asset(path)
            return path

        choice_layout = layout_result if layout_result is not None else {
            "pages": [{"page_index": index, "figures": [], "candidates": []}
                      for index in target_page_indices],
            "page_texts": list(ocr_results),
        }
        if any(choice_layout["page_texts"]):
            with fitz.open(stream=file_bytes, filetype="pdf") as source_pdf:
                protect_choice_grids(choice_layout, source_pdf, crop=crop_choice_grid,
                                     check_cancelled=check_pdf_cancelled)
            ocr_results = choice_layout["page_texts"]
        if layout_result is not None:
            layout_result["page_texts"] = ocr_results
            DOCUMENT_TASKS.update(task_id, pdf_layout={
                "schema": layout_result["schema"], "pages": layout_result["pages"],
            }, diagnostics=diagnostics)
        # Native text preserves the question wording but flattens visual
        # fractions and superscripts. OCR pages are included only for their
        # option blocks: geometry may replace a choice item that the visual
        # transcript read wrong, while unverified replies leave it untouched.
        native_local_indices = [
            index for index in range(total_target_pages)
            if index not in furniture_pages
        ]
        if pdf_strategy != "force_ocr" and native_local_indices:
            from qsmith.ingestion.pdf.pdf_formula_review import refine_pdf_formulas

            DOCUMENT_TASKS.update(
                task_id, status="layout_analysis", progress=80,
                log="正在核对原生页中的公式结构，无法确认的公式会保留待核对标记…",
            )
            refined = refine_pdf_formulas(
                file_bytes, ocr_results, page_images, target_page_indices,
                eligible_pages={target_page_indices[index] for index in native_local_indices},
                ocr_pages={target_page_indices[index] for index in all_ocr_indices},
                check_cancelled=check_pdf_cancelled,
                report_attempt=report_pdf_attempt,
            )
            ocr_results = refined["page_texts"]
            if layout_result is not None:
                layout_result["page_texts"] = list(ocr_results)
            diagnostics["pdf_formula_refinement"] = refined["diagnostics"]
        if all_ocr_indices:
            # Vision-transcribed pages have no glyph geometry, so only the
            # internal consistency of their formulas can be checked locally.
            from qsmith.ingestion.pdf.pdf_formula_review import audit_ocr_formulas

            audited = audit_ocr_formulas(
                ocr_results, target_page_indices, set(all_ocr_indices))
            ocr_results = audited["page_texts"]
            if layout_result is not None:
                layout_result["page_texts"] = list(ocr_results)
            diagnostics["pdf_formula_ocr_audit"] = audited["diagnostics"]
        # 公式复核会按整块重写选项，可能把已按列名还原的两列选项再压平一层。
        # 列名来自原页几何，这里以最终文本再还原一次，保证同一道题只有一种形态；
        # 带框表格的裁图不重复插入，因此只处理按列名还原的选项。
        if any(ocr_results):
            choice_layout["page_texts"] = list(ocr_results)
            with fitz.open(stream=file_bytes, filetype="pdf") as source_pdf:
                protect_choice_grids(choice_layout, source_pdf, crop=crop_choice_grid,
                                     check_cancelled=check_pdf_cancelled, columns_only=True)
            ocr_results = choice_layout["page_texts"]
            if layout_result is not None:
                layout_result["page_texts"] = list(ocr_results)
        # Retain the exact first-pass transcription used for splitting. Later
        # source review can check its ranges without re-running page recognition.
        # Keep complete pages or no page cache; never certify truncated evidence.
        source_pages = []
        if sum(len(str(text or "")) for text in ocr_results) <= 500_000:
            figure_pages = (layout_result or native_figure_layout or {}).get("pages", [])
            for local_idx, page_num in enumerate(target_page_indices):
                page = next((item for item in figure_pages
                             if item["page_index"] == page_num), {})
                origin = ("furniture_only" if local_idx in furniture_pages else
                          "mineru_vision" if joint_page_results.get(page_num, {}).get("used_mineru") else
                          "regional_vision" if local_idx in regional_plans else
                          "joint_vision" if page_num in joint_page_results else
                          "ocr" if local_idx in all_ocr_indices else
                          "native_repaired" if inspector_pages.get(page_num, {}).get("native_repair", {}).get("status") == "repaired"
                          else "native")
                source_pages.append({"page_number": page_num + 1, "origin": origin,
                                     "markdown": str(ocr_results[local_idx] or ""),
                                     "figures": page.get("figures", [])})
            DOCUMENT_TASKS.update(task_id, pdf_source_pages=source_pages)
        full_latex_content = merge_pdf_page_texts(ocr_results)
        if not full_latex_content.strip():
            raise ValueError("所选 PDF 页面未能提取出可解析的文字内容。")

        return full_latex_content, inspector_result.get("_native_source_review_evidence"), {
            index: item.get("_transcription_witness") for index, item in joint_page_results.items()
        }

    def register_figure_asset(path):
        temp_assets.append(path)
        if not DOCUMENT_TASKS.add_temp_asset(task_id, path):
            raise TaskCancelled("PDF 任务已移除。")
        check_pdf_cancelled()

    try:
        check_pdf_cancelled()
        if split_retry is None:
            prepared = prepare_for_splitting()
            if prepared is None:
                return
            full_latex_content, native_evidence, witnesses = prepared
        else:
            temp_assets = list(split_retry["temp_assets"])
            document_input = (DOCUMENT_TASKS.snapshot(task_id) or {}).get("document_input") or {}
            if (split_retry.get("task_id") != task_id or split_retry.get("binding") != source_binding(document_input)
                    or split_retry.get("source_sha256") != hashlib.sha256(file_bytes).hexdigest()
                    or split_retry.get("asset_hashes") != _pdf_split_asset_hashes(
                        split_retry["asset_hashes"], check_cancelled=check_pdf_cancelled)):
                raise ValueError("原识图结果或图像已变化，请重新上传 PDF。")
            full_latex_content = split_retry["full_source"]
            layout_result = split_retry["layout"]
            native_figure_layout = split_retry.get("native_figure_layout")
            ocr_results = split_retry["page_texts"]
            source_pages = split_retry["source_pages"]
            target_page_indices = split_retry["page_indices"]
            page_urls = split_retry["page_urls"]
            diagnostics = split_retry["diagnostics"]
            diagnostics["pdf_split_resumed"] = {
                "reused_pages": len(target_page_indices),
                "previous_calls": ((diagnostics.get("pdf_split_resumed") or {}).get("previous_calls", 0)
                                   + (diagnostics.get("pdf_splitting") or {}).get("calls", 0)),
            }
            # A failed validation or postprocessing error cannot reuse an old receipt.
            DOCUMENT_TASKS.update(task_id, pdf_split_resume_state=None)

        DOCUMENT_TASKS.update(
            task_id,
            status="ai_splitting",
            progress=80,
            log="文本与公式准备就绪！正在调用大模型拆解题目与标注属性...",
        )
        DOCUMENT_TASKS.check_cancelled(task_id)

        task = DOCUMENT_TASKS.snapshot(task_id) or {}
        options = (task.get("document_input") or {}).get("options") or {}
        paper_title = str(options.get("paper_title") or "").strip()
        if not paper_title:
            paper_title = extract_title_from_latex(full_latex_content) or os.path.splitext(filename)[0]
        source_content = (re.sub(r"<!-- QSMITH_PDF_PAGE:\d+ -->", "", full_latex_content)
                          if layout_result is not None else full_latex_content)
        locked_source, math_locks = (
            lock_visible_math(source_content, task_id.replace("-", "")[:16])
            if layout_result is not None else (source_content, {}))
        if layout_result is not None:
            diagnostics["math_locks_created"] = len(math_locks)
        retain_split_input(source_content, locked_source)
        if split_retry is not None and split_retry["model_source_sha256"] != hashlib.sha256(
                locked_source.encode("utf-8")).hexdigest():
            raise ValueError("原拆题输入已变化，请重新上传 PDF。")

        source_assets = {}
        for page in (layout_result or {}).get("pages", []):
            for figure in page.get("figures", []):
                url = figure.get("image_path")
                if isinstance(url, str):
                    source_assets[url] = str(resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
                        url_prefix=UPLOAD_DIR_REL))

        def full_split(*, max_attempts, preserve_source_answers):
            nonlocal retry_material
            # Only the request itself can make this phase eligible for retry.
            # Use the complete source and asset receipts of that request.
            if PDF_CLOUD_ONLY and task.get("document_input"):
                material = {
                    "full_source": full_latex_content, "layout": layout_result,
                    "native_figure_layout": native_figure_layout,
                    "page_texts": ocr_results, "source_pages": source_pages,
                    "page_indices": target_page_indices, "page_urls": page_urls,
                    "temp_assets": temp_assets,
                }
                if len(json.dumps(material, ensure_ascii=False).encode("utf-8")) <= PDF_SPLIT_RETRY_MAX_BYTES:
                    try:
                        asset_hashes = _pdf_split_asset_hashes(
                            [*page_urls, *source_assets], check_cancelled=check_pdf_cancelled)
                    except (OSError, ValueError):
                        # A cache receipt is optional on the first attempt.
                        # Resume itself validates every asset before any POST.
                        pass
                    else:
                        retry_material = {
                            **material, "task_id": task_id,
                            "binding": source_binding(task["document_input"]),
                            "source_sha256": hashlib.sha256(file_bytes).hexdigest(),
                            "model_source_sha256": hashlib.sha256(locked_source.encode("utf-8")).hexdigest(),
                            "asset_hashes": asset_hashes,
                        }
            return parse_paper_text_internal(
                locked_source, False, diagnostics=diagnostics, pdf_retry=True,
                preserve_source_answers=preserve_source_answers, pdf_max_attempts=max_attempts,
                check_cancelled=check_pdf_cancelled, report_attempt=report_pdf_split_attempt,
                course_id=task_course["id"] if task_course else None,
                curriculum_id=task_curriculum_id,
                **({"model_config": pdf_parse_model} if pdf_parse_model else {}))

        pdf_preserved_indices = frozenset()
        if layout_result is not None:
            if split_retry is None:
                from qsmith.ingestion.pdf.pdf_hybrid_request import prepare_pdf_task_plan, request_pdf_hybrid
                from qsmith.ingestion.pdf.pdf_hybrid_plan import pdf_hybrid_plan_diagnostics

                pdf_plan = prepare_pdf_task_plan(source_content, diagnostics, source_pages=source_pages,
                    layout_result=layout_result, task_id=task_id, generation=0,
                    source_document_sha256=hashlib.sha256(file_bytes).hexdigest(),
                    native_evidence=native_evidence, witnesses=witnesses,
                    transcript_normalizer=process_ocr_illustrations, figure_assets=source_assets)
                diagnostics["pdf_hybrid"] = pdf_hybrid_plan_diagnostics(pdf_plan)
                if (pdf_plan["mode"] in {"hybrid", "whole_metadata"}
                        and not (task_course and task_course["subject"] == "physics")):
                    parse_model = pdf_parse_model or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
                    hybrid_result = request_pdf_hybrid(
                        pdf_plan, task_curriculum or get_current_curriculum(),
                        provider=resolve_text_provider(parse_model), post=post_chat_completion, diagnostics=diagnostics,
                        normalize_fillin=normalize_fillin_macro, task_id=task_id, generation=0,
                        check_cancelled=check_pdf_cancelled,
                        full_source_fallback=lambda: full_split(max_attempts=1, preserve_source_answers=True))
                    parsed_questions = hybrid_result.questions
                    pdf_preserved_indices = hybrid_result.preserved_indices
                    diagnostics["pdf_hybrid"]["partial"] = hybrid_result.partial
                else:
                    parsed_questions = full_split(max_attempts=2, preserve_source_answers=True)
            else:
                parsed_questions = full_split(max_attempts=1, preserve_source_answers=True)
            DOCUMENT_TASKS.check_cancelled(task_id)
            staged = copy.deepcopy(parsed_questions) if pdf_preserved_indices else parsed_questions
            diagnostics.update(reconcile_visible_math(staged, math_locks, source_content))
            if pdf_preserved_indices:
                for index, candidate in enumerate(staged):
                    if index not in pdf_preserved_indices:
                        parsed_questions[index] = candidate
                    elif candidate.get("source_review"):
                        parsed_questions[index]["source_review"] = candidate["source_review"]
            finalize_source_answers(parsed_questions, source_content)
            diagnostics["pdf_source_field_protection"] = enforce_source_fields(parsed_questions, source_content, layout_result)
            diagnostics["pdf_tabular_choice_options"] = normalize_tabular_choice_options(parsed_questions)
            # 题组共用材料在来源核对之后、版面复核之前补齐，后面按图引用
            # 定位的复核与共享图复制都能看到最终正文。
            from qsmith.ingestion.pdf.pdf_question_groups import expand_shared_pdf_groups

            try:
                diagnostics["pdf_question_groups"] = expand_shared_pdf_groups(
                    parsed_questions, source_content, math_locks,
                    diagnostics.get("source_matches") or [],
                    page_texts=ocr_results, page_indices=target_page_indices)
            except Exception as group_error:  # 补齐失败不改变原有拆分结果
                diagnostics["pdf_question_groups"] = {
                    "status": "error", "error": f"{type(group_error).__name__}: {group_error}"}
                print(f"[PDF 题组] 共用材料补齐失败，保留原拆分结果：{group_error!r}")
            apply_pdf_layout_reviews(parsed_questions, layout_result, diagnostics)
            isolate_shared_pdf_figures(
                parsed_questions, layout_result, output_dir=Path(TMP_UPLOAD_DIR),
                url_prefix=f"/{UPLOAD_DIR_REL}/tmp", register_asset=register_figure_asset,
                check_cancelled=check_pdf_cancelled,
            )
        else:
            parsed_questions = full_split(max_attempts=1 if split_retry else 2, preserve_source_answers=False)
            diagnostics["pdf_tabular_choice_options"] = normalize_tabular_choice_options(parsed_questions)
        if native_figure_layout is not None:
            apply_pdf_layout_reviews(parsed_questions, native_figure_layout, diagnostics)
            isolate_shared_pdf_figures(
                parsed_questions, native_figure_layout, output_dir=Path(TMP_UPLOAD_DIR),
                url_prefix=f"/{UPLOAD_DIR_REL}/tmp", register_asset=register_figure_asset,
                check_cancelled=check_pdf_cancelled,
            )
        DOCUMENT_TASKS.check_cancelled(task_id)
        final_questions = post_process_pdf_parsed_questions(
            parsed_questions,
            paper_title,
            task_id,
            None if layout_result is not None else ocr_results,
            preserved_indices=pdf_preserved_indices,
        )
        _apply_task_independent_answer_document(
            task_id,
            final_questions,
            diagnostics,
            temp_assets=temp_assets,
            pdf_strategy=pdf_strategy,
            whole_page_ocr_dpi=whole_page_ocr_dpi,
            model_config=pdf_parse_model,
            check_cancelled=check_pdf_cancelled,
        )
        if native_figure_layout is not None:
            refresh_pdf_review_items(final_questions, native_figure_layout, diagnostics)
        from qsmith.ingestion.pdf.pdf_source_numbers import mark_incomplete_page_start
        mark_incomplete_page_start(final_questions, source_content, diagnostics)
        for question in final_questions:
            for field in ("content", "answer_markdown"):
                text = question.get(field)
                if not text:
                    continue
                question[field], _, unresolved = clean_empty_fraction_wrappers(text)
                if unresolved:
                    review = question.setdefault("source_review", {})
                    review["required"] = True
                    hint = "公式存在无法从已有内容恢复的空分母，请对照原页核对。"
                    if hint not in review.setdefault("reasons", []):
                        review["reasons"].append(hint)
        if layout_result is not None:
            from qsmith.ingestion.pdf.pdf_symbol_risks import annotate_pdf_symbol_risks
            annotate_pdf_symbol_risks(final_questions, diagnostics)
            # Refresh explanations only: reapplying layout attachment here
            # would undo the independently cloned image identity above.
            refresh_pdf_review_items(final_questions, layout_result, diagnostics)
            if pdf_verify_suspicions and diagnostics.get("source_review_count"):
                preview = {}
                if PDF_CLOUD_ONLY and recovery is None and final_questions:
                    for index, question in enumerate(final_questions):
                        question["pdf_review_card_id"] = f"{task_id}-{index}"
                    preview = {"pdf_review_preview": True, "data": copy.deepcopy(final_questions)}
                review_updated = DOCUMENT_TASKS.update(
                    task_id, status="source_verification", progress=90,
                    **preview,
                    log="正在对照原页核验疑点，发现明确差异后将尝试修正并复核...",
                    diagnostics=copy.deepcopy(diagnostics),
                )
                review_preview_published = bool(preview and review_updated)
                acquired = False
                try:
                    from qsmith.ingestion.pdf.pdf_source_verify import verify_pdf_source_suspicions
                    while not acquired:
                        DOCUMENT_TASKS.check_cancelled(task_id)
                        acquired = PDF_OCR_SEMAPHORE.acquire(timeout=0.25)
                    diagnostics["pdf_source_verification"] = verify_pdf_source_suspicions(
                        final_questions, diagnostics, page_urls,
                        [number + 1 for number in target_page_indices],
                        source_pages=source_pages,
                        candidate_image_paths=list(temp_assets),
                        progress=lambda message: DOCUMENT_TASKS.update(task_id, log=message),
                        check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
                    )
                except TaskCancelled:
                    raise
                except Exception as exc:
                    diagnostics["pdf_source_verification"] = {
                        "status": "failed", "pending": diagnostics.get("source_review_count", 0),
                        "notes": [f"原页核验未完成（{type(exc).__name__}），已保留拆题结果和原核对提示。"],
                    }
                finally:
                    if acquired:
                        PDF_OCR_SEMAPHORE.release()
            else:
                diagnostics["pdf_source_verification"] = {
                    "status": "no_candidates" if pdf_verify_suspicions else "disabled",
                    "calls": 0, "checked": 0, "confirmed": 0,
                    "pending": diagnostics.get("source_review_count", 0),
                    "skipped": 0, "usage": {},
                }
        if layout_result is not None and diagnostics.get("pdf_source_verification", {}).get("checked"):
            # Verification may offer a repair, but cannot replace physically
            # bound option tables or already acquired printed answer blocks.
            enforced = enforce_source_fields(final_questions, source_content, layout_result)
            if any(enforced.values()):
                diagnostics["pdf_source_fields_reapplied"] = enforced
            reapplied_tabular = normalize_tabular_choice_options(final_questions)
            if reapplied_tabular.get("normalized"):
                diagnostics["pdf_tabular_choice_options_reapplied"] = reapplied_tabular
        DOCUMENT_TASKS.check_cancelled(task_id)
        if recovery is not None:
            final_questions, uncertain = merge_recovered_questions(recovery.get("cards") or [], final_questions,
                full_latex_content, source_sha256=hashlib.sha256(file_bytes).hexdigest())
            recovery.update(cards=copy.deepcopy(final_questions), phase="complete", failed_pages=[],
                            quarantined_ranges=uncertain)
            diagnostics["pdf_partial_checkpoint"] = checkpoint_summary(recovery)
            DOCUMENT_TASKS.update(task_id, pdf_resume_state=recovery)
        separate_formula_notices(final_questions)
        make_source_review_advisory(final_questions, diagnostics)
        review_missing_formula_notices(final_questions, source_content, diagnostics)
        rejected_count = diagnostics.get("pdf_question_validation", {}).get("rejected_count", 0)
        partial = bool(diagnostics.get("pdf_hybrid", {}).get("partial") or rejected_count
                       or diagnostics.get("pdf_page_start_boundary", {}).get("incomplete"))
        if recovery is not None and recovery.get("quarantined_ranges"):
            partial = True
        completion_log = (f"PDF 已保留 {len(final_questions)} 道完整题目；部分疑点题组仍需校对，未处理范围已保留，可展开原文与未匹配题段核对。"
                          if partial else "拆分完成，可选择题目导入；原文和配图说明可按需展开查看。")
        if rejected_count:
            completion_log = (f"PDF 已保留 {len(final_questions)} 道可用题目；模型返回的 {rejected_count} 项因题干或答案格式无效未接收，"
                              "请对照原 PDF 页面核对是否漏题。")
        # Preview-time manual crops register directly with the task manager.
        # The manager's list is authoritative once the cards are visible.
        final_assets = {} if review_preview_published else {"temp_assets": list(temp_assets)}
        completed = DOCUMENT_TASKS.complete(
            task_id,
            log=completion_log,
            partial=partial,
            data=final_questions,
            pdf_review_preview=False,
            generate_answers=generate_answers,
            page_images=list(page_urls),
            page_numbers=[number + 1 for number in target_page_indices],
            document_type="pdf", diagnostics=diagnostics, **final_assets,
        )
        if not completed and not review_preview_published:
            _delete_task_temp_assets(temp_assets)
    except TaskCancelled:
        if not review_preview_published:
            _delete_task_temp_assets(temp_assets)
    except Exception as ex:
        retry_state = None
        if (retry_material is not None and isinstance(ex, PDFVisionRequestError)
                and isinstance(ex.__cause__, ValueError) and getattr(ex.__cause__, "retryable", False)
                and ex.attempts and ex.attempts[-1].get("stage") == "paper_split"):
            retry_state = {**retry_material, "diagnostics": copy.deepcopy(diagnostics)}
        # Keep source pages and completed transcripts available for inspection
        # after a failed page. The task's normal expiry owns asset cleanup.
        evidence = source_pages
        if evidence is None:
            evidence = [{"page_number": page_num + 1, "markdown": str(ocr_results[index] or ""),
                         "status": "completed" if ocr_results[index] else "failed"}
                        for index, page_num in enumerate(target_page_indices) if index < len(ocr_results)]
            evidence = evidence if sum(len(item["markdown"]) for item in evidence) <= 500_000 else None
        DOCUMENT_TASKS.fail(
            task_id,
            f"PDF 智能拆解解析失败: {str(ex)}",
            document_type="pdf", pdf_split_resume_state=retry_state,
            diagnostics=copy.deepcopy(diagnostics), pdf_source_pages=evidence,
            page_images=list(page_urls), page_numbers=[number + 1 for number in target_page_indices[:len(page_urls)]],
            **({} if review_preview_published else {"temp_assets": list(temp_assets)}),
        )
    finally:
        tmp_pdf_path.unlink(missing_ok=True)


def parse_page_range(range_str: str, total_pages: int) -> list:
    """
    解析用户输入的页码范围字符串（1-indexed），转换为包含 0-indexed 页面索引的列表。
    支持格式如 "1-5", "1,3,5", "1-3,5,7-9"。
    """
    if total_pages <= 0:
        raise ValueError("PDF 没有有效页面。")
    if not range_str or not range_str.strip():
        return list(range(total_pages))

    pages = set()
    parts = str(range_str).replace(" ", "").split(",")
    for part in parts:
        if not part:
            raise ValueError("页码范围格式无效。")
        if "-" in part:
            sub_parts = part.split("-")
            if len(sub_parts) != 2:
                raise ValueError("页码范围格式无效。")
            try:
                start = int(sub_parts[0])
                end = int(sub_parts[1])
            except ValueError as exc:
                raise ValueError("页码范围必须使用数字。") from exc
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"页码范围必须位于 1 到 {total_pages}。")
            pages.update(range(start - 1, end))
        else:
            try:
                page_number = int(part)
            except ValueError as exc:
                raise ValueError("页码范围必须使用数字。") from exc
            if page_number < 1 or page_number > total_pages:
                raise ValueError(f"页码范围必须位于 1 到 {total_pages}。")
            pages.add(page_number - 1)

    if not pages:
        raise ValueError("页码范围不能为空。")
    return sorted(pages)


# ----------------- PDF Upload & Task Routing Endpoints -----------------

def _queue_document_upload(content, filename, document_type, client_request_id, options,
                           function, call_args, function_kwargs=None, *,
                           answer_bytes=None, answer_filename=""):
    """One request identity owns one immutable upload and one dispatch."""
    if answer_bytes is not None and not isinstance(answer_bytes, bytes):
        raise HTTPException(status_code=400, detail="独立答案文档内容无效。")
    with DOCUMENT_TASKS._request_lock:
        if client_request_id:
            with DOCUMENT_TASKS._lock:
                previous_id = next((identifier for identifier, record in DOCUMENT_TASKS._records.items()
                                    if record.state.get("client_request_id") == client_request_id), None)
            previous = DOCUMENT_TASKS.snapshot(previous_id) if previous_id else None
            if previous is not None:
                source = previous.get("document_input") or {}
                previous_answer = source.get("answer_source")
                answer_matches = (
                    isinstance(previous_answer, dict)
                    and previous_answer.get("sha256") == hashlib.sha256(answer_bytes).hexdigest()
                    and previous_answer.get("bytes") == len(answer_bytes)
                    and previous_answer.get("filename") == answer_filename
                ) if answer_bytes is not None else not previous_answer
                if (source.get("sha256") != hashlib.sha256(content).hexdigest()
                        or source.get("bytes") != len(content) or source.get("filename") != filename
                        or source.get("document_type") != document_type or source.get("options") != options
                        or not answer_matches):
                    raise HTTPException(status_code=409, detail="本次上传标识已绑定其他文件或设置，请重新选择文件。")
                return {"status": "success", "task_id": previous_id, "client_request_id": client_request_id,
                        **({"project_id":previous["project_id"]} if previous.get("project_id") else {})}
        project_id = None
        if (document_type == "pdf" and DOCUMENT_PROJECTS and not PDF_CLOUD_ONLY
                and answer_bytes is None):
            digest = hashlib.sha256(content).hexdigest()
            existing = next((row for row in DOCUMENT_PROJECTS.find_existing(digest)
                             if row.get("options") == options), None)
            if existing:
                project_id = existing["project_id"]
                DOCUMENT_PROJECTS.touch(project_id)
                live = DOCUMENT_TASKS.snapshot(existing.get("task_id")) if existing.get("task_id") else None
                if live:
                    return {"status":"success","task_id":existing["task_id"],"project_id":project_id,
                            "reused_project":True,"client_request_id":client_request_id}
                return {**_dispatch_document_project(project_id),"reused_project":True,
                        "client_request_id":client_request_id}
        task_id = str(uuid.uuid4())
        if document_type == "pdf" and DOCUMENT_PROJECTS and not PDF_CLOUD_ONLY:
            try:
                project_course = require_question_course(
                    options.get("course_id") or "cn_hs_math",
                )
                _resolved, project_curriculum = course_curriculum_tree(
                    project_course, options.get("curriculum_id"),
                )
                project = DOCUMENT_PROJECTS.create(
                    content, filename, options, project_curriculum, task_id,
                )
                project_id = project["project_id"]
            except DocumentProjectError as exc:
                raise HTTPException(400, str(exc)) from exc
        source_input = _register_document_input(task_id, content, document_type, filename, **options)
        if answer_bytes is not None:
            if not answer_filename:
                raise HTTPException(status_code=400, detail="独立答案文档缺少文件名。")
            source_input["answer_source"] = _register_document_answer_input(
                task_id, answer_bytes, answer_filename, document_type,
            )
        try:
            DOCUMENT_TASKS.create(task_id, status="pending", document_type=document_type, temp_assets=[],
                log="任务已排队，正在准备提取题目与配图...", client_request_id=client_request_id,
                document_input=source_input, **({"project_id":project_id} if project_id else {}))
            if DOCUMENT_TASKS.request_cancelled(client_request_id):
                DOCUMENT_TASKS.cancel(task_id)
            else:
                try:
                    DOCUMENT_TASKS.submit(
                        task_id, function, task_id, content, filename,
                        *call_args, **(function_kwargs or {}),
                    )
                except ValueError:
                    if not DOCUMENT_TASKS.is_cancelled(task_id):
                        raise
        except TaskQueueFull as exc:
            DOCUMENT_TASKS.remove(task_id)
            DOCUMENT_TASK_INPUTS.pop(task_id, None)
            DOCUMENT_TASK_ANSWERS.pop(task_id, None)
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        return {"status": "success", "task_id": task_id, "client_request_id": client_request_id,
                **({"project_id":project_id,"project_revision":0,"expires_at":project["expires_at"]} if project_id else {})}


PDF_MINERU_FIGURE_MODES = frozenset({"system", "mineru", "existing"})
PDF_OCR_ENGINES = frozenset({"existing", "mineru"})
PDF_OPTIONAL_SETTINGS = frozenset({"whole_page_ocr_dpi", "pdf_mineru_figures", "pdf_ocr_engine", "pdf_parse_model"})


def _valid_pdf_split_model(value):
    return isinstance(value, str) and (not value or bool(re.fullmatch(
        r"(?:DEEPSEEK|SILICONFLOW|BAILIAN|ZHONGZHAN_GPT|ZHONGZHAN_CLAUDE|MAGPIE)/[A-Za-z0-9_.:/()\-]{1,160}", value
    )))




@serialize_asset_lifecycle
def _delete_task_temp_assets(paths: list) -> int:
    """Retain task files recoverably so old drafts and result URLs still work."""
    removed = 0
    tmp_root = Path(TMP_UPLOAD_DIR).resolve()
    # Old clients/databases may still contain durable references into tmp.
    # Keep them in place for exports and full backups as well as HTTP reads.
    from qsmith.storage.database import SessionLocal
    try:
        with SessionLocal() as db:
            referenced = _referenced_question_assets(db)
        if DOCUMENT_PROJECTS:
            for url in DOCUMENT_PROJECTS.referenced_assets():
                try:
                    referenced.add(resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
                        url_prefix=UPLOAD_DIR_REL, require_file=False))
                except AssetSecurityError:
                    pass
    except Exception as exc:
        print(f"[Storage Retention] Could not verify task image references; kept files ({type(exc).__name__}).")
        return 0
    for url in paths or []:
        try:
            full_path = resolve_upload_asset(
                str(url),
                uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL,
                require_file=False,
            )
        except AssetSecurityError:
            continue
        if full_path.parent != tmp_root or full_path in referenced:
            continue
        if full_path.is_file():
            try:
                removed += int(quarantine_asset(
                    str(url), uploads_dir=UPLOAD_DIR,
                    url_prefix=UPLOAD_DIR_REL, reason="document-task-expired-or-cancelled",
                ))
            except (OSError, AssetLifecycleError):
                pass
    return removed


_WORD_HEADING_OWNERSHIP_RULE = (
    "【无编号小标题的分节】:\n"
    "新小节不是上一题答案与解析的补充，不得并入上一题的 `content` 或 `answer_markdown`。"
    "符合下列保留规则的题组或小问作为独立条目。判断题的 `(√)`、`(×)` 等答案标记必须从 `content` 移除并保留在 `answer_markdown`。"
    "「章节导学」「素养目标」表以及「情境导入」中的纯情境引入文字不生成题目，也不得并入上一题的答案。"
    "「易错辨析」中的判断题组（含 ×/√）和讨论小问必须保留；以「提示」给出答案的讨论小问、"
    "求合力/求大小的推导题也必须保留。"
    "「知识点填空」整块只输出一条 `fill_in_blank`，不要按内部 1./2./3. 拆成多题。"
    "真实选择题、判断题、填空题和解答题仍按原题号独立输出。"
)


def run_docx_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    docx_verify_suspicions: bool = True,
    resume_state: dict | None = None,
    course_id=None,
    curriculum_id=None,
):
    temp_assets = []
    diagnostics = {}
    task_course = require_question_course(course_id) if course_id else None
    task_curriculum = None
    task_curriculum_id = None
    if task_course and task_course["subject"] == "physics":
        task_curriculum_id = resolve_course_curriculum(task_course, curriculum_id)
        _, task_curriculum = course_curriculum_tree(
            task_course, task_curriculum_id,
        )
    try:
        DOCUMENT_TASKS.check_cancelled(task_id)
        from qsmith.ingestion.word import doc_convert
        if not doc_convert.is_docx_bytes(file_bytes):
            DOCUMENT_TASKS.update(
                task_id,
                status="extracting_docx",
                progress=15,
                log="检测到旧版 Word (.doc)，正在安全转换为 .docx...",
                document_type="docx",
                temp_assets=[],
            )
            file_bytes = doc_convert.convert_doc_bytes_to_docx(file_bytes, filename=filename)
            DOCUMENT_TASKS.check_cancelled(task_id)
        DOCUMENT_TASKS.update(
            task_id,
            status="extracting_docx",
            progress=25,
            log="已接收 Word 试卷，正在安全提取 OMML 公式、文字与配图...",
            document_type="docx",
            temp_assets=[],
        )

        # 2. 安全提取 Word Markdown；资产先放入 tmp，入库时再晋升。
        docx_res = extract_docx_markdown(
            file_bytes,
            output_dir=TMP_UPLOAD_DIR,
            url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
            asset_prefix=f"word_{task_id}",
            include_source_asset_evidence=True,
            include_source_review_evidence=True,
        )
        temp_assets = docx_res.get("image_paths", [])
        if not docx_res.get("success") or not docx_res.get("markdown"):
            raise ValueError(docx_res.get("error") or "未能从 Word 文档中提取出有效试题内容！")

        img_count = docx_res.get("image_count", 0)
        diagnostics = docx_res.get("diagnostics", {})
        extraction_diagnostics = copy.deepcopy(diagnostics)
        extraction_review_evidence = docx_res.get("_source_review_evidence")
        source_document_sha256 = hashlib.sha256(file_bytes).hexdigest()
        diagnostics["word_extraction_warnings"] = list(diagnostics.get("warnings", []))
        raw_markdown_content = docx_res["markdown"]
        from qsmith.ingestion.word.docx_text_images import convert_text_images
        full_markdown_content, text_image_report = convert_text_images(
            raw_markdown_content, docx_res.get("_block_image_candidates") or [],
            diagnostics,
            known=(resume_state or {}).get("text_image_replacements"),
            check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
        )
        converted_count = diagnostics.get("omml_converted", 0) + diagnostics.get("mtef_converted", 0)
        review_count = diagnostics.get("review_required", 0)
        extraction_log = (
            f"Word 提取完成：{converted_count} 个公式已转换，{img_count} 张图片已保留"
            + ((f"，{review_count} 处提取疑点将在拆题后自动核验。" if docx_verify_suspicions
                else f"，{review_count} 处提取疑点，自动核验已关闭。") if review_count else "。")
        )
        if text_image_report["converted"]:
            extraction_log += f" 其中 {len(text_image_report['converted'])} 张文字图片已转为文本。"

        DOCUMENT_TASKS.check_cancelled(task_id)
        DOCUMENT_TASKS.update(
            task_id,
            status="ai_splitting",
            progress=70,
            log=extraction_log + " 正在调用教研模型拆题...",
            document_type="docx",
            diagnostics=diagnostics,
            temp_assets=list(temp_assets),
        )

        # 3. 智能提取标题与题目切片
        task_options = (DOCUMENT_TASKS.snapshot(task_id) or {}).get("document_input", {}).get("options", {})
        paper_title = task_options.get("paper_title") or os.path.splitext(filename)[0]
        auto_title = extract_title_from_latex(full_markdown_content)
        if auto_title and not task_options.get("paper_title"):
            paper_title = auto_title

        # Keep every formula visible in-place for the model's mathematical
        # understanding, while assigning an immutable ID. The model returns
        # the ID and the server restores the exact Word-extracted source.
        locked_markdown_content, math_locks = lock_visible_math(
            full_markdown_content,
            task_id.replace("-", "")[:16],
        )
        diagnostics["math_locks_created"] = len(math_locks)
        DOCUMENT_TASKS.check_cancelled(task_id)
        from qsmith.ingestion.word.word_hybrid_plan import build_word_hybrid_plan, word_hybrid_plan_diagnostics
        from qsmith.ingestion.word.word_hybrid_request import request_word_hybrid
        hybrid_plan = None
        preserved_indices = frozenset()
        if docx_res.get("_source_review_evidence") is not None:
            hybrid_plan = build_word_hybrid_plan(full_markdown_content, diagnostics,
                task_id=task_id, generation=0, source_document_sha256=hashlib.sha256(file_bytes).hexdigest(),
                min_metadata_source_fraction=0.5,
                asset_evidence=docx_res.get("_source_asset_evidence"),
                source_review_evidence=docx_res.get("_source_review_evidence"))
            diagnostics["word_hybrid"] = word_hybrid_plan_diagnostics(hybrid_plan)
        # Keep verified independent source bodies local. A single metadata-only
        # request can avoid copying every formula/image/answer through the LLM.
        # Ambiguous or damaged source structure continues through full splitting.
        source_plan = None
        try:
            source_plan = prepare_word_source_metadata(full_markdown_content, diagnostics,
                asset_evidence=docx_res.get("_source_asset_evidence"))
            if hybrid_plan is not None:
                if hybrid_plan["mode"] == "whole_metadata":
                    source_plan = hybrid_plan["_whole_source_metadata_plan"]
                elif source_plan["eligible"]:
                    source_plan["eligible"] = False
                    source_plan["fallback_reasons"] = hybrid_plan["global_reasons"] or ["native_scope_not_whole_reliable"]
            diagnostics["word_source_metadata"] = source_metadata_diagnostics(source_plan)
        except Exception as exc:
            # The optimization must never block an otherwise usable import.
            diagnostics["word_source_metadata"] = {
                "status": "fallback", "eligible": False, "calls": 0,
                "error_type": type(exc).__name__,
            }
        parsed_questions = None
        if resume_state:
            if resume_state.get("source_sha256") != source_document_sha256:
                raise ValueError("Word 原文件已变化，不能复用旧拆题结果。")
            if resume_state.get("raw_source_markdown",
                    resume_state.get("source_markdown")) != raw_markdown_content:
                raise ValueError("Word 提取内容已变化，不能复用旧拆题结果。")
            parsed_questions = copy.deepcopy(resume_state.get("split_questions"))
            preserved_indices = frozenset(resume_state.get("preserved_indices", []))
        if (parsed_questions is None and hybrid_plan is not None
                and hybrid_plan["mode"] == "hybrid"
                and not (task_course and task_course["subject"] == "physics")):
            parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
            result = request_word_hybrid(
                hybrid_plan, task_curriculum or get_current_curriculum(),
                provider=resolve_text_provider(parse_model), post=post_chat_completion, diagnostics=diagnostics,
                normalize_fillin=normalize_fillin_macro, task_id=task_id, generation=0,
                check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
                full_source_fallback=lambda: parse_paper_text_internal(
                    locked_markdown_content, False,
                    diagnostics=diagnostics, preserve_source_answers=True,
                    connection_retry=False,
                    check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
                    course_id=task_course["id"] if task_course else None,
                curriculum_id=task_curriculum_id,
                extra_system_rules=_WORD_HEADING_OWNERSHIP_RULE))
            parsed_questions = result.questions
            preserved_indices = result.preserved_indices
            diagnostics["word_hybrid"]["partial"] = result.partial
        if (parsed_questions is None and source_plan is not None
                and source_plan["eligible"]
                and not (task_course and task_course["subject"] == "physics")):
            parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
            try:
                parsed_questions = request_word_source_metadata(
                    source_plan, task_curriculum or get_current_curriculum(),
                    provider=resolve_text_provider(parse_model),
                    post=post_chat_completion, diagnostics=diagnostics,
                    normalize_fillin=normalize_fillin_macro,
                    check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
                )
            except TaskCancelled:
                raise
            except SourceMetadataNoFallbackError:
                raise
            except Exception as exc:
                diagnostics["word_source_metadata"].update(
                    status="fallback", error_type=type(exc).__name__,
                )
        if parsed_questions is None:
            DOCUMENT_TASKS.check_cancelled(task_id)
            fallback_kwargs = {"connection_retry": False,
                               "check_cancelled": lambda: DOCUMENT_TASKS.check_cancelled(task_id)}
            parsed_questions = parse_paper_text_internal(
                locked_markdown_content,
                False,  # Extract original answers; solve reviewed questions in the frontend.
                diagnostics=diagnostics,
                preserve_source_answers=True,
                **fallback_kwargs,
                course_id=task_course["id"] if task_course else None,
                curriculum_id=task_curriculum_id,
                extra_system_rules=_WORD_HEADING_OWNERSHIP_RULE,
            )
        # Keep a bounded task-local baseline before local validation. A local
        # post-processing failure must not erase the already paid split output.
        # This is not a cross-upload model cache and is never a normal log entry.
        word_source_cache = {
            "source_markdown": full_markdown_content,
            "raw_source_markdown": raw_markdown_content,
            "text_image_replacements": text_image_report["replacements"],
            "split_questions": parsed_questions,
            "source_sha256": hashlib.sha256(file_bytes).hexdigest(),
            "preserved_indices": sorted(preserved_indices),
        }
        DOCUMENT_TASKS.update(task_id, docx_resume_state=copy.deepcopy(word_source_cache))
        if len(json.dumps(word_source_cache, ensure_ascii=False)) <= 500_000:
            DOCUMENT_TASKS.update(task_id, docx_source_cache=copy.deepcopy(word_source_cache))
        staged = copy.deepcopy(parsed_questions) if preserved_indices else parsed_questions
        lock_report = reconcile_visible_math(staged, math_locks, full_markdown_content)
        if preserved_indices:
            for index, candidate in enumerate(staged):
                if index not in preserved_indices:
                    parsed_questions[index] = candidate
                    continue
                original = parsed_questions[index]
                changed = any(original.get(field) != candidate.get(field) for field in ("content", "answer_markdown"))
                if candidate.get("source_review"):
                    original["source_review"] = candidate["source_review"]
                if changed:
                    review = original.setdefault("source_review", {})
                    review["required"] = True
                    review.setdefault("reasons", []).append("全卷来源比对未唯一对应，已保留局部认证原文，请对照原卷核对。")
        previous_warnings = list(diagnostics.get("warnings", []))
        diagnostics.update(lock_report)
        diagnostics["warnings"] = previous_warnings + lock_report.get("warnings", [])
        from qsmith.ingestion.word.word_structure import apply_teacher_structure

        for question in parsed_questions:
            if not question.get("source"):
                question["source"] = paper_title
        parsed_questions = apply_teacher_structure(parsed_questions, full_markdown_content, diagnostics)
        index_map = diagnostics.get("word_teacher_structure", {}).get("index_map", {})
        remapped_matches = []
        for match in diagnostics.get("source_matches", []):
            old_index = match.get("question_index")
            new_index = index_map.get(old_index) if isinstance(old_index, int) else None
            if new_index is not None:
                remapped_matches.append({**match, "question_index": new_index})
        diagnostics["source_matches"] = remapped_matches
        lock_review = diagnostics.get("math_lock_review")
        if isinstance(lock_review, dict):
            for item in lock_review.get("items", []):
                if isinstance(item.get("question_indices"), list):
                    item["question_indices"] = [
                        index_map[index] for index in item["question_indices"]
                        if index_map.get(index) is not None
                    ]
        if preserved_indices:
            preserved_indices = frozenset(
                index_map[index] for index in preserved_indices
                if index_map.get(index) is not None
            )
        finalize_source_answers(parsed_questions, full_markdown_content)
        diagnostics["source_review_count"] = sum(
            bool(q.get("source_review", {}).get("required")) for q in parsed_questions
        )

        DOCUMENT_TASKS.check_cancelled(task_id)
        if preserved_indices:
            final_questions = post_process_pdf_parsed_questions(
                parsed_questions, paper_title, task_id, [full_markdown_content], preserved_indices=preserved_indices)
        elif diagnostics["word_source_metadata"].get("status") == "used":
            final_questions = post_process_pdf_parsed_questions(
                parsed_questions, paper_title, task_id, [full_markdown_content],
                source_body_preserved=True,
            )
        else:
            final_questions = post_process_pdf_parsed_questions(parsed_questions, paper_title, task_id, [full_markdown_content])
        _apply_task_independent_answer_document(
            task_id,
            final_questions,
            diagnostics,
            temp_assets=temp_assets,
            check_cancelled=lambda: DOCUMENT_TASKS.check_cancelled(task_id),
        )
        prepare_word_extraction_reviews(
            final_questions, diagnostics, full_markdown_content,
            extraction_diagnostics=extraction_diagnostics,
            source_review_evidence=extraction_review_evidence,
            source_document_sha256=source_document_sha256,
        )
        word_page_evidence = None
        if docx_verify_suspicions and diagnostics.get("source_review_count"):
            def check_word_cancelled():
                DOCUMENT_TASKS.check_cancelled(task_id)

            def register_word_page(path):
                temp_assets.append(path)
                DOCUMENT_TASKS.update(task_id, temp_assets=list(temp_assets))

            DOCUMENT_TASKS.update(
                task_id, status="source_verification", progress=90,
                log="正在将原 Word 渲染成页面，仅对剩余疑点进行原文核验...",
                diagnostics=diagnostics,
            )
            acquired = False
            try:
                from qsmith.ingestion.word.docx_source_evidence import prepare_docx_source_evidence
                from qsmith.ingestion.word.docx_source_verify import verify_docx_source_suspicions

                evidence = prepare_docx_source_evidence(
                    file_bytes, output_dir=Path(TMP_UPLOAD_DIR), url_prefix=f"/{UPLOAD_DIR_REL}/tmp",
                    task_id=task_id, register_asset=register_word_page, check_cancelled=check_word_cancelled,
                )
                DOCUMENT_TASKS.update(task_id, docx_source_evidence=evidence)
                if evidence.get("status") == "ready" and evidence.get("page_images"):
                    word_page_evidence = evidence
                while not acquired:
                    check_word_cancelled()
                    acquired = PDF_OCR_SEMAPHORE.acquire(timeout=0.25)
                diagnostics["docx_source_verification"] = verify_docx_source_suspicions(
                    final_questions, diagnostics, full_markdown_content, evidence,
                    candidate_image_paths=list(temp_assets),
                    progress=lambda message: DOCUMENT_TASKS.update(task_id, log=message),
                    check_cancelled=check_word_cancelled,
                )
            except TaskCancelled:
                raise
            except Exception as exc:
                # Optional verification must never discard the completed split
                # or manufacture a successful review when its preparation fails.
                pending = sum(bool(q.get("source_review", {}).get("required")) for q in final_questions)
                diagnostics["source_review_count"] = pending
                diagnostics["docx_source_verification"] = {
                    "status": "failed", "pending": pending,
                    "notes": [f"原文核验未完成（{type(exc).__name__}），已保留拆题结果和原核对提示。"],
                    "visual_verification_performed": False, "verified": False,
                    "skipped_reason": f"原文核验未完成（{type(exc).__name__}），未进行视觉核验。",
                }
            finally:
                if acquired:
                    PDF_OCR_SEMAPHORE.release()
        else:
            diagnostics["docx_source_verification"] = {
                "status": "no_candidates" if docx_verify_suspicions else "disabled",
                "calls": 0, "checked": 0, "confirmed": 0,
                "pending": diagnostics.get("source_review_count", 0), "usage": {},
                "visual_verification_performed": False, "verified": False,
                "skipped_reason": ("没有可自动核验的疑点题，未进行视觉核验。"
                                   if docx_verify_suspicions else "未开启视觉核验。"),
            }
        finalize_word_extraction_reviews(
            final_questions, diagnostics, full_markdown_content,
            extraction_diagnostics=extraction_diagnostics,
            source_review_evidence=extraction_review_evidence,
            source_document_sha256=source_document_sha256,
        )
        separate_formula_notices(final_questions)
        make_source_review_advisory(final_questions, diagnostics)
        diagnostics["import_classification"] = summarize_import_classifications(final_questions)
        DOCUMENT_TASKS.check_cancelled(task_id)
        partial = bool(diagnostics.get("word_hybrid", {}).get("partial"))
        completion_log = (f"Word 已保留 {len(final_questions)} 道完整题目；部分疑点题组仍需校对，未处理范围已保留，可展开原文与未匹配题段核对。"
                          if partial else "Word 拆分完成，可选择题目导入；原文说明可按需展开查看。")
        page_kwargs = {}
        if word_page_evidence:
            page_kwargs = {
                "page_images": list(word_page_evidence["page_images"]),
                "page_numbers": list(word_page_evidence.get("page_numbers") or []),
            }
        completed = DOCUMENT_TASKS.complete(
            task_id,
            log=completion_log,
            partial=partial,
            data=final_questions,
            generate_answers=generate_answers,
            document_type="docx",
            diagnostics=diagnostics,
            temp_assets=list(temp_assets),
            **page_kwargs,
        )
        if not completed:
            _delete_task_temp_assets(temp_assets)
    except TaskCancelled:
        _delete_task_temp_assets(temp_assets)
    except Exception as ex:
        _delete_task_temp_assets(temp_assets)
        DOCUMENT_TASKS.fail(
            task_id,
            f"Word 试卷拆解失败: {str(ex)}",
            document_type="docx",
            diagnostics=diagnostics,
        )











def _restore_document_project_asset(url):
    """Old task TTL may have retired pixels before the project was adopted."""
    path = resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
                               url_prefix=UPLOAD_DIR_REL, require_file=False)
    if not path.exists():
        from qsmith.storage.asset_lifecycle import restore_asset
        restore_asset(path, uploads_dir=UPLOAD_DIR)
    return path


@project_dispatch_guard(lambda: DOCUMENT_TASKS, lambda: DOCUMENT_PROJECTS)
def _dispatch_document_project(project_id, analyze=False):
    service = _document_project_service()
    if not service:
        raise HTTPException(404,"本地工程服务未启用。")
    metadata = DOCUMENT_PROJECTS.touch(project_id)
    previous = DOCUMENT_PROJECTS.load_task(project_id)
    old_task_id = metadata.get("task_id")
    live = DOCUMENT_TASKS.snapshot(old_task_id) if old_task_id else None
    if live and old_task_id in service.active_task_ids():
        raise HTTPException(409,"该工程仍在处理中，请等待当前任务结束。")
    draft = DOCUMENT_PROJECTS.get_draft(project_id).get("payload") or {}
    state = service.checkpoint(project_id,analyze=analyze)
    content = DOCUMENT_PROJECTS.load_source(project_id)
    options = dict(metadata["options"])
    task_id = str(uuid.uuid4())
    if state:
        from qsmith.ingestion.pdf.pdf_task_resume import prepare_pdf_checkpoint, seal_pdf_checkpoint
        state = prepare_pdf_checkpoint(state,task_id=state["task_id"],
            document_sha256=metadata["source_sha256"],page_indices=state["page_indices"],
            strategy=state["strategy"],verify_suspicions=state["verify_suspicions"],
            resolve_asset=_restore_document_project_asset)
        old_namespace = state.get("source_namespace") or state["task_id"].replace("-", "")[:16]
        state["run"] -= 1  # The worker, rather than this validation, owns the next run number.
        state.update(task_id=task_id,source_namespace=old_namespace)
        if analyze:
            state.pop("accepted_split",None)
            state.pop("split_input",None)
            state["page_edits"] = copy.deepcopy(draft.get("page_edits") or [])
            state["analyze_local_only"] = True
            state["force_structure"] = True
        state = seal_pdf_checkpoint(state,assets=[],resolve_asset=_restore_document_project_asset)
    source_input = _register_document_input(task_id,content,"pdf",metadata["filename"],**options)
    DOCUMENT_PROJECTS.bind_task(project_id,task_id)
    carried_assets = []
    for url in previous.get("temp_assets") or []:
        if state and url not in state.get("assets", {}):
            path = resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
                url_prefix=UPLOAD_DIR_REL, require_file=False)
            if path.name.startswith(("pdf_page_", "pdf_detail_", "pdf_ocr300_")) and not path.is_file():
                # Failed registration of an obsolete navigation/detail cache
                # is not part of the sealed source and can be rendered anew.
                continue
        carried_assets.append(url)
    base = dict(project_id=project_id,document_type="pdf",document_input=source_input,
                temp_assets=carried_assets,
                diagnostics=copy.deepcopy(previous.get("diagnostics") or {}),
                pdf_source_pages=copy.deepcopy(previous.get("pdf_source_pages") or []))
    if state:
        base["pdf_resume_state"] = state
    pending_fragment_source = bool(state
        and state.get("transcription_protocol") == "qsmith.pdf-page-fragments.v2"
        and any(str(index) not in state.get("pages", {})
            for index in state["page_indices"]
            if index not in state.get("blank_page_indices", [])))
    if draft.get("questions") and not analyze and not pending_fragment_source:
        restored_diagnostics = copy.deepcopy(draft.get("diagnostics") or previous.get("diagnostics") or {})
        restored_diagnostics["pdf_draft_restore"] = {"working_copy": True}
        restored_partial = draft.get("partial")
        if type(restored_partial) is not bool:
            restored_partial = previous.get("partial")
        if type(restored_partial) is not bool:
            local_draft = restored_diagnostics.get("pdf_local_draft") or {}
            restored_partial = bool(restored_diagnostics.get("pdf_project_partial")
                or local_draft.get("status") in {"manual", "partial"}
                or local_draft.get("unresolved_ranges") or local_draft.get("manual_reasons"))
        DOCUMENT_TASKS.create(task_id,**base)
        DOCUMENT_TASKS.complete(task_id,data=draft["questions"],log="已恢复本地校对稿，可继续编辑或入库。",
            partial=restored_partial,
            page_images=draft.get("pageImages") or previous.get("page_images") or [],
            page_numbers=draft.get("pageNumbers") or previous.get("page_numbers") or [],
            diagnostics=restored_diagnostics)
    else:
        DOCUMENT_TASKS.create(task_id,status="pending",log="正在复用本地工程中的已完成阶段...",**base)
        try:
            DOCUMENT_TASKS.submit(task_id,run_pdf_parsing_task,task_id,content,metadata["filename"],
                generate_answers=options.get("generate_answers",False),page_range=options.get("page_range"),
                pdf_strategy=options.get("pdf_strategy","layout_aware"),
                pdf_verify_suspicions=options.get("pdf_verify_suspicions",True),resume_state=state,
                **{key: value for key, value in options.items() if key in PDF_OPTIONAL_SETTINGS})
        except TaskQueueFull as exc:
            DOCUMENT_TASKS.fail(task_id,"当前任务较多，工程已保留，请稍后继续。")
            raise HTTPException(429,str(exc)) from exc
    return {"status":"success","task_id":task_id,"project_id":project_id,
            "project_revision":metadata["revision"],"expires_at":metadata["expires_at"]}


@serialize_asset_lifecycle
def _release_document_project_assets(urls):
    """Purge only owned page/detail caches; question figures remain recoverable."""
    if not urls:
        return {"deleted":0,"retained_figures":0}
    from qsmith.storage.database import SessionLocal
    try:
        protected = DOCUMENT_PROJECTS.referenced_assets() if DOCUMENT_PROJECTS else set()
        with SessionLocal() as db:
            referenced = _referenced_question_assets(db)
        with DOCUMENT_TASKS._lock:
            for record in DOCUMENT_TASKS._records.values():
                if record.future is not None:
                    protected.update(record.state.get("temp_assets") or [])
    except Exception:
        return {"deleted":0,"retained":len(urls or []),"cleanup_pending":True}
    deleted = 0
    figures = []
    for url in set(urls or []):
        if url in protected:
            continue
        try:
            path = resolve_upload_asset(url,uploads_dir=UPLOAD_DIR,url_prefix=UPLOAD_DIR_REL,require_file=False)
            if path.parent != Path(TMP_UPLOAD_DIR).resolve() or path in referenced:
                continue
            if path.name.startswith(("pdf_page_","pdf_detail_","pdf_ocr300_")) and path.is_file() and not path.is_symlink():
                path.unlink()
                deleted += 1
            else:
                figures.append(url)
        except (AssetSecurityError,OSError):
            continue
    if figures:
        _delete_task_temp_assets(figures)
    return {"deleted":deleted,"retained_figures":len(figures)}


def _maintain_document_projects():
    while not _DOCUMENT_PROJECT_STOP.is_set():
        try:
            service = _document_project_service()
            if service:
                result = DOCUMENT_PROJECTS.cleanup(active_task_ids=service.active_task_ids())
                _release_document_project_assets(result.get("temp_assets") or [])
        except Exception as exc:
            print(f"[Document Projects] Cache cleanup deferred ({type(exc).__name__}).")
        _DOCUMENT_PROJECT_STOP.wait(60)


from qsmith.ingestion.pdf.document_project_api import register_document_project_routes
register_document_project_routes(app,get_service=_document_project_service,
    dispatch_project=_dispatch_document_project,release_assets=_release_document_project_assets)


def _read_document_source(task_id, task):
    source = task.get("document_input")
    if (not isinstance(source, dict) or type(source.get("bytes")) is not int
            or not 0 <= source["bytes"] <= MAX_PDF_BYTES
            or not isinstance(source.get("sha256"), str)):
        raise HTTPException(status_code=409, detail="原文档恢复记录不完整，请重新上传。")
    try:
        content = (DOCUMENT_TASK_STORE.source(task_id) if DOCUMENT_TASK_STORE and not (
            PDF_CLOUD_ONLY and source.get("document_type") == "pdf") else DOCUMENT_TASK_INPUTS[task_id])
    except (OSError, KeyError, ValueError):
        raise HTTPException(status_code=409, detail="恢复所需的原文档已不可用，请重新上传。")
    if len(content) != source["bytes"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise HTTPException(status_code=409, detail="原文档已变化，未发送任何识别请求。")
    return content


def _read_document_answer_source(task_id, task):
    source = (task.get("document_input") or {}).get("answer_source")
    if (not isinstance(source, dict) or type(source.get("bytes")) is not int
            or not 0 < source["bytes"] <= MAX_PDF_BYTES
            or not isinstance(source.get("sha256"), str)
            or not isinstance(source.get("filename"), str)):
        raise HTTPException(status_code=409, detail="独立答案文档记录不完整，请重新上传。")
    persistent = DOCUMENT_TASK_STORE is not None and not (
        PDF_CLOUD_ONLY and task.get("document_type") == "pdf"
    )
    try:
        content = (DOCUMENT_TASK_STORE.answer_source(task_id) if persistent
                   else DOCUMENT_TASK_ANSWERS[task_id])
    except (OSError, KeyError, ValueError):
        raise HTTPException(status_code=409, detail="独立答案文档已不可用，请重新上传。")
    if len(content) != source["bytes"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise HTTPException(status_code=409, detail="独立答案文档已变化，未继续解析。")
    return content, source["filename"]


def _document_answer_source_available(task_id, task):
    source = (task.get("document_input") or {}).get("answer_source")
    if not source:
        return True
    persistent = DOCUMENT_TASK_STORE is not None and not (
        PDF_CLOUD_ONLY and task.get("document_type") == "pdf"
    )
    if persistent:
        return DOCUMENT_TASK_STORE.has_answer_source(task_id)
    return task_id in DOCUMENT_TASK_ANSWERS












# ----------------- Paper Generation API Endpoints -----------------







class PaperExportValidationError(ValueError):
    """Raised when a paper export request cannot describe a complete paper."""


def _prepare_paper_export_questions(questions_input, db: Session) -> list[dict]:
    """Validate an export cart and hydrate every referenced question in order."""
    if not isinstance(questions_input, list) or not questions_input:
        raise PaperExportValidationError("卷面为空，试卷中至少需要包含一道题目。")
    if len(questions_input) > 200:
        raise PaperExportValidationError("单份试卷不能超过 200 道题。")

    normalized_items = []
    seen_question_ids = set()
    for item in questions_input:
        if not isinstance(item, dict):
            raise PaperExportValidationError("试卷题目数据格式不正确。")
        raw_question_id = item.get("id")
        if isinstance(raw_question_id, bool):
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if isinstance(raw_question_id, int):
            question_id = raw_question_id
        elif isinstance(raw_question_id, str) and raw_question_id.strip().isdigit():
            question_id = int(raw_question_id.strip())
        else:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id <= 0:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id in seen_question_ids:
            raise PaperExportValidationError("同一道题不能在一份试卷中重复出现。")
        seen_question_ids.add(question_id)
        normalized_items.append((item, question_id))

    questions_db = db.query(Question).filter(
        Question.id.in_(seen_question_ids)
    ).all()
    question_map = {
        question.id: question.to_dict(question_serialization_curriculum(question))
        for question in questions_db
    }
    refs_by_id = reference_payloads(db, questions_db)
    if seen_question_ids - set(question_map):
        raise PaperExportValidationError("试卷中包含已删除或不存在的题目。")

    questions_data = []
    for item, question_id in normalized_items:
        question_data = dict(question_map[question_id])
        question_data["question_references"] = refs_by_id.get(question_id, [])
        question_data = export_reference_text(question_data)
        if item.get("figure_align"):
            question_data["figure_align"] = item.get("figure_align")
        if isinstance(item.get("figure_align_custom"), bool):
            question_data["figure_align_custom"] = item.get("figure_align_custom")
        if (
            isinstance(item.get("figure_size"), str)
            and item.get("figure_size") in FIGURE_SIZE_VALUES
        ):
            question_data["figure_size"] = item.get("figure_size")
        try:
            score = int(item.get("score", 5))
        except (TypeError, ValueError) as exc:
            raise PaperExportValidationError("试卷中包含无效的题目分值。") from exc
        export_item = {"question": question_data, "score": score}
        if item.get("solution_space") is not None:
            export_item["solution_space"] = item.get("solution_space")
        questions_data.append(export_item)
    return questions_data


def _validate_export_paper_structure(payload, questions_data):
    """Reject cross-course and template-invalid exports before compilation."""

    questions = [item.get("question") or {} for item in questions_data]
    course_ids = {
        (question.get("course_id") or "cn_hs_math") for question in questions
    }
    if len(course_ids) != 1:
        raise PaperExportValidationError("一份试卷不能混合不同课程或学科的题目。")
    derived_course_id = next(iter(course_ids))
    requested_course_id = payload.get("course_id")
    if requested_course_id not in (None, "") and requested_course_id != derived_course_id:
        raise PaperExportValidationError("试卷课程与所选题目不一致。")
    course = require_question_course(derived_course_id)
    curriculum_id = resolve_course_curriculum(course, payload.get("curriculum_id"))
    metadata = payload.get("metadata")
    if payload.get("paper_type") == "physics_custom":
        normalized_sections = normalize_custom_sections(
            metadata.get("custom_sections") if isinstance(metadata, dict) else [],
            [question.get("id") for question in questions],
        )
        metadata = dict(metadata or {})
        metadata["custom_sections"] = normalized_sections
        payload["metadata"] = metadata
    structure = validate_paper_structure(
        course,
        curriculum_id,
        payload.get("paper_type", "exam"),
        [
            {
                "question_type": question.get("question_type"),
                "score": item.get("score", 0),
            }
            for question, item in zip(questions, questions_data)
        ],
        metadata if isinstance(metadata, dict) else {},
    )
    return course, curriculum_id, structure






def explain_latex_compile_error(log_text: str, tex_content: str) -> dict:
    """Explain one compile failure locally, then enrich it with the parse model."""
    diagnostic = build_local_latex_diagnostic(log_text, tex_content)
    parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv(
        "DEEPSEEK_PARSE_MODEL", "deepseek-flash"
    )
    # A missing or stale AI setting must never hide the local compiler evidence.
    if diagnostic.get("kind") == "missing_glyph":
        diagnostic["ai_note"] = "缺字及公式写法已由本地编译日志诊断。"
        return diagnostic
    try:
        provider = resolve_text_provider(parse_model)
    except (ValueError, TypeError, KeyError):
        diagnostic["ai_note"] = "试卷拆解模型配置不可用，当前显示本地诊断结果。"
        return diagnostic
    if not provider.api_key and getattr(provider, 'requires_api_key', True):
        diagnostic["ai_note"] = "试卷拆解模型未配置，当前显示本地诊断结果。"
        return diagnostic

    system_prompt, user_prompt = build_latex_error_explanation_prompts(diagnostic)
    payload = {
        "model": provider.model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 1200,
    }
    payload = apply_model_thinking_policy(
        payload,
        provider=provider,
        task="latex_diagnostic",
    )

    try:
        response = post_chat_completion(
            provider,
            payload,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
            provider_name=provider.provider_label,
        )
        raw_text = response.json()["choices"][0]["message"]["content"].strip()
        ai_value = parse_ai_json(raw_text)
        return merge_ai_latex_diagnostic(diagnostic, ai_value)
    except Exception:
        diagnostic["ai_note"] = "AI 暂时无法解释该错误，当前显示本地诊断结果。"
        return diagnostic











# ----------------- Mount Static Folder last to allow API override -----------------
# B10 domain routers: registered after all shared helpers exist and before
# the static mount, preserving the legacy final-mount behavior.
from .routes import (
    ai as _ai_routes,
    curriculum as _curriculum_routes,
    exchange as _exchange_routes,
    ingestion as _ingestion_routes,
    papers as _papers_routes,
    questions as _questions_routes,
    rendering as _rendering_routes,
    runtime as _runtime_routes,
)
_DOMAIN_ROUTERS = (
    _runtime_routes, _curriculum_routes, _questions_routes,
    _ingestion_routes, _papers_routes, _rendering_routes,
    _ai_routes, _exchange_routes,
)
for _domain_module in _DOMAIN_ROUTERS:
    app.include_router(_domain_module.router)
    for _route_name in _domain_module.__all__:
        globals()[_route_name] = getattr(_domain_module, _route_name)
del _domain_module, _route_name

app.mount("/static", RetainedUploadStaticFiles(
    directory=str(STATIC_DIR), uploads_dir=UPLOAD_DIR, url_prefix=UPLOAD_DIR_REL,
), name="static")
