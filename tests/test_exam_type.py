"""Real-exam tagging stays conservative and combines with curriculum filters."""

import pytest

from qsmith.curriculum.curriculums import build_default_metadata
from qsmith.questions.exam_type import (
    PRACTICE,
    REAL_EXAM,
    UNKNOWN,
    classify_exam_type,
    normalize_exam_type,
)


@pytest.fixture
def isolated_metadata(monkeypatch, tmp_path):
    import qsmith.app as main
    monkeypatch.setattr(main, "METADATA_CACHE", build_default_metadata("A"))
    monkeypatch.setattr(main, "METADATA_FILE", str(tmp_path / "metadata.json"))
    monkeypatch.setattr(main, "schedule_database_export", lambda *args, **kwargs: None)
    return main


def payload(content="测试题目", **extra):
    data = {
        "content": content,
        "question_type": "single_choice",
        "difficulty": "normal",
        "category_compulsory": "必修二",
        "category_chapter": "10. 概率",
        "category_knowledge": "10. 概率",
        "image_paths": "[]",
    }
    data.update(extra)
    return data


def headers(main):
    return {"X-Local-Token": main.LOCAL_TOKEN}


def create(client, main, **extra):
    response = client.post("/api/questions", data=payload(**extra), headers=headers(main))
    assert response.status_code == 200, response.text
    return response.json()["question"]


@pytest.mark.parametrize(
    ("source", "content", "paper_title", "expected"),
    [
        ("2024 全国甲卷 高考真题", "", "", REAL_EXAM),
        ("", "AP Physics C: Mechanics 2013 真题", "", REAL_EXAM),
        ("", "", "2024年全国甲卷", REAL_EXAM),
        ("重庆市 2025 年普通高等学校统一招生考试 物理试卷", "", "", REAL_EXAM),
        ("", "", "重庆市 2025 年普通高等学校招生全国统一考试 物理试卷", REAL_EXAM),
        ("同步练习：匀变速直线运动", "", "", PRACTICE),
        ("", "期中考试第 12 题", "", PRACTICE),
        ("", "", "2024年全国甲卷模拟卷", PRACTICE),
        ("重庆市 2025 年普通高等学校统一招生考试 物理模拟试卷", "", "", PRACTICE),
        ("重庆市 2025 年物理试卷", "", "", UNKNOWN),
        ("普通自编题", "一个物体从静止开始运动", "", UNKNOWN),
    ],
)
def test_exam_type_classification_is_conservative(
        source, content, paper_title, expected):
    assert classify_exam_type(source, content, paper_title) == expected


def test_exam_type_normalization_rejects_unknown_values():
    assert normalize_exam_type("REAL_EXAM") == REAL_EXAM
    assert normalize_exam_type("practice") == PRACTICE
    assert normalize_exam_type("guess") == UNKNOWN


def test_question_api_auto_classifies_filters_and_persists_manual_override(
        client, isolated_metadata):
    main = isolated_metadata
    real = create(client, main, content="真题样本", source="2024 全国甲卷 高考真题")
    practice = create(client, main, content="同步练习样本", source="同步练习")
    unknown = create(client, main, content="自编题样本", source="普通自编题")

    assert real["exam_type"] == REAL_EXAM
    assert practice["exam_type"] == PRACTICE
    assert unknown["exam_type"] == UNKNOWN

    response = client.get("/api/questions", params={"exam_type": REAL_EXAM})
    assert response.status_code == 200, response.text
    assert {item["id"] for item in response.json()} == {real["id"]}
    response = client.get("/api/questions", params={"exam_type": PRACTICE})
    assert {item["id"] for item in response.json()} == {practice["id"]}
    response = client.get("/api/questions", params={"exam_type": "guess"})
    assert response.status_code == 400

    update = payload("真题样本", source="普通自编题", exam_type=PRACTICE)
    response = client.put(
        f"/api/questions/{real['id']}", data=update, headers=headers(main),
    )
    assert response.status_code == 200, response.text
    assert response.json()["question"]["exam_type"] == PRACTICE


def test_exam_type_combines_with_additional_chapter_filter(client, isolated_metadata):
    main = isolated_metadata
    additional = {
        "compulsory": "选修三",
        "chapter": "7. 随机变量及其分布",
        "knowledge": "7.1 条件概率与全概率公式",
    }
    import json
    question = create(
        client, main, content="真题综合题", source="2024年全国甲卷",
        sub_knowledge=json.dumps([additional]),
    )
    response = client.get("/api/questions", params={
        "exam_type": REAL_EXAM,
        "compulsory": additional["compulsory"],
        "chapter": additional["chapter"],
        "knowledge": additional["knowledge"],
    })
    assert response.status_code == 200, response.text
    assert {item["id"] for item in response.json()} == {question["id"]}
