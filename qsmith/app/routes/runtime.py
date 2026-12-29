"""HTTP routes: runtime.

B10 split: route definitions live here; shared startup/settings/helpers remain
in :mod:`qsmith.app`.  Importing this module never imports ``main``.
"""
import inspect
import sys
import threading

from fastapi import APIRouter

from qsmith.ai.ai_http import robust_request_get

_core = sys.modules["qsmith.app"]


router = APIRouter()
__all__ = ['external_storage_status', 'api_heartbeat', 'healthz', 'read_index', 'read_favicon', 'read_favicon_svg', 'read_apple_touch_icon', 'get_settings', 'get_provider_models', 'post_provider_models', 'save_settings', 'get_version_info', 'check_version_update', 'get_update_status', 'apply_version_update', 'shutdown_server']

_UPDATE_PROGRESS_LOCK = threading.Lock()


def _default_update_progress() -> dict:
    return {
        'active': False,
        'status': 'idle',
        'stage': 'idle',
        'stage_label': '',
        'version': '',
        'downloaded_bytes': 0,
        'total_bytes': 0,
        'percent': None,
        'speed_bps': 0.0,
        'eta_seconds': None,
        'message': '',
        'restarting': False,
        'updated_at': 0.0,
    }


_UPDATE_PROGRESS = _default_update_progress()


def _set_update_progress(**fields) -> None:
    with _UPDATE_PROGRESS_LOCK:
        _UPDATE_PROGRESS.update(fields)
        _UPDATE_PROGRESS['updated_at'] = _core.time.time()


def _snapshot_update_progress() -> dict:
    with _UPDATE_PROGRESS_LOCK:
        snapshot = dict(_UPDATE_PROGRESS)
    snapshot['server_instance_id'] = _core.SERVER_INSTANCE_ID
    return snapshot


def _call_prepare_update(self_update_mod, release: dict, progress_callback):
    fn = self_update_mod.prepare_update
    accepts_callback = False
    try:
        sig = inspect.signature(fn)
        params = list(sig.parameters.values())
        accepts_callback = (
            'progress_callback' in sig.parameters
            or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params)
        )
    except (TypeError, ValueError):
        accepts_callback = False
    if accepts_callback:
        return fn(release, progress_callback=progress_callback)
    return fn(release)

@router.get('/api/storage/status')
def external_storage_status():
    from qsmith.storage.tiered_storage import storage_status
    return storage_status()

@router.post('/api/heartbeat')
def api_heartbeat():
    _core.LAST_ACTIVE_TIME = _core.time.time()
    return {'status': 'success', 'timestamp': _core.LAST_ACTIVE_TIME}

@router.get('/healthz', include_in_schema=False)
def healthz():
    from qsmith.paths import project_instance_id
    report = _core.readiness_report(_core.engine)
    report['server_instance_id'] = _core.SERVER_INSTANCE_ID
    report['project_instance_id'] = project_instance_id()
    report['pdf_inspector_version'] = _core.get_pdf_inspector_version()
    return _core.JSONResponse(report, status_code=200 if report['ready'] else 503)

@router.get('/')
def read_index():
    from qsmith import PROJECT_REPOSITORY
    index_path = str(_core.STATIC_DIR / 'index.html')
    if _core.os.path.exists(index_path):
        with open(index_path, 'r', encoding='utf-8') as f:
            html_content = f.read()
        html_content = html_content.replace('{{PROJECT_REPOSITORY}}', PROJECT_REPOSITORY)
        js_files = ['api.js', 'desktop.js', 'image-resize.js', 'course.js', 'editor.js', 'ocr.js', 'import-formula-review.js', 'import.js', 'document-import-session.js', 'paper.js', 'teaching-search.js', 'dashboard.js', 'workspace.js', 'command-palette.js', 'dev-hot-reload.js']
        for js in js_files:
            js_path = str(_core.STATIC_JS_DIR / js)
            mtime = int(_core.os.path.getmtime(js_path)) if _core.os.path.exists(js_path) else 0
            html_content = html_content.replace(f'/static/js/{js}?v=1.0.1', f'/static/js/{js}?v={mtime}')
            html_content = html_content.replace(f'src="/static/js/{js}"', f'src="/static/js/{js}?v={mtime}"')
        for css in ('tailwind.css', 'app.css', 'teaching-search.css', 'ink.css'):
            css_path = str(_core.STATIC_CSS_DIR / css)
            css_mtime = int(_core.os.path.getmtime(css_path)) if _core.os.path.exists(css_path) else 0
            html_content = html_content.replace(f'/static/css/{css}', f'/static/css/{css}?v={css_mtime}')
        fav_path = str(_core.STATIC_DIR / 'favicon.png')
        fav_mtime = int(_core.os.path.getmtime(fav_path)) if _core.os.path.exists(fav_path) else 0
        html_content = html_content.replace('/static/favicon.png', f'/static/favicon.png?v={fav_mtime}')
        dev_hot_reload = (_core.PROJECT_ROOT / '.git').exists() and not getattr(sys, 'frozen', False)
        token_script = f'<script>window.__localToken = "{_core.LOCAL_TOKEN}"; window.__serverInstanceId = "{_core.SERVER_INSTANCE_ID}"; window.__pdfCloudOnly = {_core.json.dumps(_core.PDF_CLOUD_ONLY)}; window.__processingLimits = {_core.json.dumps(_core.public_processing_limits())}; window.__qsmithDevHotReload = {_core.json.dumps(dev_hot_reload)};</script>'
        html_content = html_content.replace('<head>', f'<head>\n    {token_script}')
        html_content = html_content.replace('</body>', '<script src="/static/js/storage-status.js"></script></body>')
        res = _core.HTMLResponse(content=html_content)
        res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        res.headers['Pragma'] = 'no-cache'
        res.headers['Expires'] = '0'
        res.set_cookie(key='local_token', value=_core.LOCAL_TOKEN, httponly=False, samesite='lax', secure=False)
        return res
    return _core.JSONResponse(content={'status': 'error', 'message': 'static/index.html not found. Please create it.'}, status_code=404)

