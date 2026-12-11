"""Teacher-edition Word structure: section ownership and non-question blocks.

The source text remains the single authority for block labels and question
numbers. Model fields are accepted only when they agree with the local source
range; otherwise the source-derived value wins. This keeps the database schema
unchanged: ``source_number`` and ``section_path`` are composed into ``source``
before persistence.
"""
from __future__ import annotations

import re
from bisect import bisect_right

from qsmith.questions.content_locks import (
    _NUMBER,
    _source_parts,
    formula_lock_review_reason,
)

NONQUESTION_LABELS = (
    "章节导学", "情境导入", "微思考", "易错辨析",
    "方法总结", "实验探究", "素养目标", "知识点填空",
)
_HARD_NONQUESTION_LABELS = frozenset(set(NONQUESTION_LABELS) - {"知识点填空", "易错辨析"})
_NONQUESTION_HEADING = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*"
    r"(章节导学|情境导入|微思考|易错辨析|方法总结|实验探究|素养目标|知识点填空)"
)
_SECTION_LABEL = re.compile(
    r"^(?:(?P<knowledge>知识点[ \t]*[一二三四五六七八九十]+)"
    r"|(?P<example>例[ \t]*\d+)"
    r"|(?P<angle>角度[ \t]*\d+)"
    r"|(?P<variant>变式(?:训练)?)"
    r"|(?P<practice>即学即练)"
    r"|(?P<special>专题强化[ \t]*\d+))"
)
_FILL_BLOCK_MARKER = re.compile(r"知识点填空|完成下列填空|阅读教材[^\n]{0,24}填空")
_PURE_NOTICE = re.compile(r"^(?:提示|结论|答案|分析)[：:]")
_TARGET_TABLE = re.compile(r"(?:物理观念|科学思维|科学态度|素养目标)")
_EXTRA_SECTION_LABEL = re.compile(
    r"^(?:易错辨析|即学即练|变式(?:训练)?|角度[ \t]*\d+|专题强化[ \t]*\d+)$"
)
_QUESTION_MARKERS = re.compile(
    r"[？?]|（\s*[1-9]\d*\s*）|\(\s*[1-9]\d*\s*\)|\\fillin\b"
    r"|\\begin\{choices\}|(?:^|\n)[ \t]*[A-D][.．、]|[×√]"
)
_LATEX_WRAPPER = re.compile(
    r"\\(?:textbf|textit|textrm|emph|underline)[ \t]*\{"
)
_TRUE_FALSE_MARKER = re.compile(r"[（(]\s*[×√]\s*[）)]")
_FORCE_ASK = re.compile(
    r"(?:如何|怎样|(?<![要请需])求|计算)[^\n]{0,80}(?:大小|方向|合力|加速度|速度|时间|距离|质量|力)"
)
_SUB_QUESTION = re.compile(r"^\s*[（(]\s*[1-9]\d*\s*[）)]", re.MULTILINE)


def _visible_label(value: str) -> str:
    """Remove presentation wrappers only; never rewrite the source itself."""
    value = _LATEX_WRAPPER.sub("", value)
    value = value.replace("}", "")
    value = re.sub(r"\*\*|__", "", value)
    return re.sub(r"[ \t\u3000]+", " ", value).strip()


