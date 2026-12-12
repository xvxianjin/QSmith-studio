"""Course boundaries use synthetic catalogues and disposable SQLite databases."""

import copy
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from qsmith.curriculum import knowledge_points as kp
from qsmith.curriculum.course_curriculum import curriculum_tree, resolve_curriculum_id
from qsmith.curriculum.courses import get_course
from qsmith.storage.database import Base, KnowledgePoint, KnowledgePointCurriculum, Question


PHYSICS = "cn_hs_physics"
CODE = "phys:cn_hs:mech:synthetic-force"


@pytest.fixture
def resource(tmp_path, monkeypatch):
    root = tmp_path / "resources"
    root.mkdir()
    manifest = root / "knowledge_catalogs.json"
    manifest.write_text(json.dumps({"schema_version": 1, "catalogs": {
        "cn_hs_math": "knowledge_points.json", PHYSICS: "physics.json",
    }}), encoding="utf-8")
    raw = {"schema_version": "qsmith-physics-knowledge-points-v1",
           "course_id": PHYSICS, "source": "qsmith", "points": [{
               "code": CODE, "source": "qsmith", "name": "合力", "original_name": "合力",
               "aliases": ["总作用力"], "curriculum_paths": [],
               "semantics": {"definition": "合成物体所受外力", "include_when": ["要求合力"],
                             "exclude_when": ["只是计算背景"],
                             "prerequisites": {"required_all": [], "required_any": []}},
           }]}
    monkeypatch.setattr(kp, "CATALOG_MANIFEST_FILE", manifest)

    def write(value=None):
        (root / "physics.json").write_text(json.dumps(raw if value is None else value), encoding="utf-8")
    write()
    return raw, write, manifest


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'synthetic.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def physics_path():
    course = get_course(PHYSICS)
    version = resolve_curriculum_id(course)
    tree = curriculum_tree(course, version)
    book = next(iter(tree))
    chapter = next(iter(tree[book]))
    section = tree[book][chapter][0]
    return {"curriculum_id": version, "compulsory": book, "chapter": chapter, "knowledge": section}


def test_seed_and_list_are_isolated_and_semantics_are_only_hints(db, resource):
    assert kp.seed_catalog(db, course_id=PHYSICS) == {"added_points": 1, "added_paths": 0}
    point = db.get(KnowledgePoint, CODE)
    point.name = "用户名称"
    assert kp.seed_catalog(db, course_id=PHYSICS) == {"added_points": 0, "added_paths": 0}
    assert point.name == "用户名称"
    kp.seed_catalog(db)
    math = kp.list_catalog(db, limit=1000)
    physical = kp.list_catalog(db, course_id=PHYSICS)
    assert physical["total"] == 1
    assert physical["course_id"] == PHYSICS
    assert physical["version_code"] == physical["curriculum_id"] == resolve_curriculum_id(get_course(PHYSICS))
    assert physical["items"][0]["curriculum_paths"] == []
    assert all(item["course_id"] == "cn_hs_math" and item["code"] != CODE for item in math["items"])
    assert not kp.list_catalog(db, q="#1015", course_id=PHYSICS)["items"]
    assert not kp.list_catalog(db, q="#" + CODE)["items"]
    hints = kp.get_catalog_semantics(course_id=PHYSICS)
    hints[CODE]["include_when"].append("不能污染资源")
    assert kp.get_catalog_semantics(course_id=PHYSICS)[CODE]["include_when"] == ["要求合力"]
    assert kp.get_catalog_semantics() == {}
    assert "semantics" not in kp.normalize_question_points([{"code": CODE, "semantics": hints[CODE]}], db, course_id=PHYSICS)[0]


def test_unknown_course_rejected_and_missing_catalog_never_falls_back(db, resource):
    kp.seed_catalog(db)
    for action in (lambda: kp.seed_catalog(db, course_id="not_a_course"),
                   lambda: kp.list_catalog(db, course_id="not_a_course"),
                   lambda: kp.normalize_question_points([], db, course_id="not_a_course")):
        with pytest.raises(ValueError):
            action()
    assert kp.seed_catalog(db, course_id="ap_physics_c_mechanics")["added_points"] == 0
    assert kp.list_catalog(db, course_id="ap_physics_c_mechanics")["items"] == []


