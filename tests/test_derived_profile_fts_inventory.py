"""Tests for CJK-bigram FTS5, derived inventory, compact cards, and stale RO fallback."""

from __future__ import annotations

import sqlite3
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from qsmith.questions.agent_reads import AgentReader
from qsmith.questions.derived_profile import rebuild_stale_derived_profiles, sync_questions_derived_profiles_batch
from qsmith.questions.fts_search import compile_fts_match_expression, ensure_fts_table, tokenize_for_fts
from qsmith.questions.inventory import build_inventory
from qsmith.storage.database import Base, Question, QuestionTeachingFacet


def test_cjk_bigram_fts_expression_prevents_false_positives_and_handles_2char():
    assert compile_fts_match_expression("导数") == '"导数"'
    assert compile_fts_match_expression("平抛") == '"平抛"'
    assert compile_fts_match_expression("构造函数") == '"构造 造函 函数"'
    # Isolated 1-char CJK falls back to SQL LIKE.
    assert compile_fts_match_expression("圆") is None
    assert compile_fts_match_expression("导数 圆") is None

    conn = sqlite3.connect(":memory:")
    ensure_fts_table(conn)
    conn.execute("INSERT INTO question_fts(rowid, search_text) VALUES (1, ?)", (tokenize_for_fts("利用导数构造辅助函数"),))
    conn.execute("INSERT INTO question_fts(rowid, search_text) VALUES (2, ?)", (tokenize_for_fts("构造函数求最值"),))
    conn.execute("INSERT INTO question_fts(rowid, search_text) VALUES (3, ?)", (tokenize_for_fts("导函数单调性"),))

    assert [r[0] for r in conn.execute("SELECT rowid FROM question_fts WHERE question_fts MATCH ?", (compile_fts_match_expression("导数"),))] == [1]
    assert [r[0] for r in conn.execute("SELECT rowid FROM question_fts WHERE question_fts MATCH ?", (compile_fts_match_expression("构造函数"),))] == [2]
    assert [r[0] for r in conn.execute("SELECT rowid FROM question_fts WHERE question_fts MATCH ?", (compile_fts_match_expression("导函数"),))] == [3]
    # Verify delete/update works without contentless_delete=1.
    conn.execute("DELETE FROM question_fts WHERE rowid = 2")
    assert conn.execute("SELECT rowid FROM question_fts WHERE question_fts MATCH ?", (compile_fts_match_expression("构造函数"),)).fetchall() == []


def test_2000_question_inventory_fts_card_and_stale_ro_fallback(tmp_path):
    db_path = tmp_path / "bank.db"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        ensure_fts_table(conn)
        conn.exec_driver_sql("PRAGMA user_version=20")

    rows = []
    with Session(engine) as db:
        for idx in range(1, 2001):
            if idx <= 1500:
                cid, subj = "cn_hs_math", "math"
                src = "2025·湖南长郡中学高一上期末·第8题" if idx % 10 == 0 else "同步练习"
                stem = "已知函数恒成立，求实数a的取值范围" if idx % 5 == 0 else "集合交集运算与基础函数求值"
                diff = "easy_error" if idx % 7 == 0 else "normal"
            elif idx <= 1750:
                cid, subj = "cn_hs_physics", "physics"
                src = "2025·新高考物理·第14题"
                stem = "平抛运动与动量守恒综合滑块木板模型"
                diff = "challenge"
            elif idx <= 1875:
                cid, subj = "ap_physics_c_mechanics", "physics"
                src = "2024 College Board AP Physics C: Mechanics MCQ #35"
                stem = "A cylinder rolls without slipping down an inclined plane."
                diff = "normal"
            else:
                cid, subj = "ap_physics_c_em", "physics"
                src = "2025 AP Physics C: E&M FRQ 2"
                stem = "Use Gauss's law on a cylindrical Gaussian surface with RC circuit."
                diff = "normal"
            q = Question(
                id=idx,
                course_id=cid,
                subject=subj,
                content=f"Q{idx}: {stem}",
                question_type="single_choice" if idx % 2 else "detailed_answer",
                category_compulsory="必修一" if subj == "math" else "Unit 1",
                category_chapter="3. 函数的概念与性质" if subj == "math" else "Kinematics",
                difficulty=diff,
                source=src,
                answer_markdown="参考解析步骤" if idx % 3 else "",
            )
            db.add(q)
            rows.append(q)
        db.flush()
        db.add(QuestionTeachingFacet(
            question_id=10, course_id="cn_hs_math", facet_type="pitfall",
            content="忽略定义域端点取等导致错解", evidence_source="inferred",
            evidence_quote="", status="confirmed", origin="teacher", position=0,
        ))
        db.flush()
        rebuilt = rebuild_stale_derived_profiles(db)
        assert rebuilt["rebuilt"] == 2000
        db.commit()
    engine.dispose()

    with AgentReader(db_path=db_path, uploads_dir=uploads, course_id="cn_hs_math") as reader:
        caps = reader.capabilities()
        assert caps["derived_index_stale"] is False
        t0 = time.perf_counter()
        inv = reader.inventory()
        inv_ms = (time.perf_counter() - t0) * 1000
        assert inv["total"] == 1500
        assert inv["derived_index_stale"] is False
        assert inv["by_role"]["pitfall"] > 0
        assert inv["by_source_exam_kind"]["final_exam"] == 150
        assert inv_ms < 200

        t1 = time.perf_counter()
        cards = reader.search(query="恒成立", profile="card", source_tiers=["municipal_key"], page_size=10)
        fts_ms = (time.perf_counter() - t1) * 1000
        assert cards["total"] > 0
        assert fts_ms < 200
        card = cards["items"][0]
        assert {"id", "curriculum", "topics", "complexity", "roles", "provenance", "structure", "stem_brief"} <= set(card)
        assert "answer_markdown" not in card

    # AP E&M FRQ keeps slot_band unknown even after rebuild.
    with AgentReader(db_path=db_path, uploads_dir=uploads, course_id="ap_physics_c_em") as reader:
        em_cards = reader.search(profile="card", page_size=5)
        assert em_cards["items"][0]["provenance"]["source_slot_band"] == "unknown"
        assert em_cards["items"][0]["provenance"]["source_tier"] == "national"

    # Simulate stale catalog digest and verify strictly read-only fallback.
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE question_derived_profile SET topic_catalog_digest = 'stale_digest' WHERE course_id = 'cn_hs_physics'")
    with AgentReader(db_path=db_path, uploads_dir=uploads, course_id="cn_hs_physics") as reader:
        assert reader.capabilities()["derived_index_stale"] is True
        fallback_inv = reader.inventory()
        assert fallback_inv["derived_index_stale"] is True
        assert fallback_inv["total"] == 250
        fallback_search = reader.search(query="平抛", profile="card", source_tiers=["national"], page_size=5)
        assert fallback_search["total"] == 250
        assert fallback_search["derived_index_stale"] is True