@router.get('/favicon.ico', include_in_schema=False)
def read_favicon():
    favicon_path = str(_core.STATIC_DIR / 'favicon.ico')
    if _core.os.path.exists(favicon_path):
        res = _core.FileResponse(favicon_path, media_type='image/x-icon')
        res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        res.headers['Pragma'] = 'no-cache'
        res.headers['Expires'] = '0'
        return res
    favicon_png_path = str(_core.STATIC_DIR / 'favicon.png')
    if _core.os.path.exists(favicon_png_path):
        res = _core.FileResponse(favicon_png_path, media_type='image/png')
        res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        res.headers['Pragma'] = 'no-cache'
        res.headers['Expires'] = '0'
        return res
    return _core.JSONResponse(content={'status': 'error', 'message': 'favicon not found.'}, status_code=404)

@router.get('/favicon.svg', include_in_schema=False)
def read_favicon_svg():
    svg_path = str(_core.STATIC_DIR / 'favicon.svg')
    if _core.os.path.exists(svg_path):
        res = _core.FileResponse(svg_path, media_type='image/svg+xml')
        res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        res.headers['Pragma'] = 'no-cache'
        res.headers['Expires'] = '0'
        return res
    return _core.JSONResponse(content={'status': 'error', 'message': 'favicon.svg not found.'}, status_code=404)

@router.get('/apple-touch-icon.png', include_in_schema=False)
@router.get('/apple-touch-icon-precomposed.png', include_in_schema=False)
def read_apple_touch_icon():
    for name in ['apple-touch-icon.png', 'favicon.png']:
        icon_path = str(_core.STATIC_DIR / name)
        if _core.os.path.exists(icon_path):
            res = _core.FileResponse(icon_path, media_type='image/png')
            res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            res.headers['Pragma'] = 'no-cache'
            res.headers['Expires'] = '0'
            return res
    return _core.JSONResponse(content={'status': 'error', 'message': 'apple touch icon not found.'}, status_code=404)

@router.get('/api/settings')
def get_settings():
    from qsmith.ingestion.pdf.mineru_api import MINERU_API_DOCS, MINERU_HOMEPAGE, mineru_api_token, mineru_pdf_figures_enabled
    ds_key = _core.os.getenv('DEEPSEEK_API_KEY', '')
    sf_key = _core.os.getenv('SILICONFLOW_API_KEY', '')
    ali_key = _core.os.getenv('ALI_BAILIAN_API_KEY', '')
    zz_gpt_key = _core.os.getenv('ZHONGZHAN_GPT_API_KEY') or _core.os.getenv('ZHONGZHAN_API_KEY', '')
    zz_gpt_base = _core.os.getenv('ZHONGZHAN_GPT_BASE_URL') or _core.os.getenv('ZHONGZHAN_BASE_URL', '')
    zz_gpt_ocr_model = _core.os.getenv('ZHONGZHAN_GPT_OCR_MODEL') or _core.os.getenv('ZHONGZHAN_OCR_MODEL', 'gpt-4o')
    zz_claude_key = _core.os.getenv('ZHONGZHAN_CLAUDE_API_KEY', '')
    zz_claude_base = _core.os.getenv('ZHONGZHAN_CLAUDE_BASE_URL', '')
    zz_claude_ocr_model = _core.os.getenv('ZHONGZHAN_CLAUDE_OCR_MODEL', 'claude-3-5-sonnet')
    magpie_key = _core.os.getenv('MAGPIE_API_KEY', '')
    magpie_base = _core.os.getenv('MAGPIE_BASE_URL') or 'http://127.0.0.1:3425/v1'
    magpie_ocr_model = _core.os.getenv('MAGPIE_OCR_MODEL') or 'auto/gpt-6-astra'
    prefer_engine = _core.os.getenv('OCR_PREFER_ENGINE', 'siliconflow')
    ds_model = _core.os.getenv('DEEPSEEK_OCR_MODEL') or 'deepseek-flash'
    sf_model = _core.os.getenv('SILICONFLOW_OCR_MODEL', 'Qwen/Qwen3-VL-8B-Instruct')
    ali_model = _core.os.getenv('ALI_BAILIAN_OCR_MODEL', 'qwen3.7-flash')
    prefer_solve_model = _core.os.getenv('PREFER_SOLVE_MODEL', 'deepseek-v4-pro')
    prefer_parse_model = _core.os.getenv('PREFER_PARSE_MODEL', 'deepseek-flash')
    prefer_classify_model = _core.os.getenv('PREFER_CLASSIFY_MODEL') or _core.os.getenv('DEEPSEEK_CLASSIFY_MODEL', 'deepseek-flash')
    prefer_draw_model = _core.os.getenv('PREFER_DRAW_MODEL', 'Qwen/Qwen3-VL-32B-Instruct')
    masked_ds = ''
    if ds_key:
        masked_ds = ds_key[:4] + '••••' + ds_key[-4:] if len(ds_key) > 8 else '••••••••'
    masked_sf = ''
    if sf_key:
        masked_sf = sf_key[:4] + '••••' + sf_key[-4:] if len(sf_key) > 8 else '••••••••'
    masked_ali = ''
    if ali_key:
        masked_ali = ali_key[:4] + '••••' + ali_key[-4:] if len(ali_key) > 8 else '••••••••'
    masked_zz_gpt = ''
    if zz_gpt_key:
        masked_zz_gpt = zz_gpt_key[:4] + '••••' + zz_gpt_key[-4:] if len(zz_gpt_key) > 8 else '••••••••'
    masked_zz_claude = ''
    if zz_claude_key:
        masked_zz_claude = zz_claude_key[:4] + '••••' + zz_claude_key[-4:] if len(zz_claude_key) > 8 else '••••••••'
    masked_magpie = ''
    if magpie_key:
        masked_magpie = magpie_key[:4] + '••••' + magpie_key[-4:] if len(magpie_key) > 8 else '••••••••'
    return {'deepseek_key': masked_ds, 'mineru_api_token': '••••••••' if mineru_api_token() else '', 'mineru_pdf_figures': mineru_pdf_figures_enabled(), 'mineru_homepage': MINERU_HOMEPAGE, 'mineru_api_docs': MINERU_API_DOCS, 'siliconflow_key': masked_sf, 'ali_bailian_key': masked_ali, 'zhongzhan_gpt_key': masked_zz_gpt, 'zhongzhan_gpt_base_url': zz_gpt_base, 'zhongzhan_gpt_ocr_model': zz_gpt_ocr_model, 'zhongzhan_claude_key': masked_zz_claude, 'zhongzhan_claude_base_url': zz_claude_base, 'zhongzhan_claude_ocr_model': zz_claude_ocr_model, 'magpie_key': masked_magpie, 'magpie_base_url': magpie_base, 'magpie_ocr_model': magpie_ocr_model, 'prefer_engine': prefer_engine, 'deepseek_model': ds_model, 'siliconflow_model': sf_model, 'ali_bailian_model': ali_model, 'prefer_solve_model': prefer_solve_model, 'prefer_parse_model': prefer_parse_model, 'prefer_classify_model': prefer_classify_model, 'prefer_draw_model': prefer_draw_model, 'request_timeouts': {'ai_seconds': _core.AI_REQUEST_TIMEOUT_SECONDS, 'document_seconds': _core.DOCUMENT_AI_TIMEOUT_SECONDS}, 'processing_limits': _core.public_processing_limits(), 'editable_limits': _core.editable_limit_options(), 'editable_timeouts': _core.editable_timeout_options(), 'classification_policy': _core.public_classification_policy()}

