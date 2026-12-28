"""Tests for independent training_goals and solution_style axes (schema v21)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from qsmith.ai.teaching_metadata import teaching_suggestions
from qsmith.questions.agent_reads import AgentReader
from qsmith.questions.complexity import (
    derive_effective_profile_signals,
    normalize_solution_style,
    normalize_training_goals,
)
from qsmith.questions.derived_profile import sync_question_derived_profile
from qsmith.questions.fts_search import ensure_fts_table
from qsmith.questions.inventory import build_inventory
from qsmith.questions.question_cards import project_compact_card
from qsmith.questions.source_profile import parse_source_profile
from qsmith.storage import db_migrations
from qsmith.storage.database import Base, Question


def test_training_goals_and_solution_style_normalization():
    assert normalize_training_goals(None) == []
    assert normalize_training_goals("") == []
    assert normalize_training_goals('["combined", "concept", "combined"]') == ["concept", "combined"]
    assert normalize_training_goals("basic，concept") == ["concept", "basic"]
    with pytest.raises(ValueError):
        normalize_training_goals(["unknown"])
    with pytest.raises(ValueError):
        normalize_training_goals("{bad")

    assert normalize_solution_style(None) is None
    assert normalize_solution_style("   ") is None
    assert normalize_solution_style("VARIATION") == "variation"
    assert normalize_solution_style("unconventional") == "unconventional"
    with pytest.raises(ValueError):
        normalize_solution_style("weird")


def test_routine_is_no_longer_auto_added_for_t1_t2_or_unknown():
    for legacy in ("", "easy", "normal"):
        signals = derive_effective_profile_signals(
            explicit_tier=None,
            explicit_source="unknown",
            rubric={},
            explicit_roles=[],
            legacy_difficulty=legacy,
            source_profile=parse_source_profile(""),
            synthesis_span=0,
            has_pitfall_facet=False,
            is_experiment_question=False,
            has_answer=True,
            course_id="cn_hs_math",
        )
        assert "routine" not in signals["effective_roles"]


def test_teaching_suggestions_parse_optional_training_axes():
    parsed = teaching_suggestions(
        {
            "training_goals": ["combined", "concept", "bogus"],
            "solution_style": "unconventional",
            "tags": ["电磁感应"],
        },
        {"content": "求感应电流。", "answer_markdown": ""},
    )
    assert parsed["training_goals"] == ["concept", "combined"]
    assert parsed["solution_style"] == "unconventional"

    blank = teaching_suggestions(
        {"training_goals": [], "solution_style": "invalid"},
        {"content": "求感应电流。", "answer_markdown": ""},
    )
    assert blank["training_goals"] == []
    assert "solution_style" not in blank


def test_v20_to_v21_migration_and_rollback(tmp_path, monkeypatch):
    path = tmp_path / "v20.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        ensure_fts_table(conn)
        conn.exec_driver_sql("DROP INDEX ix_questions_solution_style")
        legacy_cols = [
            "id", "display_order", "subject", "course_id", "content", "question_type",
            "category_compulsory", "category_chapter", "category_knowledge", "difficulty",
            "complexity_tier", "complexity_source", "complexity_rubric_json",
            "pedagogical_roles_json", "source", "exam_type", "answer_markdown", "review",
            "association_group_id", "image_paths", "tikz_code", "tikz_reference_image_path",
            "content_tikz_assets", "answer_tikz_assets", "figure_align", "figure_align_custom",
            "figure_size", "image_layouts", "tags", "usage_count", "created_at",
        ]
        cols_csv = ", ".join(legacy_cols)
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql(f"CREATE TABLE q_v20 AS SELECT {cols_csv} FROM questions")
        conn.exec_driver_sql("DROP TABLE questions")
        conn.exec_driver_sql("""
            CREATE TABLE questions (
                id INTEGER NOT NULL PRIMARY KEY,
                display_order INTEGER,
                subject VARCHAR(20) NOT NULL DEFAULT 'math',
                course_id VARCHAR(64) NOT NULL DEFAULT 'cn_hs_math',
                content TEXT NOT NULL,
                question_type VARCHAR(50),
                category_compulsory VARCHAR(100),
                category_chapter VARCHAR(100),
                category_knowledge VARCHAR(100),
                difficulty VARCHAR(50),
                complexity_tier INTEGER,
                complexity_source VARCHAR(20) NOT NULL DEFAULT 'unknown',
                complexity_rubric_json TEXT NOT NULL DEFAULT '{}',
                pedagogical_roles_json TEXT NOT NULL DEFAULT '[]',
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
        conn.exec_driver_sql(
            "INSERT INTO questions (id, content, course_id) VALUES (1, '旧题', 'cn_hs_math')"
        )
        conn.exec_driver_sql("DROP TABLE q_v20")
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("PRAGMA user_version=20")

    monkeypatch.setattr(db_migrations, "SCHEMA_SNAPSHOT_DIR", tmp_path / "snapshots")

    def boom(_conn):
        raise RuntimeError("injected v21 failure")

    with monkeypatch.context() as mp:
        mp.setattr(db_migrations, "_validate_training_classification_schema_v21", boom)
        with pytest.raises(RuntimeError, match="injected v21 failure"):
            db_migrations.migrate_database(engine)
    assert db_migrations.schema_version(engine) == 20
    assert "training_goals_json" not in {c["name"] for c in inspect(engine).get_columns("questions")}

    result = db_migrations.migrate_database(engine)
    assert result["from_version"] == 20
    assert result["to_version"] == db_migrations.LATEST_SCHEMA_VERSION == 21
    assert Path(result["backup"]).is_file()
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT content, training_goals_json, solution_style FROM questions WHERE id=1"
        ).fetchone()
        assert row == ("旧题", "[]", None)
    engine.dispose()


