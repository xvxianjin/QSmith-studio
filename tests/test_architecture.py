import ast
import asyncio

from qsmith.curriculum.curriculums import CURRICULUM_NAMES, get_curriculum_preset, load_curriculum
from qsmith.paths import (
    CURRICULUMS_DIR,
    DATABASE_FILE,
    PROJECT_ROOT,
    STATIC_DIR,
    TEMPLATES_DIR,
)
from qsmith.ai.prompts_business import build_ai_solve_prompts


STATIC_JS_DIR = PROJECT_ROOT / "static" / "js"
APP_CORE = PROJECT_ROOT / "qsmith" / "app" / "__init__.py"
APP_ROUTES = PROJECT_ROOT / "qsmith" / "app" / "routes"


def _assert_flat_paths_removed(names):
    remaining = [name for name in names if (PROJECT_ROOT / "qsmith" / f"{name}.py").exists()]
    assert remaining == []


def app_sources() -> str:
    parts = [APP_CORE.read_text(encoding="utf-8")]
    parts.extend(
        path.read_text(encoding="utf-8") for path in sorted(APP_ROUTES.glob("*.py"))
    )
    return "\n".join(parts)


def test_python_sources_do_not_use_deprecated_fitz_import():
    source_paths = [PROJECT_ROOT / "main.py"]
    for directory_name in ("qsmith", "scripts", "tests"):
        source_paths.extend((PROJECT_ROOT / directory_name).rglob("*.py"))

    violations = []
    for source_path in source_paths:
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(
                alias.name == "fitz" for alias in node.names
            ):
                violations.append(f"{source_path.relative_to(PROJECT_ROOT)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and node.module == "fitz":
                violations.append(f"{source_path.relative_to(PROJECT_ROOT)}:{node.lineno}")

    assert violations == []


def test_shared_paths_are_absolute_and_project_anchored():
    for path in (DATABASE_FILE, STATIC_DIR, TEMPLATES_DIR, CURRICULUMS_DIR):
        assert path.is_absolute()
    assert DATABASE_FILE.parent == PROJECT_ROOT
    assert STATIC_DIR.parent == PROJECT_ROOT


def test_all_curriculum_presets_load_from_resources():
    for version in CURRICULUM_NAMES:
        preset = get_curriculum_preset(version)
        assert preset["version"] == version
        assert preset["metadata"]["curriculum"] == load_curriculum(version)
        assert preset["metadata"]["curriculum_version"] == version
        assert preset["metadata"]["question_types"]
        assert preset["metadata"]["difficulties"]


def test_solve_prompt_builder_preserves_required_structure():
    system_prompt, user_prompt = build_ai_solve_prompts(
        "single_choice",
        "若 $x=1$，求函数值。",
        ocr_result="草稿",
        custom_prompt="简化步骤",
    )
    assert "【参考答案】" in system_prompt
    assert "严禁超纲" in system_prompt
    assert "草稿" in user_prompt
    assert "简化步骤" in user_prompt
    assert "若 $x=1$" in user_prompt


def test_solve_prompt_allows_high_school_derivatives_but_bans_university_calculus():
    system_prompt, _ = build_ai_solve_prompts("detailed_answer", "求导数")

    assert "允许使用普通高中课程中的导数及其应用" in system_prompt
    assert "洛必达法则" in system_prompt
    assert "泰勒展开" in system_prompt
    assert "积分等" in system_prompt
    assert "微积分、洛必达法则、泰勒展开等大学高等数学方法" not in system_prompt


def test_solve_prompt_emits_single_latex_backslash_in_headings():
    system_prompt, _ = build_ai_solve_prompts("single_choice", "求 1+1")

    assert r"\textbf{【参考答案】}" in system_prompt
    assert r"\\textbf{【参考答案】}" not in system_prompt


def test_editor_identity_and_meta_preview_have_single_sources():
    api_source = (STATIC_JS_DIR / "api.js").read_text(encoding="utf-8")
    editor_source = (STATIC_JS_DIR / "editor.js").read_text(encoding="utf-8")
    import_source = (STATIC_JS_DIR / "import.js").read_text(encoding="utf-8")
    combined_source = "\n".join((api_source, editor_source, import_source))

    assert "const EditorState =" in api_source
    assert "window.EditorState = EditorState" in api_source
    for legacy_name in (
        "currentQuestionId",
        "currentSeqNum",
        "currentCreatedAt",
        "currentDraftId",
    ):
        assert legacy_name not in combined_source

    assert combined_source.count("getElementById('paperBadges')") == 1
    assert "window.renderEditorPaperMeta = renderEditorPaperMeta" in editor_source
    assert "renderEditorPaperMeta();" in import_source
    select_start = import_source.index("function selectQuestion(")
    select_end = import_source.index("window.reloadCurrentQuestionSilently", select_start)
    select_source = import_source[select_start:select_end]
    assert "EditorState.useQuestion(item)" not in select_source
    assert select_source.index(".then(async fullItem =>") < select_source.index("EditorState.useQuestion(fullItem)")
    assert "loadSequence !== questionDetailLoadSequence" in select_source


def test_multimodal_ai_routes_use_shared_provider_resolvers():
    main_source = APP_CORE.read_text(encoding="utf-8")

    for legacy_helper in (
        "def ocr_via_siliconflow",
        "def ocr_via_ali_bailian",
        "def ocr_via_zhongzhan",
    ):
        assert legacy_helper not in main_source

    assert "def ocr_via_provider" in main_source
    assert "resolve_ocr_provider(engine)" in app_sources()
    assert "resolve_ocr_provider(prefer_engine)" in main_source
    module = ast.parse(main_source)
    pdf_ocr = next(node for node in module.body if isinstance(node, ast.FunctionDef)
                   and node.name == "ocr_pdf_page_image")
    calls = {node.func.id for node in ast.walk(pdf_ocr)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert "resolve_ocr_provider" in calls
    assert "resolve_ocr_fallbacks" not in calls, "PDF retries must not expand across providers"
    assert app_sources().count("resolve_draw_provider(prefer_draw)") == 2


def test_all_text_ai_routes_parse_models_with_the_shared_effort_rules():
    main_source = app_sources()

    assert "parse_effort=False" not in main_source
    assert "robust_request_post" not in main_source
    assert "apply_model_thinking_policy" in main_source


def test_bailian_model_presets_are_current_and_task_specific():
    api_source = (STATIC_JS_DIR / "api.js").read_text(encoding="utf-8")

    assert "const BAILIAN_MODEL_PRESETS_BY_TASK" in api_source
    assert "const BAILIAN_MODEL_DEFAULTS_BY_TASK" in api_source
    for task_key in ("solve", "parse", "classify", "ocr", "draw"):
        assert f"{task_key}:" in api_source
    for current_model in ("qwen3.7-flash", "qwen3.7-plus", "qwen3.8-max"):
        assert current_model in api_source
    for removed_preset in (
        '"qwen3-vl-flash"',
        '"qwen-vl-plus"',
        '"qwen-vl-max"',
        '"qwen-max"',
        '"qwen-plus"',
        '"qwen3.5-ocr"',
    ):
        assert removed_preset not in api_source
    assert "models = [rawModel, ...models]" in api_source


def test_blocking_upload_and_ai_handlers_run_in_fastapi_worker_threads():
    import inspect
    import qsmith.app as main

    for handler_name in (
        "upload_image",
        "upload_tex_source",
        "upload_batch_images",
        "upload_pdf_task",
        "upload_docx_task",
        "ai_solve",
        "ai_classify",
        "ai_parse_paper",
    ):
        assert not inspect.iscoroutinefunction(getattr(main, handler_name))


def test_paper_parsers_use_defensive_ai_json_parser():
    def called_functions(path, name):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
        return {
            node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, (ast.Name, ast.Attribute))
        }

    for handler, source_path in (
        ("parse_paper_text_internal", APP_CORE),
        ("ai_parse_paper", APP_ROUTES / "ingestion.py"),
    ):
        assert "parse_paper_completion" in called_functions(source_path, handler)
    assert "parse_ai_json" in called_functions(
        PROJECT_ROOT / "qsmith" / "ingestion" / "paper_parse.py", "parse_paper_completion"
    )


def test_entrypoint_is_compatibility_shell_and_domain_routers_live_in_app_package():
    shell = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    assert "from qsmith.app import app" in shell
    assert "__all__ = [\"app\"]" in shell
    assert "FastAPI(" not in shell
    assert "app.include_router" not in shell
    assert "@app." not in shell

    core = APP_CORE.read_text(encoding="utf-8")
    for domain in (
        "runtime", "curriculum", "questions", "ingestion",
        "papers", "rendering", "ai", "exchange",
    ):
        route_path = APP_ROUTES / f"{domain}.py"
        assert route_path.is_file(), domain
        route_source = route_path.read_text(encoding="utf-8")
        assert "router = APIRouter()" in route_source, domain
        assert "app.include_router" not in route_source, domain
    assert "app.include_router(_domain_module.router)" in core


def test_backend_modules_and_cli_tools_live_in_packages():
    moved_modules = {
        "asset_lifecycle.py": "storage",
        "asset_security.py": "storage",
        "backup.py": "storage",
        "database.py": "storage",
        "db_migrations.py": "storage",
        "question_assets.py": "storage",
        "storage_access.py": "storage",
        "tiered_storage.py": "storage",
        "ai_timeouts.py": "runtime",
        "env_settings.py": "runtime",
        "health.py": "runtime",
        "pandoc_runtime.py": "runtime",
        "pdf_partial_recovery.py": "ingestion/pdf",
        "task_manager.py": "runtime",
        "update_source.py": "runtime",
        "windows_file_lock.py": "runtime",
        "course_api.py": "curriculum",
        "course_curriculum.py": "curriculum",
        "courses.py": "curriculum",
        "curriculums.py": "curriculum",
        "knowledge_points.py": "curriculum",
        "physics_curriculums.py": "curriculum",
        "physics_groups.py": "curriculum",
        "sub_knowledge.py": "curriculum",
        "agent_reads.py": "questions",
        "content_locks.py": "questions",
        "question_duplicate_service.py": "questions",
        "question_duplicates.py": "questions",
        "question_queries.py": "questions",
        "question_reads.py": "questions",
        "question_references.py": "questions",
        "question_search.py": "questions",
        "source_review_focus.py": "questions",
        "source_review_images.py": "questions",
        "source_review_repair.py": "questions",
        "source_review_results.py": "questions",
        "background_export.py": "exchange",
        "content_sources.py": "exchange",
        "library_transfer.py": "exchange",
        "library_transfer_tasks.py": "exchange",
        "library_transfer_upload.py": "exchange",
        "question_file_export.py": "exchange",
        "ai_classification.py": "ai",
        "ai_http.py": "ai",
        "ai_json.py": "ai",
        "ai_knowledge_points.py": "ai",
        "ai_providers.py": "ai",
        "ai_stream.py": "ai",
        "knowledge_annotation_guidance.py": "ai",
        "knowledge_annotation_targets.py": "ai",
        "knowledge_image_evidence.py": "ai",
        "knowledge_prompt_profiles.py": "ai",
        "knowledge_solution_context.py": "ai",
        "prompts.py": "ai",
        "tikz_circle_review.py": "ai",
        "tikz_geometry.py": "ai",
        "tikz_geometry_protocol.py": "ai",
        "tikz_label_layout.py": "ai",
        "tikz_spatial.py": "ai",
    }
    for module_name, package in moved_modules.items():
        assert not (PROJECT_ROOT / module_name).exists()
        assert (PROJECT_ROOT / "qsmith" / package / module_name).is_file()
        assert not (PROJECT_ROOT / "qsmith" / module_name).exists()

    b9_modules = {
        "export_preflight.py": "rendering",
        "latex_diagnostics.py": "rendering",
        "markdown_exam_import.py": "rendering",
        "paper_exam_profile.py": "papers",
        "paper_latex_export.py": "rendering",
        "paper_selection.py": "papers",
        "paper_selection_ai.py": "papers",
        "paper_standard_alignment.py": "papers",
        "paper_standards.py": "papers",
        "tex_exam_import.py": "rendering",
        "word_export_helper.py": "rendering",
        "word_lists.py": "rendering",
        "word_math.py": "rendering",
    }
    for module_name, package in b9_modules.items():
        assert not (PROJECT_ROOT / module_name).exists()
        assert (PROJECT_ROOT / "qsmith" / package / module_name).is_file()
        assert not (PROJECT_ROOT / "qsmith" / module_name).exists()

    for script_name in (
        "search_questions.py",
        "backup.py",
        "restore.py",
        "migrate_fillin.py",
        "migrate_choice_parentheses.py",
        "build_release.py",
    ):
        assert not (PROJECT_ROOT / script_name).exists()
        assert (PROJECT_ROOT / "scripts" / script_name).is_file()


def test_b2_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "ai_timeouts",
        "asset_lifecycle",
        "asset_security",
        "backup",
        "database",
        "db_migrations",
        "env_settings",
        "health",
        "question_assets",
        "pandoc_runtime",
        "storage_access",
        "task_manager",
        "tiered_storage",
        "update_source",
        "windows_file_lock",
    ))


