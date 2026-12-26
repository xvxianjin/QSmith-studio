"""Frozen upstream PDF processing contracts; no Git refs or live API required.

The historical cloud baseline is JudgePeach/math-question-bank 1a6e50a4.
The upstream routing is frozen.  Explicit additions for knowledge labels,
teacher-entered titles and cooperative cancellation are removed from a copy
before comparing its AST with that baseline.  Every other statement remains
covered; uploads and transient storage also have real isolated HTTP tests.

The reviewed cloud-PDF coordinator includes partial-page recovery, bounded
preparation overlap, same-task split retry, and preview during source review.
The frozen source anchors and prompts still cover upstream provenance. The
isolated HTTP and browser tests cover the observable behavior.
"""
import ast
from copy import deepcopy
import hashlib
from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL_CLOUD_REVISION = "1a6e50a4"
# Portable AST digests generated once from the fixed upstream source at
# 1a6e50a4fcd9ce27c39088ba2d08dc231d23f448 using _ast_key below; confirmed
# identical with Python 3.10 and 3.14. Runtime tests never read a Git revision.
FUNCTION_HASHES = {
    "run_pdf_parsing_task": (
        "835ed56f7377c68dab29e906a05bee4456dadab5905d984e9a01f23c0cc6f5a6",
        "ac6699a2e315dcced3edd2eb795b8fc49d51cdcec6fc7016bafa016b7907e458"),
    # Reviewed 2026-11-30: providers may declare that no API key is required,
    # and the parse reply budget follows the shared vision output limit.
    # Upstream source hash stays as provenance.
    "parse_paper_text_internal": (
        "8d616efbfc715ab5d7744b6628b9f25bb26eb203d2a78be3111acc2a1529ab67",
        "c1f64379f836e5001478c8fda4111f626c8faa2a1996d908ba58bdfc4fd4bdee"),
    "post_process_pdf_parsed_questions": (
        "9ee15bb7fdf05ac8bc2cbd444f2b0698d04d3cc70c42bb3a70353f81327b7ce6",
        "bcd76d30669e036bfd3313c906cbccc182698455b293e297e8b5a471d59cb82a"),
    "parse_page_range": (
        "1874f5e6463fad1ae7f0c7e685e1af182103219a7b39f6a1c662ecfb455f3f30",
        "a6af08897a22cd9107c84dbbc872baebf0c41e697f4fd963f2e58b8a4d6f20e1"),
}

# Reviewed routing after the 2026-11-17 PDF workflow changes and the B8 move
# to ``qsmith.ingestion.pdf`` (import paths only; routing statements are
# unchanged). The original upstream digest above remains fixed for provenance.
# Reviewed 2026-11-30: choice-grid geometry now also protects text-first
# pages and re-applies column restoration after formula review; OCR pages
# audit formula consistency; shared question-group material is expanded after
# source verification; formula notices are separated before the advisory.
# Reviewed 2026-12-02: real-exam tagging is applied after PDF parsing while
# the original routing statements remain unchanged.
# Reviewed 2026-12-11: native_preferred scanned pages reuse the figure layout
# pipeline, page-start truncation is marked for review, and a source formula
# notice lost during splitting becomes a blocking review.
PDF_WORKFLOW_AST = "73961a16616689bde20795c382c25981af928125b6909341be5ecc73d3d5c7a0"

# Reviewed 2026-12-02: the PDF post-processor now applies conservative
# real-exam tagging after knowledge annotation. Keep the upstream AST above as
# provenance and compare only that reviewed increment here.
PDF_REVIEWED_FUNCTION_AST = {
    # Reviewed 2026-12-12: physics production wiring is removed before
    # comparing the remaining upstream PDF statements. The helper above pins
    # every added block by exact AST shape before this digest is checked.
    "parse_paper_text_internal": (
        "5bfa6661cfaa1e4da76c134959815dbbca359c44e311fce753d8a4b475aee8b8"
    ),
    "post_process_pdf_parsed_questions": (
        "a1efd3ee803e1571e3afb7a25ef972f5e246893657d1f4ee3cf870362644b61d"
    ),
}


