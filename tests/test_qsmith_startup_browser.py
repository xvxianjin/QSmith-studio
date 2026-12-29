"""Real launcher and browser acceptance against an isolated empty library."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from qsmith import PROJECT_REPOSITORY
from scripts.local_launcher import runtime_is_busy


pytestmark = pytest.mark.skipif(
    os.environ.get('QSMITH_TEST_BROWSER') != '1', reason='opt-in actual browser'
)


def test_launcher_courses_editor_paper_restart(tmp_path):
    from playwright.sync_api import sync_playwright

    source = Path(__file__).resolve().parents[1]
    root = tmp_path / 'qsmith-browser'
    root.mkdir()
    for name in ('main.py', 'requirements.txt'):
        shutil.copy2(source / name, root / name)
    for name in ('qsmith', 'scripts', 'static', 'templates'):
        shutil.copytree(source / name, root / name, ignore=shutil.ignore_patterns(
            '__pycache__', '*.pyc', 'uploads', 'test_uploads', '.env*', '*.db*', '*.sqlite*'
        ))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    environment = dict(os.environ, QSMITH_PORT=str(port), QSMITH_NO_BROWSER='1',
                       QSMITH_NO_PAUSE='1', PYTHONUTF8='1')
    environment.pop('PYTHONPATH', None)
    python = os.environ.get('QSMITH_ACCEPTANCE_PYTHON', sys.executable)
    url = f'http://127.0.0.1:{port}'

    def start():
        result = subprocess.run([python, '-B', '-m', 'scripts.windows_launcher'],
                                cwd=root, env=environment, capture_output=True,
                                text=True, encoding='utf-8', timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
        with urllib.request.urlopen(url + '/healthz', timeout=5) as response:
            assert json.load(response)['ready']
        with urllib.request.urlopen(url + '/api/version', timeout=5) as response:
            assert json.load(response)['project_repo'] == PROJECT_REPOSITORY
        assert runtime_is_busy(root)

    def stop(page):
        page.keyboard.press('Escape')
        with page.expect_response('**/api/shutdown') as pending:
            page.get_by_role('button', name='关闭题库', exact=True).click()
        assert pending.value.status == 200
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if not runtime_is_busy(root):
                return
            time.sleep(.1)
        pytest.fail('Shutdown accepted but the server still holds runtime.lock')

    start()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(
            executable_path=os.environ.get('QSMITH_BROWSER_EXECUTABLE'), headless=True
        )
        page = browser.new_page(viewport={'width': 1500, 'height': 1000})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('dialog', lambda dialog: dialog.accept())
        stopped = False
        try:
            page.goto(url, wait_until='networkidle')
            page.wait_for_function('window.QSmithCourse?.active?.writable === true')
            assert page.locator('[data-app-nav-target]').count() == 5
            assert page.locator('#qaWorkspaceSection, #appNavQa, #ws-btn-qa').count() == 0
            assert page.locator('script[src*="/qa.js"], script[src*="/qa-data.js"]').count() == 0
            assert page.locator('#aboutProjectLink').get_attribute('href') == f'https://github.com/{PROJECT_REPOSITORY}'
            page.evaluate("localStorage.setItem('qsmith_v4_active_workspace', 'qa')")
            page.reload(wait_until='networkidle')
            page.wait_for_function('window.QSmithCourse?.active?.writable === true')
            assert page.locator('body').get_attribute('data-workspace') == 'dashboard'
            assert '?v=' in page.locator('script[src*="/course.js"]').get_attribute('src')
            course_ids = page.locator('#appCourseSelect option').evaluate_all(
                'options => options.map(option => option.value)'
            )
            assert len(course_ids) == 4
            for course_id in course_ids:
                page.locator('#appCourseSelect').select_option(course_id)
                page.wait_for_function('id => window.QSmithCourse.active?.courseId === id', arg=course_id)
                assert page.locator('#appCourseStatus').is_hidden()
                assert page.locator('#appCourseSelect').evaluate(
                    '(select) => select.options[select.selectedIndex].textContent'
                ).strip()
            page.locator('#appCourseSelect').select_option('cn_hs_math')
            page.wait_for_function("window.QSmithCourse.active?.courseId === 'cn_hs_math'")
            page.get_by_role('button', name='手动录入题目', exact=True).click()
            page.locator('[data-editor-panel-target="classification"]').click()
            page.locator('#editCompulsory').select_option(index=1)
            page.locator('#editChapter').select_option(index=1)
            page.locator('[data-editor-panel-target="content"]').click()
            page.locator('#editContent').fill('QSmith 浏览器验收：计算 $1+2$。')
            page.locator('#contentPreview .katex').first.wait_for()
            page.locator('[data-editor-panel-target="answer"]').click()
            page.locator('#editAnswerMarkdown').fill('答案：$1+2=3$。')
            page.locator('#answerPreview .katex').first.wait_for()
            with page.expect_response(lambda response: response.url.split('?')[0].endswith('/api/questions')
                                      and response.request.method == 'POST') as saved:
                page.locator('#saveQuestionBtn').click()
            assert saved.value.ok, saved.value.text()
            question_id = saved.value.json()['question']['id']
            page.keyboard.press('Escape')
            page.locator('#appNavPaper').click()
            page.wait_for_timeout(500)
            page.screenshot(path=str(tmp_path / 'paper-before-add.png'))
            page.locator('button.paper-cart-action').filter(has_text='加入试卷').first.click()
            page.wait_for_function('window.PaperStore.cart.length === 1')
            assert page.evaluate('window.PaperStore.cart[0].id') == question_id
            with page.expect_response('**/api/paper/save') as paper_saved:
                page.get_by_role('button', name='保存试卷', exact=True).click()
            assert paper_saved.value.ok, paper_saved.value.text()
            assert paper_saved.value.json()['status'] == 'success'
            page.locator('#appNavRecords').click()
            page.wait_for_function('Number(document.querySelector("#savedPaperTotalCount").textContent) === 1')
            page.screenshot(path=str(tmp_path / 'question-save.png'))
            assert not errors, errors
            stop(page)
            stopped = True
            start()
            stopped = False
            page.goto(url, wait_until='networkidle')
            page.wait_for_function('window.QSmithCourse?.active?.writable === true')
            persisted = page.request.get(url + f'/api/questions/{question_id}').json()
            assert persisted['content'] == 'QSmith 浏览器验收：计算 $1+2$。'
            assert persisted['answer_markdown'] == '答案：$1+2=3$。'
            page.locator('#appNavPaper').click()
            page.wait_for_function('window.PaperStore.cart.length === 1')
            page.locator('#appNavRecords').click()
            page.wait_for_function('Number(document.querySelector("#savedPaperTotalCount").textContent) === 1')
            assert not errors, errors
            stop(page)
            stopped = True
        finally:
            if not stopped:
                page.goto(url, wait_until='networkidle')
                stop(page)
            browser.close()
