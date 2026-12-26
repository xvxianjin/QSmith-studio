"""Real HTTP contracts in a source-only copy, with disposable data and assets."""

import os
import inspect
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest
from test_agent_reads import SCHEMA, add_courses


ROOT = Path(__file__).resolve().parents[1]
PRELUDE = r'''
import hashlib
import json
import sqlite3
import pytest
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from qsmith.paths import DATABASE_FILE, DATA_BACKUP_DIR, UPLOADS_DIR

spec = importlib.util.spec_from_file_location("isolated_agent_api", Path("qsmith/app/agent_api.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
DATA_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
metadata_path = DATA_BACKUP_DIR / 'custom_metadata.json'
metadata_path.write_text('{"curriculum_version":"A"}', encoding='utf-8')
main = SimpleNamespace(app=FastAPI(), DATABASE_PATH=str(DATABASE_FILE),
                       METADATA_FILE=str(metadata_path), UPLOAD_DIR=str(UPLOADS_DIR),
                       UPLOAD_DIR_REL='static/uploads', get_active_version_code=lambda:'A')
main.app.include_router(adapter.create_agent_router(
    database_path=lambda: main.DATABASE_PATH, uploads_dir=lambda: main.UPLOAD_DIR,
    metadata_path=lambda: main.METADATA_FILE, active_version_code=main.get_active_version_code))
client = TestClient(main.app)
db = sqlite3.connect(main.DATABASE_PATH)
db.executescript(SCHEMA)
question = SimpleNamespace(id=7, content='已知 $x_1=1$，求证此函数满足条件。',
                    question_type='detailed_answer', difficulty='normal',
                    source='教师讲义 100%_', answer_markdown='完整解析',
                    review='【原资料核对说明】保留原书错印，请独立复核。')
db.execute("INSERT INTO questions(id,content,question_type,difficulty,source,answer_markdown,review) VALUES(?,?,?,?,?,?,?)",
           tuple(vars(question).values()))
db.execute("INSERT INTO knowledge_points VALUES('1136','单调性','单调性','local','[]')")
db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,evidence,origin) VALUES(7,'1136','main','confirmed',?,?)",
           (json.dumps({'excerpt':'原依据'}),json.dumps({'large_trace':'x' * 100_000})))
db.commit()
assert 'qsmith.app' not in sys.modules and 'qsmith.storage.database' not in sys.modules

def get(path, **params):
    result = client.get(path, params=params)
    assert result.status_code == 200, result.text
    return result.json()

def fingerprint():
    with sqlite3.connect(main.DATABASE_PATH) as connection:
        return hashlib.sha256('\n'.join(connection.iterdump()).encode()).hexdigest()
'''


