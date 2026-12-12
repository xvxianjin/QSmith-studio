/* Formula review is bound to an occurrence in one question field. */
let parsedFormulaPopover = null;
const parsedFormulaLocating = new WeakMap();

function parsedFormulaSpans(source) {
    const spans = [];
    replaceDelimitedMathForPreview(source, (whole, formula, left, right, offset) => {
        spans.push({start: offset + left.length, end: offset + whole.length - right.length,
            outerStart: offset, outerEnd: offset + whole.length, formula, display: left === '$$' || left === '\\['});
        return whole;
    });
    return spans;
}

function parsedFormulaRange(notice) {
    if (!Array.isArray(notice.formula_range) || typeof notice.formula_source !== 'string') return null;
    const chars = Array.from(notice.formula_source);
    return notice.formula_range.map(offset => chars.slice(0, offset).join('').length);
}

function parsedNoticeRange(notice, source) {
    if (!Array.isArray(notice.notice_range) || typeof notice.notice_source !== 'string'
            || notice.notice_source !== source) return null;
    const chars = Array.from(notice.notice_source);
    return notice.notice_range.map(offset => chars.slice(0, offset).join('').length);
}

function bindParsedFormula(notice, source, span) {
    notice.formula_source = source;
    notice.formula_range = [span.start, span.end].map(offset => Array.from(source.slice(0, offset)).length);
    notice.formula = source.slice(span.start, span.end);
    delete notice.binding_lost;
}

function trackParsedFormulaInput(input, q, field) {
    if (!q.source_review?.formula_notices?.length) return;
    let edit = null;
    input.addEventListener('beforeinput', () => {
        edit = {source: input.value, start: input.selectionStart, end: input.selectionEnd};
    });
    input.addEventListener('input', () => {
        syncParsedFormulaBindings(q, field, input.value, edit);
        edit = null;
    });
}

function parsedFormulaNoticePending(q, notice) {
    const review = q.source_review;
    const visionValid = review.verified_by === 'vision' && review.required === false
        && (!parsedSourceVisionVerifications.has(q) || parsedSourceVisionVerifications.get(q) !== null);
    return !notice.structure_only && notice.confirmed_by !== 'user' && !visionValid;
}

function syncParsedFormulaBindings(q, field, source, edit = null) {
    const spans = parsedFormulaSpans(source);
    for (const notice of q?.source_review?.formula_notices || []) {
        if (notice.field !== field) continue;
        const range = parsedFormulaRange(notice);
        if (!range) {
            // Older imports have no occurrence offsets. Only a unique match is safe.
            const matches = spans.filter(span => span.formula.trim() === String(notice.formula || '').trim());
            if (!notice.binding_lost && matches.length === 1) bindParsedFormula(notice, source, matches[0]);
            continue;
        }
        const old = notice.formula_source;
        if (old === source) continue;
        if (q.source_review.verified_by === 'vision') parsedSourceVisionVerifications.set(q, null);
        let prefix = 0;
        while (prefix < old.length && prefix < source.length && old[prefix] === source[prefix]) prefix++;
        let suffix = 0;
        while (suffix < old.length && suffix < source.length
                && old[old.length - suffix - 1] === source[source.length - suffix - 1]) suffix++;
        const shift = source.length - old.length;
        const insertedLength = edit ? source.length - old.length + edit.end - edit.start : -1;
        const overlaps = prefix + suffix > Math.min(old.length, source.length);
        const explicit = overlaps && edit?.source === old && insertedLength >= 0
            && source.slice(0, edit.start) === old.slice(0, edit.start)
            && source.slice(edit.start + insertedLength) === old.slice(edit.end);
        // Without an exact edit range, repeated text can make multiple occurrences indistinguishable.
        const ambiguous = !explicit && overlaps;
        const oldEnd = explicit ? edit.end : Math.max(prefix, old.length - suffix);
        prefix = explicit ? edit.start : Math.min(prefix, old.length - suffix, source.length - suffix);
        let [start, end] = range;
        const touched = prefix < end && oldEnd > start || (prefix === oldEnd && prefix >= start && prefix <= end);
        if (oldEnd <= start && !touched) { start += shift; end += shift; }
        else if (!ambiguous && prefix >= start && oldEnd <= end) end += shift;
        else if (touched) { start = -1; end = -1; }
        const span = spans.find(item => item.start === start && item.end === end);
        if (touched) delete notice.confirmed_by;
        if (span) bindParsedFormula(notice, source, span);
        else {
            delete notice.formula_range;
            notice.formula_source = source;
            notice.binding_lost = true;
            delete notice.confirmed_by;
        }
    }
    refreshParsedFormulaReviewState(q);
    return spans;
}

