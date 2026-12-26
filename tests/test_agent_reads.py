"""Agent reads use temporary SQLite files and never initialize the live app."""

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from PIL import Image

from qsmith.questions.agent_reads import AgentReader


SCHEMA = """
CREATE TABLE questions (
 id INTEGER PRIMARY KEY,display_order INTEGER,content TEXT NOT NULL,
 question_type TEXT DEFAULT 'detailed_answer',category_compulsory TEXT DEFAULT '',
 category_chapter TEXT DEFAULT '',category_knowledge TEXT DEFAULT '',difficulty TEXT DEFAULT 'normal',
 source TEXT DEFAULT '',answer_markdown TEXT DEFAULT '',review TEXT DEFAULT '',
 association_group_id TEXT DEFAULT '',image_paths TEXT DEFAULT '[]',
 tikz_code TEXT DEFAULT '',tikz_reference_image_path TEXT DEFAULT '',
 content_tikz_assets TEXT DEFAULT '[]',answer_tikz_assets TEXT DEFAULT '[]',
 figure_align TEXT DEFAULT 'right',figure_align_custom INTEGER DEFAULT 0,figure_size TEXT DEFAULT 'auto',
 image_layouts TEXT DEFAULT '{}',tags TEXT DEFAULT '',usage_count INTEGER DEFAULT 0,created_at TEXT DEFAULT '2026-01-01'
);
CREATE TABLE knowledge_points(code TEXT PRIMARY KEY,name TEXT,original_name TEXT,source TEXT,aliases TEXT);
CREATE TABLE question_knowledge_points(id INTEGER PRIMARY KEY,question_id INTEGER,point_code TEXT,
 role TEXT,status TEXT,position INTEGER DEFAULT 0,scope TEXT,evidence_source TEXT,evidence TEXT,reason TEXT,origin TEXT);
CREATE TABLE question_curriculums(id INTEGER PRIMARY KEY,question_id INTEGER,version_code TEXT,
 compulsory TEXT,chapter TEXT,knowledge TEXT);
CREATE TABLE knowledge_point_curriculums(id INTEGER PRIMARY KEY,point_code TEXT,version_code TEXT,
 compulsory TEXT,chapter TEXT,knowledge TEXT,reference_section TEXT DEFAULT '',level TEXT DEFAULT 'leaf');
CREATE TABLE question_source_labels(id INTEGER PRIMARY KEY,question_id INTEGER,book_key TEXT,label_key TEXT,original_label TEXT);
CREATE TABLE question_references(id INTEGER PRIMARY KEY,source_question_id INTEGER,target_question_id INTEGER,
 field TEXT,start INTEGER,end INTEGER,text TEXT,label_key TEXT,book_key TEXT,field_sha256 TEXT,
 prefix TEXT,suffix TEXT,resolution_state TEXT,reason TEXT);
"""

ANNOTATION_SCHEMA = """
CREATE TABLE question_annotation_states (
 question_id INTEGER PRIMARY KEY,generation INTEGER NOT NULL,course_id TEXT NOT NULL,
 source_fingerprint TEXT NOT NULL,catalog_digest TEXT NOT NULL,policy_version TEXT NOT NULL,
 state TEXT NOT NULL,review_status TEXT NOT NULL,proposal_digest TEXT NOT NULL DEFAULT '',
 annotation_digest TEXT NOT NULL,batch_id TEXT NOT NULL DEFAULT '',annotator_id TEXT NOT NULL DEFAULT '',
 reviewer_id TEXT NOT NULL DEFAULT '',review_note TEXT NOT NULL DEFAULT '',updated_at TEXT);
CREATE TABLE question_teaching_facets (
 id INTEGER PRIMARY KEY,question_id INTEGER NOT NULL,course_id TEXT NOT NULL,facet_type TEXT NOT NULL,
 content TEXT NOT NULL,evidence_source TEXT NOT NULL,evidence_quote TEXT NOT NULL,status TEXT NOT NULL,
 confidence REAL,origin TEXT NOT NULL DEFAULT '',position INTEGER NOT NULL DEFAULT 0);
"""


@pytest.fixture
def library(tmp_path):
    path = tmp_path / "题库 #1.db"
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO questions(id,content,source,answer_markdown,review,association_group_id) VALUES(?,?,?,?,?,?)", [
        (3, "证明 x_y 是函数", "讲义A", "完整答案3", "必须读取的原书错印说明", "group"),
        (9, "证明 xay 是函数", "讲义B", "完整答案9", "", "group"),
        (12, "100%概率", "题集", "", "", ""),
    ])
    db.executemany("INSERT INTO knowledge_points VALUES(?,?,?,?,?)", [
        ("p1", "判断单调性", "判断或证明函数的单调性", "local", '["函数递增"]'),
        ("p2", "解不等式", "利用单调性解不等式", "local", "[]"),
    ])
    audit = json.dumps({"trace": "x" * 100_000})
    for qid, code, role, status in ((3, "p1", "main", "confirmed"), (3, "p2", "main", "confirmed"),
                                    (9, "p1", "auxiliary", "suggested"), (12, "p2", "main", "confirmed")):
        db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,scope,evidence_source,evidence,reason,origin) VALUES(?,?,?,?,?,?,?,?,?)",
                   (qid, code, role, status, "null", '"原题"', '"逐字证据"', '"标注依据"', audit))
    db.execute("INSERT INTO question_curriculums VALUES(1,3,'B','B册','B章','B节')")
    db.execute("INSERT INTO knowledge_point_curriculums(point_code,version_code,compulsory,chapter,knowledge) VALUES('p1','B','B册','B章','B节')")
    db.commit()
    db.close()
    uploads = tmp_path / "static" / "uploads"
    uploads.mkdir(parents=True)
    return path, uploads


def reader(library, **kwargs):
    return AgentReader(library[0], uploads_dir=library[1], **kwargs)


