"""Local guards for source material that the PDF split model must not rewrite."""

from collections import Counter, defaultdict
import re
import unicodedata

from qsmith.questions.content_locks import (_NUMBER, _formulas, _is_escaped,
                                              _source_parts, markdown_literal_ranges)

_FRAC = re.compile(r"\\(?:dfrac|tfrac|frac)(?![A-Za-z])[ \t]*")
_HAN = re.compile(r"[\u3400-\u9fff]")
_ITEM = re.compile(r"\\item(?![A-Za-z])")
_CHOICE_ENV = re.compile(r"\\begin\{choices\}(?:\[[^\]\n]*\])?([\s\S]*?)\\end\{choices\}")
_TABULAR = re.compile(r"\\begin\{tabular\}(?:\[[^\]\n]*\])?[\s\S]*?\\end\{tabular\}")
_TABULAR_HEAD = re.compile(r"\\begin\{tabular\}(?:\[[^\]\n]*\])?[ \t]*")
_LETTER = re.compile(r"(?m)^[ \t]*(?:[(（]([A-E])[)）]|([A-E])[.．、])[ \t]*")
# 纯排版间距命令，不代表公式语义；判断"格子是纯文字"时要先剔掉。
_SPACING = re.compile(r"\\(?:quad|qquad|enspace|thinspace|hfill|,|;|:|!)(?![A-Za-z])|\\hspace\*?\{[^{}]*\}")
_COLUMN_GAP = re.compile(
    r"(?:[ \t]*\\(?:qquad|quad|hfill)(?![A-Za-z])[ \t]*|[ \t]*\\hspace\*?\{[^{}]*\}[ \t]*)+"
)
_WIDE_GAP = re.compile(r"(?:[ \t]{3,}|\t+)")
_ALIGN_BLOCK_END = re.compile(
    r"\\begin\{(center|flushleft|flushright)\}[ \t]*\n?[ \t]*([^\n]*\S[^\n]*)\n?[ \t]*\\end\{\1\}[ \t\n]*$"
)
_HEADER_FORBIDDEN = re.compile(r"!\[|\[\[QSMITH_|\\(?:begin|end|item)\b|https?://", re.IGNORECASE)
_HEADER_BAD_END = re.compile(r"[.?!。？！;；,，:：]$")
_HEADER_LETTER = re.compile(r"[A-Za-z\u3400-\u9fff]")
_QUESTION = re.compile(r"^(\d{1,3})[.．、][ \t]*")
_FORBIDDEN = re.compile(r"\\(?:text|mbox|verb|operatorname)(?![A-Za-z])")
_ANSWER_LINE = re.compile(r"(?m)^[ \t]*【答案】[ \t]*([^\n]+)")
_EXPLANATION = re.compile(r"(?m)^[ \t]*【(?:解析|详解|解答)】")
_TEACHING_NOTES = re.compile(r"(?m)^[ \t]*【(?:标注|知识点|素养|方法)】")


def _group(text, start):
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    for at in range(start, len(text)):
        if _is_escaped(text, at):
            continue
        if text[at] == "{":
            depth += 1
        elif text[at] == "}":
            depth -= 1
            if not depth:
                return at
    return None


def _fraction(text, start):
    command = _FRAC.match(text, start)
    if not command:
        return None
    first = _group(text, command.end())
    if first is None:
        return None
    second = first + 1
    while second < len(text) and text[second] in " \t":
        second += 1
    stop = _group(text, second)
    if stop is None:
        return None
    return command.end() + 1, first, second + 1, stop


def clean_empty_fraction_wrappers(source):
    """Unwrap a complete inner fraction; never infer a missing operand."""
    patches = []
    unresolved = 0
    for span in _formulas(source, literal_ranges=markdown_literal_ranges(source)):
        formula = source[span.start:span.end]
        if _FORBIDDEN.search(formula) or len(formula) > 3000:
            continue
        covered_until = 0
        for match in _FRAC.finditer(formula):
            if match.start() < covered_until or _is_escaped(formula, match.start()):
                continue
            bounds = _fraction(formula, match.start())
            if not bounds:
                continue
            left, right, denominator, end = bounds
            if formula[denominator:end].strip():
                continue
            inner = formula[left:right].strip()
            inner_bounds = _fraction(inner, 0)
            if (inner_bounds and inner_bounds[-1] + 1 == len(inner)
                    and inner[inner_bounds[0]:inner_bounds[1]].strip()
                    and inner[inner_bounds[2]:inner_bounds[3]].strip()
                    and len(list(_FRAC.finditer(inner))) == 1):
                patches.append((span.start + match.start(), span.start + end + 1, inner))
                covered_until = end + 1
            else:
                unresolved += 1
    for start, end, value in reversed(patches):
        source = source[:start] + value + source[end:]
    return source, len(patches), unresolved


