from test_formula_review_browser import browser, pytestmark


def test_studio_layout_respects_existing_preferences(browser):
    page = browser.page
    page.set_default_timeout(6000)
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.wait_for_function('window.QSmithCourse?.active?.courseId')
    page.evaluate("""() => {
        localStorage.setItem('qsmith_v4_theme_color', 'obsidian');
        localStorage.setItem('qsmith_v4_dark_mode', 'true');
        localStorage.setItem('qsmith_v4_active_course', 'ap_physics_c_mechanics');
    }""")
    question_requests = []
    page.on('request', lambda request: question_requests.append(request.url)
            if '/api/questions?' in request.url else None)
    page.reload(wait_until='networkidle')
    page.wait_for_function("window.QSmithCourse?.active?.courseId === 'ap_physics_c_mechanics'")
    assert question_requests
    assert all('course_id=ap_physics_c_mechanics' in url for url in question_requests)
    assert page.locator('html.dark.theme-obsidian').count() == 1
    assert page.locator('#dashboardOpenBank').is_visible()
    assert page.locator('#appNavBank svg').is_visible()
    page.locator('#dashboardOpenBank').click()
    page.wait_for_selector('#bankBasket')
    page.locator('#bankQuickType').select_option('single_choice')
    assert page.locator('#filterType').input_value() == 'single_choice'
    page.locator('.bank-filter-toggle').click()
    page.locator('#clearBankFiltersBtn').click()
    assert page.locator('#bankQuickType').input_value() == ''
    page.keyboard.press('Escape')
    page.locator('#navSizeToggle').click()
    page.wait_for_function("document.querySelector('#appNavigation').offsetWidth < 100")
    page.locator('#appNavImport').click()
    page.wait_for_selector('#importInputPane')
    page.locator('#appNavPaper').click()
    page.wait_for_selector('.paper-library-column')
    page.locator('#appNavRecords').click()
    page.wait_for_selector('#savedPaperSearch')
    assert page.locator('#savedPaperTotalCount').is_visible()
    page.locator('#navSizeToggle').click()
    page.locator('#appNavSettings').click()
    page.locator('#btn-settings-transfer').click()
    page.wait_for_selector('#settings-tab-transfer')
    page.keyboard.press('Escape')
    page.wait_for_selector('#settingsModal', state='hidden')
    page.locator('#appNavBank').click()
    for width in (1024, 820):
        page.set_viewport_size({'width': width, 'height': 844})
        assert page.locator('#sidebarSection').bounding_box()['width'] > 400
    page.set_viewport_size({'width': 390, 'height': 844})
    page.wait_for_selector('#appContentShell #appCourseSelect')
    assert page.locator('#appNavigation').bounding_box()['width'] == 390
    for target in ('Dashboard', 'Bank', 'Import', 'Paper', 'Records'):
        page.locator('#appNav' + target).click()
        page.wait_for_selector(f'body[data-workspace="{target.lower()}"]')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), target
    assert page.evaluate("localStorage.getItem('qsmith_v4_theme_color')") == 'obsidian'
    assert page.evaluate("localStorage.getItem('qsmith_v4_active_course')") == 'ap_physics_c_mechanics'


def test_slow_category_response_cannot_replace_new_course(browser):
    page = browser.page
    page.set_default_timeout(6000)
    page.wait_for_load_state('networkidle')
    page.evaluate("""() => {
        const fetchCurrent = window.fetch;
        window.fetch = async (...args) => {
            const response = await fetchCurrent(...args);
            if (response.url.includes('/api/categories?') && response.url.includes('course_id=ap_physics_c_mechanics')) {
                await new Promise(resolve => { window.releaseCategories = resolve; });
            }
            return response;
        };
        window.pendingCourse = window.QSmithCourse.switchCourse('ap_physics_c_mechanics');
    }""")
    page.wait_for_function('!!window.releaseCategories')
    page.evaluate("window.QSmithCourse.switchCourse('cn_hs_math')")
    categories = page.locator('#editCompulsory').inner_text()
    page.evaluate('window.releaseCategories(); window.pendingCourse')
    assert page.locator('#editCompulsory').inner_text() == categories