def add_courses(path):
    """Synthetic mixed-course data, including deliberately corrupt relations."""
    courses = (("cn_hs_physics", "cn_physics_renjiao_2019", 101),
               ("ap_physics_c_mechanics", "ap_c_mechanics", 201),
               ("ap_physics_c_em", "ap_c_em", 301))
    with sqlite3.connect(path) as db:
        for table in ("questions", "knowledge_points", "question_curriculums", "knowledge_point_curriculums"):
            db.execute(f"ALTER TABLE {table} ADD COLUMN course_id TEXT DEFAULT 'cn_hs_math'")
        for course, version, qid in courses:
            code = "point:" + course
            db.execute("INSERT INTO questions(id,content,course_id,source,association_group_id,category_compulsory,"
                       "category_chapter,category_knowledge,question_type) VALUES(?,?,?,?,?,?,?,?,?)",
                       (qid, "shared term", course, course, "group", "物理册", "物理章", "物理节", course))
            db.execute("INSERT INTO knowledge_points(code,name,original_name,aliases,course_id) VALUES(?,?,?,?,?)",
                       (code, "shared concept", "original", '["shared alias"]', course))
            db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status) VALUES(?,?,?,?)",
                       (qid, code, "main", "confirmed"))
            db.execute("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge,course_id)"
                       " VALUES(?,?,?,?,?,?)", (qid, version, "物理册", "物理章", "物理节", course))
            db.execute("INSERT INTO knowledge_point_curriculums(point_code,version_code,compulsory,chapter,knowledge,course_id)"
                       " VALUES(?,?,?,?,?,?)", (code, version, "物理册", "物理章", "物理节", course))
        # These rows must not let either question ownership or point ownership escape.
        db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status) VALUES(3,?,'main','confirmed')",
                   ("point:cn_hs_physics",))
        db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status) VALUES(101,'p1','main','confirmed')")
    return courses


@pytest.mark.parametrize("course,version,qid", [
    ("cn_hs_physics", "cn_physics_renjiao_2019", 101),
    ("ap_physics_c_mechanics", "ap_c_mechanics", 201),
    ("ap_physics_c_em", "ap_c_em", 301),
])
def test_every_read_is_course_scoped(library, course, version, qid):
    add_courses(library[0])
    before = library[0].read_bytes()
    with reader(library, course_id=course, active_version_code="B") as value:
        caps = value.capabilities()
        assert caps["course_id"] == course and caps["total_questions"] == 1
        assert caps["active_version_code"] == version
        assert not any(item["value"] == "A" for item in caps["curriculum_versions"])
        assert sum(item["count"] for item in caps["question_types"]) == 1
        result = value.search(sort="asc")
        assert [item["id"] for item in result["items"]] == [qid]
        assert result["items"][0]["seq_num"] == 1
        assert result["items"][0]["knowledge_points"][0]["code"] == "point:" + course
        assert len(result["items"][0]["knowledge_points"]) == 1
        assert value.search(knowledge_query="shared alias")["total"] == 1
        assert value.search(knowledge_point_codes=["p1"])["total"] == 0
        assert value.search(compulsory="物理册", version_code=version)["total"] == 1
        assert value.search(related_to=3)["related_status"] == "not_found"
        assert value.search(related_to=qid)["total"] == 0
        assert value.association_group(3) is None
        batch = value.get_questions([3, qid])
        assert batch["missing_ids"] == [3]
        assert batch["items"][0]["course_id"] == course
        assert value.assets([3, qid])["missing_ids"] == [3]
        catalog = value.knowledge_points()
        assert [item["code"] for item in catalog["items"]] == ["point:" + course]
        assert [p["version_code"] for p in catalog["items"][0]["curriculum_paths"]] == [version]
        with pytest.raises(ValueError):
            value.search(version_code="A")
    with reader(library) as value:
        assert value.search()["total"] == 3
        assert value.get_questions([qid])["missing_ids"] == [qid]
        assert value.search(knowledge_point_codes=["point:" + course])["total"] == 0
        assert [item["code"] for item in value.knowledge_points()["items"]] == ["p1", "p2"]
    assert library[0].read_bytes() == before


def test_legacy_schema_is_math_only(library):
    with reader(library, course_id="cn_hs_physics") as value:
        assert value.capabilities()["total_questions"] == 0
        assert value.search()["items"] == []
        assert value.get_questions([3])["missing_ids"] == [3]
        assert value.assets([3])["missing_ids"] == [3]
        assert value.knowledge_points()["total"] == 0
        assert value.association_group(3) is None
        assert value.search(related_to=3)["related_status"] == "not_found"
    with pytest.raises(ValueError):
        reader(library, course_id="unknown")


def test_teaching_query_uses_saved_labels_not_stem_and_separates_evidence(library):
    with reader(library) as value:
        result = value.search(teaching_query="函数递增")
        assert {item["id"] for item in result["items"]} == {3, 9}
        item = next(item for item in result["items"] if item["id"] == 3)
        assert item["match_reasons"] == []
        assert item["teaching_match_reasons"] == [
            {"field": "knowledge_points.aliases", "query": "函数递增", "code": "p1"}]
        evidence = item["teaching_evidence"]
        assert evidence["knowledge_points"][0]["evidence"] == "逐字证据"
        assert "origin" not in evidence["knowledge_points"][0]
        assert evidence["annotation_state"] == {
            "state": "unannotated", "review_status": "pending", "generation": None,
            "stale": False, "stale_reasons": ["unannotated"],
        }
        assert value.search(teaching_query="100%概率")["items"] == []
        assert value.search(query="100%概率")["total"] == 1
        assert value.search(teaching_query="标注依据")["total"] == 3
        assert value.search(teaching_query="  ")["total"] == value.search()["total"]
        assert result["teaching_index"]["status"] == "ready"
        assert not result["teaching_index"]["annotation_states_available"]
        for bad in ("x"*501, "\x00", []):
            with pytest.raises(ValueError):
                value.search(teaching_query=bad)