def test_b3_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "course_api",
        "course_curriculum",
        "courses",
        "curriculums",
        "knowledge_points",
        "physics_curriculums",
        "physics_groups",
        "sub_knowledge",
    ))


def test_b4_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "agent_reads",
        "content_locks",
        "question_duplicate_service",
        "question_duplicates",
        "question_queries",
        "question_reads",
        "question_references",
        "question_search",
        "source_review_focus",
        "source_review_images",
        "source_review_repair",
        "source_review_results",
    ))


def test_b5_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "background_export",
        "content_sources",
        "library_transfer",
        "library_transfer_tasks",
        "library_transfer_upload",
        "question_file_export",
    ))


def test_b6_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "ai_classification",
        "ai_http",
        "ai_json",
        "ai_knowledge_points",
        "ai_providers",
        "ai_stream",
        "knowledge_annotation_guidance",
        "knowledge_annotation_targets",
        "knowledge_image_evidence",
        "knowledge_prompt_profiles",
        "knowledge_solution_context",
        "prompts",
        "tikz_circle_review",
        "tikz_geometry",
        "tikz_geometry_protocol",
        "tikz_label_layout",
        "tikz_spatial",
    ))


def test_b7_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "document_requests",
        "document_task_store",
        "docx_helper",
        "docx_source_assets",
        "docx_source_evidence",
        "docx_source_scopes",
        "docx_source_verify",
        "import_classification",
        "import_review",
        "mtef_helper",
        "ocr_figure_review",
        "ocr_illustrations",
        "ocr_raster_layout",
        "omml_helper",
        "paper_parse",
        "source_hybrid_request",
        "source_metadata",
        "source_metadata_request",
        "word_classification_scope",
        "word_hybrid_plan",
        "word_hybrid_request",
        "word_source_dependencies",
    ))


