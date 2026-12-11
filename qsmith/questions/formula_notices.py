"""Move import diagnostics out of question text without changing mathematics."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import hashlib
import re
import unicodedata

from qsmith.storage.question_assets import _mask_literals, markdown_literal_ranges
from qsmith.rendering.math_markdown import _is_escaped
from qsmith.questions.content_locks import _formulas


_NOTICE = re.compile(r"\[(?:公式(?:结构)?|特殊字符)待(?:核对|复核)(?:[：:][^\]\n]{0,200})?\]")
_WRAPPER = re.compile(r"\\(?:text|mathrm|mbox)\s*\{(\[(?:公式(?:结构)?|特殊字符)待(?:核对|复核)(?:[：:][^\]\n]{0,200})?\])\}")
_FIELD_NAMES = ("content", "answer_markdown")


def _shifted_position(position: int, replacements: list[tuple[int, int, str]]) -> int:
    """Map a source offset into the cleaned field after notice removals."""
    shift = 0
    for first, last, value in replacements:
        if last <= position:
            shift += len(value) - (last - first)
        elif first < position < last:
            return first + shift
        else:
            break
    return position + shift


def separate_formula_notices(questions: list[dict]) -> None:
    """Separate diagnostics on new import copies, preserving source evidence.

    Bound notices carry ``formula_source`` (the entire cleaned field),
    ``formula_range`` (half-open Unicode code-point offsets of INNER LaTeX),
    and ``formula`` (that exact slice, including whitespace). Field plus range
    identifies an occurrence even when expressions repeat. JavaScript callers
    must convert code-point offsets to UTF-16 offsets before string slicing.
    Unresolved notices omit all three keys. ``source_range`` and
    ``source_sha256`` continue to describe the original, uncleaned field.
    """
    for question in questions:
        notices = []
        for field in ("content", "answer_markdown"):
            original = question.get(field)
            if not isinstance(original, str):
                continue
            mask = list(_mask_literals(original))
            for first, last in markdown_literal_ranges(original):
                mask[first:last] = " " * (last - first)
            visible = "".join(mask)
            edits = []
            field_notices = []
            wrappers = {item.start(1): item for item in _WRAPPER.finditer(visible)
                        if not _is_escaped(visible, item.start())}
            source_sha256 = hashlib.sha256(original.encode()).hexdigest()
            for match in _NOTICE.finditer(visible):
                first, last = match.span()
                wrapper = wrappers.get(first)
                if wrapper:
                    first, last = wrapper.span()
                edits.append((first, last))
                field_notices.append({"field": field, "message": match.group(),
                                "source_range": list(match.span()),
                                "source_sha256": source_sha256,
                                "structure_only": match.group() == "[公式结构待核对]"})
            notices.extend(field_notices)
            if edits:
                formulas = []
                # Delimiters must belong to one complete parsed math span.
                # Adjacent $x$[notice]$y$ must never become the product $xy$.
                for span in _formulas(visible):
                    for left, right in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
                        if not (span.formula.startswith(left) and span.formula.endswith(right)):
                            continue
                        start, end = span.start + len(left), span.end - len(right)
                        formulas.append((span.start, span.end, start, end))
                        contained = [(first, last) for first, last in edits if start <= first <= last <= end]
                        residue = list(visible[start:end])
                        for first, last in contained:
                            residue[first-start:last-start] = " " * (last - first)
                        if contained and not "".join(residue).strip():
                            edits = [(first, last) for first, last in edits if not (start <= first <= last <= end)]
                            edits.append((span.start, span.end))
                        break
                merged = []
                for first, last in sorted(edits):
                    if merged and first <= merged[-1][1]:
                        merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
                    else:
                        merged.append((first, last))
                replacements = []
                for first, last in merged:
                    # Removing a diagnostic must not turn \alpha + x tokens
                    # into the different control word \alphax.
                    separator = (" " if re.search(r"\\[A-Za-z]+$", original[:first])
                                 and re.match(r"[A-Za-z]", original[last:]) else "")
                    replacements.append((first, last, separator))
                text = original
                for first, last, separator in reversed(replacements):
                    text = text[:first] + separator + text[last:]
                question[field] = text
                for notice in field_notices:
                    notice_start, notice_end = notice["source_range"]
                    wrapper = wrappers.get(notice_start)
                    marker_start = wrapper.start() if wrapper else notice_start
                    containing = next((item for item in formulas
                                       if item[2] <= notice_start <= notice_end <= item[3]), None)
                    preceding = next((item for item in reversed(formulas)
                                      if item[1] <= marker_start), None)
                    target = containing
                    if target is None and preceding is not None:
                        gap = original[preceding[1]:marker_start]
                        if all(char.isspace() or (unicodedata.category(char).startswith("P")
                                                 and char not in "\\`") for char in gap):
                            target = preceding
                    if target is None:
                        position = _shifted_position(marker_start, replacements)
                        notice.update(notice_source=text, notice_range=[position, position])
                        continue
                    _, _, start, end = target
                    # A notice-only math shell was removed as a whole.
                    if any(first <= start and end <= last for first, last, _ in replacements):
                        position = _shifted_position(marker_start, replacements)
                        notice.update(notice_source=text, notice_range=[position, position])
                        continue
                    start += sum(len(value) - (last - first)
                                 for first, last, value in replacements if last <= start)
                    end += sum(len(value) - (last - first)
                               for first, last, value in replacements if last <= end)
                    formula = text[start:end]
                    if formula.strip():
                        notice.update(formula=formula, formula_range=[start, end], formula_source=text)
                    else:
                        position = _shifted_position(marker_start, replacements)
                        notice.update(notice_source=text, notice_range=[position, position])
        if notices:
            review = question.setdefault("source_review", {})
            review["formula_notices"] = notices
            # A familiar but unsupported layout alone is not evidence of an
            # incorrect formula. Keep its record folded rather than shouting.
            review["formula_notice_required"] = (not (review.get("verified_by") == "vision"
                and review.get("required") is False)
                and any(not item["structure_only"] for item in notices))
            if review["formula_notice_required"]:
                review["required"] = True
                reason = "原文中有无法确认的公式或字符，请对照原页查看。"
                if reason not in review.setdefault("reasons", []):
                    review["reasons"].append(reason)


def _notice_entries(question: dict) -> list[dict]:
    review = question.get("source_review")
    if not isinstance(review, dict):
        return []
    entries = review.get("formula_notices")
    return [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []


def _retained_notice_messages(question: dict) -> Counter:
    messages = Counter(str(item.get("message") or "") for item in _notice_entries(question))
    for field in _FIELD_NAMES:
        messages.update(_NOTICE.findall(str(question.get(field) or "")))
    return messages


def _notice_owners(source_matches, source: str, start: int, end: int, count: int) -> set[int]:
    owners = set()
    for match in source_matches or ():
        if not isinstance(match, dict):
            continue
        index, first, last = (match.get(key) for key in ("question_index", "source_start", "source_end"))
        if (type(index) is not int or not 0 <= index < count
                or type(first) is not int or type(last) is not int
                or not 0 <= first <= start < end <= last <= len(source)
                or match.get("field") not in _FIELD_NAMES
                or source[first:last] != match.get("source_excerpt")):
            continue
        owners.add(index)
    return owners


def _context_key(value: str) -> str:
    # Formula content itself is deliberately excluded. A lost notice must be
    # located by its surrounding prose, never by the nearest formula.
    value = re.sub(r"<!--[\s\S]*?-->", " ", str(value or ""))
    value = re.sub(r"\${1,2}[\s\S]*?\${1,2}", " ", value)
    value = re.sub(r"\\[()\[\]]", " ", value)
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", value))


def _context_owner(questions: list[dict], source: str, start: int, end: int) -> int | None:
    context = _context_key(source[max(0, start - 120):min(len(source), end + 120)])
    if not context:
        return None
    scores = []
    for index, question in enumerate(questions):
        body = _context_key("\n".join(str(question.get(field) or "") for field in _FIELD_NAMES))
        longest = SequenceMatcher(None, context, body, autojunk=False).find_longest_match(
            0, len(context), 0, len(body)).size
        scores.append((longest / len(context), index))
    scores.sort(reverse=True)
    if not scores:
        return None
    best, index = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    if best >= 0.6 or (best >= 0.35 and best - second >= 0.1):
        return index
    return None


def _source_excerpt(source: str, start: int, end: int) -> str:
    return source[max(0, start - 120):min(len(source), end + 120)].strip()


_PAGE_MARKER = re.compile(r"<!--\s*MATHBANK_PDF_PAGE:(\d+)\s*-->")
_UNKNOWN_DISTANCE = 10 ** 9
_CROSS_PAGE_MAX_DISTANCE = 1200
_TEXT_ANCHOR_MIN = 8
_FORMULA_TOKEN = re.compile(
    r"\${1,2}[^$\n]{1,160}\${1,2}"
    r"|\\\([^\n]{1,160}?\\\)"
    r"|\\\[[^\n]{1,160}?\\\]"
)


def _page_ranges(source: str) -> list[tuple[int, int, int]]:
    markers = list(_PAGE_MARKER.finditer(source))
    ranges = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(source)
        ranges.append((int(marker.group(1)), marker.end(), end))
    return ranges


def _page_at(ranges: list[tuple[int, int, int]], offset: int) -> int | None:
    for page, start, end in ranges:
        if start <= offset <= end:
            return page
    return None


def _metadata_pages(question: dict) -> set[int]:
    pages = set()
    review = question.get("source_review")
    if isinstance(review, dict):
        for value in review.get("source_pages") or ():
            if type(value) is int and value > 0:
                pages.add(value)
    for figure in question.get("pdf_source_figures") or ():
        if isinstance(figure, dict) and type(figure.get("page_index")) is int:
            pages.add(figure["page_index"] + 1)
    return pages


def _question_span(question: dict, source: str, ranges: list[tuple[int, int, int]]):
    """Locate a card's prose on a page without using any formula heuristic."""
    body = "\n".join(str(question.get(field) or "") for field in _FIELD_NAMES).strip()
    if not body or not ranges:
        return None
    probe = body[:400]
    best = None
    for page, start, end in ranges:
        page_text = source[start:end]
        if not page_text.strip():
            continue
        match = SequenceMatcher(None, probe, page_text, autojunk=False).find_longest_match(
            0, len(probe), 0, len(page_text))
        if match.size < 20:
            continue
        if best is None or match.size > best[0]:
            best = (match.size, start + match.b, start + match.b + match.size, page)
    return None if best is None else (best[1], best[2], best[3])