function refreshParsedFormulaReviewState(q) {
    const review = q?.source_review;
    if (!review?.formula_notices?.length) return;
    const pending = review.formula_notices.some(item => parsedFormulaNoticePending(q, item));
    review.formula_notice_required = pending;
    review.manual_formula_notice_confirmed = review.formula_notices.every(item => item.structure_only || item.confirmed_by === 'user');
    const reason = '原文中有无法确认的公式或字符，请对照原页查看。';
    review.reasons = (review.reasons || []).filter(item => item !== reason);
    if (pending) { review.reasons.push(reason); review.required = true; }
    else if (!review.reasons.length) review.required = false;
}

function prepareParsedFormulaPreview(q, field, source) {
    const spans = syncParsedFormulaBindings(q, field, source);
    const notices = q?.source_review?.formula_notices || [];
    // Every parsed math span is interactive. Diagnostics control the pending
    // state, but must not decide whether a missed OCR error can be repaired.
    const targets = spans;
    // Tokens survive the existing Markdown/choices pipeline without injecting HTML into source.
    // The self-closing '@@...@@' form is protected by the preview preprocessor.
    // A pure alphanumeric token would merge the surrounding prose with a
    // following \underline and turn the whole paragraph into one KaTeX span.
    let prefix = '@@QSMITH_FORMULA_REVIEW_';
    while (source.includes(prefix)) prefix += 'X';
    const entries = targets.map(span => ({...span, kind: 'formula', field}));
    for (const notice of notices) {
        if (!parsedFormulaNoticePending(q, notice) || parsedFormulaRange(notice)) continue;
        const range = parsedNoticeRange(notice, source);
        if (!range) continue;
        entries.push({kind: 'notice', start: range[0], end: range[1], notice, field});
    }
    entries.forEach((entry, index) => { entry.token = `${prefix}${index}@@`; });
    let prepared = source;
    const ordered = [...entries].sort((left, right) => {
        const leftStart = left.kind === 'notice' ? left.start : left.outerStart;
        const rightStart = right.kind === 'notice' ? right.start : right.outerStart;
        return rightStart - leftStart;
    });
    for (const entry of ordered) {
        const start = entry.kind === 'notice' ? entry.start : entry.outerStart;
        const end = entry.kind === 'notice' ? entry.end : entry.outerEnd;
        prepared = prepared.slice(0, start) + entry.token + prepared.slice(end);
    }
    return {source: prepared, entries};
}