def test_curriculum_alias_conflicts_and_cross_course_paths_are_rejected(db, resource):
    path = physics_path()
    version = path["curriculum_id"]
    assert kp.list_catalog(db, version_code=version, curriculum_id=version, course_id=PHYSICS)["curriculum_id"] == version
    assert kp.list_catalog(db, version_code="a", curriculum_id="A")["curriculum_id"] == "A"
    for kwargs in ({"version_code": "A", "curriculum_id": "B"},
                   {"version_code": "A", "course_id": PHYSICS},
                   {"curriculum_id": version}):
        with pytest.raises(ValueError):
            kp.list_catalog(db, **kwargs)
    physical = kp.create_local_point(db, {"name": "物理自定义", "curriculum_paths": [path]}, course_id=PHYSICS)
    assert physical["curriculum_paths"][0]["version_code"] == version
    assert db.query(KnowledgePointCurriculum).filter(
        KnowledgePointCurriculum.point_code == physical["code"]
    ).one().course_id == PHYSICS
    assert kp.list_catalog(db, course_id=PHYSICS, knowledge=path["knowledge"])["total"] == 1
    with pytest.raises(ValueError):
        kp.create_local_point(db, {"name": "跨科路径", "curriculum_paths": [path]})
    with pytest.raises(ValueError):
        kp.create_local_point(db, {"name": "冲突路径", "curriculum_paths": [{**path, "version_code": "A"}]}, course_id=PHYSICS)
    row = db.get(KnowledgePoint, physical["code"])
    row.curriculum_paths.append(KnowledgePointCurriculum(
        version_code="A", compulsory="错误数学路径", chapter="错误章节", knowledge="", reference_section="", level="chapter",
    ))
    db.flush()
    assert all(item["version_code"] == version for item in kp.list_catalog(db, course_id=PHYSICS)["items"][0]["curriculum_paths"])


def test_alias_uniqueness_is_scoped_to_one_course(db, resource):
    math = kp.create_local_point(db, {"name": "相同名称", "aliases": ["共有别名"]})
    physical = kp.create_local_point(db, {"name": "相同名称", "aliases": ["共有别名"]}, course_id=PHYSICS)
    assert math["code"] != physical["code"]
    for course in ("cn_hs_math", PHYSICS):
        with pytest.raises(ValueError, match="同名或同义"):
            kp.create_local_point(db, {"name": "共有别名"}, course_id=course)
    with pytest.raises(ValueError, match="请求课程"):
        kp.create_local_point(db, {"name": "误传课程", "course_id": PHYSICS})


def test_replace_rechecks_question_course_before_touching_relationships(db, resource):
    kp.seed_catalog(db, course_id=PHYSICS)
    math = kp.create_local_point(db, {"name": "数学点"})
    question = Question(content="合成物理题", course_id=PHYSICS)
    db.add(question)
    db.flush()
    physical = kp.normalize_question_points([{"code": CODE}], db, course_id=PHYSICS)
    kp.replace_question_points(question, physical, db)
    db.flush()
    with pytest.raises(ValueError):
        kp.normalize_question_points([{"code": CODE}], db)
    wrong = kp.normalize_question_points([{"code": math["code"]}], db)
    with pytest.raises(ValueError):
        kp.replace_question_points(question, wrong, db)
    assert [row.point_code for row in question.knowledge_points] == [CODE]
    with pytest.raises(ValueError):
        kp.replace_question_points(question, [{"code": "unknown"}], db)
    assert [row.point_code for row in question.knowledge_points] == [CODE]
    kp.replace_question_points(question, [], db)
    assert question.knowledge_points == []


def test_seed_rejects_global_code_collision_before_any_write(db, resource):
    db.add(KnowledgePoint(code=CODE, name="异科旧点", original_name="异科旧点", source="local", course_id="cn_hs_math"))
    db.flush()
    with pytest.raises(ValueError, match="其他课程"):
        kp.seed_catalog(db, course_id=PHYSICS)
    assert db.query(KnowledgePoint).count() == 1