def freeze_annotation(path, qid, *, manifest=(), state="reviewed", review_status="approved"):
    """Create a synthetic independently reviewed snapshot using A's pure hashes."""
    from qsmith.questions.question_annotations import (
        POLICY_VERSION, annotation_digest, catalog_digest, source_fingerprint,
    )
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        question = dict(db.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone())
        points = [dict(row) for row in db.execute("SELECT * FROM knowledge_points")]
        relations = [dict(row) for row in db.execute(
            "SELECT point_code AS code,role,status,position,scope,evidence_source,evidence,reason,origin "
            "FROM question_knowledge_points WHERE question_id=?", (qid,))]
        for point in relations:
            for key in ("scope", "evidence_source", "evidence", "reason", "origin"):
                try:
                    point[key] = json.loads(point[key])
                except (ValueError, TypeError):
                    pass
        facets = [dict(row) for row in db.execute(
            "SELECT * FROM question_teaching_facets WHERE question_id=?", (qid,))]
        db.execute("INSERT OR REPLACE INTO question_annotation_states(question_id,generation,course_id,"
                   "source_fingerprint,catalog_digest,policy_version,state,review_status,annotation_digest)"
                   " VALUES(?,1,'cn_hs_math',?,?,?,?,?,?)",
                   (qid, source_fingerprint(question, manifest), catalog_digest(points), POLICY_VERSION,
                    state, review_status, annotation_digest(relations, facets)))


@pytest.fixture
def annotated_library(library):
    with sqlite3.connect(library[0]) as db:
        db.executescript(ANNOTATION_SCHEMA)
        db.execute("INSERT INTO question_teaching_facets(question_id,course_id,facet_type,content,"
                   "evidence_source,evidence_quote,status,confidence,origin) "
                   "VALUES(3,'cn_hs_math','method','利用单调性判断','content','证明','confirmed',NULL,'reviewed_annotation')")
    freeze_annotation(library[0], 3)
    freeze_annotation(library[0], 9, state="pending", review_status="pending")
    return library


def test_annotation_facets_review_state_and_bounded_hashing(annotated_library, monkeypatch):
    with reader(annotated_library) as value:
        visited = []
        original = value._image_manifest
        def tracked(row):
            visited.append(row["id"])
            return original(row)
        monkeypatch.setattr(value, "_image_manifest", tracked)
        page = value.search(teaching_query="判断", profile="teaching", page_size=1)
        assert page["total"] == 2 and page["next_page"] == 2
        assert [item["id"] for item in page["items"]] == [3]
        assert visited == [3]
        evidence = page["items"][0]["teaching_evidence"]
        assert evidence["annotation_state"]["stale"] is False
        assert evidence["annotation_state"]["review_status"] == "approved"
        assert evidence["facets"][0]["facet_type"] == "method"
        assert evidence["facets"][0]["confidence"] is None
        assert "origin" not in evidence["facets"][0]
        assert value.search(teaching_query="利用单调性判断")["total"] == 1
        second = value.search(teaching_query="判断", page=2, page_size=1)["items"][0]
        assert second["teaching_evidence"]["annotation_state"]["state"] == "pending"
        assert value.get_questions([3], profile="evidence")["items"][0]["teaching_evidence"]["facets"][0]["origin"] == "reviewed_annotation"


@pytest.mark.parametrize("field,value", [
    ("content", "题干手改"), ("answer_markdown", "答案手改"), ("review", "评析手改"),
    ("tikz_code", "draw(1,1)--(2,2);"),
    ("content_tikz_assets", '[{"tikz_code":"new drawing"}]'),
])
def test_source_changes_are_stale_without_writing(annotated_library, field, value):
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute(f"UPDATE questions SET {field}=? WHERE id=3", (value,))
    before = annotated_library[0].read_bytes()
    with reader(annotated_library) as value:
        state = value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]
        assert state["stale"] and "source_changed" in state["stale_reasons"]
        assert state["review_status"] == "approved"  # Review and freshness are independent.
    assert annotated_library[0].read_bytes() == before


@pytest.mark.parametrize("sql,reason", [
    ("UPDATE question_teaching_facets SET content='人工编辑' WHERE question_id=3", "annotation_changed"),
    ("UPDATE question_knowledge_points SET role='auxiliary' WHERE question_id=3", "annotation_changed"),
    ("UPDATE knowledge_points SET name='目录编辑' WHERE code='p1'", "catalog_changed"),
    ("UPDATE question_annotation_states SET policy_version='old' WHERE question_id=3", "policy_changed"),
    ("UPDATE question_annotation_states SET state='stale' WHERE question_id=3", "state_stale"),
    ("UPDATE question_annotation_states SET state='needs_evidence',review_status='pending' WHERE question_id=3", "needs_evidence"),
])
def test_annotation_catalog_and_policy_changes_are_explicit(annotated_library, sql, reason):
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute(sql)
    with reader(annotated_library) as value:
        state = value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]
        assert state["stale"] and reason in state["stale_reasons"]


def test_actual_image_bytes_change_or_missing_invalidates_annotation(annotated_library):
    path = annotated_library[1] / "evidence.png"
    Image.new("RGB", (3, 3), "red").save(path)
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=3",
                   (json.dumps(["/static/uploads/evidence.png"]),))
    manifest = [{"path": "static/uploads/evidence.png", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]
    freeze_annotation(annotated_library[0], 3, manifest=manifest)
    with reader(annotated_library) as value:
        assert not value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]["stale"]
    Image.new("RGB", (3, 3), "blue").save(path)
    with reader(annotated_library) as value:
        assert "source_changed" in value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]["stale_reasons"]