function mountParsedFormulaPreview(container, prepared, q, index) {
    if (!container || !prepared.entries.length) return;
    const nodes = [];
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
        let rest = node.textContent;
        const fragment = document.createDocumentFragment();
        let changed = false;
        for (;;) {
            const matches = prepared.entries.map(entry => ({entry, offset: rest.indexOf(entry.token)}))
                .filter(match => match.offset >= 0).sort((a, b) => a.offset - b.offset);
            if (!matches.length) break;
            const {entry, offset} = matches[0];
            fragment.append(document.createTextNode(rest.slice(0, offset)));
            if (entry.kind === 'notice') {
                const noticeButton = document.createElement('button');
                noticeButton.type = 'button';
                noticeButton.className = 'formula-review-unresolved formula-review-notice-mark';
                noticeButton.dataset.formulaNotice = '1';
                noticeButton.textContent = '!';
                noticeButton.setAttribute('aria-label', '公式待核对');
                noticeButton.title = '公式待核对';
                noticeButton.onclick = () => {
                    if (parsedFormulaLocating.get(q) === entry.notice) parsedFormulaLocating.delete(q);
                    else parsedFormulaLocating.set(q, entry.notice);
                    const card = document.getElementById(`parsed-card-${index}`);
                    renderParsedCardPreview(card, parsedFormulaInput(index, 'content').value,
                        parsedFormulaInput(index, 'answer_markdown').value);
                };
                fragment.append(noticeButton);
                rest = rest.slice(offset + entry.token.length);
                changed = true;
                continue;
            }
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'formula-review-inline';
            button.dataset.formulaStart = entry.start;
            const locating = parsedFormulaLocating.get(q);
            const pending = (q.source_review?.formula_notices || []).some(item => {
                const range = parsedFormulaRange(item);
                return item.field === entry.field && parsedFormulaNoticePending(q, item)
                    && range?.[0] === entry.start && range[1] === entry.end;
            });
            button.classList.toggle('formula-review-pending', pending);
            button.classList.toggle('formula-review-available', !pending);
            button.classList.toggle('formula-review-locating', !!locating);
            button.setAttribute('aria-label', `${locating ? '选择' : '审核'}公式 ${entry.formula}`);
            button.title = locating ? '点击定位待核对公式'
                : pending ? '公式待审核，点击接受、修改或从原页截图'
                    : '点击检查、修改或从原页截图识别此公式';
            renderParsedFormulaMath(button, entry.formula, entry.display);
            button.onclick = () => {
                let notice = locating || (q.source_review?.formula_notices || []).find(item => {
                    const range = parsedFormulaRange(item);
                    return item.field === entry.field && range?.[0] === entry.start && range[1] === entry.end
                        && parsedFormulaNoticePending(q, item);
                });
                if (!notice) {
                    const review = q.source_review || (q.source_review = {});
                    const source = parsedFormulaInput(index, entry.field)?.value || '';
                    notice = {field: entry.field,
                        message: '用户主动检查公式', structure_only: true};
                    bindParsedFormula(notice, source, entry);
                    review.formula_notices = Array.isArray(review.formula_notices)
                        ? review.formula_notices : [];
                    review.formula_notices.push(notice);
                }
                if (locating) {
                    bindParsedFormula(notice, parsedFormulaInput(index, entry.field).value, entry);
                    parsedFormulaLocating.delete(q);
                    const card = document.getElementById(`parsed-card-${index}`);
                    renderParsedCardPreview(card, parsedFormulaInput(index, 'content').value,
                        parsedFormulaInput(index, 'answer_markdown').value);
                    const preview = card.querySelector(entry.field === 'content'
                        ? '.card-content-preview' : '.card-answer-preview');
                    openParsedFormulaReview(index, notice,
                        preview.querySelector(`[data-formula-start="${entry.start}"]`));
                    return;
                }
                openParsedFormulaReview(index, notice, button);
            };
            fragment.append(button);
            rest = rest.slice(offset + entry.token.length);
            changed = true;
        }
        if (changed) { fragment.append(document.createTextNode(rest)); node.replaceWith(fragment); }
    }
}

function renderParsedFormulaMath(host, value, display = false) {
    try {
        katex.render(value, host, {displayMode: display, throwOnError: true, trust: false, strict: 'ignore'});
        return true;
    } catch (_) {
        host.textContent = value;
        return false;
    }
}

function parsedFormulaInput(index, field) {
    return document.getElementById(`parsed-card-${index}`)?.querySelector(
        field === 'answer_markdown' ? '.card-answer-textarea' : '.card-content-textarea');
}

function closeParsedFormulaReview() {
    if (!parsedFormulaPopover) return;
    parsedFormulaPopover.abort.abort();
    parsedFormulaPopover.element.remove();
    parsedFormulaPopover.anchor?.classList.remove('formula-review-active');
    parsedFormulaPopover = null;
}

function parsedFormulaTargetIsCurrent(target) {
    return parsedQuestionsGeneration === target.generation && parsedQuestionsData[target.index] === target.question
        && document.getElementById(`parsed-card-${target.index}`) === target.card
        && parsedFormulaInput(target.index, target.notice.field)?.value === target.source;
}