_PROVIDER_MODEL_CODES = frozenset({
    'magpie', 'deepseek', 'siliconflow', 'bailian',
    'zhongzhan_gpt', 'zhongzhan_claude',
})


def _provider_model_override(value):
    text = str(value or '').strip()
    return None if not text or '••••' in text else text


def _provider_models_payload(provider_code, *, api_key_override=None, api_base_override=None):
    empty = {'configured': False, 'models': []}
    code = str(provider_code or '').strip().lower()
    if code not in _PROVIDER_MODEL_CODES:
        return empty
    try:
        provider = _core.resolve_text_provider(
            f'{code.upper()}/', _core.os.environ
        )
    except Exception:
        return empty
    base_override = _provider_model_override(api_base_override)
    key_override = _provider_model_override(api_key_override)
    api_base = str(base_override or provider.api_base or '').strip().rstrip('/')
    api_key = str(key_override or provider.api_key or '').strip()
    if not api_base:
        return empty
    if getattr(provider, 'requires_api_key', True) and not api_key:
        # Local/self-hosted gateways can expose /models without authentication.
        # Only try that when the settings form supplied an explicit Base URL.
        if not base_override or code not in {'zhongzhan_gpt', 'zhongzhan_claude'}:
            return empty
    if base_override and not api_base.lower().startswith(('http://', 'https://')):
        return empty
    url = api_base if api_base.lower().endswith('/models') else f'{api_base}/models'
    headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
    try:
        response = robust_request_get(
            url,
            headers=headers,
            timeout=5,
            # Match the local/direct AI transport style; never inherit a proxy.
            proxies={'http': None, 'https': None},
        )
        if getattr(response, 'status_code', None) != 200:
            return empty
        payload = response.json()
        entries = payload.get('data') if isinstance(payload, dict) else payload
        if entries is None and isinstance(payload, dict):
            entries = payload.get('models')
        if not isinstance(entries, list):
            return empty
        models = []
        for entry in entries:
            model_id = entry.get('id') if isinstance(entry, dict) else entry
            if isinstance(model_id, str) and model_id.strip():
                model_id = model_id.strip()
                if model_id not in models:
                    models.append(model_id)
        if not models:
            return empty
        return {'configured': True, 'models': models}
    except Exception:
        return empty


@router.get('/api/settings/provider-models/{provider_code}')
def get_provider_models(provider_code: str):
    """Fetch provider model IDs from server-side configuration only."""
    return _provider_models_payload(provider_code)


@router.post('/api/settings/provider-models/{provider_code}')
def post_provider_models(provider_code: str, api_key: str | None=_core.Form(None), api_base_url: str | None=_core.Form(None)):
    """Fetch model IDs for the settings form without persisting draft values."""
    return _provider_models_payload(
        provider_code,
        api_key_override=api_key,
        api_base_override=api_base_url,
    )