def _formula_tokens(value: str) -> set[str]:
    return {re.sub(r"\s+", "", match.group()) for match in _FORMULA_TOKEN.finditer(str(value or ""))}


def _shares_cross_page_anchor(source: str, notice, question: dict) -> bool:
    excerpt = _source_excerpt(source, notice.start(), notice.end())
    body = "\n".join(str(question.get(field) or "") for field in _FIELD_NAMES)
    if _formula_tokens(excerpt) & _formula_tokens(body):
        return True
    left = _context_key(excerpt)
    right = _context_key(body)
    if not left or not right:
        return False
    return SequenceMatcher(None, left, right, autojunk=False).find_longest_match(
        0, len(left), 0, len(right)).size >= _TEXT_ANCHOR_MIN


def _cross_page_candidates(questions: list[dict], source: str,
                           ranges: list[tuple[int, int, int]], notice,
                           target_page: int) -> list[tuple[int, int]]:
    candidates = []
    for index, question in enumerate(questions):
        span = _question_span(question, source, ranges)
        if span is None or span[2] != target_page:
            continue
        start, end = span[0], span[1]
        distance = min(abs(start - notice.end()), abs(notice.start() - end))
        if distance > _CROSS_PAGE_MAX_DISTANCE:
            continue
        if not _shares_cross_page_anchor(source, notice, question):
            continue
        candidates.append((distance, index))
    return candidates