function applyParsedFormulaCandidate(target, candidate, accept = false) {
    if (!parsedFormulaTargetIsCurrent(target)) {
        showToast('这道题已修改，请重新点击要审核的公式。', 'info');
        closeParsedFormulaReview();
        return false;
    }
    const value = String(candidate || '').trim();
    if (!value) return false;
    const input = parsedFormulaInput(target.index, target.notice.field);
    const related = target.question.source_review.formula_notices.filter(item => {
        const range = parsedFormulaRange(item);
        return item.field === target.notice.field && range?.[0] === target.start && range[1] === target.end;
    });
    input.setRangeText(value, target.start, target.end, 'end');
    syncParsedFormulaBindings(target.question, target.notice.field, input.value,
        {source: target.source, start: target.start, end: target.end});
    // Replacing the complete inner expression has an explicit target even when it changes every character.
    for (const notice of related) {
        bindParsedFormula(notice, input.value, {start: target.start, end: target.start + value.length});
        if (accept) notice.confirmed_by = 'user';
        else delete notice.confirmed_by;
    }
    refreshParsedFormulaReviewState(target.question);
    target.question[target.notice.field] = input.value;
    closeParsedFormulaReview();
    input.dispatchEvent(new Event('input', {bubbles: true}));
    updateParsedFormulaNotice(target.card, target.question);
    if (parsedSourceReviewReport) renderSourceIntegrityReport(parsedSourceReviewReport);
    window.QSmithDocumentImportSession?.saveSoon();
    return true;
}

function formulaSourcePageSearchText(target) {
    const value = String(target?.source || '');
    const start = Number.isSafeInteger(target?.start) ? target.start : 0;
    const end = Number.isSafeInteger(target?.end) ? target.end : start;
    const before = value.slice(Math.max(0, start - 240), start);
    const after = value.slice(end, Math.min(value.length, end + 600));
    const formula = String(target?.notice?.formula || '');
    return before + '\x00' + after + (formula ? '\x00' + formula : '') || value.slice(0, 400);
}