@router.post('/api/settings/save')
def save_settings(deepseek_key: str=_core.Form(''), siliconflow_key: str=_core.Form(''), ali_bailian_key: str=_core.Form(''), zhongzhan_gpt_key: str=_core.Form(''), zhongzhan_gpt_base_url: str=_core.Form(''), zhongzhan_gpt_ocr_model: str=_core.Form(''), zhongzhan_claude_key: str=_core.Form(''), zhongzhan_claude_base_url: str=_core.Form(''), zhongzhan_claude_ocr_model: str=_core.Form(''), magpie_key: str=_core.Form(''), magpie_base_url: str=_core.Form('http://127.0.0.1:3425/v1'), magpie_ocr_model: str=_core.Form('auto/gpt-6-astra'), prefer_engine: str=_core.Form('siliconflow'), deepseek_model: str | None=_core.Form(None), siliconflow_model: str=_core.Form('Qwen/Qwen3-VL-8B-Instruct'), ali_bailian_model: str=_core.Form('qwen3.7-flash'), prefer_solve_model: str=_core.Form('deepseek-v4-pro'), prefer_parse_model: str=_core.Form('deepseek-flash'), prefer_classify_model: str=_core.Form('deepseek-flash'), prefer_draw_model: str=_core.Form('Qwen/Qwen3-VL-32B-Instruct'), classify_quality: _core.Optional[str]=_core.Form(None), mineru_api_token_value: _core.Optional[str]=_core.Form(None, alias='mineru_api_token'), mineru_pdf_figures: _core.Optional[bool]=_core.Form(None), limits: _core.Optional[str]=_core.Form(None), timeouts: _core.Optional[str]=_core.Form(None)):
    from qsmith.ingestion.pdf.mineru_api import MineruAPIError, mineru_api_token, mineru_pdf_figures_enabled, validate_mineru_api_token
    mineru_updates = {}
    try:
        if isinstance(mineru_api_token_value, str) or type(mineru_pdf_figures) is bool:
            token = mineru_api_token()
            if isinstance(mineru_api_token_value, str) and mineru_api_token_value != '••••••••':
                token = validate_mineru_api_token(mineru_api_token_value)
            enabled = mineru_pdf_figures if type(mineru_pdf_figures) is bool else mineru_pdf_figures_enabled()
            if enabled and (not token):
                raise MineruAPIError('请先填写 MinerU API Token 再开启 PDF 配图定位。')
            mineru_updates = {'MINERU_API_TOKEN': token, 'MINERU_PDF_FIGURES': str(enabled).lower()}
    except MineruAPIError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    limit_updates = {}
    if limits is not None:
        try:
            limit_updates = _core.limit_override_updates(_core.json.loads(limits))
        except (ValueError, TypeError) as exc:
            return _core.JSONResponse(content={'status': 'error', 'message': f'容量与并发设置无效: {exc}'}, status_code=400)
    timeout_updates = {}
    if timeouts is not None:
        try:
            timeout_updates = _core.timeout_override_updates(_core.json.loads(timeouts))
        except (ValueError, TypeError) as exc:
            return _core.JSONResponse(content={'status': 'error', 'message': f'AI 超时设置无效: {exc}'}, status_code=400)
    restart_updates = {**limit_updates, **timeout_updates}
    try:
        selected_quality = _core.resolve_classification_policy(mode=classify_quality if isinstance(classify_quality, str) else None).mode
    except ValueError as exc:
        return _core.JSONResponse(content={'status': 'error', 'message': str(exc)}, status_code=400)
    try:
        deepseek_model = deepseek_model or _core.os.getenv('DEEPSEEK_OCR_MODEL') or 'deepseek-flash'
        magpie_base_url = magpie_base_url or 'http://127.0.0.1:3425/v1'
        magpie_ocr_model = magpie_ocr_model or 'auto/gpt-6-astra'
        settings_values = {'deepseek_key': deepseek_key, 'siliconflow_key': siliconflow_key, 'ali_bailian_key': ali_bailian_key, 'zhongzhan_gpt_key': zhongzhan_gpt_key, 'zhongzhan_gpt_base_url': zhongzhan_gpt_base_url, 'zhongzhan_gpt_ocr_model': zhongzhan_gpt_ocr_model, 'zhongzhan_claude_key': zhongzhan_claude_key, 'zhongzhan_claude_base_url': zhongzhan_claude_base_url, 'zhongzhan_claude_ocr_model': zhongzhan_claude_ocr_model, 'magpie_key': magpie_key, 'magpie_base_url': magpie_base_url, 'magpie_ocr_model': magpie_ocr_model, 'prefer_engine': prefer_engine, 'deepseek_model': deepseek_model, 'siliconflow_model': siliconflow_model, 'ali_bailian_model': ali_bailian_model, 'prefer_solve_model': prefer_solve_model, 'prefer_parse_model': prefer_parse_model, 'prefer_classify_model': prefer_classify_model, 'prefer_draw_model': prefer_draw_model, 'classify_quality': selected_quality}
        if any(('\r' in value or '\n' in value for value in settings_values.values())):
            raise ValueError('配置值不能包含换行符。')
        if '••••' in deepseek_key:
            deepseek_key = _core.os.getenv('DEEPSEEK_API_KEY', '')
        if '••••' in siliconflow_key:
            siliconflow_key = _core.os.getenv('SILICONFLOW_API_KEY', '')
        if '••••' in ali_bailian_key:
            ali_bailian_key = _core.os.getenv('ALI_BAILIAN_API_KEY', '')
        if '••••' in zhongzhan_gpt_key:
            zhongzhan_gpt_key = _core.os.getenv('ZHONGZHAN_GPT_API_KEY') or _core.os.getenv('ZHONGZHAN_API_KEY', '')
        if '••••' in zhongzhan_claude_key:
            zhongzhan_claude_key = _core.os.getenv('ZHONGZHAN_CLAUDE_API_KEY', '')
        if '••••' in magpie_key:
            magpie_key = _core.os.getenv('MAGPIE_API_KEY', '')
        env_lines = []
        if _core.ENV_FILE.exists():
            with _core.ENV_FILE.open('r', encoding='utf-8') as f:
                env_lines = f.readlines()
        keys_replaced = {'DEEPSEEK_API_KEY': False, 'DEEPSEEK_OCR_MODEL': False, 'SILICONFLOW_API_KEY': False, 'ALI_BAILIAN_API_KEY': False, 'ZHONGZHAN_GPT_API_KEY': False, 'ZHONGZHAN_GPT_BASE_URL': False, 'ZHONGZHAN_GPT_OCR_MODEL': False, 'ZHONGZHAN_CLAUDE_API_KEY': False, 'ZHONGZHAN_CLAUDE_BASE_URL': False, 'ZHONGZHAN_CLAUDE_OCR_MODEL': False, 'MAGPIE_API_KEY': False, 'MAGPIE_BASE_URL': False, 'MAGPIE_OCR_MODEL': False, 'OCR_PREFER_ENGINE': False, 'SILICONFLOW_OCR_MODEL': False, 'ALI_BAILIAN_OCR_MODEL': False, 'PREFER_SOLVE_MODEL': False, 'PREFER_PARSE_MODEL': False, 'PREFER_CLASSIFY_MODEL': False, 'QSMITH_CLASSIFY_MODE': False, 'PREFER_DRAW_MODEL': False}
        new_lines = []
        for line in env_lines:
            line_strip = line.strip()
            if line_strip.removeprefix('export ').partition('=')[0].strip() in mineru_updates:
                continue
            if line_strip.removeprefix('export ').partition('=')[0].strip() in restart_updates:
                continue
            if line_strip.startswith('PIX2TEXT_API_KEY=') or line_strip.startswith('PIX2TEXT_SERVER_TYPE='):
                continue
            if line_strip.startswith('DEEPSEEK_API_KEY='):
                new_lines.append(f'DEEPSEEK_API_KEY={deepseek_key}\n')
                keys_replaced['DEEPSEEK_API_KEY'] = True
            elif line_strip.startswith('DEEPSEEK_OCR_MODEL='):
                new_lines.append(f'DEEPSEEK_OCR_MODEL={deepseek_model}\n')
                keys_replaced['DEEPSEEK_OCR_MODEL'] = True
            elif line_strip.startswith('SILICONFLOW_API_KEY='):
                new_lines.append(f'SILICONFLOW_API_KEY={siliconflow_key}\n')
                keys_replaced['SILICONFLOW_API_KEY'] = True
            elif line_strip.startswith('ALI_BAILIAN_API_KEY='):
                new_lines.append(f'ALI_BAILIAN_API_KEY={ali_bailian_key}\n')
                keys_replaced['ALI_BAILIAN_API_KEY'] = True
            elif line_strip.startswith('ZHONGZHAN_GPT_API_KEY='):
                new_lines.append(f'ZHONGZHAN_GPT_API_KEY={zhongzhan_gpt_key}\n')
                keys_replaced['ZHONGZHAN_GPT_API_KEY'] = True
            elif line_strip.startswith('ZHONGZHAN_GPT_BASE_URL='):
                new_lines.append(f'ZHONGZHAN_GPT_BASE_URL={zhongzhan_gpt_base_url}\n')
                keys_replaced['ZHONGZHAN_GPT_BASE_URL'] = True
            elif line_strip.startswith('ZHONGZHAN_GPT_OCR_MODEL='):
                new_lines.append(f'ZHONGZHAN_GPT_OCR_MODEL={zhongzhan_gpt_ocr_model}\n')
                keys_replaced['ZHONGZHAN_GPT_OCR_MODEL'] = True
            elif line_strip.startswith('ZHONGZHAN_CLAUDE_API_KEY='):
                new_lines.append(f'ZHONGZHAN_CLAUDE_API_KEY={zhongzhan_claude_key}\n')
                keys_replaced['ZHONGZHAN_CLAUDE_API_KEY'] = True
            elif line_strip.startswith('ZHONGZHAN_CLAUDE_BASE_URL='):
                new_lines.append(f'ZHONGZHAN_CLAUDE_BASE_URL={zhongzhan_claude_base_url}\n')
                keys_replaced['ZHONGZHAN_CLAUDE_BASE_URL'] = True
            elif line_strip.startswith('ZHONGZHAN_CLAUDE_OCR_MODEL='):
                new_lines.append(f'ZHONGZHAN_CLAUDE_OCR_MODEL={zhongzhan_claude_ocr_model}\n')
                keys_replaced['ZHONGZHAN_CLAUDE_OCR_MODEL'] = True
            elif line_strip.startswith('MAGPIE_API_KEY='):
                new_lines.append(f'MAGPIE_API_KEY={magpie_key}\n')
                keys_replaced['MAGPIE_API_KEY'] = True
            elif line_strip.startswith('MAGPIE_BASE_URL='):
                new_lines.append(f'MAGPIE_BASE_URL={magpie_base_url}\n')
                keys_replaced['MAGPIE_BASE_URL'] = True
            elif line_strip.startswith('MAGPIE_OCR_MODEL='):
                new_lines.append(f'MAGPIE_OCR_MODEL={magpie_ocr_model}\n')
                keys_replaced['MAGPIE_OCR_MODEL'] = True
            elif line_strip.startswith('OCR_PREFER_ENGINE='):
                new_lines.append(f'OCR_PREFER_ENGINE={prefer_engine}\n')
                keys_replaced['OCR_PREFER_ENGINE'] = True
            elif line_strip.startswith('SILICONFLOW_OCR_MODEL='):
                new_lines.append(f'SILICONFLOW_OCR_MODEL={siliconflow_model}\n')
                keys_replaced['SILICONFLOW_OCR_MODEL'] = True
            elif line_strip.startswith('ALI_BAILIAN_OCR_MODEL='):
                new_lines.append(f'ALI_BAILIAN_OCR_MODEL={ali_bailian_model}\n')
                keys_replaced['ALI_BAILIAN_OCR_MODEL'] = True
            elif line_strip.startswith('PREFER_SOLVE_MODEL='):
                new_lines.append(f'PREFER_SOLVE_MODEL={prefer_solve_model}\n')
                keys_replaced['PREFER_SOLVE_MODEL'] = True
            elif line_strip.startswith('PREFER_PARSE_MODEL='):
                new_lines.append(f'PREFER_PARSE_MODEL={prefer_parse_model}\n')
                keys_replaced['PREFER_PARSE_MODEL'] = True
            elif line_strip.startswith('PREFER_CLASSIFY_MODEL=') or line_strip.startswith('DEEPSEEK_CLASSIFY_MODEL='):
                new_lines.append(f'PREFER_CLASSIFY_MODEL={prefer_classify_model}\n')
                keys_replaced['PREFER_CLASSIFY_MODEL'] = True
            elif line_strip.startswith('QSMITH_CLASSIFY_MODE='):
                new_lines.append(f'QSMITH_CLASSIFY_MODE={selected_quality}\n')
                keys_replaced['QSMITH_CLASSIFY_MODE'] = True
            elif line_strip.startswith('PREFER_DRAW_MODEL='):
                new_lines.append(f'PREFER_DRAW_MODEL={prefer_draw_model}\n')
                keys_replaced['PREFER_DRAW_MODEL'] = True
            else:
                new_lines.append(line)
        if not keys_replaced['DEEPSEEK_API_KEY']:
            new_lines.append(f'DEEPSEEK_API_KEY={deepseek_key}\n')
        if not keys_replaced['DEEPSEEK_OCR_MODEL']:
            new_lines.append(f'DEEPSEEK_OCR_MODEL={deepseek_model}\n')
        if not keys_replaced['SILICONFLOW_API_KEY']:
            new_lines.append(f'SILICONFLOW_API_KEY={siliconflow_key}\n')
        if not keys_replaced['ALI_BAILIAN_API_KEY']:
            new_lines.append(f'ALI_BAILIAN_API_KEY={ali_bailian_key}\n')
        if not keys_replaced['ZHONGZHAN_GPT_API_KEY']:
            new_lines.append(f'ZHONGZHAN_GPT_API_KEY={zhongzhan_gpt_key}\n')
        if not keys_replaced['ZHONGZHAN_GPT_BASE_URL']:
            new_lines.append(f'ZHONGZHAN_GPT_BASE_URL={zhongzhan_gpt_base_url}\n')
        if not keys_replaced['ZHONGZHAN_GPT_OCR_MODEL']:
            new_lines.append(f'ZHONGZHAN_GPT_OCR_MODEL={zhongzhan_gpt_ocr_model}\n')
        if not keys_replaced['ZHONGZHAN_CLAUDE_API_KEY']:
            new_lines.append(f'ZHONGZHAN_CLAUDE_API_KEY={zhongzhan_claude_key}\n')
        if not keys_replaced['ZHONGZHAN_CLAUDE_BASE_URL']:
            new_lines.append(f'ZHONGZHAN_CLAUDE_BASE_URL={zhongzhan_claude_base_url}\n')
        if not keys_replaced['ZHONGZHAN_CLAUDE_OCR_MODEL']:
            new_lines.append(f'ZHONGZHAN_CLAUDE_OCR_MODEL={zhongzhan_claude_ocr_model}\n')
        if not keys_replaced['MAGPIE_API_KEY']:
            new_lines.append(f'MAGPIE_API_KEY={magpie_key}\n')
        if not keys_replaced['MAGPIE_BASE_URL']:
            new_lines.append(f'MAGPIE_BASE_URL={magpie_base_url}\n')
        if not keys_replaced['MAGPIE_OCR_MODEL']:
            new_lines.append(f'MAGPIE_OCR_MODEL={magpie_ocr_model}\n')
        if not keys_replaced['OCR_PREFER_ENGINE']:
            new_lines.append(f'OCR_PREFER_ENGINE={prefer_engine}\n')
        if not keys_replaced['SILICONFLOW_OCR_MODEL']:
            new_lines.append(f'SILICONFLOW_OCR_MODEL={siliconflow_model}\n')
        if not keys_replaced['ALI_BAILIAN_OCR_MODEL']:
            new_lines.append(f'ALI_BAILIAN_OCR_MODEL={ali_bailian_model}\n')
        if not keys_replaced['PREFER_SOLVE_MODEL']:
            new_lines.append(f'PREFER_SOLVE_MODEL={prefer_solve_model}\n')
        if not keys_replaced['PREFER_PARSE_MODEL']:
            new_lines.append(f'PREFER_PARSE_MODEL={prefer_parse_model}\n')
        if not keys_replaced['PREFER_CLASSIFY_MODEL']:
            new_lines.append(f'PREFER_CLASSIFY_MODEL={prefer_classify_model}\n')
        if not keys_replaced['QSMITH_CLASSIFY_MODE']:
            new_lines.append(f'QSMITH_CLASSIFY_MODE={selected_quality}\n')
        if not keys_replaced['PREFER_DRAW_MODEL']:
            new_lines.append(f'PREFER_DRAW_MODEL={prefer_draw_model}\n')
        if mineru_updates:
            if new_lines and (not new_lines[-1].endswith('\n')):
                new_lines[-1] += '\n'
            new_lines.extend((f'{key}={value}\n' for key, value in mineru_updates.items()))
        if restart_updates:
            if new_lines and (not new_lines[-1].endswith('\n')):
                new_lines[-1] += '\n'
            new_lines.extend((f'{key}={value}\n' for key, value in restart_updates.items()))
        _core.write_private_text_atomic(_core.ENV_FILE, ''.join(new_lines))
        _core.os.environ.update(mineru_updates)
        _core.os.environ.pop('PIX2TEXT_API_KEY', None)
        _core.os.environ.pop('PIX2TEXT_SERVER_TYPE', None)
        _core.os.environ['DEEPSEEK_API_KEY'] = deepseek_key
        _core.os.environ['DEEPSEEK_OCR_MODEL'] = deepseek_model
        _core.os.environ['SILICONFLOW_API_KEY'] = siliconflow_key
        _core.os.environ['ALI_BAILIAN_API_KEY'] = ali_bailian_key
        _core.os.environ['ZHONGZHAN_GPT_API_KEY'] = zhongzhan_gpt_key
        _core.os.environ['ZHONGZHAN_GPT_BASE_URL'] = zhongzhan_gpt_base_url
        _core.os.environ['ZHONGZHAN_GPT_OCR_MODEL'] = zhongzhan_gpt_ocr_model
        _core.os.environ['ZHONGZHAN_CLAUDE_API_KEY'] = zhongzhan_claude_key
        _core.os.environ['ZHONGZHAN_CLAUDE_BASE_URL'] = zhongzhan_claude_base_url
        _core.os.environ['ZHONGZHAN_CLAUDE_OCR_MODEL'] = zhongzhan_claude_ocr_model
        _core.os.environ['MAGPIE_API_KEY'] = magpie_key
        _core.os.environ['MAGPIE_BASE_URL'] = magpie_base_url
        _core.os.environ['MAGPIE_OCR_MODEL'] = magpie_ocr_model
        _core.os.environ['OCR_PREFER_ENGINE'] = prefer_engine
        _core.os.environ['SILICONFLOW_OCR_MODEL'] = siliconflow_model
        _core.os.environ['ALI_BAILIAN_OCR_MODEL'] = ali_bailian_model
        _core.os.environ['PREFER_SOLVE_MODEL'] = prefer_solve_model
        _core.os.environ['PREFER_PARSE_MODEL'] = prefer_parse_model
        _core.os.environ['PREFER_CLASSIFY_MODEL'] = prefer_classify_model
        _core.os.environ['QSMITH_CLASSIFY_MODE'] = selected_quality
        _core.os.environ['PREFER_DRAW_MODEL'] = prefer_draw_model
        message = ('API 与首选大模型配置已保存；容量、并发或超时设置需要重启服务后生效。'
                   if restart_updates else 'API 与首选大模型配置已成功保存并即时生效！')
        return {'status': 'success', 'message': message, 'restart_required': bool(restart_updates)}
    except Exception as e:
        return _core.JSONResponse(content={'status': 'error', 'message': f'保存配置失败: {str(e)}'}, status_code=500)

