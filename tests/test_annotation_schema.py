"""Schema 19 backup, rollback and old-catalogue compatibility on synthetic files."""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from qsmith.storage import db_migrations
from qsmith.storage.backup import create_full_backup, restore_full_backup, verify_full_backup
from qsmith.storage.database import Base, KnowledgePoint, Question, QuestionAnnotationState, QuestionTeachingFacet


@pytest.fixture
def legacy_v18(tmp_path, monkeypatch):
    path = tmp_path / "v18.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Question(content="Original exact source", course_id="cn_hs_math"))
        db.add(KnowledgePoint(code="old", name="Old", original_name="Old", source="qsmith"))
        db.commit()
    with engine.begin() as conn:
        for table in sorted(db_migrations.ANNOTATION_TABLES):
            conn.exec_driver_sql(f"DROP TABLE {table}")
        conn.exec_driver_sql("DROP INDEX ix_knowledge_points_course_id")
        conn.exec_driver_sql("ALTER TABLE knowledge_points DROP COLUMN course_id")
        conn.exec_driver_sql("PRAGMA user_version=18")
    monkeypatch.setattr(db_migrations, "SCHEMA_SNAPSHOT_DIR", tmp_path / "snapshots")
    yield engine, path
    engine.dispose()


def test_v18_upgrade_preserves_points_source_and_has_snapshot(legacy_v18):
    engine, path = legacy_v18
    result = db_migrations.migrate_database(engine)
    assert result["from_version"] == 18 and result["to_version"] == db_migrations.LATEST_SCHEMA_VERSION
    assert Path(result["backup"]).is_file()
    assert result["added_question_annotation_states"] == 1
    assert result["added_question_teaching_facets"] == 1
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT course_id FROM knowledge_points").scalar_one() == "cn_hs_math"
        assert conn.exec_driver_sql("SELECT content FROM questions").scalar_one() == "Original exact source"
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM question_annotation_states").scalar_one() == 0
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM question_teaching_facets").scalar_one() == 0
        db_migrations._validate_annotation_schema(conn)
    assert db_migrations.migrate_database(engine)["backup"] is None
    with sqlite3.connect(result["backup"]) as snapshot:
        assert snapshot.execute("PRAGMA user_version").fetchone()[0] == 18
        assert "course_id" not in {row[1] for row in snapshot.execute("PRAGMA table_info(knowledge_points)")}


def test_v19_failure_rolls_back_ddl_and_version(legacy_v18, monkeypatch):
    engine, _ = legacy_v18
    def fail(_):
        raise RuntimeError("injected v19 validator failure")
    monkeypatch.setattr(db_migrations, "_validate_annotation_schema", fail)
    with pytest.raises(RuntimeError, match="injected"):
        db_migrations.migrate_database(engine)
    assert db_migrations.schema_version(engine) == 18
    assert not db_migrations.ANNOTATION_TABLES.intersection(inspect(engine).get_table_names())
    assert "course_id" not in {row["name"] for row in inspect(engine).get_columns("knowledge_points")}
    assert list(db_migrations.SCHEMA_SNAPSHOT_DIR.glob("*.db"))


def test_v19_validation_rejects_missing_index(legacy_v18):
    engine, _ = legacy_v18
    db_migrations.migrate_database(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP INDEX idx_teaching_facets_course_type")
    with pytest.raises(RuntimeError, match="索引"):
        db_migrations.migrate_database(engine)


def test_v18_backup_verification_before_upgrade(legacy_v18, tmp_path):
    _, path = legacy_v18
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    archive = create_full_backup(
        output_dir=tmp_path / "backups", database_path=path, uploads_dir=uploads,
        metadata_path=tmp_path / "custom_metadata.json",
    )
    assert verify_full_backup(archive)["database"]["schema_version"] == 18


def test_v19_full_backup_restore_keeps_both_annotation_tables(legacy_v18, tmp_path):
    engine, path = legacy_v18
    db_migrations.migrate_database(engine)
    with Session(engine) as db:
        question = db.query(Question).one()
        db.add(QuestionAnnotationState(
            question_id=question.id, generation=1, course_id=question.course_id,
            source_fingerprint="a" * 64, catalog_digest="b" * 64,
            policy_version="teaching-annotation-v1", annotation_digest="c" * 64,
            state="pending", review_status="pending",
        ))
        db.add(QuestionTeachingFacet(
            question_id=question.id, course_id=question.course_id, facet_type="method",
            content="Synthetic method", evidence_source="inferred", evidence_quote="",
            status="suggested", confidence=None, origin="ingestion_suggestion", position=0,
        ))
        db.commit()
    engine.dispose()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    archive = create_full_backup(
        output_dir=tmp_path / "backups", database_path=path, uploads_dir=uploads,
        metadata_path=tmp_path / "custom_metadata.json",
    )
    manifest = verify_full_backup(archive)
    assert manifest["database"]["row_counts"]["question_annotation_states"] == 1
    assert manifest["database"]["row_counts"]["question_teaching_facets"] == 1
    target = tmp_path / "restored.db"
    restore_full_backup(
        archive, database_path=target, uploads_dir=tmp_path / "restored_uploads",
        metadata_path=tmp_path / "restored_metadata.json",
        safety_backup_dir=tmp_path / "safety", runtime_lock_path=tmp_path / "runtime.lock",
    )
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT state FROM question_annotation_states").fetchone()[0] == "pending"
        assert db.execute("SELECT content FROM question_teaching_facets").fetchone()[0] == "Synthetic method"


@pytest.mark.parametrize("field,value", [
    ("facet_type", "bogus"),
    ("confidence", 1.5),
    ("position", -1),
])
def test_teaching_facet_check_constraints_reject_invalid_values(tmp_path, field, value):
    path = tmp_path / "facets.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        question = Question(content="Synthetic question", course_id="cn_hs_math")
        db.add(question)
        db.commit()
        question_id = question.id
    engine.dispose()

    insert = {
        "question_id": question_id,
        "course_id": "cn_hs_math",
        "facet_type": "method",
        "content": "Synthetic method",
        "evidence_source": "inferred",
        "evidence_quote": "",
        "status": "suggested",
        "confidence": None,
        "origin": "teacher",
        "position": 0,
    }
    insert[field] = value
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO question_teaching_facets "
                "(question_id, course_id, facet_type, content, evidence_source, "
                "evidence_quote, status, confidence, origin, position) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    insert["question_id"], insert["course_id"], insert["facet_type"],
                    insert["content"], insert["evidence_source"], insert["evidence_quote"],
                    insert["status"], insert["confidence"], insert["origin"], insert["position"],
                ),
            )
    finally:
        connection.close()