@pytest.mark.parametrize("mutation", [
    lambda raw: raw.update(schema_version=1),
    lambda raw: raw.update(course_id="cn_hs_math"),
    lambda raw: raw["points"][0].update(code="1015"),
    lambda raw: raw["points"][0].update(source="zhixue"),
    lambda raw: raw["points"].append(copy.deepcopy(raw["points"][0])),
    lambda raw: raw["points"][0].update(semantics={}),
    lambda raw: raw["points"][0]["semantics"]["prerequisites"].update(required_all=["1015"]),
    lambda raw: raw["points"][0]["semantics"]["prerequisites"].update(required_any=[CODE]),
    lambda raw: raw["points"][0].update(curriculum_paths=[{"version_code": "A", "compulsory": "必修一", "chapter": "数学章"}]),
])
def test_invalid_physics_resource_is_rejected_without_writes(db, resource, mutation):
    raw, write, _ = resource
    mutation(raw)
    write()
    with pytest.raises(ValueError):
        kp.seed_catalog(db, course_id=PHYSICS)
    assert db.query(KnowledgePoint).count() == 0


def test_physics_resource_accepts_verified_paths_and_ap_namespace(db, resource):
    raw, write, manifest = resource
    raw["points"][0]["curriculum_paths"] = [physics_path()]
    write()
    assert kp.seed_catalog(db, course_id=PHYSICS)["added_paths"] == 1
    raw["course_id"] = "ap_physics_c_mechanics"
    raw["points"][0]["code"] = "phys:ap_c:mech:synthetic-force"
    raw["points"][0]["curriculum_paths"] = []
    write()
    manifest.write_text(json.dumps({"schema_version": 1, "catalogs": {"ap_physics_c_mechanics": "physics.json"}}), encoding="utf-8")
    assert kp.seed_catalog(db, course_id="ap_physics_c_mechanics")["added_points"] == 1


@pytest.mark.parametrize("relative", ["../outside.json", "/outside.json", "C:\\outside.json", 7])
def test_manifest_cannot_escape_resource_directory(db, resource, relative):
    _, _, manifest = resource
    manifest.write_text(json.dumps({"schema_version": 1, "catalogs": {PHYSICS: relative}}), encoding="utf-8")
    with pytest.raises(ValueError):
        kp.seed_catalog(db, course_id=PHYSICS)


def test_init_db_seeds_manifest_courses_and_reseed_is_idempotent(tmp_path, monkeypatch):
    import qsmith.storage.database as database
    import qsmith.storage.db_migrations as db_migrations

    engine = create_engine(f"sqlite:///{tmp_path / 'init.db'}")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(db_migrations, "SCHEMA_SNAPSHOT_DIR", tmp_path / "snapshots")
    database.init_db()

    expected = {
        "cn_hs_math": len(kp._resource_points()),
        "cn_hs_physics": len(kp._course_resource_catalog("cn_hs_physics")["points"]),
        "ap_physics_c_mechanics": len(kp._course_resource_catalog("ap_physics_c_mechanics")["points"]),
    }
    with sessionmaker(bind=engine)() as session:
        rows = session.query(KnowledgePoint).all()
        math_codes = {row.code for row in rows if row.course_id == "cn_hs_math"}
        physics_codes = {row.code for row in rows if row.course_id == "cn_hs_physics"}
        ap_codes = {row.code for row in rows if row.course_id == "ap_physics_c_mechanics"}
        assert len(math_codes) == expected["cn_hs_math"]
        assert len(physics_codes) == expected["cn_hs_physics"]
        assert len(ap_codes) == expected["ap_physics_c_mechanics"]
        assert all(not code.startswith("phys:") for code in math_codes)
        assert all(code.startswith("phys:cn_hs:mech:") for code in physics_codes)
        assert all(code.startswith("phys:ap_c:mech:") for code in ap_codes)
        assert not physics_codes & ap_codes
        assert kp.seed_all_catalogs(session) == {
            course_id: {"added_points": 0, "added_paths": 0} for course_id in expected
        }
        session.commit()
    engine.dispose()
