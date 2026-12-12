"""Actual offline UI acceptance. Uses the shared isolated browser/app fixture."""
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

from test_preview_browser import Browser
from qsmith.questions.formula_notices import separate_formula_notices


pytestmark = pytest.mark.skipif(os.environ.get('QSMITH_TEST_BROWSER') != '1', reason='opt-in browser')


@pytest.fixture(scope='module')
def browser(tmp_path_factory):
    """Real app and Chromium, with private data and an optional Playwright driver."""
    from playwright.sync_api import sync_playwright
    source = Path(__file__).resolve().parents[1]
    root = tmp_path_factory.mktemp('formula-browser')
    shutil.copy2(source / 'main.py', root / 'main.py')
    for directory in ('qsmith', 'templates', 'static'):
        shutil.copytree(source / directory, root / directory,
                        ignore=shutil.ignore_patterns('__pycache__', 'uploads', 'test_uploads', '*.pyc'))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    # Only the upstream AI reply is simulated. Crop and OCR HTTP handlers run normally.
    (root / 'formula_browser_server.py').write_text(r'''
import json
from pathlib import Path
import sys
import pymupdf
import uvicorn
import qsmith.app as core
from qsmith.ai.ai_providers import resolve_ocr_provider
provider = resolve_ocr_provider('siliconflow', {
    'SILICONFLOW_API_KEY': 'isolated-test', 'SILICONFLOW_OCR_MODEL': 'Qwen/Qwen3.8-27B'})
core.resolve_ocr_provider = lambda *_a, **_k: provider
class Reply:
    status_code = 200
    def json(self):
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': r'\(d_2 > d_1\)'}}]}
def post(config, payload, **kwargs):
    assert config is provider
    assert payload['messages'][0]['content'][0]['text'] == core.FORMULA_ONLY_OCR_PROMPT
    Path('formula-request.json').write_text(json.dumps(payload), encoding='utf-8')
    return Reply()
core.post_chat_completion = post
task_id = 'cab0eab1-289d-4de9-a8ca-babc4231e532'
with pymupdf.open() as pdf:
    for _ in range(31):
        pdf.new_page(width=600, height=800)
    pdf[30].insert_text((60, 90), 'Two blocks start from rest at the same height.', fontsize=18)
    pdf[30].insert_text((60, 155), 'A. d2 < d1', fontsize=24)
    pdf[30].insert_text((60, 235), 'B. d2 > d1', fontsize=24)
    pdf.save('formula-original.pdf')
    page_name = f'pdf_page_{task_id}_30.png'
    pdf[30].get_pixmap(dpi=150).save(str(Path(core.TMP_UPLOAD_DIR) / page_name))
page_url = f'/{core.UPLOAD_DIR_REL}/tmp/{page_name}'
core.DOCUMENT_TASKS.create(task_id, document_type='pdf', status='completed',
                           page_numbers=[31], page_images=[page_url],
                           pdf_source_pages=[{'page_number': 31,
                               'markdown': 'Two blocks start from rest at the same height. A. d2 < d1 B. d2 > d1'}])
Path('formula-fixture.json').write_text(json.dumps({'id': task_id, 'page': page_url}))
uvicorn.run(core.app, host='127.0.0.1', port=int(sys.argv[1]))
''', encoding='utf-8')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with (root / 'server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([sys.executable, 'formula_browser_server.py', str(port)],
                                  cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            url = f'http://127.0.0.1:{port}'
            for _ in range(200):
                try:
                    with opener.open(url + '/healthz', timeout=1) as reply:
                        if json.load(reply).get('ready'):
                            break
                except OSError:
                    time.sleep(.1)
            else:
                pytest.fail((root / 'server.log').read_text(encoding='utf-8'))
            with sync_playwright() as driver:
                chromium = driver.chromium.launch(executable_path=os.environ.get('MATHBANK_BROWSER_EXECUTABLE'),
                                                  headless=True)
                page = chromium.new_page(viewport={'width': 1500, 'height': 1000})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                class ActualBrowser(Browser):
                    def command(self, *args, source=None):
                        command, *values = args
                        if command == 'eval':
                            return {'result': page.evaluate(source)}
                        if command == 'wait':
                            page.wait_for_function(values[1])
                        elif command == 'click':
                            page.locator(values[0]).first.click()
                        elif command == 'fill':
                            page.locator(values[0]).fill(values[1])
                        elif command == 'scrollintoview':
                            page.locator(values[0]).first.scroll_into_view_if_needed()
                        elif command == 'screenshot':
                            page.screenshot(path=values[0], animations='disabled')
                        else:
                            raise AssertionError(args)
                    def settle(self):
                        page.wait_for_timeout(100)
                instance = ActualBrowser(None, 'formula-review')
                instance.root = root
                instance.page = page
                page.goto(url)
                page.wait_for_function("typeof renderParsedQuestionsList === 'function'")
                yield instance
                chromium.close()
                assert not errors, errors
        finally:
            server.terminate()
            server.wait(timeout=20)


def load_question(browser):
    fixture = json.loads((browser.root / 'formula-fixture.json').read_text())
    browser.evaluate('window.pdfPageImages = ' + json.dumps([fixture['page']]) + '; true')
    browser.evaluate('window.currentPdfTaskId = ' + json.dumps(fixture['id']) + '; window.pdfPageNumbers=[31]; true')
    question = {
        'content': r'''Two blocks start from rest at the same height $h$. Which statement is correct?
\begin{choices}
\item $d_2 < d_1$ [公式待核对] because block 2 reaches its maximum speed later.
\item $d_2 < d_1$ [公式待核对] because block 2 has a lower maximum speed.
\item $d_2 = d_1$ because both blocks have the same mass.
\end{choices}''',
        'answer_markdown': r'The distance is $d_2 < d_1$ [公式待核对].',
        'question_type': 'choice',
        'source_review': {'source_pages': [31]},
    }
    separate_formula_notices([question])
    browser.evaluate('''(() => {
        closeParsedFormulaReview();
        selectWorkspace('import', '导入中心');
        replaceParsedQuestions([''' + json.dumps(question) + ''']);
        renderParsedQuestionsList(parsedQuestionsData);
        document.getElementById('importPlaceholder').classList.add('hidden');
        document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
        return true;
    })()''')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 3")
    return question


def test_accept_edit_duplicate_and_answer_occurrences(browser, tmp_path):
    question = load_question(browser)
    browser.command('scrollintoview', '#parsed-card-0 .formula-review-pending')
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    assert browser.evaluate("!!document.querySelector('.formula-review-popover .katex')")
    browser.command('screenshot', str(tmp_path / 'formula-review-popover.png'))
    browser.command('click', '.formula-review-popover .formula-review-accept')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 2")
    assert browser.evaluate('parsedQuestionsData[0].content') == question['content']
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notices.map(n=>n.confirmed_by || null)') == ['user', None, None]
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-edit')
    browser.command('fill', '.formula-review-popover .formula-review-editor textarea', 'd_2 > d_1')
    assert browser.evaluate("document.querySelector('.formula-review-popover .formula-review-preview annotation').textContent") == 'd_2 > d_1'
    browser.command('click', '.formula-review-popover .formula-review-accept')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 1")
    content = browser.evaluate('parsedQuestionsData[0].content')
    assert content.count('$d_2 < d_1$') == 1 and content.count('$d_2 > d_1$') == 1
    browser.command('click', '#parsed-card-0 .card-answer-preview .formula-review-pending')
    browser.command('click', '.formula-review-edit')
    browser.command('fill', '.formula-review-popover .formula-review-editor textarea', 'd_2 = d_1')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 0")
    assert browser.evaluate('parsedQuestionsData[0].content') == content
    assert browser.evaluate('parsedQuestionsData[0].answer_markdown') == 'The distance is $d_2 = d_1$ .'
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notice_required') is False


def test_pdf_crop_candidate_retry_and_stale_response(browser, tmp_path):
    load_question(browser)
    fixture = json.loads((browser.root / 'formula-fixture.json').read_text())
    from PIL import Image, ImageDraw
    uploads = browser.root / 'static' / 'uploads'
    uploads.mkdir(exist_ok=True)
    image = Image.new('RGB', (600, 800), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((60, 70), 'Original PDF page 31 - two blocks', fill='black', font_size=24)
    draw.text((60, 140), 'A. d2 < d1', fill='black', font_size=24)
    draw.text((60, 220), 'B. d2 > d1', fill='black', font_size=24)
    image.save(uploads / 'formula-source.png')
    image.crop((55, 130, 240, 180)).save(uploads / 'formula-crop.png')
    browser.evaluate(r'''(() => {
        window.pdfPageImages = ['/static/uploads/formula-source.png'];
        window.pdfPageNumbers = [31];
        window.currentPdfTaskId = ''' + json.dumps(fixture['id']) + ''';
        window.__formulaFetch = window.fetch;
        window.__formulaRequests = [];
        window.fetch = async (url, options={}) => {
            if(url === '/api/ai/manual-crop-pdf') {
                window.__formulaRequests.push(JSON.parse(options.body));
                return new Response(JSON.stringify({status:'success',image_path:'/static/uploads/formula-crop.png'}));
            }
            if(url === '/api/ocr') {
                window.__formulaRequests.push({formula_only: options.body.get('formula_only')});
                if(window.__delayFormula) await new Promise(resolve => window.__releaseFormula = resolve);
                return new Response(JSON.stringify({status:'success',latex:'d_2 > d_1'}));
            }
            return window.__formulaFetch(url, options);
        };
        return true;
    })()''')
    try:
        browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
        browser.command('click', '.formula-review-crop')
        browser.command('wait', '--fn', "document.getElementById('pdfCropActiveImage').naturalWidth > 0")
        browser.command('wait', '--fn', "window.activePdfCropSession?.autoFocus === true")
        assert browser.evaluate('window.activePdfCropSession.focusRegion.pageIndex') == 0
        browser.command('wait', '--fn', "parseInt(document.getElementById('pdfZoomFactorText').textContent) > 100")
        assert '31' in browser.evaluate("document.getElementById('pdfCropPageIndicator').textContent")
        assert browser.evaluate("document.getElementById('pdfCropTargetField').disabled")
        # Dispatch normal pointer geometry through the existing drag handlers.
        drag_crop(browser)
        browser.command('click', '#pdfCropConfirmBtn')
        browser.command('wait', '--fn', "!document.getElementById('pdfFormulaReviewResult').hidden")
        assert browser.evaluate("!!document.querySelector('#pdfFormulaReviewPreview .katex')")
        assert browser.evaluate('window.__formulaRequests[0].page_index') == 30
        assert browser.evaluate('window.__formulaRequests[1].formula_only') == 'true'
        browser.command('screenshot', str(tmp_path / 'formula-pdf-candidate.png'))
        browser.command('click', '#pdfFormulaReviewRetry')
        assert browser.evaluate("document.getElementById('pdfCropConfirmBtn').disabled")
        drag_crop(browser)
        browser.command('click', '#pdfCropConfirmBtn')
        browser.command('wait', '--fn', "!document.getElementById('pdfFormulaReviewResult').hidden")
        browser.command('fill', '#pdfFormulaReviewCandidate', 'd_2 = d_1')
        browser.command('click', '#pdfFormulaReviewApply')
        browser.command('wait', '--fn', "document.getElementById('pdfCropModal').classList.contains('hidden')")
        assert browser.evaluate('parsedQuestionsData[0].content.includes("$d_2 = d_1$")')
        assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notices[0].confirmed_by || null') is None
        assert browser.evaluate('parsedQuestionsData[0].image_paths || []') == []
        browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
        browser.command('click', '.formula-review-crop')
        browser.evaluate('window.__delayFormula = true; true')
        drag_crop(browser)
        browser.command('click', '#pdfCropConfirmBtn')
        browser.command('wait', '--fn', 'typeof window.__releaseFormula === "function"')
        browser.command('click', '#pdfCropModal [data-modal-close]')
        before = browser.evaluate('parsedQuestionsData[0].content')
        browser.evaluate('window.__releaseFormula(); true')
        browser.settle()
        assert browser.evaluate('parsedQuestionsData[0].content') == before
        assert browser.evaluate("document.getElementById('pdfFormulaReviewResult').hidden")
    finally:
        browser.evaluate('window.fetch = window.__formulaFetch; window.__delayFormula=false; closePdfCropModal(); true')


def drag_crop(browser):
    browser.page.wait_for_function("getComputedStyle(document.getElementById('pdfCropModal')).opacity === '1'")
    box = browser.page.locator('#pdfCropActiveImage').bounding_box()
    browser.page.mouse.move(box['x'] + box['width'] * .08, box['y'] + box['height'] * .16)
    browser.page.mouse.down()
    browser.page.mouse.move(box['x'] + box['width'] * .45, box['y'] + box['height'] * .23, steps=8)
    browser.page.mouse.up()
    browser.command('wait', '--fn', "!document.getElementById('pdfCropConfirmBtn').disabled")


def test_duplicate_deletion_and_existing_visual_verification(browser):
    load_question(browser)
    browser.evaluate(r'''(() => {
        const q = {content:'$x$ $x$', answer_markdown:'', source_review:{
            required:true, formula_notices:[
                {field:'content',formula:'x',formula_range:[1,2],formula_source:'$x$ $x$'},
                {field:'content',formula:'x',formula_range:[5,6],formula_source:'$x$ $x$'}]}};
        replaceParsedQuestions([q]); renderParsedQuestionsList(parsedQuestionsData);
    })()''')
    browser.command('click', '.card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    field = browser.page.locator('.card-content-textarea')
    field.focus()
    field.evaluate('(element) => element.setSelectionRange(0, 4)')
    browser.page.keyboard.press('Backspace')
    assert field.input_value() == '$x$'
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notices[0].confirmed_by || null') is None
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notice_required') is True
    browser.command('click', '.card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    # Programmatic whole-value updates lack an edit range and must not transfer approval.
    assert browser.evaluate(r'''(() => {
        const q = {source_review:{formula_notices:[{field:'content',formula:'x',
            formula_range:[1,2],formula_source:'$x$ $x$',confirmed_by:'user'}]}};
        syncParsedFormulaBindings(q,'content','$x$');
        return q.source_review.formula_notice_required && q.source_review.formula_notices[0].binding_lost;
    })()''')
    browser.evaluate(r'''(() => {
        const q = {content:'$x$', answer_markdown:'', source_review:{
            required:false, verified_by:'vision', formula_notice_required:false,
            formula_notices:[{field:'content',formula:'x',formula_range:[1,2],formula_source:'$x$'}]}};
        replaceParsedQuestions([q]); renderParsedQuestionsList(parsedQuestionsData);
    })()''')
    assert browser.page.locator('.formula-review-pending').count() == 0
    assert browser.evaluate('parsedQuestionsData[0].source_review.required') is False
    field.fill('$y$')
    assert browser.page.locator('.formula-review-pending').count() == 1
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notice_required') is True


def test_legacy_notice_localization_and_invalid_edit(browser):
    load_question(browser)
    browser.evaluate(r'''(() => {
        const q = {content:'First $x$ and second $x$.',answer_markdown:'',source_review:{
            required:true,formula_notices:[{field:'content',formula:'$x$',message:'公式待核对'}]}};
        replaceParsedQuestions([q]); renderParsedQuestionsList(parsedQuestionsData);
    })()''')
    assert browser.page.locator('.formula-review-pending').count() == 0
    assert browser.page.locator('.formula-review-unresolved').count() == 1
    browser.command('click', '.formula-review-unresolved')
    browser.page.locator('.card-content-preview .formula-review-inline').nth(1).click()
    browser.command('click', '.formula-review-edit')
    editor = browser.page.locator('.formula-review-popover textarea')
    editor.fill(r'\frac{')
    assert browser.page.locator('.formula-review-popover .formula-review-accept').is_disabled()
    editor.fill('z')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    assert browser.page.locator('.card-content-textarea').input_value() == 'First $x$ and second $z$.'
    assert browser.page.locator('.formula-review-unresolved').count() == 0
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notice_required') is False


def test_edit_tracking_keyboard_and_responsive_appearance(browser, tmp_path):
    load_question(browser)
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 2")
    field = browser.page.locator('#parsed-card-0 .card-content-textarea')
    original = field.input_value()
    field.fill('😀 Review this question. ' + original)
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 2")
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-edit')
    browser.command('fill', '.formula-review-popover textarea', r'\frac{d_2}{d_1}=2')
    browser.command('click', '.formula-review-popover .formula-review-accept')
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 1")
    assert field.input_value().count('$d_2 < d_1$') == 1
    assert r'$\frac{d_2}{d_1}=2$' in field.input_value()
    # Editing an already accepted expression reopens that occurrence for review.
    field.fill(field.input_value().replace('$d_2 < d_1$', '$d_2 > d_1$'))
    browser.command('wait', '--fn', "document.querySelectorAll('.formula-review-pending').length === 2")
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    browser.page.keyboard.press('Escape')
    assert browser.page.locator('.formula-review-popover').count() == 0
    browser.page.keyboard.press('Enter')
    assert browser.page.locator('.formula-review-popover').count() == 1
    browser.page.keyboard.press('Escape')
    browser.page.set_viewport_size({'width': 390, 'height': 844})
    browser.command('click', '#parsed-card-0 .card-answer-preview .formula-review-pending')
    browser.command('click', '.formula-review-edit')
    box = browser.page.locator('.formula-review-popover').bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 390
    assert box['y'] >= 0 and box['y'] + box['height'] <= 844
    browser.command('screenshot', str(tmp_path / 'formula-mobile-edit.png'))
    browser.page.keyboard.press('Escape')
    browser.page.set_viewport_size({'width': 1500, 'height': 1000})
    browser.evaluate("document.documentElement.classList.add('dark'); true")
    browser.command('click', '#parsed-card-0 .card-answer-preview .formula-review-pending')
    browser.command('click', '.formula-review-edit')
    browser.command('screenshot', str(tmp_path / 'formula-dark-edit.png'))
    assert browser.evaluate("""(() => {
        const probe = document.createElement('div');
        probe.style.background = 'var(--ui-panel)';
        document.body.appendChild(probe);
        const expected = getComputedStyle(probe).backgroundColor;
        probe.remove();
        return getComputedStyle(document.querySelector('.formula-review-popover')).backgroundColor === expected;
    })()""")
    browser.page.keyboard.press('Escape')
    browser.evaluate("document.documentElement.classList.remove('dark'); true")


def test_actual_pdf_crop_and_formula_ocr_http_pipeline(browser, tmp_path):
    load_question(browser)
    fixture = json.loads((browser.root / 'formula-fixture.json').read_text())
    browser.evaluate('window.pdfPageImages = ' + json.dumps([fixture['page']]) + '; true')
    browser.evaluate('window.currentPdfTaskId = ' + json.dumps(fixture['id']) + '; window.pdfPageNumbers=[31]; true')
    before = browser.page.locator('#parsed-card-0 .card-content-textarea').input_value()
    browser.command('click', '#parsed-card-0 .card-content-preview .formula-review-pending')
    browser.command('click', '.formula-review-crop')
    browser.command('wait', '--fn', "document.getElementById('pdfCropActiveImage').naturalWidth > 0")
    drag_crop(browser)
    browser.command('click', '#pdfCropConfirmBtn')
    browser.command('wait', '--fn', "!document.getElementById('pdfFormulaReviewResult').hidden")
    assert browser.page.locator('#pdfCropModalContent').is_hidden()
    assert browser.page.locator('#pdfFormulaReviewCandidate').input_value() == 'd_2 > d_1'
    assert (browser.root / 'formula-request.json').exists()
    assert not list((browser.root / 'static' / 'uploads').glob('ocr_original_*'))
    browser.command('screenshot', str(tmp_path / 'actual-pdf-formula-recognition.png'))
    browser.evaluate("document.documentElement.classList.add('dark'); true")
    browser.command('screenshot', str(tmp_path / 'actual-pdf-formula-dark.png'))
    browser.evaluate("document.documentElement.classList.remove('dark'); true")
    browser.page.set_viewport_size({'width': 390, 'height': 844})
    browser.page.locator('#pdfFormulaReviewApply').scroll_into_view_if_needed()
    assert browser.page.locator('#pdfFormulaReviewApply').evaluate("""element => {
        const box = element.getBoundingClientRect();
        return box.top >= 0 && box.bottom <= innerHeight &&
            element.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
    }""")
    browser.command('screenshot', str(tmp_path / 'actual-pdf-formula-mobile.png'))
    browser.page.set_viewport_size({'width': 1500, 'height': 1000})
    browser.command('click', '#pdfFormulaReviewApply')
    browser.command('wait', '--fn', "!!document.querySelector('.formula-review-popover')")
    assert browser.page.locator('#parsed-card-0 .card-content-textarea').input_value() == before.replace('$d_2 < d_1$', '$d_2 > d_1$', 1)
    browser.command('click', '.formula-review-popover .formula-review-accept')
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notices[0].confirmed_by') == 'user'
    assert browser.evaluate('parsedQuestionsData[0].image_paths') == []


def test_original_content_and_answer_screenshot_buttons(browser, tmp_path):
    fixture = json.loads((browser.root / 'formula-fixture.json').read_text())
    browser.evaluate('window.pdfPageImages = ' + json.dumps([fixture['page']]) + '; true')
    browser.evaluate('window.currentPdfTaskId = ' + json.dumps(fixture['id']) + '; window.pdfPageNumbers=[31]; true')
    load_question(browser)
    content = browser.page.locator('.card-content-textarea')
    answer = browser.page.locator('.card-answer-textarea')
    before_content, before_answer = content.input_value(), answer.input_value()
    browser.page.get_by_role('button', name='答案截图', exact=True).click()
    browser.command('wait', '--fn', "document.getElementById('pdfCropActiveImage').naturalWidth > 0")
    assert browser.page.locator('#pdfCropTargetField').input_value() == 'answer_markdown'
    assert browser.page.locator('#pdfFormulaReviewResult').is_hidden()
    assert '31' in browser.page.locator('#pdfCropPageIndicator').inner_text()
    drag_crop(browser)
    browser.command('screenshot', str(tmp_path / 'original-answer-pdf-crop.png'))
    browser.command('click', '#pdfCropConfirmBtn')
    browser.command('wait', '--fn', "document.getElementById('pdfCropModal').classList.contains('hidden')")
    assert content.input_value() == before_content
    assert before_answer in answer.input_value()
    assert '![' in answer.input_value()
    after_answer = answer.input_value()
    browser.page.get_by_role('button', name='题干截图', exact=True).click()
    drag_crop(browser)
    browser.command('click', '#pdfCropConfirmBtn')
    browser.command('wait', '--fn', "document.getElementById('pdfCropModal').classList.contains('hidden')")
    assert before_content in content.input_value()
    assert '![' in content.input_value()
    assert answer.input_value() == after_answer


def test_expand_long_question_and_review_without_losing_edits(browser, tmp_path):
    load_question(browser)
    content = browser.page.locator('.card-content-textarea')
    answer = browser.page.locator('.card-answer-textarea')
    content.focus()
    browser.page.keyboard.press('Control+Home')
    browser.page.keyboard.insert_text('This is a longer calculation question with several steps. ' * 25)
    before_content, before_answer = content.input_value(), answer.input_value()
    preview = browser.page.locator('.parsed-card-preview')
    original_width = preview.bounding_box()['width']
    browser.page.get_by_role('button', name='展开题文', exact=True).click()
    assert content.is_hidden()
    assert preview.bounding_box()['width'] > original_width * 1.5
    browser.page.locator('.card-content-preview .formula-review-pending').first.click()
    browser.page.get_by_role('button', name='接受', exact=True).click()
    browser.command('screenshot', str(tmp_path / 'expanded-question-review.png'))
    browser.page.get_by_role('button', name='返回编辑', exact=True).click()
    assert content.is_visible()
    assert content.input_value() == before_content
    assert answer.input_value() == before_answer
    assert browser.evaluate('parsedQuestionsData[0].source_review.formula_notices[0].confirmed_by') == 'user'
