"""Drag real images in an isolated running app; never write the user's database."""
import json
import os

from PIL import Image, ImageDraw
import pytest

from test_formula_review_browser import browser

pytestmark = pytest.mark.skipif(os.environ.get('QSMITH_TEST_BROWSER') != '1', reason='opt-in browser')


def _image_rect(page, selector):
    return page.evaluate(f"""(() => {{
        const node = document.querySelector('{selector}');
        if (!node) return null;
        const rect = node.getBoundingClientRect();
        return {{x: rect.x, y: rect.y, width: rect.width, height: rect.height}};
    }})()""")


def _wait_for_stable_element(page, selector):
    page.wait_for_function(f"""() => new Promise(resolve => {{
        let node = document.querySelector('{selector}');
        let stable = 0;
        const tick = () => {{
            const next = document.querySelector('{selector}');
            stable = next && next === node ? stable + 1 : 0;
            node = next;
            if (stable >= 3) resolve(Boolean(next));
            else requestAnimationFrame(tick);
        }};
        requestAnimationFrame(tick);
    }})""")


def _save_image_layout(page, qid, trigger):
    with page.expect_response(lambda response: response.url.endswith(
            f'/api/questions/{qid}/image_layouts')
            and response.request.method == 'POST') as response_info:
        trigger()
    assert response_info.value.ok