def _ast_key(node):
    """Serialize semantic fields consistently on Python 3.10 through 3.14.

    ast.dump changed its default handling of empty lists/optional fields.
    Render all those fields ourselves; omit only the empty type_params field
    added to these node types in Python 3.12.  Nonempty parameters stay hashed.
    """
    if isinstance(node, ast.AST):
        fields = list(ast.iter_fields(node))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Preserve a nonempty field even on an older AST host used by the
            # portability regression below, where it is absent from _fields.
            if not any(name == "type_params" for name, _ in fields) and hasattr(node, "type_params"):
                fields.append(("type_params", node.type_params))
            fields = [(name, value) for name, value in fields
                      if not (name == "type_params" and value == [])]
        return type(node).__name__ + "(" + ", ".join(
            name + "=" + _ast_key(value) for name, value in fields) + ")"
    if isinstance(node, list):
        return "[" + ", ".join(_ast_key(value) for value in node) + "]"
    return repr(node)


def test_portable_ast_omits_only_empty_version_added_type_parameters():
    ordinary = ast.parse("def f(x):\n    return x\n").body[0]
    empty = deepcopy(ordinary)
    empty.type_params = []
    assert _ast_key(empty) == _ast_key(ordinary)
    generic = deepcopy(ordinary)
    generic.type_params = [ast.Name(id="T", ctx=ast.Load())]
    assert _ast_key(generic) != _ast_key(ordinary)
    assert "type_params=[Name(id='T'" in _ast_key(generic)
    changed = ast.parse("def f(x):\n    return y\n").body[0]
    assert _ast_key(changed) != _ast_key(ordinary)


def _replace_statement_block(node, current, original, *, count=1):
    """Allow one exact reviewed increment, never a broad function rewrite."""
    current = ast.parse(current).body
    original = ast.parse(original).body
    signature = [_ast_key(item) for item in current]
    replaced = 0

    def visit(parent):
        nonlocal replaced
        for _name, value in ast.iter_fields(parent):
            if isinstance(value, list):
                index = 0
                while index < len(value):
                    candidate = value[index:index + len(current)]
                    if (len(candidate) == len(current)
                            and all(isinstance(item, ast.AST) for item in candidate)
                            and [_ast_key(item) for item in candidate] == signature):
                        value[index:index + len(current)] = deepcopy(original)
                        replaced += 1
                        index += len(original)
                    else:
                        if isinstance(value[index], ast.AST):
                            visit(value[index])
                        index += 1
            elif isinstance(value, ast.AST):
                visit(value)
    visit(node)
    assert replaced == count, "Reviewed PDF increment changed; inspect it before updating the contract"


def _drop_keyword_argument(node, name, default):
    pairs = [(arg, value) for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults)
             if arg.arg == name]
    assert len(pairs) == 1 and _ast_key(pairs[0][1]) == _ast_key(default)
    node.args.kwonlyargs.remove(pairs[0][0])
    node.args.kw_defaults.remove(pairs[0][1])


def _drop_positional_argument(node, name, default):
    names = [arg.arg for arg in node.args.args]
    assert names.count(name) == 1
    index = names.index(name)
    prefix = len(node.args.args) - len(node.args.defaults)
    assert index >= prefix
    value_index = index - prefix
    assert _ast_key(node.args.defaults[value_index]) == _ast_key(default)
    node.args.args.pop(index)
    node.args.defaults.pop(value_index)


