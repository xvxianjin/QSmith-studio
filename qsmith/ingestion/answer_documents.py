"""Conservative parsing and alignment for independent answer documents."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata


MAX_ANSWER_DOCUMENT_TEXT = 500_000
MAX_ANSWER_MARKDOWN = 500_000
MAX_SOURCE_EXCERPT = 500_000

_NUMBERED_HEADING = re.compile(
    r"(?m)^[ \t]{0,3}(?:#{1,6}[ \t]+)?(?:\*\*[ \t]*)?"
    r"(?:(?:V|√|✓|✔|☑)[ \t]*)?"
    r"(?:第[ \t]*(?P<edition>\d{1,4})[ \t]*题[ \t]*(?:\*\*[ \t]*)?[.．、:：)）]?"
    r"|(?P<plain>\d{1,4})[ \t]*(?:\*\*[ \t]*)?[.．、:：)）](?!\d))"
    r"[ \t]*(?:\*\*[ \t]*)?"
)
_INLINE_NUMBER = re.compile(
    r"(?:^|[\s;；,，])(?:第[ \t]*)?(\d{1,4})[ \t]*(?:题)?[ \t]*[.．、:：)）](?!\d)"
)
_INLINE_CHOICE_LINE = re.compile(
    r"^[ \t]*(?:\d{1,4}[ \t]*[.．、:：)）][ \t]*[A-Ha-h]{1,4})"
    r"(?:[ \t,，;；]+\d{1,4}[ \t]*[.．、:：)）][ \t]*[A-Ha-h]{1,4})+[ \t]*$",
    re.M,
)
_INLINE_CHOICE_ITEM = re.compile(
    r"(\d{1,4})[ \t]*[.．、:：)）][ \t]*([A-Ha-h]{1,4})"
)
_RANGE_CHOICE_KEY = re.compile(
    r"(?<!\d)(\d{1,4})[ \t]*(?:[-~～—–至]|到)[ \t]*(\d{1,4})[ \t]*(?:题)?"
    r"[ \t]*[:：.．、]?[ \t]*((?:[A-Ha-h][ \t,，、;；]*){1,100})(?![A-Za-z0-9])"
)
_TABULAR_BLOCK = re.compile(
    r"\\begin\{tabular\*?\}(?:\[[^\]]*\])?(?:\{(?:[^{}]|\{[^{}]*\})*\})?"
    r"(.*?)\\end\{tabular\*?\}",
    re.S,
)


def _compact_answer_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"\s+", "", normalized)


def answer_identity(value: str) -> str:
    return _compact_answer_text(value).casefold()


def _question_number(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for index in range(max(0, start), min(len(chars), end)):
            if chars[index] not in "\r\n":
                chars[index] = " "
    return "".join(chars)


def _plain_table_cell(value: str) -> str:
    text = str(value or "").strip()
    for _ in range(3):
        updated = re.sub(
            r"\\(?:textbf|textit|mathbf|mathrm|text)\s*\{([^{}]*)\}",
            r"\1",
            text,
        ).strip()
        if updated == text:
            break
        text = updated
    return text


def _table_number(value: str):
    text = _plain_table_cell(value).strip("$ \t")
    return int(text) if re.fullmatch(r"[1-9]\d{0,3}", text) else None


def _answer_table_records(rows: list[list[str]]) -> list[dict]:
    if not rows:
        return []
    records = []
    consumed_rows = set()
    for index in range(len(rows) - 1):
        top, bottom = rows[index], rows[index + 1]
        if len(top) < 2 or len(top) != len(bottom):
            continue
        top_label = _plain_table_cell(top[0])
        bottom_label = _plain_table_cell(bottom[0])
        top_numbers = [_table_number(cell) for cell in top[1:]]
        if not all(number is not None for number in top_numbers):
            continue
        if not all(str(cell or "").strip() for cell in bottom[1:]):
            continue
        labeled = "题号" in top_label and "答案" in bottom_label
        sequential = (
            bool(top_numbers)
            and all(top_numbers[pos] + 1 == top_numbers[pos + 1]
                    for pos in range(len(top_numbers) - 1))
            and all(re.fullmatch(r"[A-Ha-h]{1,4}", str(cell or "").strip())
                    for cell in bottom[1:])
        )
        if not (labeled or sequential):
            continue
        for number, answer in zip(top_numbers, bottom[1:]):
            records.append({
                "source_number": number,
                "answer_markdown": str(answer).strip(),
                "alignment": "answer_table",
            })
        consumed_rows.update({index, index + 1})

    for index, row in enumerate(rows):
        if index in consumed_rows or not row:
            continue
        if len(row) >= 4 and len(row) % 2 == 0:
            paired_numbers = [_table_number(row[pos]) for pos in range(0, len(row), 2)]
            if (all(number is not None for number in paired_numbers)
                    and all(str(row[pos] or "").strip() for pos in range(1, len(row), 2))):
                for number, answer in zip(paired_numbers, row[1::2]):
                    records.append({
                        "source_number": number,
                        "answer_markdown": str(answer).strip(),
                        "alignment": "answer_table",
                    })
                continue
        number = _table_number(row[0])
        answer = " ".join(str(cell).strip() for cell in row[1:] if str(cell).strip())
        if number is not None and answer and len(answer) <= 20:
            records.append({
                "source_number": number,
                "answer_markdown": answer,
                "alignment": "answer_table",
            })
    return records


def _extract_table_answers(answer_text: str) -> tuple[list[dict], list[tuple[int, int]], int]:
    records = []
    spans = []
    table_count = 0
    for match in _TABULAR_BLOCK.finditer(answer_text):
        spans.append(match.span())
        rows = []
        for raw_line in match.group(1).splitlines():
            line = raw_line.strip()
            if (not line or line.startswith("\\hline") or line.startswith("\\cline")
                    or line.startswith("\\toprule") or line.startswith("\\midrule")
                    or line.startswith("\\bottomrule")):
                continue
            if line.endswith("\\\\"):
                line = line[:-2].rstrip()
            if "&" not in line or "\\multirow" in line or "\\multicolumn" in line:
                continue
            rows.append([cell.strip() for cell in line.split("&")])
        if rows:
            table_count += 1
            records.extend(_answer_table_records(rows))

    lines = answer_text.splitlines(keepends=True)
    offset = 0
    markdown_rows = []
    markdown_start = None
    markdown_end = None
    for line in lines:
        content = line.rstrip("\r\n")
        stripped = content.strip()
        cells = None
        separator = False
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            separator = bool(cells) and all(
                re.fullmatch(r":?-+:?", cell.replace(" ", "")) for cell in cells if cell
            )
        if cells is not None:
            if markdown_start is None:
                markdown_start = offset
            markdown_end = offset + len(content)
            if not separator:
                markdown_rows.append(cells)
        else:
            if markdown_rows:
                spans.append((markdown_start, markdown_end))
                table_count += 1
                records.extend(_answer_table_records(markdown_rows))
            markdown_rows = []
            markdown_start = None
            markdown_end = None
        offset += len(line)
    if markdown_rows:
        spans.append((markdown_start, markdown_end))
        table_count += 1
        records.extend(_answer_table_records(markdown_rows))
    return records, spans, table_count


def _extract_range_answers(answer_text: str) -> tuple[list[dict], list[tuple[int, int]]]:
    records = []
    spans = []
    for match in _RANGE_CHOICE_KEY.finditer(answer_text):
        start, end = int(match.group(1)), int(match.group(2))
        letters = re.sub(r"[^A-Ha-h]", "", match.group(3)).upper()
        if end < start or end - start + 1 != len(letters) or len(letters) > 100:
            continue
        spans.append(match.span())
        for offset, answer in enumerate(letters):
            records.append({
                "source_number": start + offset,
                "answer_markdown": answer,
                "alignment": "answer_range",
            })
    return records, spans


def _extract_inline_answers(answer_text: str) -> tuple[list[dict], list[tuple[int, int]]]:
    records = []
    spans = []
    for line_match in _INLINE_CHOICE_LINE.finditer(answer_text):
        spans.append(line_match.span())
        for item in _INLINE_CHOICE_ITEM.finditer(line_match.group(0)):
            records.append({
                "source_number": int(item.group(1)),
                "answer_markdown": item.group(2),
                "alignment": "inline_answer_key",
            })
    return records, spans


def _heading_answers(
    answer_text: str,
    masked_text: str,
) -> tuple[list[dict], dict]:
    matches = list(_NUMBERED_HEADING.finditer(masked_text))
    if not matches:
        return [], {
            "headings": 0,
            "duplicate_numbers": [],
            "ambiguous": [],
            "empty": [],
        }
    numbers = [
        int(match.group("edition") or match.group("plain"))
        for match in matches
    ]
    counts = Counter(numbers)
    duplicate_numbers = sorted(number for number, count in counts.items() if count > 1)
    blocks = []
    empty = []
    ambiguous = []
    for index, match in enumerate(matches):
        number = numbers[index]
        end = matches[index + 1].start() if index + 1 < len(matches) else len(answer_text)
        body = answer_text[match.end():end].strip()
        if not body:
            empty.append(number)
            continue
        inline_numbers = [
            int(found.group(1))
            for found in _INLINE_NUMBER.finditer(masked_text[match.end():end])
            if int(found.group(1)) != number
        ]
        if inline_numbers:
            ambiguous.append(number)
            continue
        blocks.append({
            "source_number": number,
            "answer_markdown": body,
            "alignment": "source_number",
        })
    duplicate_set = set(duplicate_numbers)
    accepted = [block for block in blocks if block["source_number"] not in duplicate_set]
    return accepted, {
        "headings": len(matches),
        "duplicate_numbers": duplicate_numbers,
        "ambiguous": sorted(set(ambiguous)),
        "empty": sorted(set(empty)),
    }


def extract_numbered_answers(answer_text: str) -> tuple[list[dict], dict]:
    """Extract explicit headings, answer tables, range keys, and compact choice keys."""
    if not isinstance(answer_text, str):
        answer_text = ""
    table_records, table_spans, table_count = _extract_table_answers(answer_text)
    masked = _blank_spans(answer_text, table_spans)
    range_records, range_spans = _extract_range_answers(masked)
    masked = _blank_spans(masked, range_spans)
    inline_records, inline_spans = _extract_inline_answers(masked)
    masked = _blank_spans(masked, inline_spans)
    heading_records, heading_report = _heading_answers(answer_text, masked)
    blocked_numbers = set(heading_report["duplicate_numbers"]) | set(heading_report["ambiguous"])
    by_number = {}
    extra_counts = {"table": 0, "range": 0, "inline": 0}
    for source, records in (
        ("table", table_records),
        ("range", range_records),
        ("inline", inline_records),
    ):
        for record in records:
            number = record["source_number"]
            if number in blocked_numbers or number in by_number:
                continue
            by_number[number] = record
            extra_counts[source] += 1
    for record in heading_records:
        by_number[record["source_number"]] = record
    accepted = [by_number[number] for number in sorted(by_number)]
    if not accepted:
        status = "not_numbered"
    elif heading_records and not any(extra_counts.values()):
        status = "numbered"
    elif heading_records:
        status = "mixed"
    elif extra_counts["table"]:
        status = "table"
    elif extra_counts["range"]:
        status = "compact"
    else:
        status = "inline"
    return accepted, {
        "status": status,
        "headings": heading_report["headings"],
        "accepted": len(accepted),
        "duplicate_numbers": heading_report["duplicate_numbers"],
        "ambiguous": heading_report["ambiguous"],
        "empty": heading_report["empty"],
        "tables": table_count,
        "table_answers": extra_counts["table"],
        "range_answers": extra_counts["range"],
        "inline_answers": extra_counts["inline"],
    }


def validate_alignment_payload(payload, questions: list[dict], answer_text: str) -> tuple[list[dict], dict]:
    """Keep only model alignments whose copied answer is grounded in the source."""
    raw_answers = payload.get("answers") if isinstance(payload, dict) else payload
    if raw_answers is None:
        raw_answers = []
    if not isinstance(raw_answers, list):
        raise ValueError("答案文档对齐结果不是有效数组。")
    answer_compact = _compact_answer_text(answer_text)
    index_counts = Counter()
    valid_items = []
    rejected = []
    for item in raw_answers:
        if not isinstance(item, dict):
            rejected.append("invalid_item")
            continue
        question_index = item.get("question_index")
        if type(question_index) is not int or not 0 <= question_index < len(questions):
            rejected.append("invalid_question_index")
            continue
        index_counts[question_index] += 1
        valid_items.append((question_index, item))

    accepted = []
    for question_index, item in valid_items:
        if index_counts[question_index] > 1:
            rejected.append("duplicate_question_index")
            continue
        answer_markdown = item.get("answer_markdown")
        source_excerpt = item.get("source_excerpt")
        if not isinstance(answer_markdown, str) or not answer_markdown.strip():
            rejected.append("empty_answer")
            continue
        if not isinstance(source_excerpt, str) or not source_excerpt.strip():
            rejected.append("missing_source_excerpt")
            continue
        if len(answer_markdown) > MAX_ANSWER_MARKDOWN or len(source_excerpt) > MAX_SOURCE_EXCERPT:
            rejected.append("answer_too_large")
            continue
        excerpt_compact = _compact_answer_text(source_excerpt)
        answer_compact_text = _compact_answer_text(answer_markdown)
        if not excerpt_compact or excerpt_compact not in answer_compact:
            rejected.append("source_excerpt_not_found")
            continue
        if answer_compact_text not in excerpt_compact:
            rejected.append("answer_not_grounded")
            continue
        question = questions[question_index]
        main_number = _question_number(question.get("source_number"))
        answer_number = _question_number(item.get("source_number"))
        if main_number is not None and answer_number is not None and main_number != answer_number:
            rejected.append("source_number_mismatch")
            continue
        accepted.append({
            "question_index": question_index,
            "source_number": main_number if main_number is not None else answer_number,
            "answer_markdown": answer_markdown.strip(),
            "source_excerpt": source_excerpt.strip(),
            "alignment": (
                "source_number"
                if main_number is not None and main_number == answer_number
                else "question_index"
            ),
        })
    return accepted, {
        "received": len(raw_answers),
        "accepted": len(accepted),
        "rejected_counts": dict(Counter(rejected)),
    }


def apply_answer_records(
    questions: list[dict],
    records: list[dict],
    *,
    source_name: str,
    alignment: str,
) -> dict:
    """Fill only empty answers; preserve existing answers and report conflicts."""
    by_number: dict[int, list[int]] = {}
    for index, question in enumerate(questions):
        number = _question_number(question.get("source_number"))
        if number is not None:
            by_number.setdefault(number, []).append(index)
    report = {
        "status": "no_match",
        "source_filename": str(source_name or ""),
        "alignment": alignment,
        "received": len(records),
        "matched": 0,
        "already_answered": 0,
        "conflicts": [],
        "rejected": [],
        "unmatched_numbers": [],
    }
    matched_numbers = set()
    for record in records:
        if not isinstance(record, dict):
            report["rejected"].append({"reason": "invalid_record"})
            continue
        answer = record.get("answer_markdown")
        if not isinstance(answer, str) or not answer.strip():
            report["rejected"].append({
                "question_index": record.get("question_index"),
                "source_number": record.get("source_number"),
                "reason": "empty_answer",
            })
            continue
        question_index = record.get("question_index")
        record_number = _question_number(record.get("source_number"))
        if type(question_index) is int and 0 <= question_index < len(questions):
            target_index = question_index
            main_number = _question_number(questions[target_index].get("source_number"))
            if main_number is not None and record_number is not None and main_number != record_number:
                report["rejected"].append({
                    "question_index": question_index,
                    "source_number": record_number,
                    "reason": "source_number_mismatch",
                })
                continue
        elif record_number is not None:
            candidates = by_number.get(record_number) or []
            if len(candidates) != 1:
                report["unmatched_numbers"].append(record_number)
                continue
            target_index = candidates[0]
        else:
            report["rejected"].append({"reason": "missing_question_reference"})
            continue

        answer = answer.strip()
        question = questions[target_index]
        existing = str(question.get("answer_markdown") or "").strip()
        if existing:
            if _compact_answer_text(existing) == _compact_answer_text(answer):
                report["already_answered"] += 1
            else:
                report["conflicts"].append({
                    "question_index": target_index,
                    "source_number": _question_number(question.get("source_number")),
                    "reason": "existing_answer_preserved",
                })
            continue
        question["answer_markdown"] = answer
        report["matched"] += 1
        if record_number is not None:
            matched_numbers.add(record_number)
    if report["matched"] and report["matched"] == report["received"]:
        report["status"] = "matched"
    elif report["matched"]:
        report["status"] = "partial"
    elif report["already_answered"] and not report["conflicts"] and not report["rejected"]:
        report["status"] = "already_present"
    report["unmatched_numbers"] = sorted(set(report["unmatched_numbers"]))
    return report