def test_agent_reader_inventory_cards_and_fallback_with_training_axes(tmp_path):
    db_path = tmp_path / "bank.db"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        ensure_fts_table(conn)
        conn.exec_driver_sql(f"PRAGMA user_version={db_migrations.LATEST_SCHEMA_VERSION}")

    with Session(engine) as db:
        q1 = Question(
            id=1, course_id="cn_hs_math", subject="math", content="概念题",
            question_type="single_choice", complexity_tier=1, complexity_source="manual",
        )
        q1.training_goals = ["concept"]
        q1.solution_style = "standard"

        q2 = Question(
            id=2, course_id="cn_hs_math", subject="math", content="综合强化常规难题",
            question_type="detailed_answer", complexity_tier=3, complexity_source="manual",
        )
        q2.training_goals = ["basic", "combined"]
        q2.solution_style = "standard"

        q3 = Question(
            id=3, course_id="cn_hs_math", subject="math", content="偏难怪巧招题",
            question_type="detailed_answer", complexity_tier=4, complexity_source="manual",
        )
        q3.training_goals = ["combined"]
        q3.solution_style = "unconventional"

        q4 = Question(
            id=4, course_id="cn_hs_math", subject="math", content="纯基础未标目标",
            question_type="single_choice", complexity_tier=1, complexity_source="manual",
        )
        for q in (q1, q2, q3, q4):
            db.add(q)
        db.flush()
        for q in (q1, q2, q3, q4):
            sync_question_derived_profile(db, q)
        db.commit()
    engine.dispose()

    with AgentReader(db_path=db_path, uploads_dir=uploads, course_id="cn_hs_math") as reader:
        caps = reader.capabilities()
        assert [item["value"] for item in caps["training_goals"]] == ["concept", "basic", "combined"]
        assert [item["value"] for item in caps["solution_styles"]] == ["standard", "variation", "unconventional"]

        inv = reader.inventory()
        assert inv["derived_index_stale"] is False
        assert inv["by_training_goal"] == {"concept": 1, "basic": 1, "combined": 2}
        assert inv["by_solution_style"] == {"standard": 2, "variation": 0, "unconventional": 1, "unknown": 1}

        assert reader.inventory(training_goals=["combined"], solution_style="standard")["total"] == 1
        assert [x["id"] for x in reader.search(training_goals=["basic", "combined"], training_goals_mode="all")["items"]] == [2]
        assert {x["id"] for x in reader.search(training_goals=["basic", "concept"], training_goals_mode="any")["items"]} == {1, 2}
        assert [x["id"] for x in reader.search(solution_style="unconventional")["items"]] == [3]

        card = reader.search(solution_style="unconventional", profile="card")["items"][0]
        assert card["training_goals"] == ["combined"]
        assert card["solution_style"] == "unconventional"

    # Verify stale derived index fallback yields identical training counts & filters.
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE question_derived_profile SET topic_catalog_digest = 'stale'")
    with AgentReader(db_path=db_path, uploads_dir=uploads, course_id="cn_hs_math") as reader:
        inv_fb = reader.inventory()
        assert inv_fb["derived_index_stale"] is True
        assert inv_fb["by_training_goal"] == {"concept": 1, "basic": 1, "combined": 2}
        assert inv_fb["by_solution_style"] == {"standard": 2, "variation": 0, "unconventional": 1, "unknown": 1}
        assert reader.inventory(training_goals=["basic", "combined"], training_goals_mode="all")["total"] == 1
        assert reader.inventory(solution_style="standard")["total"] == 2

    # Direct compact-card projection helper check.
    compact = project_compact_card({"id": 9, "content": "x", "training_goals_json": '["concept"]', "solution_style": "variation"})
    assert compact["training_goals"] == ["concept"]
    assert compact["solution_style"] == "variation"