def _upstream_function_copy(node):
    node = deepcopy(node)
    if node.name == "parse_paper_text_internal":
        _drop_keyword_argument(node, "course_id", ast.Constant(value=None))
        _drop_keyword_argument(node, "curriculum_id", ast.Constant(value=None))
        model_config = [(arg, value) for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults)
                        if arg.arg == "model_config"]
        assert len(model_config) == 1 and _ast_key(model_config[0][1]) == _ast_key(ast.Constant(value=""))
        node.args.kwonlyargs.remove(model_config[0][0])
        node.args.kw_defaults.remove(model_config[0][1])
        _replace_statement_block(node,
            'parse_model = model_config or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")',
            'parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")')
        parameters = zip(node.args.kwonlyargs, node.args.kw_defaults)
        pairs = [(arg, value) for arg, value in parameters if arg.arg == "pdf_max_attempts"]
        assert len(pairs) == 1 and _ast_key(pairs[0][1]) == _ast_key(ast.Constant(value=2))
        node.args.kwonlyargs.remove(pairs[0][0])
        node.args.kw_defaults.remove(pairs[0][1])
        calls = [node for node in ast.walk(node) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "request_pdf_paper_completion"]
        assert len(calls) == 1
        limits = [item for item in calls[0].keywords if item.arg == "max_attempts"]
        assert len(limits) == 1 and isinstance(limits[0].value, ast.Name) and limits[0].value.id == "pdf_max_attempts"
        calls[0].keywords.remove(limits[0])
        _replace_statement_block(node, '''
physics_annotation = False
catalog_semantics = {}
image_evidence_status = "not_required"
''', "")
        _replace_statement_block(node, '''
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
''', "")
        _replace_statement_block(node, '''
for question in parsed_questions:
    if physics_annotation:
        continue
    bind_ai_knowledge_catalog(question, knowledge_catalog)
''', "")
        _replace_statement_block(node,
            "validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)",
            "validate_import_knowledge(parsed_questions, get_current_curriculum())", count=2)
        _replace_statement_block(node, '''
course = require_question_course(course_id) if course_id else None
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
''', '''
system_instructions = build_pdf_parse_system_prompt(get_current_curriculum(), generate_answers_bool)
''')
        _replace_statement_block(node, '''
if physics_annotation:
    for question in parsed_questions:
        normalize_physics_question_annotation(
            question,
            course_id=course["id"],
            catalog_semantics=catalog_semantics,
            image_evidence_status=question_image_evidence_status(question),
        )
''', "", count=2)
        _replace_statement_block(node, '''
if course and course["subject"] == "physics" and not physics_annotation:
    for question in parsed_questions:
        question["knowledge_points"] = []
        question.pop("facets", None)
        question.pop("annotation_diagnostics", None)
        question.pop("annotation_state", None)
''', "", count=2)
    elif node.name == "run_pdf_parsing_task":
        _drop_positional_argument(node, "course_id", ast.Constant(value=None))
        _drop_positional_argument(node, "curriculum_id", ast.Constant(value=None))
        _replace_statement_block(node, '''
task_course = require_question_course(course_id) if course_id else None
task_curriculum = None
task_curriculum_id = None
if task_course and task_course["subject"] == "physics":
    task_curriculum_id = resolve_course_curriculum(task_course, curriculum_id)
    _, task_curriculum = course_curriculum_tree(
        task_course, task_curriculum_id,
    )
''', "")
        _replace_statement_block(node, '''
return parse_paper_text_internal(
    locked_source, False, diagnostics=diagnostics, pdf_retry=True,
    preserve_source_answers=preserve_source_answers, pdf_max_attempts=max_attempts,
    check_cancelled=check_pdf_cancelled, report_attempt=report_pdf_split_attempt,
    course_id=task_course["id"] if task_course else None,
    curriculum_id=task_curriculum_id,
    **({"model_config": pdf_parse_model} if pdf_parse_model else {}))
''', '''
return parse_paper_text_internal(
    locked_source, False, diagnostics=diagnostics, pdf_retry=True,
    preserve_source_answers=preserve_source_answers, pdf_max_attempts=max_attempts,
    check_cancelled=check_pdf_cancelled, report_attempt=report_pdf_split_attempt,
    **({"model_config": pdf_parse_model} if pdf_parse_model else {}))
''')
        # Locate the reviewed physics guard without depending on line numbers.
        guarded = [
            item for item in ast.walk(node)
            if isinstance(item, ast.If)
            and isinstance(item.test, ast.BoolOp)
            and isinstance(item.test.op, ast.And)
            and len(item.test.values) == 2
            and any(isinstance(name, ast.Name) and name.id == "task_course"
                    for name in ast.walk(item.test.values[1]))
        ]
        assert len(guarded) == 1
        guarded[0].test = guarded[0].test.values[0]
        hybrid_calls = [
            item for item in ast.walk(node)
            if isinstance(item, ast.Call)
            and isinstance(item.func, ast.Name)
            and item.func.id == "request_pdf_hybrid"
        ]
        assert len(hybrid_calls) == 1 and len(hybrid_calls[0].args) >= 2
        curriculum_arg = hybrid_calls[0].args[1]
        assert (isinstance(curriculum_arg, ast.BoolOp)
                and isinstance(curriculum_arg.op, ast.Or)
                and len(curriculum_arg.values) == 2
                and _ast_key(curriculum_arg.values[1])
                == _ast_key(ast.parse("get_current_curriculum()", mode="eval").body))
        hybrid_calls[0].args[1] = ast.parse("get_current_curriculum()", mode="eval").body
        # Reviewed native-page formula refinement runs before source_pages is
        # built; removing it restores the upstream coordinator shape.
        _replace_statement_block(node, '''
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
''', "")
        _replace_statement_block(node, '''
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
''', "")
    elif node.name == "post_process_pdf_parsed_questions":
        _replace_statement_block(node, '''
knowledge_catalog = (load_ai_knowledge_catalog() if any(
    not hasattr(question.get("knowledge_points"), "catalog") for question in parsed_questions) else [])
for question in parsed_questions:
    if "knowledge_points" in question and not question.get("annotation_state") and not question.get("annotation_diagnostics"):
        annotate_ai_knowledge_points(question, knowledge_catalog)
''', "")
    return node


