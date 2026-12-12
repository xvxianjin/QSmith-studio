"""Teacher-facing topic resolution and shared semantic filtering contracts."""

from pathlib import Path

from qsmith.questions.question_topics import resolve_topic_query, topic_catalog
from test_large_library_api import isolated_app  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]


def test_topic_catalog_covers_teacher_facing_mechanics_topics():
    catalog = topic_catalog()
    topics = catalog["topics"]
    names = {topic["name"] for topic in topics}
    ids = {topic["id"] for topic in topics}

    assert len(topics) >= 30
    assert len(ids) == len(topics)
    assert {"动态平衡", "滑块与木板", "传送带问题", "追及相遇", "连接体问题"} <= names
    for topic in topics:
        aliases = topic["aliases"]
        assert topic["domain"]
        assert aliases
        assert len(aliases) == len(set(aliases))


def test_library_and_paper_topic_controls_share_input_suggestions():
    index = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    editor = (ROOT / "static" / "js" / "editor.js").read_text(encoding="utf-8")
    paper = (ROOT / "static" / "js" / "paper.js").read_text(encoding="utf-8")

    assert 'id="filterTopic" list="questionTopicSuggestions"' in index
    assert '<datalist id="questionTopicSuggestions">' in index
    assert 'id="paperFilterTopic" list="questionTopicSuggestions"' in paper
    assert "params.append('topic', topic)" in editor
    assert "topic: f.topic" in paper


def test_topic_resolver_accepts_teacher_aliases_and_small_typos():
    exact_dynamic = resolve_topic_query("动态平衡", "cn_hs_physics")
    dynamic = resolve_topic_query("我想练动态平恒", "cn_hs_physics")
    comparable = resolve_topic_query("三力平衡和相似三角形法", "cn_hs_physics")
    board = resolve_topic_query("板块模型", "cn_hs_physics")

    assert [topic["id"] for topic in exact_dynamic["topics"]] == ["dynamic-equilibrium"]
    assert [topic["id"] for topic in dynamic["topics"]] == ["dynamic-equilibrium"]
    assert "dynamic-equilibrium" in {topic["id"] for topic in comparable["topics"]}
    assert [topic["id"] for topic in board["topics"]] == ["block-board"]


def test_topic_resolver_reads_saved_annotations_without_manual_tags(isolated_app):
    isolated_app(r'''
        from qsmith.questions.question_topics import resolve_topic_query
        from qsmith.storage.database import QuestionTeachingFacet

        dynamic = seed_question(10, course_id='cn_hs_physics', subject='physics')
        conveyor = seed_question(20, course_id='cn_hs_physics', subject='physics')
        unrelated = seed_question(30, course_id='cn_hs_physics', subject='physics')
        db.add_all([
            QuestionTeachingFacet(
                question_id=dynamic.id, course_id='cn_hs_physics',
                facet_type='method', content='用相似三角形法处理缓慢转动中的三力动态平衡',
                evidence_source='inferred', evidence_quote='', status='confirmed',
                origin='{}', position=0,
            ),
            QuestionTeachingFacet(
                question_id=conveyor.id, course_id='cn_hs_physics',
                facet_type='core', content='传送带模型中先判断物块与传送带的相对滑动方向',
                evidence_source='inferred', evidence_quote='', status='confirmed',
                origin='{}', position=0,
            ),
            QuestionTeachingFacet(
                question_id=unrelated.id, course_id='cn_hs_physics',
                facet_type='core', content='平抛运动只与初速度和重力有关',
                evidence_source='inferred', evidence_quote='', status='confirmed',
                origin='{}', position=0,
            ),
        ])
        db.commit()

        first = get('/api/questions', course_id='cn_hs_physics', topic='动态平', page=1)
        assert {item['id'] for item in first['items']} == {10}
        assert '动态平衡' in {
            item['name'] for item in first['items'][0]['topic_matches']
        }

        second = get('/api/questions', course_id='cn_hs_physics', topic='传送带', page=1)
        assert {item['id'] for item in second['items']} == {20}

        catalog = get('/api/question-topics', course_id='cn_hs_physics')
        assert {'动态平衡', '传送带问题', '滑块与木板'}.issubset(set(catalog['topics']))
        assert any(item['name'] == '动态平衡' and '相似三角形法' in item['aliases']
                   for item in catalog['items'])

        plan = resolve_topic_query('动态平恒', 'cn_hs_physics')
        assert [topic['id'] for topic in plan['topics']] == ['dynamic-equilibrium']
    ''')
