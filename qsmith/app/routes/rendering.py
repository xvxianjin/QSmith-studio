"""HTTP routes: rendering.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['format_fraction_style', 'render_tikz_endpoint', 'correct_tikz_endpoint', 'get_paper_export_preflight', 'export_paper_tex', 'export_paper_bundle', 'export_paper_pdf', 'get_pandoc_runtime_status', 'install_pandoc_runtime', 'get_pandoc_install_status', 'export_paper_word']


def _paper_subject(payload: dict, course: dict) -> str:
    """Use the teacher-editable subject label, falling back to the course."""
    metadata = payload.get('metadata')
    label = metadata.get('subject_label') if isinstance(metadata, dict) else None
    if isinstance(label, str) and len(label) <= 40:
        return label.strip()
    if payload.get('paper_type') in {'ap_exam', 'ap_practice'}:
        return 'Physics'
    return '数学' if course['subject'] == 'math' else '物理'


@router.post('/api/format/fractions')
def format_fraction_style(text: str=_core.Form('', max_length=200000)):
    """Format an editor snapshot without reading or writing stored questions."""
    normalized = _core.normalize_fraction_style(text)
    return {'text': normalized, 'changed': normalized != text}

@router.post('/api/render_tikz')
def render_tikz_endpoint(tikz_code: str=_core.Form(...), context: str=_core.Form(''), review_labels: bool=_core.Form(False), adjust_labels: bool=_core.Form(False)):
    """接收 TikZ 代码并编译成静态 PNG，返回其相对路径"""
    try:
        circle_review = {}
        if review_labels or adjust_labels:
            preview = _core.compile_tikz_with_label_review(tikz_code, context=context, adjust=adjust_labels, circle_review=circle_review)
            response = {'status': 'success', 'image_path': preview.image_path}
            if preview.code != tikz_code:
                response['tikz_code'] = preview.code
            if preview.collisions:
                response['label_collisions'] = preview.collisions
        else:
            image_path = _core.compile_tikz_to_png(tikz_code, context=context, circle_review=circle_review) if context or _core.wants_circle_review(tikz_code) else _core.compile_tikz_to_png(tikz_code)
            response = {'status': 'success', 'image_path': image_path}
        if circle_review:
            response['circle_review'] = circle_review
        return response
    except Exception as e:
        raise _core.HTTPException(status_code=400, detail=str(e))

@router.post('/api/correct_tikz')
def correct_tikz_endpoint(tikz_code: str=_core.Form(...), original_image_path: str=_core.Form(...), user_prompt: str=_core.Form(None)):
    """利用用户指定的高级绘图模型进行 TikZ 纠错，支持人工指导意见注入"""
    import base64
    prefer_draw = _core.os.getenv('PREFER_DRAW_MODEL', 'Qwen/Qwen3-VL-32B-Instruct')
    draw_provider = _core.resolve_draw_provider(prefer_draw)
    if not draw_provider.api_key and getattr(draw_provider, 'requires_api_key', True):
        raise _core.HTTPException(status_code=400, detail=f'未配置 {draw_provider.credential_label}！请在设置面板中配置后重试。')
    print(f'[TikZ Correction] 启用 {draw_provider.provider_label} 高级模型进行纠错: {draw_provider.model_name}, Base URL: {draw_provider.chat_completions_url}')
    try:
        clean_original_path = _core.resolve_upload_asset(original_image_path, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
    except _core.AssetSecurityError as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        with open(clean_original_path, 'rb') as f:
            encoded_original = base64.b64encode(f.read()).decode('utf-8')
    except Exception as e:
        raise _core.HTTPException(status_code=400, detail=f'读取原始图片失败: {str(e)}')
    rendered_image_path = None
    compile_error_log = None
    try:
        rendered_image_path = _core.compile_tikz_to_png(tikz_code)
    except Exception as e:
        compile_error_log = str(e)
    if rendered_image_path:
        try:
            clean_rendered_path = _core.resolve_upload_asset(rendered_image_path, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
        except _core.AssetSecurityError as exc:
            raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            with open(clean_rendered_path, 'rb') as f:
                encoded_rendered = base64.b64encode(f.read()).decode('utf-8')
        except Exception as e:
            raise _core.HTTPException(status_code=400, detail=f'读取渲染出的 TikZ 图片失败: {str(e)}')
        prompt = _core.build_tikz_correction_prompt(tikz_code, user_guidance=user_prompt, rendered_comparison=True)
        content_payload = [{'type': 'text', 'text': prompt}, {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{encoded_original}'}}, {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{encoded_rendered}'}}]
        try:
            clean_rendered_path.unlink()
        except Exception:
            pass
    else:
        prompt = _core.build_tikz_correction_prompt(tikz_code, user_guidance=user_prompt, compile_error_log=compile_error_log, rendered_comparison=False)
        content_payload = [{'type': 'text', 'text': prompt}, {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{encoded_original}'}}]
    try:
        corrected_code = _core.request_tikz_completion(draw_provider, content_payload, timeout=_core.AI_REQUEST_TIMEOUT_SECONDS)
        return {'status': 'success', 'corrected_code': corrected_code, 'mode': 'visual_diff' if rendered_image_path else 'error_recovery'}
    except Exception as e:
        raise _core.HTTPException(status_code=400, detail=f'AI 纠错请求失败: {str(e)}')

@router.get('/api/paper/export/preflight/{report_id}')
def get_paper_export_preflight(report_id: str):
    """Read the bounded local audit snapshot associated with one export."""
    try:
        return {'status': 'success', 'preflight': _core.read_export_preflight(report_id)}
    except (OSError, ValueError):
        return _core.JSONResponse(content={'status': 'error', 'message': '导出预检记录不存在或已过期。'}, status_code=404)

@router.post('/api/paper/export/tex')
def export_paper_tex(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """导出 LaTeX 源码 ZIP 压缩包"""
    try:
        title = payload.get('title', '2026年高中数学模拟考试试卷')
        subtitle = payload.get('subtitle', '')
        paper_type = payload.get('paper_type', 'exam')
        show_secret = payload.get('show_secret', True)
        show_notice = payload.get('show_notice', True)
        questions_input = payload.get('questions', [])
        questions_data = _core._prepare_paper_export_questions(questions_input, db)
        _export_course, _export_curriculum, _export_structure = _core._validate_export_paper_structure(payload, questions_data)
        tex_main = _core.build_latex_document(title, subtitle, paper_type, questions_data, include_answers=False, show_secret=show_secret, show_notice=show_notice, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        tex_ans = _core.build_latex_document(title + ' (参考答案与解析)', subtitle, paper_type, questions_data, include_answers=True, show_secret=show_secret, show_notice=show_notice, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        if paper_type == 'exam_19':
            tex_answer_sheet = _core.build_answer_sheet_latex(title, subtitle, questions_data)
        else:
            tex_answer_sheet = None
        preflight, image_paths = _core.preflight_paper_export(questions_data, {'paper': tex_main, 'answers': tex_ans, 'answer_sheet': tex_answer_sheet}, target='tex', uploads_dir=_core.UPLOAD_DIR, upload_url_prefix=_core.UPLOAD_DIR_REL)
        zip_bytes = _core.create_tex_zip_package(title, tex_main, tex_ans, image_paths, answer_sheet_tex=tex_answer_sheet, preflight_report=preflight)
        from urllib.parse import quote
        safe_title = _core.re.sub('[/\\\\?%*:|"<>]', '_', title.strip()) or '试卷'
        encoded_filename = quote(f'{safe_title}.zip')
        return _core.Response(content=zip_bytes, media_type='application/zip', headers={'X-Export-Preflight-ID': preflight['id'], 'Content-Disposition': f"""attachment; filename="paper_export.zip"; filename*=utf-8''{encoded_filename}"""})
    except _core.HTTPException:
        raise
    except _core.ExportPreflightError as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e), 'preflight': e.report}, status_code=400)
    except (_core.PaperExportValidationError, _core.PaperStructureError) as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e)}, status_code=400)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'生成 LaTeX 源码失败: {str(e)}'}, status_code=500)

@router.post('/api/paper/export/bundle')
def export_paper_bundle(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """一键导出合并全套 Zip 压缩包（包含 LaTeX 源码、相关插图以及已编译好的 PDF）"""
    try:
        title = payload.get('title', '2026年高中数学模拟考试试卷')
        subtitle = payload.get('subtitle', '')
        paper_type = payload.get('paper_type', 'exam')
        show_secret = payload.get('show_secret', True)
        show_notice = payload.get('show_notice', True)
        questions_input = payload.get('questions', [])
        questions_data = _core._prepare_paper_export_questions(questions_input, db)
        _export_course, _export_curriculum, _export_structure = _core._validate_export_paper_structure(payload, questions_data)
        tex_main = _core.build_latex_document(title, subtitle, paper_type, questions_data, include_answers=False, show_secret=show_secret, show_notice=show_notice, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        tex_ans = _core.build_latex_document(title + ' (参考答案与解析)', subtitle, paper_type, questions_data, include_answers=True, show_secret=show_secret, show_notice=show_notice, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        if paper_type == 'exam_19':
            tex_answer_sheet = _core.build_answer_sheet_latex(title, subtitle, questions_data)
        else:
            tex_answer_sheet = None
        preflight, image_paths = _core.preflight_paper_export(questions_data, {'paper': tex_main, 'answers': tex_ans, 'answer_sheet': tex_answer_sheet}, target='bundle', uploads_dir=_core.UPLOAD_DIR, upload_url_prefix=_core.UPLOAD_DIR_REL)
        compiled = {}
        for name, source in (('试卷正文', tex_main), ('参考答案与解析', tex_ans), ('答题卡', tex_answer_sheet)):
            if not source:
                continue
            pdf_bytes, compile_log = _core.compile_tex_to_pdf(source, image_paths)
            if not pdf_bytes:
                diagnostic = _core.explain_latex_compile_error(compile_log, source)
                diagnostic['document'] = name
                return _core.JSONResponse(content={'status': 'error', 'message': f"{name}：{diagnostic['summary']}。未生成不完整归档。", 'diagnostic': diagnostic, 'preflight': preflight}, status_code=400)
            compiled[name] = pdf_bytes
        main_pdf_bytes = compiled['试卷正文']
        ans_pdf_bytes = compiled['参考答案与解析']
        answer_sheet_pdf_bytes = compiled.get('答题卡')
        zip_bytes = _core.create_full_bundle_zip_package(title, tex_main, tex_ans, image_paths, answer_sheet_tex=tex_answer_sheet, main_pdf_bytes=main_pdf_bytes, ans_pdf_bytes=ans_pdf_bytes, answer_sheet_pdf_bytes=answer_sheet_pdf_bytes, preflight_report=preflight)
        from urllib.parse import quote
        safe_title = _core.re.sub('[/\\\\?%*:|"<>]', '_', title.strip()) or '试卷'
        filename = f'{safe_title}_全套归档.zip'
        encoded_filename = quote(filename)
        return _core.Response(content=zip_bytes, media_type='application/zip', headers={'X-Export-Preflight-ID': preflight['id'], 'Content-Disposition': f"""attachment; filename="paper_bundle.zip"; filename*=utf-8''{encoded_filename}"""})
    except _core.HTTPException:
        raise
    except _core.ExportPreflightError as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e), 'preflight': e.report}, status_code=400)
    except (_core.PaperExportValidationError, _core.PaperStructureError) as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e)}, status_code=400)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'生成全套合并包失败: {str(e)}'}, status_code=500)

@router.post('/api/paper/export/pdf')
def export_paper_pdf(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """在线静默编译生成高清 PDF"""
    try:
        title = payload.get('title', '2026年高中数学模拟考试试卷')
        subtitle = payload.get('subtitle', '')
        paper_type = payload.get('paper_type', 'exam_19')
        target = payload.get('target', 'paper')
        include_answers = payload.get('include_answers', False)
        show_secret = payload.get('show_secret', True)
        show_notice = payload.get('show_notice', True)
        questions_input = payload.get('questions', [])
        questions_data = _core._prepare_paper_export_questions(questions_input, db)
        _export_course, _export_curriculum, _export_structure = _core._validate_export_paper_structure(payload, questions_data)
        if target == 'sheet':
            tex_content = _core.build_answer_sheet_latex(title, subtitle, questions_data)
        else:
            tex_content = _core.build_latex_document(title, subtitle, paper_type, questions_data, include_answers=include_answers, show_secret=show_secret, show_notice=show_notice, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        preflight, image_paths = _core.preflight_paper_export(questions_data, {'answer_sheet' if target == 'sheet' else 'paper': tex_content}, target='pdf', uploads_dir=_core.UPLOAD_DIR, upload_url_prefix=_core.UPLOAD_DIR_REL)
        pdf_bytes, log_or_err = _core.compile_tex_to_pdf(tex_content, image_paths)
        if pdf_bytes:
            filename = f"sheet_{_core.datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf" if target == 'sheet' else f"paper_{_core.datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            return _core.Response(content=pdf_bytes, media_type='application/pdf', headers={'X-Export-Preflight-ID': preflight['id'], 'Content-Disposition': f'inline; filename="{filename}"'})
        else:
            diagnostic = _core.explain_latex_compile_error(log_or_err, tex_content)
            diagnostic['document'] = '答题卡' if target == 'sheet' else '参考答案与解析' if include_answers else '试卷正文'
            return _core.JSONResponse(content={'status': 'error', 'message': diagnostic.get('summary', 'PDF 编译失败'), 'diagnostic': diagnostic, 'preflight': preflight}, status_code=400)
    except _core.HTTPException:
        raise
    except _core.ExportPreflightError as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e), 'preflight': e.report}, status_code=400)
    except (_core.PaperExportValidationError, _core.PaperStructureError) as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e)}, status_code=400)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'编译 PDF 异常: {str(e)}'}, status_code=500)

@router.get('/api/runtime/pandoc/status')
def get_pandoc_runtime_status():
    """Report whether Word-native formula conversion is currently available."""
    install_state = _core.PANDOC_INSTALL_MANAGER.snapshot()
    if install_state.get('status') in {'queued', 'downloading', 'verifying'}:
        return {'status': 'success', 'pandoc': install_state}
    return {'status': 'success', 'pandoc': _core.pandoc_status()}

@router.post('/api/runtime/pandoc/install')
def install_pandoc_runtime():
    """Start or join the single verified app-local Pandoc installation task."""
    state = _core.PANDOC_INSTALL_MANAGER.ensure()
    status_code = 200 if state.get('status') == 'ready' else 202
    return _core.JSONResponse(status_code=status_code, content={'status': 'success', 'pandoc': state})

@router.get('/api/runtime/pandoc/install/{task_id}')
def get_pandoc_install_status(task_id: str):
    state = _core.PANDOC_INSTALL_MANAGER.snapshot()
    if not state.get('task_id') or state.get('task_id') != task_id:
        return _core.JSONResponse(status_code=404, content={'status': 'error', 'message': 'Pandoc 安装任务不存在或已过期。'})
    return {'status': 'success', 'pandoc': state}

@router.post('/api/paper/export/word')
def export_paper_word(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """导出包含试卷正文与含答案解析两个 Word 文件的 ZIP 压缩包。"""
    try:
        title = payload.get('title', '2026年高中数学模拟考试试卷')
        subtitle = payload.get('subtitle', '')
        paper_type = payload.get('paper_type', 'exam')
        show_secret = payload.get('show_secret', True)
        show_notice = payload.get('show_notice', True)
        questions_input = payload.get('questions', [])
        as_single_docx = bool(payload.get('as_single_docx', False))
        include_answers = bool(payload.get('include_answers', False))
        questions_data = _core._prepare_paper_export_questions(questions_input, db)
        _export_course, _export_curriculum, _export_structure = _core._validate_export_paper_structure(payload, questions_data)
        from urllib.parse import quote
        safe_title = _core.re.sub('[/\\\\?%*:|"<>]', '_', title.strip()) or '试卷'
        if as_single_docx:
            docx_bytes, diagnostics = _core.build_word_document(title, subtitle, paper_type, questions_data, include_answers=include_answers, show_secret=show_secret, show_notice=show_notice, uploads_dir=_core.UPLOAD_DIR, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
            suffix = '_含答案与解析' if include_answers else ''
            filename = f'{safe_title}{suffix}.docx'
            encoded_filename = quote(filename)
            return _core.Response(content=docx_bytes, media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', headers={'Content-Disposition': f"""attachment; filename="paper.docx"; filename*=utf-8''{encoded_filename}""", 'X-Word-Native-Formulas': str(diagnostics.get('native_formulas', 0)), 'X-Word-Fallback-Formulas': str(diagnostics.get('fallback_formulas', 0)), 'X-Word-Failed-Formulas': str(diagnostics.get('failed_formulas', 0)), 'X-Word-Missing-Images': str(diagnostics.get('missing_images', 0)), 'X-Word-Answer-Card-Omitted': '1' if diagnostics.get('answer_card_omitted') else '0'})
        main_docx, main_diag = _core.build_word_document(title, subtitle, paper_type, questions_data, include_answers=False, show_secret=show_secret, show_notice=show_notice, uploads_dir=_core.UPLOAD_DIR, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        ans_docx, ans_diag = _core.build_word_document(title, subtitle, paper_type, questions_data, include_answers=True, show_secret=show_secret, show_notice=show_notice, uploads_dir=_core.UPLOAD_DIR, question_types=_core.METADATA_CACHE.get('question_types', []), custom_sections=((payload.get('metadata') or {}).get('custom_sections') if isinstance(payload.get('metadata'), dict) else []), section_order=payload.get('section_order'), subject=_paper_subject(payload, _export_course))
        zip_bytes = _core.create_word_bundle_zip(title, main_docx, ans_docx)
        filename = f'{safe_title}_Word打包.zip'
        encoded_filename = quote(filename)
        return _core.Response(content=zip_bytes, media_type='application/zip', headers={'Content-Disposition': f"""attachment; filename="paper_word_bundle.zip"; filename*=utf-8''{encoded_filename}""", 'X-Word-Native-Formulas': str(main_diag.get('native_formulas', 0) + ans_diag.get('native_formulas', 0)), 'X-Word-Fallback-Formulas': str(main_diag.get('fallback_formulas', 0) + ans_diag.get('fallback_formulas', 0)), 'X-Word-Failed-Formulas': str(main_diag.get('failed_formulas', 0) + ans_diag.get('failed_formulas', 0)), 'X-Word-Missing-Images': str(main_diag.get('missing_images', 0) + ans_diag.get('missing_images', 0)), 'X-Word-Answer-Card-Omitted': '1' if main_diag.get('answer_card_omitted') else '0'})
    except _core.HTTPException:
        raise
    except (_core.PaperExportValidationError, _core.PaperStructureError) as e:
        return _core.JSONResponse(content={'status': 'error', 'message': str(e)}, status_code=400)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'生成 Word 试卷包失败: {str(e)}'}, status_code=500)