def _anchor(text):
    """Return a stable excerpt of a stem, Han first and Latin as a fallback.

    Chinese papers compare Han characters; English papers have none, and a
    Han-only anchor made every geometry guard silently match nothing.
    """
    first_line = text.lstrip().partition("\n")[0][:200]
    # 题号只用于定位，不参与题干比对；否则 "4. The position…" 与
    # 原生行 "The position…" 前缀永远差一个数字。
    first_line = re.sub(r"^\s*\d{1,3}\s*[.．、)）:：]?\s+", "", first_line)
    han = "".join(_HAN.findall(first_line))
    if len(han) >= 10:
        return han
    latin = re.sub(r"[^0-9A-Za-z]+", "", unicodedata.normalize("NFKC", first_line)).lower()
    return han + latin


def _same_stem(first, second):
    a, b = _anchor(first), _anchor(second)
    # Require an actual common phrase, independent of the model's numbering.
    return min(len(a), len(b)) >= 10 and a[:min(len(a), len(b), 20)] == b[:min(len(a), len(b), 20)]


def _choices(value):
    candidates = list(_CHOICE_ENV.finditer(value))
    if len(candidates) == 1:
        env = candidates[0]
        choices = list(_ITEM.finditer(env[1]))
        # AP 选择题是五选一；四个选项的旧格式保持原样。
        if len(choices) in (4, 5):
            return [(env.start(1) + choice.end(),
                     env.start(1) + choices[i+1].start() if i+1 < len(choices) else env.end(1))
                    for i, choice in enumerate(choices)]
        return None
    choices = list(_LETTER.finditer(value))
    labels = [match.group(1) or match.group(2) for match in choices]
    if labels not in (list("ABCD"), list("ABCDE")):
        return None
    return [(choice.end(), choices[i+1].start() if i+1 < len(choices) else len(value))
            for i, choice in enumerate(choices)]


def _set_option(value, option, replacement):
    bounds = _choices(value)
    if bounds is None:
        return None
    index = ord(option) - ord("A")
    if not 0 <= index < len(bounds):
        return None
    left, right = bounds[index]
    if right <= left:
        return None
    return value[:left].rstrip(" \t") + " " + replacement + "\n" + value[right:]


def _physical_question_lines(page):
    lines = []
    for block in page.get_text("dict", flags=0).get("blocks", []):
        for line in block.get("lines", []):
            lines.append((line["bbox"], "".join(span["text"] for span in line["spans"]).strip()))
    result = []
    for box, text in lines:
        head = _QUESTION.match(text)
        if not head:
            continue
        stem = text[head.end():]
        if not stem:
            next_lines = [(b, value) for b, value in lines
                          if 0 <= b[0] - box[2] <= 24 and abs(b[1] - box[1]) <= 2
                          and len(_anchor(value)) >= 10]
            if len(next_lines) == 1:
                stem = next_lines[0][1]
        if len(_anchor(stem)) >= 10:
            result.append((box, int(head[1]), stem))
    return result


def _question_owner(heads, x0, y0, page_width):
    """Return the closest question heading that can own an indented option row."""
    # AP-style choices are commonly indented 60-120pt from the question number.
    # Keep the column guard bounded so a right-column heading cannot claim a
    # left-column table merely because it is vertically closer.
    max_indent = max(42.0, float(page_width or 0) * .22)
    owners = [head for head in heads
              if head[0][1] < y0 and head[0][0] <= x0 + 12
              and x0 - head[0][0] <= max_indent]
    return max(owners, key=lambda head: head[0][1]) if owners else None


def _stroked_cells(page):
    drawings = page.get_drawings()
    if len(drawings) > 4500:
        return []
    return [item[1] for drawing in drawings if drawing["type"] == "s"
            for item in drawing["items"] if item[0] == "re"
            and 12 <= item[1].width <= page.rect.width * .5
            and 8 <= item[1].height <= page.rect.height * .12]


def _cell_words(words, area):
    inside = [w for w in words if area.x0 - .5 <= (w[0]+w[2])/2 <= area.x1 + .5
              and area.y0 - .5 <= (w[1]+w[3])/2 <= area.y1 + .5]
    return " ".join(w[4] for w in sorted(inside, key=lambda w: w[0]))


