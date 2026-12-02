"""Recover locally linearized formulas without rewriting unproved text.

Native PDF extraction flattens fractions, superscripts and radicals into
linear runs. This module detects those blocks from original glyph geometry,
asks one bounded vision request per page for the blocks that can be located
uniquely in the page text, and replaces a block only after strict validation.
Everything else stays untouched and is reported for review.
"""

from __future__ import annotations

import base64
from collections import Counter
from io import BytesIO
import json
import math
import os
import re
from typing import Callable

from PIL import Image

from qsmith.ai.ai_http import post_chat_completion
from qsmith.ai.ai_json import parse_ai_json
from qsmith.ai.ai_providers import (
    apply_model_thinking_policy, apply_structured_output_policy, resolve_ocr_provider,
)
from qsmith.ingestion.pdf.pdf_formula_structure import (
    GREEK_GLYPHS, GREEK_TO_SYMBOL, NOT_FORMULA, REJECTED, UNCERTAIN, VERIFIED,
    audit_inline_formulas, build_evidence, swap_fraction_operands, symbol_glyph,
    validate_structure, visible_glyphs,
)
from qsmith.ingestion.pdf.pdf_vision_request import (
    PDF_VISION_MAX_OUTPUT_TOKENS, completion_content, request_pdf_vision,
)
from qsmith.runtime.task_manager import TaskCancelled


MAX_BLOCKS_PER_PAGE = 20
MAX_BLOCK_CHARS = 240
MAX_PAGES_PER_TASK = 40
MAX_LATEX_CHARS = 400
_MATH_SYMBOLS = set("=+−-±∓×÷·⋅*/<>≤≥≠≈≡∞√∑∫∂∆∇→←↔⇒⇔∈∉⊂⊆∪∩°′″")
_GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")
_MARKUP_TAG = re.compile(r"</?su[pb]>")
_IMAGE_OR_TABLE = re.compile(r"!\[|\\begin\{(?:tabular|array|matrix|cases|aligned)\}")
_COMMANDS = frozenset("""
frac dfrac tfrac cfrac sqrt left right times cdot div pm mp le leq ge geq ne neq approx equiv
sim simeq propto infty pm mp circ degree angle parallel perp vec hat bar overline underline
overrightarrow overleftarrow mathrm mathbf mathit mathsf mathtt text textrm textbf displaystyle
sum prod int iint iiint oint partial nabla Delta delta sigma theta alpha beta gamma lambda mu
omega phi psi rho tau epsilon varepsilon eta kappa xi pi nu chi zeta
alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma
tau upsilon phi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
sin cos tan cot sec csc arcsin arccos arctan log ln exp lim max min sup inf det gcd
ldots cdots dots vdots ddots cases begin end quad qquad hspace vspace phantom
overline widehat widetilde dot ddot bar vec acute grave breve check tilde
ell hbar
mathrm mathbf mathit mathcal mathbb mathfrak mathsf mathtt
left right big Big bigg Bigg
{ } % & # _ $ , ; : ! \\
""".split())
_GLYPH_SUBSTITUTIONS = {
    "u": frozenset({"v", "υ"}), "v": frozenset({"u"}),
    # ℓ/ℏ 在文本层常被压平成一个普通拉丁字母，按字形可接受的对应放行。
    "ℓ": frozenset({"l", "A"}), "l": frozenset({"A", "ℓ"}),
    "A": frozenset({"l", "ℓ"}),
    "ℏ": frozenset({"h"}), "h": frozenset({"ℏ", "η"}),
    # 单向放宽：页面文本层把希腊字母压成拉丁字母（α 读作 a、ω 读作 w）时，
    # 允许回执给出对应希腊字母。反向不成立——页面印着 ω 而回执写成 w 仍然
    # 判为改字，由结构校验的 greek_changed 拦下。
    "a": frozenset({"α"}), "b": frozenset({"β"}), "c": frozenset({"χ"}),
    "d": frozenset({"δ"}), "e": frozenset({"ε"}), "f": frozenset({"φ"}),
    "g": frozenset({"γ"}), "i": frozenset({"ι"}), "k": frozenset({"κ"}),
    "m": frozenset({"μ"}), "n": frozenset({"ν", "η"}), "p": frozenset({"π"}),
    "q": frozenset({"θ"}), "r": frozenset({"ρ"}), "s": frozenset({"σ"}),
    "t": frozenset({"τ", "θ"}), "w": frozenset({"ω"}), "x": frozenset({"ξ"}),
    "y": frozenset({"ψ"}), "z": frozenset({"ζ"}),
}
# 页面文本层可能仍是 Symbol 码位（ω 读作 w），回执已是希腊字母。比对正文位置
# 时把两侧都折算到 Symbol 表示；校验回执时不折算，不能靠"看起来像"通过。
_CONFUSABLE = {glyph: char for glyph, char in GREEK_TO_SYMBOL.items()}


def _font_name(value: str) -> str:
    return re.sub(r"^[A-Z]{6}\+", "", str(value or "")).removesuffix("-Identity-H")


def _is_math_font(font: str) -> bool:
    name = _font_name(font).lower()
    return any(token in name for token in (
        "cmmi", "cmsy", "cmex", "math", "symbol", "greek", "stix", "xits", "asana", "euclid",
    )) and "helvetica" not in name


def _is_italic(font: str) -> bool:
    name = _font_name(font).lower()
    return "italic" in name or "oblique" in name


