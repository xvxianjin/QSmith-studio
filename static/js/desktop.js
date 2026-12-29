/*
 * Desktop bridge for QSmith Studio.
 *
 * Browser mode keeps the existing page behavior. In the desktop WebView host,
 * business scripts read close/update state through this adapter instead of
 * touching host APIs directly. Messages sent to the host use the flat JSON
 * envelope { v: 1, type: <string> }.
 */
(() => {
    'use strict';

    const PROTOCOL_VERSION = 1;
    const FLUSH_TIMEOUT_MS = 8000;
    const providers = new Map();
    let flushInFlight = null;

    const webview = (() => {
        try {
            const candidate = window.chrome && window.chrome.webview;
            return candidate && typeof candidate.postMessage === 'function' ? candidate : null;
        } catch (error) {
            return null;
        }
    })();

    function text(value, fallback = '') {
        return String(value === undefined || value === null ? fallback : value)
            .replace(/\s+/g, ' ')
            .trim()
            .slice(0, 300);
    }

    function isDesktop() {
        return Boolean(webview);
    }

    function postMessage(message) {
        if (!webview) return false;
        let envelope;
        if (typeof message === 'string') {
            envelope = { v: PROTOCOL_VERSION, type: message };
        } else if (message && typeof message === 'object') {
            envelope = Object.assign({}, message, { v: PROTOCOL_VERSION });
        } else {
            return false;
        }
        if (typeof envelope.type !== 'string' || !envelope.type.trim()) return false;
        envelope.type = envelope.type.trim();
        try {
            webview.postMessage(envelope);
            return true;
        } catch (error) {
            return false;
        }
    }

    function sendCloseApp() {
        return postMessage({ v: PROTOCOL_VERSION, type: 'close-app' });
    }

    function notifyUpdateStarted() {
        return postMessage({ v: PROTOCOL_VERSION, type: 'update-started' });
    }

    function setProvider(id, patch) {
        const key = text(id);
        if (!key || !patch || typeof patch !== 'object') return () => {};
        const previous = providers.get(key) || { state: null, flush: null };
        const entry = {
            state: Object.prototype.hasOwnProperty.call(patch, 'state') ? patch.state : previous.state,
            flush: Object.prototype.hasOwnProperty.call(patch, 'flush') ? patch.flush : previous.flush
        };
        if (!entry.state && !entry.flush) return () => {};
        providers.set(key, entry);
        return () => {
            if (providers.get(key) === entry) providers.delete(key);
        };
    }

    function registerStateProvider(id, provider) {
        if (!provider) return () => {};
        const state = typeof provider === 'function'
            ? provider
            : typeof provider.state === 'function'
                ? provider.state
                : typeof provider.getState === 'function'
                    ? provider.getState
                    : null;
        const flush = typeof provider === 'function' ? null : provider.flush;
        return setProvider(id, {
            state: typeof state === 'function' ? state : null,
            flush: typeof flush === 'function' ? flush : null
        });
    }

    function registerFlushHandler(id, handler) {
        if (typeof handler !== 'function') return () => {};
        return setProvider(id, { flush: handler });
    }

    function sanitizeReason(raw, fallbackCode) {
        if (raw === undefined || raw === null) return null;
        if (typeof raw === 'string') {
            const message = text(raw);
            if (!message) return null;
            return { code: fallbackCode, message, blocking: false };
        }
        if (typeof raw !== 'object') return null;
        const code = text(raw.code, fallbackCode) || fallbackCode;
        const message = text(raw.message, code) || code;
        return { code, message, blocking: raw.blocking === true };
    }

    function sanitizeTask(raw) {
        if (!raw || typeof raw !== 'object') return null;
        const kind = text(raw.kind, 'task') || 'task';
        return {
            id: text(raw.id, kind) || kind,
            kind,
            state: text(raw.state, 'running') || 'running',
            canCancel: raw.canCancel === true
        };
    }

    function uniqueItems(items, keyOf) {
        const seen = new Set();
        return items.filter(item => {
            const key = keyOf(item);
            if (seen.has(key)) return false;
            seen.add(key);
            return true;
        });
    }

    function collectState() {
        const reasons = [];
        const activeTasks = [];
        let providerDirty = false;
        let canFlush = false;

        providers.forEach((entry, id) => {
            if (entry.flush) canFlush = true;
            if (!entry.state) return;
            try {
                const value = entry.state();
                if (!value || typeof value !== 'object') return;
                if (value.dirty === true) providerDirty = true;
                if (Array.isArray(value.reasons)) {
                    value.reasons.forEach(raw => {
                        const reason = sanitizeReason(raw, 'provider-reason');
                        if (reason) reasons.push(reason);
                    });
                }
                if (Array.isArray(value.activeTasks)) {
                    value.activeTasks.forEach(raw => {
                        const task = sanitizeTask(raw);
                        if (task) activeTasks.push(task);
                    });
                }
            } catch (error) {
                // Unknown state is treated conservatively: never let a failed
                // provider make the close path look safe.
                reasons.push({
                    code: 'state-provider-error',
                    message: `无法读取页面状态（${text(id, 'provider')}），请手动确认未保存内容。`,
                    blocking: true
                });
            }
        });

        const dedupedReasons = uniqueItems(reasons, item => `${item.code}\n${item.message}`);
        const dedupedTasks = uniqueItems(activeTasks, item => `${item.id}\n${item.kind}\n${item.state}`);
        return {
            v: PROTOCOL_VERSION,
            dirty: providerDirty || dedupedReasons.length > 0,
            reasons: dedupedReasons,
            activeTasks: dedupedTasks,
            canFlush
        };
    }

    function getCloseState() {
        try {
            return collectState();
        } catch (error) {
            return {
                v: PROTOCOL_VERSION,
                dirty: true,
                reasons: [{
                    code: 'close-state-unavailable',
                    message: '无法确认页面关闭状态，请手动确认未保存内容。',
                    blocking: true
                }],
                activeTasks: [],
                canFlush: false
            };
        }
    }

    function waitWithTimeout(promise, timeoutMs) {
        return new Promise(resolve => {
            let settled = false;
            const timer = setTimeout(() => {
                if (settled) return;
                settled = true;
                resolve({ timedOut: true });
            }, timeoutMs);
            Promise.resolve(promise).then(value => {
                if (settled) return;
                settled = true;
                clearTimeout(timer);
                resolve({ value });
            }, error => {
                if (settled) return;
                settled = true;
                clearTimeout(timer);
                resolve({ error });
            });
        });
    }

    function normalizeRemainingItem(raw) {
        if (raw === undefined || raw === null) return null;
        if (typeof raw === 'string') {
            const message = text(raw);
            return message ? { code: 'remaining', message, blocking: true } : null;
        }
        if (typeof raw !== 'object') return null;
        const code = text(raw.code, 'remaining') || 'remaining';
        const message = text(raw.message, code) || code;
        return { code, message, blocking: raw.blocking !== false };
    }

    async function runFlush() {
        const remaining = [];
        const errors = [];
        const entries = Array.from(providers.entries());

        // Flush in registration order so an earlier provider (for example an
        // import workspace that persists pending cards) settles before a later
        // provider inspects the shared state.
        for (const [id, entry] of entries) {
            if (typeof entry.flush !== 'function') continue;
            const result = await waitWithTimeout(Promise.resolve().then(() => entry.flush()), FLUSH_TIMEOUT_MS);
            if (result.timedOut) {
                errors.push({ provider: id, message: '保存处理超时' });
                continue;
            }
            if (result.error) {
                errors.push({ provider: id, message: '保存处理失败' });
                continue;
            }
            const value = result.value;
            if (!value || typeof value !== 'object') continue;
            if (Array.isArray(value.remaining)) {
                value.remaining.forEach(raw => {
                    const item = normalizeRemainingItem(raw);
                    if (item) remaining.push(item);
                });
            }
            if (Array.isArray(value.errors)) {
                value.errors.forEach(raw => {
                    if (raw === undefined || raw === null) return;
                    errors.push({ provider: id, message: '保存处理失败' });
                });
            }
        }

        // Re-read providers after flushing: an in-flight save may have settled
        // or a new blocking reason may have appeared.
        const after = collectState();
        after.reasons.forEach(reason => {
            remaining.push({ code: reason.code, message: reason.message, blocking: true });
        });
        after.activeTasks.forEach(task => {
            remaining.push({
                code: 'active-task',
                message: `${task.kind} 仍在进行（${task.state}）`,
                blocking: true
            });
        });

        const dedupedRemaining = uniqueItems(remaining, item => `${item.code}\n${item.message}`);
        return {
            // ``ok`` reports whether the flush itself completed without
            // errors/timeouts. Residual unsaved content is listed in
            // ``remaining`` so the host can ask the user to discard and close.
            ok: errors.length === 0,
            remaining: dedupedRemaining,
            errors
        };
    }

    function flushBeforeClose() {
        if (flushInFlight) return flushInFlight;
        flushInFlight = runFlush().finally(() => {
            flushInFlight = null;
        });
        return flushInFlight;
    }

    function detectPlatform() {
        let userAgent = '';
        let platform = '';
        try {
            userAgent = String((typeof navigator !== 'undefined' && navigator.userAgent) || '');
            platform = String((typeof navigator !== 'undefined' && navigator.platform) || '');
        } catch (error) {
            // Fall through to the generic label.
        }
        if (/Windows/i.test(userAgent) || /Win/i.test(platform)) return 'windows';
        if (/Macintosh|Mac OS X/i.test(userAgent) || /Mac/i.test(platform)) return 'macos';
        if (/Linux/i.test(userAgent) || /Linux/i.test(platform)) return 'linux';
        return 'other';
    }

    function launcherLabel() {
        const platform = detectPlatform();
        if (platform === 'windows') return '启动QSmith Studio.bat';
        if (platform === 'macos') return '启动QSmith Studio.command';
        return '启动QSmith Studio';
    }

    function shutdownConfirmMessage() {
        if (isDesktop()) {
            return '确定要关闭 QSmith Studio 吗？关闭后将停止本地服务并退出应用；若有未保存内容或正在运行的任务，应用会在退出前提示确认。';
        }
        return `确定要关闭 QSmith Studio 吗？关闭后网页端服务将停止运行，您需要重新双击运行工作区的「${launcherLabel()}」脚本才能再次使用。`;
    }

    function updateConfirmMessage(details) {
        const base = '将下载并安装新版，完成后 QSmith Studio 会自动重启并重新打开。题库数据、图片和设置不会被改动。';
        if (!details.length) return `${base}继续吗？`;
        return `${base}\n\n当前仍有未保存内容或正在进行的任务：\n- ${details.join('\n- ')}\n\n继续将放弃这些未保存内容，确定要更新吗？`;
    }

    async function prepareUpdate() {
        if (!isDesktop()) return true;
        let flushResult = null;
        try {
            flushResult = await flushBeforeClose();
        } catch (error) {
            flushResult = null;
        }
        const state = getCloseState();
        const details = [];
        state.reasons.forEach(reason => {
            if (reason.message) details.push(reason.message);
        });
        state.activeTasks.forEach(task => {
            details.push(`活动任务：${task.kind}（${task.state}）`);
        });
        if (flushResult && Array.isArray(flushResult.remaining)) {
            flushResult.remaining.forEach(item => {
                const message = item && typeof item === 'object' ? text(item.message) : text(item);
                if (message) details.push(message);
            });
        }
        if (flushResult && Array.isArray(flushResult.errors) && flushResult.errors.length) {
            details.push('部分内容未能完成保存');
        }
        if (flushResult && flushResult.ok === false && !details.length) {
            details.push('部分内容未能完成保存');
        }
        const message = updateConfirmMessage(uniqueItems(details, item => item));
        if (typeof window.confirm !== 'function') return true;
        return Boolean(window.confirm(message));
    }

    const adapter = Object.freeze({
        version: PROTOCOL_VERSION,
        isDesktop,
        postMessage,
        registerStateProvider,
        registerFlushHandler,
        getCloseState,
        flushBeforeClose,
        prepareUpdate,
        sendCloseApp,
        closeApp: sendCloseApp,
        notifyUpdateStarted,
        launcherLabel,
        getPlatform: detectPlatform,
        shutdownConfirmMessage
    });

    window.QSmithDesktop = adapter;
    window.__qsmithCloseState = getCloseState;
    window.__qsmithFlushBeforeClose = flushBeforeClose;
})();