def test_manifest_canonicalization_missing_assets_and_no_restoration(annotated_library, monkeypatch):
    from qsmith.storage import asset_lifecycle
    monkeypatch.setattr(asset_lifecycle, "restore_asset", lambda *a, **k: pytest.fail("must not restore"))
    path = annotated_library[1] / "canonical.png"
    Image.new("RGB", (2, 2), "red").save(path)
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=3",
                   (json.dumps(["canonical.png", "/static/uploads/canonical.png"]),))
    freeze_annotation(annotated_library[0], 3, manifest=[
        {"path": "static/uploads/canonical.png", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
    ])
    with reader(annotated_library) as value:
        assert not value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]["stale"]
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=3",
                   (json.dumps(["/static/uploads/unavailable.png"]),))
    freeze_annotation(annotated_library[0], 3, state="needs_evidence", review_status="pending",
                      manifest=[{"path": "static/uploads/unavailable.png", "sha256": "missing"}])
    with reader(annotated_library) as value:
        state = value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]
        assert state["state"] == "needs_evidence" and state["review_status"] == "pending"
        assert set(state["stale_reasons"]) == {"needs_evidence", "source_unavailable"}
    assert not (annotated_library[1] / "unavailable.png").exists()


def test_foreign_reference_target_and_facets_do_not_escape_course(library):
    add_courses(library[0])
    text = "前文例1.1后文"
    with sqlite3.connect(library[0]) as db:
        db.executescript(ANNOTATION_SCHEMA)
        db.execute("UPDATE questions SET review=? WHERE id=3", (text,))
        db.execute("INSERT INTO question_references VALUES(1,3,101,'review',2,6,'例1.1','1.1','书',?,'前文','后文','resolved','')",
                   (hashlib.sha256(text.encode()).hexdigest(),))
        db.execute("INSERT INTO question_teaching_facets(question_id,course_id,facet_type,content,evidence_source,"
                   "evidence_quote,status,confidence,origin) VALUES(3,'cn_hs_physics','method','foreign secret',"
                   "'inferred','','suggested',NULL,'')")
    with reader(library) as value:
        item = value.get_questions([3])["items"][0]
        assert item["question_references"][0]["target_question_id"] is None
        assert item["question_references"][0]["seq_num"] is None
        assert item["teaching_evidence"]["facets"] == []
        assert value.search(teaching_query="foreign secret")["total"] == 0
    with reader(library, course_id="cn_hs_physics") as value:
        assert value.search(teaching_query="foreign secret")["total"] == 0


def test_fresh_approved_first_within_page_does_not_drop_stale(annotated_library):
    freeze_annotation(annotated_library[0], 9)
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET answer_markdown='edited' WHERE id=9")
    with reader(annotated_library) as value:
        page = value.search(teaching_query="判断", page_size=20, sort="desc")
        assert page["total"] == 2
        assert [item["id"] for item in page["items"]] == [3, 9]
        assert page["items"][1]["teaching_evidence"]["annotation_state"]["stale"]
        assert page["teaching_order"] == "relevance_then_saved_review_then_page_freshness"


def test_empty_catalog_and_unavailable_are_explicit(library):
    with sqlite3.connect(library[0]) as db:
        db.execute("DELETE FROM knowledge_points")
    with reader(library) as value:
        assert value.search(teaching_query="目标")["teaching_index"]["status"] == "empty_catalog"
    with sqlite3.connect(library[0]) as db:
        db.execute("DROP TABLE knowledge_points")
    with reader(library) as value:
        result = value.search(teaching_query="目标")
        assert result["total"] == 0
        assert result["teaching_index"]["status"] == "unavailable"


@pytest.fixture
def physics_teaching_library(library):
    add_courses(library[0])
    with sqlite3.connect(library[0]) as db:
        db.executescript(ANNOTATION_SCHEMA)
        points = [
            ("spring", "理想弹簧与绳的瞬时变化", ["剪绳瞬间", "弹簧瞬时弹力", "约束突变"]),
            ("newton", "同一对象的合力与加速度分量", ["牛顿第二定律", "动力学分量方程"]),
            ("friction", "根据相对滑动或趋势判断摩擦方向", ["相对运动趋势", "摩擦方向"]),
        ]
        for code, name, aliases in points:
            db.execute("INSERT INTO knowledge_points(code,name,original_name,source,aliases,course_id) VALUES(?,?,?,?,?,?)",
                       (code, name, name, "synthetic", json.dumps(aliases), "cn_hs_physics"))
        db.execute("UPDATE questions SET content='剪断细绳后弹簧弹力不变，求物体瞬时加速度' WHERE id=101")
        for qid, content in ((102, "静止弹簧伸长求弹力"), (103, "地面物体静摩擦方向"),
                             (104, "传送带物体静摩擦方向"),
                             (105, "剪断细绳后弹簧弹力不变求瞬时加速度但尚无标注")):
            db.execute("INSERT INTO questions(id,content,course_id) VALUES(?,?,'cn_hs_physics')", (qid, content))
        for qid, code in ((101, "spring"), (101, "newton"), (103, "friction"), (104, "friction")):
            db.execute("INSERT INTO question_knowledge_points(question_id,point_code,role,status,scope,evidence_source,evidence,reason,origin)"
                       " VALUES(?,?,'main','suggested','null','\"content\"','\"原题依据\"','\"直接目标\"','null')", (qid, code))
        facets = [
            (101, "core", "理想弹簧弹力不变"),
            (101, "condition", "剪断细绳，约束改变"),
            (101, "method", "用牛顿第二定律求瞬时加速度"),
            (102, "core", "胡克定律计算弹簧弹力"),
            (103, "core", "静摩擦方向判定"),
            (104, "pitfall", "静摩擦方向判定"),
        ]
        for qid, kind, content in facets:
            db.execute("INSERT INTO question_teaching_facets(question_id,course_id,facet_type,content,evidence_source,"
                       "evidence_quote,status,confidence,origin) VALUES(?,'cn_hs_physics',?,?,'inferred','','suggested',NULL,'')",
                       (qid, kind, content))
        # A foreign-course exact match cannot satisfy either query planning or recall.
        db.execute("INSERT INTO question_teaching_facets(question_id,course_id,facet_type,content,evidence_source,"
                   "evidence_quote,status,confidence,origin) VALUES(201,'ap_physics_c_mechanics','core',"
                   "'剪断细绳后弹簧弹力不变求瞬时加速度','inferred','','suggested',NULL,'')")
    return library