def test_b8_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "document_project_api",
        "document_project_draft",
        "document_project_import",
        "document_project_parse",
        "document_project_pipeline",
        "document_project_service",
        "document_projects",
        "mineru_api",
        "pdf_blank_pages",
        "pdf_draft_metadata",
        "pdf_fidelity",
        "pdf_figure_pipeline",
        "pdf_figure_recovery",
        "pdf_figure_review",
        "pdf_figures",
        "pdf_formula_review",
        "pdf_fragment_draft",
        "pdf_fragment_sources",
        "pdf_full_context_split",
        "pdf_hybrid_plan",
        "pdf_hybrid_request",
        "pdf_inspector_helper",
        "pdf_layout",
        "pdf_legacy_parse",
        "pdf_local_draft",
        "pdf_local_request",
        "pdf_local_structure",
        "pdf_mineru_source",
        "pdf_native_math",
        "pdf_native_math_quality",
        "pdf_native_regions",
        "pdf_navigation_cache",
        "pdf_ocr_archive",
        "pdf_ocr_capacity",
        "pdf_ocr_protocol_recovery",
        "pdf_page_fragments",
        "pdf_page_vision",
        "pdf_partial_recovery",
        "pdf_raster_guard",
        "pdf_region_vision",
        "pdf_request_pipeline",
        "pdf_source_metadata",
        "pdf_source_numbers",
        "pdf_source_scopes",
        "pdf_source_verify",
        "pdf_split_parallel",
        "pdf_symbol_risks",
        "pdf_task_resume",
        "pdf_transcript_quality",
        "pdf_transcript_recovery",
        "pdf_transcription_checkpoint",
        "pdf_transcription_scopes",
        "pdf_vision_details",
        "pdf_vision_request",
    ))


