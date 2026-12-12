"""HTTP routes: curriculum.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import sys

from fastapi import APIRouter

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['knowledge_point_catalog', 'create_knowledge_point', 'get_metadata_config', 'get_sub_knowledge_config', 'get_curriculum_preset_config', 'save_metadata_config']

@router.get('/api/knowledge-points')
def knowledge_point_catalog(q: str='', version_code: _core.Optional[str]=None, compulsory: str='', chapter: str='', knowledge: str='', limit: int=700, offset: int=0, course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    if version_code is None and curriculum_id is None:
        curriculum_id = _core.resolve_course_curriculum(course)
    try:
        return _core.list_catalog(db, version_code=version_code, curriculum_id=curriculum_id, course_id=course['id'], q=q, compulsory=compulsory, chapter=chapter, knowledge=knowledge, limit=limit, offset=offset)
    except (ValueError, TypeError) as exc:
        raise _core.HTTPException(status_code=400, detail=str(exc)) from exc

@router.post('/api/knowledge-points')
def create_knowledge_point(payload: dict, background_tasks: _core.BackgroundTasks, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(payload.get('course_id', 'cn_hs_math'))
    _core.require_course_curriculum_version(payload.get('expected_version_code'), course, payload.get('curriculum_id'))
    try:
        result = _core.create_local_point(db, payload, course_id=course['id'])
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _core.HTTPException(status_code=400, detail=f'创建知识点失败: {exc}') from exc
    _core.schedule_database_export(background_tasks, operation='create_knowledge_point')
    return result

@router.get('/api/config/metadata')
def get_metadata_config():
    return _core.METADATA_CACHE

@router.get('/api/config/sub-knowledge')
def get_sub_knowledge_config(compulsory: str=None, chapter: str=None, knowledge: str=None, course_id: str='cn_hs_math', curriculum_id: _core.Optional[str]=None, db: _core.Session=_core.Depends(_core.get_db)):
    course = _core.require_question_course(course_id)
    version = _core.resolve_course_curriculum(course, curriculum_id)
    _, curriculum = _core.course_curriculum_tree(course, version)
    filters = {'compulsory': compulsory, 'chapter': chapter, 'knowledge': knowledge}
    paths = set()
    for comp, chapters in curriculum.items():
        if not isinstance(chapters, dict):
            continue
        for chap, leaves in chapters.items():
            if not isinstance(leaves, list):
                continue
            # A course without a third level (for example AP Physics units ->
            # topics) still supports whole-topic additional labels.
            if not leaves:
                if comp and chap:
                    paths.add((comp, chap, ''))
                continue
            for leaf in leaves:
                if isinstance(leaf, str) and leaf.strip():
                    paths.add((comp, chap, leaf))
    existing = set(db.query(_core.QuestionSubKnowledge.compulsory, _core.QuestionSubKnowledge.chapter, _core.QuestionSubKnowledge.knowledge).join(_core.QuestionCurriculum).filter(_core.QuestionCurriculum.version_code == version, _core.QuestionCurriculum.course_id == course['id']).all())
    paths.update(existing)

    def matching(path):
        return all((not value or path[index] == value for index, value in enumerate(filters.values())))

    def as_dict(path):
        return dict(zip(('compulsory', 'chapter', 'knowledge'), path))
    return {'version_code': version, 'course_id': course['id'], 'curriculum_id': version, 'sub_knowledge': [as_dict(path) for path in sorted(paths) if matching(path)], 'existing_sub_knowledge': [as_dict(path) for path in sorted(existing) if matching(path)]}

@router.get('/api/config/curriculum-presets/{version}')
def get_curriculum_preset_config(version: str):
    try:
        return _core.get_curriculum_preset(version)
    except ValueError as exc:
        raise _core.HTTPException(status_code=404, detail=str(exc)) from exc

@router.post('/api/config/metadata')
def save_metadata_config(payload: dict, background_tasks: _core.BackgroundTasks, db: _core.Session=_core.Depends(_core.get_db)):
    with _core._METADATA_SAVE_LOCK:
        return _core._save_metadata_config(payload, background_tasks, db)