def _split_cells(cell_words):
    cells = []
    for word in cell_words:
        if cells and word[0] - cells[-1][-1][2] <= 6:
            cells[-1].append(word)
        else:
            cells.append([word])
    return cells


def _column_headers(words, spans, top, line_height, left_edge=0.0, right_edge=None):
    band = [w for w in words
            if top - line_height*2.6 <= (w[1]+w[3])/2 <= top - line_height*.55
            and w[0] >= left_edge
            and (right_edge is None or w[0] < right_edge)]
    if not band:
        return []
    edges = [left_edge]
    edges += [(first[1] + second[0]) / 2 for first, second in zip(spans, spans[1:])]
    tail = spans[-1][1] + 240
    edges.append(min(tail, right_edge) if right_edge is not None else tail)
    headers = [[] for _ in spans]
    for word in sorted(band, key=lambda w: (round(w[1]), w[0])):
        for index in range(len(spans)):
            if edges[index] <= word[0] < edges[index+1]:
                headers[index].append(word[4])
                break
    if any(not column for column in headers):
        return []
    return [" ".join(column) for column in headers]


def find_column_choices(page):
    """Recognize an option block laid out as two or more text columns.

    Many papers print a value table with no cell borders, so there is nothing
    to crop and nothing to stroke-detect. The option label plus the gap between
    the runs on that line is enough to recover "column: value" pairs.
    """
    words = page.get_text("words")
    if not words:
        return []
    heads = _physical_question_lines(page)
    found = []
    for word in words:
        match = re.fullmatch(r"\(([A-E])\)|([A-E])[.．、)]", word[4])
        if not match:
            continue
        letter = match.group(1) or match.group(2)
        x0, y0, x1, y1 = word[:4]
        center = (y0 + y1) / 2
        # 值单元格不能越过下一栏的起点，否则右栏正文会被当成本行的第三格。
        neighbours = [h[0][0] for h in heads if h[0][0] > x1 + 42]
        column_right = min(neighbours) - 2 if neighbours else page.rect.width
        runs = [w for w in words if w[0] > x1 - .5 and w[2] < column_right
                and abs((w[1]+w[3])/2 - center) <= max(3.0, (y1-y0)*.45)]
        cells = _split_cells(sorted(runs, key=lambda w: w[0]))
        if not 2 <= len(cells) <= 4:
            continue
        spans = [(min(w[0] for w in cell), max(w[2] for w in cell)) for cell in cells]
        owner = _question_owner(heads, x0, y0, page.rect.width)
        if not owner or y0 - owner[0][1] > page.rect.height*.35:
            continue
        _, number, stem = owner
        found.append({"question_number": number, "stem": stem, "option": letter,
                      "top": y0, "line_height": y1 - y0, "spans": spans, "label_right": x1,
                      "column_right": column_right,
                      "values": [" ".join(w[4] for w in cell) for cell in cells]})
    counts = Counter((item["question_number"], item["option"]) for item in found)
    unique = [item for item in found if counts[(item["question_number"], item["option"])] == 1]
    by_question = defaultdict(list)
    for item in unique:
        by_question[item["question_number"]].append(item)
    result = []
    for items in by_question.values():
        if len(items) < 2:
            continue
        first = min(items, key=lambda item: item["top"])
        headers = _column_headers(words, first["spans"], first["top"], first["line_height"],
                                  left_edge=first["label_right"] + 2,
                                  right_edge=first["column_right"])
        width = len(first["values"])
        if not headers or len(headers) != width:
            continue
        if any(len(item["values"]) != width for item in items):
            continue
        for item in items:
            item["headers"] = headers
        result.extend(sorted(items, key=lambda item: item["top"]))
    return result


def _option_text(value, option):
    bounds = _choices(value)
    if bounds is None:
        return ""
    index = ord(option) - ord("A")
    if not 0 <= index < len(bounds):
        return ""
    left, right = bounds[index]
    return value[left:right].strip()


def _close_math(piece):
    """Re-attach a lone `$` when one math span was cut into two columns."""
    if piece.count("$") % 2 == 0:
        return piece
    return "$" + piece if piece.endswith("$") else piece + "$"


