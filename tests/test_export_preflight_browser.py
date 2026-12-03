"""Real local export blocking without persisted preflight history UI."""
import json
from pathlib import Path

from PIL import Image
from test_preview_browser import browser, pytestmark  # noqa: F401


def test_missing_image_blocks_bundle_without_preflight_history_panel(browser, tmp_path):
    path = browser.root / 'static' / 'uploads' / 'preflight-browser.png'
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (120, 80), 'white').save(path)
    question = browser.evaluate(r"""(async () => {
        const form = new FormData();
        form.set('content', '预检浏览器合成题。\n\n![合成图](/static/uploads/preflight-browser.png)');
        form.set('question_type', 'detailed_answer');
        form.set('difficulty', 'normal');
        const response = await fetch('/api/questions', {method:'POST', body:form});
        const data=await response.json();
        if(!response.ok)throw new Error(JSON.stringify(data));
        return data.question;
    })()""")
    path.unlink()  # Only this disposable fixture asset is removed.
    browser.evaluate("""(() => {
        const q=%s;
        PaperStore.cart=[{id:q.id,score:5,solution_space:0}];
        PaperStore.questionsMap[q.id]=q;
        Object.assign(PaperStore.meta,{paper_type:'exam',show_secret:false,show_notice:false});
        localStorage.removeItem('qsmith_paper_export_preflights');
        localStorage.removeItem('mathbank_paper_export_preflights');
        window.__preflightTestToasts=[];
        window.showToast=(message,kind)=>window.__preflightTestToasts.push({message,kind});
        renderPaperCanvas();
        return true;
    })()""" % json.dumps(question))
    browser.settle()
    browser.evaluate('exportPaperBundle().then(()=>true)')
    result = browser.evaluate("""(() => ({
        panel: Boolean(document.getElementById('paperExportPreflightStatus')),
        history: localStorage.getItem('qsmith_paper_export_preflights'),
        legacyHistory: localStorage.getItem('mathbank_paper_export_preflights'),
        cart: PaperStore.cart.map(q=>q.id),
        toasts: window.__preflightTestToasts
    }))()""")
    assert result['panel'] is False
    assert result['history'] is None
    assert result['legacyHistory'] is None
    assert result['cart'] == [question['id']]
    assert any(item['kind'] == 'error' for item in result['toasts'])
    assert not any('.pdf' in str(p) for p in browser.root.glob('*.pdf'))
    (tmp_path / 'preflight-browser-result.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2)
    )
    browser.command('screenshot', str(tmp_path / 'preflight-browser-report.png'))