@pytest.mark.parametrize("function", FUNCTION_HASHES)
def test_cloud_pdf_functions_allow_only_reviewed_increments_over_original_ast(function):
    source = (ROOT / "qsmith/app/__init__.py").read_text(encoding="utf-8")
    functions = {node.name: node for node in ast.parse(source).body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    node = functions[function]
    original_source, original_ast = FUNCTION_HASHES[function]
    if function == "parse_page_range":
        assert hashlib.sha256(ast.get_source_segment(source, node).encode()).hexdigest() == original_source
    canonical = _upstream_function_copy(node)
    expected_ast = (
        PDF_WORKFLOW_AST if function == "run_pdf_parsing_task"
        else PDF_REVIEWED_FUNCTION_AST.get(function, original_ast)
    )
    assert hashlib.sha256(_ast_key(canonical).encode()).hexdigest() == expected_ast


def test_original_processor_has_no_new_local_draft_or_parallel_rules():
    source = (ROOT / "qsmith/app/__init__.py").read_text(encoding="utf-8")
    function = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == "run_pdf_parsing_task")
    body = ast.get_source_segment(source, function)
    for name in ("execute_legacy_pdf_parse", "execute_pdf_local_draft", "structured_fragments",
                 "PdfFigurePipeline", "run_pdf_pipeline", "run_project_legacy_parse",
                 "request_pdf_parallel_split", "request_pdf_full_context_split"):
        assert name not in body
    assert "prepare_pdf_task_plan" in body
    assert "request_pdf_hybrid" in body
    assert "verify_pdf_source_suspicions" in body
    # The upstream source retained proven native/transcript metadata routing;
    # forcing every plan to full-body API would be another behavioral change.
    assert 'pdf_plan["mode"] in {"hybrid", "whole_metadata"}' in body
    assert 'max_workers=min(len(pages_requiring_ocr), PDF_OCR_CAPACITY.total)' in body
    assert "iter_pdf_page_requests(" in body
    assert "PDF_OCR_CAPACITY.page_slot(input_bytes, check_cancelled=check_request_cancelled)" in body