def test_b9_old_flat_paths_are_removed():
    _assert_flat_paths_removed((
        "export_preflight",
        "latex_diagnostics",
        "markdown_exam_import",
        "paper_exam_profile",
        "paper_latex_export",
        "paper_selection",
        "paper_selection_ai",
        "paper_standard_alignment",
        "paper_standards",
        "tex_exam_import",
        "word_export_helper",
        "word_lists",
        "word_math",
    ))


def test_agent_api_old_flat_path_is_removed():
    _assert_flat_paths_removed(("agent_api",))


def test_b8_pdf_package_has_only_canonical_imports():
    import ast

    pdf = PROJECT_ROOT / "qsmith" / "ingestion" / "pdf"
    targets = {
        "document_project_api", "document_project_draft", "document_project_import",
        "document_project_parse", "document_project_pipeline", "document_project_service",
        "document_projects", "mineru_api", "pdf_blank_pages", "pdf_draft_metadata",
        "pdf_fidelity", "pdf_figure_pipeline", "pdf_figure_recovery", "pdf_figure_review",
        "pdf_figures", "pdf_formula_review", "pdf_fragment_draft", "pdf_fragment_sources",
        "pdf_full_context_split", "pdf_hybrid_plan", "pdf_hybrid_request",
        "pdf_inspector_helper", "pdf_layout", "pdf_legacy_parse", "pdf_local_draft",
        "pdf_local_request", "pdf_local_structure", "pdf_mineru_source", "pdf_native_math",
        "pdf_native_math_quality", "pdf_native_regions", "pdf_navigation_cache",
        "pdf_ocr_archive", "pdf_ocr_capacity", "pdf_ocr_protocol_recovery",
        "pdf_page_fragments", "pdf_page_vision", "pdf_partial_recovery", "pdf_raster_guard",
        "pdf_region_vision", "pdf_request_pipeline", "pdf_source_metadata",
        "pdf_source_numbers", "pdf_source_scopes", "pdf_source_verify", "pdf_split_parallel",
        "pdf_symbol_risks", "pdf_task_resume", "pdf_transcript_quality",
        "pdf_transcript_recovery", "pdf_transcription_checkpoint",
        "pdf_transcription_scopes", "pdf_vision_details", "pdf_vision_request",
    }
    frozen = {
        "pdf_figures.py", "pdf_inspector_helper.py", "pdf_page_vision.py",
        "pdf_region_vision.py", "pdf_source_verify.py", "pdf_vision_request.py",
    }
    violations = []
    for path in sorted(pdf.glob("*.py")):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    if node.module and node.module not in targets and not (
                        path.name in frozen and node.module == "content_locks"
                    ):
                        violations.append(f"{path.name}:{node.lineno}:relative:{node.module}")
                    continue
                imported = node.module or ""
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("main", "scripts")):
                        violations.append(f"{path.name}:{node.lineno}:{alias.name}")
                continue
            else:
                continue
            if imported.startswith(("main", "scripts")):
                violations.append(f"{path.name}:{node.lineno}:{imported}")
            if imported.startswith("qsmith."):
                tail = imported.split(".", 1)[1]
                if "." not in tail and tail in targets:
                    violations.append(f"{path.name}:{node.lineno}:{imported}")
    assert violations == []