def _normalized_label(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _source_headings(source: str) -> list[tuple[int, str, str]]:
    headings = []
    offset = 0
    for line in str(source or "").splitlines(keepends=True):
        label = _visible_label(line)
        notice = _NONQUESTION_HEADING.match(label)
        section = _SECTION_LABEL.match(label)
        if notice:
            headings.append((offset, _normalized_label(notice.group(1)), "nonquestion"))
        elif section:
            kind = next(key for key, value in section.groupdict().items() if value)
            title = re.sub(r"^[#\s]+", "", label).strip() or section.group(0)
            headings.append((offset, title, kind))
        offset += len(line)
    return headings


def _heading_paths(headings: list[tuple[int, str, str]]) -> list[tuple[int, str]]:
    paths = []
    current: list[str] = []
    for start, label, kind in headings:
        if kind in {"knowledge", "special"}:
            current = [label]
        elif kind == "nonquestion":
            if label == "易错辨析" and current:
                current = [current[0], label]
        elif not current:
            current = [label]
        else:
            current = [current[0], label]
        paths.append((start, " > ".join(current)))
    return paths


def _range_label(ranges, position):
    for start, end, label in ranges:
        if start <= position < end:
            return label
    return None


def _nonquestion_ranges(source: str, headings) -> list[tuple[int, int, str]]:
    ranges = []
    for index, (start, label, kind) in enumerate(headings):
        if kind != "nonquestion":
            continue
        end = headings[index + 1][0] if index + 1 < len(headings) else len(source)
        ranges.append((start, end, label))
    return ranges


def _fill_block_ranges(source: str, headings) -> list[tuple[int, int, int]]:
    ranges = []
    for match in _FILL_BLOCK_MARKER.finditer(source):
        end = len(source)
        for start, _label, _kind in headings:
            if start > match.start():
                end = start
                break
        ranges.append((match.start(), end, len(ranges)))
    return ranges


def _leading_number(value: str) -> int | None:
    match = _NUMBER.match(value)
    return int(match.group(1) or match.group(2)) if match else None


def _strip_leading_number(value: str, number: int | None) -> str:
    match = _NUMBER.match(value)
    if not match:
        return value
    found = int(match.group(1) or match.group(2))
    if number is not None and found != number:
        return value
    return value[match.end():].lstrip()


def _is_nonquestion_output(question: dict) -> bool:
    text = str(question.get("content") or "").strip()
    if not text:
        return True
    has_question = bool(_QUESTION_MARKERS.search(text))
    if _PURE_NOTICE.match(text) and not has_question:
        return True
    if _TARGET_TABLE.search(text) and not has_question:
        return True
    answer = re.sub(r"^\s*\[EXTRACTED_ORIGINAL\]", "", str(question.get("answer_markdown") or "")).strip()
    visible = _visible_label(text)
    if (not has_question and not answer
            and (_SECTION_LABEL.match(visible) or _NONQUESTION_HEADING.match(visible))):
        return True
    return False


def _is_context_intro(question: dict) -> bool:
    path = str(question.get("section_path") or "")
    if "情境导入" not in path:
        return False
    text = str(question.get("content") or "")
    answer = re.sub(r"^\s*\[EXTRACTED_ORIGINAL\]", "", str(question.get("answer_markdown") or "")).strip()
    structured = (
        _SUB_QUESTION.search(text) or _TRUE_FALSE_MARKER.search(text)
        or re.search(r"\\begin\{choices\}|(?:^|\n)[ \t]*[A-D][.．、]|\\fillin\b", text)
        or _FORCE_ASK.search(text)
    )
    return bool(not structured and _PURE_NOTICE.match(answer))


def _looks_like_fill_item(question: dict) -> bool:
    content = str(question.get("content") or "")
    if re.search(r"\\begin\{choices\}|(?:^|\n)[ \t]*[A-D][.．、]", content):
        return False
    return (question.get("question_type") == "fill_in_blank"
            or bool(re.search(r"\\fillin\b|(?:_|＿){3,}", content)))


def _comparison_key(value: str) -> str:
    value = re.sub(r"!\[[^\]]*\]\([^\n)]*\)", "", str(value or ""))
    value = re.sub(r"\\[A-Za-z]+", "", value)
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", value)


def _normalized_source(source: str) -> tuple[str, list[int]]:
    chars, positions = [], []
    index = 0
    while index < len(source):
        wrapper = _LATEX_WRAPPER.match(source, index)
        if wrapper:
            index = wrapper.end()
            continue
        char = source[index]
        if char == "}" or char in "*_":
            index += 1
            continue
        if char.isalnum() or "\u4e00" <= char <= "\u9fff":
            chars.append(char)
            positions.append(index)
        index += 1
    return "".join(chars), positions


def _content_position(source: str, content: str, start: int = 0, end: int | None = None) -> int | None:
    anchor = _comparison_key(content)
    if len(anchor) < 8:
        return None
    end = len(source) if end is None else end
    normalized, positions = _normalized_source(source[start:end])
    if not normalized:
        return None
    for size in range(min(24, len(anchor)), 7, -1):
        for offset in range(0, len(anchor) - size + 1):
            probe = anchor[offset:offset + size]
            found = normalized.find(probe)
            if found >= 0:
                return start + positions[found]
    return None


def _fill_position(source: str, content: str, ranges) -> int | None:
    for start, end, _key in ranges:
        position = _content_position(source, content, start, end)
        if position is not None:
            return position
    return None


def _compose_source(section_path: str, source_number: int | None, provenance: str) -> str:
    tokens = []
    if section_path:
        tokens.append(section_path.replace(" > ", " · "))
    if source_number is not None:
        tokens.append(f"第{source_number}题")
    provenance = str(provenance or "").strip()
    if provenance and provenance not in tokens:
        tokens.append(provenance)
    return " · ".join(tokens) or provenance


def _paragraph_range(text: str, position: int) -> tuple[int, int]:
    start = text.rfind("\n\n", 0, position) + 2
    end = text.find("\n\n", position)
    if end < 0:
        end = len(text)
    return start, end


def _source_question_segments(source: str) -> list[tuple[int, int]]:
    segments = []
    for part in _source_parts(source, []):
        if part.field not in {"content", "extra"}:
            continue
        text = part.text
        for pattern in (_TRUE_FALSE_MARKER, _FORCE_ASK):
            for match in pattern.finditer(text):
                start, end = _paragraph_range(text, match.start())
                segments.append((part.source_start + start, part.source_start + end))
        for match in _SUB_QUESTION.finditer(text):
            line_end = text.find("\n", match.start())
            line_end = len(text) if line_end < 0 else line_end
            line = text[match.start():line_end]
            if re.search(r"[？?]|为什么|是否|如何|怎样", line):
                start, end = _paragraph_range(text, match.start())
                segments.append((part.source_start + start, part.source_start + end))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(segments):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _question_ranges(final: list[dict], starts: list[int], ends: list[int | None], source: str) -> list[tuple[int, int]]:
    order = sorted(range(len(final)), key=lambda index: (starts[index], index))
    ranges = [(0, 0)] * len(final)
    for position, index in enumerate(order):
        start = max(0, starts[index])
        next_start = starts[order[position + 1]] if position + 1 < len(order) else len(source)
        end = ends[index] if isinstance(ends[index], int) and ends[index] > start else next_start
        if next_start > start:
            end = min(end, next_start)
        ranges[index] = (start, max(start, end))
    return ranges


def _uncovered_source_segments(source: str, ranges: list[tuple[int, int]]) -> list[dict]:
    uncovered = []
    for start, end in _source_question_segments(source):
        if any(start < covered_end and covered_start < end for covered_start, covered_end in ranges):
            continue
        excerpt = re.sub(r"\s+", " ", source[start:end]).strip()
        uncovered.append({
            "source_start": start,
            "source_end": end,
            "excerpt": excerpt[:160],
        })
    return uncovered


def _merge_formula_lock_review(question: dict, extra_items: list[dict], *, owned_total: int | None = None) -> None:
    review = question.get("source_review")
    review = review if isinstance(review, dict) else {}
    block = review.get("formula_lock_review") if isinstance(review.get("formula_lock_review"), dict) else {}
    items = list(block.get("items") or [])
    seen = {item.get("lock_id") for item in items}
    for item in extra_items:
        if item.get("lock_id") not in seen:
            seen.add(item.get("lock_id"))
            items.append(item)
    if not items:
        return
    if owned_total is None:
        owned_total = int(block.get("owned_total") or 0) + len(extra_items)
    reason = formula_lock_review_reason(items, max(owned_total, len(items)))
    reasons = [item for item in (review.get("reasons") or []) if not item.startswith("公式锁缺失 ")]
    reasons.append(reason)
    review["required"] = True
    review["blocking"] = True
    review["reasons"] = list(dict.fromkeys(reasons))
    review["formula_lock_review"] = {
        "blocking": True,
        "missing_count": len(items),
        "owned_total": max(owned_total, len(items)),
        "summary": f"{len(items)} 处原卷公式锁未恢复，例如 {items[0].get('formula') or items[0].get('lock_id')}。",
        "items": items,
    }
    question["source_review"] = review


def apply_teacher_structure(questions: list[dict], source: str, diagnostics: dict | None = None) -> list[dict]:
    """Attach section/number evidence, merge fill blocks and drop non-questions."""
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    source = str(source or "")
    headings = _source_headings(source)
    paths = _heading_paths(headings)
    path_starts = [item[0] for item in paths]
    nonquestion_ranges = _nonquestion_ranges(source, headings)
    fill_ranges = _fill_block_ranges(source, headings)
    content_matches = {
        item.get("question_index"): item for item in diagnostics.get("source_matches", [])
        if item.get("field") == "content" and isinstance(item.get("question_index"), int)
    }

    dropped: list[dict] = []
    fill_groups: dict[int, list[tuple[int, dict]]] = {}
    entries: list[tuple[str, int]] = []
    for index, question in enumerate(questions):
        content = str(question.get("content") or "")
        match = content_matches.get(index) or {}
        start = match.get("source_start")
        start = start if isinstance(start, int) else 0
        label = _range_label(nonquestion_ranges, start)
        leading = _visible_label(content)
        if not label:
            notice = _NONQUESTION_HEADING.match(leading)
            label = _normalized_label(notice.group(1)) if notice else None
        source_label = _range_label(fill_ranges, start)
        position = None
        if _looks_like_fill_item(question):
            position = _fill_position(source, content, fill_ranges)
        if position is None and index not in content_matches:
            position = _content_position(source, content)
        if position is not None and _looks_like_fill_item(question):
            start = position
            label = None
            source_label = _range_label(fill_ranges, start)
        elif position is not None:
            start = position
            label = _range_label(nonquestion_ranges, start)
            source_label = _range_label(fill_ranges, start)
        question["_word_source_start"] = start
        question["_word_source_end"] = match.get("source_end")
        question["_word_source_number"] = match.get("source_number")

        starts_with_label = bool(label and leading.startswith(label))
        if _is_context_intro(question):
            dropped.append({"question_index": index, "label": "情境导入"})
            continue
        if label in _HARD_NONQUESTION_LABELS and (starts_with_label or _is_nonquestion_output(question)):
            dropped.append({"question_index": index, "label": label})
            continue
        if (source_label is not None or label == "知识点填空") and _looks_like_fill_item(question):
            fill_key = source_label if source_label is not None else -1
            if fill_key not in fill_groups:
                entries.append(("fill", fill_key))
            question["_word_fill_block"] = True
            fill_groups.setdefault(fill_key, []).append((index, question))
            continue
        if _is_nonquestion_output(question):
            dropped.append({"question_index": index, "label": "结构门槛"})
            continue
        entries.append(("question", index))

    merged_fill = 0
    ordered: list[dict] = []
    index_map: dict[int, int | None] = {}
    for kind, value in entries:
        if kind == "question":
            index_map[value] = len(ordered)
            ordered.append(questions[value])
            continue
        group = fill_groups[value]
        group_indices = [item[0] for item in group]
        group_questions = [item[1] for item in group]
        if len(group) == 1:
            index_map[group_indices[0]] = len(ordered)
            ordered.append(group_questions[0])
            continue
        merged_fill += len(group) - 1
        first = dict(group_questions[0])
        first["content"] = "\n\n".join(str(item.get("content") or "").strip() for item in group_questions)
        answers = [str(item.get("answer_markdown") or "").strip() for item in group_questions]
        first["answer_markdown"] = "\n\n".join(answer for answer in answers if answer)
        first["question_type"] = "fill_in_blank"
        group_ends = [item.get("_word_source_end") for item in group_questions
                      if isinstance(item.get("_word_source_end"), int)]
        if group_ends:
            first["_word_source_end"] = max(group_ends)
        reviews = [item.get("source_review") for item in group_questions
                   if isinstance(item.get("source_review"), dict)]
        if reviews:
            reasons, excerpts, lock_items, seen = [], [], [], set()
            owned_total = 0
            for review in reviews:
                reasons.extend(review.get("reasons") or [])
                if review.get("source_excerpt"):
                    excerpts.append(review["source_excerpt"])
                formula_review = review.get("formula_lock_review") or {}
                formula_items = formula_review.get("items") or []
                owned_total += int(formula_review.get("owned_total") or len(formula_items))
                for lock_item in formula_items:
                    lock_id = lock_item.get("lock_id")
                    if lock_id in seen:
                        continue
                    seen.add(lock_id)
                    lock_items.append(lock_item)
            merged_review = {
                **reviews[0],
                "required": True,
                "blocking": True,
                "reasons": [reason for reason in dict.fromkeys(reasons)
                            if not reason.startswith("公式锁缺失 ")],
            }
            if excerpts:
                merged_review["source_excerpt"] = "\n\n".join(dict.fromkeys(excerpts))
            if lock_items:
                merged_review.pop("formula_lock_review", None)
            first["source_review"] = merged_review
            if lock_items:
                _merge_formula_lock_review(first, lock_items, owned_total=owned_total)
        index_map[group_indices[0]] = len(ordered)
        for old_index in group_indices[1:]:
            index_map[old_index] = None
        ordered.append(first)

    final = []
    final_starts: list[int] = []
    final_ends: list[int | None] = []
    example_counts: dict[str, int] = {}
    for question in ordered:
        content = str(question.get("content") or "")
        fill_block = bool(question.pop("_word_fill_block", False))
        match_source_number = question.pop("_word_source_number", None)
        match_source_end = question.pop("_word_source_end", None)
        model_source_number = question.get("source_number")
        if isinstance(model_source_number, str) and model_source_number.strip().isdigit():
            model_source_number = int(model_source_number.strip())
        local_source_number = match_source_number if type(match_source_number) is int else None
        if local_source_number is not None:
            if type(model_source_number) is int and model_source_number != local_source_number:
                diagnostics.setdefault("source_number_conflicts", []).append({
                    "question_index": len(final),
                    "model": model_source_number,
                    "local": local_source_number,
                    "source_excerpt": content[:120],
                })
            source_number = local_source_number
        elif type(model_source_number) is int:
            source_number = model_source_number
        else:
            source_number = _leading_number(content)
        content = _strip_leading_number(content, source_number)
        start = question.pop("_word_source_start", 0)
        start = start if isinstance(start, int) else 0
        model_section_path = question.get("section_path")
        model_section_path = model_section_path.strip() if isinstance(model_section_path, str) else ""
        position = bisect_right(path_starts, start) - 1
        local_section_path = paths[position][1] if position >= 0 else ""
        if local_section_path:
            if model_section_path and model_section_path != local_section_path:
                diagnostics.setdefault("section_path_conflicts", []).append({
                    "question_index": len(final),
                    "model": model_section_path,
                    "local": local_section_path,
                    "source_excerpt": content[:120],
                })
            section_path = local_section_path
        else:
            section_path = model_section_path
        extra_provenance = ""
        if model_section_path and model_section_path != local_section_path:
            leaf = model_section_path.split(" > ")[-1].strip()
            if leaf and _EXTRA_SECTION_LABEL.fullmatch(leaf) and leaf not in section_path:
                extra_provenance = leaf
        if fill_block:
            source_number = None
            if section_path and "知识点填空" not in section_path:
                section_path = f"{section_path} > 知识点填空"
        elif source_number is None and section_path and not re.search(r"例\s*\d+", section_path):
            root = section_path.split(" > ")[0]
            example_counts[root] = example_counts.get(root, 0) + 1
            section_path = f"{section_path} > 例{example_counts[root]}"
        question["source_number"] = source_number
        question["section_path"] = section_path
        question["content"] = content
        provenance = " · ".join(
            item for item in (str(question.get("source") or "").strip(), extra_provenance) if item
        )
        question["source"] = _compose_source(section_path, source_number, provenance)
        final.append(question)
        final_starts.append(start)
        final_ends.append(match_source_end if isinstance(match_source_end, int)
                          and match_source_end > start else None)

    ranges = _question_ranges(final, final_starts, final_ends, source)
    existing_locks = [
        {item.get("lock_id") for item in
         (((question.get("source_review") or {}).get("formula_lock_review") or {}).get("items") or [])}
        for question in final
    ]
    pending_locks: dict[int, list[dict]] = {}
    for item in (diagnostics.get("math_lock_review") or {}).get("items") or []:
        position = item.get("source_start")
        lock_id = item.get("lock_id")
        if not isinstance(position, int) or not lock_id:
            continue
        if any(lock_id in locks for locks in existing_locks):
            continue
        question_index = next((index for index, (start, end) in enumerate(ranges)
                               if start <= position < end), None)
        if question_index is not None:
            pending_locks.setdefault(question_index, []).append(item)
    for question_index, items in pending_locks.items():
        _merge_formula_lock_review(final[question_index], items)

    uncovered = _uncovered_source_segments(source, ranges)
    diagnostics["uncovered_source_segments"] = {
        "count": len(uncovered),
        "items": uncovered,
    }
    diagnostics["word_teacher_structure"] = {
        "questions_before": len(questions),
        "questions_after": len(final),
        "dropped_nonquestions": dropped,
        "merged_fill_items": merged_fill,
        "with_source_number": sum(type(question.get("source_number")) is int for question in final),
        "with_section_path": sum(bool(question.get("section_path")) for question in final),
        "source_number_conflicts": len(diagnostics.get("source_number_conflicts", [])),
        "section_path_conflicts": len(diagnostics.get("section_path_conflicts", [])),
        "uncovered_source_segments": len(uncovered),
        "index_map": index_map,
    }
    return final
