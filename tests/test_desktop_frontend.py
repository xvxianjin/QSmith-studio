"""Desktop bridge, token accessor and close-state contracts for frontend scripts."""
from pathlib import Path
import os
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
STATIC_JS = ROOT / "static" / "js"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(script: str) -> str:
    node = shutil.which("node")
    assert node, "Node.js is required for frontend desktop checks"
    result = subprocess.run(
        [node, "-"],
        input=script,
        encoding="utf-8",
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=40,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_desktop_script_loading_order_and_token_accessor_boundaries():
    index = _read(ROOT / "static" / "index.html")
    order = [
        "/static/js/api.js",
        "/static/js/desktop.js",
        "/static/js/editor.js",
        "/static/js/ocr.js",
        "/static/js/import.js",
        "/static/js/document-import-session.js",
        "/static/js/paper.js",
    ]
    positions = [index.index(f'src="{name}"') for name in order]
    assert positions == sorted(positions), "desktop.js must load after api.js and before business scripts"

    api_source = _read(STATIC_JS / "api.js")
    assert "window.QSmithAuth = Object.freeze" in api_source
    assert "window.getLocalToken = getToken" in api_source
    assert "window.__localToken" in api_source
    assert "readCookieToken" in api_source
    assert "readStoredToken" in api_source
    assert "headers.set('X-Local-Token', token)" in api_source
    assert "if (!headers.has('X-Local-Token'))" not in api_source

    for path in sorted(STATIC_JS.glob("*.js")):
        source = _read(path)
        if path.name != "api.js":
            assert "localStorage.getItem('local_token')" not in source, path.name
            assert "localStorage.setItem('local_token'" not in source, path.name
            assert "__localToken" not in source, path.name
            for line in source.splitlines():
                if "'X-Local-Token'" in line:
                    assert "window.QSmithAuth?.getToken?.() || ''" in line, f"{path.name}: {line.strip()}"

    assert "启动QSmith Studio.command" not in api_source
    assert "启动QSmith Studio.command" in _read(STATIC_JS / "desktop.js")


def test_desktop_bridge_messages_state_sanitization_and_flush_contract():
    script = r"""
const fs = require('fs');
const assert = require('assert');
const source = fs.readFileSync('static/js/desktop.js', 'utf8');

function load(desktop, navigatorLike) {
  const messages = [];
  const window = { location: { href: 'http://local.test/' } };
  if (desktop) {
    window.chrome = { webview: { postMessage(message) { messages.push(message); } } };
  }
  const navigator = navigatorLike || { userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', platform: 'Win32' };
  new Function('window', 'navigator', source)(window, navigator);
  return { window, messages };
}

(async () => {
  const browser = load(false);
  const adapter = browser.window.QSmithDesktop;
  assert.equal(adapter.isDesktop(), false);
  assert.equal(adapter.sendCloseApp(), false);
  assert.equal(adapter.notifyUpdateStarted(), false);
  assert.equal(adapter.postMessage('anything'), false);
  assert.deepEqual(browser.window.__qsmithCloseState(), {
    v: 1, dirty: false, reasons: [], activeTasks: [], canFlush: false
  });
  assert.deepEqual(await browser.window.__qsmithFlushBeforeClose(), { ok: true, remaining: [], errors: [] });
  assert.equal(adapter.launcherLabel(), '启动QSmith Studio.bat');
  assert.ok(adapter.shutdownConfirmMessage().includes('启动QSmith Studio.bat'));
  assert.ok(!adapter.shutdownConfirmMessage().includes('.command'));

  const mac = load(false, { userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)', platform: 'MacIntel' });
  assert.equal(mac.window.QSmithDesktop.launcherLabel(), '启动QSmith Studio.command');
  assert.ok(mac.window.QSmithDesktop.shutdownConfirmMessage().includes('启动QSmith Studio.command'));

  const desktop = load(true);
  const host = desktop.window.QSmithDesktop;
  assert.equal(host.isDesktop(), true);
  assert.equal(host.sendCloseApp(), true);
  assert.equal(host.notifyUpdateStarted(), true);
  assert.deepEqual(desktop.messages, [
    { v: 1, type: 'close-app' },
    { v: 1, type: 'update-started' }
  ]);
  assert.ok(host.shutdownConfirmMessage().includes('QSmith Studio'));

  host.registerStateProvider('demo', {
    state() {
      return {
        dirty: true,
        reasons: [
          'plain reason',
          { code: 'editor-unsaved', message: '编辑器有未保存修改', blocking: true, token: 'must-not-leak' }
        ],
        activeTasks: [
          { id: 'task-1', kind: 'ocr', state: 'running', canCancel: true, token: 'must-not-leak' }
        ]
      };
    }
  });
  const state = desktop.window.__qsmithCloseState();
  assert.equal(state.v, 1);
  assert.equal(state.dirty, true);
  assert.equal(state.canFlush, false);
  assert.equal(state.reasons.length, 2);
  assert.deepEqual(Object.keys(state.reasons[1]).sort(), ['blocking', 'code', 'message']);
  assert.deepEqual(state.activeTasks[0], { id: 'task-1', kind: 'ocr', state: 'running', canCancel: true });
  assert.ok(!JSON.stringify(state).includes('must-not-leak'));

  let dirty = true;
  let flushed = 0;
  const flushWindow = load(true).window;
  flushWindow.QSmithDesktop.registerStateProvider('saver', {
    state() {
      return { dirty, reasons: dirty ? [{ code: 'pending', message: '尚未保存', blocking: true }] : [], activeTasks: [] };
    },
    async flush() {
      flushed += 1;
      dirty = false;
      return { remaining: [], errors: [] };
    }
  });
  assert.equal(flushWindow.__qsmithCloseState().canFlush, true);
  const flushedResult = await flushWindow.__qsmithFlushBeforeClose();
  assert.equal(flushed, 1);
  assert.deepEqual(flushedResult, { ok: true, remaining: [], errors: [] });
  assert.equal(flushWindow.__qsmithCloseState().dirty, false);

  const remainingWindow = load(true).window;
  remainingWindow.QSmithDesktop.registerFlushHandler('pending-save', () => ({
    remaining: ['待保存内容'], errors: []
  }));
  const remainingResult = await remainingWindow.__qsmithFlushBeforeClose();
  assert.equal(remainingResult.ok, true);
  assert.equal(remainingResult.remaining.length, 1);
  assert.equal(remainingResult.remaining[0].message, '待保存内容');
  assert.equal(remainingResult.remaining[0].blocking, true);

  const errorWindow = load(true).window;
  errorWindow.QSmithDesktop.registerStateProvider('broken-state', {
    state() { throw new Error('secret-token-value'); }
  });
  errorWindow.QSmithDesktop.registerFlushHandler('broken-flush', () => {
    throw new Error('secret-token-value');
  });
  const brokenState = errorWindow.__qsmithCloseState();
  assert.equal(brokenState.dirty, true);
  assert.equal(brokenState.reasons[0].code, 'state-provider-error');
  assert.equal(brokenState.reasons[0].blocking, true);
  assert.ok(!JSON.stringify(brokenState).includes('secret-token-value'));
  const brokenFlush = await errorWindow.__qsmithFlushBeforeClose();
  assert.equal(brokenFlush.ok, false);
  assert.deepEqual(brokenFlush.errors, [{ provider: 'broken-flush', message: '保存处理失败' }]);
  assert.ok(!JSON.stringify(brokenFlush).includes('secret-token-value'));

  const updateWindow = load(true).window;
  let updateFlushed = 0;
  let confirmText = '';
  updateWindow.confirm = text => { confirmText = text; return true; };
  updateWindow.QSmithDesktop.registerStateProvider('unsaved', {
    state() {
      return {
        dirty: true,
        reasons: [{ code: 'editor-unsaved', message: '编辑器有未保存修改', blocking: true }],
        activeTasks: [{ id: 'export', kind: '导出任务', state: 'running', canCancel: false }]
      };
    },
    flush() { updateFlushed += 1; return { remaining: ['刷新残留'], errors: ['部分保存失败'] }; }
  });
  assert.equal(await updateWindow.QSmithDesktop.prepareUpdate(), true);
  assert.equal(updateFlushed, 1);
  assert.ok(confirmText.includes('编辑器有未保存修改'));
  assert.ok(confirmText.includes('导出任务'));
  assert.ok(confirmText.includes('刷新残留'));
  assert.ok(confirmText.includes('部分内容未能完成保存'));

  console.log('desktop bridge checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    _run_node(script)


def test_token_accessor_and_fetch_wrapper_override_retry_and_request_support():
    script = r"""
const fs = require('fs');
const assert = require('assert');
const apiSource = fs.readFileSync('static/js/api.js', 'utf8');
const start = apiSource.indexOf('// CSRF Token protection & window.fetch Monkey Patch');
const end = apiSource.indexOf('// Single source of truth for the current editor session identity.', start);
assert.ok(start >= 0 && end > start);
const wrapperSource = apiSource.slice(start, end);

function create(options = {}) {
  const calls = [];
  const events = [];
  const toasts = [];
  const storage = new Map();
  if (options.stored !== undefined && options.stored !== null) storage.set('qsmith_v4_local_token', options.stored);
  const localStorage = {
    getItem(key) { if (options.storageThrows) throw new Error('storage blocked'); return storage.has(key) ? storage.get(key) : null; },
    setItem(key, value) { if (options.storageThrows) throw new Error('storage blocked'); storage.set(key, String(value)); }
  };
  const queue = (options.responses || []).slice();
  const window = {
    location: { origin: 'http://local.test', href: 'http://local.test/index.html' },
    __localToken: options.windowToken,
    showToast(message, type) { toasts.push([message, type]); },
    dispatchEvent(event) { events.push(event.type); }
  };
  window.fetch = async (input, init) => {
    const headers = init && init.headers ? Object.fromEntries(new Headers(init.headers).entries()) : {};
    calls.push({
      url: typeof input === 'string' ? input : input.url,
      method: (init && init.method) || (input && input.method) || 'GET',
      headers
    });
    const next = queue.shift();
    if (typeof next === 'function') return next(calls.length);
    return next || { ok: true, status: 200, json: async () => ({}) };
  };
  const document = { cookie: options.cookie || '' };
  new Function('window', 'document', 'localStorage', 'Headers', 'Request', 'URL', 'Event', 'CustomEvent', wrapperSource)(
    window, document, localStorage, Headers, Request, URL, Event, CustomEvent
  );
  return { window, document, localStorage, storage, calls, events, toasts, queue };
}

(async () => {
  const priority = create({ windowToken: 'global-token', cookie: 'local_token=cookie%2Dtoken', stored: 'stored-token' });
  assert.equal(priority.window.QSmithAuth.getToken(), 'global-token');
  assert.equal(priority.window.getLocalToken(), 'global-token');
  assert.equal(priority.storage.get('qsmith_v4_local_token'), 'global-token');
  delete priority.window.__localToken;
  assert.equal(priority.window.QSmithAuth.getToken(), 'cookie-token');
  assert.equal(priority.storage.get('qsmith_v4_local_token'), 'cookie-token');
  priority.document.cookie = '';
  assert.equal(priority.window.QSmithAuth.getToken(), 'cookie-token');
  priority.storage.clear();
  assert.equal(priority.window.QSmithAuth.getToken(), '');
  const storedOnly = create({ stored: 'stored-only' });
  assert.equal(storedOnly.window.QSmithAuth.getToken(), 'stored-only');
  const oldStorageOnly = create({});
  oldStorageOnly.storage.set('local_token', 'old-storage-token');
  assert.equal(oldStorageOnly.window.QSmithAuth.getToken(), '');

  const write = create({ windowToken: 'token-a', stored: 'stored-old' });
  await write.window.fetch('/api/questions/1', {
    method: 'POST',
    headers: { 'X-Local-Token': 'stale-token', 'X-Custom': '1' },
    body: '{}'
  });
  assert.equal(write.calls[0].headers['x-local-token'], 'token-a');
  assert.equal(write.calls[0].headers['x-custom'], '1');
  await write.window.fetch('/api/questions', { method: 'POST', body: '{}' });
  assert.ok(write.events.includes('qsmith-question-mutated'));

  await write.window.fetch('/api/questions/1', { method: 'GET', headers: { 'X-Local-Token': 'stale-token' } });
  assert.equal(write.calls.at(-1).headers['x-local-token'], 'stale-token');
  await write.window.fetch('https://other.test/api/questions', { method: 'POST', headers: { 'X-Local-Token': 'stale-token' } });
  assert.equal(write.calls.at(-1).headers['x-local-token'], 'stale-token');
  await write.window.fetch('/static/data.json', { method: 'POST', headers: { 'X-Local-Token': 'stale-token' } });
  assert.equal(write.calls.at(-1).headers['x-local-token'], 'stale-token');

  const requestCase = create({ windowToken: 'token-b' });
  const request = new Request('http://local.test/api/questions/7', {
    method: 'PATCH',
    headers: { 'X-Local-Token': 'request-stale', 'X-Test': 'yes' },
    body: '{}'
  });
  await requestCase.window.fetch(request);
  assert.equal(requestCase.calls[0].headers['x-local-token'], 'token-b');
  assert.equal(requestCase.calls[0].headers['x-test'], 'yes');
  assert.equal(requestCase.calls[0].method, 'PATCH');

  const refreshCase = create({ windowToken: 'old-token' });
  refreshCase.queue.push(callIndex => {
    if (callIndex === 1) {
      refreshCase.window.__localToken = 'fresh-token';
      return { ok: false, status: 403 };
    }
    return { ok: true, status: 200 };
  });
  const retried = await refreshCase.window.fetch('/api/questions', {
    method: 'POST', headers: { 'X-Local-Token': 'stale-token' }, body: '{}'
  });
  assert.equal(retried.ok, true);
  assert.equal(refreshCase.calls.length, 2);
  assert.equal(refreshCase.calls[0].headers['x-local-token'], 'old-token');
  assert.equal(refreshCase.calls[1].headers['x-local-token'], 'fresh-token');
  assert.equal(refreshCase.toasts.length, 0);

  const denied = create({ windowToken: 'same-token', responses: [{ ok: false, status: 403 }] });
  const deniedResponse = await denied.window.fetch('/api/questions', { method: 'POST', body: '{}' });
  assert.equal(deniedResponse.status, 403);
  assert.equal(denied.calls.length, 1);
  assert.equal(denied.toasts.length, 1);
  assert.ok(denied.events.includes('qsmith-auth-forbidden'));

  const blocked = create({ windowToken: 'token-c', storageThrows: true });
  await blocked.window.fetch('/api/questions', { method: 'POST', headers: { 'X-Local-Token': 'old' }, body: '{}' });
  assert.equal(blocked.calls[0].headers['x-local-token'], 'token-c');

  console.log('token accessor checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    _run_node(script)


def test_shutdown_and_update_use_desktop_adapter_without_hardcoded_launcher():
    api_source = _read(STATIC_JS / "api.js")
    shutdown_start = api_source.index("function confirmShutdown()")
    shutdown_end = api_source.index("// --- TIKU DATABASE STATISTICS PANEL CONTROLLERS ---", shutdown_start)
    shutdown_source = api_source[shutdown_start:shutdown_end]
    for marker in (
        "'/api/shutdown'", "'X-QSmith-Launch-ID'", "window.__serverInstanceId || ''",
        "if (!response.ok)", "overlay.remove()", "desktop.sendCloseApp()"
    ):
        assert marker in shutdown_source, marker
    assert "启动QSmith Studio.command" not in shutdown_source

    update_start = api_source.index("window.applyAppUpdate = async function()")
    update_end = api_source.index("// Ignore current version update", update_start)
    update_source = api_source[update_start:update_end]
    assert "desktop.prepareUpdate" in update_source
    assert "desktop.notifyUpdateStarted()" in update_source
    assert "waitForRestart" in update_source
    assert "'/api/version'" in update_source
    assert "X-QSmith-Update-Source" in update_source

    script = r"""
const fs = require('fs');
const assert = require('assert');
const apiSource = fs.readFileSync('static/js/api.js', 'utf8');
const shutdownSource = apiSource.slice(
  apiSource.indexOf('function confirmShutdown()'),
  apiSource.indexOf('// --- TIKU DATABASE STATISTICS PANEL CONTROLLERS ---', apiSource.indexOf('function confirmShutdown()'))
);
const updateSource = apiSource.slice(
  apiSource.indexOf('window.applyAppUpdate = async function()'),
  apiSource.indexOf('// Ignore current version update', apiSource.indexOf('window.applyAppUpdate = async function()'))
);

function loadConfirm(windowObject, documentObject, confirmImpl, fetchImpl) {
  return new Function('window', 'document', 'showToast', 'confirm', 'QSmithSafe', 'fetch', 'setTimeout',
    shutdownSource + '\nreturn confirmShutdown;')(
    windowObject,
    documentObject,
    () => {},
    confirmImpl,
    { escapeText: value => String(value) },
    fetchImpl,
    () => {}
  );
}

function makeOverlayDocument() {
  const created = [];
  const document = {
    createElement() {
      const overlay = {
        className: '', innerHTML: '',
        classList: { remove() {} },
        setAttribute() {},
        remove() { overlay.removed = true; created.removed += 1; }
      };
      created.push(overlay);
      return overlay;
    },
    body: { appendChild() {} }
  };
  created.removed = 0;
  return { document, created };
}

(async () => {
  let sent = 0;
  let confirmCalls = 0;
  let fetchCalls = 0;
  const desktopToasts = [];
  const desktopDocument = makeOverlayDocument().document;
  const desktopFunction = new Function('window', 'document', 'showToast', 'confirm', 'QSmithSafe', 'fetch', 'setTimeout',
    shutdownSource + '\nreturn confirmShutdown;')(
    { QSmithDesktop: { isDesktop: () => true, sendCloseApp: () => { sent += 1; return true; } } },
    desktopDocument,
    message => desktopToasts.push(message),
    () => { confirmCalls += 1; return true; },
    { escapeText: value => String(value) },
    () => { fetchCalls += 1; return Promise.resolve({ ok: true, json: async () => ({}) }); },
    () => {}
  );
  desktopFunction();
  assert.equal(sent, 1);
  assert.equal(confirmCalls, 0);
  assert.equal(fetchCalls, 0);
  assert.ok(desktopToasts.some(message => message.includes('关闭')));

  const browser = makeOverlayDocument();
  let confirmText = '';
  let fetchArgs = null;
  const toasts = [];
  const browserFunction = new Function('window', 'document', 'showToast', 'confirm', 'QSmithSafe', 'fetch', 'setTimeout',
    shutdownSource + '\nreturn confirmShutdown;')(
    {
      __serverInstanceId: 'launch-123',
      QSmithDesktop: {
        isDesktop: () => false,
        launcherLabel: () => '启动QSmith Studio.bat',
        shutdownConfirmMessage: () => 'browser confirm text'
      }
    },
    browser.document,
    message => toasts.push(message),
    text => { confirmText = text; return true; },
    { escapeText: value => String(value) },
    (url, options) => {
      fetchArgs = { url, options };
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success' }) });
    },
    () => {}
  );
  browserFunction();
  assert.equal(confirmText, 'browser confirm text');
  assert.equal(fetchArgs.url, '/api/shutdown');
  assert.equal(fetchArgs.options.method, 'POST');
  assert.equal(fetchArgs.options.headers['X-QSmith-Launch-ID'], 'launch-123');
  assert.ok(browser.created[0].innerHTML.includes('启动QSmith Studio.bat'));
  assert.ok(!browser.created[0].innerHTML.includes('.command'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(browser.created.removed, 0);

  let updatePrepareCalls = 0;
  let updateNotified = 0;
  let updateFetches = 0;
  let timeoutCalls = 0;
  let updateRestarting = true;
  const buttons = { btnApplyUpdate: { disabled: false }, btnApplyUpdateText: { innerText: '' } };
  const updateDocument = { getElementById: id => buttons[id] || null };
  const updateWindow = {
    location: { reload() { throw new Error('desktop update must not reload the page'); } },
    QSmithDesktop: {
      isDesktop: () => true,
      prepareUpdate: async () => { updatePrepareCalls += 1; return true; },
      notifyUpdateStarted: () => { updateNotified += 1; }
    }
  };
  const applyUpdate = new Function('window', 'document', 'showToast', 'confirm', 'fetch', 'setTimeout',
    updateSource + '\nreturn window.applyAppUpdate;')(
    updateWindow,
    updateDocument,
    () => {},
    () => { throw new Error('desktop update must use prepareUpdate'); },
    async (url, options) => {
      updateFetches += 1;
      assert.equal(url, '/api/version/apply-update');
      assert.equal(options.headers['X-QSmith-Launch-ID'], '');
      assert.equal(options.headers['X-QSmith-Update-Source'], 'desktop');
      return { ok: true, json: async () => ({ status: 'success', message: '已更新', restarting: updateRestarting }) };
    },
    () => { timeoutCalls += 1; return 1; }
  );
  await applyUpdate();
  assert.equal(updatePrepareCalls, 1);
  assert.equal(updateNotified, 1);
  assert.equal(updateFetches, 1);
  assert.equal(timeoutCalls, 0);
  assert.equal(buttons.btnApplyUpdate.disabled, true);
  assert.equal(buttons.btnApplyUpdateText.innerText, '正在安装，请稍候...');
  updateRestarting = false;
  await applyUpdate();
  assert.equal(updateFetches, 2);
  assert.equal(updateNotified, 1);
  assert.equal(buttons.btnApplyUpdate.disabled, false);
  assert.equal(buttons.btnApplyUpdateText.innerText, '一键更新');

  let cancelledFetches = 0;
  const cancelledWindow = {
    QSmithDesktop: {
      isDesktop: () => true,
      prepareUpdate: async () => false,
      notifyUpdateStarted: () => { throw new Error('cancelled update must not notify host'); }
    }
  };
  const cancelledUpdate = new Function('window', 'document', 'showToast', 'confirm', 'fetch', 'setTimeout',
    updateSource + '\nreturn window.applyAppUpdate;')(
    cancelledWindow,
    updateDocument,
    () => {},
    () => true,
    async () => { cancelledFetches += 1; return { ok: true, json: async () => ({}) }; },
    () => 1
  );
  await cancelledUpdate();
  assert.equal(cancelledFetches, 0);

  console.log('shutdown and update checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    _run_node(script)


def test_document_session_provider_flushes_project_state_and_flags_transient_pdf():
    script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('static/js/document-import-session.js', 'utf8');

function element() {
  return {
    value: '', hidden: false, disabled: false, textContent: '', innerHTML: '',
    classList: { add() {}, remove() {}, toggle() {} },
    setAttribute() {}, appendChild() {}, replaceChildren() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
    addEventListener() {}, remove() {}, dataset: {}
  };
}

function loadSession(options = {}) {
  const providers = {};
  const calls = [];
  const written = [];
  const storage = new Map();
  const localStorage = {
    getItem(key) { return storage.has(key) ? storage.get(key) : null; },
    setItem(key, value) { written.push(key); storage.set(key, String(value)); },
    removeItem(key) { storage.delete(key); }
  };
  const parsedQuestionsData = options.parsed || [];
  const parsedSourceReviewSnapshots = new WeakMap();
  let fetchResponder = options.fetchResponder || (async () => ({
    ok: true, status: 200,
    json: async () => ({ revision: 1, last_used_at: '2026-01-01T00:00:00Z', expires_at: '2026-01-02T00:00:00Z', question_count: parsedQuestionsData.length })
  }));
      const fetch = async (url, init) => {
        calls.push({ url, method: init && init.method || 'GET', body: init && init.body });
        return fetchResponder(url, init);
      };
      const fetchDocumentImportJson = async (url, options = {}) => {
        const response = await fetch(url, options);
        const data = await response.json();
        if (!response.ok) {
          const error = new Error(data.message || data.detail || 'request failed');
          error.httpStatus = response.status;
          throw error;
        }
        return data;
      };
  const window = {
    addEventListener() {}, removeEventListener() {}, dispatchEvent() {},
    __pdfCloudOnly: options.pdfCloudOnly === true,
    QSmithDesktop: {
      registerStateProvider(id, provider) { providers[id] = provider; }
    }
  };
  const document = {
    readyState: 'loading',
    addEventListener() {},
    getElementById() { return element(); },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement() { return element(); },
    body: element()
  };
  const context = {
    window, document, localStorage, console, fetch, fetchDocumentImportJson,
    setTimeout, clearTimeout, setInterval, clearInterval,
    AbortController, URLSearchParams, FormData, Blob,
    FileReader: class {}, navigator: { userAgent: '' }, location: { href: 'http://local/' },
    parsedQuestionsData, parsedSourceReviewSnapshots, parsedSourceReviewReport: null,
    parsedSourceSnapshot: () => '', showToast() {}
  };
  vm.runInNewContext(source, context);
  return { window, localStorage, storage, written, calls, parsedQuestionsData, provider: providers['document-import-session'] };
}

(async () => {
  const persistent = loadSession();
  assert.ok(persistent.provider, 'document import provider is registered');
  const session = persistent.window.QSmithDocumentImportSession;
  persistent.parsedQuestionsData.push({ content: 'draft', saved: false });
  session.begin({ projectId: 'project-1', documentType: 'docx', phase: 'completed' });
  session.saveSoon();
  const dirtyState = persistent.provider.state();
  assert.equal(dirtyState.dirty, true);
  assert.ok(dirtyState.reasons.some(reason => reason.code === 'import-project-unsaved'));
  const savedResult = await persistent.provider.flush();
  assert.deepEqual(savedResult, { remaining: [], errors: [] });
  assert.ok(persistent.written.includes('qsmith_v4_document_import_session_v1'));
  const stored = JSON.parse(persistent.storage.get('qsmith_v4_document_import_session_v1'));
  assert.equal(stored.version, 1);
  assert.ok(typeof stored.updatedAt === 'number');
  assert.equal(persistent.calls[0].url, '/api/document-projects/project-1/draft');
  assert.equal(persistent.calls[0].method, 'PUT');
  assert.equal(persistent.provider.state().dirty, false);

  const failed = loadSession({
    fetchResponder: async () => ({ ok: false, status: 503, json: async () => ({ message: 'unavailable' }) })
  });
  const failedSession = failed.window.QSmithDocumentImportSession;
  failed.parsedQuestionsData.push({ content: 'draft', saved: false });
  failedSession.begin({ projectId: 'project-2', documentType: 'docx', phase: 'completed' });
  failedSession.saveSoon();
  const failedResult = await failed.provider.flush();
  assert.equal(failedResult.remaining.length, 1);
  assert.equal(failedResult.remaining[0].code, 'import-project-save-failed');
  assert.equal(failed.provider.state().reasons[0].code, 'import-project-unsaved');

  const transient = loadSession({ pdfCloudOnly: true });
  const transientSession = transient.window.QSmithDocumentImportSession;
  transient.parsedQuestionsData.push({ content: 'pdf draft', saved: false });
  transientSession.begin({ taskId: 'cloud-task', documentType: 'pdf', phase: 'completed' });
  transientSession.saveSoon();
  transientSession.flush();
  assert.equal(transient.storage.size, 0, 'cloud-only PDF must not write local storage');
  assert.deepEqual(transient.calls, [], 'cloud-only PDF must not issue project requests');
  const transientState = transient.provider.state();
  assert.equal(transientState.dirty, true);
  assert.equal(transientState.reasons[0].code, 'import-transient-pdf-unsaved');
  const transientResult = await transient.provider.flush();
  assert.equal(transientResult.remaining[0].code, 'import-transient-pdf-unsaved');
  assert.equal(transient.storage.size, 0);

  console.log('document session provider checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    _run_node(script)


def test_paper_ocr_editor_import_and_api_state_providers():
    script = r"""
const fs = require('fs');
const assert = require('assert');

// --- paper provider ---
{
  const source = fs.readFileSync('static/js/paper.js', 'utf8');
  const start = source.indexOf('let initialPaperMetaSignature = null;');
  const end = source.indexOf('// Init on DOMContentLoaded', start);
  assert.ok(start >= 0 && end > start);
  const slice = source.slice(start, end);
  const prelude = `
    const STORAGE_KEY_CART = 'qsmith_v4_paper_cart';
    const STORAGE_KEY_META = 'qsmith_v4_paper_meta';
    let paperAgentAbortController = null;
    let bankQuestionsAbortController = null;
    let cartQuestionsLoadPromise = null;
    const paperActionInFlight = new Set();
    const storage = new Map();
    const localStorage = {
      getItem(key) { return storage.has(key) ? storage.get(key) : null; },
      setItem(key, value) { storage.set(key, String(value)); },
      removeItem(key) { storage.delete(key); }
    };
    let provider = null;
    const window = {
      PaperStore: {
        cart: [], meta: { title: '默认', paper_type: 'exam' },
        aiSelectionBusy: false, agentBusy: false,
        aiBlueprintLoading: false, aiReferenceLoading: false,
        cartQuestionLoad: { loading: false }
      },
      QSmithDesktop: { registerStateProvider(id, p) { if (id === 'paper') provider = p; } }
    };
    function saveCartToStorage() {
      if (window.PaperStore.cart.length === 0) localStorage.removeItem(STORAGE_KEY_CART);
      else localStorage.setItem(STORAGE_KEY_CART, JSON.stringify(window.PaperStore.cart));
    }
    function saveMetaToStorage() { localStorage.setItem(STORAGE_KEY_META, JSON.stringify(window.PaperStore.meta)); }
  `;
  const checks = `
    (() => {
      assert.ok(provider, 'paper provider registered');
      assert.equal(provider.state().dirty, false);
      window.PaperStore.cart.push({ id: 1, score: 5 });
      let state = provider.state();
      assert.equal(state.dirty, true);
      assert.equal(state.reasons[0].code, 'paper-cart-pending');
      const flushed = provider.flush();
      assert.deepEqual(flushed, { remaining: [], errors: [] });
      assert.equal(provider.state().dirty, false);
      assert.deepEqual(JSON.parse(storage.get(STORAGE_KEY_META)), window.PaperStore.meta);
      window.PaperStore.agentBusy = true;
      window.PaperStore.aiSelectionBusy = true;
      paperActionInFlight.add('word');
      paperActionInFlight.add('pdf:paper');
      paperActionInFlight.add('save');
      state = provider.state();
      const kinds = state.activeTasks.map(task => task.kind).sort();
      assert.deepEqual(kinds, ['paper-ai-agent', 'paper-ai-selection', 'paper-export-pdf', 'paper-export-word', 'paper-save']);
      assert.equal(state.activeTasks.find(task => task.kind === 'paper-ai-agent').canCancel, false);
      paperAgentAbortController = {};
      assert.equal(provider.state().activeTasks.find(task => task.kind === 'paper-ai-agent').canCancel, true);
    })();
  `;
  new Function('assert', prelude + slice + '\ninitDesktopPaperProvider();\n' + checks)(assert);
}

// --- OCR provider ---
{
  const source = fs.readFileSync('static/js/ocr.js', 'utf8');
  const start = source.indexOf('// Expose active OCR work to the desktop close/update state adapter.');
  assert.ok(start >= 0);
  const slice = source.slice(start);
  const prelude = `
    let contentOcrAbortController = null;
    let answerOcrAbortController = null;
    let aiSolveAbortController = null;
    let aiSolveCompletionTimer = null;
    let provider = null;
    const window = {
      SingleOcrFigures: { hasOpenCrop: () => false, hasPendingResults: () => false },
      QSmithDesktop: { registerStateProvider(id, p) { if (id === 'ocr') provider = p; } }
    };
  `;
  const checks = `
    (() => {
      assert.ok(provider, 'ocr provider registered');
      assert.deepEqual(provider.state(), { dirty: false, reasons: [], activeTasks: [] });
      contentOcrAbortController = {};
      answerOcrAbortController = {};
      aiSolveCompletionTimer = 1;
      window.SingleOcrFigures.hasOpenCrop = () => true;
      window.SingleOcrFigures.hasPendingResults = () => true;
      const kinds = provider.state().activeTasks.map(task => task.kind).sort();
      assert.deepEqual(kinds, ['ai-solve', 'ocr', 'ocr', 'ocr-crop', 'ocr-result']);
      assert.ok(provider.state().activeTasks.every(task => task.canCancel === true));
    })();
  `;
  new Function('assert', prelude + slice + checks)(assert);
}

// --- editor provider ---
{
  const source = fs.readFileSync('static/js/editor.js', 'utf8');
  const start = source.indexOf(
    "if (window.QSmithDesktop && typeof window.QSmithDesktop.registerStateProvider === 'function')",
    source.indexOf('window.isEditorModified = isEditorModified;')
  );
  const end = source.indexOf('// Custom Premium Confirmation Modal', start);
  assert.ok(start >= 0 && end > start);
  const slice = source.slice(start, end);
  const prelude = `
    let provider = null;
    const window = {
      isEditorModified: () => true,
      QSmithDesktop: { registerStateProvider(id, p) { if (id === 'editor') provider = p; } }
    };
  `;
  const checks = `
    (() => {
      assert.ok(provider, 'editor provider registered');
      assert.equal(provider.state().dirty, true);
      assert.equal(provider.state().reasons[0].code, 'editor-unsaved');
      assert.equal(provider.state().reasons[0].blocking, true);
      window.isEditorModified = () => false;
      assert.deepEqual(provider.state(), { dirty: false, reasons: [], activeTasks: [] });
    })();
  `;
  new Function('assert', prelude + slice + checks)(assert);
}

// --- import provider ---
{
  const source = fs.readFileSync('static/js/import.js', 'utf8');
  const start = source.indexOf('function desktopImportState()');
  const end = source.indexOf('window.generateSingleAnswer = generateSingleAnswer;', start);
  assert.ok(start >= 0 && end > start);
  const slice = source.slice(start, end);
  const prelude = `
    let questionDetailLoading = false;
    let saveQuestionInFlight = null;
    const parsedQuestionSaveInFlight = new Map();
    let parsedBatchSaveInFlight = null;
    let classifyRefineInFlight = false;
    let classifyRequestController = null;
    let parsedBatchClassificationInFlight = null;
    let activeParsedClassificationCount = 0;
    let activeDocumentCreation = null;
    let activeDocumentPoll = null;
    let activeParsedSolveRequests = 0;
    const parsedQuestionsData = [];
    let provider = null;
    const document = { getElementById() { return null; } };
    const window = {
      activePdfCropSession: null,
      QSmithDesktop: { registerStateProvider(id, p) { if (id === 'import-workspace') provider = p; } }
    };
  `;
  const checks = `
    (async () => {
      assert.ok(provider, 'import provider registered');
      assert.deepEqual(provider.state(), { dirty: false, reasons: [], activeTasks: [] });
      let release;
      const pending = new Promise(resolve => { release = resolve; });
      questionDetailLoading = true;
      saveQuestionInFlight = pending;
      parsedBatchSaveInFlight = pending;
      parsedQuestionSaveInFlight.set({}, pending);
      classifyRefineInFlight = true;
      classifyRequestController = {};
      parsedBatchClassificationInFlight = pending;
      activeDocumentCreation = { requestId: 'req-1' };
      activeDocumentPoll = { taskId: 'task-1' };
      activeParsedSolveRequests = 1;
      window.activePdfCropSession = { closed: false };
      const state = provider.state();
      assert.ok(state.activeTasks.some(task => task.kind === 'question-load' && task.canCancel === true));
      assert.ok(state.activeTasks.some(task => task.id === 'editor-save'));
      assert.ok(state.activeTasks.some(task => task.id === 'import-question-save'));
      assert.ok(state.activeTasks.some(task => task.id === 'import-batch-save'));
      assert.ok(state.activeTasks.some(task => task.kind === 'classify' && task.canCancel === true));
      assert.ok(state.activeTasks.some(task => task.kind === 'import-classify'));
      assert.ok(state.activeTasks.some(task => task.kind === 'document-import-create' && task.canCancel === true));
      assert.ok(state.activeTasks.some(task => task.kind === 'document-import' && task.canCancel === true));
      assert.ok(state.activeTasks.some(task => task.kind === 'ai-solve'));
      assert.ok(state.activeTasks.some(task => task.kind === 'pdf-crop'));
      const flushPromise = provider.flush();
      release();
      assert.deepEqual(await flushPromise, { remaining: [], errors: [] });
    })().catch(error => { console.error(error); process.exitCode = 1; });
  `;
  new Function('assert', prelude + slice + checks)(assert);
}

// --- api runtime provider ---
{
  const source = fs.readFileSync('static/js/api.js', 'utf8');
  const start = source.indexOf('// Desktop close/update state provider for shared API tasks.');
  assert.ok(start >= 0);
  const slice = source.slice(start);
  const prelude = `
    let libraryTransferBusy = '';
    let libraryTransferTask = null;
    const libraryTransferTerminal = new Set(['completed', 'failed']);
    let provider = null;
    const document = { readyState: 'complete' };
    const window = { QSmithDesktop: { registerStateProvider(id, p) { if (id === 'api-runtime') provider = p; } } };
  `;
  const checks = `
    (() => {
      assert.ok(provider, 'api runtime provider registered');
      assert.deepEqual(provider.state(), { dirty: false, reasons: [], activeTasks: [] });
      libraryTransferTask = { task_id: 'task-9', status: 'queued', operation: 'import' };
      let state = provider.state();
      assert.equal(state.activeTasks[0].id, 'task-9');
      assert.equal(state.activeTasks[0].kind, 'library-transfer-import');
      libraryTransferTask = { task_id: 'task-9', status: 'completed', operation: 'import' };
      assert.deepEqual(provider.state().activeTasks, []);
      libraryTransferBusy = 'export';
      libraryTransferTask = null;
      state = provider.state();
      assert.equal(state.activeTasks[0].id, 'library-transfer');
      assert.equal(state.activeTasks[0].state, 'running');
    })();
  `;
  new Function('assert', prelude + slice + checks)(assert);
}

console.log('provider checks passed');
"""
    _run_node(script)