def _fallback_notice_owner(questions: list[dict], source: str, notice, matches):
    """Resolve an ambiguous notice by source range or by its page neighbours."""
    count = len(questions)
    covering = set()
    for match in matches or ():
        if not isinstance(match, dict):
            continue
        index, first, last = (match.get(key) for key in ("question_index", "source_start", "source_end"))
        if (type(index) is int and 0 <= index < count
                and type(first) is int and type(last) is int
                and 0 <= first <= notice.start() < notice.end() <= last <= len(source)
                and match.get("field") in _FIELD_NAMES):
            covering.add(index)
    if len(covering) == 1:
        return next(iter(covering)), "source_range"
    ranges = _page_ranges(source)
    page = _page_at(ranges, notice.start())
    if page is None:
        return None
    candidates = []
    for index, question in enumerate(questions):
        span = _question_span(question, source, ranges)
        if span is not None and span[2] == page:
            start, end = span[0], span[1]
            distance = (0 if start <= notice.start() < notice.end() <= end
                        else min(abs(start - notice.end()), abs(notice.start() - end)))
            candidates.append((distance, index))
        elif page in _metadata_pages(question):
            candidates.append((_UNKNOWN_DISTANCE, index))
    if candidates:
        return min(candidates)[1], "same_page_nearest"
    pages = [item[0] for item in ranges]
    if page - 1 in pages:
        previous = _cross_page_candidates(questions, source, ranges, notice, page - 1)
        if previous:
            return min(previous)[1], "previous_page"
    if page + 1 in pages:
        following = _cross_page_candidates(questions, source, ranges, notice, page + 1)
        if following:
            return min(following)[1], "next_page"
    return None