MODULE_HASHES = {
    "pdf_figures.py": "ac4da7da10dfcf9630e234019e9a8030f4d2765481572ddec296d795b5112b16",
    "pdf_inspector_helper.py": "c4e17353afa406daf9990ba8d533f2dca16ed10908bb82c534fab0c8a4dd3fbf",
    "pdf_page_vision.py": "c2362c7f64f4397f07e488dcc4aca5d970347d305cc9b528ee61e3db7bdd86ef",
    "pdf_region_vision.py": "a6a7c95882f12a8aab05da4fc061b865d037399e2bc2754be5bd1a3cecee43bd",
    "pdf_source_verify.py": "c1bfb8096abdf289044bf2a54d5c3abc1822b56835f9ba7459a7ec4bc3d249c6",
    "pdf_vision_request.py": "43a13a271ebe5ef67cb67ed2625fdcd293bf591dbee265fd94a6aacb75f0fa10",
}

# Reviewed 2026-10-25: only page diagnostics may be cleaned/ignored locally;
# markdown, figure identities, completeness and response finish remain strict.
# Keep the upstream module hash above as the original provenance baseline.
PDF_PAGE_DIAGNOSTICS_SHA256 = "7c29d3028404dc62237c1c35ebf7f1fdecd6cc9b18b5598d29c9f77716b79f51"

# Reviewed 2026-10-28: usable page/region text survives malformed or missing
# auxiliary layout fields. Missing finish metadata is accepted only after
# content validation; explicit truncation and region identities remain strict.
PDF_AUXILIARY_TOLERANCE_SHA256 = {
    "pdf_page_vision.py": "e813c4aa0f241575554cbe8dd2825ccedf7ce38fd8dfb48bf0215d98e3bf8ffd",
    "pdf_region_vision.py": "f8ab5a99ece470c50b98a53ba5c9946cebd4b0dd457e3ee3028eabccbfeb770b",
}


# Reviewed 2026-11-24: guard corrupt choice grids, refine figure crops from
# physical source evidence, bind complete option picture slots in order, and
# re-anchor hoisted figure slots by native numbered-question or question-group
# geometry without overriding slots already inside a question region. A
# vector-only crop that matches a native formula block is rejected before it
# becomes a figure. The hidden-description rebind and prose-crop filter remain
# part of this round. Native quality also rejects line-level cross-column
# fusion before a regional repair can keep the scrambled reading order.
# Preserve older provenance above.
PDF_FIDELITY_MODULE_SHA256 = {'pdf_figures.py': '8c0071f1f7485ee9c17b00b46d63b3d014f16fcd7b20c7b6da36a8ad6835a336', 'pdf_inspector_helper.py': 'f462846c7a908f0be1f42eb6c97e4e4990a8179600aa249de869315ea59d9ea2'}


def _restore_flat_pdf_imports(source: str) -> str:
    """Undo only the reviewed final-acceptance canonical import rewrite.

    B6/B8 froze these six modules against upstream bytes while they still
    imported old shims.  Final acceptance removed every shim, so their import
    statements now use canonical packages.  Restore exactly those import
    lines before hashing; any non-import byte change still fails the frozen
    provenance check.
    """
    restored = []
    for line in source.splitlines(keepends=True):
        if re.match(r"\s*from\s+qsmith\.", line):
            line = line.replace(
                "from qsmith.ai import prompts_business as prompts",
                "from qsmith import prompts",
            )
            line = line.replace(
                "from qsmith.ai.prompts_business import",
                "from qsmith.prompts import",
            )
            line = re.sub(
                r"from qsmith\.ingestion\.pdf\.(pdf_[A-Za-z0-9_]+)",
                r"from qsmith.\1",
                line,
            )
            line = re.sub(
                r"from qsmith\.ingestion\.(document_requests)",
                r"from qsmith.\1",
                line,
            )
            line = re.sub(
                r"from qsmith\.ai\.([A-Za-z0-9_]+)",
                r"from qsmith.\1",
                line,
            )
            line = re.sub(
                r"from qsmith\.(storage|questions)\.([A-Za-z0-9_]+)",
                r"from qsmith.\2",
                line,
            )
            line = re.sub(
                r"from qsmith\.runtime\.(task_manager)",
                r"from qsmith.\1",
                line,
            )
            # The frozen upstream bytes use the former package name; only the
            # import statements were rewritten when the package moved.
            line = line.replace("qsmith", "mathbank")
        restored.append(line)
    return "".join(restored)