@router.get('/api/version')
def get_version_info():
    """Return local version info."""
    from qsmith import __version__, PROJECT_REPOSITORY
    from qsmith.runtime.update_source import get_update_source
    from qsmith.runtime.self_update import default_update_repo, update_capability
    from qsmith.paths import project_instance_id
    update_source = get_update_source(default_repo=default_update_repo())
    is_git_repo = (_core.PROJECT_ROOT / '.git').exists()
    return {'current_version': __version__, 'repo': update_source['repo'], 'project_repo': PROJECT_REPOSITORY, 'update_enabled': update_source['enabled'], 'update_reason': update_source['reason'], 'is_git_repo': is_git_repo, 'server_instance_id': _core.SERVER_INSTANCE_ID, 'project_instance_id': project_instance_id()}

@router.get('/api/version/check-update')
def check_version_update():
    """Check for latest release on GitHub."""
    from qsmith import __version__
    from qsmith.runtime.update_source import get_update_source
    from qsmith.runtime.self_update import default_update_repo, update_capability
    from qsmith.ai.ai_http import robust_request_get
    update_source = get_update_source(default_repo=default_update_repo())
    is_git_repo = (_core.PROJECT_ROOT / '.git').exists()
    current_ver = __version__
    result = {'status': 'success', 'current_version': current_ver, 'latest_version': current_ver, 'has_update': False, 'release_title': '', 'release_body': '', 'release_url': update_source['release_url'], 'update_enabled': update_source['enabled'], 'update_reason': update_source['reason'], 'published_at': '', 'assets': {}, 'is_git_repo': is_git_repo, 'self_update': update_capability()}
    if not update_source['enabled']:
        return result
    try:
        url = f"https://api.github.com/repos/{update_source['repo']}/releases/latest"
        headers = {'Accept': 'application/vnd.github.v3+json', 'User-Agent': 'QSmith-Studio-App'}
        resp = robust_request_get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            latest_tag = data.get('tag_name', '').strip()
            latest_ver = latest_tag.lstrip('vV')
            current_tuple = _core.parse_version_tuple(current_ver)
            latest_tuple = _core.parse_version_tuple(latest_ver)
            has_update = latest_tuple > current_tuple
            assets_map = {}
            for asset in data.get('assets', []):
                name = str(asset.get('name', '') or '')
                lower_name = name.lower()
                if not lower_name.endswith('.zip'):
                    continue
                download_url = asset.get('browser_download_url', '')
                size_mb = round(asset.get('size', 0) / (1024 * 1024), 1)
                download_count = asset.get('download_count', 0)
                if 'macOS' in name or 'mac' in lower_name or 'darwin' in lower_name:
                    assets_map['macOS'] = {'name': name, 'url': download_url, 'size_mb': size_mb, 'downloads': download_count}
                elif 'Windows' in name or 'win' in lower_name:
                    assets_map['Windows'] = {'name': name, 'url': download_url, 'size_mb': size_mb, 'downloads': download_count}
            result.update({'latest_version': latest_tag, 'has_update': has_update, 'release_title': data.get('name', '') or latest_tag, 'release_body': data.get('body', ''), 'release_url': data.get('html_url', result['release_url']), 'published_at': data.get('published_at', ''), 'assets': assets_map})
        else:
            result['status'] = 'warning'
            result['message'] = f'GitHub API 返回状态码: {resp.status_code}'
    except Exception as e:
        result['status'] = 'warning'
        result['message'] = f'检查更新超时或失败: {str(e)}'
    return result