def review_missing_formula_notices(questions: list[dict], source: str, diagnostics: dict | None = None) -> dict:
    """Make a source notice that disappeared during splitting visibly blocking.

    The source marker is not reattached to a guessed formula. The owning card
    keeps the original excerpt and a blocking review reason instead.
    """
    source = str(source or "")
    notices = list(_NOTICE.finditer(source))
    report = {"source_notices": len(notices), "retained": 0, "missing": 0,
              "blocking_questions": [], "unassigned": [], "unattributed_attached": 0}
    if diagnostics is not None:
        diagnostics["pdf_formula_notice_review"] = report
    if not notices or not questions:
        if diagnostics is not None:
            required = sum(bool((question.get("source_review") or {}).get("required"))
                           for question in questions)
            blocking = sum(bool((question.get("source_review") or {}).get("blocking"))
                           for question in questions)
            diagnostics["source_review_count"] = required
            diagnostics["source_review_notice_count"] = required
            diagnostics["source_review_blocking_count"] = blocking
        return report
    matches = (diagnostics or {}).get("source_matches")
    owned = {}
    attached_unassigned = []
    for notice in notices:
        found = _notice_owners(matches, source, notice.start(), notice.end(), len(questions))
        owner = next(iter(found)) if len(found) == 1 else _context_owner(
            questions, source, notice.start(), notice.end())
        if owner is None:
            entry = {
                "message": notice.group(), "source_range": list(notice.span()),
                "source_excerpt": _source_excerpt(source, notice.start(), notice.end()),
                "reason": "源标记未能唯一归属到题卡，请对照原页核对相关公式。",
                "attached_question_index": None, "fallback": None,
            }
            fallback = _fallback_notice_owner(questions, source, notice, matches)
            if fallback is not None:
                fallback_owner, method = fallback
                entry.update(attached_question_index=fallback_owner, fallback=method)
                attached_unassigned.append((notice, fallback_owner, method, entry))
            report["unassigned"].append(entry)
        else:
            owned.setdefault(owner, []).append(notice)
    blocking = set()
    retained = 0
    retained_by_question = {}

    def remaining(index):
        if index not in retained_by_question:
            retained_by_question[index] = _retained_notice_messages(questions[index])
        return retained_by_question[index]

    for index, owned_notices in sorted(owned.items()):
        question = questions[index]
        retained_messages = remaining(index)
        lost = []
        for notice in owned_notices:
            if retained_messages[notice.group()] > 0:
                retained_messages[notice.group()] -= 1
                retained += 1
            else:
                lost.append(notice)
        if not lost:
            continue
        review = question.setdefault("source_review", {})
        verified = review.get("required") is False and review.get("verified_by") == "vision"
        first_notice = lost[0]
        excerpt = _source_excerpt(source, first_notice.start(), first_notice.end())
        entries = review.setdefault("formula_notices", [])
        for notice in lost:
            entries.append({
                "field": "", "message": notice.group(),
                "source_range": list(notice.span()),
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                "source_excerpt": _source_excerpt(source, notice.start(), notice.end()),
                "lost_in_split": True,
            })
        review["required"] = True
        if not verified:
            review["blocking"] = True
            review["disposition"] = "blocking"
            reason_codes = review.setdefault("reason_codes", [])
            if "source_formula_notice_missing" not in reason_codes:
                reason_codes.append("source_formula_notice_missing")
        reason = (f"源 OCR 中的 {first_notice.group()} 标记未在拆题结果中保留，"
                  "相关公式可能识别有误，请对照原页核对。")
        if reason not in review.setdefault("reasons", []):
            review["reasons"].append(reason)
        if not review.get("source_excerpt"):
            review["source_excerpt"] = excerpt
        report["missing"] += len(lost)
        if review.get("blocking"):
            blocking.add(index)
    for notice, index, method, entry in attached_unassigned:
        question = questions[index]
        review = question.setdefault("source_review", {})
        review["required"] = True
        review["blocking"] = True
        review["disposition"] = "blocking"
        reason_codes = review.setdefault("reason_codes", [])
        if "source_formula_notice_unassigned" not in reason_codes:
            reason_codes.append("source_formula_notice_unassigned")
        reason = ("源 OCR 中的 [公式待核对] 未能唯一归属，需人工确认它属于本题还是相邻题，"
                  "请对照原页核对相关公式。")
        if reason not in review.setdefault("reasons", []):
            review["reasons"].append(reason)
        if not review.get("source_excerpt"):
            review["source_excerpt"] = _source_excerpt(source, notice.start(), notice.end())
        messages = remaining(index)
        already_present = messages[notice.group()] > 0
        if already_present:
            messages[notice.group()] -= 1
            retained += 1
        else:
            review.setdefault("formula_notices", []).append({
                "field": "", "message": notice.group(),
                "source_range": list(notice.span()),
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                "source_excerpt": _source_excerpt(source, notice.start(), notice.end()),
                "unattributed": True, "fallback": method,
            })
        entry["retained_in_target"] = already_present
        blocking.add(index)
        report["unattributed_attached"] += 1
    report["blocking_questions"] = sorted(blocking)
    report["retained"] = retained
    if diagnostics is not None:
        required = sum(bool((question.get("source_review") or {}).get("required")) for question in questions)
        blocking = sum(bool((question.get("source_review") or {}).get("blocking")) for question in questions)
        diagnostics["source_review_count"] = required
        diagnostics["source_review_notice_count"] = required
        diagnostics["source_review_blocking_count"] = blocking
    return report