@pytest.mark.parametrize("query", [
    "剪断细绳后弹簧弹力不变求瞬时加速度",
    "找剪断细绳后弹簧弹力不变求瞬时加速度的题",
    "请找剪绳瞬间，用牛顿第二定律求加速度的题",
    "我想练约束突变以及瞬时加速度相关题目",
])
def test_natural_physics_goal_uses_saved_phrases_and_aliases(physics_teaching_library, query):
    with reader(physics_teaching_library, course_id="cn_hs_physics") as value:
        result = value.search(teaching_query=query, profile="teaching")
        assert [item["id"] for item in result["items"]] == [101]
        plan = result["teaching_query_plan"]
        assert plan["status"] == "recognized" and plan["semantic_inference"] is False
        assert plan["terms"] and plan["combination"] in {"all_terms", "matched_topics_any"}
        assert result["items"][0]["teaching_evidence"]["facets"]
        # Ranking must not contaminate persisted revision identity.
        assert result["items"][0]["revision_sha256"] == value.get_questions([101])["items"][0]["revision_sha256"]


@pytest.mark.parametrize("query", [
    "练静摩擦方向，不要传送带",
    "想练静摩擦方向，不要传送带",
    "请找摩擦方向判断的题，不涉及传送带",
])
def test_natural_goal_excludes_context_without_losing_saved_evidence(physics_teaching_library, query):
    with reader(physics_teaching_library, course_id="cn_hs_physics") as value:
        result = value.search(teaching_query=query)
        assert [item["id"] for item in result["items"]] == [103]
        assert result["teaching_query_plan"]["excluded_terms"] == ["传送带"]


def test_natural_goal_ranks_core_above_pitfall_and_reports_noise(physics_teaching_library):
    with reader(physics_teaching_library, course_id="cn_hs_physics") as value:
        result = value.search(teaching_query="静摩擦方向", sort="id_desc")
        assert [item["id"] for item in result["items"]] == [103, 104]
        assert result["items"][0]["teaching_relevance"] > result["items"][1]["teaching_relevance"]
        for query in ("请帮我找一些相关的题", "火星烹饪芝士蛋糕"):
            result = value.search(teaching_query=query)
            assert result["items"] == [] and result["teaching_query_plan"]["status"] == "no_recognized_terms"
        unknown = value.search(teaching_query="摩擦方向，火星烹饪芝士蛋糕")
        assert unknown["teaching_query_plan"]["unrecognized_terms"] == ["火星烹饪芝士蛋糕"]
        assert unknown["total"] == 2


def test_teacher_sentence_resolves_shared_topic_alias(physics_teaching_library):
    with sqlite3.connect(physics_teaching_library[0]) as db:
        db.execute(
            "INSERT INTO questions(id,content,course_id,tags) VALUES(106,?,'cn_hs_physics',?)",
            ("斜面对小球的支持力和绳的拉力缓慢变化", "动态平衡 相似三角形法"),
        )
    with reader(physics_teaching_library, course_id="cn_hs_physics") as value:
        result = value.search(
            teaching_query="我讲完动态平衡的相似三角形法要练习题",
            profile="teaching",
        )
        assert [item["id"] for item in result["items"]] == [106]
        plan = result["teaching_query_plan"]
        assert plan["strategy"] == "topic_catalog_alias"
        assert plan["terms"] == ["动态平衡"]
        assert plan["combination"] == "matched_topics_any"
        assert plan["semantic_inference"] is False
        direct = value.search(teaching_query="动态平衡", profile="teaching")
        assert [item["id"] for item in direct["items"]] == [106]
        assert direct["teaching_query_plan"]["combination"] == "matched_topics_any"


def test_image_hash_budget_and_value_error_are_isolated(annotated_library, monkeypatch):
    from qsmith.questions import agent_reads
    path = annotated_library[1] / "large.png"
    path.write_bytes(b"12345")
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=3", (json.dumps(["large.png"]),))
    monkeypatch.setattr(agent_reads, "MAX_IMAGE_HASH_BYTES", 4)
    with reader(annotated_library) as value:
        assert "source_unavailable" in value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]["stale_reasons"]
    from qsmith.storage import tiered_storage
    monkeypatch.setattr(tiered_storage, "readable_path", lambda *args: (_ for _ in ()).throw(ValueError("invalid")))
    with reader(annotated_library) as value:
        assert "source_unavailable" in value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]["stale_reasons"]


def test_image_hash_total_budget_is_per_question_and_isolated(annotated_library, monkeypatch):
    from qsmith.questions import agent_reads
    paths = []
    for index in range(3):
        path = annotated_library[1] / f"small-{index}.png"
        path.write_bytes(b"123")
        paths.append(path.name)
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("UPDATE questions SET image_paths=? WHERE id=3", (json.dumps(paths),))
    monkeypatch.setattr(agent_reads, "MAX_IMAGE_HASH_BYTES", 5)
    monkeypatch.setattr(agent_reads, "MAX_IMAGE_HASH_BYTES_TOTAL", 7)
    with reader(annotated_library) as value:
        state = value.get_questions([3])["items"][0]["teaching_evidence"]["annotation_state"]
        assert "source_unavailable" in state["stale_reasons"]