def _rebalance_split_math(pieces):
    """Restore math delimiters only when a single `$...$` span was split across columns."""
    if all(piece.count("$") % 2 == 0 for piece in pieces):
        return pieces
    if len(pieces) == 2 and all(piece.count("$") % 2 == 1 for piece in pieces):
        return [_close_math(piece) for piece in pieces]
    if (len(pieces) >= 3 and pieces[0].startswith("$") and pieces[0].count("$") % 2 == 1
            and pieces[-1].endswith("$") and pieces[-1].count("$") % 2 == 1
            and all(piece.count("$") == 0 for piece in pieces[1:-1])):
        return [pieces[0] + "$", *(f"${piece}$" for piece in pieces[1:-1]), "$" + pieces[-1]]
    return None


def _split_spaced_cells(value, expected_count=None):
    """Split a single-line multi-column option separated by TeX or wide spacing."""
    stripped = str(value or "").strip()
    if not stripped or "\n" in stripped:
        return None
    for splitter in (_COLUMN_GAP, _WIDE_GAP):
        pieces = [piece.strip() for piece in splitter.split(stripped) if piece.strip()]
        if len(pieces) < 2:
            continue
        if expected_count is not None and len(pieces) != expected_count:
            continue
        balanced = _rebalance_split_math(pieces)
        if balanced is not None:
            return balanced
    return None


def _labeled_option(headers, values=None, current=""):
    """Join header names with values already present in the text.

    Values taken straight from the page are used only when the cell is plain
    text; formulas keep whatever LaTeX the transcript already has, split on the
    gaps the model used. Nothing is invented.
    """
    if not headers:
        return None
    current = current or ""
    # 视觉转译常把两列选项原样抄成 tabular；格子就是列值，直接按列名还原。
    cells = _tabular_cells(current)
    if cells is not None:
        cells = [re.sub(r"\\hline|\\\\", " ", cell).strip() for cell in cells]
        if len(cells) == len(headers) >= 2 and all(cells):
            return "; ".join(f"{head.strip()}: {cell}" for head, cell in zip(headers, cells))
    plain = r"[0-9A-Za-z][0-9A-Za-z ./°-]*"
    # `\quad`、`\,` 只是排版间距，出现它不代表格子里有公式。
    naked = _SPACING.sub(" ", current)
    if (values and len(values) == len(headers) and not re.search(r"[\\$]", naked)
            and all(re.fullmatch(plain, head.strip()) for head in headers)
            and all(re.fullmatch(plain, value.strip()) for value in values)):
        return "; ".join(f"{head.strip()}: {value.strip()}" for head, value in zip(headers, values))
    pieces = [piece.strip() for piece in _COLUMN_GAP.split(current) if piece.strip()]
    if len(pieces) == len(headers) >= 2:
        balanced = _rebalance_split_math(pieces)
        if balanced is not None and (
            not re.search(r"[\\$]", naked)
            or any(re.search(r"[$\\]", piece) for piece in balanced)
        ):
            return "; ".join(f"{head.strip()}: {piece}" for head, piece in zip(headers, balanced))
    wide = [piece.strip() for piece in _WIDE_GAP.split(current) if piece.strip()]
    if len(wide) == len(headers) >= 2 and all(re.search(r"[$\\]", piece) for piece in wide):
        balanced = _rebalance_split_math(wide)
        if balanced is not None:
            return "; ".join(f"{head.strip()}: {piece}" for head, piece in zip(headers, balanced))
    if len(headers) == 2 and (values is None or len(values) == 2) and "，" not in current:
        # 逗号或 and 是两列的分隔符；LaTeX 细间距 `\,` 里的逗号不算。
        pieces = [piece.strip() for piece in re.split(r"(?<!\\),", current)]
        if len(pieces) != 2 or not all(pieces):
            pieces = [piece.strip() for piece in re.split(r"\s+and\s+", current)]
        if len(pieces) == 2 and all(pieces):
            return f"{headers[0].strip()}: {pieces[0]}; {headers[1].strip()}: {pieces[1]}"
    return None