def test_ingestion_subpackages_keep_dependency_direction():
    import ast

    old_names = {
        "document_requests", "document_task_store", "docx_helper",
        "docx_source_assets", "docx_source_evidence", "docx_source_scopes",
        "docx_source_verify", "import_classification", "import_review",
        "mtef_helper", "ocr_figure_review", "ocr_illustrations",
        "ocr_raster_layout", "omml_helper", "paper_parse",
        "source_hybrid_request", "source_metadata", "source_metadata_request",
        "word_classification_scope", "word_hybrid_plan", "word_hybrid_request",
        "word_source_dependencies", "prompts_business",
        "document_project_api", "document_project_draft", "document_project_import",
        "document_project_parse", "document_project_pipeline", "document_project_service",
        "document_projects", "mineru_api", "pdf_blank_pages", "pdf_draft_metadata",
        "pdf_fidelity", "pdf_figure_pipeline", "pdf_figure_recovery", "pdf_figure_review",
        "pdf_figures", "pdf_formula_review", "pdf_fragment_draft", "pdf_fragment_sources",
        "pdf_full_context_split", "pdf_hybrid_plan", "pdf_hybrid_request",
        "pdf_inspector_helper", "pdf_layout", "pdf_legacy_parse", "pdf_local_draft",
        "pdf_local_request", "pdf_local_structure", "pdf_mineru_source", "pdf_native_math",
        "pdf_native_math_quality", "pdf_native_regions", "pdf_navigation_cache",
        "pdf_ocr_archive", "pdf_ocr_capacity", "pdf_ocr_protocol_recovery",
        "pdf_page_fragments", "pdf_page_vision", "pdf_partial_recovery", "pdf_raster_guard",
        "pdf_region_vision", "pdf_request_pipeline", "pdf_source_metadata",
        "pdf_source_numbers", "pdf_source_scopes", "pdf_source_verify", "pdf_split_parallel",
        "pdf_symbol_risks", "pdf_task_resume", "pdf_transcript_quality",
        "pdf_transcript_recovery", "pdf_transcription_checkpoint",
        "pdf_transcription_scopes", "pdf_vision_details", "pdf_vision_request",
    }
    forbidden_prefixes = ("main", "qsmith.agent_api", "scripts")

    def module_imports(path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                yield node.module or "", node.lineno
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    yield alias.name, node.lineno

    violations = []
    shared = (PROJECT_ROOT / "qsmith" / "ingestion")
    for path in sorted(shared.glob("*.py")):
        if path.name == "__init__.py":
            continue
        for imported, line in module_imports(path):
            if imported.startswith(forbidden_prefixes):
                violations.append(f"shared:{path.name}:{line}:{imported}")
            if imported.startswith("qsmith.ingestion.word") or imported.startswith(
                "qsmith.ingestion.image"
            ):
                violations.append(f"shared:{path.name}:{line}:{imported}")
            if imported.startswith("qsmith."):
                tail = imported.split(".", 1)[1]
                if "." not in tail and tail in old_names:
                    violations.append(f"shared:{path.name}:{line}:{imported}")
    for package, other in (("word", "image"), ("image", "word")):
        for path in sorted((shared / package).glob("*.py")):
            for imported, line in module_imports(path):
                if imported.startswith(forbidden_prefixes):
                    violations.append(f"{package}:{path.name}:{line}:{imported}")
                if imported.startswith(f"qsmith.ingestion.{other}"):
                    violations.append(f"{package}:{path.name}:{line}:{imported}")
                if imported.startswith("qsmith."):
                    tail = imported.split(".", 1)[1]
                    if "." not in tail and tail in old_names:
                        violations.append(f"{package}:{path.name}:{line}:{imported}")
    assert violations == []


def test_prompts_split_keeps_ai_mechanism_only():
    import importlib

    mechanism = importlib.import_module("qsmith.ai.prompts")
    business = importlib.import_module("qsmith.ai.prompts_business")

    assert not (PROJECT_ROOT / "qsmith" / "prompts_business.py").exists()
    assert not (PROJECT_ROOT / "qsmith" / "prompts.py").exists()
    assert (PROJECT_ROOT / "qsmith" / "ai" / "prompts_business.py").is_file()
    assert set(mechanism.__all__) == {"join_prompt_sections", "normalize_prompt_text"}
    assert not any(name.startswith("build_") for name in vars(mechanism))
    assert not hasattr(mechanism, "FRACTION_STYLE_RULE")
    assert callable(business.build_classification_system_prompt)
    assert callable(business.build_ai_solve_prompts)
    assert callable(business.build_paper_selection_prompts)


def test_ai_package_does_not_import_entrypoint_router_or_old_shims():
    import ast

    old_names = {
        "ai_classification",
        "ai_http",
        "ai_json",
        "ai_knowledge_points",
        "ai_providers",
        "ai_stream",
        "knowledge_annotation_guidance",
        "knowledge_annotation_targets",
        "knowledge_image_evidence",
        "knowledge_prompt_profiles",
        "knowledge_solution_context",
        "prompts",
        "prompts_business",
        "tikz_circle_review",
        "tikz_geometry",
        "tikz_geometry_protocol",
        "tikz_label_layout",
        "tikz_spatial",
        "classification_policy",
    }
    forbidden_prefixes = ("main", "qsmith.agent_api", "scripts")
    violations = []
    for path in sorted((PROJECT_ROOT / "qsmith" / "ai").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            imported = None
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                imported = node.module or ""
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden_prefixes):
                        violations.append(f"{path.name}:{node.lineno}:{alias.name}")
                continue
            if not imported:
                continue
            if imported.startswith(forbidden_prefixes):
                violations.append(f"{path.name}:{node.lineno}:{imported}")
            if imported.startswith("qsmith."):
                tail = imported.split(".", 1)[1]
                if "." not in tail and tail in old_names:
                    violations.append(f"{path.name}:{node.lineno}:{imported}")
    assert violations == []

    main_source = APP_CORE.read_text(encoding="utf-8")

    lock_call = main_source.index(
        "_RUNTIME_LOCK = None if IS_TESTING else acquire_runtime_lock()"
    )
    database_init = main_source.index("\ninit_db()", lock_call)
    assert lock_call < database_init
    assert "atexit.register(_RUNTIME_LOCK.close)" in main_source[lock_call:database_init]


def test_lifespan_owns_post_startup_maintenance(monkeypatch):
    import qsmith.app as main
    from types import SimpleNamespace

    calls = []

    class FakeTasks:
        def start_maintenance(self, *, interval_seconds):
            calls.append(("task_maintenance", interval_seconds))

        def shutdown(self, *, wait):
            calls.append(("task_shutdown", wait))

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            calls.append(("thread_created", target.__name__, name, daemon))

        def start(self):
            calls.append(("thread_started",))

    monkeypatch.setattr(main, "IS_TESTING", False)
    monkeypatch.setattr(main, "DOCUMENT_TASKS", FakeTasks())
    # Replace only main's namespace: asyncio also uses the real threading
    # module to close workers left by earlier API tests.
    monkeypatch.setattr(main, "threading", SimpleNamespace(Thread=FakeThread))

    async def exercise_lifespan():
        async with main.app_lifespan(main.app):
            calls.append(("app_ready",))

    asyncio.run(exercise_lifespan())

    assert calls == [
        ("task_maintenance", 60.0),
        (
            "thread_created",
            "start_startup_cleanup",
            "qsmith-post-startup-maintenance",
            True,
        ),
        ("thread_started",),
        ("app_ready",),
        ("task_shutdown", False),
    ]


def test_post_startup_maintenance_backs_up_before_mutating(monkeypatch):
    import qsmith.app as main

    calls = []
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: calls.append("sleep"))
    monkeypatch.setattr(
        main, "create_full_backup_if_due", lambda: calls.append("backup")
    )
    monkeypatch.setattr(
        main, "heal_database_curriculum_names", lambda: calls.append("heal")
    )
    monkeypatch.setattr(main, "clean_orphaned_images", lambda: calls.append("clean"))
    monkeypatch.setattr(
        main, "recalibrate_usage_counts", lambda: calls.append("recalibrate")
    )
    monkeypatch.setattr(
        main,
        "rebuild_all_missing_fingerprints",
        lambda *_args, **_kwargs: calls.append("fingerprints") or {"backfilled": 0},
    )
    monkeypatch.setattr(
        main, "print_optional_tool_diagnostics", lambda: calls.append("tools")
    )

    main.start_startup_cleanup()

    assert calls == [
        "sleep",
        "backup",
        "heal",
        "clean",
        "recalibrate",
        "fingerprints",
        "tools",
    ]


def test_post_startup_maintenance_stops_mutation_when_backup_fails(monkeypatch):
    import qsmith.app as main

    calls = []
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: calls.append("sleep"))

    def fail_backup():
        calls.append("backup")
        raise OSError("backup unavailable")

    monkeypatch.setattr(main, "create_full_backup_if_due", fail_backup)
    monkeypatch.setattr(
        main, "heal_database_curriculum_names", lambda: calls.append("heal")
    )
    monkeypatch.setattr(main, "clean_orphaned_images", lambda: calls.append("clean"))
    monkeypatch.setattr(
        main, "recalibrate_usage_counts", lambda: calls.append("recalibrate")
    )
    monkeypatch.setattr(
        main, "print_optional_tool_diagnostics", lambda: calls.append("tools")
    )

    main.start_startup_cleanup()

    assert calls == ["sleep", "backup", "tools"]


def test_metadata_load_does_not_run_full_database_heal_before_ready():
    main_source = APP_CORE.read_text(encoding="utf-8")
    metadata_start = main_source.index("def load_or_init_metadata()")
    metadata_end = main_source.index("def get_active_version_code()", metadata_start)
    assert "heal_database_curriculum_names()" not in main_source[
        metadata_start:metadata_end
    ]