def test_reviewed_empty_annotations_are_distinct_from_unannotated(annotated_library):
    with sqlite3.connect(annotated_library[0]) as db:
        db.execute("DELETE FROM question_knowledge_points WHERE question_id=12")
    freeze_annotation(annotated_library[0], 12)
    with reader(annotated_library) as value:
        evidence = value.get_questions([12])["items"][0]["teaching_evidence"]
        assert evidence["knowledge_points"] == evidence["facets"] == []
        assert evidence["annotation_state"]["state"] == "reviewed"
        assert evidence["annotation_state"]["review_status"] == "approved"
        assert evidence["annotation_state"]["stale"] is False


def test_module_import_does_not_load_database_or_create_persistent_files(tmp_path):
    root = Path(__file__).resolve().parents[1]
    code = "import sys;sys.path.insert(0,sys.argv[1]);import qsmith.questions.agent_reads;assert 'qsmith.storage.database' not in sys.modules"
    result = subprocess.run([sys.executable, "-B", "-c", code, str(root)], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == []
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError), AgentReader(missing):
        pass
    assert not missing.exists()


def test_read_only_and_real_snapshot(library):
    db = sqlite3.connect(library[0])
    db.execute("PRAGMA journal_mode=WAL")
    with reader(library) as value:
        assert value.capabilities()["total_questions"] == 3
        with pytest.raises(sqlite3.OperationalError):
            value.connection.execute("UPDATE questions SET content='bad'")
        db.execute("INSERT INTO questions(id,content) VALUES(99,'并发新增')")
        db.commit()
        assert value.capabilities()["total_questions"] == 3
        assert value.get_questions([99])["missing_ids"] == [99]
    with reader(library) as value:
        assert value.capabilities()["total_questions"] == 4
        assert value.get_questions([3])["items"][0]["content"] == "证明 x_y 是函数"
    db.close()


def test_literal_search_and_pagination(library):
    before = hashlib.sha256(library[0].read_bytes()).hexdigest()
    with reader(library) as value:
        assert [q["id"] for q in value.search(query="x_y")["items"]] == [3]
        assert [q["id"] for q in value.search(query="100%")["items"]] == [12]
        page = value.search(page_size=1, sort="id_asc")
        assert page["total"] == 3 and len(page["items"]) == 1
        assert page["next_page"] == 2 and page["truncated"]
        assert page["items"][0]["id"] == 3
        assert value.search(page=20, page_size=1)["items"] == []
        assert value.search(source="讲义A")["total"] == 1
    assert hashlib.sha256(library[0].read_bytes()).hexdigest() == before


def test_knowledge_name_original_alias_and_any_all_roles(library):
    with reader(library) as value:
        for query in ("判断单调性", "判断或证明", "函数递增", "#p1"):
            points = value.knowledge_points(query=query)
            assert points["total"] == 1 and points["items"][0]["code"] == "p1"
        results = value.search(knowledge_query="函数递增")
        assert [item["id"] for item in results["items"]] == [3]
        assert results["resolved_knowledge_points"] == [{"code": "p1", "name": "判断单调性"}]
        assert results["items"][0]["match_reasons"][0]["code"] == "p1"
        assert value.search(knowledge_point_codes=["p1"], knowledge_point_role="all")["total"] == 2
        assert value.search(knowledge_point_codes=["p1"], knowledge_point_role="all", knowledge_point_status="confirmed")["total"] == 1
        assert value.search(knowledge_point_codes=["p1", "p2"])["total"] == 2
        assert value.search(knowledge_point_codes=["p1", "p2"], knowledge_point_mode="all")["total"] == 1
        assert value.search(knowledge_query="没有这个知识点")["total"] == 0


def test_shipped_source_code_aliases_resolve_to_the_existing_identity(library):
    db = sqlite3.connect(library[0])
    db.execute("UPDATE knowledge_points SET code='1228' WHERE code='p1'")
    db.execute("UPDATE question_knowledge_points SET point_code='1228' WHERE point_code='p1'")
    db.commit()
    db.close()
    with reader(library) as value:
        assert value.knowledge_points(query="#1229")["items"][0]["code"] == "1228"
        page = value.search(knowledge_point_codes=["1229"])
        assert [item["id"] for item in page["items"]] == [3]
        assert page["items"][0]["match_reasons"][0]["code"] == "1228"
        assert value.search(knowledge_query="#1229")["resolved_knowledge_points"][0]["code"] == "1228"


@pytest.mark.parametrize("code", ["", " ", "\t\n", None, False, 0, 1136])
def test_invalid_explicit_point_code_never_broadens_the_query(library, code):
    with reader(library) as value:
        with pytest.raises(ValueError, match="知识点编码必须是非空文本"):
            value.search(knowledge_point_codes=[code])
        with pytest.raises(ValueError, match="知识点编码必须是非空文本"):
            value.search(knowledge_point_codes=["p1", code])
        assert value.search(knowledge_point_codes=None)["total"] == 3


def test_explicit_curriculum_read_does_not_switch_active_version(library):
    with reader(library, active_version_code="A") as value:
        assert value.search(compulsory="B册")["total"] == 0
        result = value.search(compulsory="B册", version_code="B", profile="teaching")
        assert result["total"] == 1 and result["active_version_code"] == "A"
        assert result["items"][0]["category_compulsory"] == "B册"
        assert value.get_questions([9], version_code="B")["items"][0]["curriculum_mapping_found"] is False
        assert value.knowledge_points(version_code="B", compulsory="B册")["total"] == 1