def test_drag_resize_persists_and_preserves_other_image_and_crop(browser, tmp_path):
    page = browser.page
    image = Image.new('RGB', (1000, 260), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((100, 30), 'Block', fill='black', font_size=34)
    draw.text((700, 30), 'Hanging object', fill='black', font_size=34)
    draw.ellipse((150, 140, 180, 170), fill='black')
    draw.ellipse((800, 140, 830, 170), fill='black')
    image.save(browser.root/'static/uploads/resize-a.png')
    image.save(browser.root/'static/uploads/resize-b.png')
    fixture = json.loads((browser.root/'formula-fixture.json').read_text())
    content = ('Compare the two objects.\n\n![](/static/uploads/resize-a.png)\n\n'
               'Draw the forces.\n\n![](/static/uploads/resize-b.png)\n\nExplain your answer.')
    page.evaluate("""data => {
        selectWorkspace('import', '导入中心');
        window.pdfPageImages=[data.fixture.page]; window.pdfPageNumbers=[31];
        window.currentPdfTaskId=data.fixture.id;
        replaceParsedQuestions([{content:data.content,answer_markdown:'',question_type:'detailed_answer'}]);
        renderParsedQuestionsList(parsedQuestionsData);
        document.getElementById('importPlaceholder').classList.add('hidden');
        document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
    }""", {'content': content, 'fixture': fixture})
    page.get_by_role('button', name='展开题文', exact=True).click()
    images = page.locator('#parsed-card-0 .card-content-preview img')
    images.first.wait_for()
    page.wait_for_function("Array.from(document.querySelectorAll('.card-content-preview img')).every(i=>i.complete&&i.naturalWidth)")
    images.nth(1).scroll_into_view_if_needed()
    first_width = images.first.bounding_box()['width']
    initial = images.nth(1).bounding_box()
    handle = page.get_by_role('button', name='拖拽调整配图大小').nth(1)
    box = handle.bounding_box()
    page.mouse.move(box['x']+12, box['y']+12)
    page.mouse.down()
    page.mouse.move(box['x']+180, box['y']+12, steps=12)
    page.mouse.up()
    enlarged = images.nth(1).bounding_box()
    assert enlarged['width'] > initial['width']+100
    assert enlarged['width']/enlarged['height'] == pytest.approx(1000/260, rel=.02)
    assert images.first.bounding_box()['width'] == pytest.approx(first_width, abs=1)
    width = page.evaluate("parsedQuestionsData[0].image_layouts['resize-b.png'].width_cm")
    assert width > 7
    assert page.locator('#pdfCropModal').is_hidden()  # Handle drag must not open recrop.
    assert page.evaluate("parsedQuestionsData[0].content") == content
    page.get_by_role('button', name='返回编辑', exact=True).click()
    page.get_by_role('button', name='展开题文', exact=True).click()
    assert images.nth(1).bounding_box()['width'] == pytest.approx(enlarged['width'], abs=1)
    # Round-trip the serialized save metadata through the production normalizer.
    assert page.evaluate("""() => ImageLayoutTools.normalize(
        JSON.parse(JSON.stringify(parsedQuestionsData[0].image_layouts)))['resize-b.png'].width_cm""") == width
    page.screenshot(path=str(tmp_path/'resized-desktop.png'), animations='disabled')
    handle.hover()
    page.screenshot(path=str(tmp_path/'resized-hover.png'), animations='disabled')
    page.set_viewport_size({'width':390,'height':844})
    images.nth(1).scroll_into_view_if_needed()
    page.screenshot(path=str(tmp_path/'resized-mobile.png'), animations='disabled')
    assert images.nth(1).bounding_box()['width'] <= 390
    assert page.evaluate("parsedQuestionsData[0].image_layouts['resize-b.png'].width_cm") == width
    page.set_viewport_size({'width':1500,'height':1000})
    # Keyboard users can adjust width and reset without changing the source.
    handle.focus()
    handle.press('ArrowLeft')
    assert page.evaluate("parsedQuestionsData[0].image_layouts['resize-b.png'].width_cm") < width
    handle.dblclick()
    assert page.evaluate("parsedQuestionsData[0].image_layouts['resize-b.png'].width_cm || null") is None
    assert images.nth(1).bounding_box()['width'] == pytest.approx(initial['width'], abs=1)
    images.nth(1).click()
    assert page.locator('#pdfCropModal').is_visible()
    page.evaluate("closePdfCropModal()")


def test_editor_tail_image_width_and_cancelled_drag(browser, tmp_path):
    page = browser.page
    Image.new('RGB', (800, 300), 'white').save(browser.root/'static/uploads/editor-resize.png')
    page.evaluate("""() => {
        selectWorkspace('bank', '题库管理');
        openNewQuestionEditor();
        FigureLayoutState.imageLayouts = {'editor-resize.png':{align:'center',size:'auto',width_cm:8}};
        const field=document.getElementById('editContent');
        field.value='Inspect this figure.\\n\\n![](/static/uploads/editor-resize.png)';
        field.dispatchEvent(new Event('input'));
    }""")
    image = page.locator('#contentPreview img')
    page.locator('#contentTabBtn-manual').click()
    image.wait_for(state='visible')
    page.wait_for_function("document.querySelector('#contentPreview img').naturalWidth > 0")
    handle = page.locator('#contentPreview .mb-image-resize-handle')
    handle.scroll_into_view_if_needed()
    box = handle.bounding_box()
    width = image.bounding_box()['width']
    page.mouse.move(box['x']+14, box['y']+14)
    page.mouse.down()
    page.mouse.move(box['x']+100, box['y']+14, steps=8)
    page.mouse.up()
    page.wait_for_function("FigureLayoutState.imageLayouts['editor-resize.png'].width_cm > 8")
    saved = page.evaluate("FigureLayoutState.imageLayouts['editor-resize.png'].width_cm")
    assert image.bounding_box()['width'] > width+60
    # Cancel a touch/pointer gesture without committing the intermediate preview.
    box = handle.bounding_box()
    page.mouse.move(box['x']+14, box['y']+14)
    page.mouse.down()
    page.mouse.move(box['x']-30, box['y']+14)
    handle.dispatch_event('pointercancel', {'pointerId':1})
    page.mouse.up()
    assert page.evaluate("FigureLayoutState.imageLayouts['editor-resize.png'].width_cm") == saved
    assert float(image.get_attribute('data-image-width-cm')) == saved
    page.screenshot(path=str(tmp_path/'resized-editor.png'), animations='disabled')
    page.evaluate("finishCloseQuestionEditorModal()")


def test_paper_preview_resize_persists_and_respects_print(browser, tmp_path):
    page = browser.page
    Image.new('RGB', (900, 300), 'white').save(browser.root/'static/uploads/paper-resize.png')
    page.reload()
    page.wait_for_function("typeof renderPaperCanvas === 'function'")
    page.evaluate("selectWorkspace('paper', '组卷排版工作台'); true")
    page.wait_for_function("PaperStore.activeWorkspace === 'paper' && !PaperStore.cartQuestionLoad.loading")
    qid = page.evaluate(r"""async () => {
        const form = new FormData();
        form.set('content', '观察下图并说明受力情况。\n\n![](/static/uploads/paper-resize.png)');
        form.set('question_type', 'detailed_answer');
        form.set('difficulty', 'normal');
        const response = await fetch('/api/questions', {method: 'POST', body: form});
        if (!response.ok) throw new Error('fixture question creation failed');
        const question = (await response.json()).question;
        PaperStore.questionsMap[question.id] = question;
        PaperStore.cart = [{id: question.id, score: 5, solution_space: 0}];
        renderPaperCanvas();
        return question.id;
    }""")
    image_selector = f'#a4PaperPreviewSheet .paper-q-item[data-qid="{qid}"] img'
    handle_selector = f'#a4PaperPreviewSheet .paper-q-item[data-qid="{qid}"] .mb-image-resize-handle'
    image = page.locator(image_selector).first
    image.wait_for()
    page.wait_for_function(
        f"(() => {{const img=document.querySelector('{image_selector}');"
        "return img && img.complete && img.naturalWidth > 0;})()")
    initial = _image_rect(page, image_selector)
    handle = page.locator(handle_selector).first
    handle.wait_for(state='attached')
    handle.scroll_into_view_if_needed()
    box = handle.bounding_box()
    page.mouse.move(box['x'] + 14, box['y'] + 14)
    page.mouse.down()
    page.mouse.move(box['x'] + 174, box['y'] + 14, steps=12)
    _save_image_layout(page, qid, page.mouse.up)

    key = 'paper-resize.png'
    page.wait_for_function(
        f"PaperStore.questionsMap[{qid}]?.image_layouts?.['{key}']?.width_cm > 6")
    width = page.evaluate(f"PaperStore.questionsMap[{qid}].image_layouts['{key}'].width_cm")
    zoom = page.evaluate("Number(document.getElementById('a4PaperPreviewSheet').dataset.paperPreviewZoom)")
    assert width == pytest.approx((initial['width'] + 160) / (96 / 2.54 * zoom), abs=1.0)
    page.wait_for_function(
        f"document.querySelector('{image_selector}')?.getAttribute('data-image-width-cm')")
    _wait_for_stable_element(page, image_selector)
    resized = page.locator(image_selector).first
    resized_box = _image_rect(page, image_selector)
    assert resized_box['width'] > initial['width'] + 50
    assert float(resized.get_attribute('data-image-width-cm')) == pytest.approx(width, abs=.01)
    sheet = _image_rect(page, '#a4PaperPreviewSheet .a4-paper-sheet')
    assert resized_box['x'] >= sheet['x']
    assert resized_box['x'] + resized_box['width'] <= sheet['x'] + sheet['width'] + 1

    page.emulate_media(media='print')
    assert page.locator(handle_selector).first.is_hidden()
    page.emulate_media(media='screen')

    handle = page.locator(handle_selector).first
    handle.focus()
    _save_image_layout(page, qid, lambda: page.keyboard.press('ArrowLeft'))
    page.wait_for_function(
        f"PaperStore.questionsMap[{qid}].image_layouts['{key}'].width_cm < {width}")
    smaller = page.evaluate(f"PaperStore.questionsMap[{qid}].image_layouts['{key}'].width_cm")
    assert smaller == pytest.approx(width - .25, abs=.02)
    _wait_for_stable_element(page, image_selector)
    page.wait_for_function("document.activeElement?.classList.contains('mb-image-resize-handle')")
    _save_image_layout(page, qid, lambda: page.keyboard.press('ArrowLeft'))
    page.wait_for_function(
        f"PaperStore.questionsMap[{qid}].image_layouts['{key}'].width_cm < {smaller}")
    _wait_for_stable_element(page, image_selector)
    saved = page.evaluate(f"PaperStore.questionsMap[{qid}].image_layouts['{key}'].width_cm")

    page.reload()
    page.wait_for_function("typeof renderPaperCanvas === 'function'")
    page.evaluate("selectWorkspace('paper', '组卷排版工作台'); true")
    page.wait_for_load_state('networkidle')
    page.evaluate(f"""async () => {{
        await renderPaperWorkspace();
        const question = await fetch('/api/questions/{qid}').then(response => response.json());
        PaperStore.questionsMap[question.id] = question;
        PaperStore.cart = [{{id: question.id, score: 5, solution_space: 0}}];
        renderPaperCanvas();
        return true;
    }}""")
    page.wait_for_function(
        f"Number(document.querySelector('{image_selector}')?.dataset.imageWidthCm) > 1")
    _wait_for_stable_element(page, image_selector)
    restored = page.evaluate(f"Number(document.querySelector('{image_selector}').dataset.imageWidthCm)")
    assert restored == pytest.approx(saved, abs=.01)
    assert page.locator(handle_selector).first.is_visible()

    page.evaluate("renderPaperCanvas(); true")
    _wait_for_stable_element(page, image_selector)
    _save_image_layout(page, qid, lambda: page.locator(handle_selector).first.dblclick())
    page.wait_for_function(
        f"!PaperStore.questionsMap[{qid}]?.image_layouts?.['{key}']?.width_cm")
    page.wait_for_function(
        f"document.querySelector('{image_selector}') && "
        f"!document.querySelector('{image_selector}').hasAttribute('data-image-width-cm')")
    _wait_for_stable_element(page, image_selector)
    assert _image_rect(page, image_selector)['width'] == pytest.approx(initial['width'], abs=2)
    page.screenshot(path=str(tmp_path/'resized-paper.png'), animations='disabled')