def find_choice_grids(page):
    """Recognize a local ruled grid to the right of a unique physical option."""
    if page.rotation:
        return []
    cells = _stroked_cells(page)
    if not 4 <= len(cells) <= 240:
        return []
    words = page.get_text("words")
    labels = []
    for word in words:
        match = re.fullmatch(r"\(([A-E])\)|([A-E])[.．、)]", word[4])
        if match:
            labels.append((*word[:4], match.group(1) or match.group(2)))
    heads = _physical_question_lines(page)
    result = []
    for word in labels:
        x0, y0, x1, y1, label = word[:5]
        center = (y0 + y1) / 2
        starts = [c for c in cells if 0 <= c.x0-x1 <= 18 and c.y0 <= center <= c.y1]
        if len(starts) != 1:
            continue
        cell = starts[0]
        top = sorted((c for c in cells if abs(c.y0-cell.y0) < 1 and abs(c.y1-cell.y1) < 1
                      and c.x0 >= cell.x0-.5), key=lambda c: c.x0)
        if not 2 <= len(top) <= 12 or any(not -.5 <= b.x0-a.x1 <= 2 for a, b in zip(top, top[1:])):
            continue
        bottom = cell.y1
        row_count = 1
        while row_count < 8:
            below = [[c for c in cells if 0 <= c.y0-bottom <= 2
                      and abs(c.x0-a.x0)<1 and abs(c.x1-a.x1)<1] for a in top]
            if not all(len(row)==1 for row in below):
                break
            next_bottom = below[0][0].y1
            if any(abs(row[0].y1 - next_bottom) >= 1 for row in below):
                break
            bottom = next_bottom
            row_count += 1
        if row_count < 2:
            continue
        owner = _question_owner(heads, x0, y0, page.rect.width)
        if not owner or y0 - owner[0][1] > page.rect.height*.35:
            continue
        _, number, stem = owner
        box = [cell.x0-.7, cell.y0-.7, top[-1].x1+.7, bottom+.7]
        values = [_cell_words(words, area) for area in top]
        headers = []
        for area in top:
            band = [w for w in words if area.x0 - .5 <= (w[0]+w[2])/2 <= area.x1 + .5
                    and cell.y0 - cell.height*1.9 <= (w[1]+w[3])/2 <= cell.y0 - 1]
            rows = {}
            for word in band:
                rows.setdefault(round((word[1]+word[3])/2), []).append(word)
            if not rows:
                headers = []
                break
            nearest = max(rows)
            headers.append(" ".join(w[4] for w in sorted(rows[nearest], key=lambda w: w[0])))
        dimensions = (page.rect.width, page.rect.height)*2
        result.append({"question_number": number, "stem": stem, "option": label[0],
                       "bbox": [round(x * 1000 / d,4) for x,d in zip(box, dimensions)],
                       "headers": headers, "values": values})
    counts=Counter((x["question_number"],x["option"]) for x in result)
    return [x for x in result if counts[(x["question_number"],x["option"])] == 1]


def _tabular_cells(value):
    """Split a lone tabular into cells, skipping a nested column preamble."""
    head = _TABULAR_HEAD.match(value.strip())
    if head is None:
        return None
    body = value.strip()[head.end():]
    if not body.endswith("\\end{tabular}") or not body.startswith("{"):
        return None
    depth = 0
    for index, char in enumerate(body):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return re.split(r"(?<!\\)&", body[index + 1:-len("\\end{tabular}")])
    return None


def _table_header_text(value):
    """Reduce a header cell to the visible column name used in option text."""
    text = re.sub(r"\\(?:underline|textbf|textit|textrm|textsf|texttt|text)\s*\{([^{}]*)\}",
                  r"\1", str(value or ""))
    text = re.sub(r"\\[A-Za-z]+", " ", text)
    text = re.sub(r"[{}$\\]", " ", text)
    text = re.sub(r"(?:\*\*|__|~~)", "", text)
    return " ".join(text.split()).strip(" *")


def _extract_trailing_tabular_headers(before):
    """Extract column names when a tabular header sits right before choices."""
    tables = list(_TABULAR.finditer(before))
    if not tables:
        return [], False
    header_table = tables[-1]
    tail = before[header_table.end():]
    closing = re.match(r"\s*\\end\{(?:center|flushleft|flushright)\}\s*", tail)
    rest = tail[closing.end():] if closing else tail
    is_trailing = not rest.strip()
    cells = _tabular_cells(header_table.group(0))
    headers = [_table_header_text(cell) for cell in cells or ()]
    if len(headers) < 2 or any(not header for header in headers):
        return [], False
    return headers, is_trailing