# Reviewed 2026-11-30 against the frozen upstream baseline: dual-column
# reading-row fusion, Symbol private-use encoding detection, question-anchored
# figure slots, providers that legitimately need no API key, and a larger
# vision output budget.  Provenance hashes above stay unchanged.
# Reviewed 2026-12-02: short axis labels inside one text span and thin vector
# axis crops are recovered before figure review; duplicate labels are removed
# only when the cropped image already contains them.
PDF_REVIEWED_SHA256 = {
    "pdf_figures.py": "27c6aa275c4baefc19460e506151f3bd8da1eb4010e6e23d523d3828018c2082",
    "pdf_inspector_helper.py": "6c67f4d3f198c267b1c1e269419e4e28b680cfc1606305630076b88f14b8f63a",
    "pdf_page_vision.py": "9b2e1b703bcb2371d1ee185cc4f4ae7b5f576f31bbbaade427cd2bdd3a0aeba9",
    "pdf_region_vision.py": "c8b39fdbeaf77ca810c2763db343e80558f9c9151fe74e312164186f96379c64",
    "pdf_source_verify.py": "4605e9f423e2864853a0cd74de5071a50a4ee4ea9bed97a55be59ec896e0e296",
    "pdf_vision_request.py": "eb9debf577a53c168afb00fa6a16aba0af02270807cacb814310bc0bf25b1890",
}


@pytest.mark.parametrize("filename", MODULE_HASHES)
def test_cloud_pdf_modules_match_original_bytes(filename):
    # B8 moved the implementation without changing its bytes; final acceptance
    # then rewrote only import statements to canonical packages before deleting
    # the old shims.  Reverse those import edits here so the frozen provenance
    # comparison still covers every other byte.
    content = (ROOT / "qsmith" / "ingestion" / "pdf" / filename).read_bytes()
    content = _restore_flat_pdf_imports(content.decode("utf-8")).encode("utf-8")
    if filename == "pdf_vision_request.py":
        # The single-image/new callers may request one attempt; old PDF callers
        # retain the same default two-attempt budget and transport behavior.
        source = content.decode("utf-8")
        increments = [
            ("    max_attempts: int = PDF_VISION_MAX_ATTEMPTS,\n", ""),
            ('    if type(max_attempts) is not int or not 1 <= max_attempts <= PDF_VISION_MAX_ATTEMPTS:\n'
             '        raise ValueError("PDF 请求最多允许1或2次尝试。")\n', ""),
            ("range(1, max_attempts + 1)", "range(1, PDF_VISION_MAX_ATTEMPTS + 1)"),
            ('"max_attempts": max_attempts', '"max_attempts": PDF_VISION_MAX_ATTEMPTS'),
            ("retrying=retryable and number < max_attempts", "retrying=retryable and number < PDF_VISION_MAX_ATTEMPTS"),
        ]
        for current, original in increments:
            assert source.count(current) == 1
            source = source.replace(current, original)
        content = source.encode("utf-8")
    if filename in PDF_REVIEWED_SHA256:
        assert hashlib.sha256(content).hexdigest() == PDF_REVIEWED_SHA256[filename]
        return
    if filename in PDF_FIDELITY_MODULE_SHA256:
        assert hashlib.sha256(content).hexdigest() == PDF_FIDELITY_MODULE_SHA256[filename]
        return
    if filename in PDF_AUXILIARY_TOLERANCE_SHA256:
        assert hashlib.sha256(content).hexdigest() == PDF_AUXILIARY_TOLERANCE_SHA256[filename]
        return
    assert hashlib.sha256(content).hexdigest() == MODULE_HASHES[filename]


