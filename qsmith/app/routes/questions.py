"""HTTP routes: questions.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['list_questions', 'questions_inventory', 'check_question_duplicates', 'batch_delete_questions', 'list_association_candidates', 'get_question', 'create_question', 'update_question', 'update_question_figure_align', 'update_question_figure_layout', 'update_question_image_layouts', 'get_associated_questions', 'associate_questions_endpoint', 'remove_association', 'delete_question', 'get_db_stats', 'list_categories', 'list_question_topics']

@router.get('/api/questions')
def list_questions(course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, q: str=None, search: str=None, search_rule: _core.Optional[_core.List[str]]=_core.Query(None), compulsory: str=None, category_compulsory: str=None, chapter: str=None, category_chapter: str=None, knowledge: str=None, category_knowledge: str=None, include_sub_knowledge: bool=False, sub_knowledge: _core.Optional[_core.List[str]]=_core.Query(None), sub_knowledge_mode: str='any', knowledge_point_codes: _core.Optional[_core.List[str]]=_core.Query(None), knowledge_point_mode: str='any', knowledge_point_role: str='main', knowledge_point_status: str='all', knowledge_point_unlabeled: bool=False, qtype: str=None, question_type: str=None, difficulty: str=None, complexity_tiers: _core.Optional[_core.List[str]]=_core.Query(None), roles: _core.Optional[_core.List[str]]=_core.Query(None), roles_mode: str='any', training_goals: _core.Optional[_core.List[str]]=_core.Query(None), training_goals_mode: str='any', solution_style: str=None, source_tiers: _core.Optional[_core.List[str]]=_core.Query(None), source_exam_kinds: _core.Optional[_core.List[str]]=_core.Query(None), source_slot_band: str=None, exclude_adapted: bool=False, topic_ids: _core.Optional[_core.List[str]]=_core.Query(None), exam_type: str=None, source: str=None, topic: str=None, workflow: str=None, page: _core.Optional[int]=None, page_size: int=20, sort: str='desc', db: _core.Session=_core.Depends(_core.get_db)):
    search_q = q or search
    comp_val = compulsory or category_compulsory
    chap_val = chapter or category_chapter
    know_val = knowledge or category_knowledge
    type_val = qtype or question_type
    course = _core.require_question_course(course_id)
    curriculum_id = _core.resolve_course_curriculum(course, curriculum_id)
    if course['subject'] == 'physics':
        _, course_tree = _core.course_curriculum_tree(course, curriculum_id)
        try:
            _core.validate_question_location(course_tree, comp_val, chap_val, know_val, field_prefix='筛选分类')
        except _core.CourseCurriculumError as exc:
            raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
    with _core._METADATA_SAVE_LOCK:
        read_snapshot = _core.QuestionReadSnapshot(db)
        active_version = curriculum_id
    try:
        query = db.query(_core.Question).filter(_core.Question.course_id == course['id'])
        if page is not None:
            query = query.options(*_core.question_summary_load_options())
        else:
            query = query.options(_core.selectinload(_core.Question.curriculum_mappings).selectinload(_core.QuestionCurriculum.sub_knowledge_rows), _core.selectinload(_core.Question.knowledge_points))
        from qsmith.questions.question_ordering import library_list_order
        from qsmith.questions.question_search import apply_question_search, apply_question_search_rules, decode_question_search_rule, MAX_SEARCH_RULES
        from qsmith.questions.question_topics import apply_question_topic_filter, resolve_topic_query
        query = apply_question_search(query, search_q, order_plan=read_snapshot.order_plan)
        try:
            if search_rule and len(search_rule) > MAX_SEARCH_RULES:
                raise ValueError(f'最多可添加 {MAX_SEARCH_RULES} 条关键词条件')
            query = apply_question_search_rules(query, [decode_question_search_rule(rule) for rule in search_rule or []])
            paths = [_core.json.loads(path) for path in sub_knowledge or []]
            query = _core.apply_curriculum_filters(query, comp_val, chap_val, know_val, sub_knowledge=paths, sub_knowledge_mode=sub_knowledge_mode, version_code=curriculum_id)
            query = _core.apply_knowledge_point_filters(query, knowledge_point_codes or [], match_mode=knowledge_point_mode, role_scope=knowledge_point_role, status_scope=knowledge_point_status, unlabeled=knowledge_point_unlabeled)
            topic_plan = resolve_topic_query(topic, course['id']) if topic else None
            query = apply_question_topic_filter(
                query, topic, course_id=course['id'], plan=topic_plan,
            )
        except (ValueError, TypeError) as exc:
            raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
        if type_val:
            query = query.filter(_core.Question.question_type == type_val)
        if difficulty:
            query = query.filter(_core.Question.difficulty == difficulty)
        if exam_type:
            raw_exam_type = str(exam_type or '').strip().lower()
            if raw_exam_type not in _core.EXAM_TYPES:
                raise _core.HTTPException(status_code=400, detail='真题标签必须是 real_exam、practice 或 unknown')
            query = query.filter(_core.Question.exam_type == raw_exam_type)
        if source:
            query = query.filter(_core.Question.source.like(f'%{source}%'))
        def _split_multi(vals):
            out = []
            for raw in vals or []:
                for token in str(raw).split(','):
                    token = token.strip()
                    if token and token not in out:
                        out.append(token)
            return out
        if training_goals or solution_style:
            from qsmith.questions.question_queries import training_conditions
            try:
                query = query.filter(*training_conditions(
                    _split_multi(training_goals), training_goals_mode, solution_style,
                ))
            except ValueError as exc:
                raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
        has_derived_filters = any((complexity_tiers, roles, source_tiers, source_exam_kinds, source_slot_band, exclude_adapted, topic_ids))
        if has_derived_filters:
            from sqlalchemy import exists, or_, and_
            from qsmith.storage.database import QuestionDerivedProfile, QuestionDerivedTopic
            from qsmith.questions.question_queries import teaching_conditions
            from qsmith.questions.source_profile import SOURCE_EXAM_KINDS, SOURCE_SLOT_BANDS, SOURCE_TIERS
            prof_conds = [QuestionDerivedProfile.question_id == _core.Question.id]
            try:
                prof_conds.extend(teaching_conditions(_split_multi(complexity_tiers), _split_multi(roles), roles_mode))
            except ValueError as exc:
                raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
            st_tokens = _split_multi(source_tiers)
            if st_tokens:
                if any(tok not in SOURCE_TIERS for tok in st_tokens):
                    raise _core.HTTPException(status_code=400, detail='来源层级筛选值无效')
                prof_conds.append(QuestionDerivedProfile.source_tier.in_(st_tokens))
            sek_tokens = _split_multi(source_exam_kinds)
            if sek_tokens:
                if any(tok not in SOURCE_EXAM_KINDS for tok in sek_tokens):
                    raise _core.HTTPException(status_code=400, detail='考试类型筛选值无效')
                prof_conds.append(QuestionDerivedProfile.source_exam_kind.in_(sek_tokens))
            if source_slot_band:
                band = str(source_slot_band).strip()
                if band not in SOURCE_SLOT_BANDS:
                    raise _core.HTTPException(status_code=400, detail='原卷题位筛选值无效')
                prof_conds.append(QuestionDerivedProfile.source_slot_band == band)
            if exclude_adapted:
                prof_conds.append(QuestionDerivedProfile.source_adapted.is_(False))
            if len(prof_conds) > 1:
                query = query.filter(exists().where(and_(*prof_conds)))
            tid_tokens = _split_multi(topic_ids)
            if tid_tokens:
                query = query.filter(exists().where(and_(
                    QuestionDerivedTopic.question_id == _core.Question.id,
                    QuestionDerivedTopic.course_id == course['id'],
                    QuestionDerivedTopic.topic_id.in_(tid_tokens),
                )))
        if workflow:
            workflow_key = str(workflow).strip().lower()
            if workflow_key == 'missing-answer':
                query = query.filter(
                    _core.Question.answer_markdown.is_(None)
                    | (_core.Question.answer_markdown == '')
                )
            elif workflow_key == 'uncategorized':
                query = query.filter(
                    (_core.Question.category_compulsory.is_(None))
                    | (_core.Question.category_compulsory == '')
                    | (_core.Question.category_chapter.is_(None))
                    | (_core.Question.category_chapter == '')
                )
            elif workflow_key == 'easy-error':
                from qsmith.questions.complexity import ROLE_BITS
                from qsmith.storage.database import QuestionDerivedProfile
                query = query.filter(_core.Question.id.in_(db.query(QuestionDerivedProfile.question_id).filter(
                    QuestionDerivedProfile.effective_roles_mask.op('&')(ROLE_BITS['pitfall']) != 0
                )))
            else:
                raise _core.HTTPException(status_code=400, detail='工作台筛选条件无效')
        descending = str(sort).lower() != 'asc'
        if page is not None:
            result = _core.page_questions(query, read_snapshot, page=page, page_size=page_size, descending=descending, single_scan=bool(search_rule or str(search_q or '').strip()))
            questions = result.items
        else:
            questions = query.order_by(*library_list_order(db, descending=descending, order_plan=read_snapshot.order_plan)).all()
        refs_by_id = _core.reference_payloads(db, questions, read_snapshot=read_snapshot)
        seq_map = read_snapshot.sequences([item.id for item in questions])
        from qsmith.questions.question_topics import topic_matches_for_questions
        topic_matches = topic_matches_for_questions(
            db, course['id'], [item.id for item in questions],
        )
        from qsmith.questions.quality import summarize_question_quality
        from qsmith.questions.complexity import mask_to_roles
        from qsmith.storage.database import QuestionDerivedProfile
        qids = [item.id for item in questions]
        derived_by_id = {}
        if qids:
            for row in db.query(QuestionDerivedProfile).filter(QuestionDerivedProfile.question_id.in_(qids)).all():
                derived_by_id[row.question_id] = row
        def _derived_summary(item):
            row = derived_by_id.get(item.id)
            if row is None:
                return {}
            return {
                'effective_complexity': {
                    'tier': row.effective_tier,
                    'source': row.effective_tier_source,
                    'calc_load': row.calc_load,
                    'synthesis_span': row.synthesis_span,
                },
                'effective_roles': mask_to_roles(row.effective_roles_mask),
                'source_profile': {
                    'source_year': row.source_year,
                    'source_exam_kind': row.source_exam_kind,
                    'source_tier': row.source_tier,
                    'source_item_no': row.source_item_no,
                    'source_slot_band': row.source_slot_band,
                    'source_adapted': bool(row.source_adapted),
                },
            }
        items = [{
            **item.to_summary_dict(active_version, compact_knowledge_points=page is not None),
            'quality': summarize_question_quality(item),
            'question_references': refs_by_id.get(item.id, []),
            'seq_num': seq_map.get(item.id),
            'version_code': active_version,
            'active_version_code': active_version,
            'topic_matches': topic_matches.get(item.id, []),
            **_derived_summary(item),
        } for item in questions]
        if page is None:
            return items
        return {'items': items, 'total': result.total, 'page': result.page, 'page_size': result.page_size, 'total_pages': result.total_pages}
    finally:
        read_snapshot.close()

@router.post('/api/questions/check-duplicates')
def check_question_duplicates(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """Check only when a teacher initiates a save/import; never during parsing."""
    if not isinstance(payload, dict):
        raise _core.HTTPException(status_code=400, detail='查重请求格式无效')
    items = payload.get('items')
    if not isinstance(items, list) or not items:
        raise _core.HTTPException(status_code=400, detail='items 必须是非空题目数组')
    if len(items) > 500:
        raise _core.HTTPException(status_code=400, detail='单次最多查重 500 道题')
    max_candidates = max(1, min(int(payload.get('max_candidates') or 5), 10))
    course = _core.require_question_course(payload.get('course_id') or 'cn_hs_math')
    if payload.get('curriculum_id') not in (None, ''):
        _core.resolve_course_curriculum(course, payload.get('curriculum_id'))
    try:
        prepared = []
        total_content_size = 0
        for index, raw_item in enumerate(items):
            if not isinstance(raw_item, dict):
                raise ValueError(f'第 {index + 1} 道题格式无效')
            item_course = raw_item.get('course_id')
            if item_course not in (None, '') and item_course != course['id']:
                raise ValueError('一次查重不能混合不同课程的题目')
            duplicate_input = _core._duplicate_input_from_payload(raw_item)
            total_content_size += len(duplicate_input.content) + len(duplicate_input.answer_markdown)
            if total_content_size > 5000000:
                raise ValueError('本次查重内容总量过大')
            exclude_id = raw_item.get('exclude_id')
            if exclude_id not in (None, ''):
                exclude_id = int(exclude_id)
                if exclude_id <= 0:
                    raise ValueError('exclude_id 必须是正整数')
            else:
                exclude_id = None
            client_key = str(raw_item.get('client_key') or index)
            if len(client_key) > 128:
                raise ValueError('client_key 过长')
            prepared.append({'client_key': client_key, 'exclude_id': exclude_id, 'input': duplicate_input, 'fingerprint': _core.build_question_fingerprint(duplicate_input)})
    except (TypeError, ValueError) as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        fingerprints = [item['fingerprint'] for item in prepared]
        batch_matches, batch_diagnostics = _core.batch_local_matches(fingerprints)
        candidate_cache = {}
        raw_results = []
        all_candidate_ids = set()
        truncated_recall_band_count = 0
        for index, item in enumerate(prepared):
            recall_diagnostics = {}
            candidates = _core.find_indexed_candidates(db, item['fingerprint'], uploads_dir=_core.UPLOAD_DIR, url_prefix=_core.UPLOAD_DIR_REL, exclude_id=item['exclude_id'], course_id=course['id'], limit=max_candidates, fingerprint_cache=candidate_cache, diagnostics=recall_diagnostics)
            truncated_recall_band_count += int(recall_diagnostics.get('truncated_band_count') or 0)
            all_candidate_ids.update((candidate.question.id for candidate in candidates))
            raw_results.append((index, item, candidates))
        seq_map = _core.get_seq_mapping(db, all_candidate_ids)
        rank = {'exact': 3, 'probable': 2, 'possible_variant': 1, 'none': 0}
        response_items = []
        for index, item, candidates in raw_results:
            candidate_payloads = []
            levels = []
            needs_visual_review = False
            for candidate in candidates:
                comparison = candidate.comparison.to_dict()
                levels.append(comparison['level'])
                needs_visual_review = needs_visual_review or comparison['needs_visual_review']
                question = candidate.question
                content_preview = str(question.content or '')[:500]
                candidate_images = _core._prompt_visible_image_paths(question)
                candidate_payloads.append({'id': question.id, 'seq_num': seq_map.get(question.id), 'content': content_preview, 'content_truncated': len(str(question.content or '')) > 500, 'source': question.source or '', 'question_type': question.question_type or '', 'has_answer': bool((question.answer_markdown or '').strip()), 'image_paths': candidate_images[:4], 'image_count': len(candidate_images), 'snapshot_hash': candidate.fingerprint.content_revision_hash, **comparison})
            local_payloads = []
            for local_match in batch_matches.get(index, []):
                other_index = int(local_match['other_index'])
                local_payload = {**local_match, 'other_client_key': prepared[other_index]['client_key']}
                local_payloads.append(local_payload)
                levels.append(str(local_match['level']))
                needs_visual_review = needs_visual_review or bool(local_match.get('needs_visual_review'))
            level = max(levels, key=lambda value: rank.get(value, 0)) if levels else 'none'
            response_items.append({'client_key': item['client_key'], 'snapshot_hash': item['fingerprint'].content_revision_hash, 'level': level, 'candidates': candidate_payloads, 'batch_matches': local_payloads, 'needs_visual_review': needs_visual_review})
        status = _core.duplicate_index_status(db)
        if truncated_recall_band_count:
            status = {**status, 'ready': False, 'warning': '近似候选分桶过宽，已为保持速度停止扩展；本次结果可能不完整。'}
        if not batch_diagnostics.get('index_complete', True):
            status = {**status, 'ready': False, 'warning': '批内近似候选过多，结果可能不完整'}
        return {'status': 'success', 'index': status, 'batch_diagnostics': batch_diagnostics, 'items': response_items}
    except Exception as exc:
        db.rollback()
        print(f'[Duplicate Check] Failed (type={type(exc).__name__}); saving remains available.')
        raise _core.HTTPException(status_code=503, detail='查重暂不可用，可选择继续保存') from exc


def _commit_question_deletions(db: _core.Session, questions) -> list[str]:
    from sqlalchemy import func
    from qsmith.storage.database import QuestionSourceLabel

    question_ids = [question.id for question in questions]
    affected_reference_labels = {
        (row.book_key, row.label_key)
        for row in db.query(QuestionSourceLabel).filter(QuestionSourceLabel.question_id.in_(question_ids))
    }
    affected_paper_ids = [
        paper_id for paper_id, in db.query(_core.PaperQuestion.paper_id)
        .filter(_core.PaperQuestion.question_id.in_(question_ids))
        .distinct()
        .all()
    ]
    if affected_paper_ids:
        remaining_scores = dict(
            db.query(
                _core.PaperQuestion.paper_id,
                func.coalesce(func.sum(_core.PaperQuestion.score), 0),
            )
            .filter(
                _core.PaperQuestion.paper_id.in_(affected_paper_ids),
                ~_core.PaperQuestion.question_id.in_(question_ids),
            )
            .group_by(_core.PaperQuestion.paper_id)
            .all()
        )
        for paper in db.query(_core.Paper).filter(_core.Paper.id.in_(affected_paper_ids)):
            paper.total_score = int(remaining_scores.get(paper.id, 0))

    image_paths = [
        path
        for question in questions
        for path in list(question.image_paths or [])
    ]
    for question in questions:
        db.delete(question)
    db.flush()
    from qsmith.questions.derived_profile import delete_question_derived_profiles
    delete_question_derived_profiles(db, question_ids)
    _core.refresh_reference_targets_for_labels(db, affected_reference_labels)
    db.commit()
    return image_paths


@router.post('/api/questions/batch-delete')
@_core.serialize_asset_lifecycle
def batch_delete_questions(payload: dict, background_tasks: _core.BackgroundTasks, db: _core.Session=_core.Depends(_core.get_db)):
    if not isinstance(payload, dict):
        raise _core.HTTPException(status_code=400, detail='批量删除请求格式无效')
    raw_ids = payload.get('ids')
    if not isinstance(raw_ids, list) or not raw_ids:
        raise _core.HTTPException(status_code=400, detail='ids 必须是非空题目 ID 数组')
    if len(raw_ids) > 500:
        raise _core.HTTPException(status_code=400, detail='单次最多删除 500 道题')

    question_ids = []
    seen_ids = set()
    for raw_id in raw_ids:
        if isinstance(raw_id, bool):
            raise _core.HTTPException(status_code=400, detail='题目 ID 格式无效')
        try:
            question_id = int(raw_id)
        except (TypeError, ValueError):
            raise _core.HTTPException(status_code=400, detail='题目 ID 格式无效')
        if question_id <= 0:
            raise _core.HTTPException(status_code=400, detail='题目 ID 必须为正整数')
        if question_id not in seen_ids:
            seen_ids.add(question_id)
            question_ids.append(question_id)

    course = _core.require_question_course(payload.get('course_id') or 'cn_hs_math')
    questions = (
        db.query(_core.Question)
        .filter(
            _core.Question.id.in_(question_ids),
            _core.Question.course_id == course['id'],
        )
        .all()
    )
    found_ids = {question.id for question in questions}
    missing_ids = [question_id for question_id in question_ids if question_id not in found_ids]
    if missing_ids:
        raise _core.HTTPException(
            status_code=404,
            detail=f'部分题目不存在或不属于当前课程：{", ".join(map(str, missing_ids[:20]))}',
        )

    try:
        image_paths_to_check = _commit_question_deletions(db, questions)
    except Exception as exc:
        db.rollback()
        raise _core.HTTPException(status_code=400, detail=f'批量删除题目失败: {str(exc)}')
    try:
        _core.delete_unreferenced_question_assets(db, image_paths_to_check)
    except Exception as cleanup_exc:
        print(f'[Storage Cleanup] Post-commit batch delete cleanup failed (type={type(cleanup_exc).__name__}); it will be retried by the startup orphan cleanup.')
    _core.schedule_database_export(background_tasks, operation='batch_delete_questions')
    return {
        'status': 'success',
        'message': f'已删除 {len(question_ids)} 道题目',
        'deleted_count': len(question_ids),
        'deleted_ids': question_ids,
    }


@router.get('/api/questions/association-candidates')
def list_association_candidates(q: str='', page: int=_core.Query(1, ge=1), page_size: int=_core.Query(20, ge=1), exclude_id: _core.Optional[int]=_core.Query(None, ge=1), seq_num: _core.Optional[int]=_core.Query(None, ge=1), question_id: _core.Optional[int]=_core.Query(None, ge=1), course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    _core.resolve_course_curriculum(course, curriculum_id)
    result = _core.find_association_candidates(db, q=q, page=page, page_size=page_size, exclude_id=exclude_id, seq_num=seq_num, question_id=question_id, course_id=course['id'])
    sequences = _core.get_seq_mapping(db, [item['id'] for item in result['items']])
    for item in result['items']:
        item['seq_num'] = sequences.get(item['id'])
    return result

@router.get('/api/questions/inventory')
def questions_inventory(
    course_id: str='cn_hs_math',
    curriculum_id: _core.Optional[str]=None,
    compulsory: str='',
    chapter: str='',
    knowledge: str='',
    qtype: str='',
    question_type: str='',
    difficulty: str='',
    exam_type: str='',
    complexity_tiers: _core.Optional[_core.List[str]]=_core.Query(None),
    roles: _core.Optional[_core.List[str]]=_core.Query(None),
    roles_mode: str='any',
    training_goals: _core.Optional[_core.List[str]]=_core.Query(None),
    training_goals_mode: str='any',
    solution_style: str='',
    source_tiers: _core.Optional[_core.List[str]]=_core.Query(None),
    source_exam_kinds: _core.Optional[_core.List[str]]=_core.Query(None),
    source_slot_band: str='',
    exclude_adapted: bool=False,
    topic_ids: _core.Optional[_core.List[str]]=_core.Query(None),
    db: _core.Session=_core.Depends(_core.get_db),
):
    """Shared read-only inventory facet counts across chapters, topics, tiers, and roles."""
    from qsmith.questions.inventory import build_inventory
    course = _core.require_question_course(course_id)
    resolved = _core.resolve_course_curriculum(course, curriculum_id)
    raw_conn = db.connection().connection.dbapi_connection
    try:
        return build_inventory(
            raw_conn,
            course_id=course['id'],
            filters={
                'compulsory': compulsory,
                'chapter': chapter,
                'knowledge': knowledge,
                'qtype': qtype or question_type,
                'difficulty': difficulty,
                'exam_type': exam_type,
                'complexity_tiers': complexity_tiers,
                'roles': roles,
                'roles_mode': roles_mode,
                'training_goals': training_goals,
                'training_goals_mode': training_goals_mode,
                'solution_style': solution_style,
                'source_tiers': source_tiers,
                'source_exam_kinds': source_exam_kinds,
                'source_slot_band': source_slot_band,
                'exclude_adapted': exclude_adapted,
                'topic_ids': topic_ids,
            },
            active_version_code=resolved,
            version_code=resolved,
        )
    except (ValueError, TypeError) as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc

@router.get('/api/questions/{question_id}')
def get_question(question_id: int, course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    q = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not q:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    requested_course = _core.require_question_course(course_id)
    curriculum_id = _core.resolve_course_curriculum(requested_course, curriculum_id)
    if (q.course_id or 'cn_hs_math') != requested_course['id']:
        raise _core.HTTPException(status_code=404, detail='题目不属于指定课程')
    seq_map = _core.get_seq_mapping(db, [q.id])
    q_dict = q.to_dict(curriculum_id)
    from qsmith.questions.quality import summarize_question_quality
    q_dict["quality"] = summarize_question_quality(q)
    q_dict['question_references'] = _core.reference_payloads(db, [q]).get(q.id, [])
    q_dict['version_code'] = curriculum_id
    q_dict['active_version_code'] = curriculum_id
    q_dict['curriculum_id'] = curriculum_id
    q_dict['curriculum_mappings'] = [mapping.to_dict() for mapping in q.curriculum_mappings]
    q_dict['seq_num'] = seq_map.get(q.id)
    return q_dict

@router.post('/api/questions')
@_core.serialize_asset_lifecycle
@_core.serialize_curriculum_write
@_core.project_import_guard(lambda: _core.DOCUMENT_PROJECTS)
def create_question(background_tasks: _core.BackgroundTasks, course_id: str=_core.Form('cn_hs_math'), curriculum_id: _core.Optional[str]=_core.Form(None), content: str=_core.Form(...), question_type: str=_core.Form(...), category_compulsory: str=_core.Form(''), category_chapter: str=_core.Form(''), category_knowledge: str=_core.Form(''), sub_knowledge: str=_core.Form('[]'), knowledge_points: _core.Optional[str]=_core.Form(None), facets: _core.Optional[str]=_core.Form(None), expected_version_code: _core.Optional[str]=_core.Form(None), difficulty: str=_core.Form(''), complexity_tier: _core.Optional[str]=_core.Form(None), complexity_source: _core.Optional[str]=_core.Form(None), complexity_rubric_json: _core.Optional[str]=_core.Form(None), pedagogical_roles: _core.Optional[str]=_core.Form(None), training_goals: _core.Optional[str]=_core.Form(None), solution_style: _core.Optional[str]=_core.Form(None), exam_type: str=_core.Form('unknown'), source: str=_core.Form(''), answer_markdown: str=_core.Form(''), review: str=_core.Form(''), tikz_code: str=_core.Form(''), content_tikz_assets: _core.Optional[str]=_core.Form(None), tikz_reference_image_path: str=_core.Form(''), answer_tikz_assets: str=_core.Form('[]'), figure_align: str=_core.Form('right'), figure_align_custom: bool=_core.Form(False), figure_size: str=_core.Form('auto'), image_layouts: str=_core.Form('{}'), tags: str=_core.Form(''), related_question_id: str=_core.Form(''), image_paths: str=_core.Form('[]'), duplicate_snapshot_hash: str=_core.Form(''), duplicate_override: str=_core.Form(''), import_project_id: str=_core.Form(''), import_card_id: str=_core.Form(''), import_draft_revision: _core.Optional[int]=_core.Form(None), db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    curriculum_id = _core.require_course_curriculum_version(expected_version_code, course, curriculum_id)
    _, course_tree = _core.course_curriculum_tree(course, curriculum_id)
    try:
        category_compulsory, category_chapter, category_knowledge = _core.validate_question_location(course_tree, category_compulsory, category_chapter, category_knowledge, strict=course['subject'] == 'physics')
    except _core.CourseCurriculumError as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
    asset_promotions: list[tuple[_core.Path, _core.Path]] = []
    asset_path_map: dict[str, str] = {}
    duplicate_warning = ''
    project_digest = None
    try:
        from qsmith.questions.question_search import normalize_question_topics
        tags = normalize_question_topics(tags)
        project_digest, existing_question_id = _core.prepare_project_import(db, _core.DOCUMENT_PROJECTS, import_project_id, import_card_id, import_draft_revision, {'content': content, 'answer_markdown': answer_markdown, 'question_type': question_type, 'difficulty': difficulty, 'complexity_tier': complexity_tier, 'complexity_source': complexity_source, 'complexity_rubric_json': complexity_rubric_json, 'pedagogical_roles': pedagogical_roles, 'training_goals': training_goals, 'solution_style': solution_style, 'facets': facets, 'source': source, 'review': review, 'image_paths': image_paths, 'category_compulsory': category_compulsory, 'category_chapter': category_chapter, 'category_knowledge': category_knowledge, 'tikz_code': tikz_code, 'tikz_reference_image_path': tikz_reference_image_path, 'content_tikz_assets': content_tikz_assets, 'answer_tikz_assets': answer_tikz_assets, 'figure_align': figure_align, 'figure_size': figure_size, 'figure_align_custom': figure_align_custom, 'image_layouts': image_layouts, 'tags': tags, 'related_question_id': related_question_id, 'sub_knowledge': sub_knowledge, 'knowledge_points': knowledge_points, 'course_id': course['id'], 'curriculum_id': curriculum_id})
        if existing_question_id is not None:
            return _core.committed_question_response(db, db.get(_core.Question, existing_question_id), existing_question_id, operation='project_import_replay')
        parsed_sub_knowledge = _core.normalize_course_sub_knowledge(
            course_tree, sub_knowledge, strict=course['subject'] == 'physics',
        )
        primary_path = {
            'compulsory': category_compulsory,
            'chapter': category_chapter,
            'knowledge': category_knowledge,
        }
        if primary_path['compulsory'] and primary_path['chapter']:
            parsed_sub_knowledge = [
                path for path in parsed_sub_knowledge if path != primary_path
            ]
        parsed_knowledge_points = _core.normalize_question_points(
            _core.json.loads(knowledge_points) if knowledge_points is not None else [],
            db, course_id=course['id'],
        )
        duplicate_snapshot_hash = str(duplicate_snapshot_hash or '').strip()
        duplicate_override = str(duplicate_override or '').strip()
        if duplicate_override not in {'', 'independent'}:
            raise ValueError('无效的查重处理方式')
        if duplicate_override and (not duplicate_snapshot_hash):
            raise ValueError('独立保存确认缺少题目快照')
        if duplicate_snapshot_hash and (not _core.re.fullmatch('[0-9a-f]{64}', duplicate_snapshot_hash)):
            raise ValueError('查重题目快照格式无效')
        figure_size = str(figure_size or '').strip()
        if figure_size not in _core.FIGURE_SIZE_VALUES:
            raise ValueError('无效的插图尺寸')
        content = _core.normalize_fillin_macro(content)
        exam_type = _core.normalize_exam_type(exam_type)
        if exam_type == _core.UNKNOWN_EXAM_TYPE:
            exam_type = _core.classify_exam_type(source, content)
        content, answer_markdown, parsed_img_paths, parsed_tikz_code, parsed_tikz_reference_image_path, parsed_content_tikz_assets, parsed_answer_tikz_assets = _core.prepare_question_assets(content, answer_markdown, image_paths, content_tikz_assets, tikz_reference_image_path, answer_tikz_assets, tikz_code, review=review, promotion_log=asset_promotions, path_map=asset_path_map)
        review = _core.rewrite_question_asset_paths(review, asset_path_map)
        db_question = _core.Question(subject=course['subject'], course_id=course['id'], content=content, question_type=question_type, category_compulsory=category_compulsory, category_chapter=category_chapter, category_knowledge=category_knowledge, difficulty=difficulty, source=source, exam_type=exam_type, answer_markdown=answer_markdown, review=review, tikz_code=parsed_tikz_code, tikz_reference_image_path=parsed_tikz_reference_image_path, figure_align=figure_align if figure_align in _core.FIGURE_ALIGN_VALUES else 'right', figure_align_custom=bool(figure_align_custom), figure_size=figure_size, tags=tags)
        from qsmith.questions.complexity import compute_complexity_tier, normalize_complexity_source, normalize_complexity_tier, normalize_pedagogical_roles, normalize_rubric, normalize_solution_style, normalize_training_goals
        parsed_facets = _core.json.loads(facets) if facets else []
        if not isinstance(parsed_facets, list):
            raise ValueError('教学标注必须是数组')
        normalized_source = normalize_complexity_source(complexity_source) if complexity_source is not None else None
        if normalized_source == 'rubric_ai':
            if complexity_rubric_json is None:
                raise ValueError('AI 复杂度来源必须提供完整 rubric')
            rubric = normalize_rubric(complexity_rubric_json)
            computed_tier = compute_complexity_tier(rubric)
            if computed_tier is None or (complexity_tier is not None and normalize_complexity_tier(complexity_tier) != computed_tier):
                raise ValueError('AI 复杂度 rubric 不完整或档位不一致')
            db_question.complexity_tier = computed_tier
            db_question.complexity_source = 'rubric_ai'
            db_question.complexity_rubric = rubric
        else:
            if complexity_tier is not None:
                db_question.complexity_tier = normalize_complexity_tier(complexity_tier)
            if normalized_source is not None:
                db_question.complexity_source = normalized_source
            elif db_question.complexity_tier is not None:
                db_question.complexity_source = 'manual'
            if complexity_rubric_json is not None:
                db_question.complexity_rubric = normalize_rubric(complexity_rubric_json)
        if pedagogical_roles is not None:
            db_question.pedagogical_roles = normalize_pedagogical_roles(pedagogical_roles, course_id=course['id'])
        if training_goals is not None:
            db_question.training_goals = normalize_training_goals(training_goals)
        if solution_style is not None:
            db_question.solution_style = normalize_solution_style(solution_style)
        db_question.image_layouts = _core.rewrite_image_layout_paths(image_layouts, asset_path_map)
        db_question.image_paths = parsed_img_paths
        db_question.content_tikz_assets = parsed_content_tikz_assets
        db_question.answer_tikz_assets = parsed_answer_tikz_assets
        related_id_int = int(related_question_id) if related_question_id and related_question_id.strip() else None
        if related_id_int:
            q_related = db.query(_core.Question).filter(_core.Question.id == related_id_int).first()
            if q_related:
                g2 = q_related.association_group_id
                if not g2:
                    new_grp = str(_core.uuid.uuid4())
                    q_related.association_group_id = new_grp
                    db_question.association_group_id = new_grp
                else:
                    db_question.association_group_id = g2
        db.add(db_question)
        db.flush()
        try:
            question_fingerprint = _core.build_prepared_question_fingerprint(content=content, answer_markdown=answer_markdown, question_type=question_type, image_paths=parsed_img_paths, content_tikz_assets=parsed_content_tikz_assets, answer_tikz_assets=parsed_answer_tikz_assets, tikz_code=parsed_tikz_code, tikz_reference_image_path=parsed_tikz_reference_image_path, review=review)
        except Exception as fingerprint_exc:
            question_fingerprint = None
            duplicate_warning = '题目已保存，但本次查重指纹未生成；后台将尝试补建，失败时下次启动继续。'
            print(f'[Duplicate Index] Create fingerprint failed open (type={type(fingerprint_exc).__name__}); background backfill will retry.')
        if duplicate_snapshot_hash and question_fingerprint is not None:
            if duplicate_snapshot_hash != question_fingerprint.content_revision_hash:
                response = _core.duplicate_review_required_response(db, fingerprint=question_fingerprint, question_ids=[], message='题目在查重后已发生变化，请重新查重后保存。', code='duplicate_snapshot_stale')
                db.rollback()
                _core.rollback_question_asset_promotions(asset_promotions)
                return response
            exact_ids = _core.exact_duplicate_ids(db, question_fingerprint, exclude_id=db_question.id)
            if exact_ids and duplicate_override != 'independent':
                response = _core.duplicate_review_required_response(db, fingerprint=question_fingerprint, question_ids=exact_ids, message='入库前发现新的疑似已收录题，请核对后再决定。')
                db.rollback()
                _core.rollback_question_asset_promotions(asset_promotions)
                return response
        if question_fingerprint is not None:
            _core.upsert_question_fingerprint(db, db_question, question_fingerprint)
        curriculum_map = _core.QuestionCurriculum(question_id=db_question.id, course_id=course['id'], version_code=curriculum_id, compulsory=category_compulsory, chapter=category_chapter, knowledge=category_knowledge)
        curriculum_map.sub_knowledge = parsed_sub_knowledge
        db.add(curriculum_map)
        _core.replace_question_points(db_question, parsed_knowledge_points, db)
        if parsed_facets:
            from qsmith.questions.question_annotation_service import save_suggested_facets
            save_suggested_facets(db, db_question, parsed_facets)
        _core.sync_question_source_labels(db, db_question)
        _core.sync_question_references(db, db_question)
        from qsmith.questions.derived_profile import sync_question_derived_profile
        sync_question_derived_profile(db, db_question)
        committed_question_id = db_question.id
        _core.record_project_import(db, project_id=import_project_id, card_id=import_card_id, revision=import_draft_revision, digest=project_digest, question_id=committed_question_id)
        db.commit()
    except _core.HTTPException:
        db.rollback()
        _core.rollback_question_asset_promotions(asset_promotions)
        raise
    except Exception as e:
        db.rollback()
        _core.rollback_question_asset_promotions(asset_promotions)
        raise _core.HTTPException(status_code=400, detail=f'保存题目失败: {str(e)}')
    _core.schedule_database_export(background_tasks, operation='create_question')
    if duplicate_warning:
        _core.schedule_question_fingerprint_retry(background_tasks, question_id=committed_question_id, operation='create_question')
    response = _core.committed_question_response(db, db_question, committed_question_id, operation='create_question')
    if duplicate_warning:
        response['warning'] = duplicate_warning
    if asset_path_map:
        response['asset_path_map'] = asset_path_map
    return response

@router.put('/api/questions/{question_id}')
@_core.serialize_asset_lifecycle
@_core.serialize_curriculum_write
def update_question(question_id: int, background_tasks: _core.BackgroundTasks, course_id: _core.Optional[str]=_core.Form(None), curriculum_id: _core.Optional[str]=_core.Form(None), content: str=_core.Form(...), question_type: str=_core.Form(...), category_compulsory: str=_core.Form(''), category_chapter: str=_core.Form(''), category_knowledge: str=_core.Form(''), sub_knowledge: _core.Optional[str]=_core.Form(None), knowledge_points: _core.Optional[str]=_core.Form(None), facets: _core.Optional[str]=_core.Form(None), expected_version_code: _core.Optional[str]=_core.Form(None), difficulty: _core.Optional[str]=_core.Form(None), complexity_tier: _core.Optional[str]=_core.Form(None), complexity_source: _core.Optional[str]=_core.Form(None), complexity_rubric_json: _core.Optional[str]=_core.Form(None), pedagogical_roles: _core.Optional[str]=_core.Form(None), training_goals: _core.Optional[str]=_core.Form(None), solution_style: _core.Optional[str]=_core.Form(None), exam_type: _core.Optional[str]=_core.Form(None), source: str=_core.Form(''), answer_markdown: str=_core.Form(''), review: str=_core.Form(''), tikz_code: str=_core.Form(''), content_tikz_assets: _core.Optional[str]=_core.Form(None), tikz_reference_image_path: str=_core.Form(''), answer_tikz_assets: str=_core.Form('[]'), figure_align: str=_core.Form('right'), figure_align_custom: _core.Optional[bool]=_core.Form(None), figure_size: _core.Optional[str]=_core.Form(None), image_layouts: _core.Optional[str]=_core.Form(None), tags: str=_core.Form(''), related_question_id: str=_core.Form(''), image_paths: str=_core.Form('[]'), duplicate_snapshot_hash: str=_core.Form(''), duplicate_override: str=_core.Form(''), db: _core.Session=_core.Depends(_core.get_db)):
    db_question = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not db_question:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    if course_id is not None:
        requested_course = _core.require_question_course(course_id)
        if requested_course['id'] != (db_question.course_id or 'cn_hs_math'):
            raise _core.HTTPException(status_code=409, detail='题目不能跨课程移动')
    else:
        requested_course = _core.require_question_course(db_question.course_id or 'cn_hs_math')
    curriculum_id = _core.require_course_curriculum_version(expected_version_code, requested_course, curriculum_id)
    _, course_tree = _core.course_curriculum_tree(requested_course, curriculum_id)
    try:
        category_compulsory, category_chapter, category_knowledge = _core.validate_question_location(course_tree, category_compulsory, category_chapter, category_knowledge, strict=requested_course['subject'] == 'physics')
    except _core.CourseCurriculumError as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
    asset_promotions: list[tuple[_core.Path, _core.Path]] = []
    asset_path_map: dict[str, str] = {}
    duplicate_warning = ''
    old_images = list(db_question.image_paths)
    try:
        from qsmith.questions.question_search import normalize_question_topics
        tags = normalize_question_topics(tags)
        parsed_sub_knowledge = (
            _core.normalize_course_sub_knowledge(
                course_tree, sub_knowledge, strict=requested_course['subject'] == 'physics',
            )
            if sub_knowledge is not None else None
        )
        if parsed_sub_knowledge is not None:
            primary_path = {
                'compulsory': category_compulsory,
                'chapter': category_chapter,
                'knowledge': category_knowledge,
            }
            if primary_path['compulsory'] and primary_path['chapter']:
                parsed_sub_knowledge = [
                    path for path in parsed_sub_knowledge if path != primary_path
                ]
        parsed_facets = _core.json.loads(facets) if facets else []
        if not isinstance(parsed_facets, list):
            raise ValueError('教学标注必须是数组')
        parsed_knowledge_points = _core.normalize_question_points(
            _core.json.loads(knowledge_points), db, course_id=requested_course['id'],
        ) if knowledge_points is not None else None
        duplicate_snapshot_hash = str(duplicate_snapshot_hash or '').strip()
        duplicate_override = str(duplicate_override or '').strip()
        if duplicate_override not in {'', 'independent'}:
            raise ValueError('无效的查重处理方式')
        if duplicate_override and (not duplicate_snapshot_hash):
            raise ValueError('独立保存确认缺少题目快照')
        if duplicate_snapshot_hash and (not _core.re.fullmatch('[0-9a-f]{64}', duplicate_snapshot_hash)):
            raise ValueError('查重题目快照格式无效')
        if figure_size is not None:
            figure_size = str(figure_size).strip()
            if figure_size not in _core.FIGURE_SIZE_VALUES:
                raise ValueError('无效的插图尺寸')
        content = _core.normalize_fillin_macro(content)
        content, answer_markdown, parsed_img_paths, parsed_tikz_code, parsed_tikz_reference_image_path, parsed_content_tikz_assets, parsed_answer_tikz_assets = _core.prepare_question_assets(content, answer_markdown, image_paths, content_tikz_assets, tikz_reference_image_path, answer_tikz_assets, tikz_code, review=review, promotion_log=asset_promotions, path_map=asset_path_map)
        review = _core.rewrite_question_asset_paths(review, asset_path_map)
        db_question.content = content
        db_question.question_type = question_type
        db_question.category_compulsory = category_compulsory
        db_question.category_chapter = category_chapter
        db_question.category_knowledge = category_knowledge
        if difficulty is not None:
            db_question.difficulty = difficulty
        from qsmith.questions.complexity import compute_complexity_tier, normalize_complexity_source, normalize_complexity_tier, normalize_pedagogical_roles, normalize_rubric, normalize_solution_style, normalize_training_goals
        incoming_source = normalize_complexity_source(complexity_source) if complexity_source is not None else None
        preserve_manual = db_question.complexity_source == 'manual' and incoming_source == 'rubric_ai'
        if not preserve_manual:
            if incoming_source == 'rubric_ai' and complexity_rubric_json is None:
                raise ValueError('AI 复杂度来源必须提供完整 rubric')
            if complexity_tier is not None:
                db_question.complexity_tier = normalize_complexity_tier(complexity_tier)
            if complexity_source is not None:
                db_question.complexity_source = incoming_source
            elif complexity_tier is not None and db_question.complexity_tier is not None:
                db_question.complexity_source = 'manual'
            if complexity_rubric_json is not None:
                rubric = normalize_rubric(complexity_rubric_json)
                if incoming_source == 'rubric_ai':
                    computed_tier = compute_complexity_tier(rubric)
                    if computed_tier is None or (complexity_tier is not None and normalize_complexity_tier(complexity_tier) != computed_tier):
                        raise ValueError('AI 复杂度 rubric 不完整或档位不一致')
                    db_question.complexity_tier = computed_tier
                db_question.complexity_rubric = rubric
        if pedagogical_roles is not None:
            db_question.pedagogical_roles = normalize_pedagogical_roles(pedagogical_roles, course_id=requested_course['id'])
        if training_goals is not None:
            db_question.training_goals = normalize_training_goals(training_goals)
        if solution_style is not None:
            db_question.solution_style = normalize_solution_style(solution_style)
        db_question.source = source
        if exam_type is not None:
            normalized_exam_type = _core.normalize_exam_type(exam_type)
            if normalized_exam_type == _core.UNKNOWN_EXAM_TYPE:
                normalized_exam_type = _core.classify_exam_type(source, content)
            db_question.exam_type = normalized_exam_type
        db_question.answer_markdown = answer_markdown
        db_question.review = review
        db_question.tikz_code = parsed_tikz_code
        db_question.tikz_reference_image_path = parsed_tikz_reference_image_path
        if figure_align in _core.FIGURE_ALIGN_VALUES:
            db_question.figure_align = figure_align
        if figure_align_custom is not None:
            db_question.figure_align_custom = bool(figure_align_custom)
        if figure_size is not None:
            db_question.figure_size = figure_size
        db_question.tags = tags
        removed_images = set(old_images) - set(parsed_img_paths)
        db_question.image_layouts = _core.rewrite_image_layout_paths(image_layouts if image_layouts is not None else db_question.image_layouts, asset_path_map)
        db_question.image_paths = parsed_img_paths
        db_question.content_tikz_assets = parsed_content_tikz_assets
        db_question.answer_tikz_assets = parsed_answer_tikz_assets
        related_id_int = int(related_question_id) if related_question_id and related_question_id.strip() else None
        if related_id_int:
            q_related = db.query(_core.Question).filter(_core.Question.id == related_id_int).first()
            if q_related and q_related.id != db_question.id:
                g1 = db_question.association_group_id
                g2 = q_related.association_group_id
                if not g1 and (not g2):
                    new_grp = str(_core.uuid.uuid4())
                    db_question.association_group_id = new_grp
                    q_related.association_group_id = new_grp
                elif g1 and (not g2):
                    q_related.association_group_id = g1
                elif not g1 and g2:
                    db_question.association_group_id = g2
                elif g1 != g2:
                    db.query(_core.Question).filter(_core.Question.association_group_id == g1).update({_core.Question.association_group_id: g2}, synchronize_session=False)
                    db_question.association_group_id = g2
        active_version = curriculum_id
        curriculum_map = db.query(_core.QuestionCurriculum).filter(_core.QuestionCurriculum.question_id == db_question.id, _core.QuestionCurriculum.course_id == (db_question.course_id or 'cn_hs_math'), _core.QuestionCurriculum.version_code == active_version).first()
        if not curriculum_map:
            curriculum_map = _core.QuestionCurriculum(question_id=db_question.id, course_id=db_question.course_id or 'cn_hs_math', version_code=active_version)
            db.add(curriculum_map)
        curriculum_map.compulsory = category_compulsory
        curriculum_map.chapter = category_chapter
        curriculum_map.knowledge = category_knowledge
        if parsed_sub_knowledge is not None:
            curriculum_map.sub_knowledge = parsed_sub_knowledge
        if parsed_knowledge_points is not None:
            _core.replace_question_points(db_question, parsed_knowledge_points, db)
        if parsed_facets:
            from qsmith.questions.question_annotation_service import save_suggested_facets
            save_suggested_facets(db, db_question, parsed_facets)
        db.flush()
        try:
            question_fingerprint = _core.build_prepared_question_fingerprint(content=content, answer_markdown=answer_markdown, question_type=question_type, image_paths=parsed_img_paths, content_tikz_assets=parsed_content_tikz_assets, answer_tikz_assets=parsed_answer_tikz_assets, tikz_code=parsed_tikz_code, tikz_reference_image_path=parsed_tikz_reference_image_path, review=review)
        except Exception as fingerprint_exc:
            question_fingerprint = None
            duplicate_warning = '题目已更新，但本次查重指纹未生成；后台将尝试补建，失败时下次启动继续。'
            db.query(_core.StoredQuestionFingerprint).filter(_core.StoredQuestionFingerprint.question_id == db_question.id).delete(synchronize_session=False)
            print(f'[Duplicate Index] Update fingerprint failed open (type={type(fingerprint_exc).__name__}); background backfill will retry.')
        if duplicate_snapshot_hash and question_fingerprint is not None:
            if duplicate_snapshot_hash != question_fingerprint.content_revision_hash:
                response = _core.duplicate_review_required_response(db, fingerprint=question_fingerprint, question_ids=[], message='题目在查重后已发生变化，请重新查重后保存。', code='duplicate_snapshot_stale')
                db.rollback()
                _core.rollback_question_asset_promotions(asset_promotions)
                return response
            exact_ids = _core.exact_duplicate_ids(db, question_fingerprint, exclude_id=db_question.id)
            if exact_ids and duplicate_override != 'independent':
                response = _core.duplicate_review_required_response(db, fingerprint=question_fingerprint, question_ids=exact_ids, message='更新后的题目与题库已有题相同，请核对后再决定。')
                db.rollback()
                _core.rollback_question_asset_promotions(asset_promotions)
                return response
        if question_fingerprint is not None:
            _core.upsert_question_fingerprint(db, db_question, question_fingerprint)
        _core.sync_question_source_labels(db, db_question)
        _core.sync_question_references(db, db_question)
        from qsmith.questions.derived_profile import sync_question_derived_profile
        sync_question_derived_profile(db, db_question)
        db.commit()
    except Exception as e:
        db.rollback()
        _core.rollback_question_asset_promotions(asset_promotions)
        raise _core.HTTPException(status_code=400, detail=f'更新题目失败: {str(e)}')
    try:
        _core.delete_unreferenced_question_assets(db, removed_images)
    except Exception as cleanup_exc:
        print(f'[Storage Cleanup] Post-commit update cleanup failed (type={type(cleanup_exc).__name__}); it will be retried by the startup orphan cleanup.')
    _core.schedule_database_export(background_tasks, operation='update_question')
    if duplicate_warning:
        _core.schedule_question_fingerprint_retry(background_tasks, question_id=question_id, operation='update_question')
    response = _core.committed_question_response(db, db_question, question_id, operation='update_question')
    if duplicate_warning:
        response['warning'] = duplicate_warning
    if asset_path_map:
        response['asset_path_map'] = asset_path_map
    return response

@router.post('/api/questions/{question_id}/figure_align')
def update_question_figure_align(question_id: int, background_tasks: _core.BackgroundTasks, figure_align: str=_core.Form('right'), course_id: _core.Optional[str]=_core.Form(None), db: _core.Session=_core.Depends(_core.get_db)):
    db_question = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not db_question:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (db_question.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=409, detail='题目不属于指定课程')
    if figure_align not in _core.FIGURE_ALIGN_VALUES:
        figure_align = 'right'
    db_question.figure_align = figure_align
    db_question.figure_align_custom = True
    db.commit()
    db.refresh(db_question)
    _core.schedule_database_export(background_tasks, operation='update_figure_align')
    return {'status': 'success', 'question_id': question_id, 'figure_align': figure_align, 'figure_align_custom': True}

@router.post('/api/questions/{question_id}/figure_layout')
def update_question_figure_layout(question_id: int, background_tasks: _core.BackgroundTasks, figure_align: str=_core.Form(...), figure_size: str=_core.Form(...), image_layouts: _core.Optional[str]=_core.Form(None), course_id: _core.Optional[str]=_core.Form(None), db: _core.Session=_core.Depends(_core.get_db)):
    db_question = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not db_question:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (db_question.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=409, detail='题目不属于指定课程')
    if figure_align not in _core.FIGURE_ALIGN_VALUES:
        raise _core.HTTPException(status_code=400, detail='无效的插图排版位置')
    figure_size = str(figure_size or '').strip()
    if figure_size not in _core.FIGURE_SIZE_VALUES:
        raise _core.HTTPException(status_code=400, detail='无效的插图尺寸')
    db_question.figure_align = figure_align
    db_question.figure_align_custom = True
    db_question.figure_size = figure_size
    if image_layouts is not None:
        try:
            db_question.image_layouts = _core.json.loads(image_layouts) if isinstance(image_layouts, str) else image_layouts
        except (_core.json.JSONDecodeError, ValueError) as exc:
            raise _core.HTTPException(status_code=400, detail='插图独立排版格式无效') from exc
    db.commit()
    db.refresh(db_question)
    _core.schedule_database_export(background_tasks, operation='update_figure_layout')
    return {'status': 'success', 'question_id': question_id, 'figure_align': db_question.figure_align, 'figure_align_custom': True, 'figure_size': _core.normalize_figure_size(db_question.figure_size), 'image_layouts': db_question.image_layouts}

@router.post('/api/questions/{question_id}/image_layouts')
def update_question_image_layouts(question_id: int, background_tasks: _core.BackgroundTasks, image_layouts: str=_core.Form(...), course_id: _core.Optional[str]=_core.Form(None), db: _core.Session=_core.Depends(_core.get_db)):
    db_question = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not db_question:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (db_question.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=409, detail='题目不属于指定课程')
    try:
        parsed = _core.json.loads(image_layouts) if isinstance(image_layouts, str) else image_layouts
        db_question.image_layouts = parsed
    except (_core.json.JSONDecodeError, ValueError) as exc:
        raise _core.HTTPException(status_code=400, detail='插图独立排版格式无效') from exc
    db.commit()
    db.refresh(db_question)
    _core.schedule_database_export(background_tasks, operation='update_image_layouts')
    return {'status': 'success', 'question_id': question_id, 'image_layouts': db_question.image_layouts}

@router.get('/api/questions/{question_id}/associated')
def get_associated_questions(question_id: int, course_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    q = db.query(_core.Question.id, _core.Question.association_group_id, _core.Question.course_id).filter(_core.Question.id == question_id).first()
    if not q:
        raise _core.HTTPException(status_code=404, detail='未找到题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (q.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=404, detail='题目不属于指定课程')
    grp = q.association_group_id
    if not grp or grp.strip() == '':
        return []
    associated = db.query(_core.Question).options(*_core.question_summary_load_options()).filter(_core.Question.association_group_id == grp, _core.Question.course_id == (q.course_id or 'cn_hs_math'), _core.Question.id != question_id).all()
    seq_map = _core.get_seq_mapping(db, [item.id for item in associated])
    refs_by_id = _core.reference_payloads(db, associated)
    return [{**item.to_summary_dict(_core.question_serialization_curriculum(item), compact_knowledge_points=True), 'question_references': refs_by_id.get(item.id, []), 'seq_num': seq_map.get(item.id)} for item in associated]

@router.post('/api/questions/{question_id}/associate')
def associate_questions_endpoint(background_tasks: _core.BackgroundTasks, question_id: int, target_id: int=_core.Form(...), course_id: _core.Optional[str]=_core.Form(None), db: _core.Session=_core.Depends(_core.get_db)):
    q1 = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    q2 = db.query(_core.Question).filter(_core.Question.id == target_id).first()
    if not q1 or not q2:
        raise _core.HTTPException(status_code=404, detail='未找到对应题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (q1.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=409, detail='题目不属于指定课程')
    if (q1.course_id or 'cn_hs_math') != (q2.course_id or 'cn_hs_math'):
        raise _core.HTTPException(status_code=400, detail='不同课程的题目不能建立关联')
    if q1.id == q2.id:
        raise _core.HTTPException(status_code=400, detail='不能自己和自己关联')
    g1 = q1.association_group_id
    g2 = q2.association_group_id
    try:
        if not g1 and (not g2):
            new_grp = str(_core.uuid.uuid4())
            q1.association_group_id = new_grp
            q2.association_group_id = new_grp
        elif g1 and (not g2):
            q2.association_group_id = g1
        elif not g1 and g2:
            q1.association_group_id = g2
        elif g1 != g2:
            db.query(_core.Question).filter(_core.Question.association_group_id == g1, _core.Question.course_id == (q1.course_id or 'cn_hs_math')).update({_core.Question.association_group_id: g2}, synchronize_session=False)
            q1.association_group_id = g2
        db.commit()
        _core.schedule_database_export(background_tasks, operation='associate_questions')
        return {'status': 'success', 'message': '关联成功'}
    except Exception as e:
        db.rollback()
        raise _core.HTTPException(status_code=400, detail=f'关联失败: {str(e)}')

@router.delete('/api/questions/{question_id}/associated')
def remove_association(question_id: int, background_tasks: _core.BackgroundTasks, course_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    """Remove a question from its association group (bidirectional)."""
    q = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not q:
        raise _core.HTTPException(status_code=404, detail='未找到题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (q.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=404, detail='题目不属于指定课程')
    grp = q.association_group_id
    if not grp or grp.strip() == '':
        return {'status': 'success', 'message': '该题目无关联关系'}
    try:
        q.association_group_id = ''
        remaining = db.query(_core.Question).filter(_core.Question.association_group_id == grp, _core.Question.course_id == (q.course_id or 'cn_hs_math'), _core.Question.id != question_id).all()
        if len(remaining) == 1:
            remaining[0].association_group_id = ''
        db.commit()
        _core.schedule_database_export(background_tasks, operation='remove_association')
        return {'status': 'success', 'message': '已成功解除所有关联'}
    except Exception as e:
        db.rollback()
        raise _core.HTTPException(status_code=400, detail=f'解除关联失败: {str(e)}')

@router.delete('/api/questions/{question_id}')
@_core.serialize_asset_lifecycle
def delete_question(question_id: int, background_tasks: _core.BackgroundTasks, course_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    db_question = db.query(_core.Question).filter(_core.Question.id == question_id).first()
    if not db_question:
        raise _core.HTTPException(status_code=404, detail='未找到对应的题目')
    if course_id not in (None, ''):
        course = _core.require_question_course(course_id)
        if (db_question.course_id or 'cn_hs_math') != course['id']:
            raise _core.HTTPException(status_code=404, detail='题目不属于指定课程')
    try:
        image_paths_to_check = _commit_question_deletions(db, [db_question])
    except Exception as e:
        db.rollback()
        raise _core.HTTPException(status_code=400, detail=f'删除题目失败: {str(e)}')
    try:
        _core.delete_unreferenced_question_assets(db, image_paths_to_check)
    except Exception as cleanup_exc:
        print(f'[Storage Cleanup] Post-commit delete cleanup failed (type={type(cleanup_exc).__name__}); it will be retried by the startup orphan cleanup.')
    _core.schedule_database_export(background_tasks, operation='delete_question')
    return {'status': 'success', 'message': '题目删除成功'}

@router.get('/api/stats')
def get_db_stats(course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    _core.resolve_course_curriculum(course, curriculum_id)
    try:
        scoped = db.query(_core.Question).filter(_core.Question.course_id == course['id'])
        total = scoped.count()
        normal = scoped.filter(_core.Question.difficulty == 'normal').count()
        easy_error = scoped.filter(_core.Question.difficulty == 'easy_error').count()
        challenge = scoped.filter(_core.Question.difficulty == 'challenge').count()
        qiangji = scoped.filter(_core.Question.difficulty == 'qiangji').count()
        from qsmith.questions.complexity import ROLE_BITS, SOLUTION_STYLES, TRAINING_GOALS, normalize_training_goals
        from qsmith.storage.database import QuestionDerivedProfile
        profiles = db.query(QuestionDerivedProfile).join(
            _core.Question, QuestionDerivedProfile.question_id == _core.Question.id
        ).filter(_core.Question.course_id == course['id'])
        tier_counts = {tier: 0 for tier in range(1, 5)}
        role_counts = {role: 0 for role in ROLE_BITS}
        for tier, mask in profiles.with_entities(
            QuestionDerivedProfile.effective_tier, QuestionDerivedProfile.effective_roles_mask
        ):
            if tier in tier_counts:
                tier_counts[tier] += 1
            for role, bit in ROLE_BITS.items():
                if mask & bit:
                    role_counts[role] += 1
        training_goal_counts = {goal: 0 for goal in TRAINING_GOALS}
        solution_style_counts = {style: 0 for style in SOLUTION_STYLES}
        for goals_raw, style in scoped.with_entities(
            _core.Question._training_goals_json, _core.Question.solution_style
        ):
            try:
                goals = normalize_training_goals(goals_raw or '[]')
            except ValueError:
                goals = []
            for goal in goals:
                training_goal_counts[goal] += 1
            if style in solution_style_counts:
                solution_style_counts[style] += 1
        workflow_rows = scoped.with_entities(
            _core.Question.category_compulsory,
            _core.Question.category_chapter,
            _core.Question.answer_markdown,
        ).all()
        missing_answer = sum(
            1 for compulsory, chapter, answer in workflow_rows
            if not str(answer or '').strip()
        )
        uncategorized = sum(
            1 for compulsory, chapter, answer in workflow_rows
            if not str(compulsory or '').strip() or not str(chapter or '').strip()
        )
        ready_for_paper = sum(
            1 for compulsory, chapter, answer in workflow_rows
            if str(answer or '').strip()
            and str(compulsory or '').strip()
            and str(chapter or '').strip()
        )
        rows = scoped.with_entities(_core.Question.category_compulsory, _core.Question.category_chapter).all()
        comp_chap_stats = {}
        for comp, chap in rows:
            comp_val = comp or '未分类'
            chap_val = chap or '未分章节'
            if comp_val not in comp_chap_stats:
                comp_chap_stats[comp_val] = {}
            if chap_val not in comp_chap_stats[comp_val]:
                comp_chap_stats[comp_val][chap_val] = 0
            comp_chap_stats[comp_val][chap_val] += 1

        def compulsory_sort_key(comp_name: str):
            if not comp_name or comp_name == '未分类':
                return (99, 99, comp_name or '')
            num_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '1': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6}
            is_comp = 0 if '必修' in comp_name and '选' not in comp_name else 1
            num = 99
            for k, v in num_map.items():
                if k in comp_name:
                    num = min(num, v)
            return (is_comp, num, comp_name)
        sorted_comp_chap_stats = {k: comp_chap_stats[k] for k in sorted(comp_chap_stats.keys(), key=compulsory_sort_key)}
        date_rows = scoped.with_entities(_core.Question.created_at).all()
        daily_adds = {}
        for created_at, in date_rows:
            if created_at:
                local_time = created_at + _core.datetime.timedelta(hours=8)
                date_str = local_time.strftime('%Y-%m-%d')
                daily_adds[date_str] = daily_adds.get(date_str, 0) + 1
        return {
            'status': 'success',
            'total_count': total,
            'tier_counts': tier_counts,
            'role_counts': role_counts,
            'training_goal_counts': training_goal_counts,
            'solution_style_counts': solution_style_counts,
            'normal_count': normal,
            'easy_error_count': easy_error,
            'challenge_count': challenge,
            'qiangji_count': qiangji,
            'missing_answer_count': missing_answer,
            'uncategorized_count': uncategorized,
            'ready_for_paper_count': ready_for_paper,
            'compulsory_chapter_counts': sorted_comp_chap_stats,
            'daily_adds': daily_adds,
        }
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'获取统计数据失败: {str(e)}'}, status_code=500)

@router.get('/api/categories')
def list_categories(course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    curriculum_id, base_tree = _core.course_curriculum_tree(course, curriculum_id)
    hierarchy = {}
    for comp, chapters in base_tree.items():
        hierarchy[comp] = {}
        for chap, sections in chapters.items():
            hierarchy[comp][chap] = list(sections)
    results = db.query(_core.Question.category_compulsory, _core.Question.category_chapter, _core.Question.category_knowledge).filter(_core.Question.course_id == course['id']).distinct().all()
    for comp, chap, know in results:
        if not comp:
            continue
        if comp not in hierarchy:
            hierarchy[comp] = {}
        if not chap:
            continue
        if chap not in hierarchy[comp]:
            hierarchy[comp][chap] = []
        if know and know not in hierarchy[comp][chap]:
            hierarchy[comp][chap].append(know)
    return hierarchy


@router.get('/api/question-topics')
def list_question_topics(course_id: str='cn_hs_math', db: _core.Session=_core.Depends(_core.get_db)):
    """List teacher-facing catalog topics plus labels stored in the tag field."""
    from collections import Counter
    from qsmith.questions.question_search import split_question_topics
    from qsmith.questions.question_topics import topic_catalog_payload

    course = _core.require_question_course(course_id)
    rows = db.query(_core.Question.tags).filter(_core.Question.course_id == course['id']).all()
    counts = Counter()
    for (tags,) in rows:
        counts.update(split_question_topics(tags))
    topics = [name for name, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
    return topic_catalog_payload(course['id'], topics)