def _extract_standalone_column_headers(before):
    """Extract column names from a standalone spacing-separated header line."""
    align_match = _ALIGN_BLOCK_END.search(before)
    if align_match:
        prefix = before[:align_match.start()]
        line = align_match.group(2).strip()
    else:
        trimmed = before.rstrip()
        newline = trimmed.rfind("\n")
        if newline < 0:
            return []
        prefix = trimmed[:newline]
        line = trimmed[newline + 1:].strip()
    if not prefix.strip() or not line:
        return []
    line = re.sub(r"^#{1,6}[ \t]+", "", line).strip()
    if _QUESTION.match(line) or _HEADER_FORBIDDEN.search(line):
        return []
    raw_cells = None
    for splitter in (_COLUMN_GAP, _WIDE_GAP):
        parts = [part.strip() for part in splitter.split(line) if part.strip()]
        if 2 <= len(parts) <= 4:
            raw_cells = parts
            break
    if not raw_cells:
        return []
    headers = [_table_header_text(cell) for cell in raw_cells]
    if any(not header or len(header) > 48 or len(header.split()) > 6
           or _HEADER_BAD_END.search(header) or not _HEADER_LETTER.search(header)
           for header in headers):
        return []
    return headers


def normalize_tabular_choice_options(questions):
    """Convert multi-column header + tabular/spaced choices to one-line form.

    Visual transcription may keep a multi-column option table either as a header
    ``tabular`` followed by one ``tabular`` per choice, or as a standalone
    column-header line (e.g. ``\\textbf{Box} \\qquad \\textbf{Floor}``) followed
    by spacing-separated choices. The product renders such choices as
    ``Box: ...; Floor: ...`` so this pass makes that representation
    deterministic without a second model request.
    """
    normalized = 0
    for question in questions or ():
        value = str(question.get("content") or "")
        environments = list(_CHOICE_ENV.finditer(value))
        if len(environments) != 1:
            continue
        env = environments[0]
        before = value[:env.start()]
        bounds = _choices(value)
        if bounds is None:
            continue
        tabular_headers, is_trailing_tabular = _extract_trailing_tabular_headers(before)
        allow_spaced = True
        if tabular_headers and is_trailing_tabular:
            headers = tabular_headers
        else:
            headers = _extract_standalone_column_headers(before)
            if not headers and tabular_headers:
                # An earlier stem table only counts as a choice header when every
                # choice itself is still wrapped in a matching tabular.
                headers = tabular_headers
                allow_spaced = False
        if len(headers) < 2:
            continue
        replacements = []
        for index, (left, right) in enumerate(bounds):
            option_text = value[left:right].strip()
            option_cells = _tabular_cells(option_text)
            if option_cells is not None:
                option_cells = [re.sub(r"\\hline|\\\\", " ", cell).strip()
                                for cell in option_cells]
            elif allow_spaced and not option_text.startswith(f"{headers[0]}:"):
                option_cells = _split_spaced_cells(option_text, len(headers))
            if (option_cells is None or len(option_cells) != len(headers)
                    or any(not cell for cell in option_cells)):
                replacements = []
                break
            replacements.append((index, "; ".join(
                f"{header}: {cell}" for header, cell in zip(headers, option_cells))))
        if not replacements:
            continue
        updated = value
        for index, replacement in reversed(replacements):
            option = chr(ord("A") + index)
            candidate = _set_option(updated, option, replacement)
            if candidate is None:
                updated = value
                break
            updated = candidate
        if updated == value:
            continue
        span = _column_header_span(updated, headers)
        if span:
            updated = updated[:span[0]] + updated[span[1]:]
        question["content"] = updated
        normalized += 1
    return {"normalized": normalized}


