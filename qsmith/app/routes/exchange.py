"""HTTP routes: exchange.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['preview_library_transfer', 'select_library_transfer_ids', 'export_library_transfer', 'confirm_library_import_task', 'cancel_library_import_confirmation', 'start_library_export_task', 'get_library_transfer_task', 'download_library_transfer_task', 'get_sources']

@router.post('/api/library-transfer/preview')
def preview_library_transfer(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """Read one compact page for the sharing selector, without full answers."""
    if set(payload) - {'filters', 'question_ids', 'page', 'page_size'}:
        raise _core.HTTPException(status_code=400, detail='题目预览参数无效')
    if 'question_ids' in payload and (not isinstance(payload['question_ids'], list)):
        raise _core.HTTPException(status_code=400, detail='勾选题目须为 ID 列表')
    try:
        return _core.preview_library_questions(db, filters=payload.get('filters'), question_ids=payload.get('question_ids'), page=payload.get('page', 1), page_size=payload.get('page_size', 10), active_version=_core.get_active_version_code())
    except (ValueError, TypeError) as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc

@router.post('/api/library-transfer/select-ids')
def select_library_transfer_ids(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """Read only stable IDs when selecting all results across pages."""
    if set(payload) - {'filters'}:
        raise _core.HTTPException(status_code=400, detail='全选筛选结果参数无效')
    try:
        ids = _core.select_library_question_ids(db, filters=payload.get('filters'), active_version=_core.get_active_version_code())
        return {'ids': ids, 'total': len(ids)}
    except (ValueError, TypeError) as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc

@router.post('/api/library-transfer/export')
@_core.serialize_asset_lifecycle
def export_library_transfer(payload: dict, db: _core.Session=_core.Depends(_core.get_db)):
    """Download a self-contained sharing archive from one database snapshot."""
    if set(payload) - {'source_keywords', 'question_ids'}:
        raise _core.HTTPException(status_code=400, detail='题库分享导出参数无效')
    if 'question_ids' in payload and (not isinstance(payload['question_ids'], list)):
        raise _core.HTTPException(status_code=400, detail='勾选题目须为 ID 列表')
    workspace = None
    try:
        transfer_root = _core.SYSTEM_GENERATED_DIR / 'library_transfer'
        transfer_root.mkdir(parents=True, exist_ok=True)
        workspace = _core.Path(_core.tempfile.mkdtemp(prefix='export-', dir=transfer_root))
        archive = workspace / 'library.zip'
        summary = _core.export_library_zip(db, archive, uploads_dir=_core.Path(_core.UPLOAD_DIR), source_keywords=payload.get('source_keywords', []), question_ids=payload.get('question_ids'), active_version=_core.get_active_version_code())
        timestamp = _core.datetime.datetime.now(_core.datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        return _core.FileResponse(archive, media_type='application/zip', filename=f"QSmith-Studio-{summary['question_count']}questions-{timestamp}.zip", headers={'Cache-Control': 'no-store'}, background=_core.BackgroundTask(_core.shutil.rmtree, workspace, ignore_errors=True))
    except Exception as exc:
        if workspace is not None:
            _core.shutil.rmtree(workspace, ignore_errors=True)
        if isinstance(exc, ValueError):
            raise _core.HTTPException(status_code=400, detail=str(exc)) from exc
        raise _core.HTTPException(status_code=500, detail='题库分享包生成失败，请检查图片文件和本地存储空间。') from exc

@router.post('/api/library-transfer/tasks/{task_id}/confirm-import')
def confirm_library_import_task(task_id: str):
    try:
        result, created = _core._library_transfer_tasks().confirm_repeat(task_id)
        return _core.JSONResponse(result, status_code=202 if created else 200, headers={'Cache-Control': 'no-store'})
    except FileNotFoundError as exc:
        raise _core.HTTPException(status_code=410, detail='分享包暂存已失效，请重新选择并上传 ZIP。') from exc
    except _core.TransferTaskConflict as exc:
        return _core._library_import_conflict_response(exc)
    except Exception as exc:
        raise _core._transfer_task_http_error(exc) from exc

@router.delete('/api/library-transfer/tasks/{task_id}/confirm-import', status_code=204)
def cancel_library_import_confirmation(task_id: str):
    try:
        _core._library_transfer_tasks().cancel_repeat(task_id)
    except Exception as exc:
        raise _core._transfer_task_http_error(exc) from exc

@router.post('/api/library-transfer/tasks/export')
def start_library_export_task(payload: dict):
    try:
        if set(payload) - {'client_request_id', 'source_keywords', 'question_ids'}:
            raise ValueError('题库分享导出参数无效')
        task_id = _core.normalize_transfer_task_id(payload.get('client_request_id'))
        options = {key: value for key, value in payload.items() if key != 'client_request_id'}
        if 'question_ids' in options:
            ids = options['question_ids']
            if not isinstance(ids, list) or not 0 < len(ids) <= _core.MAX_LIBRARY_QUESTIONS or any((type(value) is not int or not 1 <= value <= 2 ** 63 - 1 for value in ids)) or (len(set(ids)) != len(ids)):
                raise ValueError('勾选题目须为不重复的正整数 ID 列表')
        keywords = options.get('source_keywords', [])
        if not isinstance(keywords, list) or len(keywords) > 50 or any((not isinstance(value, str) or not value.strip() or len(value) > 200 for value in keywords)):
            raise ValueError('来源筛选最多支持 50 个非空关键词')
        result, created = _core._library_transfer_tasks().submit_export(task_id, options)
        return _core.JSONResponse(result, status_code=202 if created else 200, headers={'Cache-Control': 'no-store'})
    except Exception as exc:
        raise _core._transfer_task_http_error(exc) from exc

@router.get('/api/library-transfer/tasks/{task_id}')
def get_library_transfer_task(task_id: str):
    try:
        result = _core._library_transfer_tasks().get(task_id)
    except Exception as exc:
        raise _core._transfer_task_http_error(exc) from exc
    if result is None:
        raise _core.HTTPException(status_code=404, detail='未找到题库分享任务')
    return _core.JSONResponse(result, headers={'Cache-Control': 'no-store'})

@router.get('/api/library-transfer/tasks/{task_id}/download')
def download_library_transfer_task(task_id: str):
    try:
        archive, summary = _core._library_transfer_tasks().download(task_id)
    except KeyError as exc:
        raise _core.HTTPException(status_code=404, detail='未找到题库分享任务') from exc
    except FileNotFoundError as exc:
        raise _core.HTTPException(status_code=410, detail='导出文件已不存在，请重新导出') from exc
    except Exception as exc:
        raise _core._transfer_task_http_error(exc) from exc
    return _core.FileResponse(archive, media_type='application/zip', filename=f"QSmith-Studio-{summary.get('question_count', 0)}questions-{task_id}.zip", headers={'Cache-Control': 'no-store'})

@router.get('/api/sources')
def get_sources(course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    _core.resolve_course_curriculum(course, curriculum_id)
    results = db.query(_core.Question.source).filter(_core.Question.course_id == course['id']).distinct().all()
    sources = []
    for r in results:
        val = r[0]
        if val and val.strip():
            sources.append(val.strip())
    sources.sort(key=str.lower)
    return sources