def _finite(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _union(boxes):
    boxes = list(boxes)
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def _overlap(first, second) -> float:
    return max(0, min(first[2], second[2]) - max(first[0], second[0])) * max(
        0, min(first[3], second[3]) - max(first[1], second[1]))


def _area(box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _collect_glyphs(page) -> tuple[list[dict], float, tuple]:
    """Return visible glyphs, the dominant body size and the page box."""
    rect = page.rect
    data = page.get_text("rawdict")
    glyphs = []
    seen = set()
    for block in data.get("blocks", []):
        if not isinstance(block, dict) or block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            if not isinstance(line, dict):
                continue
            for span in line.get("spans", []):
                font = str(span.get("font") or "")
                size = span.get("size")
                if not _finite(size) or not 4 <= size <= 48:
                    continue
                for char in span.get("chars", []):
                    value = char.get("c")
                    origin, box = char.get("origin"), char.get("bbox")
                    if not isinstance(value, str) or not value or value.isspace():
                        continue
                    # Symbol 字体里的 ω 在文本层是 w：只有字体名可确认时才还原，
                    # 否则普通拉丁字母会被误读成希腊字母。
                    value = symbol_glyph(value, font)
                    if not origin or not box or not all(_finite(item) for item in (*origin, *box)):
                        continue
                    if box[2] <= box[0] and value not in {"\u0338"}:
                        continue
                    identity = (value, round(float(origin[0]), 1), round(float(origin[1]), 1),
                                round(float(size), 1), _font_name(font))
                    if identity in seen:
                        # Some press PDFs paint the same glyph twice: once as
                        # an outline and once as a text layer. Keep one copy so
                        # context does not turn into "iinniittiiaall".
                        continue
                    seen.add(identity)
                    glyphs.append({"c": value, "font": font, "size": float(size),
                                   "x": float(origin[0]), "y": float(origin[1]),
                                   "bbox": tuple(float(item) for item in box)})
    sizes = Counter(round(glyph["size"], 1) for glyph in glyphs)
    body = max(sizes, key=lambda size: (sizes[size], -abs(size - 11))) if sizes else 11.0
    return glyphs, float(body), (rect.x0, rect.y0, rect.x1, rect.y1)


def _visual_lines(glyphs: list[dict], body: float) -> list[dict]:
    """Merge raw spans that sit on one physical baseline into one visual line."""
    ordered = sorted(glyphs, key=lambda glyph: (glyph["y"], glyph["x"]))
    rows = []
    for glyph in ordered:
        if rows and abs(glyph["y"] - rows[-1]["baseline"]) <= body * 0.45:
            row = rows[-1]
            last_x = max(item["bbox"][2] for item in row["glyphs"])
            if glyph["bbox"][0] - last_x <= body * 3.5:
                row["glyphs"].append(glyph)
                row["baseline"] = sum(item["y"] for item in row["glyphs"]) / len(row["glyphs"])
                continue
        rows.append({"baseline": glyph["y"], "glyphs": [glyph]})
    lines = []
    for row in rows:
        items = sorted(row["glyphs"], key=lambda glyph: glyph["x"])
        text = _line_text(items, body)
        lines.append({"bbox": _union(item["bbox"] for item in items), "glyphs": items,
                      "text": text, "baseline": row["baseline"]})
    return lines


def _line_text(glyphs: list[dict], body: float) -> str:
    """Rebuild visible spacing without relying on discarded whitespace glyphs."""
    parts = []
    previous = None
    for glyph in sorted(glyphs, key=lambda item: item["x"]):
        if previous is not None and glyph["bbox"][0] - previous["bbox"][2] > body * 0.18:
            parts.append(" ")
        parts.append(glyph["c"])
        previous = glyph
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _box_gap(first, second) -> tuple[float, float]:
    return (max(0.0, max(first[0] - second[2], second[0] - first[2])),
            max(0.0, max(first[1] - second[3], second[1] - first[3])))


def _line_context(line: dict, box, body: float) -> tuple[str, str]:
    """Split a line into native text before and after a vector formula."""
    before = [glyph for glyph in line["glyphs"]
              if glyph["bbox"][2] <= box[0] + body * 0.35
              and abs(glyph["y"] - line["baseline"]) <= body * 0.8]
    after = [glyph for glyph in line["glyphs"]
             if glyph["bbox"][0] >= box[2] - body * 0.35
             and abs(glyph["y"] - line["baseline"]) <= body * 0.8]
    # A formula sits inside one text column. Keep only the run that actually
    # touches it so a neighbouring column cannot become part of the anchor.
    if before:
        before.sort(key=lambda glyph: glyph["bbox"][0])
        run = [before[-1]]
        for glyph in reversed(before[:-1]):
            if run[-1]["bbox"][0] - glyph["bbox"][2] > body * 1.6:
                break
            run.append(glyph)
        before = list(reversed(run))
    if after:
        after.sort(key=lambda glyph: glyph["bbox"][0])
        run = [after[0]]
        for glyph in after[1:]:
            if glyph["bbox"][0] - run[-1]["bbox"][2] > body * 1.6:
                break
            run.append(glyph)
        after = run
    return _line_text(before, body), _line_text(after, body)


def _question_number(lines: list[dict], box) -> int | None:
    """Read only a question marker to the left of the formula's own column."""
    best = None
    for line in lines:
        glyphs = sorted(line["glyphs"], key=lambda item: item["x"])
        for index, glyph in enumerate(glyphs):
            if not glyph["c"].isdigit():
                continue
            if index and glyph["bbox"][0] - glyphs[index - 1]["bbox"][2] < 2.0:
                continue
            digits = glyph["c"]
            cursor = index + 1
            while cursor < len(glyphs) and glyphs[cursor]["c"].isdigit() and len(digits) < 3:
                digits += glyphs[cursor]["c"]
                cursor += 1
            if cursor >= len(glyphs) or glyphs[cursor]["c"] not in ".．":
                continue
            if cursor + 1 >= len(glyphs) or not glyphs[cursor + 1]["c"].isalpha():
                continue
            if glyph["bbox"][0] > box[0] + 22:
                continue
            if line["bbox"][1] > box[3] + 2:
                continue
            # Stay in the same text column: the nearest left-hand marker wins,
            # and vertical recency only breaks ties. This prevents a right-
            # column option from borrowing the lower-left question number.
            # 题号都排在左页边，横向距离只差千分之几磅；按整磅取整后
            # 才轮到纵向顺序决定归属，否则浮点噪声会替我们选错题号。
            candidate = (round(abs(glyph["bbox"][0] - box[0])), -line["bbox"][1], int(digits))
            if best is None or candidate < best:
                best = candidate
    return best[2] if best else None


def _nearest_formula_line(lines: list[dict], box, body: float):
    """Return the best same-line text evidence for a vector formula."""
    candidates = []
    for line in lines:
        line_box = line["bbox"]
        gap = _box_gap(box, line_box)
        if gap[1] > body * 0.9:
            continue
        before, after = _line_context(line, box, body)
        if not before and not after:
            continue
        # The formula must sit inside this line's horizontal reading span, not
        # merely share a row with an unrelated column.
        if box[2] < line_box[0] - body * 2 or box[0] > line_box[2] + body * 2:
            continue
        candidates.append((gap[1], gap[0], -(len(before) + len(after)), line, before, after))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[:3])[3:]


def _drawing_clusters(page, body: float, page_box) -> list[tuple[tuple, int]]:
    """Cluster small vector strokes into formula-sized regions.

    Long diagram strokes and page frames are excluded. Fraction bars are added
    deliberately: without them a numerator and denominator look like two
    unrelated one-line fragments.
    """
    try:
        drawings = page.get_drawings()
    except Exception:
        return []
    if not drawings or len(drawings) > 4000:
        return []
    rect = (page_box[0], page_box[1], page_box[2], page_box[3])
    page_area = max(1.0, (rect[2] - rect[0]) * (rect[3] - rect[1]))
    try:
        image_boxes = [tuple(float(value) for value in item["bbox"])
                       for item in page.get_image_info() if item.get("bbox")]
    except Exception:
        image_boxes = []
    components, bars = [], []
    for drawing in drawings:
        value = drawing.get("rect")
        if value is None:
            continue
        box = (float(value.x0), float(value.y0), float(value.x1), float(value.y1))
        width, height = box[2] - box[0], box[3] - box[1]
        if width < 0.35 and height < 0.35:
            continue
        if width > body * 17 or height > body * 7:
            continue
        if width * height > page_area * 0.03:
            continue
        if any(_overlap(box, image) > _area(box) * 0.55 for image in image_boxes):
            continue
        index = len(components)
        components.append(box)
        if width >= body * 0.35 and height <= 1.6:
            bars.append((index, box))
    if len(components) < 2:
        return []

    parent = list(range(len(components)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first, second):
        left, right = find(first), find(second)
        if left != right:
            parent[right] = left

    # Glyphs on one visual line are joined only across tiny inter-glyph gaps.
    # The vertical bound is deliberately smaller than normal option spacing.
    for first_index, first in enumerate(components):
        for second_index in range(first_index + 1, len(components)):
            second = components[second_index]
            gap_x, gap_y = _box_gap(first, second)
            if gap_y <= 1.4 and gap_x <= body * 0.5:
                union(first_index, second_index)

    # A drawn fraction bar owns the glyphs immediately above and below it.
    for bar_index, bar in bars:
        bar_width = bar[2] - bar[0]
        for index, box in enumerate(components):
            if index == bar_index:
                continue
            overlap = max(0.0, min(bar[2], box[2]) - max(bar[0], box[0]))
            if overlap < 0.55 * max(1.0, min(bar_width, box[2] - box[0])):
                continue
            if box[3] <= bar[1] + 1.5 and bar[1] - box[3] <= body * 0.9:
                union(bar_index, index)
            elif box[1] >= bar[3] - 1.5 and box[1] - bar[3] <= body * 0.9:
                union(bar_index, index)

    groups = {}
    for index, box in enumerate(components):
        groups.setdefault(find(index), []).append(box)
    staged = []
    for boxes in groups.values():
        staged.append(((min(box[0] for box in boxes), min(box[1] for box in boxes),
                        max(box[2] for box in boxes), max(box[3] for box in boxes)), len(boxes)))
    staged.sort(key=lambda item: (item[0][1], item[0][0]))

    # Coalesce adjacent pieces that belong to the same displayed formula.
    merged = []
    for box, count in staged:
        for index, (existing, existing_count) in enumerate(merged):
            overlap_y = min(box[3], existing[3]) - max(box[1], existing[1])
            minimum_height = min(box[3] - box[1], existing[3] - existing[1])
            gap_x, _ = _box_gap(box, existing)
            if overlap_y >= 0.6 * max(1.0, minimum_height) and gap_x <= body * 2:
                merged[index] = ((min(box[0], existing[0]), min(box[1], existing[1]),
                                  max(box[2], existing[2]), max(box[3], existing[3])),
                                 count + existing_count)
                break
        else:
            merged.append((box, count))
    return [(box, count) for box, count in merged
            if count >= 2 and 5 <= box[2] - box[0] <= body * 20
            and 5 <= box[3] - box[1] <= body * 6.5]


def _vector_formula_blocks(page, glyphs, body, page_box, lines, page_index,
                           max_blocks: int) -> list[dict]:
    width, height = page_box[2] - page_box[0], page_box[3] - page_box[1]
    blocks = []
    for box, count in _drawing_clusters(page, body, page_box):
        if box[1] < 24 or box[3] > height - 24:
            continue
        nearby = _nearest_formula_line(lines, box, body)
        if nearby is None:
            continue
        line, before, after = nearby
        option_match = re.search(r"\(([A-H])\)\s*$", before)
        option = option_match.group(1) if option_match else ""
        question = _question_number(lines, box)
        clipped = (before[-70:], after[:70])
        if not clipped[0] and not clipped[1]:
            continue
        # A bare run of one or two strokes near a page header or figure label
        # is not enough evidence to send a crop for formula recovery.
        if not option and len(re.sub(r"\W+", "", before + after)) < 2:
            continue
        reasons = ["矢量公式"]
        if box[3] - box[1] > body * 1.2:
            reasons.append("分式或纵向叠层")
        if option:
            reasons.append("选项公式")
        blocks.append({
            "id": "", "bbox": [round(box[0] / width * 1000, 4), round(box[1] / height * 1000, 4),
                               round(box[2] / width * 1000, 4), round(box[3] / height * 1000, 4)],
            "text": ((before[-50:] + " [矢量公式] " + after[:50]).strip()),
            "alnum": "", "option": option, "question_number": question,
            "context_before": clipped[0], "context_after": clipped[1],
            "reasons": reasons, "kind": "vector", "strict_glyphs": False,
            "score": count + (5 if option else 0) + (4 if box[3] - box[1] > body * 1.2 else 0),
            "page_index": page_index,
        })
    blocks.sort(key=lambda item: (-item["score"], item["bbox"][1], item["bbox"][0]))
    return blocks[:max_blocks]


def _horizontal_rules(page) -> list[tuple]:
    rules = []
    try:
        for drawing in page.get_drawings():
            rect = drawing.get("rect")
            if rect is None:
                continue
            box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
            width, height = box[2] - box[0], box[3] - box[1]
            if 4 <= width <= 220 and height <= 1.6:
                rules.append(box)
    except Exception:
        return []
    return rules


def _is_seed(glyph: dict, body: float) -> bool:
    value = glyph["c"]
    return (value in _MATH_SYMBOLS or value in _GREEK or _is_math_font(glyph["font"])
            or (_is_italic(glyph["font"]) and value.isalpha())
            or glyph["size"] <= body * 0.82 and (value.isalnum() or value in "+-−"))


def _formula_char(glyph: dict, body: float) -> bool:
    return (_is_seed(glyph, body) or glyph["c"].isdigit()
            or glyph["c"] in ".,/+-−=")


def _glyphs_join(first: dict, second: dict, body: float) -> bool:
    """Two glyphs belong to one local formula run when their geometry agrees."""
    one, two = first["bbox"], second["bbox"]
    horizontal_gap = max(0.0, max(one[0] - two[2], two[0] - one[2]))
    if abs(first["y"] - second["y"]) <= body * 0.45:
        first_formula, second_formula = _formula_char(first, body), _formula_char(second, body)
        if first_formula and second_formula:
            return horizontal_gap <= body * 1.2
        if first_formula != second_formula:
            plain = second if first_formula else first
            return horizontal_gap <= body * 0.16 and (plain["c"].isalnum() or plain["c"] in "()[]{}")
        return False
    vertical_overlap = min(one[3], two[3]) - max(one[1], two[1])
    if vertical_overlap <= 0:
        return False
    return (horizontal_gap <= body * 0.65
            and _formula_char(first, body) and _formula_char(second, body))


def _formula_runs(glyphs: list[dict], body: float) -> list[list[dict]]:
    """Group glyphs into formula runs without depending on seed order."""
    parent = list(range(len(glyphs)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first, second):
        a, b = find(first), find(second)
        if a != b:
            parent[b] = a

    ordered = sorted(range(len(glyphs)), key=lambda index: glyphs[index]["y"])
    for position, left in enumerate(ordered):
        first = glyphs[left]
        for right in ordered[position + 1:]:
            second = glyphs[right]
            if second["y"] - first["y"] > body * 1.6:
                break
            if _glyphs_join(first, second, body):
                union(left, right)
    groups = {}
    for index in range(len(glyphs)):
        groups.setdefault(find(index), []).append(glyphs[index])
    return list(groups.values())


def _has_option_marker(run: list[dict], glyphs: list[dict], body: float) -> bool:
    box = _union(item["bbox"] for item in run)
    baseline = sum(item["y"] for item in run) / len(run)
    left = [glyph for glyph in glyphs
            if abs(glyph["y"] - baseline) <= body * 0.45 and glyph["bbox"][2] <= box[2] + 1]
    text = "".join(glyph["c"] for glyph in sorted(left, key=lambda item: item["x"]))[-24:]
    return bool(re.search(r"\([A-H]\)", text))


def _question_marker_run(run: list[dict], glyphs: list[dict], body: float) -> bool:
    """True when the run is a printed question number such as "25.".

    A question number must never become a fraction numerator: the digits sit on
    the text baseline and the dot right after them belongs to the numbering.
    """
    text = "".join(glyph["c"] for glyph in sorted(run, key=lambda item: (item["y"], item["x"])))
    if not text.isdigit() or len(text) > 3:
        return False
    box = _union(item["bbox"] for item in run)
    baseline = sum(item["y"] for item in run) / len(run)
    right = [glyph for glyph in glyphs
             if abs(glyph["y"] - baseline) <= body * 0.45 and glyph["bbox"][0] >= box[2] - 1]
    right.sort(key=lambda glyph: glyph["bbox"][0])
    tail = "".join(glyph["c"] for glyph in right)[:8]
    return bool(re.match(r"[.．][ \t]*[A-Za-z]", tail))


def _stacked_fraction_runs(runs: list[list[dict]], glyphs: list[dict], body: float) -> list[list[dict]]:
    """Join a numerator/denominator pair that has no drawn fraction bar."""
    def text(run):
        return "".join(glyph["c"] for glyph in sorted(run, key=lambda item: (item["y"], item["x"])))

    short = [run for run in runs
             if 1 <= len(text(run).strip()) <= 4 and any(char.isdigit() for char in text(run))]
    stacked = []
    for index, first in enumerate(short):
        if _question_marker_run(first, glyphs, body):
            continue
        for second in short[index + 1:]:
            if _question_marker_run(second, glyphs, body):
                continue
            one, two = _union(item["bbox"] for item in first), _union(item["bbox"] for item in second)
            widths = (one[2] - one[0], two[2] - two[0])
            if min(widths) <= 0 or max(widths) / min(widths) > 1.7:
                continue
            if max(widths) > body * 1.25:
                continue
            vertical_gap = max(0.0, max(one[1] - two[3], two[1] - one[3]))
            if vertical_gap > body * 0.35:
                continue
            if abs((one[0] + one[2]) / 2 - (two[0] + two[2]) / 2) > body * 0.12:
                continue
            horizontal_overlap = min(one[2], two[2]) - max(one[0], two[0])
            if horizontal_overlap / min(widths) < 0.8:
                continue
            if _has_option_marker(first, glyphs, body) and _has_option_marker(second, glyphs, body):
                continue
            combined = _union([one, two])
            neighbours = []
            for other in runs:
                if other is first or other is second:
                    continue
                box = _union(item["bbox"] for item in other)
                horizontal_gap = max(0.0, max(combined[0] - box[2], box[0] - combined[2]))
                if horizontal_gap > body * 0.6:
                    continue
                if min(combined[3], box[3]) - max(combined[1], box[1]) <= 0:
                    continue
                neighbours.append(other)
            if not neighbours:
                continue
            stacked.append([*first, *second, *(glyph for run in neighbours for glyph in run)])
    return stacked


_OPTION_LABEL_RE = re.compile(r"(?:\(([A-H])\)|(?:^|[\s(])([A-H])[.)、．])\s*$")


def _option_label(run: list[dict], glyphs: list[dict], body: float) -> str:
    """Read a preceding (A)-(H) marker on the same baseline, if present."""
    box = _union(item["bbox"] for item in run)
    baseline = sum(item["y"] for item in run) / len(run)
    left = [glyph for glyph in glyphs
            if abs(glyph["y"] - baseline) <= body * 0.45 and glyph["bbox"][2] <= box[0] + 1]
    if not left:
        return ""
    text = "".join(glyph["c"] for glyph in sorted(left, key=lambda item: item["x"]))[-24:]
    match = _OPTION_LABEL_RE.search(text)
    return (match.group(1) or match.group(2)) if match else ""


def _line_option_markers(line: list[dict]) -> list[tuple[str, float, float, float]]:
    """Option labels printed on one visual line: (letter, start x, end x, baseline)."""
    ordered = sorted(line, key=lambda item: item["x"])
    markers = []
    index = 0
    while index < len(ordered):
        glyph = ordered[index]
        char = glyph["c"]
        if char == "(" and index + 2 < len(ordered):
            letter, close = ordered[index + 1]["c"], ordered[index + 2]["c"]
            if letter in "ABCDEFGH" and close == ")":
                markers.append((letter, glyph["bbox"][0], ordered[index + 2]["bbox"][2], glyph["y"]))
                index += 3
                continue
        if (char in "ABCDEFGH" and index + 1 < len(ordered)
                and ordered[index + 1]["c"] in ".、)．"):
            markers.append((char, glyph["bbox"][0], ordered[index + 1]["bbox"][2], glyph["y"]))
            index += 2
            continue
        index += 1
    return markers


def _option_slot_candidates(lines: list[dict], glyphs: list[dict], segments: list[tuple],
                            body: float) -> list[dict]:
    """Formula glyphs that sit to the right of an option label.

    Multiple-choice options are printed as short formulas that the text layer
    flattens; they are not math fonts and often have no digit at all (Iω, ωr).
    Without this candidate the page never reaches per-option re-recognition and
    five formulas are reconstructed from one flattened line.
    """
    dominant_font = Counter(glyph["font"] for glyph in glyphs).most_common(1)[0][0]
    per_line = [(line, _line_option_markers(line["glyphs"])) for line in lines]
    per_line = [(line, markers) for line, markers in per_line if markers]
    # 至少两个不同选项字母才按多选题处理，避免把正文里孤立的 "A." 当成选项。
    if len({letter for _line, markers in per_line for letter, _x0, _x1, _y in markers}) < 2:
        return []
    placed = [(letter, x0, x1, y)
              for _line, markers in per_line for letter, x0, x1, y in markers]
    candidates = []
    for line, markers in per_line:
        for letter, _start, end, baseline in markers:
            # 选项可能排成一行，也可能是一列；同一基线上的下一个标记才是边界。
            following = [x0 for _l, x0, _x1, y in placed
                         if abs(y - baseline) <= body * 0.6 and x0 > end + 1]
            right = min(following) - 1 if following else end + body * 22
            slot = [glyph for glyph in glyphs
                    if end - 1 <= (glyph["bbox"][0] + glyph["bbox"][2]) / 2 <= right
                    and abs(glyph["y"] - baseline) <= body * 0.9
                    and not glyph["c"].isspace()]
            # 叠层分式的分子、分母离标签基线更远，按横线本身取，避免漏字。
            stacked = False
            for segment in segments:
                if segment[2] <= end or segment[0] >= right:
                    continue
                if abs((segment[1] + segment[3]) / 2 - baseline) > body * 1.4:
                    continue
                above = _bar_operand(glyphs, segment, body, above=True)
                below = _bar_operand(glyphs, segment, body, above=False)
                if above and below:
                    stacked = True
                slot.extend(above)
                slot.extend(below)
            slot = list({id(glyph): glyph for glyph in slot}.values())
            if not slot:
                continue
            ordered = sorted(slot, key=lambda glyph: (glyph["y"], glyph["x"]))
            alnum = "".join(glyph["c"] for glyph in ordered if glyph["c"].isalnum())
            text = "".join(glyph["c"] for glyph in ordered)
            if not 2 <= len(alnum) <= 16 or len(text) > 80:
                continue
            if any(ord(char) < 32 or 0x4E00 <= ord(char) <= 0x9FFF for char in text):
                continue
            scripts = sum(glyph["size"] <= body * 0.82 and glyph["c"].isalnum() for glyph in slot)
            digits = sum(glyph["c"].isdigit() for glyph in slot)
            symbols = sum(glyph["c"] in _MATH_SYMBOLS for glyph in slot)
            greek = sum(glyph["c"] in _GREEK for glyph in slot)
            math_fonts = sum(_is_math_font(glyph["font"]) for glyph in slot)
            foreign = sum(1 for glyph in slot if glyph["font"] != dominant_font)
            if not (digits or scripts or symbols or greek or math_fonts or stacked):
                # 纯字母选项（"Fr"）没有数字和上下标，但整格改用正文以外的
                # 字体排版时仍是公式；普通文字选项保持排除。
                if not (letter and len(alnum) <= 8 and foreign * 2 >= len(slot)):
                    continue
            box = _union(glyph["bbox"] for glyph in ordered)
            nearby = _nearest_formula_line(lines, box, body)
            context_before, context_after = ((nearby[1], nearby[2]) if nearby is not None else ("", ""))
            candidates.append({
                "bbox": box, "glyphs": ordered, "reasons": ["选项公式"],
                "option": letter, "question_number": _question_number(lines, box),
                "context_before": context_before[-70:], "context_after": context_after[:70],
                "score": 5 + scripts * 2 + greek * 2 + symbols, "slot": True,
            })
    return candidates


def _horizontal_segments(page, body: float) -> list[tuple]:
    """Thin horizontal strokes: fraction bars, overlines and underlines.

    Only geometry decides whether a fraction existed. A model reply that claims
    a fraction without a bar under the glyph stack is not accepted.
    """
    segments = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return segments
    limit = max(1.6, body * 0.18)
    for drawing in drawings:
        rect = drawing.get("rect") if isinstance(drawing, dict) else None
        if rect is not None and rect.height <= limit and rect.width >= 4:
            segments.append((float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)))
        for item in (drawing.get("items") or ()) if isinstance(drawing, dict) else ():
            if not isinstance(item, (list, tuple)) or not item:
                continue
            if item[0] == "l" and len(item) >= 3:
                one, two = item[1], item[2]
                if abs(float(two.y) - float(one.y)) <= limit:
                    segments.append((min(float(one.x), float(two.x)), min(float(one.y), float(two.y)),
                                     max(float(one.x), float(two.x)), max(float(one.y), float(two.y))))
            elif item[0] == "re" and len(item) >= 2:
                box = item[1]
                if box.height <= limit and box.width >= 4:
                    segments.append((float(box.x0), float(box.y0), float(box.x1), float(box.y1)))
    # 同一根横线常同时以 rect 和 line 出现（甚至描边两次）；重复会让同一
    # 分式被记成两个分式，上下标证据随之失去意义。
    return list(dict.fromkeys(segments))


def _baseline_rows(glyphs: list[dict], body: float) -> list[list[dict]]:
    """Cluster glyphs by baseline so one text line is told from a stack."""
    rows: list[list] = []
    for glyph in sorted(glyphs, key=lambda item: item["y"]):
        if rows and abs(rows[-1][0] - glyph["y"]) <= body * 0.45:
            rows[-1][1].append(glyph)
        else:
            rows.append([glyph["y"], [glyph]])
    return [row[1] for row in rows]


def _bar_operand(glyphs: list[dict], segment: tuple, body: float, *, above: bool) -> list[dict]:
    """The glyph row that belongs to one side of a fraction bar.

    Only glyphs horizontally inside the bar may take part: the option label and
    neighbouring columns sit on their own baselines and must never become a
    numerator or denominator.
    """
    x0, y0, x1, y1 = segment
    centre = (y0 + y1) / 2
    window = []
    for glyph in glyphs:

        offset = glyph["y"] - centre
        # 选项行距约 3 个字号，2.2 倍窗口会把上一个选项的分母当成自己的分子。
        if above and not -body * 1.6 < offset < -body * 0.05:
            continue
        if not above and not body * 0.05 < offset < body * 1.6:
            continue
        middle = (glyph["bbox"][0] + glyph["bbox"][2]) / 2
        # 横线只覆盖分子分母本身；右侧系数（½Iω² 的 I）离得太近也不算。
        if not x0 - body * 0.15 <= middle <= x1 + body * 0.15:
            continue
        window.append(glyph)
    if not window:
        return []
    nearest = min(window, key=lambda item: abs(item["y"] - centre))
    # 只保留最近那一行及其上标：上下各留 0.8 个字号，够不到相邻选项。
    return [glyph for glyph in window if abs(glyph["y"] - nearest["y"]) <= body * 0.8]


def _fraction_stacks(glyphs: list[dict], segments: list[tuple], body: float):
    """Yield (upper row, lower row, bar segment) for every real fraction bar.

    The bar is the anchor: both sides must hold real glyphs inside its span, so
    a table border or an underline with unrelated text nearby is not a fraction.
    """
    for segment in segments:
        upper = _bar_operand(glyphs, segment, body, above=True)
        lower = _bar_operand(glyphs, segment, body, above=False)
        if not upper or not lower:
            continue
        if not all(glyph["c"].isalnum() or glyph["c"] in "()[]+-−=.,"
                   for glyph in [*upper, *lower]):
            continue
        top = _union(glyph["bbox"] for glyph in upper)
        bottom = _union(glyph["bbox"] for glyph in lower)
        width = max(top[2] - top[0], bottom[2] - bottom[0])
        if width <= 0:
            continue
        length = segment[2] - segment[0]
        if not width * 0.6 <= length <= width * 3.5:
            continue
        yield upper, lower, segment


def _fraction_bar_between(glyphs: list[dict], segments: list[tuple], body: float) -> bool:
    """A stroke that separates two real glyph rows inside its own span."""
    if glyphs and isinstance(glyphs[0], list):
        glyphs = [glyph for row in glyphs for glyph in row]
    return any(True for _stack in _fraction_stacks(glyphs, segments, body))


def _operand_text(row: list[dict], segment: tuple, body: float) -> str:
    """Visible letters and digits directly above or below one fraction bar."""
    x0, _y0, x1, _y1 = segment
    margin = body * 1.2
    chars = []
    for glyph in sorted(row, key=lambda item: item["x"]):
        centre = (glyph["bbox"][0] + glyph["bbox"][2]) / 2
        if x0 - margin <= centre <= x1 + margin and (
                glyph["c"].isalnum() or glyph["c"] in "()[]+-−=.,"):
            chars.append(glyph["c"])
    return "".join(chars)


def _script_glyphs(rows: list[list[dict]], body: float) -> int:
    """Count raised or lowered small glyphs that a reply must reproduce."""
    if len(rows) < 2:
        return 0
    dominant = Counter(round(glyph["size"], 1) for row in rows for glyph in row)
    size = max(dominant, key=lambda value: (dominant[value], -abs(value - 11)))
    baseline = max((row[0]["y"] for row in rows if row[0]["size"] >= size * 0.9), default=None)
    if baseline is None:
        return 0
    return sum(1 for row in rows for glyph in row
               if glyph["size"] <= body * 0.82
               and abs(glyph["y"] - baseline) > body * 0.2
               and (glyph["c"].isalnum() or glyph["c"] in "+-−"))


def _block_evidence(glyphs: list[dict], segments: list[tuple], body: float, kind: str) -> dict:
    rows = _baseline_rows(glyphs, body)
    stacks = list(_fraction_stacks(glyphs, segments, body))
    return build_evidence(
        kind=kind, rows=len(rows), glyphs=len(glyphs),
        fraction_bar=bool(stacks),
        scripts=_script_glyphs(rows, body),
        fractions=[{"numerator": _operand_text(upper, segment, body),
                    "denominator": _operand_text(lower, segment, body)}
                   for upper, lower, segment in stacks],
    )


def _evidence_for(box, glyphs: list[dict], segments: list[tuple], body: float,
                  radicals: list[tuple], kind: str = "glyph") -> dict:
    evidence = _block_evidence(glyphs, segments, body, kind)
    if any(_overlap(box, rect) > 0 for rect in radicals):
        evidence["radical"] = True
    return evidence



def _radical_boxes(page) -> list[tuple]:
    """Vector radical signs: a top bar plus the descending hook, drawn as lines.

    The radical has no Unicode character in these PDFs; only the strokes exist,
    so a reply can drop the ``\\sqrt`` and still match every glyph. Recognising
    the stroke shape keeps that evidence independent of page content.
    """
    boxes = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return boxes
    for drawing in drawings or []:
        rect = drawing.get("rect")
        if rect is None:
            continue
        width, height = rect.width, rect.height
        if not (5.0 <= width <= 40.0 and 6.0 <= height <= 24.0):
            continue
        lines = []
        for item in drawing.get("items") or []:
            if item and item[0] == "l":
                start, end = item[1], item[2]
                if hasattr(start, "x") and hasattr(end, "x"):
                    lines.append((start, end))
        if len(lines) < 3:
            continue
        has_top_bar = False
        for start, end in lines:
            if abs(end.y - start.y) <= 0.6 and abs(end.x - start.x) >= 5.0:
                if min(start.y, end.y) <= rect.y0 + height * 0.4:
                    has_top_bar = True
                    break
        if not has_top_bar:
            continue
        boxes.append((rect.x0, rect.y0, rect.x1, rect.y1))
    return boxes


def detect_formula_blocks(page, *, page_index: int = 0, max_blocks: int = MAX_BLOCKS_PER_PAGE) -> list[dict]:
    """Detect locally linearized formula candidates from original geometry."""
    if getattr(page, "rotation", 0) != 0:
        return []
    glyphs, body, page_box = _collect_glyphs(page)
    if not glyphs or not body:
        return []
    lines = _visual_lines(glyphs, body)
    rules = _horizontal_rules(page)
    segments = _horizontal_segments(page, body)
    radicals = _radical_boxes(page)
    # 根号的上盖也是一条横线；若把它当分式横线，下面两个选项的字形会被拼进
    # 同一个槽。先摘掉根号自己的横线，再谈分式。
    if radicals:
        segments = [segment for segment in segments
                    if not any(rect[0] - 1.5 <= segment[0] and segment[2] <= rect[2] + 1.5
                               and abs(segment[1] - rect[1]) <= 1.5 for rect in radicals)]
    all_runs = _formula_runs(glyphs, body)
    runs = [run for run in all_runs if any(_is_seed(glyph, body) for glyph in run)]
    runs.extend(_stacked_fraction_runs(all_runs, glyphs, body))
    width, height = page_box[2] - page_box[0], page_box[3] - page_box[1]
    candidates = []
    for run in runs:
        box = _union(item["bbox"] for item in run)
        if _area(box) / max(1.0, width * height) > 0.25:
            continue
        ordered = sorted(run, key=lambda glyph: (glyph["y"], glyph["x"]))
        text = "".join(glyph["c"] for glyph in ordered)
        if not 3 <= len(text) <= min(MAX_BLOCK_CHARS, 80):
            continue
        alnum = [glyph["c"] for glyph in ordered if glyph["c"].isalnum()]
        if len(alnum) < 3:
            continue
        formula_ratio = sum(_formula_char(glyph, body) for glyph in run) / max(1, len(run))
        if formula_ratio < 0.25:
            continue
        scripts = sum(glyph["size"] <= body * 0.82 and glyph["c"].isalnum() for glyph in run)
        math_fonts = sum(_is_math_font(glyph["font"]) for glyph in run)
        symbols = sum(glyph["c"] in _MATH_SYMBOLS for glyph in run)
        digits = sum(glyph["c"].isdigit() for glyph in run)
        if not digits and not math_fonts:
            continue
        if any(ord(char) < 32 for char in text):
            continue
        stacked = len({round(glyph["y"], 1) for glyph in run}) > 1 and any(
            abs(glyph["y"] - max(item["y"] for item in run)) > body * 0.5 for glyph in run)
        rule_hit = any(_overlap(box, rule) > 0 for rule in rules)
        strong = bool(stacked or rule_hit or (math_fonts and digits)
                      or (scripts and math_fonts + symbols) or symbols >= 2)
        if not strong:
            continue
        reasons = []
        if scripts:
            reasons.append("上下标")
        if math_fonts:
            reasons.append("数学符号字体")
        if symbols:
            reasons.append("运算符号")
        if stacked or rule_hit:
            reasons.append("分式或纵向叠层")
        nearby = _nearest_formula_line(lines, box, body)
        context_before, context_after = ((nearby[1], nearby[2]) if nearby is not None else ("", ""))
        candidates.append({"bbox": box, "glyphs": run, "reasons": reasons,
                           "option": _option_label(run, glyphs, body),
                           "question_number": _question_number(lines, box),
                           "context_before": context_before[-70:],
                           "context_after": context_after[:70],
                           "score": scripts * 2 + math_fonts * 2 + symbols * 2 + (4 if stacked or rule_hit else 0)})
    # Merge runs that describe the same physical formula.
    candidates.extend(_option_slot_candidates(lines, glyphs, segments, body))
    # 选项槽已经给出每个选项的完整字形；与它相交的普通行视图只会把相邻选项
    # 拼进同一个块，直接丢弃，避免一题的两个公式挤在一张裁图里。
    slot_boxes = [candidate["bbox"] for candidate in candidates if candidate.get("slot")]
    if slot_boxes:
        candidates = [candidate for candidate in candidates if candidate.get("slot")
                      or not any(_overlap(candidate["bbox"], box) > 0 for box in slot_boxes)]
    merged = []
    for candidate in sorted(candidates, key=lambda item: (item["bbox"][1], item["bbox"][0])):
        for existing in merged:
            if _overlap(existing["bbox"], candidate["bbox"]) / max(
                    1.0, min(_area(existing["bbox"]), _area(candidate["bbox"]))) >= 0.55:
                existing["bbox"] = _union([existing["bbox"], candidate["bbox"]])
                existing["glyphs"] = list({id(glyph): glyph for glyph in
                                           [*existing["glyphs"], *candidate["glyphs"]]}.values())
                existing["reasons"] = list(dict.fromkeys([*existing["reasons"], *candidate["reasons"]]))
                existing["option"] = existing["option"] or candidate["option"]
                existing["question_number"] = existing.get("question_number") or candidate.get("question_number")
                existing["context_before"] = existing.get("context_before") or candidate.get("context_before", "")
                existing["context_after"] = existing.get("context_after") or candidate.get("context_after", "")
                existing["score"] = max(existing["score"], candidate["score"])
                break
        else:
            merged.append(dict(candidate))
    blocks = []
    for candidate in merged:
        box = candidate["bbox"]
        ordered = sorted(candidate["glyphs"], key=lambda glyph: (glyph["y"], glyph["x"]))
        text = "".join(glyph["c"] for glyph in ordered)
        minimum = 2 if candidate["option"] else 3
        if not minimum <= len(text) <= min(MAX_BLOCK_CHARS, 80):
            continue
        alnum = "".join(glyph["c"] for glyph in ordered if glyph["c"].isalnum())
        if len(alnum) < minimum:
            continue
        blocks.append({
            "id": "", "bbox": [round(box[0] / width * 1000, 4), round(box[1] / height * 1000, 4),
                               round(box[2] / width * 1000, 4), round(box[3] / height * 1000, 4)],
            "text": text, "alnum": alnum, "option": candidate["option"],
            "question_number": candidate.get("question_number"),
            "context_before": candidate.get("context_before", ""),
            "context_after": candidate.get("context_after", ""),
            "kind": "glyph", "strict_glyphs": True,
            "reasons": candidate["reasons"] or ["公式结构"],
            "score": candidate["score"], "page_index": page_index,
            "evidence": _evidence_for(box, ordered, segments, body, radicals),
            "slot": bool(candidate.get("slot")),
        })
    vector_blocks = _vector_formula_blocks(page, glyphs, body, page_box, lines, page_index,
                                           max_blocks=max_blocks)
    # 选项槽已经完整覆盖该选项；同一个选项再出一张矢量裁图只会重复改写同一段。
    slot_options = {(block.get("question_number"), block.get("option"))
                    for block in blocks if block.get("slot") and block.get("option")}
    for vector in vector_blocks:
        if (vector.get("question_number"), vector.get("option")) in slot_options:
            continue
        vector_box = vector["bbox"]
        if any(_overlap(vector_box, block["bbox"]) / max(
                1.0, min(_area(vector_box), _area(block["bbox"]))) >= 0.6 for block in blocks):
            continue
        left = page_box[0] + vector_box[0] / 1000 * width
        top = page_box[1] + vector_box[1] / 1000 * height
        right = page_box[0] + vector_box[2] / 1000 * width
        bottom = page_box[1] + vector_box[3] / 1000 * height
        inside = [glyph for glyph in glyphs
                  if left <= (glyph["bbox"][0] + glyph["bbox"][2]) / 2 <= right
                  and top <= (glyph["bbox"][1] + glyph["bbox"][3]) / 2 <= bottom]
        vector["evidence"] = _evidence_for((left, top, right, bottom), inside, segments,
                                           body, radicals, "vector")
        blocks.append(vector)
    blocks.sort(key=lambda item: (-item["score"], item["bbox"][1], item["bbox"][0]))
    blocks = blocks[:max_blocks]
    blocks.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    for index, block in enumerate(blocks, 1):
        block["id"] = f"p{page_index + 1}-m{index}"
    return blocks


def _normalised_text(markdown: str) -> tuple[list[str], list[int]]:
    chars, positions = [], []
    index = 0
    while index < len(markdown):
        tag = _MARKUP_TAG.match(markdown, index)
        if tag:
            index = tag.end()
            continue
        char = markdown[index]
        if char.isalnum():
            chars.append(char)
            positions.append(index)
        index += 1
    return chars, positions


def _letters(value: str) -> Counter:
    return Counter(char for char in value if char.isalpha())


def _trailing_subset(value: str, block: dict) -> tuple[int, str] | None:
    """Return a short trailing token that clearly belongs to this formula."""
    text = value.rstrip()
    if not text:
        return None
    split = max(text.rfind(" "), text.rfind("\t"))
    token = text[split + 1:] if split >= 0 else text
    if not 1 <= len(token) <= 8:
        return None
    remaining = Counter(block["alnum"])
    for char in token:
        if not char.isalnum():
            return None
        if remaining[char] <= 0:
            return None
        remaining[char] -= 1
    start = len(value[:len(text)]) - len(token)
    return start, token


def _option_math_span(markdown: str, block: dict) -> tuple[int, int, str] | None:
    """Locate one (A)-(H) option, including a detached fraction component."""
    label = block.get("option")
    if not label:
        return None
    expected = _letters(block["alnum"])
    total = len(block["alnum"])
    pattern = re.compile(rf"(?m)(?<![^ \t\r\n])\({re.escape(label)}\)[ \t]*")
    start = _option_scan_start(markdown, block)
    heading = re.search(r"(?m)^[ \t]*\d{1,3}[.．][ \t]+\S", markdown[start:])
    end = start + heading.start() if heading else len(markdown)

    def find_in(range_start, range_end):
        spans = []
        for match in pattern.finditer(markdown, range_start, range_end):
            option_end = range_end
            # 五选一的选项可能排在同一行，边界不能只认行首。
            for following in _OPTION_MARKER.finditer(markdown, match.end(), range_end):
                option_end = following.start()
                break
            while option_end > match.end():
                token_end = option_end
                while token_end > match.end() and markdown[token_end - 1].isspace():
                    token_end -= 1
                token_start = max(
                    match.end(),
                    max(markdown.rfind(" ", match.end(), token_end),
                        markdown.rfind("\n", match.end(), token_end),
                        markdown.rfind("\t", match.end(), token_end)) + 1,
                )
                token = markdown[token_start:token_end]
                token_letters = _letters(_MARKUP_TAG.sub("", token).replace("*", ""))
                if not token_letters:
                    option_end = token_start
                    continue
                if _glyph_counters_compatible(
                        expected, token_letters, allow_missing=True, confusable=True):
                    option_end = token_end
                    break
                option_end = token_start
            if option_end - match.end() > max(80, total * 10):
                continue
            value = markdown[match.end():option_end]
            if "$" in value or _IMAGE_OR_TABLE.search(value):
                continue
            alnum = [char for char in _MARKUP_TAG.sub("", value) if char.isalnum()]
            letters = _letters("".join(alnum))
            if (not letters and expected) or len(alnum) > total + 8 or not _glyph_counters_compatible(
                    expected, letters, allow_missing=True, confusable=True):
                continue
            left = match.start()
            line_start = markdown.rfind("\n", 0, left) + 1
            previous_end = line_start - 1
            previous_start = markdown.rfind("\n", 0, previous_end) + 1
            previous = (markdown[previous_start:previous_end]
                        if previous_end >= previous_start else "")
            if label == "A" and not re.match(r"\s*\([A-H]\)", previous):
                trailing = _trailing_subset(previous, block)
                if trailing is not None:
                    left = previous_start + trailing[0]
            right = option_end
            while right > match.end() and markdown[right - 1].isspace():
                right -= 1
            spans.append((_glyph_score(expected, letters, confusable=True), left, right, f"({label}) "))
        if not spans:
            return None
        spans.sort(reverse=True)
        if len(spans) > 1 and spans[0][0] == spans[1][0]:
            return None
        return spans[0][1:]

    found = find_in(start, end)
    if found is not None:
        return found
    if start or end < len(markdown):
        return find_in(0, len(markdown))
    return None


def _expand_emphasis(markdown: str, left: int, right: int) -> tuple[int, int]:
    """Keep an adjacent italic delimiter from being orphaned by a rewrite."""
    if markdown[left:right].count("*") % 2:
        if left > 0 and markdown[left - 1] == "*":
            left -= 1
        elif right < len(markdown) and markdown[right] == "*":
            right += 1
    return left, right


def _expand_markup(markdown: str, left: int, right: int) -> tuple[int, int]:
    """Consume adjacent script tags so no empty <sup>/<sub> is left behind."""
    while markdown[right:].lower().startswith(("</sup>", "</sub>")):
        right += 6
    while markdown[:left].lower().endswith(("<sup>", "<sub>")):
        left -= 5
    return left, right


def _unique_markdown_span(markdown: str, block: dict) -> tuple[int, int, str] | None:
    """Find one alphanumeric window that can only be this block."""
    option_span = _option_math_span(markdown, block)
    if option_span is not None:
        return (*_expand_markup(markdown, *_expand_emphasis(markdown, *option_span[:2])),
                option_span[2])
    expected = Counter(block["alnum"])
    total = sum(expected.values())
    if total < 3 or total > len(markdown):
        return None
    chars, positions = _normalised_text(markdown)
    if total > len(chars):
        return None
    window = Counter(chars[:total])
    matches = []
    for start in range(len(chars) - total + 1):
        if start:
            window[chars[start - 1]] -= 1
            if window[chars[start - 1]] == 0:
                del window[chars[start - 1]]
            window[chars[start + total - 1]] += 1
        if window == expected:
            left, right = positions[start], positions[start + total - 1] + 1
            original = markdown[left:right]
            if ("$" in original or _IMAGE_OR_TABLE.search(original)
                    or right - left > max(40, total * 6)):
                continue
            matches.append((left, right))
            if len(matches) > 8:
                return None
    if len(matches) == 1:
        return (*_expand_markup(markdown, *_expand_emphasis(markdown, *matches[0])), "")
    if not matches:
        return None
    # Adjacent options can make one multiset occur twice; the nearest printed
    # option marker before the window disambiguates it.
    preferred = []
    for left, right in matches:
        head = markdown[max(0, left - 300):left]
        markers = list(re.finditer(r"\(([A-H])\)", head))
        if markers and markers[-1].group(1) == block.get("option"):
            preferred.append((left, right))
    return ((*_expand_markup(markdown, *_expand_emphasis(markdown, *preferred[0])), "")
            if len(preferred) == 1 else None)


_OPTION_MARKER = re.compile(r"(?m)(?<![^ \t\r\n])\(([A-H])\)[ \t]*")
_FIRST_OPTION = re.compile(r"(?m)(?<![^ \t\r\n])\(A\)[ \t]*")


def _option_scan_start(markdown: str, block: dict) -> int:
    """Start at this question's first option, skipping an interleaved column.

    pdf-inspector orders text by physical row. In two-column pages the next
    question's lines can therefore appear between this question's (A) and (D)
    markers. Anchoring on the first (A) keeps the later slots attached to the
    right question.
    """
    number = block.get("question_number")
    if not isinstance(number, int) or number <= 0:
        return 0
    heading = re.search(rf"(?m)^[ \t]*{number}[.．][ \t]+\S", markdown)
    if not heading:
        return 0
    first = _FIRST_OPTION.search(markdown, heading.end())
    return first.start() if first else heading.end()


def _option_insertion_span(markdown: str, block: dict) -> tuple[int, int, str, str] | None:
    """Find the visual option slot when a vector formula left no text behind."""
    label = block.get("option")
    if not label:
        return None
    start = _option_scan_start(markdown, block)
    for match in _OPTION_MARKER.finditer(markdown, start):
        if match.group(1) != label:
            continue
        line_end = markdown.find("\n", match.end())
        if line_end < 0:
            line_end = len(markdown)
        rest = markdown[match.end():line_end].strip()
        if not rest:
            return line_end, line_end, " ", ""
        if "[公式待核对]" in rest:
            return None
        if "$" in rest:
            return None
        if block.get("kind") == "vector":
            # A nonempty slot may already be a valid native/OCR formula.
            continue
    return None


def _option_fragment_span(markdown: str, block: dict) -> tuple[int, int, str] | None:
    """Replace a flattened option whose native text lost glyphs (e.g. ℓ)."""
    label = block.get("option")
    expected = Counter(block.get("alnum") or "")
    if not label or not expected:
        return None
    start = _option_scan_start(markdown, block)
    for match in _OPTION_MARKER.finditer(markdown, start):
        if match.group(1) != label:
            continue
        following = _OPTION_MARKER.search(markdown, match.end())
        heading = re.search(r"(?m)^[ \t]*\d{1,3}[.．][ \t]+\S", markdown[match.end():])
        blank = re.search(r"\n[ \t]*\n", markdown[match.end():])
        stops = [match.end() + value.start() for value in (heading, blank) if value]
        if following:
            stops.append(following.start())
        end = min(stops) if stops else len(markdown)
        value = markdown[match.end():end]
        if "$" in value or _IMAGE_OR_TABLE.search(value) or len(value) > 80:
            continue
        letters = _letters(value)
        alnum = [char for char in value if char.isalnum()]
        if not letters:
            continue
        plain = _MARKUP_TAG.sub("", value).replace("*", "")
        if not _glyph_counters_compatible(
                _letters(block.get("alnum") or ""), _letters(plain),
                allow_missing=True, extra_slack=2, confusable=True):
            continue
        if re.search(r"[A-Za-z]{3,}", plain):
            continue
        left = match.start()
        line_start = markdown.rfind("\n", 0, left) + 1
        if label == "A" and line_start > 0:
            previous_end = line_start - 1
            while previous_end > 0:
                previous_start = markdown.rfind("\n", 0, previous_end) + 1
                previous = markdown[previous_start:previous_end]
                if previous.strip():
                    break
                previous_end = previous_start - 1
            else:
                previous = ""
            stripped = _MARKUP_TAG.sub("", previous).replace("*", "").strip()
            if (stripped and not _OPTION_MARKER.match(previous)
                    and not re.search(r"[A-Za-z]{3,}", stripped)
                    and len(stripped) <= 12):
                remaining = Counter(expected)
                for char in stripped:
                    if char.isalnum():
                        if remaining[char] <= 0:
                            break
                        remaining[char] -= 1
                else:
                    left = previous_start
        right = end
        while right > match.end() and markdown[right - 1].isspace():
            right -= 1
        return (*_expand_markup(markdown, left, right), f"({label}) ")
    return None


def _normalised_with_positions(text: str) -> tuple[str, list[int]]:
    chars, positions = [], []
    pending_space = False
    index = 0
    while index < len(text):
        tag = _MARKUP_TAG.match(text, index)
        if tag:
            index = tag.end()
            continue
        char = text[index]
        if char == "*":
            index += 1
            continue
        if char.isspace():
            pending_space = bool(chars)
            index += 1
            continue
        if pending_space:
            chars.append(" ")
            positions.append(index)
            pending_space = False
        chars.append(char)
        positions.append(index)
        index += 1
    return "".join(chars), positions


def _normalised_fragment(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _visible_formula_alnum(value: str) -> str:
    """Every alphanumeric character a LaTeX expression would visibly print."""
    return visible_glyphs(value)


def _fold_confusables(value: str) -> str:
    return "".join(_CONFUSABLE.get(char, char) for char in value)


def _glyph_counters_compatible(
    required: Counter, produced: Counter, *, allow_missing: bool = False,
    extra_slack: int = 0, confusable: bool = False,
) -> bool:
    # Fraction bars and superscripts make the text layer repeat digits (for
    # example 1/12 can appear as "12"), so digit counts are not stable enough
    # to prove a hallucination. Letters remain the meaningful evidence.
    required = Counter(_fold_confusables(required)) if confusable else required
    produced = Counter(_fold_confusables(produced)) if confusable else produced
    required_letters = Counter(char for char in required if char.isalpha())
    produced_letters = Counter(char for char in produced if char.isalpha())
    common = required_letters & produced_letters
    missing = required_letters - common
    extra = produced_letters - common
    for char in list(missing):
        for replacement in _GLYPH_SUBSTITUTIONS.get(char, ()):
            count = min(missing[char], extra.get(replacement, 0))
            if count:
                missing[char] -= count
                extra[replacement] -= count
    return ((allow_missing or not any(count > 0 for count in missing.values()))
            and sum(count for count in extra.values() if count > 0) <= extra_slack)


def _glyph_score(required: Counter, produced: Counter, *, confusable: bool = False) -> int:
    required = Counter(_fold_confusables(required)) if confusable else required
    produced = Counter(_fold_confusables(produced)) if confusable else produced
    required_letters = Counter(char for char in required if char.isalpha())
    produced_letters = Counter(char for char in produced if char.isalpha())
    score = sum((required_letters & produced_letters).values())
    remaining = required_letters - produced_letters
    available = produced_letters - required_letters
    for char in list(remaining):
        for replacement in _GLYPH_SUBSTITUTIONS.get(char, ()):
            count = min(remaining[char], available.get(replacement, 0))
            if count:
                score += count
                remaining[char] -= count
                available[replacement] -= count
    return score


def _strip_trailing_punctuation(latex: str, block: dict) -> str:
    value = latex.strip()
    after = str(block.get("context_after") or "").lstrip()
    if value and after and after[0] in ",.;:" and value.endswith(after[0]):
        value = value[:-1].rstrip()
    return value


def _context_insertion_span(markdown: str, block: dict) -> tuple[int, int, str, str] | None:
    """Insert a visually recovered inline formula between unique text anchors."""
    before = _normalised_fragment(block.get("context_before"))[-60:]
    after = _normalised_fragment(block.get("context_after"))[:60]
    if not before and not after:
        return None
    source, positions = _normalised_with_positions(markdown)
    if not source:
        return None

    def occurrences(value):
        found = []
        start = 0
        while value:
            index = source.find(value, start)
            if index < 0:
                break
            found.append(index)
            if len(found) > 8:
                return None
            start = index + 1
        return found

    before_hits = occurrences(before) if before else []
    after_hits = occurrences(after) if after else []
    if before and before_hits is None or after and after_hits is None:
        return None
    pairs = []
    if before and after:
        for before_start in before_hits:
            before_end = before_start + len(before)
            for after_start in after_hits:
                if before_end <= after_start <= before_end + 160:
                    pairs.append((after_start - before_end, before_start, before_end, after_start))
        if not pairs:
            return None
        pairs.sort()
        # A repeated phrase must have one clearly nearest mate. Two equally
        # close anchors mean the page text cannot identify the formula.
        if len(pairs) > 1 and pairs[0][0] == pairs[1][0]:
            return None
        _, before_start, before_end, after_start = pairs[0]
    elif before:
        pairs = [(value, value + len(before), None) for value in before_hits]
    else:
        pairs = [(None, None, value) for value in after_hits]
    if not before and after or before and not after:
        if len(pairs) != 1:
            return None
        before_start, before_end, after_start = pairs[0]
    def cuts_word(position: int) -> bool:
        """An insertion here would split a printed word in two.

        The left anchor is the last text before the missing formula, so it can
        end in the middle of a word when extraction dropped a glyph. Inserting
        there would turn "when" into "wh $x$ en".
        """
        head = markdown[position - 1] if position > 0 else ""
        tail = markdown[position] if position < len(markdown) else ""
        return head.isalnum() and tail.isalnum()

    if before_start is not None and before:
        left = positions[before_end - 1] + 1
        if cuts_word(left):
            return None
    elif after_start is not None:
        left = positions[after_start]
        if cuts_word(left):
            return None
    else:
        return None
    if after_start is not None and after:
        right = positions[after_start]
        if cuts_word(right):
            return None
    else:
        right = left
    gap = markdown[left:right]
    if gap and not gap.isspace():
        return None
    prefix = "" if left > 0 and markdown[left - 1].isspace() else " "
    suffix = ("" if right >= len(markdown) or markdown[right].isspace()
              or markdown[right] in ",.;:!?)]}" else " ")
    return left, right, prefix, suffix


def _context_replacement_span(markdown: str, block: dict) -> tuple[int, int, str, str] | None:
    """Replace a flattened formula whose glyphs were reordered by extraction."""
    before = _normalised_fragment(block.get("context_before"))[-60:]
    after = _normalised_fragment(block.get("context_after"))[:60]
    expected = Counter(block.get("alnum") or "")
    if not before or not after or not expected:
        return None
    source, positions = _normalised_with_positions(markdown)
    if not source:
        return None

    def occurrences(value):
        found = []
        start = 0
        while value:
            index = source.find(value, start)
            if index < 0:
                break
            found.append(index)
            if len(found) > 8:
                return None
            start = index + 1
        return found

    before_hits = occurrences(before)
    after_hits = occurrences(after)
    if before_hits is None or after_hits is None:
        return None
    pairs = []
    for before_start in before_hits:
        before_end = before_start + len(before)
        for after_start in after_hits:
            if before_end <= after_start <= before_end + 240:
                pairs.append((after_start - before_end, before_start, before_end, after_start))
    if not pairs:
        return None
    pairs.sort()
    if len(pairs) > 1 and pairs[0][0] == pairs[1][0]:
        return None
    _, _, before_end, after_start = pairs[0]
    left = positions[before_end - 1] + 1
    right = positions[after_start]
    tail = re.search(r"([,.;:])\s*([0-9]{1,4})$", str(block.get("text") or ""))
    if tail and right < len(markdown) and markdown[right] == tail.group(1):
        cursor = right + 1
        while cursor < len(markdown) and markdown[cursor].isspace():
            cursor += 1
        if markdown.startswith(tail.group(2), cursor):
            right = cursor + len(tail.group(2))
    gap = markdown[left:right]
    if not gap.strip() or len(gap) > 240 or _IMAGE_OR_TABLE.search(gap):
        return None
    if re.search(r"[A-Za-z]{3,}", _MARKUP_TAG.sub("", gap)):
        return None
    observed = Counter(char for char in gap if char.isalnum())
    if not _glyph_counters_compatible(expected, observed, confusable=True):
        return None
    prefix = "" if left > 0 and markdown[left - 1].isspace() else " "
    suffix = ("" if right >= len(markdown) or markdown[right].isspace()
              or markdown[right] in ",.;:!?)]}" else " ")
    return left, right, prefix, suffix


def _inside_math(markdown: str, position: int) -> bool:
    """True when ``position`` sits inside a ``$...$`` or ``$$...$$`` region."""
    delimiters = 0
    index = 0
    while index < min(position, len(markdown)):
        char = markdown[index]
        if char == "\\":
            index += 2
            continue
        if char == "$":
            delimiters += 1
            while index < position and markdown[index] == "$":
                index += 1
            continue
        index += 1
    return delimiters % 2 == 1


def _already_in_math(markdown: str, span) -> bool:
    """The span is already inside ``$...$``; wrapping it again would break it."""
    if span is None:
        return False
    start, end = span[0], span[1]
    if _inside_math(markdown, start):
        return True
    return (0 < start and end < len(markdown)
            and markdown[start - 1] == "$" and markdown[end] == "$")


def _formula_span(markdown: str, block: dict):
    if block.get("kind") == "vector":
        span = _option_insertion_span(markdown, block) or _context_insertion_span(markdown, block)
        return None if _already_in_math(markdown, span) else span
    if block.get("option"):
        span = _option_fragment_span(markdown, block) or _option_math_span(markdown, block)
        return None if _already_in_math(markdown, span) else span
    span = _unique_markdown_span(markdown, block)
    if span is not None:
        # A correct formula from an earlier pass must not be rewritten.
        return None if _already_in_math(markdown, span) else span
    span = _context_insertion_span(markdown, block) or _context_replacement_span(markdown, block)
    return None if _already_in_math(markdown, span) else span


def _balanced(value: str, left: str, right: str) -> bool:
    depth = 0
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\":
            index += 2
            continue
        if char == left:
            depth += 1
        elif char == right:
            depth -= 1
            if depth < 0:
                return False
        index += 1
    return depth == 0


def validate_formula_latex(latex, block: dict) -> tuple[bool, str]:
    """Validate one model reply before it may replace original text."""
    if not isinstance(latex, str) or not 1 <= len(latex.strip()) <= MAX_LATEX_CHARS:
        return False, "empty"
    value = latex.strip()
    if "$" in value or "\ufffd" in value or "<" in value or ">" in value:
        return False, "delimiter_or_replacement_character"
    if "\n" in value or "\r" in value:
        return False, "multi_line"
    if not re.search(r"[A-Za-z0-9]", value):
        return False, "no_visible_token"
    if re.search(r"[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]", value):
        # 公式回执只允许数学；中文说明、冒号或标签说明模型回的是散文。
        return False, "prose_in_formula"
    for left, right in (("{", "}"), ("(", ")"), ("[", "]")):
        if not _balanced(value, left, right):
            return False, "unbalanced"
    if len(re.findall(r"\\left\b", value)) != len(re.findall(r"\\right\b", value)):
        return False, "unbalanced_left_right"
    environments = re.findall(r"\\(begin|end)\{([^{}]+)\}", value)
    stack = []
    for kind, name in environments:
        if kind == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            return False, "unbalanced_environment"
    if stack:
        return False, "unbalanced_environment"
    for command in re.findall(r"\\([A-Za-z]+|[^A-Za-z])", value):
        if command not in _COMMANDS:
            return False, "unknown_command"
    # LaTeX command names must not satisfy glyph coverage; a hallucinated
    # \dfrac cannot stand in for a missing d of the original figure.
    if block.get("strict_glyphs", True):
        produced = Counter(_visible_formula_alnum(value))
        required = Counter(block.get("alnum") or "")
        if any(char.isdigit() for char in required) and not any(
                char.isdigit() for char in produced):
            return False, "missing_numeric"
        if not _glyph_counters_compatible(required, produced):
            return False, "missing_glyph"
    return True, ""


def _crop_messages(image_path: str, blocks: list[dict], check_cancelled: Callable[[], None]) -> list[dict]:
    messages = []
    try:
        with Image.open(image_path) as source:
            source.load()
            width, height = source.size
            for block in blocks:
                check_cancelled()
                box = block["bbox"]
                pad_x, pad_y = 0.006, 0.008
                extent = ((box[0] / 1000 - pad_x) * width, (box[1] / 1000 - pad_y) * height,
                          (box[2] / 1000 + pad_x) * width, (box[3] / 1000 + pad_y) * height)
                extent = (max(0, extent[0]), max(0, extent[1]),
                          min(width, extent[2]), min(height, extent[3]))
                size = (max(1, math.ceil(extent[2] - extent[0])),
                        max(1, math.ceil(extent[3] - extent[1])))
                with source.transform(size, Image.Transform.EXTENT, extent, Image.Resampling.BICUBIC) as crop:
                    with BytesIO() as buffer:
                        crop.save(buffer, format="PNG")
                        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
                messages.extend([
                    {"type": "text", "text": "block_id=" + block["id"]},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
                ])
    except TaskCancelled:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取或裁剪公式块预览图。") from exc
    return messages


def _parse_formula_reply(raw: str, blocks: list[dict]) -> dict[str, str | None]:
    value = parse_ai_json(raw)
    if not isinstance(value, dict) or not isinstance(value.get("blocks"), list):
        raise ValueError("公式块识别结果格式无效。")
    expected = {block["id"] for block in blocks}
    answers = {}
    for item in value["blocks"]:
        if not isinstance(item, dict) or set(item) != {"id", "latex"}:
            raise ValueError("公式块识别结果字段无效。")
        identifier = item.get("id")
        if identifier not in expected or identifier in answers:
            raise ValueError("公式块识别结果引用未知或重复的块。")
        latex = item.get("latex")
        if latex is not None and not isinstance(latex, str):
            raise ValueError("公式块识别结果不是文本。")
        answers[identifier] = latex
    if set(answers) != expected:
        raise ValueError("公式块识别结果不完整。")
    return answers


def request_formula_blocks(
    image_path: str, blocks: list[dict], *, page_number: int, provider,
    post=post_chat_completion, check_cancelled: Callable[[], None] = lambda: None,
    report_attempt: Callable[[dict], None] = lambda _event: None,
) -> dict[str, str | None]:
    """Ask one page-level request for at most ten block-only LaTeX strings."""
    content = [{"type": "text", "text": (
        "下面是从同一页 PDF 裁出的公式块，按 block_id 对应。逐块只转录实际可见字形为一个 LaTeX 数学表达式，"
        "不要写 $ 或 \\( \\)，不要解释、编号或补全看不到的内容。保留字母大小写、数字、上下标、分式、根号、"
        "单位和向量箭头；原页的 u/v 是不同字母，不要按题意替换；α 写成 \\alpha，ℓ 写成 \\ell；"
        "分式用 \\dfrac；不要附带句末标点；看不清或无法确定时 latex 返回 null。"
        '只返回 JSON 对象：{"blocks":[{"id":"p1-m1","latex":"..."}]}，每个给定 block_id 恰好一次。'
    )}]
    content.extend(_crop_messages(image_path, blocks, check_cancelled))
    payload = {"model": provider.model_name, "messages": [{"role": "user", "content": content}],
               "max_tokens": PDF_VISION_MAX_OUTPUT_TOKENS, "stream": False}
    payload = apply_model_thinking_policy(payload, provider=provider, task="ocr")
    payload = apply_structured_output_policy(payload, provider=provider)

    def validate(body):
        raw = completion_content(body, "公式块识别", max_chars=40000, allow_missing_finish=True)
        return _parse_formula_reply(raw, blocks)

    return request_pdf_vision(
        provider, payload, post=post, validate=validate, label="公式块识别",
        stage="formula_blocks", page_index=page_number - 1,
        check_cancelled=check_cancelled, report_attempt=report_attempt,
    )


def _wrap_math(latex: str) -> str:
    value = str(latex or "").strip()
    if len(value) > 2 and value.startswith("$") and value.endswith("$"):
        return value
    if value.startswith(r"\(") and value.endswith(r"\)"):
        return value
    return f"${value}$"


def _rewrite_choice_items(text: str, replies: dict[tuple, str]) -> str:
    """Replace vision-transcript choice items with geometry-verified LaTeX.

    Only the five ``\\item`` slots of the matching question change; the rest of
    the transcript, including its wording, stays untouched. Anything that does
    not look like a five-option question is left alone.
    """
    by_question: dict[int, dict[str, str]] = {}
    for (question, letter), latex in replies.items():
        if isinstance(question, int) and isinstance(letter, str) and latex:
            if letter.upper() in "ABCDE":
                by_question.setdefault(question, {})[letter.upper()] = latex
    for question, values in by_question.items():
        pattern = re.compile(rf"(?m)^\s*{question}\s*[.．、]")
        head = pattern.search(text)
        if head is None:
            continue
        begin = text.find(r"\begin{choices}", head.start())
        if begin < 0:
            continue
        end = text.find(r"\end{choices}", begin)
        if end < 0:
            continue
        following = pattern.search(text, head.start() + 1)
        if following is not None and following.start() < begin:
            continue
        parts = re.split(r"(\\item\b)", text[begin:end])
        items = [parts[index] + parts[index + 1] for index in range(1, len(parts) - 1, 2)]
        if len(items) != 5:
            continue
        changed = False
        for index, letter in enumerate("ABCDE"):
            latex = values.get(letter)
            if not latex:
                continue
            content = parts[2 * index + 2]
            items[index] = r"\item " + _wrap_math(latex) + content[len(content.rstrip()):]
            changed = True
        if changed:
            text = text[:begin] + parts[0] + "".join(items) + text[end:]
    return text


def refine_pdf_formulas(
    file_bytes: bytes, page_texts: list[str], page_images: list[str], page_indices: list[int], *,
    provider=None, post=post_chat_completion, check_cancelled: Callable[[], None] = lambda: None,
    report_attempt: Callable[[dict], None] = lambda _event: None,
    eligible_pages: set[int] | None = None,
    ocr_pages: set[int] | None = None,
    max_pages: int = MAX_PAGES_PER_TASK,
) -> dict:
    """Refine native pages, and verified option blocks on vision-transcribed pages.

    On an OCR page the wording comes from the visual transcript, so a reply may
    only replace a choice item when the geometry proves it; unverified replies
    leave the transcript untouched and never add a review marker.
    """
    report = {"status": "skipped", "pages_with_blocks": 0, "blocks": 0, "matched": 0,
              "accepted": 0, "rejected": 0, "not_formula": 0, "unmatched": 0, "calls": 0,
              "status_counts": {}, "usage": {}, "pages": []}
    if not isinstance(file_bytes, (bytes, bytearray)) or not page_texts:
        return {"page_texts": list(page_texts), "diagnostics": report}
    provider = provider or resolve_ocr_provider(os.getenv("OCR_PREFER_ENGINE", "siliconflow"))
    if (not provider.api_key and getattr(provider, 'requires_api_key', True)) or not provider.chat_completions_url or not provider.supports_image_input:
        report["status"] = "unavailable"
        return {"page_texts": list(page_texts), "diagnostics": report}
    import pymupdf as fitz

    texts = list(page_texts)
    usage = Counter()

    def capture_attempt(event):
        report_attempt(event)
        value = event.get("usage") if isinstance(event, dict) else None
        if isinstance(value, dict):
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                if _finite(value.get(key)):
                    usage[key] += int(value[key])

    requested_pages = 0
    with fitz.open(stream=bytes(file_bytes), filetype="pdf") as document:
        for local_index, page_index in enumerate(page_indices):
            if requested_pages >= max_pages:
                break
            check_cancelled()
            if not (0 <= page_index < len(document)) or local_index >= len(texts):
                continue
            if eligible_pages is not None and page_index not in eligible_pages:
                continue
            text = str(texts[local_index] or "")
            if not text.strip():
                continue
            ocr_page = bool(ocr_pages and page_index in ocr_pages)
            blocks = detect_formula_blocks(document[page_index], page_index=page_index)
            # Empty vector-only candidates are usually diagram strokes or
            # underlines, not recoverable formulas. Keeping them would insert
            # review markers into ordinary prose.
            blocks = [
                block for block in blocks
                if block.get("kind") != "vector" or block.get("alnum")
                or block.get("context_before")
            ]
            if not blocks:
                continue
            report["pages_with_blocks"] += 1
            report["blocks"] += len(blocks)
            if ocr_page:
                # 视觉转写稿不是文本层，字形区间对不上；选项字母和题号才是
                # 能同时从几何与转写稿拿到的锚点。
                located = [(block, None) for block in blocks
                           if block.get("option") and block.get("question_number")]
                matched = located
            else:
                matched = [(block, _formula_span(text, block)) for block in blocks]
                located = [(block, span) for block, span in matched if span is not None]
                for block, span in matched:
                    if span is None and block.get("option") and block.get("question_number"):
                        # 原生文本层被拆成竖排碎片时，整块找不到连续区间，但
                        # “第几题·哪个选项”仍然唯一；回执照样要过几何校验。
                        located.append((block, None))
                    elif span is None:
                        report.setdefault("unmatched_blocks", []).append({
                            "page_number": page_index + 1, "block_id": block["id"],
                            "option": block["option"], "text": block["text"][:80],
                        })
            report["unmatched"] += len(blocks) - len(located)
            def conflicting(first, second):
                first_start, first_end = first[0], first[1]
                second_start, second_end = second[0], second[1]
                if first_start < second_end and second_start < first_end:
                    return True
                return ((first_start == first_end and second_start <= first_start <= second_end)
                        or (second_start == second_end and first_start <= second_start <= first_end))

            conflicted = set()
            for first_index in range(len(located)):
                for second_index in range(first_index + 1, len(located)):
                    first_span, second_span = located[first_index][1], located[second_index][1]
                    if first_span is None or second_span is None:
                        continue
                    if conflicting(first_span, second_span):
                        conflicted.update((first_index, second_index))
            if conflicted:
                for index in sorted(conflicted):
                    block = located[index][0]
                    report.setdefault("unmatched_blocks", []).append({
                        "page_number": page_index + 1, "block_id": block["id"],
                        "option": block["option"], "text": block["text"][:80],
                        "reason": "overlapping_span",
                    })
                report["unmatched"] += len(conflicted)
                located = [
                    item for index, item in enumerate(located) if index not in conflicted
                ]
            if not located:
                report["pages"].append({"page_number": page_index + 1, "blocks": len(blocks),
                                        "matched": 0, "accepted": 0, "rejected": 0})
                continue
            if all(span is None for _, span in located) and len(located) < 2:
                # 选项成组才值得再花一次视觉调用；单块没有字形锚点，
                # 改了也无法证明。
                continue
            report["matched"] += len(located)
            requested_pages += 1
            if local_index >= len(page_images) or not page_images[local_index]:
                report["rejected"] += len(located)
                report["pages"].append({"page_number": page_index + 1, "blocks": len(blocks),
                                        "matched": len(located), "accepted": 0,
                                        "rejected": len(located), "error": "missing_page_image"})
                continue
            try:
                answers = request_formula_blocks(
                    page_images[local_index], [block for block, _ in located],
                    page_number=page_index + 1, provider=provider, post=post,
                    check_cancelled=check_cancelled, report_attempt=capture_attempt,
                )
            except TaskCancelled:
                raise
            except Exception as exc:
                report["pages"].append({"page_number": page_index + 1, "blocks": len(blocks),
                                        "matched": len(located), "accepted": 0, "rejected": 0,
                                        "error": type(exc).__name__})
                continue
            report["calls"] += 1
            edits = []
            repairs = []
            choice_replies: dict[tuple, str] = {}
            accepted = rejected = not_formula = uncertain = 0
            for block, span in located:
                latex = answers.get(block["id"])
                ok, reason = validate_formula_latex(latex, block)
                status = VERIFIED if ok else REJECTED
                cleaned = _strip_trailing_punctuation(latex, block) if ok else ""
                if ok:
                    # A reply may be internally consistent yet claim structure
                    # the page does not show. Geometry is checked separately.
                    ok, reason, status = validate_structure(
                        cleaned, block, _visible_formula_alnum(cleaned))
                if not ok and reason in ("fraction_numerator_changed",
                                         "fraction_denominator_changed"):
                    # Both spellings use the same glyphs; only the side of the
                    # printed bar decides. Swapping is a repair, not a guess,
                    # and it must pass both checks again before being used.
                    candidate = _strip_trailing_punctuation(latex, block)
                    swapped = swap_fraction_operands(candidate) if candidate else None
                    if swapped:
                        swap_ok, _ = validate_formula_latex(swapped, block)
                        if swap_ok:
                            swap_ok, _, swap_status = validate_structure(
                                swapped, block, _visible_formula_alnum(swapped))
                        if swap_ok:
                            repairs.append({"page_number": page_index + 1,
                                            "block_id": block["id"],
                                            "repair": "fraction_swapped",
                                            "latex": swapped})
                            cleaned, ok, reason, status = swapped, True, "", swap_status
                if span is None:
                    # 只有几何证明过的回执才能改选项；其余保留模型原文，
                    # 也不在转写稿里插入待核对标记。
                    if ok and cleaned:
                        choice_replies[(block["question_number"], block["option"])] = cleaned
                        accepted += 1
                    else:
                        rejected += 1
                        report.setdefault("rejected_reasons", []).append(
                            {"page_number": page_index + 1, "block_id": block["id"],
                             "reason": reason, "status": status,
                             "evidence": block.get("evidence")})
                    continue
                if status == UNCERTAIN:
                    # 根号这类结构没有字符证据可核，回执仍然采用，但不打标记。
                    cleaned = _strip_trailing_punctuation(latex, block) or ""
                    if cleaned:
                        start, end, prefix = span[:3]
                        suffix = span[3] if len(span) > 3 else ""
                        edits.append((start, end, prefix + f"${cleaned}$" + suffix))
                        uncertain += 1
                        counts = report["status_counts"]
                        counts[UNCERTAIN] = counts.get(UNCERTAIN, 0) + 1
                        report.setdefault("uncertain_blocks", []).append({
                            "page_number": page_index + 1, "block_id": block["id"],
                            "reason": reason, "latex": cleaned[:120],
                        })
                        continue
                if status == NOT_FORMULA:
                    # The candidate itself was not a formula (for example two
                    # columns joined into "25.d"); leave the page text alone.
                    not_formula += 1
                    counts = report["status_counts"]
                    counts[NOT_FORMULA] = counts.get(NOT_FORMULA, 0) + 1
                    report.setdefault("not_formula_blocks", []).append({
                        "page_number": page_index + 1, "block_id": block["id"],
                        "reason": reason, "text": block.get("text", "")[:80],
                    })
                    continue
                start, end, prefix = span[:3]
                suffix = span[3] if len(span) > 3 else ""
                if ok:
                    edits.append((start, end, prefix + f"${cleaned}$" + suffix))
                    accepted += 1
                else:
                    original = text[start:end]
                    replacement = None
                    if start < end and "$" not in original:
                        # A rejected native formula still needs math delimiters.
                        # Otherwise the review notice cannot bind to it and the
                        # UI offers no clickable formula to repair from the page.
                        replacement = prefix + f"${original}$" + suffix
                        edits.append((start, end, replacement))
                    marker = ("[公式待核对]" if replacement and replacement.endswith(" ")
                              else " [公式待核对]")
                    marker_gap = text[max(0, start - 20):min(len(text), end + 20)]
                    pending = [edit[0] for edit in edits if "[公式待核对]" in edit[2]]
                    if ("[公式待核对]" not in marker_gap
                            and not any(abs(end - position) <= 24 for position in pending)):
                        edits.append((end, end, marker))
                    rejected += 1
                    report.setdefault("rejected_reasons", []).append(
                        {"page_number": page_index + 1, "block_id": block["id"],
                         "reason": reason, "status": status,
                         "evidence": block.get("evidence")})
                    counts = report["status_counts"]
                    counts[status] = counts.get(status, 0) + 1
            for start, end, replacement in sorted(edits, reverse=True):
                text = text[:start] + replacement + text[end:]
            texts[local_index] = text
            if choice_replies:
                texts[local_index] = _rewrite_choice_items(texts[local_index], choice_replies)
            report["accepted"] += accepted
            report["rejected"] += rejected
            report["not_formula"] += not_formula
            if accepted:
                report["status_counts"][VERIFIED] = report["status_counts"].get(VERIFIED, 0) + accepted
            report["pages"].append({"page_number": page_index + 1, "blocks": len(blocks),
                                    "matched": len(located), "accepted": accepted,
                                    "rejected": rejected, "not_formula": not_formula})
            if repairs:
                report.setdefault("repairs", []).extend(repairs)
    report["status"] = "completed" if requested_pages else "no_blocks"
    report["usage"] = dict(usage)
    return {"page_texts": texts, "diagnostics": report}


def audit_ocr_formulas(
    page_texts: list[str], page_indices: list[int], ocr_page_indices: set[int], *,
    max_pages: int = MAX_PAGES_PER_TASK, max_edits_per_page: int = 8,
) -> dict:
    """Flag structurally impossible formulas on vision-transcribed pages.

    Those pages have no glyph geometry to compare against, so only
    contradictions inside the LaTeX itself are reported (empty or prose
    operands, an empty radicand). The statement, the formula and the original
    text are all kept; one review marker is appended after the formula.
    """
    report = {"status": "skipped", "pages": 0, "candidates": 0, "flagged": 0, "issues": []}
    if not page_texts:
        return {"page_texts": list(page_texts), "diagnostics": report}
    texts = list(page_texts)
    audited = 0
    for local_index, text in enumerate(texts):
        if audited >= max_pages:
            break
        if local_index not in ocr_page_indices:
            continue
        value = str(text or "")
        if not value.strip():
            continue
        audited += 1
        issues = audit_inline_formulas(value)
        report["pages"] += 1
        report["candidates"] += len(issues)
        if not issues:
            continue
        page_number = page_indices[local_index] + 1 if local_index < len(page_indices) else local_index + 1
        edits = []
        for issue in issues[:max_edits_per_page]:
            window = value[max(0, issue["start"] - 20):min(len(value), issue["end"] + 20)]
            if "[公式待核对]" in window or any(
                    abs(issue["end"] - position) <= 24 for position in edits):
                continue
            edits.append(issue["end"])
            report["flagged"] += 1
            report["issues"].append({
                "page_number": page_number, "reason": issue["reason"],
                "latex": issue["latex"], "status": REJECTED,
            })
        for position in sorted(edits, reverse=True):
            value = value[:position] + " [公式待核对]" + value[position:]
        texts[local_index] = value
    report["status"] = "completed" if audited else "no_ocr_pages"
    return {"page_texts": texts, "diagnostics": report}