function openParsedFormulaReview(index, notice, anchor) {
    closeParsedFormulaReview();
    const question = parsedQuestionsData[index];
    const input = parsedFormulaInput(index, notice.field);
    const range = parsedFormulaRange(notice);
    if (!input || !range || input.value !== notice.formula_source) return;
    const target = {index, question, notice, source: input.value, start: range[0], end: range[1],
        generation: parsedQuestionsGeneration, card: document.getElementById(`parsed-card-${index}`)};
    const wordSource = window.currentDocumentType === 'docx'
        || question?.source_review?.verification?.document_type === 'docx';
    const panel = document.createElement('section');
    panel.className = 'formula-review-popover';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '审核当前公式');
    panel.innerHTML = `<div class="formula-review-heading"><strong>检查当前公式</strong><button type="button" class="formula-review-close" aria-label="关闭公式审核">×</button></div>
        <div class="formula-review-preview" aria-label="当前公式预览"></div>
        <p class="formula-review-hint">请对照原页检查字母、希腊符号、上下标和正负号。</p>
        <label class="formula-review-editor" hidden>修改公式 <span>LaTeX</span><textarea rows="3" aria-label="修改公式 LaTeX" spellcheck="false"></textarea></label>
        <p class="formula-review-error" hidden>公式暂时无法渲染，请检查输入。</p>
        <div class="formula-review-actions"><button type="button" class="formula-review-accept">接受</button><button type="button" class="formula-review-edit">修改</button><button type="button" class="formula-review-crop">${wordSource ? '从原 Word 截图识别' : '从原页截图识别'}</button></div>`;
    document.body.append(panel);
    const abort = new AbortController();
    parsedFormulaPopover = {element: panel, anchor, abort};
    anchor?.classList.add('formula-review-active');
    const editor = panel.querySelector('textarea');
    const preview = panel.querySelector('.formula-review-preview');
    const accept = panel.querySelector('.formula-review-accept');
    editor.value = notice.formula;
    const render = () => {
        const valid = renderParsedFormulaMath(preview, editor.value.trim());
        panel.querySelector('.formula-review-error').hidden = valid;
        accept.disabled = !valid || !editor.value.trim();
    };
    render();
    editor.oninput = render;
    panel.querySelector('.formula-review-close').onclick = closeParsedFormulaReview;
    accept.onclick = () => applyParsedFormulaCandidate(target, editor.value, true);
    panel.querySelector('.formula-review-edit').onclick = event => {
        panel.querySelector('.formula-review-editor').hidden = false;
        event.currentTarget.hidden = true;
        accept.textContent = '保存并接受';
        editor.focus();
        position();
    };
    const crop = panel.querySelector('.formula-review-crop');
    crop.disabled = !(window.pdfPageImages?.length || window.currentPdfTaskId);
    crop.title = crop.disabled ? '当前导入没有可供截图的原页' : '';
    crop.onclick = async () => {
        if (!parsedFormulaTargetIsCurrent(target)) return closeParsedFormulaReview();
        const pages = [...new Set(question.source_review?.source_pages || [])]
            .filter(page => Number.isInteger(page) && window.pdfPageNumbers.includes(page));
        let pageNumber = pages.length === 1 ? pages[0] : null;
        let focusBox = null;
        const searchText = formulaSourcePageSearchText(target);
        if (!window.pdfPageImages?.length || (searchText && window.currentPdfTaskId)) {
            const originalLabel = crop.textContent;
            crop.disabled = true;
            crop.textContent = !window.pdfPageImages?.length
                ? (wordSource ? '正在渲染原 Word 页面…' : '正在渲染原文档页面…')
                : '正在定位原页…';
            try {
                const ready = await window.ensureImportPageImages?.(searchText, pageNumber);
                if (!ready) throw new Error('无法取得原文档页面，暂时不能截图识别公式。');
                if (!pageNumber && ready.pageNumber) pageNumber = ready.pageNumber;
                if (Array.isArray(ready.focusBox) && ready.focusBox.length === 4
                        && (!ready.pageNumber || !pageNumber || ready.pageNumber === pageNumber)) {
                    focusBox = ready.focusBox;
                }
            } catch (error) {
                crop.disabled = false;
                crop.textContent = originalLabel;
                if (typeof window.showToast === 'function') {
                    window.showToast(error.message || '无法取得原文档页面。', 'error');
                }
                return;
            }
            if (!parsedFormulaTargetIsCurrent(target)) return closeParsedFormulaReview();
        }
        closeParsedFormulaReview();
        openPdfCropModalForQuestion(index, {targetField: notice.field,
            ...(pageNumber ? {pageNumber} : {}),
            ...(focusBox ? {focusBox} : {}),
            formulaReview: {target, field: notice.field, selection: {start: target.start, end: target.end}}});
    };
    function position() {
        const bounds = anchor?.getBoundingClientRect();
        if (!bounds || !anchor.isConnected) return closeParsedFormulaReview();
        const width = panel.offsetWidth;
        panel.style.left = `${Math.max(12, Math.min(bounds.left, innerWidth - width - 12))}px`;
        const below = bounds.bottom + 10;
        panel.style.top = `${Math.max(12, below + panel.offsetHeight <= innerHeight - 12
            ? below : bounds.top - panel.offsetHeight - 10)}px`;
    }
    position();
    accept.focus({preventScroll: true});
    document.addEventListener('pointerdown', event => {
        if (!panel.contains(event.target) && !anchor?.contains(event.target)) closeParsedFormulaReview();
    }, {signal: abort.signal});
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') { event.preventDefault(); closeParsedFormulaReview(); anchor?.focus(); }
    }, {signal: abort.signal});
    window.addEventListener('resize', position, {signal: abort.signal});
    document.addEventListener('scroll', position, {capture: true, signal: abort.signal});
}

function updateParsedFormulaNotice(card, q) {
    card.querySelector('.card-formula-review-notice')?.remove();
    card.querySelector('.formula-review-unresolved-fallback')?.remove();
    const unresolved = (q?.source_review?.formula_notices || []).filter(item =>
        parsedFormulaNoticePending(q, item) && !parsedFormulaRange(item));
    const fallback = unresolved.filter(item => {
        const input = parsedFormulaInput(parsedQuestionsData.indexOf(q), item.field);
        return !parsedNoticeRange(item, input?.value || '');
    });
    if (!fallback.length) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'formula-review-unresolved formula-review-unresolved-fallback';
    button.textContent = '!';
    button.setAttribute('aria-label', '公式待核对');
    button.title = '公式待核对';
    button.onclick = () => {
        if (parsedFormulaLocating.has(q)) parsedFormulaLocating.delete(q);
        else parsedFormulaLocating.set(q, fallback[0]);
        renderParsedCardPreview(card, card.querySelector('.card-content-textarea').value,
            card.querySelector('.card-answer-textarea').value);
    };
    card.querySelector('.card-content-preview')?.before(button);
}

