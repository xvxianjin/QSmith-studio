"""HTTP routes: ingestion.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['upload_image', 'ocr_formula', 'review_ocr_figures', 'upload_tex_source', 'upload_markdown_source', 'upload_batch_images', 'ai_parse_paper', 'manual_crop_pdf', 'document_source_pages', 'upload_pdf_task', 'upload_docx_task', 'get_document_task_by_request', 'cancel_document_task_by_request', 'resume_document_task', 'download_document_source', 'get_pdf_task_status', 'retain_document_task', 'cancel_pdf_task', 'clear_temp_crops']

@router.post('/api/upload')
def upload_image(file: _core.UploadFile=_core.File(...)):
    try:
        raw = _core.read_stream_limited(file.file, _core.MAX_SINGLE_IMAGE_BYTES)
        normalized = _core.normalize_raster_image(raw)
        filename = f'{_core.uuid.uuid4().hex}{normalized.extension}'
        filepath = _core.os.path.join(_core.UPLOAD_DIR, filename)
        with open(filepath, 'wb') as f:
            f.write(normalized.data)
        relative_path = f'/{_core.UPLOAD_DIR_REL}/{filename}'
        return {'status': 'success', 'file_path': relative_path, 'filename': file.filename}
    except _core.UploadTooLargeError:
        return _core.JSONResponse(content={'status': 'error', 'message': f'图片过大，请上传 {_core.MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB 以内的文件。'}, status_code=413)
    except _core.InvalidImageError as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'图片上传失败: {str(e)}'}, status_code=400)
    except Exception as e:
        print(f'[Upload Error] {type(e).__name__}: {e}')
        return _core.JSONResponse(content={'status': 'error', 'message': '文件上传失败，请检查文件后重试。'}, status_code=500)

@router.post('/api/ocr')
def ocr_formula(file: _core.UploadFile=_core.File(...), engine: str=_core.Form(None), skip_tikz: bool=_core.Form(False), formula_only: bool=_core.Form(False), options_only: bool=_core.Form(False)):
    import re
    temp_filepath = None
    action = '选项重识别' if options_only else ('公式识图' if formula_only else '单题识图')
    try:
        if formula_only and options_only:
            raise ValueError('公式识别与选项重识别不能同时启用。')
        file_bytes = _core.read_stream_limited(file.file, _core.MAX_OCR_IMAGE_BYTES)
        normalized = _core.normalize_raster_image(file_bytes)
        image = _core.Image.open(_core.io.BytesIO(normalized.data)).convert('RGB')
        if not formula_only:
            image = _core.auto_crop_image(image)
        filename = f'ocr_original_{_core.uuid.uuid4().hex[:12]}.png'
        temp_filepath = _core.os.path.join(_core.UPLOAD_DIR, filename)
        image.save(temp_filepath, format='PNG')
        if not engine or engine == 'default':
            engine = _core.os.getenv('OCR_PREFER_ENGINE', 'siliconflow')
        print(f'[OCR Flow] 当前决策分配识图引擎: {engine}')
        latex_content = None
        confidence = 0.95
        provider = ''
        known_ocr_engines = {'deepseek', 'siliconflow', 'ali_bailian', 'bailian', 'zhongzhan', 'zhongzhan_gpt', 'zhongzhan_claude', 'magpie'}
        if engine in known_ocr_engines:
            ocr_provider = _core.resolve_ocr_provider(engine)
            if not getattr(ocr_provider, 'requires_api_key', True) or (ocr_provider.api_key and ocr_provider.api_key.strip()):
                try:
                    with _core.PDF_OCR_SEMAPHORE:
                        if formula_only:
                            latex_content = _core.ocr_via_provider(temp_filepath, ocr_provider, formula_only=True)
                        else:
                            latex_content = _core.ocr_via_provider(
                                temp_filepath, ocr_provider,
                                single_question_layout=True, options_only=options_only,
                            )
                    confidence = 0.99
                    provider = f'{ocr_provider.provider_label} ({ocr_provider.model_name})'
                except Exception as e:
                    print(f'[{ocr_provider.provider_label} 识别失败] 发生异常: {str(e)}')
            else:
                print(f'[OCR Flow Warning] 未配置 {ocr_provider.credential_label}，当前识图引擎无法启动！')
        if not latex_content:
            raise RuntimeError('当前分配的识图引擎无法启动或识别失败。请检查系统设置中所选识图平台的 API Key、模型名称和接口地址。')
        if formula_only:
            return {'status': 'success', 'latex': latex_content, 'confidence': confidence, 'provider': provider}
        recognized = _core.parse_single_ocr_response(latex_content)
        recognized = _core.refine_option_illustrations(recognized, image)
        recognized = _core.review_single_ocr_figures(recognized, temp_filepath, ocr_provider, post=_core.post_chat_completion, semaphore=_core.PDF_OCR_SEMAPHORE)
        prefer_draw = _core.os.getenv('PREFER_DRAW_MODEL', 'Qwen/Qwen3-VL-32B-Instruct')

        def draw_one(crop_path, text_context, instruction):
            return _core.draw_tikz_via_high_model(crop_path, prefer_draw, latex_content=text_context, instruction=instruction, require_image_support=True)

        def compile_one(code):
            preview = _core.compile_tikz_with_label_review(code, context=recognized['markdown'], adjust=True)
            if preview.collisions:
                (_core.Path(_core.UPLOAD_DIR) / _core.Path(preview.image_path).name).unlink(missing_ok=True)
                raise _core.TikzGeometryError('图中点名与线条重叠。')
            return preview
        figures = _core.materialize_ocr_illustrations(recognized, image, skip_tikz=skip_tikz, upload_root=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL, draw=draw_one, compile_tikz=compile_one, require_review=True, verified_crops=recognized['_verified_crops'])
        figures = _core.review_tikz_previews(figures, ocr_provider, upload_root=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL, summary=recognized['illustration_review'], post=_core.post_chat_completion, semaphore=_core.PDF_OCR_SEMAPHORE)
        latex_content = figures['markdown'].replace('\\,', '').replace('\\!', '')
        latex_content = _core.normalize_fillin_macro(latex_content)
        latex_content = _core.normalize_table_math_wrappers(latex_content)
        latex_content = _core.normalize_question_math_markdown(latex_content)
        if options_only:
            choices = re.search(r'\\begin\s*\{choices\}[\s\S]*?\\end\s*\{choices\}', latex_content)
            if not choices:
                raise ValueError('选项重识别没有形成完整的 choices 环境，请重新框选全部选项。')
            latex_content = choices.group(0).strip()
        first_asset = figures['tikz_assets'][0] if figures['tikz_assets'] else {}
        saved_filepath = temp_filepath
        temp_filepath = None
        return {'status': 'success', 'latex': latex_content, 'confidence': confidence, 'provider': provider, 'image_path': f'/{_core.UPLOAD_DIR_REL}/{_core.os.path.basename(saved_filepath)}', 'tikz_code': first_asset.get('tikz_code'), 'tikz_image_path': first_asset.get('image_path'), 'illustrations': figures['illustrations'], 'tikz_assets': figures['tikz_assets'], 'image_layouts': figures['image_layouts'], 'warnings': figures['warnings'], 'illustration_review': figures['illustration_review']}
    except _core.UploadTooLargeError:
        return _core.JSONResponse(content={'status': 'error', 'message': f'{action}失败: 图片不能超过 {_core.MAX_OCR_IMAGE_BYTES // (1024 * 1024)}MB。'}, status_code=413)
    except _core.InvalidImageError as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'{action}失败: {str(e)}'}, status_code=400)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'{action}失败: {str(e)}'}, status_code=500)
    finally:
        if temp_filepath and _core.os.path.exists(temp_filepath):
            try:
                _core.os.remove(temp_filepath)
            except Exception as e_cleanup:
                print(f'[OCR Flow Cleanup Error] 无法删除临时文件 {temp_filepath}: {str(e_cleanup)}')

@router.post('/api/ocr/figures/review')
def review_ocr_figures(payload: dict):
    """Re-run visual review for existing OCR slots without calling OCR again.

    The browser sends its current editor text and the original source image
    path; only verified source crops replace the placeholders.
    """
    try:
        image_path = payload.get('image_path')
        markdown = payload.get('markdown')
        figures = payload.get('figures')
        if not isinstance(image_path, str) or not image_path.strip():
            raise ValueError('缺少 OCR 原图路径。')
        source_path = _core.resolve_upload_asset(image_path, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
        recognized = _core.rebuild_ocr_illustrations(markdown, figures)
        engine = str(payload.get('engine') or 'default').strip().lower()
        if engine == 'default':
            engine = _core.os.getenv('OCR_PREFER_ENGINE', 'siliconflow')
        provider = _core.resolve_ocr_provider(engine)
        if getattr(provider, 'requires_api_key', True) and not (provider.api_key and provider.api_key.strip()):
            return _core.JSONResponse(content={'status': 'error', 'message': f'未配置 {provider.credential_label}，无法重新核对配图。'}, status_code=409)
        with _core.Image.open(source_path) as opened:
            image = opened.convert('RGB')
        recognized = _core.review_single_ocr_figures(recognized, source_path, provider, post=_core.post_chat_completion, semaphore=_core.PDF_OCR_SEMAPHORE)
        figures_out = _core.materialize_ocr_illustrations(recognized, image, skip_tikz=True, upload_root=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL, draw=None, compile_tikz=None, require_review=True, verified_crops=recognized['_verified_crops'])
        return {'status': 'success', 'latex': figures_out['markdown'], 'illustrations': figures_out['illustrations'], 'tikz_assets': [], 'image_layouts': figures_out['image_layouts'], 'warnings': figures_out['warnings'], 'illustration_review': recognized['illustration_review']}
    except _core.AssetSecurityError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    except (ValueError, OSError) as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    except Exception as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': f'重新核对配图失败: {exc}'}, status_code=500)

@router.post('/api/upload/tex-source')
def upload_tex_source(file: _core.UploadFile=_core.File(...)):
    """Decode and inspect a single TeX source file without executing it."""
    filename = file.filename or ''
    if not filename.lower().endswith('.tex'):
        return _core.JSONResponse(content={'status': 'error', 'message': '上传文件格式不正确，必须为 .tex 格式！'}, status_code=400)
    try:
        content = _core.read_stream_limited(file.file, _core.MAX_TEX_BYTES)
        result = _core.decode_and_prepare_tex(content)
        return {'status': 'success', 'source': result['source'], 'title': result['title'], 'diagnostics': result['diagnostics']}
    except _core.UploadTooLargeError:
        return _core.JSONResponse(content={'status': 'error', 'message': f'TeX 文件过大，请上传 {_core.MAX_TEX_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！'}, status_code=413)
    except ValueError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)

@router.post('/api/upload/markdown-source')
def upload_markdown_source(file: _core.UploadFile=_core.File(...)):
    """Decode a bounded Markdown source without reading its linked assets."""
    if not (file.filename or '').lower().endswith('.md'):
        return _core.JSONResponse(content={'status': 'error', 'message': '上传文件格式不正确，必须为 .md 格式！'}, status_code=400)
    try:
        result = _core.decode_and_prepare_markdown(_core.read_stream_limited(file.file, _core.MAX_MARKDOWN_BYTES))
        return {'status': 'success', 'source': result['source'], 'title': result['title'], 'diagnostics': result['diagnostics']}
    except _core.UploadTooLargeError:
        return _core.JSONResponse(content={'status': 'error', 'message': f'Markdown 文件过大，请上传 {_core.MAX_MARKDOWN_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！'}, status_code=413)
    except ValueError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)

@router.post('/api/upload/batch')
def upload_batch_images(files: _core.List[_core.UploadFile]=_core.File(...)):
    try:
        if not files or len(files) > 20:
            return _core.JSONResponse(content={'status': 'error', 'message': '配图数量必须为 1 至 20 张。'}, status_code=400)
        validated = []
        total_bytes = 0
        seen_names: set[str] = set()
        for file in files:
            original_name = _core.tex_asset_basename(file.filename or 'image') or 'image'
            normalized_name = original_name.casefold()
            if normalized_name in seen_names:
                raise ValueError(f'存在重名配图 {original_name}，请保留一张或先重命名。')
            seen_names.add(normalized_name)
            try:
                raw = _core.read_stream_limited(file.file, _core.MAX_SINGLE_IMAGE_BYTES)
            except _core.UploadTooLargeError as exc:
                raise ValueError(f'图片 {original_name} 超过 {_core.MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB。') from exc
            total_bytes += len(raw)
            if total_bytes > 50 * 1024 * 1024:
                raise ValueError('配图总大小不能超过 50MB。')
            try:
                normalized = _core.normalize_raster_image(raw)
            except _core.InvalidImageError as exc:
                raise ValueError(f'图片 {original_name} 不是安全的栅格图片。') from exc
            validated.append((original_name, normalized))
        mapping = {}
        for original_name, normalized in validated:
            filename = f'{_core.uuid.uuid4().hex}{normalized.extension}'
            filepath = _core.os.path.join(_core.UPLOAD_DIR, filename)
            with open(filepath, 'wb') as f:
                f.write(normalized.data)
            relative_path = f'/{_core.UPLOAD_DIR_REL}/{filename}'
            mapping[original_name] = relative_path
        return {'status': 'success', 'mapping': mapping}
    except (ValueError, OSError, _core.Image.DecompressionBombError) as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'批量图片上传失败: {str(e)}'}, status_code=400)

def _merge_import_answer_result(tex_result: dict, answer_result: dict, source_format: str) -> None:
    heading = '# 参考答案与解析' if source_format == 'markdown' else '\\section*{参考答案与解析}'
    main_source = str(tex_result.get('model_source') or '').rstrip()
    answer_source = str(answer_result.get('model_source') or '').lstrip()
    tex_result['model_source'] = f'{main_source}\n\n{heading}\n\n{answer_source}'.strip()
    target = tex_result.setdefault('diagnostics', {})
    extra = answer_result.get('diagnostics') or {}
    for key, value in extra.items():
        if key in ('source_format', 'question_count_estimate', 'document_body_extracted'):
            continue
        if isinstance(value, list):
            existing = target.get(key)
            if not isinstance(existing, list):
                existing = []
            for item in value:
                if key == 'warnings' and item == '未找到完整的 document 环境，已按正文片段处理':
                    continue
                if item not in existing:
                    existing.append(item)
            target[key] = existing
        elif isinstance(value, int) and not isinstance(value, bool):
            target[key] = int(target.get(key) or 0) + value
    target['model_characters'] = len(tex_result['model_source'])


def _read_import_answer_document(file):
    if file is None:
        return None, ''
    filename = str(file.filename or '')
    lower_name = filename.lower()
    if lower_name.endswith('.tex'):
        limit, message = _core.MAX_TEX_BYTES, '独立答案 TeX 文件过大。'
    elif lower_name.endswith('.md'):
        limit, message = _core.MAX_MARKDOWN_BYTES, '独立答案 Markdown 文件过大。'
    elif lower_name.endswith('.pdf'):
        limit, message = _core.MAX_PDF_BYTES, '独立答案 PDF 文件过大。'
    elif lower_name.endswith(('.docx', '.doc')):
        limit, message = _core.MAX_PDF_BYTES, '独立答案 Word 文件过大。'
    else:
        raise _core.HTTPException(
            status_code=400,
            detail='独立答案文档仅支持 .tex、.md、.pdf、.docx 和 .doc。',
        )
    try:
        content = _core.read_stream_limited(file.file, limit)
    except _core.UploadTooLargeError as exc:
        raise _core.HTTPException(status_code=413, detail=message) from exc
    if not content:
        raise _core.HTTPException(status_code=400, detail='独立答案文档为空。')
    if lower_name.endswith('.pdf') and not content.lstrip().startswith(b'%PDF-'):
        raise _core.HTTPException(status_code=400, detail='独立答案文件内容不是有效的 PDF 文档。')
    if lower_name.endswith('.docx') and not content.startswith(b'PK\x03\x04'):
        raise _core.HTTPException(status_code=400, detail='独立答案文件内容不是有效的 Word DOCX 压缩包。')
    if lower_name.endswith('.doc'):
        from qsmith.ingestion.word import doc_convert
        if not doc_convert.is_supported_legacy_doc_bytes(content):
            raise _core.HTTPException(status_code=400, detail='独立答案文件内容不是有效的 Word (.doc) 文档。')
        if not doc_convert.is_docx_bytes(content) and doc_convert.find_doc_converter() is None:
            raise _core.HTTPException(
                status_code=400,
                detail='当前环境未找到 Microsoft Word 或 LibreOffice，无法转换旧版独立答案 .doc 文件。',
            )
    return content, filename


@router.post('/api/ai/parse-paper')
def ai_parse_paper(latex_content: str=_core.Form(...), answer_content: str=_core.Form(''), answer_file: _core.Optional[_core.UploadFile]=_core.File(None), paper_title: str=_core.Form(''), image_mapping_json: str=_core.Form('{}'), generate_answers: str=_core.Form('false'), source_format: str=_core.Form('tex'), course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None), expected_version_code: _core.Optional[str]=_core.Form(None)):
    if not isinstance(latex_content, str):
        latex_content = ''
    if not isinstance(answer_content, str):
        answer_content = ''
    if not isinstance(paper_title, str):
        paper_title = ''
    if not isinstance(image_mapping_json, str):
        image_mapping_json = '{}'
    if not isinstance(generate_answers, str):
        generate_answers = 'false'
    if not isinstance(source_format, str):
        source_format = 'tex'
    if not isinstance(course_id, str):
        course_id = 'cn_hs_math'
    if not isinstance(curriculum_id, str):
        curriculum_id = None
    if not isinstance(expected_version_code, str):
        expected_version_code = None
    if source_format not in ('tex', 'markdown'):
        return _core.JSONResponse(content={'status': 'error', 'message': '源码格式仅支持 tex 或 markdown。'}, status_code=400)
    answer_file_bytes, answer_file_name = _read_import_answer_document(answer_file)
    if answer_content.strip() and answer_file_bytes is not None:
        return _core.JSONResponse(content={'status': 'error', 'message': '一次只能提供一份独立答案文档。'}, status_code=400)
    answer_file_prepared = False
    if answer_file_bytes is not None:
        lower_answer_name = answer_file_name.lower()
        same_text_format = (
            (source_format == 'tex' and lower_answer_name.endswith('.tex'))
            or (source_format == 'markdown' and lower_answer_name.endswith('.md'))
        )
        if same_text_format:
            decoder = (_core.decode_and_prepare_markdown if source_format == 'markdown'
                       else _core.decode_and_prepare_tex)
            answer_content = str(decoder(answer_file_bytes).get('source') or '')
            answer_file_prepared = True
    generate_answers_bool = generate_answers.lower() in ('true', '1', 'yes')
    parse_model = _core.os.getenv('PREFER_PARSE_MODEL') or _core.os.getenv('DEEPSEEK_PARSE_MODEL', 'deepseek-flash')
    provider = _core.resolve_text_provider(parse_model)
    api_key = provider.api_key
    api_base = provider.api_base
    model_name = provider.model_name
    provider_name = provider.provider_label
    if not api_key and getattr(provider, 'requires_api_key', True):
        return _core.JSONResponse(content={'status': 'error', 'message': f'未配置对应的 API Key ({provider.credential_label})，无法智能拆解试卷！请在工作台右上角设置面板进行配置。'}, status_code=400)
    try:
        image_mapping = _core.json.loads(image_mapping_json)
        if not isinstance(image_mapping, dict):
            image_mapping = {}
    except Exception:
        image_mapping = {}
    try:
        if answer_content.strip() and not latex_content.strip():
            return _core.JSONResponse(content={'status': 'error', 'message': '请先提供题目文档，再解析独立答案文档。'}, status_code=400)
        if len(latex_content.encode('utf-8', errors='ignore')) + len(answer_content.encode('utf-8', errors='ignore')) > _core.MAX_TEX_BYTES:
            return _core.JSONResponse(content={'status': 'error', 'message': f'题目与答案源码合计过大，请控制在 {_core.MAX_TEX_BYTES // (1024 * 1024)}MB 以内。'}, status_code=413)
        prepare_source = _core.prepare_markdown_source if source_format == 'markdown' else _core.prepare_tex_source
        tex_result = prepare_source(latex_content)
        if answer_content.strip():
            _merge_import_answer_result(tex_result, prepare_source(answer_content), source_format)
        answer_document_text = None
        if answer_file_bytes is not None and not answer_file_prepared:
            answer_document_text = _core._extract_answer_document_text(
                answer_file_bytes,
                answer_file_name,
                task_id=f"text-{_core.uuid.uuid4().hex[:12]}",
            )
        tex_diagnostics = tex_result['diagnostics']
        model_source, math_locks = _core.lock_visible_math(tex_result['model_source'], ('MD_' if source_format == 'markdown' else 'TEX_') + _core.uuid.uuid4().hex[:16], literal_ranges=_core.markdown_literal_ranges(tex_result['model_source']) if source_format == 'markdown' else ())
        tex_diagnostics['math_locks_created'] = len(math_locks)
        if not paper_title.strip() and tex_result['title']:
            paper_title = tex_result['title']
        course = _core.require_question_course(course_id)
        resolved_curriculum = _core.require_course_curriculum_version(expected_version_code, course, curriculum_id)
        curriculum = _core.import_curriculum_tree(course, curriculum_id, resolved_curriculum)
        physics_annotation = False
        catalog_semantics = {}
        image_evidence_status = "not_required"
        if course['subject'] == 'physics':
            knowledge_catalog = []
            exam = _core.course_curriculum_catalog(course, resolved_curriculum)['exam']
            system_instructions = _core.build_import_parse_system_prompt(
                curriculum, source_format, [], subject='physics', exam=exam,
                annotation_enabled=_core.is_physics_annotation_course(course['id']),
            )
            if _core.is_physics_annotation_course(course['id']):
                physics_annotation = True
                knowledge_catalog = _core.copy.deepcopy(_core.load_ai_knowledge_catalog(course_id=course['id']))
                catalog_semantics = _core.get_catalog_semantics(course_id=course['id'])
                image_evidence_status = _core.parse_image_evidence_status(model_source)
                system_instructions += _core.build_physics_annotation_prompt(
                    course_id=course['id'],
                    catalog_semantics=catalog_semantics,
                    image_evidence_status=image_evidence_status,
                )
        else:
            knowledge_catalog = _core.load_ai_knowledge_catalog()
            system_instructions = _core.build_import_parse_system_prompt(curriculum, source_format, knowledge_catalog)
        max_output_tokens = 65536
        data = {'model': model_name, 'messages': [{'role': 'system', 'content': system_instructions}, {'role': 'user', 'content': model_source}], 'response_format': {'type': 'json_object'}, 'temperature': 0.2, 'max_tokens': max_output_tokens}
        data = _core.apply_model_thinking_policy(data, provider=provider, task='parse')
        response = _core.post_chat_completion(provider, data, timeout=_core.PAPER_SPLIT_TIMEOUT_SECONDS, provider_name=provider_name)
        parsed_questions = _core.parse_paper_completion(response.json(), diagnostics=tex_diagnostics)
        _core.validate_import_knowledge(parsed_questions, curriculum, diagnostics=tex_diagnostics)
        lock_report = _core.reconcile_visible_math(parsed_questions, math_locks, tex_result['model_source'], tex_comments=source_format != 'markdown')
        previous_warnings = list(tex_diagnostics.get('warnings', []))
        tex_diagnostics.update(lock_report)
        tex_diagnostics['warnings'] = previous_warnings + lock_report.get('warnings', [])
        _core.finalize_source_answers(parsed_questions, tex_result['model_source'])
        if answer_document_text:
            _core._apply_independent_answer_document(
                parsed_questions,
                answer_document_text,
                answer_file_name,
                diagnostics=tex_diagnostics,
                model_config=parse_model,
            )
        tex_diagnostics['source_review_count'] = sum((bool(q.get('source_review', {}).get('required')) for q in parsed_questions))
        tex_diagnostics['question_count_actual'] = len(parsed_questions)
        estimated_count = tex_diagnostics.get('question_count_estimate', 0)
        if estimated_count and estimated_count != len(parsed_questions):
            tex_diagnostics.setdefault('warnings', []).append(f'源码约识别到 {estimated_count} 道题，但模型返回 {len(parsed_questions)} 道，请重点核对是否漏题或误拆。')
        for graphic_ref in tex_diagnostics.get('referenced_graphics', []):
            graphic_ref = str(graphic_ref)
            candidates = []
            for question in parsed_questions:
                content_graphics = _core.markdown_image_references(question.get('content', '') + '\n' + question.get('answer_markdown', '')) if source_format == 'markdown' else _core.re.findall('\\\\includegraphics(?:\\s*\\[[^\\]]*\\])?\\s*\\{([^}]+)\\}', question.get('content', ''))
                question_refs = content_graphics + [str(value) for value in question.get('referenced_images', [])]
                if any((_core.tex_asset_references_match(graphic_ref, value) for value in question_refs)):
                    candidates.append(question)
            if len(candidates) == 1 and (not any((_core.tex_asset_references_match(graphic_ref, existing) for existing in candidates[0]['referenced_images']))):
                candidates[0]['referenced_images'].append(graphic_ref)
            elif not candidates:
                tex_diagnostics.setdefault('unassigned_source_images', []).append(graphic_ref)
        for q in parsed_questions:
            extracted_source = q.get('source')
            content_str = q.get('content', '')
            prefix_match = _core.re.match('^(\\s*(?:\\d+[\\.、\\s]*)?)([\\(（])([^\\(（\\)）\\s]{4,})([\\)）])', content_str)
            if prefix_match:
                if not extracted_source:
                    extracted_source = prefix_match.group(3).strip()
                to_remove = prefix_match.group(1) + prefix_match.group(2) + prefix_match.group(3) + prefix_match.group(4)
                content_str = content_str.replace(to_remove, '', 1).strip()
                content_str = _core.re.sub('^[\\s、\\.．]+', '', content_str)
                q['content'] = content_str
            q['source'] = (extracted_source or paper_title).strip()
            q['exam_type'] = _core.classify_exam_type(q['source'], q.get('content', ''), paper_title)
            for field in ['content', 'answer_markdown']:
                if field in q and isinstance(q[field], str):
                    text = q[field]
                    if source_format == 'tex':
                        text = _core.re.sub('\\\\n(?![a-zA-Z])', '\n', text)
                    q[field] = text
            if source_format == 'markdown':
                _core.map_markdown_question_images(q, image_mapping, tex_diagnostics)
                _core.prepare_markdown_question_for_storage(q, tex_diagnostics)
                continue
            mapped_images = []
            ref_imgs = q.get('referenced_images', [])
            for ref_name in ref_imgs:
                ref_name = str(ref_name)
                found_path = None
                for orig_name, serv_path in image_mapping.items():
                    if _core.tex_asset_references_match(ref_name, orig_name):
                        found_path = serv_path
                        break
                if found_path:
                    if found_path not in mapped_images:
                        mapped_images.append(found_path)
                    include_pattern = _core.re.compile('\\\\includegraphics(?:\\s*\\[[^\\]]*\\])?\\s*\\{\\s*([^}]+?)\\s*\\}')
                    q['content'] = include_pattern.sub(lambda match: f'![插图]({found_path})' if _core.tex_asset_references_match(ref_name, match.group(1)) else match.group(0), q['content'])
                else:
                    tex_diagnostics.setdefault('unmapped_images', []).append(str(ref_name))
            q['image_paths'] = mapped_images
            for img_path in mapped_images:
                if img_path not in q['content']:
                    q['content'] += f'\n\n![插图]({img_path})\n\n'
        unmapped_images = sorted(set(tex_diagnostics.get('unmapped_images', [])))
        unassigned_images = sorted(set(tex_diagnostics.get('unassigned_source_images', [])))
        tex_diagnostics['unmapped_images'] = unmapped_images
        tex_diagnostics['unassigned_source_images'] = unassigned_images
        if unmapped_images:
            tex_diagnostics.setdefault('warnings', []).append(f"以下 {('Markdown' if source_format == 'markdown' else 'TeX')} 配图未找到同名上传文件：" + '、'.join(unmapped_images[:8]))
        if unassigned_images:
            tex_diagnostics.setdefault('warnings', []).append('以下配图未能确定所属题目：' + '、'.join(unassigned_images[:8]))
        if physics_annotation:
            for question in parsed_questions:
                _core.normalize_physics_question_annotation(
                    question,
                    course_id=course['id'],
                    catalog_semantics=catalog_semantics,
                    image_evidence_status=_core.question_image_evidence_status(question),
                )
        else:
            if course['subject'] == 'physics':
                for question in parsed_questions:
                    question.pop('facets', None)
                    question.pop('annotation_diagnostics', None)
                    question.pop('annotation_state', None)
            for question in parsed_questions:
                _core.annotate_ai_knowledge_points(question, knowledge_catalog)
        _core.separate_formula_notices(parsed_questions)
        _core.make_source_review_advisory(parsed_questions, tex_diagnostics)
        return {'status': 'success', 'questions': parsed_questions, 'tex_diagnostics': tex_diagnostics, 'source_format': source_format}
    except _core.HTTPException as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc.detail), 'tex_diagnostics': locals().get('tex_diagnostics', {})}, status_code=exc.status_code)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'试卷解析失败: {str(e)}', 'tex_diagnostics': locals().get('tex_diagnostics', {})}, status_code=500)

@router.post('/api/ai/manual-crop-pdf')
def manual_crop_pdf(payload: dict):
    """Crop locally, including retained projects whose runtime task expired."""
    project_id = payload.get('project_id') if isinstance(payload, dict) else None
    if project_id:
        try:
            if not _core.DOCUMENT_PROJECTS:
                raise _core.DocumentProjectError('本地工程未启用。')
            with _core.DOCUMENT_PROJECTS.operation(project_id):
                _core.DOCUMENT_PROJECTS.touch(project_id)
                return _core._manual_crop_pdf_impl(payload, project_id)
        except _core.DocumentProjectError as exc:
            return _core.JSONResponse({'status': 'error', 'message': str(exc)}, status_code=409)
    return _core._manual_crop_pdf_impl(payload)

@router.post('/api/document/source-pages')
def document_source_pages(payload: dict):
    """Return (and lazily render) source page images for a Word task."""
    try:
        task_id = payload.get('task_id') if isinstance(payload, dict) else None
        if not task_id:
            raise ValueError('缺少任务 ID。')
        search_text = payload.get('search_text') if isinstance(payload, dict) else ''
        page_number = payload.get('page_number') if isinstance(payload, dict) else None
        return _core._ensure_document_page_images(task_id, str(search_text or ''), page_number)
    except ValueError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    except Exception as exc:
        print(f'[Source Pages Error] {type(exc).__name__}: {exc}')
        return _core.JSONResponse(content={'status': 'error', 'message': '原文档页面渲染失败，请稍后重试。'}, status_code=500)

@router.post('/api/upload/pdf-task')
def upload_pdf_task(file: _core.UploadFile=_core.File(...), answer_file: _core.Optional[_core.UploadFile]=_core.File(None), generate_answers: str=_core.Form('false'), page_range: _core.Optional[str]=_core.Form(None), pdf_strategy: str=_core.Form('native_preferred'), pdf_verify_suspicions: bool=_core.Form(True), client_request_id: str=_core.Form(''), paper_title: str=_core.Form(''), whole_page_ocr_dpi: int=_core.Form(150), pdf_mineru_figures: str=_core.Form('system'), pdf_ocr_engine: str=_core.Form('existing'), pdf_parse_model: str=_core.Form(''), course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None)):
    try:
        from qsmith.ingestion.pdf.mineru_api import mineru_api_token
        course = _core.require_question_course(course_id)
        resolved_curriculum = _core.require_course_curriculum_version(None, course, curriculum_id)
        client_request_id = _core._document_request_id(client_request_id)
        if pdf_strategy not in _core.PDF_STRATEGIES:
            return _core.JSONResponse(content={'status': 'error', 'message': '不支持的 PDF 解析策略。'}, status_code=400)
        if whole_page_ocr_dpi not in {150, 300} or pdf_mineru_figures not in _core.PDF_MINERU_FIGURE_MODES or pdf_ocr_engine not in _core.PDF_OCR_ENGINES or (not _core._valid_pdf_split_model(pdf_parse_model)):
            raise _core.HTTPException(status_code=400, detail='PDF 识图分辨率、配图方式、转录方式或拆题模型无效。')
        if pdf_strategy != 'layout_aware':
            whole_page_ocr_dpi, pdf_mineru_figures, pdf_ocr_engine = (150, 'system', 'existing')
        if (pdf_mineru_figures == 'mineru' or pdf_ocr_engine == 'mineru') and (not mineru_api_token()):
            raise _core.HTTPException(status_code=400, detail='请在 API 设置中填写 MinerU API Token。')
        if pdf_parse_model:
            parse_provider = _core.resolve_text_provider(pdf_parse_model)
            if getattr(parse_provider, 'requires_api_key', True) and not parse_provider.api_key:
                raise _core.HTTPException(status_code=400, detail='所选拆题 API 尚未配置凭证，请检查 API 设置。')
        generate_answers_bool = generate_answers.lower() in ('true', '1', 'yes')
        filename = file.filename or ''
        if not filename.lower().endswith('.pdf'):
            return _core.JSONResponse(content={'status': 'error', 'message': '上传文件格式不正确，必须为 .pdf 格式！'}, status_code=400)
        try:
            content = _core.read_stream_limited(file.file, _core.MAX_PDF_BYTES)
        except _core.UploadTooLargeError:
            return _core.JSONResponse(content={'status': 'error', 'message': f'PDF 文件过大，请上传 {_core.MAX_PDF_BYTES // (1024 * 1024)}MB 以内的试卷文件！'}, status_code=413)
        if not content.lstrip().startswith(b'%PDF-'):
            return _core.JSONResponse(content={'status': 'error', 'message': '文件内容不是有效的 PDF 文档！'}, status_code=400)
        answer_bytes, answer_filename = _read_import_answer_document(answer_file)
        options = dict(generate_answers=generate_answers_bool, page_range=page_range, pdf_strategy=pdf_strategy, pdf_verify_suspicions=bool(pdf_verify_suspicions) if pdf_strategy == 'layout_aware' else False, paper_title=paper_title.strip(), course_id=course['id'], curriculum_id=resolved_curriculum)
        visual_options = {}
        if whole_page_ocr_dpi != 150:
            visual_options['whole_page_ocr_dpi'] = whole_page_ocr_dpi
        if pdf_mineru_figures != 'system':
            visual_options['pdf_mineru_figures'] = pdf_mineru_figures
        if pdf_ocr_engine != 'existing':
            visual_options['pdf_ocr_engine'] = pdf_ocr_engine
        if pdf_parse_model:
            visual_options['pdf_parse_model'] = pdf_parse_model
        options.update(visual_options)
        visual_options.update(course_id=course['id'], curriculum_id=resolved_curriculum)
        worker = _core.partial(_core.run_pdf_parsing_task, **visual_options)
        queue_kwargs = ({'answer_bytes': answer_bytes, 'answer_filename': answer_filename}
                        if answer_bytes is not None else {})
        return _core._queue_document_upload(content, filename, 'pdf', client_request_id, options, worker, (generate_answers_bool, page_range, pdf_strategy, options['pdf_verify_suspicions']), **queue_kwargs)
    except _core.HTTPException:
        raise
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'创建 PDF 解析任务失败: {str(e)}'}, status_code=500)

@router.post('/api/upload/docx-task')
def upload_docx_task(file: _core.UploadFile=_core.File(...), answer_file: _core.Optional[_core.UploadFile]=_core.File(None), generate_answers: str=_core.Form('false'), docx_verify_suspicions: str=_core.Form('true'), client_request_id: str=_core.Form(''), paper_title: str=_core.Form(''), course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None)):
    try:
        course = _core.require_question_course(course_id)
        resolved_curriculum = _core.require_course_curriculum_version(None, course, curriculum_id)
        client_request_id = _core._document_request_id(client_request_id)
        generate_answers_bool = generate_answers.lower() in ('true', '1', 'yes')
        filename = file.filename or ''
        lower_filename = filename.lower()
        if not lower_filename.endswith(('.docx', '.doc')):
            return _core.JSONResponse(content={'status': 'error', 'message': '上传文件格式不正确，必须为 .docx 或 .doc 格式！'}, status_code=400)
        try:
            content = _core.read_stream_limited(file.file, _core.MAX_PDF_BYTES)
        except _core.UploadTooLargeError:
            return _core.JSONResponse(content={'status': 'error', 'message': f'Word 文件过大，请上传 {_core.MAX_PDF_BYTES // (1024 * 1024)}MB 以内的试卷文件！'}, status_code=413)
        if lower_filename.endswith('.docx'):
            if len(content) < 4 or content[:4] != b'PK\x03\x04':
                return _core.JSONResponse(content={'status': 'error', 'message': '文件内容不是有效的 Word DOCX 压缩包！'}, status_code=400)
        else:
            from qsmith.ingestion.word import doc_convert
            if not doc_convert.is_supported_legacy_doc_bytes(content):
                return _core.JSONResponse(content={'status': 'error', 'message': '文件内容不是有效的 Word (.doc) 文档！'}, status_code=400)
            if not doc_convert.is_docx_bytes(content) and doc_convert.find_doc_converter() is None:
                return _core.JSONResponse(
                    content={'status': 'error', 'message': '当前环境未找到 Microsoft Word 或 LibreOffice，无法转换旧版 .doc 文件，请先在 Word/WPS 中另存为 .docx 后再导入。'},
                    status_code=400,
                )
        answer_bytes, answer_filename = _read_import_answer_document(answer_file)
        options = dict(generate_answers=generate_answers_bool, docx_verify_suspicions=docx_verify_suspicions.lower() in ('true', '1', 'yes'), paper_title=paper_title.strip(), course_id=course['id'], curriculum_id=resolved_curriculum)
        queue_kwargs = ({'answer_bytes': answer_bytes, 'answer_filename': answer_filename}
                        if answer_bytes is not None else {})
        return _core._queue_document_upload(content, filename, 'docx', client_request_id, options, _core.run_docx_parsing_task, (generate_answers_bool, options['docx_verify_suspicions']), function_kwargs={'course_id': course['id'], 'curriculum_id': resolved_curriculum}, **queue_kwargs)
    except _core.HTTPException:
        raise
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'创建 Word 解析任务失败: {str(e)}'}, status_code=500)

@router.get('/api/tasks/by-request/{client_request_id}/status')
def get_document_task_by_request(client_request_id: str):
    request_id = _core._document_request_id(client_request_id)
    if not request_id:
        raise _core.HTTPException(status_code=400, detail='缺少文档请求标识。')
    with _core.DOCUMENT_TASKS._lock:
        task_id = next((key for key, record in _core.DOCUMENT_TASKS._records.items() if record.state.get('client_request_id') == request_id), None)
    task = _core.DOCUMENT_TASKS.snapshot(task_id) if task_id else None
    if task is not None:
        return _core._document_status(task_id, task)
    if _core.DOCUMENT_TASKS.request_cancelled(request_id):
        return {'status': 'cancelled', 'client_request_id': request_id, 'can_resume': False}
    raise _core.HTTPException(status_code=404, detail='尚未找到本次上传任务，请稍后重新连接。')

@router.post('/api/tasks/cancel-by-request')
def cancel_document_task_by_request(payload: dict):
    request_id = _core._document_request_id(payload.get('client_request_id'))
    if not request_id:
        raise _core.HTTPException(status_code=400, detail='缺少文档请求标识。')
    records = _core.DOCUMENT_TASKS.cancel_by_request(request_id, document_type=payload.get('document_type'))
    if any((record and record.get('status') in {'completed', 'error'} for record in records)):
        return {'status': 'success', 'cancelled': False, 'task_status': records[0]['status'], 'task_id': records[0].get('task_id')}
    return {'status': 'success', 'cancelled': bool(records), 'cancellation_pending': not bool(records)}

@router.post('/api/tasks/{task_id}/resume')
def resume_document_task(task_id: str):
    task = _core.DOCUMENT_TASKS.snapshot(task_id)
    if not task or not task.get('document_input'):
        raise _core.HTTPException(status_code=404, detail='没有可继续处理的原文档。')
    pdf_partial_resume = _core._can_resume_cloud_pdf_partial(task_id, task)
    split_retry = task.get('pdf_split_resume_state') if _core._can_retry_pdf_split(task_id, task) else None
    if task.get('status') not in {'error', 'interrupted'} and (not pdf_partial_resume):
        raise _core.HTTPException(status_code=409, detail='该任务当前不能继续处理。')
    if _core.PDF_CLOUD_ONLY and task.get('document_type') == 'pdf' and (not (pdf_partial_resume or split_retry)):
        raise _core.HTTPException(status_code=409, detail='PDF 已恢复原版处理流程，请重新上传试卷。')
    source = task['document_input']
    content = _core._read_document_source(task_id, task)
    if source.get('curriculum_sha256') != _core._document_curriculum_sha256():
        raise _core.HTTPException(status_code=409, detail='教材目录已变化，请保留原结果与原文件，重新上传后按当前教材分类。')
    options = source.get('options')
    option_names = {'generate_answers', 'page_range', 'pdf_strategy', 'pdf_verify_suspicions', 'paper_title'} if source.get('document_type') == 'pdf' else {'generate_answers', 'docx_verify_suspicions', 'paper_title'}
    course_option_names = option_names | {'course_id', 'curriculum_id'}
    optional = _core.PDF_OPTIONAL_SETTINGS if source.get('document_type') == 'pdf' else frozenset()
    if source.get('document_type') not in {'pdf', 'docx'} or not isinstance(options, dict) or set(options) - optional not in (option_names, course_option_names) or (not isinstance(source.get('filename'), str)) or ('course_id' in options and (not isinstance(options.get('course_id'), str))) or ('curriculum_id' in options and (not isinstance(options.get('curriculum_id'), str))):
        raise _core.HTTPException(status_code=409, detail='原文档解析设置不完整，请重新上传。')
    answer_source = source.get('answer_source')
    if answer_source is not None and (
            not isinstance(answer_source, dict)
            or not isinstance(answer_source.get('filename'), str)
            or not isinstance(answer_source.get('sha256'), str)
            or type(answer_source.get('bytes')) is not int):
        raise _core.HTTPException(status_code=409, detail='独立答案文档记录不完整，请重新上传。')
    if not _core._document_answer_source_available(task_id, task):
        raise _core.HTTPException(status_code=409, detail='独立答案文档已不可用，请重新上传。')
    if type(options.get('generate_answers')) is not bool or not isinstance(options.get('paper_title'), str) or (source['document_type'] == 'pdf' and (type(options.get('pdf_verify_suspicions')) is not bool or options.get('pdf_strategy') not in _core.PDF_STRATEGIES or type(options.get('whole_page_ocr_dpi', 150)) is not int or (options.get('whole_page_ocr_dpi', 150) not in {150, 300}) or (options.get('pdf_mineru_figures', 'system') not in _core.PDF_MINERU_FIGURE_MODES) or (options.get('pdf_ocr_engine', 'existing') not in _core.PDF_OCR_ENGINES) or (not _core._valid_pdf_split_model(options.get('pdf_parse_model', ''))) or (options.get('page_range') is not None and (not isinstance(options['page_range'], str))))) or (source['document_type'] == 'docx' and type(options.get('docx_verify_suspicions')) is not bool):
        raise _core.HTTPException(status_code=409, detail='原文档解析设置无效，请重新上传。')
    resume_course = _core.require_question_course(options.get('course_id') or 'cn_hs_math')
    resume_curriculum = _core.resolve_course_curriculum(resume_course, options.get('curriculum_id'))
    options = dict(options)
    options['course_id'] = resume_course['id']
    options['curriculum_id'] = resume_curriculum
    options.pop('paper_title', None)
    function = _core.run_pdf_parsing_task if source['document_type'] == 'pdf' else _core.run_docx_parsing_task
    checkpoint = task.get('pdf_resume_state') if source['document_type'] == 'pdf' else task.get('docx_resume_state') or task.get('docx_source_cache')
    if split_retry:
        options['split_retry'] = split_retry
    try:
        if pdf_partial_resume:
            _core._restart_cloud_pdf_partial(task_id)
        else:
            _core.DOCUMENT_TASKS.restart(task_id)
        _core.DOCUMENT_TASKS.submit(task_id, function, task_id, content, source['filename'], **options, resume_state=checkpoint)
    except _core.TaskQueueFull as exc:
        _core.DOCUMENT_TASKS.fail(task_id, str(exc))
        raise _core.HTTPException(status_code=429, detail=str(exc))
    except ValueError as exc:
        raise _core.HTTPException(status_code=409, detail=str(exc))
    return {'status': 'success', 'task_id': task_id}

@router.get('/api/tasks/{task_id}/source')
def download_document_source(task_id: str):
    from urllib.parse import quote
    task = _core.DOCUMENT_TASKS.snapshot(task_id)
    if not task or not task.get('document_input'):
        raise _core.HTTPException(status_code=404, detail='没有可下载的原文档。')
    content = _core._read_document_source(task_id, task)
    source = task['document_input']
    filename = str(source.get('filename') or ('原文档.pdf' if source.get('document_type') == 'pdf' else '原文档.docx'))
    filename = filename.replace('\\', '/').rsplit('/', 1)[-1]
    media_type = 'application/pdf' if source.get('document_type') == 'pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    return _core.Response(content=content, media_type=media_type, headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename, safe='')})

@router.get('/api/tasks/{task_id}/status')
def get_pdf_task_status(task_id: str, include_pdf_preview: bool=True):
    task = _core.DOCUMENT_TASKS.snapshot(task_id)
    if not task:
        return _core.JSONResponse(content={'status': 'error', 'message': '未找到对应的任务 ID！'}, status_code=404)
    if not include_pdf_preview and task.get('status') == 'source_verification' and task.get('pdf_review_preview'):
        task.pop('data', None)
    return _core._document_status(task_id, task)

@router.post('/api/tasks/{task_id}/retain')
def retain_document_task(task_id: str):
    if _core.DOCUMENT_TASKS.retain(task_id):
        return {'status': 'success'}
    raise _core.HTTPException(status_code=404, detail='任务已过期或不可续期；已生成图片仍可通过原地址恢复。')

@router.post('/api/tasks/{task_id}/cancel')
def cancel_pdf_task(task_id: str):
    current = _core.DOCUMENT_TASKS.snapshot(task_id)
    if current is None:
        return _core.JSONResponse(content={'status': 'error', 'message': '未找到对应的任务 ID！'}, status_code=404)
    current_status = current.get('status')
    if current_status in {'completed', 'error'}:
        return _core.JSONResponse(content={'status': 'error', 'message': '任务已结束，无法再中止。', 'task_status': current_status}, status_code=409)
    if current_status == 'cancelled':
        return {'status': 'success', 'message': '任务已中止。', 'task_status': 'cancelled'}
    task = _core.DOCUMENT_TASKS.cancel(task_id)
    if task is None:
        return _core.JSONResponse(content={'status': 'error', 'message': '未找到对应的任务 ID！'}, status_code=404)
    if task.get('status') != 'cancelled':
        return _core.JSONResponse(content={'status': 'error', 'message': '任务已结束，无法再中止。', 'task_status': task.get('status')}, status_code=409)
    if task.get('pdf_review_preview') and task.get('data'):
        return {'status': 'success', 'message': '已停止核验，当前题卡及原页仍可校对。', 'task_status': 'cancelled'}
    removed = _core._delete_task_temp_assets(list(task.get('temp_assets', [])))
    return {'status': 'success', 'message': f'任务已成功中止，已清理 {removed} 个临时资产', 'task_status': 'cancelled'}

@router.post('/api/ai/clear-temp-crops')
def clear_temp_crops(payload: dict):
    """物理删除传递来的未入库临时裁剪图片路径"""
    try:
        paths = payload.get('paths', [])
        if not isinstance(paths, list):
            raise ValueError('paths 必须是数组。')
        removed_count = _core._delete_task_temp_assets(paths)
        return {'status': 'success', 'message': f'成功物理清除 {removed_count} 张废弃插图图片。'}
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'清理临时插图出错: {str(e)}'}, status_code=500)
