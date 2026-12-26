"""Conversation-driven paper assembly contracts with synthetic questions."""
import json
from types import SimpleNamespace

import pytest

from qsmith.curriculum.course_curriculum import curriculum_tree
from qsmith.curriculum.courses import get_course
import qsmith.papers.paper_selection as paper_selection
from qsmith.papers.paper_selection import paper_agent_scopes
from qsmith.storage.database import Question


@pytest.fixture(autouse=True)
def no_real_agent_requests(monkeypatch):
    import qsmith.app as main
    monkeypatch.setattr(main, 'resolve_text_provider', lambda _: SimpleNamespace(
        api_key='', api_base='', model_name='synthetic', provider_label='测试',
        credential_label='测试', provider_code='test', reasoning_effort=None,
    ))
    monkeypatch.setattr(main, 'post_chat_completion', lambda *_a, **_k: pytest.fail(
        'unmocked AI request'
    ))


def add_question(db, content, *, kind='single_choice', book, chapter, score=5,
                 course_id='cn_hs_physics', subject='physics'):
    question = Question(
        content=content, question_type=kind, difficulty='normal',
        course_id=course_id, subject=subject,
        category_compulsory=book, category_chapter=chapter,
    )
    db.add(question)
    db.commit()
    return question


def agent(client, **payload):
    import qsmith.app as main
    request = {
        'course_id': 'cn_hs_physics',
        'curriculum_id': 'cn_physics_renjiao_2019',
        'reference_mode': 'none',
        'limit': 2,
        'current_paper': {'title': '原卷', 'subtitle': '', 'questions': []},
        **payload,
    }
    return client.post(
        '/api/paper/agent', json=request,
        headers={'X-Local-Token': main.LOCAL_TOKEN},
    )


def mock_agent_model(monkeypatch, responses):
    import qsmith.app as main
    monkeypatch.setattr(main, 'resolve_text_provider', lambda _: SimpleNamespace(
        api_key='synthetic', api_base='https://example.invalid', model_name='synthetic',
        provider_label='测试', credential_label='测试', provider_code='test',
        reasoning_effort=None,
    ))
    calls = []

    def post(_provider, payload, **kwargs):
        calls.append((payload, kwargs))
        response = responses[min(len(calls) - 1, len(responses) - 1)]
        return SimpleNamespace(json=lambda: {
            'choices': [{
                'finish_reason': 'stop',
                'message': {'content': json.dumps(response, ensure_ascii=False)},
            }],
        })

    monkeypatch.setattr(main, 'post_chat_completion', post)
    return calls


def test_local_agent_builds_across_physics_book_and_chapter(client, db_session):
    electric = add_question(
        db_session, '必修第三册电场题',
        book='必修第三册', chapter='静电场及其应用',
    )
    magnetic = add_question(
        db_session, '选择性必修第二册第一章磁场题', kind='detailed_answer',
        book='选择性必修第二册', chapter='安培力与洛伦兹力', score=12,
    )
    response = agent(
        client,
        message='帮我组一份2道高二物理必修三和选修二第一章的综合性练习试卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'rebuild'
    assert payload['applied'] is True
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        electric.id, magnetic.id,
    ]
    assert payload['paper_plan']['title'] == '高二物理综合练习试卷'
    assert {scope['compulsory'] for scope in payload['agent_plan']['resolved_scopes']} == {
        '必修第三册', '选择性必修第二册',
    }
    assert payload['fallback'] is True
    assert payload['model_calls'] == 0