async function finishParsedFormulaScreenshotReview(session, croppedUrl) {
    const current = () => !session.closed && window.activePdfCropSession === session
        && pdfCropTargetIsCurrent(session) && parsedFormulaTargetIsCurrent(session.formulaReview.target);
    const response = await fetch(croppedUrl);
    if (!response.ok) throw new Error('无法读取公式截图');
    const blob = await response.blob();
    if (!current()) return;
    const form = new FormData();
    form.append('file', new File([blob], 'formula-review.png', {type: blob.type || 'image/png'}));
    form.append('formula_only', 'true');
    document.getElementById('pdfCropConfirmBtn').textContent = '正在识别公式…';
    const ocrResponse = await fetch('/api/ocr', {method: 'POST', body: form,
        headers: {'X-Local-Token': localStorage.getItem('local_token') || ''}});
    const data = await ocrResponse.json();
    if (!current()) return;
    if (!ocrResponse.ok || data.status !== 'success' || !String(data.latex || '').trim()) {
        throw new Error(data.message || '公式截图识别失败，请重新框选后重试。');
    }
    const result = document.getElementById('pdfFormulaReviewResult');
    const candidate = document.getElementById('pdfFormulaReviewCandidate');
    const apply = document.getElementById('pdfFormulaReviewApply');
    document.getElementById('pdfFormulaReviewImage').src = croppedUrl;
    candidate.value = String(data.latex).trim();
    result.hidden = false;
    session.formulaResultReady = true;
    document.getElementById('pdfCropModal').classList.add('formula-crop-reviewing');
    document.getElementById('pdfCropTargetInstructions').textContent = '对照原页截图检查识别结果，可直接修改公式，确认后替换回题干继续审核。';
    const render = () => {
        const valid = renderParsedFormulaMath(document.getElementById('pdfFormulaReviewPreview'), candidate.value.trim());
        document.getElementById('pdfFormulaReviewError').hidden = valid;
        apply.disabled = !valid || !candidate.value.trim();
    };
    candidate.oninput = render;
    render();
    apply.onclick = () => {
        if (!current()) { showToast('题卡已修改，请重新打开公式审核。', 'info'); return; }
        if (!applyParsedFormulaCandidate(session.formulaReview.target, candidate.value)) return;
        closePdfCropModal();
        const target = session.formulaReview.target;
        renderParsedCardPreview(target.card, parsedFormulaInput(target.index, 'content').value,
            parsedFormulaInput(target.index, 'answer_markdown').value);
        // The crop dialog finishes its closing transition before focus returns to the formula.
        setTimeout(() => {
            if (parsedFormulaPopover || window.activePdfCropSession !== session || !session.closed
                    || parsedQuestionsData[target.index] !== target.question
                    || parsedFormulaInput(target.index, target.notice.field)?.value !== target.notice.formula_source) return;
            const range = parsedFormulaRange(target.notice);
            const preview = target.card.querySelector(target.notice.field === 'content'
                ? '.card-content-preview' : '.card-answer-preview');
            const anchor = preview?.querySelector(`[data-formula-start="${range?.[0]}"]`);
            if (anchor) {
                anchor.scrollIntoView({block: 'nearest'});
                openParsedFormulaReview(target.index, target.notice, anchor);
            }
        }, 320);
    };
    document.getElementById('pdfFormulaReviewRetry').onclick = () => {
        result.hidden = true;
        session.formulaResultReady = false;
        document.getElementById('pdfCropModal').classList.remove('formula-crop-reviewing');
        document.getElementById('pdfCropTargetInstructions').textContent = window.currentDocumentType === 'docx'
            ? '请在下方原 Word 页面中框选当前待审核公式，确认后进行专门识别。'
            : '请在下方原 PDF 页面中框选当前待审核公式，确认后进行专门识别。';
        clearPdfCropSelection();
    };
    result.scrollIntoView({block: 'nearest'});
    apply.focus({preventScroll: true});
}
