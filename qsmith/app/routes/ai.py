"""HTTP routes: ai.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['ai_solve', 'draw_tikz_workbench_endpoint', 'draw_tikz_from_image_endpoint', 'ai_classify']

@router.post('/api/ai/solve')
def ai_solve(content: str=_core.Form(...), question_type: str=_core.Form('detailed_answer'), ocr_result: str=_core.Form(''), custom_prompt: str=_core.Form(''), thinking: str=_core.Form('enabled'), model: str=_core.Form(''), stream: str=_core.Form('false'), course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None)):
    provider = _core.resolve_text_provider(model or _core.os.getenv('PREFER_SOLVE_MODEL') or 'deepseek-v4-pro')
    api_key = provider.api_key
    api_base = provider.api_base
    model_name = provider.model_name
    provider_name = provider.credential_label
    if not api_key and getattr(provider, 'requires_api_key', True):
        return _core.JSONResponse(content={'status': 'error', 'message': f'未配置对应的 API Key ({provider_name})，无法智能解答！请在工作台右上角设置面板进行配置。'}, status_code=400)
    try:
        course = _core.require_question_course(course_id)
        if course['subject'] == 'physics':
            _core.resolve_course_curriculum(course, curriculum_id)
        system_instructions, user_prompt = _core.build_ai_solve_prompts(question_type=question_type, content=content, ocr_result=ocr_result, custom_prompt=custom_prompt, subject=course['subject'], course_name=course['name'])
        max_output_tokens = 8192 if provider.provider_code == 'bailian' else 16384
        data = {'model': model_name, 'messages': [{'role': 'system', 'content': system_instructions}, {'role': 'user', 'content': user_prompt}], 'max_tokens': max_output_tokens}
        data['temperature'] = 0.2
        data = _core.apply_model_thinking_policy(data, provider=provider, task='solve', thinking_enabled=thinking == 'enabled')
        if stream == 'true':

            def event_generator():
                data['stream'] = True
                try:
                    response = _core.post_chat_completion(provider, data, timeout=_core.AI_REQUEST_TIMEOUT_SECONDS, stream=True, check_status=False)
                    if response.status_code != 200:
                        error_msg = f'{provider_name} 接口错误: HTTP {response.status_code}'
                        yield f"data: {_core.json.dumps({'status': 'error', 'message': error_msg}, ensure_ascii=False)}\n\n"
                        return
                    reasoning_count = 0
                    content_count = 0
                    for line in response.iter_lines():
                        if not line:
                            continue
                        line_str = line.decode('utf-8').strip()
                        if line_str.startswith('data:'):
                            data_content = line_str[5:].strip()
                            if data_content == '[DONE]':
                                break
                            try:
                                chunk_json = _core.json.loads(data_content)
                                usage = chunk_json.get('usage')
                                if usage and isinstance(usage, dict):
                                    c_tok = usage.get('completion_tokens')
                                    r_tok = usage.get('completion_tokens_details', {}).get('reasoning_tokens') if isinstance(usage.get('completion_tokens_details'), dict) else None
                                    if c_tok is not None:
                                        content_count = max(content_count, c_tok)
                                    if r_tok is not None:
                                        reasoning_count = max(reasoning_count, r_tok)
                                delta = chunk_json.get('choices', [{}])[0].get('delta', {})
                                reasoning = delta.get('reasoning_content') or delta.get('reasoning') or ''
                                content_piece = delta.get('content') or ''
                                if reasoning:
                                    cjk_c = sum((1 for c in reasoning if '一' <= c <= '鿿' or '\u3000' <= c <= '〿' or '\uff00' <= c <= '\uffef'))
                                    oth_c = len(reasoning) - cjk_c
                                    reasoning_count += max(1, int(cjk_c * 1.2 + oth_c / 4.0 + 0.99))
                                if content_piece:
                                    cjk_c = sum((1 for c in content_piece if '一' <= c <= '鿿' or '\u3000' <= c <= '〿' or '\uff00' <= c <= '\uffef'))
                                    oth_c = len(content_piece) - cjk_c
                                    content_count += max(1, int(cjk_c * 1.2 + oth_c / 4.0 + 0.99))
                                if reasoning or content_piece:
                                    yield f"data: {_core.json.dumps({'status': 'processing', 'reasoning': reasoning, 'content': content_piece, 'reasoning_count': reasoning_count, 'content_count': content_count}, ensure_ascii=False)}\n\n"
                            except Exception:
                                continue
                    yield f"data: {_core.json.dumps({'status': 'done'}, ensure_ascii=False)}\n\n"
                except _core.requests.exceptions.Timeout:
                    friendly_msg = f'AI 解析生成超时（限制为 {_core.AI_REQUEST_TIMEOUT_SECONDS} 秒）。这通常是因为 {provider_name} 服务端当前排队拥堵或推理速度过慢。建议您稍后再试，或在设置中切换为「DeepSeek 官方」或「阿里百炼」等更稳定的接口平台。'
                    yield f"data: {_core.json.dumps({'status': 'error', 'message': friendly_msg}, ensure_ascii=False)}\n\n"
                except Exception as e:
                    yield f"data: {_core.json.dumps({'status': 'error', 'message': f'AI 解析生成出错: {str(e)}'}, ensure_ascii=False)}\n\n"
            return _core.StreamingResponse(event_generator(), media_type='text/event-stream')
        response = _core.post_chat_completion(provider, data, timeout=_core.AI_REQUEST_TIMEOUT_SECONDS, provider_name=provider_name)
        res_json = response.json()
        msg_obj = res_json.get('choices', [{}])[0].get('message', {})
        ai_message = msg_obj.get('content') or ''
        reasoning_content = msg_obj.get('reasoning_content') or ''
        if not ai_message and reasoning_content:
            ai_message = f'【深度思考推理过程】\n{reasoning_content}\n\n【参考解析】已成功生成推理步骤。如果需要标准的三板块排版，请尝试在控制面板中关闭「AI 深度思考推理」再次生成。'
        if not ai_message:
            print(f'[Solve API] Provider returned an empty message (provider={provider.provider_code}, status={response.status_code}).')
            raise Exception(f'{provider_name} 返回了空消息，请检查 API 或账户余额。')
        return {'status': 'success', 'solution': ai_message}
    except _core.HTTPException:
        raise
    except _core.requests.exceptions.Timeout:
        friendly_msg = f'AI 解析生成超时（限制为 {_core.AI_REQUEST_TIMEOUT_SECONDS} 秒）。这通常是因为 {provider_name} 服务端当前排队拥堵或推理速度过慢。建议您稍后再试，或在设置中切换为「DeepSeek 官方」或「阿里百炼」等更稳定的接口平台。'
        return _core.JSONResponse(content={'status': 'error', 'message': friendly_msg}, status_code=500)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'AI 解析生成出错: {str(e)}'}, status_code=500)

@router.post('/api/ai/draw_tikz')
def draw_tikz_workbench_endpoint(instruction: str=_core.Form(''), context: str=_core.Form(''), existing_tikz: str=_core.Form(''), reference_image_path: str=_core.Form(''), reference_image: _core.Optional[_core.UploadFile]=_core.File(None)):
    """从文字、参考图或已有源码生成/修改 TikZ，供手动录题工作台使用。"""
    instruction = (instruction or '').strip()
    context = (context or '').strip()
    existing_tikz = (existing_tikz or '').strip()
    reference_image_path = (reference_image_path or '').strip()
    has_uploaded_reference = bool(reference_image and reference_image.filename)
    has_reference = has_uploaded_reference or bool(reference_image_path)
    if not instruction and (not existing_tikz) and (not has_reference):
        raise _core.HTTPException(status_code=400, detail='请输入绘图要求、上传参考图或提供已有 TikZ 源码。')
    if len(instruction) > 4000:
        raise _core.HTTPException(status_code=400, detail='绘图要求不能超过 4000 个字符。')
    if len(context) > 30000:
        raise _core.HTTPException(status_code=400, detail='绘图上下文不能超过 30000 个字符。')
    if len(existing_tikz) > 200000:
        raise _core.HTTPException(status_code=400, detail='TikZ 源码不能超过 200000 个字符。')
    reference_path: _core.Optional[_core.Path] = None
    temporary_reference_path: _core.Optional[_core.Path] = None
    persisted_reference_url = ''
    try:
        if has_uploaded_reference:
            raw = _core.read_stream_limited(reference_image.file, _core.MAX_SINGLE_IMAGE_BYTES)
            normalized = _core.normalize_raster_image(raw)
            temporary_reference_path = _core.Path(_core.TMP_UPLOAD_DIR) / f'tikz_reference_{_core.uuid.uuid4().hex}{normalized.extension}'
            temporary_reference_path.write_bytes(normalized.data)
            reference_path = temporary_reference_path
        elif reference_image_path:
            normalized_reference = _core.normalize_upload_asset_reference(reference_image_path, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
            reference_path = _core.resolve_upload_asset(normalized_reference, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
            persisted_reference_url = normalized_reference
        prefer_draw = _core.os.getenv('PREFER_DRAW_MODEL') or _core.os.getenv('PREFER_PARSE_MODEL') or 'Qwen/Qwen3-VL-32B-Instruct'
        tikz_code = _core.draw_tikz_via_high_model(str(reference_path) if reference_path else None, prefer_draw, latex_content=context, instruction=instruction, existing_tikz=existing_tikz, require_image_support=has_reference)
        if not tikz_code:
            raise RuntimeError('TikZ 绘图模型未返回可用源码，请检查绘图模型与 API 密钥设置。')
        if temporary_reference_path is not None:
            persisted_name = f'tikz_reference_{_core.uuid.uuid4().hex}{temporary_reference_path.suffix.lower()}'
            persisted_path = _core.Path(_core.UPLOAD_DIR) / persisted_name
            temporary_reference_path.replace(persisted_path)
            temporary_reference_path = None
            persisted_reference_url = f'/{_core.UPLOAD_DIR_REL}/{persisted_name}'
        return {'status': 'success', 'tikz_code': tikz_code, 'used_reference_image': has_reference, 'reference_image_path': persisted_reference_url}
    except _core.UploadTooLargeError as exc:
        raise _core.HTTPException(status_code=413, detail=f'参考图不能超过 {_core.MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB。') from exc
    except _core.InvalidImageError as exc:
        raise _core.HTTPException(status_code=400, detail=f'参考图无效: {str(exc)}') from exc
    except _core.HTTPException:
        raise
    except Exception as exc:
        raise _core.HTTPException(status_code=400, detail=f'AI TikZ 绘图失败: {str(exc)}') from exc
    finally:
        if temporary_reference_path is not None:
            try:
                temporary_reference_path.unlink(missing_ok=True)
            except OSError:
                pass

@router.post('/api/ai/draw_tikz_from_image')
def draw_tikz_from_image_endpoint(image_path: str=_core.Form(...), latex_content: str=_core.Form(None), x_local_token: str=_core.Header(None, alias='X-Local-Token')):
    """根据指定的题目图片，调用高级多模态模型生成对应的 LaTeX TikZ 代码"""
    if not x_local_token or not _core.secrets.compare_digest(x_local_token, _core.LOCAL_TOKEN):
        raise _core.HTTPException(status_code=401, detail='Unauthorized')
    try:
        physical_path = _core.resolve_upload_asset(image_path, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
    except _core.AssetSecurityError as exc:
        raise _core.HTTPException(status_code=404, detail=str(exc)) from exc
    prefer_draw = _core.os.getenv('PREFER_DRAW_MODEL') or _core.os.getenv('PREFER_PARSE_MODEL') or 'Qwen/Qwen3-VL-32B-Instruct'
    try:
        print(f'[API Draw TikZ] 正在调用高级模型 {prefer_draw} 对插图 {image_path} 进行多模态 TikZ 绘图分析...')
        tikz_code = _core.draw_tikz_via_high_model(physical_path, prefer_draw, latex_content=latex_content)
        if not tikz_code:
            raise RuntimeError(f'多模态高级模型 {prefer_draw} 未能生成有效的 TikZ 代码')
        return {'status': 'success', 'tikz_code': tikz_code}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise _core.HTTPException(status_code=400, detail=f'AI 识图绘图失败: {str(e)}')

@router.post('/api/ai/classify')
def ai_classify(content: str=_core.Form(...), answer_markdown: str=_core.Form(''), review_markdown: str=_core.Form(''), db: _core.Session=_core.Depends(_core.get_db), expected_version_code: _core.Optional[str]=_core.Form(None), quality: _core.Optional[str]=_core.Form(None), course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None)):
    if not isinstance(course_id, str):
        course_id = 'cn_hs_math'
    if not isinstance(curriculum_id, str):
        curriculum_id = None
    if not isinstance(expected_version_code, str):
        expected_version_code = None
    try:
        classify_policy = _core.resolve_classification_policy(mode=quality if isinstance(quality, str) else None)
    except ValueError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    classify_model = _core.os.getenv('PREFER_CLASSIFY_MODEL') or _core.os.getenv('DEEPSEEK_CLASSIFY_MODEL') or _core.os.getenv('PREFER_PARSE_MODEL') or 'deepseek-flash'
    provider = _core.resolve_text_provider(classify_model)
    api_key = provider.api_key
    api_base = provider.api_base
    model_name = provider.model_name
    provider_name = provider.credential_label
    if not api_key and getattr(provider, 'requires_api_key', True):
        return _core.JSONResponse(content={'status': 'error', 'message': f'未配置对应的 API Key ({provider_name})，无法自动智能分类！请在工作台右上角设置面板进行配置。'}, status_code=400)
    try:
        course = _core.require_question_course(course_id)
        version_code = _core.require_course_curriculum_version(expected_version_code, course, curriculum_id)
        _, curriculum = _core.course_curriculum_tree(course, version_code)
        physics_annotation = False
        catalog_semantics = {}
        if course['subject'] == 'math':
            knowledge_catalog = _core.copy.deepcopy(_core.load_ai_knowledge_catalog(db))
            system_instructions = _core.build_classification_system_prompt(curriculum, knowledge_catalog)
        else:
            catalog = _core.course_curriculum_catalog(course, version_code)
            system_instructions = _core.build_physics_classification_system_prompt(
                curriculum, course_name=course['name'], exam=catalog['exam'],
                annotation_enabled=_core.is_physics_annotation_course(course['id']),
            )
            knowledge_catalog = []
            if _core.is_physics_annotation_course(course['id']):
                physics_annotation = True
                knowledge_catalog = _core.copy.deepcopy(_core.load_ai_knowledge_catalog(db, course_id=course['id']))
                catalog_semantics = _core.get_catalog_semantics(course_id=course['id'])
        question_input = {'content': content, 'answer_markdown': answer_markdown if isinstance(answer_markdown, str) else '', 'review_markdown': review_markdown if isinstance(review_markdown, str) else ''}
        user_message, input_context, input_warnings = _core.build_classification_user_message(question_input, provider, uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL)
        image_evidence_status = _core.classification_image_evidence_status(input_context) if physics_annotation else None
        if physics_annotation:
            system_instructions += _core.build_physics_annotation_prompt(
                course_id=course['id'],
                catalog_semantics=catalog_semantics,
                image_evidence_status=image_evidence_status,
            )
        else:
            if course['subject'] == 'math':
                from qsmith.ai.math_annotation import build_math_annotation_prompt
                image_evidence_status = _core.classification_image_evidence_status(input_context)
                system_instructions += build_math_annotation_prompt(image_evidence_status=image_evidence_status)
            if input_context.get('image_manifest'):
                from qsmith.ai.prompts_business import build_classification_image_evidence_rule
                system_instructions += build_classification_image_evidence_rule()
        from qsmith.ai.teaching_metadata import TEACHING_RULE, teaching_suggestions
        system_instructions += TEACHING_RULE + (
            "在原 JSON 顶层追加 teaching 对象，内部只输出 training_goals、solution_style、tags、complexity_rubric_json。"
            "其余字段遵循原顶层协议。"
        )
        started = _core.time.monotonic()
        data = {'model': model_name, 'messages': [{'role': 'system', 'content': system_instructions}, user_message], 'response_format': {'type': 'json_object'}, 'temperature': 0.2, 'max_tokens': classify_policy.output_tokens}
        data = _core.apply_model_thinking_policy(data, provider=provider, task='classify', thinking_enabled=classify_policy.thinking_enabled)
        response = _core.post_chat_completion(provider, data, timeout=_core.CLASSIFICATION_TIMEOUT_SECONDS, provider_name=provider_name)
        result, usage = _core.parse_classification_response(response.json())
        if physics_annotation:
            question_input['knowledge_points'] = result.get('knowledge_points', [])
            question_input['facets'] = result.get('facets', [])
            question_input['diagnostics'] = result.get('diagnostics', [])
            _core.normalize_physics_question_annotation(
                question_input,
                course_id=course['id'],
                catalog_semantics=catalog_semantics,
                image_evidence_status=image_evidence_status,
            )
        else:
            if 'knowledge_points' in result:
                question_input['knowledge_points'] = result['knowledge_points']
            _core.annotate_ai_knowledge_points(question_input, knowledge_catalog, image_sources=input_context.get('image_manifest'))
        placement = {'category_compulsory': result.get('compulsory', ''), 'category_chapter': result.get('chapter', ''), 'category_knowledge': result.get('knowledge', '')}
        _core.normalize_import_classifications([placement], curriculum)
        compulsory = placement['category_compulsory']
        chapter = placement['category_chapter']
        knowledge = placement['category_knowledge']
        from qsmith.ingestion.import_classification import normalize_additional_paths
        additional_paths = normalize_additional_paths(
            result.get('additional_paths', []),
            curriculum,
            {
                'category_compulsory': compulsory,
                'category_chapter': chapter,
                'category_knowledge': knowledge,
            },
        )
        structured_question_form = _core.detect_structured_question_form(content)
        question_form = structured_question_form or _core.normalize_ai_question_form(result.get('question_form'))
        question_form_source = 'structure' if structured_question_form else 'ai'
        if course['subject'] == 'math':
            current_version = _core.get_active_version_code()
        else:
            current_version = _core.resolve_course_curriculum(course, version_code)
        if current_version != version_code:
            return _core.JSONResponse(content={'status': 'error', 'message': '分类期间教材版本已变化，请保留当前编辑并重新分类。'}, status_code=409)
        curr = curriculum
        placement_valid = compulsory in curr and chapter in curr[compulsory] and isinstance(knowledge, str) and (not knowledge or knowledge in curr[compulsory][chapter])
        if physics_annotation:
            warnings = input_warnings + [item['message'] for item in question_input['annotation_diagnostics']]
            knowledge_point_diagnostics = {
                'outcome': question_input['annotation_state'],
                'accepted': len(question_input['knowledge_points']),
                'facets': len(question_input['facets']),
                'image_evidence_status': image_evidence_status,
                'annotation_diagnostics': question_input['annotation_diagnostics'],
            }
        else:
            warnings = question_input['knowledge_point_warnings'] + input_warnings
            knowledge_point_diagnostics = question_input['knowledge_point_diagnostics']
        response_payload = {'status': 'success', 'compulsory': compulsory, 'chapter': chapter, 'knowledge': knowledge, 'additional_paths': additional_paths, 'question_form': question_form, 'question_form_source': question_form_source, 'knowledge_points': question_input['knowledge_points'], 'knowledge_point_warnings': warnings, 'knowledge_point_diagnostics': knowledge_point_diagnostics, 'placement_valid': placement_valid, 'classification_diagnostics': {'elapsed_ms': round((_core.time.monotonic() - started) * 1000), 'usage': usage, 'input_context': input_context, 'policy': _core.public_classification_policy(classify_policy), 'effective_output_tokens': data.get('max_completion_tokens', data.get('max_tokens')), 'effective_enable_thinking': data.get('enable_thinking'), 'effective_reasoning_effort': data.get('reasoning_effort')}, 'version_code': version_code, 'course_id': course['id'], 'curriculum_id': version_code, **({'classification_review': placement['classification_review']} if 'classification_review' in placement else {})}
        if physics_annotation:
            response_payload['facets'] = question_input['facets']
            response_payload['annotation_diagnostics'] = question_input['annotation_diagnostics']
            response_payload['annotation_state'] = question_input['annotation_state']
        elif course['subject'] == 'math':
            from qsmith.ai.math_annotation import normalize_math_annotation
            annotation = normalize_math_annotation(
                result, content=content,
                answer_markdown=question_input['answer_markdown'],
                review_markdown=question_input['review_markdown'],
                image_evidence_status=image_evidence_status,
            )
            response_payload.update(annotation)
            response_payload['knowledge_point_warnings'] = warnings + [
                item['message'] for item in annotation['annotation_diagnostics']
            ]
        extra = teaching_suggestions(result.get('teaching'), question_input, image_status=image_evidence_status)
        for field in ('training_goals', 'solution_style', 'pedagogical_roles', 'tags'):
            if field in extra:
                response_payload[field] = extra[field]
        if physics_annotation and extra.get('complexity_tier'):
            for field in ('complexity_tier', 'complexity_source', 'complexity_rubric_json'):
                response_payload[field] = extra[field]
        return response_payload
    except _core.HTTPException as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc.detail)}, status_code=exc.status_code)
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'AI 智能分类失败: {str(e)}'}, status_code=500)
