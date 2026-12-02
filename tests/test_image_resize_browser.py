"""Drag real images in an isolated running app; never write the user's database."""
import json
import os

from PIL import Image, ImageDraw
import pytest

from test_formula_review_browser import browser

pytestmark = pytest.mark.skipif(os.environ.get('QSMITH_TEST_BROWSER') != '1', reason='opt-in browser')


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
