from test_formula_review_browser import browser, pytestmark


def test_bank_basket_and_paper_share_selection(browser, tmp_path):
    page = browser.page
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.wait_for_selector('#appNavBank')
    assert page.locator('html.theme-ink').count() == 1
    page.evaluate(r"""async () => {
        for (const [type, difficulty, content] of [
            ['single_choice', 'easy', '已知集合 $A=\\{1,2,3\\}$，则 $A$ 的子集个数为（　）。'],
            ['detailed_answer', 'hard', '已知函数 $f(x)=x^3-3x+1$，求函数的单调区间与极值。']
        ]) {
            const data = new FormData();
            data.set('content', content);
            data.set('question_type', type);
            data.set('difficulty', difficulty);
            const response = await fetch('/api/questions', {method:'POST', body:data});
            if (!response.ok) throw new Error(await response.text());
        }
    }""")
    page.locator('#appNavBank').click()
    page.evaluate('loadQuestions()')
    cards = page.locator('#questionsList .bank-question-card')
    for text in ('已知集合', '已知函数'):
        cards.filter(has_text=text).locator('.bank-cart-toggle').click()
    page.wait_for_function("document.querySelector('#bankBasketScore').textContent === '17'")
    assert page.locator('#bankBasketCount').inner_text() == '2'
    assert page.locator('#bankBasketHard').inner_text() == '1'
    assert '$' not in page.locator('#bankBasketList').inner_text()
    for mode in ('compact', 'table', 'card'):
        page.locator(f'#bankViewSwitcher [data-bank-view="{mode}"]').click()
        assert cards.first.locator('.bank-cart-toggle[aria-pressed=true]').is_visible()
    page.locator('#bankBatchToggle').click()
    assert not cards.first.locator('.bank-cart-toggle').is_visible()
    page.locator('#bankBatchExitBtn').click()
    page.screenshot(path=str(tmp_path / 'bank.png'), animations='disabled')
    cards.filter(has_text='已知函数').locator('.bank-read-detail').click()
    page.wait_for_selector('#bankWorkspaceSection.bank-detail-open #previewSection')
    page.locator('.bank-detail-back').click()
    page.locator('#bankBasketPaper').click()
    page.wait_for_selector('body[data-workspace="paper"]')
    assert page.evaluate('PaperStore.cart.length') == 2
    page.evaluate("changeTheme('indigo')")
    page.reload()
    page.wait_for_selector('html.theme-indigo')
    page.locator('#appNavBank').click()
    page.wait_for_function("document.querySelector('#bankBasketScore').textContent === '17'")
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('#bankBasket').bounding_box()['y'] < page.locator('#appNavigation').bounding_box()['y']
    assert not page.locator('#bankBasketBody').is_visible()
    page.locator('#bankBasketToggle').click()
    page.locator('#bankBasketList button').first.click()
    assert page.locator('#bankBasketCount').inner_text() == '1'
    assert page.evaluate('PaperStore.cart.length') == 1
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('#bankBasketClear').click()
    assert page.locator('#bankBasketScore').inner_text() == '0'
    assert page.locator('#bankBasketList li').count() == 0
    assert page.evaluate('PaperStore.cart.length') == 0