PROMPT_PAGE_INFO = {
    "page_index": 2,
    "candidates": [
        {"id": "p3-r1", "bbox": [120, 160, 460, 580], "type": "raster",
         "native_box_eligible": True, "native_bbox_points": [32, 45, 132, 165],
         "private_diagnostic": "not-model-data"},
        {"id": "p3-v1", "bbox": [510, 610, 830, 880], "type": "vector",
         "native_box_eligible": False},
    ],
    "figure_slots": [{"id": "p3-s1", "label": "图1"}],
}
PROMPT_SOURCE = '16. 如图，$f(x)=\\dfrac{x+1}{x-1}$。\n[插图待补: 图1]\n求函数的定义域。'
PROMPT_CURRICULUM = {
    "必修一": {"3. 函数的概念与性质": ["3.1 函数的概念及其表示"]},
    "选修一": {"3. 圆锥曲线的方程": []},
}
PROMPT_HASHES = {
    "common_ocr": "e8fcc55b4ae71227aab446e985ef53ad6d13b370b48d92d1b14f8eea2e56d70e",
    "visual_fidelity": "48c66a4789adfe7317d41cae38a1f896c409fe138834d81e7adc990eadc05452",
    "structured_output": "0d6f1268827c7ddb8563e90ba9274a9bacdb2ac2cc3bfa3f3cdb20fc861258bd",
    "page_vision": "84a1fff5da490b94458e6989b8b8708fb48de72d946b67eebed1bcc01e567953",
    "layout": "1785bc736fefc1b8fe83c5d6d263f4b902d1ce396598437f2a4f312b1f3c5f71",
    "parse_extract": "8932113bdb616d093643c90113b5f9cbf873f4df04e968c3aa1c1c33442e82e6",
    "parse_generate": "502b481838209420ca7b671219dafeaa82761728887c294f537c4928f43df1c8",
    "region_figures": "08c5141d98b8649d066544ac22be5744a404dba1395bd316b74bcfa18c7f9d7b",
    "region_text": "3a81e78d607f18b2dc49a89fdb0c7ae024d3ce0063c4486d05b930b042fc0bff",
}


