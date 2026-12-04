(() => {
    'use strict';
    if (window.__qsmithDevHotReload !== true) return;

    const APP_CSS = '/static/css/app.css';
    const POLL_INTERVAL = 1200;
    const LINK_SELECTOR = `link[rel="stylesheet"][href*="${APP_CSS}"]`;
    let checking = false;
    let lastVersion = '';
    let nextLink = null;

    const currentLink = () => document.querySelector(LINK_SELECTOR);

    async function checkStylesheet() {
        if (checking || document.hidden || nextLink) return;
        checking = true;
        try {
            const response = await fetch(APP_CSS, {method: 'HEAD', cache: 'no-store'});
            if (!response.ok) return;
            const etag = (response.headers.get('ETag') || '').replace(/^"|"$/g, '');
            const modified = response.headers.get('Last-Modified') || '';
            const version = etag || String(Date.parse(modified) || '');
            if (!version || version === lastVersion) return;

            const current = currentLink();
            if (!current) return;
            lastVersion = version;
            const url = new URL(current.href, location.href);
            url.searchParams.set('v', version);
            const replacement = current.cloneNode();
            replacement.href = url.href;
            replacement.addEventListener('load', () => {
                current.remove();
                nextLink = null;
                document.documentElement.dataset.qsmithCssHotReload = version;
                document.dispatchEvent(new CustomEvent('qsmith:css-hot-reload', {detail: {version}}));
            }, {once: true});
            replacement.addEventListener('error', () => {
                replacement.remove();
                nextLink = null;
                lastVersion = '';
            }, {once: true});
            nextLink = replacement;
            current.after(replacement);
        } catch (error) {
            // Static assets remain usable when a poll fails; the next tick retries.
        } finally {
            checking = false;
        }
    }

    setInterval(checkStylesheet, POLL_INTERVAL);
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) checkStylesheet();
    });
    setTimeout(checkStylesheet, 300);
})();
