"""Schema v20 migration, rollback, backup/restore, and v1 share ZIP compatibility."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from qsmith.exchange.library_transfer import export_library_zip, import_library_zip, prepare_library_import
from qsmith.questions.derived_profile import sync_question_derived_profile
from qsmith.storage import db_migrations
from qsmith.storage.backup import create_full_backup, restore_full_backup, verify_full_backup
from qsmith.storage.database import Base, KnowledgePoint, Question


@pytest.fixture
def legacy_v19(tmp_path, monkeypatch):
    path = tmp_path / "v19.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Question(
            content="已知函数 $f(x)=e^x-ax$ 恒成立。",
            course_id="cn_hs_math",
            difficulty="normal",
            source="2025·湖南长郡中学高一上期末·第8题",
        ))
        db.add(KnowledgePoint(code="1857", name="利用导数研究恒成立与存在性问题", original_name="利用导数研究恒成立与存在性问题", source="zhixue"))
        db.commit()
    with engine.begin() as conn:
        for table in sorted(db_migrations.DERIVED_PROFILE_TABLES):
            conn.exec_driver_sql(f"DROP TABLE {table}")
        conn.exec_driver_sql("DROP INDEX ix_questions_complexity_tier")
        # Rebuild questions without the v20 columns and CHECK constraint
        # (SQLite rejects DROP COLUMN while a table CHECK references it).
        q_sql = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='questions'"
        ).scalar_one()
        legacy_cols = [
            "id", "display_order", "subject", "course_id", "content", "question_type",
            "category_compulsory", "category_chapter", "category_knowledge", "difficulty",
            "source", "exam_type", "answer_markdown", "review", "association_group_id",
            "image_paths", "tikz_code", "tikz_reference_image_path", "content_tikz_assets",
            "answer_tikz_assets", "figure_align", "figure_align_custom", "figure_size",
            "image_layouts", "tags", "usage_count", "created_at",
        ]
        cols_csv = ", ".join(legacy_cols)
        idx_sqls = [
            row[0] for row in conn.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='questions' AND sql IS NOT NULL"
            ).fetchall()
            if "complexity_tier" not in row[0] and "solution_style" not in row[0]
        ]
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql(f"CREATE TABLE questions_v19 AS SELECT {cols_csv} FROM questions")
        conn.exec_driver_sql("DROP TABLE questions")
        # Recreate minimal valid v19 DDL without complexity columns.
        conn.exec_driver_sql("""
            CREATE TABLE questions (
                id INTEGER NOT NULL PRIMARY KEY,
                display_order INTEGER CHECK(display_order IS NULL OR display_order > 0),
                subject VARCHAR(20) NOT NULL DEFAULT 'math',
                course_id VARCHAR(64) NOT NULL DEFAULT 'cn_hs_math',
                content TEXT NOT NULL,
                question_type VARCHAR(50),
                category_compulsory VARCHAR(100),
                category_chapter VARCHAR(100),
                category_knowledge VARCHAR(100),
                difficulty VARCHAR(50),
                source VARCHAR(200),
                exam_type VARCHAR(20) NOT NULL DEFAULT 'unknown',
                answer_markdown TEXT,
                review TEXT,
                association_group_id VARCHAR(100),
                image_paths TEXT,
                tikz_code TEXT,
                tikz_reference_image_path TEXT,
                content_tikz_assets TEXT,
                answer_tikz_assets TEXT,
                figure_align VARCHAR(50),
                figure_align_custom BOOLEAN NOT NULL DEFAULT 0,
                figure_size VARCHAR(20) NOT NULL DEFAULT 'auto',
                image_layouts TEXT NOT NULL DEFAULT '{}',
                tags TEXT,
                usage_count INTEGER,
                created_at DATETIME
            )
        """)
        conn.exec_driver_sql(f"INSERT INTO questions ({cols_csv}) SELECT {cols_csv} FROM questions_v19")
        conn.exec_driver_sql("DROP TABLE questions_v19")
        for idx_sql in idx_sqls:
            conn.exec_driver_sql(idx_sql)
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("PRAGMA user_version=19")
    monkeypatch.setattr(db_migrations, "SCHEMA_SNAPSHOT_DIR", tmp_path / "snapshots")
    yield engine, path
    engine.dispose()


def test_v19_to_v20_upgrade_preserves_data_and_validates(legacy_v19):
    engine, _ = legacy_v19
    result = db_migrations.migrate_database(engine)
    assert result["from_version"] == 19 and result["to_version"] == db_migrations.LATEST_SCHEMA_VERSION
    assert Path(result["backup"]).is_file()
    assert result["added_question_derived_profile"] == 1
    assert result["added_question_derived_topics"] == 1
    with engine.connect() as conn:
        db_migrations._validate_profile_schema_v20(conn)
        assert conn.exec_driver_sql("SELECT source FROM questions").scalar_one() == "2025·湖南长郡中学高一上期末·第8题"
        assert conn.exec_driver_sql("SELECT complexity_source FROM questions").scalar_one() == "unknown"
    assert db_migrations.migrate_database(engine)["backup"] is None


def test_v20_failure_rolls_back_cleanly(legacy_v19, monkeypatch):
    engine, _ = legacy_v19

    def boom(_conn):
        raise RuntimeError("injected v20 failure")

    monkeypatch.setattr(db_migrations, "_validate_profile_schema_v20", boom)
    with pytest.raises(RuntimeError, match="injected"):
        db_migrations.migrate_database(engine)
    assert db_migrations.schema_version(engine) == 19
    assert not db_migrations.DERIVED_PROFILE_TABLES.intersection(inspect(engine).get_table_names())
    assert "complexity_tier" not in {c["name"] for c in inspect(engine).get_columns("questions")}


def test_v20_full_backup_and_restore_include_derived_tables(legacy_v19, tmp_path):
    engine, path = legacy_v19
    db_migrations.migrate_database(engine)
    with Session(engine) as db:
        q = db.query(Question).one()
        q.complexity_tier = 3
        q.complexity_source = "manual"
        q.pedagogical_roles = ["pitfall", "synthesis"]
        q.training_goals = ["concept", "combined"]
        q.solution_style = "variation"
        sync_question_derived_profile(db, q)
        db.commit()
    engine.dispose()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    archive = create_full_backup(
        output_dir=tmp_path / "backups", database_path=path, uploads_dir=uploads,
        metadata_path=tmp_path / "custom_metadata.json",
    )
    manifest = verify_full_backup(archive)
    assert manifest["database"]["row_counts"]["question_derived_profile"] == 1
    assert manifest["database"]["row_counts"]["question_derived_topics"] >= 1
    target = tmp_path / "restored.db"
    restore_full_backup(
        archive, database_path=target, uploads_dir=tmp_path / "restored_uploads",
        metadata_path=tmp_path / "restored_metadata.json",
        safety_backup_dir=tmp_path / "safety", runtime_lock_path=tmp_path / "runtime.lock",
    )
    with sqlite3.connect(target) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db_migrations.LATEST_SCHEMA_VERSION
        assert conn.execute("SELECT complexity_tier, complexity_source, training_goals_json, solution_style FROM questions").fetchone() == (
            3, "manual", '["concept", "combined"]', "variation"
        )


def test_share_zip_excludes_derived_tables_and_rebuilds_on_import(tmp_path):
    src_db = tmp_path / "src.db"
    dst_db = tmp_path / "dst.db"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    src_engine = create_engine(f"sqlite:///{src_db}")
    dst_engine = create_engine(f"sqlite:///{dst_db}")
    Base.metadata.create_all(src_engine)
    Base.metadata.create_all(dst_engine)
    from qsmith.questions.fts_search import ensure_fts_table
    with src_engine.begin() as conn:
        ensure_fts_table(conn)
        conn.exec_driver_sql(f"PRAGMA user_version={db_migrations.LATEST_SCHEMA_VERSION}")
    with dst_engine.begin() as conn:
        ensure_fts_table(conn)
        conn.exec_driver_sql(f"PRAGMA user_version={db_migrations.LATEST_SCHEMA_VERSION}")
    with Session(src_engine) as db:
        q = Question(
            content="已知导数恒成立问题，求实数a的取值范围。",
            question_type="detailed_answer",
            difficulty="challenge",
            complexity_tier=4,
            complexity_source="manual",
            course_id="cn_hs_math",
            source="2024年新高考Ⅰ卷·第19题",
        )
        q.pedagogical_roles = ["synthesis"]
        q.training_goals = ["basic", "combined"]
        q.solution_style = "unconventional"
        q.complexity_rubric = {"reasoning_depth": 2, "calc_load": 2, "synthesis_span": 1, "condition_opacity": 2, "basis": "stem_only"}
        db.add(q)
        db.flush()
        sync_question_derived_profile(db, q)
        db.commit()
        zip_path = tmp_path / "share.zip"
        export_library_zip(db, zip_path, question_ids=[q.id], uploads_dir=uploads)

    with Session(dst_engine) as dst:
        res = import_library_zip(dst, zip_path, uploads_dir=tmp_path / "dst_uploads")
        assert res["imported_count"] == 1
        imported = dst.query(Question).one()
        assert imported.complexity_tier == 4
        assert imported.complexity_source == "manual"
        assert imported.pedagogical_roles == ["synthesis"]
        assert imported.training_goals == ["basic", "combined"]
        assert imported.solution_style == "unconventional"
        # Derived tables were excluded from JSON and rebuilt during import.
        assert dst.connection().exec_driver_sql("SELECT COUNT(*) FROM question_derived_profile").scalar_one() == 1
        assert dst.connection().exec_driver_sql("SELECT COUNT(*) FROM question_fts").scalar_one() == 1
    src_engine.dispose()
    dst_engine.dispose()