def _execute_update_flow(
    x_qsmith_launch_id: str,
    source: dict,
    launch_source: str | None,
    *,
    async_shutdown_delay: float = 0.0,
) -> tuple[int, dict]:
    from qsmith import __version__
    from qsmith.runtime import self_update

    def _on_progress(payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        fields = {
            'active': True,
            'status': 'running',
            'message': '',
            'restarting': False,
        }
        for key in (
            'stage',
            'stage_label',
            'version',
            'downloaded_bytes',
            'total_bytes',
            'percent',
            'speed_bps',
            'eta_seconds',
        ):
            if key in payload:
                fields[key] = payload[key]
        _set_update_progress(**fields)

    try:
        _set_update_progress(
            active=True,
            status='running',
            stage='checking',
            stage_label='正在获取最新版本信息...',
            downloaded_bytes=0,
            total_bytes=0,
            percent=None,
            speed_bps=0.0,
            eta_seconds=None,
            message='',
            restarting=False,
        )
        headers = {'Accept': 'application/vnd.github.v3+json', 'User-Agent': 'QSmith-Studio-App'}
        resp = robust_request_get(source['api_url'], headers=headers, timeout=10)
        resp.raise_for_status()
        release = resp.json()
        latest = str(release.get('tag_name', '')).lstrip('vV')
        if _core.parse_version_tuple(latest) <= _core.parse_version_tuple(__version__):
            message = '当前已是最新版本。'
            _set_update_progress(
                active=False,
                status='up_to_date',
                stage='up_to_date',
                stage_label='当前已是最新版本',
                version=latest or __version__,
                percent=100.0,
                speed_bps=0.0,
                eta_seconds=0,
                message=message,
                restarting=False,
            )
            return 200, {'status': 'success', 'message': message, 'restarting': False}
        plan = _call_prepare_update(self_update, release, _on_progress)
        _set_update_progress(
            active=True,
            status='running',
            stage='launching',
            stage_label='正在启动更新程序...',
            version=plan['version'],
            percent=100.0,
            speed_bps=0.0,
            eta_seconds=0,
            message='',
            restarting=False,
        )
        self_update.launch_updater(plan, source=launch_source)
    except self_update.SelfUpdateError as exc:
        message = f'更新失败：{exc}'
        _set_update_progress(
            active=False,
            status='error',
            stage='error',
            stage_label='更新失败',
            speed_bps=0.0,
            eta_seconds=None,
            message=message,
            restarting=False,
        )
        return 502, {'status': 'error', 'message': message}
    except Exception:
        message = '更新失败：内部错误，请查看更新日志或稍后重试。'
        _set_update_progress(
            active=False,
            status='error',
            stage='error',
            stage_label='更新失败',
            speed_bps=0.0,
            eta_seconds=None,
            message=message,
            restarting=False,
        )
        return 502, {'status': 'error', 'message': message}
    message = f"新版 {plan['version']} 已下载并校验，QSmith Studio 将关闭并自动完成安装，稍后会自动重新打开。"
    _set_update_progress(
        active=False,
        status='restarting',
        stage='restarting',
        stage_label='更新包已就绪，正在重启安装...',
        version=plan['version'],
        percent=100.0,
        speed_bps=0.0,
        eta_seconds=0,
        message=message,
        restarting=True,
    )
    if async_shutdown_delay > 0:
        _core.time.sleep(async_shutdown_delay)
    shutdown_server(x_qsmith_launch_id)
    return 200, {'status': 'success', 'restarting': True, 'message': message}


@router.get('/api/version/update-status')
def get_update_status():
    """Return sanitized in-memory progress for the active or latest update attempt."""
    return _snapshot_update_progress()


@router.post('/api/version/apply-update')
def apply_version_update(
    x_qsmith_launch_id: str | None = _core.Header(None, alias='X-QSmith-Launch-ID'),
    x_qsmith_update_source: str | None = _core.Header(None, alias='X-QSmith-Update-Source'),
    x_qsmith_update_async: str | None = _core.Header(None, alias='X-QSmith-Update-Async'),
):
    """Download, verify and install the latest Windows release, then restart."""
    from qsmith.runtime import self_update
    from qsmith.runtime.update_source import get_update_source
    if not x_qsmith_launch_id or not _core.secrets.compare_digest(x_qsmith_launch_id, _core.SERVER_INSTANCE_ID):
        raise _core.HTTPException(status_code=409, detail='Server instance changed')
    capability = self_update.update_capability()
    if not capability['supported']:
        return _core.JSONResponse(content={'status': 'error', 'message': capability['reason']}, status_code=400)
    source = get_update_source(default_repo=self_update.default_update_repo())
    if not source['enabled']:
        return _core.JSONResponse(content={'status': 'error', 'message': source['reason']}, status_code=400)
    requested_source = (x_qsmith_update_source or '').strip().lower()
    launch_source = (
        requested_source if requested_source in ('desktop', 'browser') else None
    )
    async_mode = isinstance(x_qsmith_update_async, str) and x_qsmith_update_async.strip().lower() in ('1', 'true', 'yes')
    if not async_mode:
        status_code, payload = _execute_update_flow(
            x_qsmith_launch_id,
            source,
            launch_source,
            async_shutdown_delay=0.0,
        )
        if status_code != 200:
            return _core.JSONResponse(content=payload, status_code=status_code)
        return payload

    with _UPDATE_PROGRESS_LOCK:
        if _UPDATE_PROGRESS.get('active'):
            snapshot = dict(_UPDATE_PROGRESS)
            snapshot['server_instance_id'] = _core.SERVER_INSTANCE_ID
            return _core.JSONResponse(
                status_code=202,
                content={'status': 'running', 'active': True, 'progress': snapshot},
            )
        _UPDATE_PROGRESS.update({
            'active': True,
            'status': 'running',
            'stage': 'checking',
            'stage_label': '正在获取最新版本信息...',
            'version': '',
            'downloaded_bytes': 0,
            'total_bytes': 0,
            'percent': None,
            'speed_bps': 0.0,
            'eta_seconds': None,
            'message': '',
            'restarting': False,
            'updated_at': _core.time.time(),
        })
        initial_snapshot = dict(_UPDATE_PROGRESS)
        initial_snapshot['server_instance_id'] = _core.SERVER_INSTANCE_ID

    def _run_update_worker() -> None:
        try:
            _execute_update_flow(
                x_qsmith_launch_id,
                source,
                launch_source,
                async_shutdown_delay=0.9,
            )
        except Exception:
            _set_update_progress(
                active=False,
                status='error',
                stage='error',
                stage_label='更新失败',
                speed_bps=0.0,
                eta_seconds=None,
                message='更新失败：内部错误，请查看更新日志或稍后重试。',
                restarting=False,
            )
        finally:
            with _UPDATE_PROGRESS_LOCK:
                if _UPDATE_PROGRESS.get('status') == 'running':
                    _UPDATE_PROGRESS['active'] = False
                    _UPDATE_PROGRESS['status'] = 'error'
                    _UPDATE_PROGRESS['stage'] = 'error'
                    _UPDATE_PROGRESS['stage_label'] = '更新失败'
                    _UPDATE_PROGRESS['updated_at'] = _core.time.time()

    worker = _core.threading.Thread(
        target=_run_update_worker,
        name='qsmith-self-update',
        daemon=True,
    )
    try:
        worker.start()
    except Exception:
        _set_update_progress(
            active=False,
            status='error',
            stage='error',
            stage_label='更新失败',
            speed_bps=0.0,
            eta_seconds=None,
            message='无法启动后台更新任务，请稍后重试。',
            restarting=False,
        )
        return _core.JSONResponse(
            status_code=500,
            content={'status': 'error', 'message': '无法启动后台更新任务，请稍后重试。'},
        )
    return _core.JSONResponse(
        status_code=202,
        content={'status': 'started', 'active': True, 'progress': initial_snapshot},
    )

@router.post('/api/shutdown')
def shutdown_server(
    x_qsmith_launch_id: str | None = _core.Header(None, alias='X-QSmith-Launch-ID'),
):
    if not x_qsmith_launch_id or not _core.secrets.compare_digest(x_qsmith_launch_id, _core.SERVER_INSTANCE_ID):
        raise _core.HTTPException(status_code=409, detail='Server instance changed')

    def stop_server():
        _core.time.sleep(0.5)
        try:
            _core.signal.raise_signal(_core.signal.SIGINT)
        except Exception as exc:
            _core._SHUTDOWN_SCHEDULED.clear()
            print(f'[shutdown] Failed to raise cooperative SIGINT: {exc}')
    with _core._SHUTDOWN_SCHEDULE_LOCK:
        if _core._SHUTDOWN_SCHEDULED.is_set():
            return {'status': 'already_stopping', 'message': 'QSmith Studio 已在关闭中...'}
        _core._SHUTDOWN_SCHEDULED.set()
        worker = _core.threading.Thread(target=stop_server, daemon=True)
        try:
            worker.start()
        except Exception:
            _core._SHUTDOWN_SCHEDULED.clear()
            raise
    return {'status': 'success', 'message': 'QSmith Studio 正在关闭中...'}