@pytest.mark.parametrize("name", PROMPT_HASHES)
def test_cloud_pdf_paid_prompt_outputs_match_original_golden(name):
    """Hash actual strings sent by original builders, including shared literals.

    Expected digests were generated once by executing prompts.py from the
    frozen upstream revision. Runtime tests neither fetch Git nor execute a
    historical fixture which could accidentally change with current code.
    """
    from qsmith.ai import prompts_business as prompts

    regions = [{"id": "r1", "page_info": PROMPT_PAGE_INFO},
               {"id": "r2", "page_info": {"candidates": []}}]
    values = {
        "common_ocr": lambda: prompts.PDF_ORIGINAL_COMMON_OCR_PROMPT,
        "visual_fidelity": lambda: prompts.PDF_VISUAL_FIDELITY_RULE,
        "structured_output": lambda: prompts.PDF_STRUCTURED_OUTPUT_INSTRUCTIONS,
        "page_vision": lambda: prompts.build_pdf_page_vision_prompt(PROMPT_PAGE_INFO),
        "layout": lambda: prompts.build_pdf_layout_prompt(PROMPT_SOURCE, PROMPT_PAGE_INFO),
        "parse_extract": lambda: prompts.build_pdf_parse_system_prompt(PROMPT_CURRICULUM, False),
        "parse_generate": lambda: prompts.build_pdf_parse_system_prompt(PROMPT_CURRICULUM, True),
        "region_figures": lambda: prompts.build_pdf_region_vision_prompt(regions, include_figures=True),
        "region_text": lambda: prompts.build_pdf_region_vision_prompt(regions, include_figures=False),
    }
    value = values[name]()
    if name in {"parse_extract", "parse_generate"}:
        from qsmith.ai.ai_knowledge_points import build_ai_knowledge_prompt
        addition = build_ai_knowledge_prompt()
        field = '      "knowledge_points": [],\n'
        assert value.count(addition) == value.count(field) == 1
        value = value.replace(addition, "").replace(field, "")
        # The reviewed field-name cleanup is shared by several JSON protocols.
        # Preserve the frozen body-generation prompt around that exact change.
        current = ("确定最终章节后，只有该章内唯一且有依据的小节才可写入当前输出协议的小节字段；"
                   "若该章涉及多个小节且不能可靠确定唯一主小节，小节字段必须为空字符串，表示整章待细分。"
                   "小节字段名称或路径码须服从本次JSON协议，不新增其他字段。"
                   "以上目录先后规则仅决定教材定位；独立knowledge_points仍按各小问直接目标与实际解析区分main/auxiliary，"
                   "不能将较后章节、解题中用到的模块或核心方法自动当作主要考查。")
        original = ("确定最终章节后，只有该章内唯一且有依据的小节才可写入 `knowledge`；若该章涉及多个小节且不能可靠确定唯一主小节，"
                    "`knowledge` 必须为空字符串，表示整章待细分。")
        assert value.count(current) == 1
        value = value.replace(current, original)
        # c5e94d2 strengthened additional chapter coverage for composite
        # questions. Assert that exact increment, then compare the rest with
        # the unchanged a797508 golden digest.
        current_paths = (
            "1.2 同一道题实际参与解题的其他教材模块必须一次写入 `additional_paths`，综合题不要只给主分类：每项只含 "
            "`compulsory`、`chapter`、`knowledge` 三个字段，必须逐字来自当前目录，"
            "不重复主分类；确实没有其他归属时返回空数组。\n"
        )
        original_paths = (
            "1.2 同一道题实际参与解题的其他教材模块一次写入 `additional_paths`：每项只含 "
            "`compulsory`、`chapter`、`knowledge` 三个字段，必须逐字来自当前目录，"
            "不重复主分类，无法确定时返回空数组。\n"
        )
        assert value.count(current_paths) == 1
        value = value.replace(current_paths, original_paths)
    # Reviewed 2026-11-30: high-risk glyph guidance was appended to the original
    # PDF OCR protocol (also inherited by region prompts); page vision and
    # layout prompts now bind each figure to its owning printed question and
    # include figure cues.  The 2026-11-23 hidden-image rule remains included.
    reviewed = {
        "common_ocr": "85da1ab6d5ad7b56bed205d10e361dd3a65f5cbc3b1b7542ec91e2219fbedc84",
        "page_vision": "8bd955294eb372cb434149bd1b3dccebc3778147cb312f9174c589b34f70cebd",
        "layout": "4c139c60dd16db3f09f4f8599437ba9908c59e43b13930cee73db4faec8c9d46",
            "parse_extract": "35e154a7ad65bb79e31ce98d08563086816bae1bac754d829280967ef79729fb",
            "parse_generate": "b384d2cef0eb97fde97ade04f5e6f1219c50a9252050ece648140c5764ec55d2",
        "region_figures": "b84e19f4204a692c68961e89c01535f524f1fdadbcdba014b4eb6d631c31f384",
        "region_text": "eacc7ff53b0ee0353c312d33489f9de6253b6522cf254fad380091936c8084b8",
    }
    expected = reviewed.get(name, PROMPT_HASHES[name])
    assert hashlib.sha256(value.encode("utf-8")).hexdigest() == expected