@pytest.fixture
def isolated_app(tmp_path):
    (tmp_path / "scripts").mkdir()
    for filename in ("__init__.py", "search_questions.py"):
        shutil.copy2(ROOT / "scripts" / filename, tmp_path / "scripts" / filename)
    for directory in ("qsmith",):
        shutil.copytree(
            ROOT / directory, tmp_path / directory,
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "uploads", "test_uploads",
                "*.db", "*.db-*", ".env", ".system_generated",
            ),
        )
    assert not (tmp_path / "math_question_bank.db").exists()
    assert not (tmp_path / ".env").exists()
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    environment.pop("PYTHONPATH", None)

    def run(source):
        result = subprocess.run(
            [sys.executable, "-B", "-c", "SCHEMA = " + repr(SCHEMA) + "\n" + PRELUDE + "\n"
             + inspect.getsource(add_courses) + "\n" + textwrap.dedent(source)],
            cwd=tmp_path, env=environment, text=True, encoding="utf-8",
            capture_output=True, timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    return run


def test_http_and_cli_share_one_read_only_teaching_workflow(isolated_app):
    isolated_app(r'''
        import subprocess, sys
        from pathlib import Path
        from qsmith.paths import DATA_BACKUP_DIR, UPLOADS_DIR

        # The test app normally uses test_uploads/custom_metadata_test.json;
        # point both adapters at the same disposable production-shaped paths.
        metadata = Path(main.METADATA_FILE).read_bytes()
        main.METADATA_FILE = str(DATA_BACKUP_DIR / 'custom_metadata.json')
        Path(main.METADATA_FILE).write_bytes(metadata)
        main.UPLOAD_DIR = str(UPLOADS_DIR)
        main.UPLOAD_DIR_REL = 'static/uploads'
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

        image = Path(main.UPLOAD_DIR) / 'workflow.png'
        Image.new('RGB', (24, 16), 'white').save(image)
        question.content += ' ![](/static/uploads/workflow.png)'
        db.execute("UPDATE questions SET content=? WHERE id=7", (question.content,))
        db.commit()
        before = fingerprint()

        def cli(*arguments):
            result = subprocess.run([sys.executable, '-B', '-m', 'scripts.search_questions',
                *arguments, '--format', 'json'], text=True, encoding='utf-8',
                capture_output=True, timeout=30)
            assert result.returncode == 0, result.stdout + result.stderr
            return json.loads(result.stdout)

        def public(value):
            if isinstance(value, dict):
                return {key: public(item) for key, item in value.items() if key != 'local_path'}
            if isinstance(value, list):
                return [public(item) for item in value]
            return value

        assert cli('--catalog', '--knowledge-query', '单调性') == get(
            '/api/agent/knowledge-points', q='单调性')
        assert cli('--knowledge-point', '1136') == get(
            '/api/agent/questions', knowledge_point_codes=['1136'])
        candidates = cli('--knowledge-point', '1136', '--no-seq-num')
        assert candidates == get('/api/agent/questions', knowledge_point_codes=['1136'],
                                 include_seq_num='false')
        assert 'seq_num' not in candidates['items'][0]
        detail = cli('--ids', '7,999', '--profile', 'teaching')
        assert detail['missing_ids'] == [999]
        assert detail['items'][0]['content'] == question.content
        assert detail['items'][0]['answer_markdown'] == question.answer_markdown
        assert detail['items'][0]['review'] == question.review
        assert public(detail) == get('/api/agent/questions/batch', ids='7,999', profile='teaching')
        assert detail['items'][0]['seq_num'] == 1
        batch_without_seq = cli('--ids', '7,999', '--no-seq-num')
        assert 'seq_num' not in batch_without_seq['items'][0]
        assert public(batch_without_seq) == get('/api/agent/questions/batch', ids='7,999',
                                                include_seq_num='false')
        assert public(batch_without_seq['items'][0]) == get('/api/agent/questions/7', include_seq_num='false')
        assets = cli('--assets', '--ids', '7,999')
        assert assets['missing_ids'] == [999]
        assert Path(assets['items'][0]['assets'][0]['local_path']).resolve() == image.resolve()
        assert public(assets) == get('/api/agent/assets', ids='7,999')
        assert fingerprint() == before
    ''')


def test_agent_profiles_and_knowledge_search_preserve_legacy_and_data(isolated_app):
    isolated_app(r'''
        before = fingerprint()
        capabilities = get('/api/agent/capabilities')
        assert 'normal' in json.dumps(capabilities)
        catalog = get('/api/agent/knowledge-points', q='单调性')
        assert any(point['code'] == '1136' for point in catalog['items'])
        search = get('/api/agent/questions', knowledge_query='单调性', source='100%_')
        assert search['total'] == 1
        item = search['items'][0]
        assert item['id'] == 7
        assert 'answer_markdown' not in item and 'review' not in item
        assert 'large_trace' not in json.dumps(item)
        detail = get('/api/agent/questions/7')
        assert detail['content'] == question.content
        assert detail['answer_markdown'] == '完整解析'
        assert detail['review'] == question.review
        assert 'large_trace' not in json.dumps(detail)
        selected = get('/api/agent/questions', profile='teaching')['items'][0]
        assert selected['answer_markdown'] == '完整解析'
        without_answer = get('/api/agent/questions/7', include_answers=False)
        assert 'answer_markdown' not in without_answer and without_answer['review'] == question.review
        evidence = get('/api/agent/questions/7', profile='evidence')
        assert 'large_trace' in json.dumps(evidence)
        assert fingerprint() == before
    ''')


def test_agent_missing_ids_validation_and_bounded_requests(isolated_app):
    isolated_app(r'''
        before = fingerprint()
        batch = get('/api/agent/questions/batch', ids='7,99999')
        assert [item['id'] for item in batch['items']] == [7]
        assert batch['missing_ids'] == [99999]
        assert client.get('/api/agent/questions/99999').status_code == 404
        assert client.get('/api/agent/questions/batch', params={'ids':'7,bad'}).status_code == 400
        assert client.get('/api/agent/questions/batch', params={'ids':'7,,8'}).status_code == 400
        assert client.get('/api/agent/questions/batch', params={'ids':'9'*5000}).status_code == 400
        assert client.get('/api/agent/questions', params={'knowledge_point_codes':''}).status_code == 400
        assert client.get('/api/agent/questions', params={'page_size':101}).status_code == 422
        assert client.get('/api/agent/questions/7', params={'profile':'unknown'}).status_code == 422
        assert client.get('/api/agent/knowledge-points', params={'limit':101}).status_code == 422
        assert get('/api/agent/questions', q='%_')['total'] == 1
        assert get('/api/agent/questions', q='%_missing')['total'] == 0
        assert fingerprint() == before
    ''')


def test_agent_assembly_endpoint_is_read_only_and_returns_solver_diagnostics(isolated_app):
    isolated_app(r'''
        before = fingerprint()
        blueprints = client.get('/api/agent/paper-blueprints').json()
        assert any(item['id'] == 'cn_hs_math_regular_final' for item in blueprints['items'])
        response = client.post('/api/agent/assemble-candidates', json={
            'blueprint_id': 'cn_hs_math_regular_final',
            'candidate_limit': 1,
            'excluded_ids': [7],
        })
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload['course_id'] == 'cn_hs_math'
        assert payload['retrieval']['returned'] == 0
        assert not payload['retrieval']['truncated']
        assert payload['retrieval']['excluded_count'] == 1
        assert payload['solution']['diagnostics']['requested'] == 19
        assert payload['solution']['diagnostics']['filled'] == 0
        custom = client.post('/api/agent/assemble-candidates', json={
            'blueprint_id': 'custom_one_slot',
            'blueprint': {
                'id': 'custom_one_slot', 'course_id': 'cn_hs_math',
                'title': '合成单题配方', 'paper_type': 'exam',
                'sections': [{'question_type': 'single_choice', 'label': '单选题',
                    'score': 5, 'slots': [{'target_tier': 2, 'required_roles': []}]}],
                'role_minimums': {}, 'max_per_topic': 1,
            },
            'candidate_limit': 5,
        })
        assert custom.status_code == 200, custom.text
        assert custom.json()['solution']['diagnostics']['requested'] == 1
        assert custom.json()['blueprint']['id'] == 'custom_one_slot'
        assert client.post('/api/agent/assemble-candidates', json={
            'blueprint_id': 'cn_hs_math_regular_final',
            'filters': {'page': 1},
        }).status_code == 400
        assert client.post('/api/agent/assemble-candidates', json={
            'blueprint_id': 'cn_hs_physics_key_school_final',
        }).status_code == 400
        assert fingerprint() == before
    ''')


def test_detail_version_parameter_reads_mirror_without_switching_global_version(isolated_app):
    isolated_app(r'''
        db.execute("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge) VALUES(7,'B','B册','B章','B节')")
        db.commit()
        before = fingerprint()
        active = main.get_active_version_code()
        single = get('/api/agent/questions/7', version_code='B')
        batch = get('/api/agent/questions/batch', ids='7', version_code='B')
        assert single['category_chapter'] == batch['items'][0]['category_chapter'] == 'B章'
        assert single['version_code'] == batch['version_code'] == 'B'
        assert main.get_active_version_code() == active
        assert fingerprint() == before
    ''')


def test_agent_assets_expose_safe_urls_without_local_paths(isolated_app):
    isolated_app(r'''
        from pathlib import Path
        root = Path(main.UPLOAD_DIR)
        root.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (24, 16), 'white').save(root / 'agent-body.png')
        question.content += '\n![图](/static/uploads/agent-body.png)'
        question.review += '\n![缺图](/static/uploads/agent-missing.png)'
        db.execute("UPDATE questions SET content=?,review=? WHERE id=7", (question.content,question.review))
        db.commit()
        before = fingerprint()
        result = get('/api/agent/assets', ids='7,99999')
        assert result['missing_ids'] == [99999]
        serialized = json.dumps(result)
        assert 'agent-body.png' in serialized and 'agent-missing.png' in serialized
        assert str(Path.cwd()) not in serialized and 'local_path' not in serialized
        assert 'review' in serialized
        assert get('/api/agent/questions/7/assets')['missing_ids'] == []
        assert fingerprint() == before
    ''')


def test_unavailable_database_has_safe_error_and_is_not_created(isolated_app):
    isolated_app(r'''
        from pathlib import Path
        absent = Path.cwd() / 'private-unavailable' / 'database.db'
        main.DATABASE_PATH = str(absent)
        response = client.get('/api/agent/questions')
        assert response.status_code == 503
        assert str(Path.cwd()) not in response.text
        assert not absent.exists() and not absent.parent.exists()
    ''')


def test_all_http_endpoints_and_cli_share_course_scope(isolated_app):
    isolated_app(r'''
        import subprocess
        courses = add_courses(main.DATABASE_PATH)
        before = fingerprint()
        def cli(*args):
            response = subprocess.run([sys.executable,'-B','-m','scripts.search_questions',
                *args,'--format','json'],capture_output=True,text=True,encoding='utf-8')
            assert response.returncode == 0, response.stdout + response.stderr
            return json.loads(response.stdout)
        for course, version, qid in courses:
            assert cli('--course-id',course,'--capabilities') == get('/api/agent/capabilities',course_id=course)
            assert cli('--course-id',course,'--catalog') == get('/api/agent/knowledge-points',course_id=course)
            page = get('/api/agent/questions',course_id=course)
            assert cli('--course-id',course) == page
            assert [item['id'] for item in page['items']] == [qid]
            assert cli('--course-id',course,'--teaching-query','shared alias','--profile','teaching') == get(
                '/api/agent/questions',course_id=course,teaching_query='shared alias',profile='teaching')
            ids = '7,' + str(qid)
            assert cli('--course-id',course,'--ids',ids) == get('/api/agent/questions/batch',ids=ids,course_id=course)
            assert cli('--course-id',course,'--assets','--ids',ids) == get('/api/agent/assets',ids=ids,course_id=course)
            assert get('/api/agent/questions/'+str(qid),course_id=course)['course_id'] == course
            assert get('/api/agent/questions/'+str(qid)+'/assets',course_id=course)['missing_ids'] == []
            assert client.get('/api/agent/questions/7',params={'course_id':course}).status_code == 404
            assert client.get('/api/agent/questions/7/assets',params={'course_id':course}).status_code == 404
            assert get('/api/agent/questions',course_id=course,related_to=7)['related_status'] == 'not_found'
            assert client.get('/api/agent/questions',params={'course_id':course,'version_code':'A'}).status_code == 400
        assert get('/api/agent/questions')['total'] == 1
        assert client.get('/api/agent/questions',params={'teaching_query':'x'*501}).status_code == 400
        assert client.get('/api/agent/questions',params={'course_id':'bad'}).status_code == 400
        assert fingerprint() == before
        assert 'qsmith.app' not in sys.modules and 'qsmith.storage.database' not in sys.modules
    ''')


def test_natural_teaching_query_plan_is_identical_over_http_and_cli(isolated_app):
    isolated_app(r'''
        import subprocess

        courses = add_courses(main.DATABASE_PATH)
        db.execute("""
            CREATE TABLE question_teaching_facets (
             id INTEGER PRIMARY KEY,question_id INTEGER NOT NULL,course_id TEXT NOT NULL,
             facet_type TEXT NOT NULL,content TEXT NOT NULL,evidence_source TEXT NOT NULL,
             evidence_quote TEXT NOT NULL,status TEXT NOT NULL,confidence REAL,
             origin TEXT NOT NULL DEFAULT '',position INTEGER NOT NULL DEFAULT 0);
        """)
        db.execute("INSERT INTO knowledge_points(code,name,original_name,source,aliases,course_id) "
                   "VALUES('spring','理想弹簧与绳的瞬时变化','理想弹簧与绳的瞬时变化','synthetic',"
                   "'[\"弹簧瞬时弹力\",\"约束突变\"]','cn_hs_physics')")
        db.execute("UPDATE questions SET content='剪断细绳后弹簧弹力不变，求物体瞬时加速度' WHERE id=101")
        db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,scope,"
                   "evidence_source,evidence,reason,origin) VALUES(101,'spring','main','suggested','null',"
                   "'\"content\"','\"原题依据\"','\"直接目标\"','null')")
        db.execute("INSERT INTO question_teaching_facets(question_id,course_id,facet_type,content,"
                   "evidence_source,evidence_quote,status,confidence,origin) "
                   "VALUES(101,'cn_hs_physics','core','理想弹簧弹力不变','inferred','','suggested',NULL,'')")
        db.execute("INSERT INTO questions(id,content,course_id) "
                   "VALUES(105,'剪断细绳后弹簧弹力不变求瞬时加速度但尚无标注','cn_hs_physics')")
        db.commit()

        def cli(*arguments):
            result = subprocess.run([sys.executable, '-B', '-m', 'scripts.search_questions',
                *arguments, '--format', 'json'], text=True, encoding='utf-8',
                capture_output=True, timeout=30)
            assert result.returncode == 0, result.stdout + result.stderr
            return json.loads(result.stdout)

        query = '剪断细绳后弹簧弹力不变求瞬时加速度'
        expected = get('/api/agent/questions', course_id='cn_hs_physics',
                       teaching_query=query, profile='teaching')
        actual = cli('--course-id', 'cn_hs_physics', '--teaching-query', query,
                     '--profile', 'teaching')
        assert actual == expected
        assert expected['total'] == 1
        assert expected['items'][0]['id'] == 101
        assert expected['teaching_query_plan']['status'] == 'recognized'
        assert expected['teaching_query_plan']['semantic_inference'] is False

        for unknown_query in ('火星烹饪芝士蛋糕', '火星烹饪芝士蛋糕，不要传送带'):
            unknown = get('/api/agent/questions', course_id='cn_hs_physics',
                          teaching_query=unknown_query, profile='teaching')
            unknown_cli = cli('--course-id', 'cn_hs_physics',
                              '--teaching-query', unknown_query,
                              '--profile', 'teaching')
            assert unknown_cli == unknown
            assert unknown['total'] == 0 and unknown['items'] == []
            assert unknown['teaching_query_plan']['status'] == 'no_recognized_terms'
    ''')