def test_http_crud_filter_stats_inventory_and_paper_filter(tmp_path):
    from fastapi.testclient import TestClient
    import main
    from qsmith.app import LOCAL_TOKEN

    headers = {"X-Local-Token": LOCAL_TOKEN}
    with TestClient(main.app) as client:
        def create(content, *, tier, goals, style):
            res = client.post(
                "/api/questions",
                data={
                    "course_id": "cn_hs_math",
                    "content": content,
                    "question_type": "detailed_answer",
                    "complexity_tier": str(tier),
                    "complexity_source": "manual",
                    "training_goals": json.dumps(goals),
                    "solution_style": style,
                },
                headers=headers,
            )
            assert res.status_code == 200, res.text
            return res.json()["question"]

        q1 = create("训练概念识别题", tier=1, goals=["concept"], style="standard")
        q2 = create("训练综合强化常规题", tier=3, goals=["basic", "combined"], style="standard")
        q3 = create("训练非常规巧招题", tier=4, goals=["combined"], style="unconventional")
        assert q1["training_goals"] == ["concept"]
        assert q2["solution_style"] == "standard"

        upd = client.put(
            f"/api/questions/{q1['id']}",
            data={
                "course_id": "cn_hs_math",
                "content": "训练概念识别题（已改）",
                "question_type": "detailed_answer",
                "complexity_tier": "2",
                "complexity_source": "manual",
                "training_goals": json.dumps(["concept", "basic"]),
                "solution_style": "variation",
            },
            headers=headers,
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["question"]["training_goals"] == ["concept", "basic"]
        assert upd.json()["question"]["solution_style"] == "variation"

        # GET /api/questions filters
        assert [x["id"] for x in client.get("/api/questions", params={"training_goals": "combined", "solution_style": "standard"}).json()] == [q2["id"]]
        assert [x["id"] for x in client.get("/api/questions", params=[("training_goals", "concept"), ("training_goals", "basic"), ("training_goals_mode", "all")]).json()] == [q1["id"]]
        assert {x["id"] for x in client.get("/api/questions", params={"solution_style": "unconventional"}).json()} == {q3["id"]}
        assert client.get("/api/questions", params={"solution_style": "bad"}).status_code == 400

        # Inventory & stats
        inv = client.get("/api/questions/inventory").json()
        assert inv["by_training_goal"] == {"concept": 1, "basic": 2, "combined": 2}
        assert inv["by_solution_style"] == {"standard": 1, "variation": 1, "unconventional": 1, "unknown": 0}

        stats = client.get("/api/stats").json()
        assert stats["training_goal_counts"] == {"concept": 1, "basic": 2, "combined": 2}
        assert stats["solution_style_counts"] == {"standard": 1, "variation": 1, "unconventional": 1}

    # Paper teaching filter helper with combined profile + Question-table conditions
    from qsmith.app.routes.papers import _filter_teaching
    from qsmith.storage.database import SessionLocal
    with SessionLocal() as db:
        hits = _filter_teaching(
            db.query(Question),
            {
                "complexity_tiers": [3],
                "training_goals": ["combined"],
                "training_goals_mode": "any",
                "solution_style": "standard",
            },
        ).all()
        assert [row.id for row in hits] == [q2["id"]]