def test_profiles_preserve_selected_question_and_hide_large_evidence(library):
    with reader(library) as value:
        statements = []
        value.connection.set_trace_callback(statements.append)
        candidate = value.get_questions([3], profile="candidate")["items"][0]
        assert "content" not in candidate and "answer_markdown" not in candidate and "review" not in candidate
        assert candidate["has_review"] and candidate["has_answer"]
        assert candidate["quality"]["answer_verification"] == "unknown"
        assert not any("r.origin" in query for query in statements)
        teaching = value.get_questions([3], include_answers=False)["items"][0]
        assert teaching["content"] == "证明 x_y 是函数"
        assert teaching["review"] == "必须读取的原书错印说明"
        assert "answer_markdown" not in teaching
        assert "origin" not in teaching["knowledge_points"][0]
        full = value.get_questions([3], profile="evidence")["items"][0]
        assert full["answer_markdown"] == "完整答案3"
        assert full["knowledge_points"][0]["origin"] == {"trace": "x" * 100_000}
        assert len(json.dumps(teaching)) < 10_000 < len(json.dumps(full))
        assert teaching["revision_sha256"] == full["revision_sha256"]


def test_batch_missing_validation_and_related_status(library):
    with reader(library) as value:
        result = value.get_questions([9, 999, 3])
        assert [item["id"] for item in result["items"]] == [9, 3]
        assert result["requested_ids"] == [9, 999, 3] and result["missing_ids"] == [999]
        for ids in ([], [True], [0], ["3"], [3, 3], list(range(1, 102))):
            with pytest.raises(ValueError):
                value.get_questions(ids)
        assert value.association_group(3) == "group"
        assert value.search(related_to=3)["items"][0]["id"] == 9
        assert value.search(related_to=12)["related_status"] == "no_group"
        assert value.search(related_to=999)["related_status"] == "not_found"


def test_batched_read_preserves_relations_and_skips_unneeded_queries(library):
    with sqlite3.connect(library[0]) as db:
        db.executescript("""
            CREATE TABLE question_sub_knowledge(id INTEGER PRIMARY KEY, curriculum_id INTEGER,
              compulsory TEXT, chapter TEXT, knowledge TEXT, position INTEGER);
            INSERT INTO question_curriculums VALUES(2,9,'B','B册','B章','另一节');
            INSERT INTO question_sub_knowledge VALUES(1,1,'B册','B章','第二小节',2);
            INSERT INTO question_sub_knowledge VALUES(2,1,'B册','B章','第一小节',1);
            INSERT INTO question_sub_knowledge VALUES(3,2,'B册','B章','另一题小节',1);
            INSERT INTO question_source_labels VALUES(1,3,'书一','1','例1');
            INSERT INTO question_source_labels VALUES(2,9,'书二','2','例2');
        """)
    with reader(library, active_version_code="A") as value:
        statements = []
        value.connection.set_trace_callback(statements.append)
        candidate = value.search(page_size=2, include_seq_num=False)
        assert all("seq_num" not in item for item in candidate["items"])
        assert not any("SELECT id FROM questions ORDER BY" in sql or "question_curriculums" in sql
                       for sql in statements)
        assert sum("question_knowledge_points" in sql for sql in statements) == 1

        statements.clear()
        batch = value.get_questions([9, 999, 3], profile="evidence", version_code="B",
                                    include_seq_num=False)
        assert batch["missing_ids"] == [999]
        assert [item["id"] for item in batch["items"]] == [9, 3]
        assert [item["category_knowledge"] for item in batch["items"]] == ["另一节", "B节"]
        assert [[point["code"] for point in item["knowledge_points"]] for item in batch["items"]] == [
            ["p1"], ["p1", "p2"],
        ]
        assert [[label["original_label"] for label in item["source_labels"]] for item in batch["items"]] == [
            ["例2"], ["例1"],
        ]
        assert [[child["knowledge"] for child in item["curriculum_mappings"][0]["sub_knowledge"]]
                for item in batch["items"]] == [["另一题小节"], ["第一小节", "第二小节"]]
        for table in ("question_knowledge_points", "question_sub_knowledge",
                      "question_references", "question_source_labels"):
            assert sum(table in sql for sql in statements) == 1
        assert not any("SELECT id FROM questions ORDER BY" in sql for sql in statements)


def test_observed_enums_and_display_identity(library):
    db = sqlite3.connect(library[0])
    db.execute("UPDATE questions SET difficulty='custom',question_type='custom_type',display_order=1 WHERE id=12")
    db.execute("UPDATE questions SET display_order=2 WHERE id=3")
    db.commit()
    db.close()
    with reader(library) as value:
        capabilities = value.capabilities()
        assert any(item["value"] == "custom" and item["count"] == 1 for item in capabilities["difficulties"])
        assert any(item["value"] == "custom_type" for item in capabilities["question_types"])
        items = value.search(sort="asc")["items"]
        assert [item["id"] for item in items] == [12, 3, 9]
        assert [item["seq_num"] for item in items] == [1, 2, 3]
        assert value.search(difficulty="custom")["total"] == 1


def test_assets_roles_missing_reference_and_no_restoration(library, monkeypatch):
    from qsmith.storage import asset_lifecycle
    monkeypatch.setattr(asset_lifecycle, "restore_asset", lambda *a, **k: pytest.fail("read must never restore images"))
    for name in ("stem.png", "answer.png", "review.png", "reference.png", "legacy.png"):
        Image.new("RGB", (37, 19), "white").save(library[1] / name)
    db = sqlite3.connect(library[0])
    db.execute("UPDATE questions SET content=?,answer_markdown=?,review=?,image_paths=?,tikz_reference_image_path=? WHERE id=3", (
        "![题图](/static/uploads/stem.png) `![不是图](/static/uploads/code.png)`",
        "![解答图](/static/uploads/answer.png)", "![评析图](/static/uploads/review.png)",
        json.dumps(["/static/uploads/legacy.png", "/static/uploads/missing.png"]), "/static/uploads/reference.png",
    ))
    db.commit()
    db.close()
    with reader(library) as value:
        assets = value.assets([3])["items"][0]["assets"]
        by_name = {item["url"].rsplit("/", 1)[-1]: item for item in assets}
        assert "code.png" not in by_name
        for name, role in (("stem.png", "content"), ("answer.png", "answer"), ("review.png", "review"),
                           ("reference.png", "reference"), ("legacy.png", "content")):
            assert by_name[name]["roles"] == [role]
            assert by_name[name]["exists"] and by_name[name]["status"] == "available"
            assert (by_name[name]["width"], by_name[name]["height"]) == (37, 19)
            assert "local_path" not in by_name[name]
        assert by_name["missing.png"]["status"] == "missing"
        assert not (library[1] / "missing.png").exists()
    with reader(library, include_local_paths=True) as value:
        assert value.assets([3])["items"][0]["assets"][0]["local_path"] == str(library[1] / "stem.png")