def test_model_edit_preserves_untouched_items_and_applies_one_atomic_plan(
    client, db_session, monkeypatch,
):
    first = add_question(
        db_session, '静电场旧题', book='必修第三册', chapter='静电场及其应用',
    )
    kept = add_question(
        db_session, '静电场保留题', book='必修第三册', chapter='静电场中的能量',
    )
    tail = add_question(
        db_session, '静电场末尾题', book='必修第三册', chapter='静电场及其应用',
    )
    replacement = add_question(
        db_session, '静电场新解答题', kind='detailed_answer',
        book='必修第三册', chapter='电路及其应用',
    )
    scopes = paper_agent_scopes(
        curriculum_tree(get_course('cn_hs_physics'), 'cn_physics_renjiao_2019')
    )
    book_scope = next(scope for scope in scopes if (
        scope['compulsory'] == '必修第三册' and scope['kind'] == 'book'
    ))
    calls = mock_agent_model(monkeypatch, [
        {
            'intent': 'edit', 'replace_current': False,
                'remove_ids': [kept.id], 'add_count': 1,
            'type_counts': {'detailed_answer': 1},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '', 'scope_ids': [book_scope['id']],
            'title': '', 'subtitle': '', 'reply': '',
        },
        {
            'selected_ids': [replacement.id],
            'ai_analysis': '换成同范围解答题。',
            'standards_alignment': [],
        },
    ])

    response = agent(
        client,
        message='把第2题换成一道静电场解答题',
        current_paper={
            'title': '静电场练习', 'subtitle': '',
            'questions': [
                {'id': first.id, 'score': 0, 'solution_space': '3.0'},
                {'id': kept.id, 'score': 7, 'solution_space': '0.0'},
                {'id': tail.id, 'score': 9},
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(calls) == 2
    assert payload['action'] == 'replace'
    assert payload['paper_plan']['questions'] == [
        {'id': first.id, 'score': 0, 'solution_space': '3.0'},
        {'id': replacement.id, 'score': 12},
        {'id': tail.id, 'score': 9},
    ]
    assert payload['paper_plan']['removed_ids'] == [kept.id]
    assert payload['paper_plan']['added_ids'] == [replacement.id]
    assert payload['paper_plan']['title'] == '静电场练习'
    assert [item['id'] for item in payload['data']] == [
        first.id, replacement.id, tail.id,
    ]


def test_remove_request_keeps_order_and_does_not_call_selection(client, db_session):
    first = add_question(
        db_session, '第一题', book='必修第三册', chapter='静电场及其应用',
    )
    second = add_question(
        db_session, '第二题', book='必修第三册', chapter='静电场中的能量',
    )
    third = add_question(
        db_session, '第三题', book='必修第三册', chapter='电路及其应用',
    )
    response = agent(
        client,
        message='删掉第2题',
        current_paper={
            'title': '原卷', 'subtitle': '', 'questions': [
                {'id': first.id, 'score': 5},
                {'id': second.id, 'score': 6},
                {'id': third.id, 'score': 7},
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'remove'
    assert payload['applied'] is True
    assert payload['paper_plan']['questions'] == [
        {'id': first.id, 'score': 5.0},
        {'id': third.id, 'score': 7.0},
    ]
    assert payload['model_calls'] == 0


def test_rebuild_shortfall_keeps_existing_paper_atomically(client, db_session):
    first = add_question(
        db_session, '原卷第一题', book='必修第三册', chapter='静电场及其应用',
    )
    second = add_question(
        db_session, '原卷第二题', kind='detailed_answer',
        book='必修第三册', chapter='静电场中的能量', score=12,
    )
    response = agent(
        client,
        message='重新组一份2道高二物理必修第三册练习试卷',
        current_paper={
            'title': '原卷',
            'questions': [
                {'id': first.id, 'score': 5, 'solution_space': '3.0'},
                {'id': second.id, 'score': 12, 'solution_space': '7.0'},
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'noop'
    assert payload['applied'] is False
    assert payload['data'] == []
    assert payload['paper_plan']['questions'] == [
        {'id': first.id, 'score': 5, 'solution_space': '3.0'},
        {'id': second.id, 'score': 12, 'solution_space': '7.0'},
    ]
    assert payload['paper_plan']['final_count'] == 2
    assert any('原试卷保持不变' in item for item in payload['warnings'])


def test_partial_replace_keeps_original_instead_of_deleting_unfilled_slots(
    client, db_session,
):
    first = add_question(
        db_session, '待替换旧题一', book='必修第三册', chapter='静电场及其应用',
    )
    second = add_question(
        db_session, '待替换旧题二', book='必修第三册', chapter='静电场及其应用',
    )
    replacement = add_question(
        db_session, '仅有的新解答题', kind='detailed_answer',
        book='必修第三册', chapter='静电场及其应用',
    )
    response = agent(
        client,
        message='把最后两道题换成两道解答题',
        current_paper={
            'title': '原卷',
            'questions': [
                {'id': first.id, 'score': 5},
                {'id': second.id, 'score': 5},
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'noop'
    assert payload['applied'] is False
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        first.id, second.id,
    ]
    assert payload['paper_plan']['added_ids'] == []
    assert payload['paper_plan']['removed_ids'] == []
    assert any('实际只找到1道' in item for item in payload['warnings'])


def test_non_destructive_append_applies_available_questions_and_reports_shortfall(
    client, db_session,
):
    current = add_question(
        db_session, '已选原题', book='必修第三册', chapter='静电场及其应用',
    )
    extra = add_question(
        db_session, '唯一可追加题', book='必修第三册', chapter='静电场及其应用',
    )
    response = agent(
        client,
        message='再加三道基础题',
        current_paper={
            'title': '原卷',
            'questions': [{'id': current.id, 'score': 7}],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'append'
    assert payload['applied'] is True
    assert payload['paper_plan']['questions'] == [
        {'id': current.id, 'score': 7},
        {'id': extra.id, 'score': 5},
    ]
    assert payload['selection_summary']['requested'] == 3
    assert payload['selection_summary']['selected'] == 1
    assert any('实际新增1道' in item for item in payload['warnings'])


def test_agent_default_limit_accepts_up_to_sixty_questions(client, db_session):
    add_question(
        db_session, '默认题量测试题', book='必修第三册', chapter='静电场及其应用',
    )
    response = agent(
        client,
        limit=40,
        message='帮我组一份高二物理练习试卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['selection_summary']['requested'] == 40
    assert payload['selection_summary']['selected'] == 1


def test_ambiguous_replacement_and_negated_removal_never_guess(client, db_session):
    first = add_question(
        db_session, '原题一', book='必修第三册', chapter='静电场及其应用',
    )
    second = add_question(
        db_session, '原题二', book='必修第三册', chapter='静电场及其应用',
    )
    current = {
        'title': '原卷',
        'questions': [
            {'id': first.id, 'score': 5},
            {'id': second.id, 'score': 6},
        ],
    }
    ambiguous = agent(
        client,
        message='把第3题换成一道解答题',
        current_paper=current,
    )
    assert ambiguous.status_code == 200, ambiguous.text
    assert ambiguous.json()['action'] == 'clarify'
    assert ambiguous.json()['applied'] is False

    protected = agent(
        client,
        message='不要删掉第1题',
        current_paper=current,
    )
    assert protected.status_code == 200, protected.text
    payload = protected.json()
    assert payload['action'] == 'noop'
    assert payload['applied'] is False
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        first.id, second.id,
    ]

    kept_after_negation = agent(
        client,
        message='先不要重新组卷',
        current_paper=current,
    )
    assert kept_after_negation.status_code == 200, kept_after_negation.text
    assert kept_after_negation.json()['applied'] is False
    assert [item['id'] for item in kept_after_negation.json()['paper_plan']['questions']] == [
        first.id, second.id,
    ]


def test_explicit_unlimited_filters_override_ui_constraints(client, db_session):
    easy_multi = add_question(
        db_session, '易错多选题', kind='multi_choice',
        book='必修第三册', chapter='静电场及其应用',
    )
    db_session.query(Question).filter(Question.id == easy_multi.id).update(
        {'difficulty': 'easy_error'},
    )
    db_session.commit()
    response = agent(
        client,
        message='帮我组一份1道高二物理必修第三册练习，不限题型和难度',
        difficulty='normal',
        question_type='single_choice',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        easy_multi.id,
    ]
    assert payload['agent_plan']['clear_filters'] == [
        'question_type', 'difficulty',
    ]


def test_scope_coverage_enters_full_review_instead_of_bypassing_it(
    client, db_session, monkeypatch,
):
    scope_a = [
        add_question(
            db_session, f'短题A{index}',
            book='必修第三册', chapter='静电场及其应用',
        )
        for index in range(8)
    ]
    long_b = add_question(
        db_session, '磁场长题B ' + '完整条件说明' * 750,
        book='选择性必修第二册', chapter='安培力与洛伦兹力',
    )
    scopes = paper_agent_scopes(
        curriculum_tree(get_course('cn_hs_physics'), 'cn_physics_renjiao_2019')
    )
    scope_a_id = next(scope['id'] for scope in scopes if (
        scope['kind'] == 'book' and scope['compulsory'] == '必修第三册'
    ))
    scope_b_id = next(scope['id'] for scope in scopes if (
        scope['kind'] == 'chapter'
        and scope['compulsory'] == '选择性必修第二册'
        and scope['chapter'] == '安培力与洛伦兹力'
    ))
    a_ids = {question.id for question in scope_a}
    monkeypatch.setattr(
        paper_selection, 'select_local_candidates',
        lambda candidates, limit, **kwargs: [
            question for question in candidates if question.id in a_ids
        ][:limit],
    )
    calls = mock_agent_model(monkeypatch, [
        {
            'intent': 'build', 'replace_current': True,
            'remove_ids': [], 'add_count': 2, 'type_counts': {},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '',
            'scope_ids': [scope_a_id, scope_b_id],
            'clear_filters': [], 'title': '', 'subtitle': '', 'reply': '',
        },
        {
            'selected_ids': [scope_a[0].id, scope_a[1].id],
            'ai_analysis': '初筛仅选了短题。', 'standards_alignment': [],
        },
        {
            'selected_ids': [long_b.id, scope_a[0].id],
            'ai_analysis': '复读后覆盖两个范围。', 'standards_alignment': [],
        },
    ])

    response = agent(
        client,
        message='帮我组一份两道必修第三册和选择性必修第二册第一章综合练习',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(calls) == 3
    assert payload['selection_reading']['review_required'] is True
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        scope_a[0].id, long_b.id,
    ]
    assert payload['selection_engine'] == 'ai'


def test_model_quota_mismatch_is_rejected_before_any_plan_is_applied(
    client, db_session, monkeypatch,
):
    first = add_question(
        db_session, '配额测试题一', book='必修第三册', chapter='静电场及其应用',
    )
    second = add_question(
        db_session, '配额测试题二', book='必修第三册', chapter='静电场中的能量',
    )
    scopes = paper_agent_scopes(
        curriculum_tree(get_course('cn_hs_physics'), 'cn_physics_renjiao_2019')
    )
    book_scope = next(scope for scope in scopes if (
        scope['compulsory'] == '必修第三册' and scope['kind'] == 'book'
    ))
    mock_agent_model(monkeypatch, [
        {
            'intent': 'build', 'replace_current': True,
            'remove_ids': [], 'add_count': 2,
            'type_counts': {'single_choice': 3},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '', 'scope_ids': [book_scope['id']],
            'title': '', 'subtitle': '', 'reply': '',
        },
    ])
    response = agent(
        client,
        message='帮我组一份2道高二物理必修第三册练习试卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert [item['id'] for item in payload['paper_plan']['questions']] == [
        second.id, first.id,
    ]
    assert any('模型组卷规划失败' in item for item in payload['warnings'])


def test_model_can_update_metadata_without_rebuilding_questions(
    client, db_session, monkeypatch,
):
    current = add_question(
        db_session, '仅改标题的当前题', book='必修第三册', chapter='静电场及其应用',
    )
    calls = mock_agent_model(monkeypatch, [
        {
            'intent': 'edit', 'replace_current': False,
            'remove_ids': [], 'add_count': 0, 'type_counts': {},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '', 'scope_ids': [],
            'title': '高二物理静电场练习', 'subtitle': '基础与综合',
            'reply': '',
        },
    ])
    response = agent(
        client,
        message='把标题改成高二物理静电场练习，副标题写基础与综合',
        current_paper={
            'title': '原卷',
            'questions': [
                {'id': current.id, 'score': 0, 'solution_space': '3.0'},
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(calls) == 1
    assert payload['action'] == 'metadata'
    assert payload['applied'] is True
    assert payload['paper_plan']['title'] == '高二物理静电场练习'
    assert payload['paper_plan']['subtitle'] == '基础与综合'
    assert payload['paper_plan']['questions'] == [
        {'id': current.id, 'score': 0, 'solution_space': '3.0'},
    ]
    assert payload['fallback'] is False


def test_title_only_edit_preserves_existing_subtitle(
    client, db_session, monkeypatch,
):
    current = add_question(
        db_session, '保留副标题当前题', book='必修第三册',
        chapter='静电场及其应用',
    )
    mock_agent_model(monkeypatch, [
        {
            'intent': 'edit', 'replace_current': False,
            'remove_ids': [], 'add_count': 0, 'type_counts': {},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '', 'scope_ids': [],
            'clear_filters': [], 'title': '高二物理静电场练习',
            'subtitle': '', 'reply': '',
        },
    ])
    response = agent(
        client,
        message='把标题改成高二物理静电场练习',
        current_paper={
            'title': '原卷', 'subtitle': '基础与综合',
            'questions': [{'id': current.id, 'score': 5}],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['paper_plan']['title'] == '高二物理静电场练习'
    assert payload['paper_plan']['subtitle'] == '基础与综合'


def test_ap_exam_rebuild_assigns_equal_section_scores(client, db_session):
    for index in range(42):
        add_question(
            db_session, f'AP选择题{index}', course_id='ap_physics_c_em',
            book='Unit 1', chapter='Topic 1',
        )
    for index in range(4):
        add_question(
            db_session, f'AP解答题{index}', kind='detailed_answer',
            course_id='ap_physics_c_em', book='Unit 1', chapter='Topic 1',
        )
    response = agent(
        client,
        course_id='ap_physics_c_em', curriculum_id='ap_c_em',
        paper_type='ap_exam',
        message='帮我组一份AP物理电磁学2027整卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    questions = {
        item['id']: item['score'] for item in payload['paper_plan']['questions']
    }
    data_types = {item['id']: item['question_type'] for item in payload['data']}
    choice_total = sum(
        score for qid, score in questions.items()
        if data_types[qid] in {'single_choice', 'multi_choice'}
    )
    written_total = sum(
        score for qid, score in questions.items()
        if data_types[qid] not in {'single_choice', 'multi_choice'}
    )
    assert len(questions) == 46
    assert payload['selection_summary']['requested'] == 46
    assert choice_total == written_total == 84


def test_model_ap_plan_uses_template_count_when_prompt_has_no_number(
    client, db_session, monkeypatch,
):
    questions = [
        add_question(
            db_session, f'AP模型整卷单选题{index}',
            course_id='ap_physics_c_em', book='Unit 1', chapter='Topic 1',
        )
        for index in range(42)
    ]
    questions.extend(
        add_question(
            db_session, f'AP模型整卷解答题{index}', kind='detailed_answer',
            course_id='ap_physics_c_em', book='Unit 1', chapter='Topic 1',
        )
        for index in range(4)
    )
    plan = {
        'intent': 'build', 'replace_current': True,
        'remove_ids': [], 'add_count': 2, 'type_counts': {},
        'question_types': [], 'excluded_question_types': [],
        'difficulty': '', 'topic': '', 'scope_ids': [],
        'clear_filters': [], 'title': '', 'subtitle': '', 'reply': '',
    }
    calls = mock_agent_model(monkeypatch, [
        plan,
        {
            'selected_ids': [question.id for question in questions],
            'ai_analysis': '按AP模板构成选题。', 'standards_alignment': [],
        },
    ])
    response = agent(
        client,
        course_id='ap_physics_c_em', curriculum_id='ap_c_em',
        paper_type='ap_exam', message='帮我组一份 AP 2027 仿真卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert len(payload['paper_plan']['questions']) == 46
    assert payload['selection_summary']['requested'] == 46
    assert len(calls) == 2


def test_exam_19_template_supplies_nineteen_questions_without_manual_count(
    client, db_session,
):
    questions = [
        add_question(
            db_session, f'19题模板合成题{index}',
            course_id='cn_hs_math', subject='math', book='', chapter='',
        )
        for index in range(19)
    ]
    response = agent(
        client, course_id='cn_hs_math', curriculum_id='A',
        paper_type='exam_19', message='帮我组一份高考卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['paper_plan']['final_count'] == 19
    assert payload['paper_plan']['total_score'] == 150
    assert {item['id'] for item in payload['paper_plan']['questions']} == {
        question.id for question in questions
    }


def test_math_exam_19_builds_exact_150_point_gaokao_structure(
    client, db_session,
):
    for index in range(10):
        add_question(
            db_session, f'数学单选{index}', kind='single_choice',
            course_id='cn_hs_math', subject='math', book='', chapter='',
        )
    for index in range(5):
        add_question(
            db_session, f'数学多选{index}', kind='multi_choice',
            course_id='cn_hs_math', subject='math', book='', chapter='',
        )
    for index in range(5):
        add_question(
            db_session, f'数学填空{index}', kind='fill_in_blank',
            course_id='cn_hs_math', subject='math', book='', chapter='',
        )
    for index in range(6):
        add_question(
            db_session, f'数学解答{index}', kind='detailed_answer',
            course_id='cn_hs_math', subject='math', book='', chapter='',
        )
    response = agent(
        client, course_id='cn_hs_math', curriculum_id='A',
        paper_type='exam_19', message='帮我组一份新高考数学模拟卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['paper_plan']['final_count'] == 19
    assert payload['paper_plan']['total_score'] == 150
    assert payload['selection_summary']['type_counts'] == {
        'single_choice': 8,
        'multi_choice': 3,
        'fill_in_blank': 3,
        'detailed_answer': 5,
    }


def test_physics_exam_builds_full_100_point_exam_with_experiments(
    client, db_session,
):
    for index in range(9):
        add_question(
            db_session, f'物理单选{index}', kind='single_choice',
            book='必修第三册', chapter='静电场及其应用',
        )
    for index in range(4):
        add_question(
            db_session, f'物理多选{index}', kind='multi_choice',
            book='必修第三册', chapter='电路及其应用',
        )
    add_question(
        db_session, '普通填空题：计算等效电阻值。', kind='fill_in_blank',
        book='必修第三册', chapter='电路及其应用',
    )
    exp1 = add_question(
        db_session, '实验题：用伏安法测量电源电动势和内阻。', kind='fill_in_blank',
        book='必修第三册', chapter='电能 能量守恒定律',
    )
    exp2 = add_question(
        db_session, '实验探究：用多用电表测量定值电阻阻值。', kind='fill_in_blank',
        book='必修第三册', chapter='电路及其应用',
    )
    for index in range(4):
        add_question(
            db_session, f'物理计算解答{index}', kind='detailed_answer',
            book='选择性必修第二册', chapter='安培力与洛伦兹力',
        )
    response = agent(
        client,
        paper_type='physics_exam',
        message='帮我组一份高二物理必修三和选修二第一章的综合性练习试卷，按照期末考试难度选题',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['paper_plan']['final_count'] == 15
    assert payload['paper_plan']['total_score'] == 100
    assert payload['selection_summary']['type_counts'] == {
        'single_choice': 7,
        'multi_choice': 3,
        'fill_in_blank': 2,
        'detailed_answer': 3,
    }
    selected_ids = {item['id'] for item in payload['paper_plan']['questions']}
    assert {exp1.id, exp2.id} <= selected_ids


def test_physics_shandong_province_group_builds_18_question_100_point_exam(
    client, db_session,
):
    for index in range(10):
        add_question(
            db_session, f'山东单选{index}', kind='single_choice',
            book='必修第三册', chapter='静电场及其应用',
        )
    for index in range(5):
        add_question(
            db_session, f'山东多选{index}', kind='multi_choice',
            book='必修第三册', chapter='静电场及其应用',
        )
    for index in range(3):
        add_question(
            db_session, f'山东实验{index}：探究电容器充放电实验', kind='fill_in_blank',
            book='必修第三册', chapter='静电场及其应用',
        )
    for index in range(5):
        add_question(
            db_session, f'山东计算{index}', kind='detailed_answer',
            book='必修第三册', chapter='静电场及其应用',
        )
    response = agent(
        client,
        paper_type='physics_exam',
        province_group_id='group_shandong_2026',
        message='帮我组一份物理必修第三册综合考试卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['paper_plan']['final_count'] == 18
    assert payload['paper_plan']['total_score'] == 100
    assert payload['selection_summary']['type_counts'] == {
        'single_choice': 8,
        'multi_choice': 4,
        'fill_in_blank': 2,
        'detailed_answer': 4,
    }


def test_large_single_choice_pool_does_not_hide_requested_multi_choice(
    client, db_session,
):
    for index in range(61):
        add_question(
            db_session, f'单选候选{index}',
            book='必修第三册', chapter='静电场及其应用',
        )
    for index in range(5):
        add_question(
            db_session, f'多选候选{index}', kind='multi_choice',
            book='必修第三册', chapter='静电场及其应用',
        )
    response = agent(
        client,
        message='帮我组一份高二物理必修第三册2道单选和2道多选练习试卷',
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['applied'] is True
    assert payload['selection_summary']['type_counts'] == {
        'single_choice': 2,
        'multi_choice': 2,
    }


def test_full_paper_can_replace_a_question_without_exceeding_limit(
    client, db_session,
):
    originals = [
        add_question(
            db_session, f'满卷原题{index}',
            book='必修第三册', chapter='静电场及其应用',
        )
        for index in range(200)
    ]
    replacement = add_question(
        db_session, '满卷替换解答题', kind='detailed_answer',
        book='必修第三册', chapter='静电场及其应用',
    )
    response = agent(
        client,
        message='把第200题换成一道静电场解答题',
        current_paper={
            'title': '满卷',
            'questions': [
                {'id': question.id, 'score': 5} for question in originals
            ],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['action'] == 'replace'
    assert payload['applied'] is True
    assert payload['paper_plan']['final_count'] == 200
    assert payload['paper_plan']['questions'][-1] == {
        'id': replacement.id, 'score': 12,
    }


def test_model_reply_does_not_modify_or_select(client, db_session, monkeypatch):
    current = add_question(
        db_session, '回复操作当前题', book='必修第三册', chapter='静电场及其应用',
    )
    calls = mock_agent_model(monkeypatch, [
        {
            'intent': 'reply', 'replace_current': False,
            'remove_ids': [], 'add_count': 0, 'type_counts': {},
            'question_types': [], 'excluded_question_types': [],
            'difficulty': '', 'topic': '', 'scope_ids': [],
            'title': '', 'subtitle': '',
            'reply': '请直接告诉我要增加、删除或替换哪些题。',
        },
    ])
    response = agent(
        client,
        message='你能做什么',
        current_paper={
            'title': '原卷',
            'questions': [{'id': current.id, 'score': 5}],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(calls) == 1
    assert payload['action'] == 'reply'
    assert payload['applied'] is False
    assert payload['data'] == []
    assert payload['paper_plan'] is None
    assert payload['fallback'] is False


def test_invalid_course_template_is_rejected_before_selection(client, db_session):
    add_question(
        db_session, '模板边界题', book='必修第三册', chapter='静电场及其应用',
    )
    response = agent(
        client,
        message='帮我组一份2道物理必修第三册练习',
        paper_type='exam_19',
    )

    assert response.status_code == 400
    assert '19 题' in response.json()['detail']