def _column_header_span(value, headers):
    """Locate a standalone column-title row that only repeats the headers.

    The option text now names each column, so keeping the original title row
    would show the same two-column table twice in different shapes.
    """
    if not headers:
        return None
    match = _CHOICE_ENV.search(value) or _LETTER.search(value)
    if not match:
        return None
    outside = value[:match.start()]
    blocks = list(_TABULAR.finditer(outside))
    if blocks:
        block = blocks[-1]
        tail = outside[block.end():]
        # 标题表常被 \begin{center} 包住；标签前的 \begin{choices} 不能删除。
        closing = re.match(r"\s*\\end\{(?:center|flushleft|flushright)\}\s*", tail)
        rest = tail[closing.end():] if closing else tail
        if re.fullmatch(r"\s*(?:\\begin\{(?:choices|enumerate|itemize)\}\s*)?", rest):
            cells = _tabular_cells(outside[block.start():block.end()])
            if cells is None:
                return None
            start, end, source = block.start(), block.end(), " ".join(cells)
            opener = re.search(r"\\begin\{(?:center|flushleft|flushright)\}[ \t]*\n?[ \t]*$",
                               outside[:start])
            if opener:
                start = opener.start()
                end += closing.end() if closing else 0
        else:
            blocks = []
    if not blocks:
        align_match = _ALIGN_BLOCK_END.search(outside)
        if align_match:
            start, end, source = align_match.start(), len(outside), align_match.group(2)
        else:
            lines = list(re.finditer(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?[^\n]*\S[^\n]*$", outside))
            if not lines:
                return None
            line = lines[-1]
            if outside[line.end():].strip():
                return None
            start, source = line.start(), line.group(0)
            # 标题行与选项之间的空行一起删掉，避免选项前多出一段空白。
            end = len(outside)
    # 环境名、间距参数与命令名不算列名文字；\underline{Speed} 仍保留 Speed 参与比对。
    plain = re.sub(r"\\(?:begin|end)\{[^{}]*\}|\\hspace\*?\{[^{}]*\}", " ", source)
    words = Counter(re.findall(r"[0-9A-Za-z\u3400-\u9fff]+", re.sub(r"\\[A-Za-z]+", " ", plain)))
    expected = Counter(re.findall(r"[0-9A-Za-z\u3400-\u9fff]+", " ".join(headers)))
    if words and words == expected:
        return start, end
    return None


def protect_choice_grids(layout, document, *, crop, check_cancelled, columns_only=False):
    """Bind a physical choice table to the same numbered choice in the transcript.

    A table with cell borders may still be cropped when its cells are formulas.
    A borderless table only supplies the column names, and its option text is
    rebuilt from what the page already shows. Both paths end in the same
    "column: value" form, so one question never renders three different ways.

    ``columns_only`` skips the bordered-table crop so a final pass can repeat
    the column restoration without inserting the same crop a second time.
    """
    for index, page_state in enumerate(layout["pages"]):
        check_cancelled()
        text = layout["page_texts"][index]
        if not text:
            continue
        page = document[page_state["page_index"]]
        grids, columns = [], []
        try:
            grids = [] if columns_only else find_choice_grids(page)
            columns = find_column_choices(page)
        except (ValueError, TypeError, RuntimeError):
            continue
        if not grids and not columns:
            continue
        parts = [part for part in _source_parts(text, []) if part.field == "content"]

        def _match(number, stem):
            matches = [part for part in parts
                       if part.number in (None, number) and _same_stem(stem, part.text)]
            if len(matches) != 1 or _choices(matches[0].text) is None:
                return None
            return matches[0]

        patches = {}
        headers_by_part = {}
        letters_by_part = defaultdict(set)
        for grid in grids:
            part = _match(grid["question_number"], grid["stem"])
            if part is None:
                continue
            part_key = (part.source_start, part.source_end)
            current = patches.get(part_key, part.text)
            count = sum(f.get("kind") == "choice_table" for f in page_state["figures"])
            figure_id = f"p{page_state['page_index'] + 1}-grid{count + 1}"
            check_cancelled()
            # 纯文字格子（"Speed / Direction of Motion"）能直接还原成带列名的
            # 选项；带公式的格子仍用裁图，避免把压平的字形猜成 LaTeX。
            link = _labeled_option(grid["headers"], grid["values"],
                                   _option_text(current, grid["option"]))
            if link is None:
                asset = crop(page, grid["bbox"], figure_id)
                link = f"![选项表格]({asset})"
                page_state["figures"].append({"id": figure_id, "page_index": page_state["page_index"],
                    "bbox": grid["bbox"], "image_path": asset, "attached": True,
                    "kind": "choice_table", "option": grid["option"], "stem": grid["stem"],
                    "question_number": grid["question_number"], "review_reasons": []})
            else:
                headers_by_part[part_key] = grid["headers"]
                letters_by_part[part_key].add(grid["option"])
            replacement = _set_option(current, grid["option"], link)
            if replacement is None:
                continue
            patches[part_key] = replacement
        for item in columns:
            part = _match(item["question_number"], item["stem"])
            if part is None:
                continue
            part_key = (part.source_start, part.source_end)
            current = patches.get(part_key, part.text)
            link = _labeled_option(item["headers"], item["values"],
                                   _option_text(current, item["option"]))
            if link is None:
                continue
            headers_by_part[part_key] = item["headers"]
            letters_by_part[part_key].add(item["option"])
            replacement = _set_option(current, item["option"], link)
            if replacement is None:
                continue
            patches[part_key] = replacement
        for (left, right), value in sorted(patches.items(), reverse=True):
            key = (left, right)
            if len(letters_by_part[key]) >= 4:
                span = _column_header_span(value, headers_by_part.get(key))
                if span:
                    value = value[:span[0]] + value[span[1]:]
            text = text[:left] + value + text[right:]
        layout["page_texts"][index] = text


def _choice_stem_identity(value):
    stem = re.split(r"\\begin\{choices\}|(?m:^[ \t]*A[.．、])", value, maxsplit=1)[0].strip()
    start = _NUMBER.match(stem)
    if start:
        stem = stem[start.end():]
    stem = unicodedata.normalize("NFKC", stem)
    stem = re.sub(r"\\(?:left|right)(?![A-Za-z])", "", stem)
    stem = re.sub(r"\\(?:dfrac|tfrac)(?![A-Za-z])", lambda _m: r"\frac", stem)
    stem = re.sub(r"\\(?:[,;!:]|quad(?![A-Za-z])|qquad(?![A-Za-z]))", "", stem)
    stem = re.sub(r"\\([lg])eqslant(?![A-Za-z])", r"\\\1eq", stem)
    stem = re.sub(r"\\mid(?![A-Za-z])", "|", stem)
    return re.sub(r"\s+", "", stem).rstrip("。.")


def restore_dropped_choice_blocks(questions, parts):
    """Restore the complete four-option source block, for an exact unique stem."""
    candidates = defaultdict(list)
    all_stems = Counter()
    for part in parts:
        stem = _choice_stem_identity(part.text)
        if not stem:
            continue
        all_stems[stem] += 1
        match = _CHOICE_ENV.search(part.text)
        bounds = _choices(part.text) if match else None
        if (part.number is not None and bounds
                and all(part.text[a:b].strip() for a, b in bounds)):
            candidates[stem].append(match[0])
    output = [(q, _choice_stem_identity(q.get("content") or "")) for q in questions]
    output_counts = Counter(stem for _, stem in output)
    restored = 0
    for question, stem in output:
        if len(stem) < 12 or all_stems[stem] != 1 or output_counts[stem] != 1:
            continue
        blocks = candidates.get(stem, [])
        content = question.get("content") or ""
        if (len(blocks) != 1 or question.get("question_type") not in {"single_choice", "multi_choice", "multiple_choice"}
                or re.search(r"\\(?:begin\{choices\}|item\b)|(?m:^[ \t]*[A-D][.．、])", content)):
            continue
        question["content"] = content.rstrip() + "\n\n" + blocks[0]
        restored += 1
    return restored


def enforce_source_fields(questions, source, layout):
    """Use uniquely associated explicit source answer blocks and table crops."""
    report = {"answer_blocks_restored": 0, "choice_tables_restored": 0}
    annotated = {}
    for index, part in enumerate(_source_parts(source, [])):
        if part.field == "content":
            annotated[index] = (part, None)
        elif part.field == "answer_markdown" and part.owner in annotated:
            declared = _ANSWER_LINE.match(part.text.lstrip())
            if not declared or not _EXPLANATION.search(part.text, declared.end()):
                continue
            # The whole labelled original block is read-only. Teaching tags
            # and page markers aren't part of the solution.
            note = _TEACHING_NOTES.search(part.text, declared.end())
            value = part.text[:note.start() if note else len(part.text)].strip()
            if len(value) <= 12000 and len(list(_ANSWER_LINE.finditer(value))) == 1:
                annotated[part.owner] = (annotated[part.owner][0], value)
    table_figures = [f for page in layout["pages"] for f in page["figures"] if f.get("kind") == "choice_table"]
    for part, value in annotated.values():
        if value is None:
            continue
        matches = [q for q in questions if _same_stem(part.text,q.get("content") or "")]
        if len(matches) != 1 or sum(_same_stem(other.text,matches[0].get("content") or "")
                                    for other, _ in annotated.values()) != 1:
            continue
        question=matches[0]
        if question.get("answer_markdown") != value:
            question["answer_markdown"]=value
            report["answer_blocks_restored"] += 1
    for item in table_figures:
        matches = [q for q in questions if _same_stem(item["stem"],q.get("content") or "")]
        if len(matches)!=1 or sum(_same_stem(part.text,matches[0].get("content") or "")
                                  for part, _ in annotated.values())!=1:
            continue
        question=matches[0]
        value=question.get("content") or ""
        url=item["image_path"]
        expected=f"![选项表格]({url})"
        updated=_set_option(value,item["option"],expected)
        if updated is not None and updated != value:
            question["content"]=updated
            report["choice_tables_restored"] += 1
    blocks_added = restore_dropped_choice_blocks(questions, [part for part, _ in annotated.values()])
    if blocks_added:
        report["choice_blocks_restored"] = blocks_added
    return report