def test_assets_reject_external_traversal_and_symlinks(library, tmp_path):
    outside = tmp_path / "outside.png"
    Image.new("RGB", (3, 3)).save(outside)
    referenced = [str(outside), "/static/uploads/../outside.png", "https://example.com/x.png"]
    try:
        (library[1] / "link.png").symlink_to(outside)
    except (OSError, NotImplementedError):
        # This Windows account cannot create symlinks; the same case runs in
        # the WSL/Linux suite. Do not assert a missing-file status as a
        # symlink rejection result.
        pass
    else:
        referenced.append("/static/uploads/link.png")
    db = sqlite3.connect(library[0])
    db.execute("UPDATE questions SET image_paths=? WHERE id=3", (json.dumps(referenced),))
    db.commit()
    db.close()
    with reader(library) as value:
        assets = value.assets([3])["items"][0]["assets"]
        assert all(item["status"] == "invalid_reference" and item["url"] is None for item in assets)
        assert str(outside) not in json.dumps(assets)


def test_reference_status_is_checked_against_same_snapshot(library):
    text = "前文例1.1后文"
    start, end = 2, 6
    db = sqlite3.connect(library[0])
    db.execute("UPDATE questions SET review=? WHERE id=3", (text,))
    db.execute("INSERT INTO question_references VALUES(1,3,9,'review',?,?,'例1.1','1.1','书',?,'前文','后文','resolved','')",
               (start, end, hashlib.sha256(text.encode()).hexdigest()))
    db.commit()
    db.close()
    with reader(library) as value:
        without_seq = value.get_questions([3], include_seq_num=False)["items"][0]
        assert "seq_num" not in without_seq
        assert without_seq["question_references"][0]["status"] == "resolved"
        assert without_seq["question_references"][0]["target_question_id"] == 9
        assert "seq_num" not in without_seq["question_references"][0]
        reference = value.get_questions([3])["items"][0]["question_references"][0]
        assert reference["status"] == "resolved" and reference["seq_num"] == 2
    db = sqlite3.connect(library[0])
    db.execute("UPDATE questions SET review='题文已改' WHERE id=3")
    db.commit()
    db.close()
    with reader(library) as value:
        assert value.get_questions([3])["items"][0]["question_references"][0]["status"] == "stale"
    with sqlite3.connect(library[0]) as db:
        db.execute("UPDATE questions SET review=? WHERE id=3", (text,))
        db.execute("DELETE FROM questions WHERE id=9")
    with reader(library) as value:
        reference = value.get_questions([3], include_seq_num=False)["items"][0]["question_references"][0]
        assert reference["status"] == "target_deleted"
        assert "seq_num" not in reference


@pytest.mark.parametrize("kwargs", [{"page_size": 101}, {"page": 0}, {"profile": "bad"},
                                     {"knowledge_point_codes": "p1"}, {"knowledge_point_mode": "bad"}])
def test_search_rejects_invalid_contract(library, kwargs):
    with reader(library) as value, pytest.raises(ValueError):
        value.search(**kwargs)


def test_blueprint_recall_samples_each_type_tier_and_both_id_ends():
    value = object.__new__(AgentReader)
    value.course_id = "cn_hs_math"
    value._version = lambda version_code: "rja"
    calls = []

    def card(qid, qtype, tier):
        return {
            "id": qid, "question_type": qtype,
            "complexity": {"tier": tier}, "roles": [], "topics": [],
            "main_points": [], "aux_points": [],
            "structure": {"content_key": f"stem:{qid}", "usage_count": 0},
        }

    def search(**kwargs):
        calls.append(kwargs)
        qtype = kwargs.get("qtype", "single_choice")
        tier = (kwargs.get("complexity_tiers") or ["1"])[0]
        if not kwargs.get("qtype") and not kwargs.get("complexity_tiers"):
            items = [card(900, "single_choice", 1)]
            total = 100
        else:
            type_offset = {"single_choice": 10, "multi_choice": 20,
                           "fill_in_blank": 30, "detailed_answer": 40}[qtype]
            offset = int(tier) * 100 + type_offset
            ids = [offset + 1, offset + 2]
            if kwargs.get("sort") == "asc":
                ids.reverse()
            items = [card(qid, qtype, int(tier)) for qid in ids[:kwargs["page_size"]]]
            total = 2
        return {"items": items, "total": total, "next_page": None}

    value.search = search
    result = value.assemble_candidates(
        "cn_hs_math_regular_final", candidate_limit=40,
    )
    retrieved = result["candidates"]
    assert len(retrieved) <= 40
    assert len({item["id"] for item in retrieved}) == len(retrieved)
    assert {item["question_type"] for item in retrieved} >= {
        "single_choice", "multi_choice", "fill_in_blank", "detailed_answer",
    }
    assert {item["complexity"]["tier"] for item in retrieved} >= {1, 2, 3}
    assert {call.get("sort") for call in calls if call.get("qtype")} == {"asc", "desc"}
    assert result["retrieval"]["truncated"] is True
