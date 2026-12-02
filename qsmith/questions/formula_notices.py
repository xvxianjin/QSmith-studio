"""Move import diagnostics out of question text without changing mathematics."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from qsmith.storage.question_assets import _mask_literals, markdown_literal_ranges
from qsmith.rendering.math_markdown import _is_escaped
from qsmith.questions.content_locks import _formulas


_NOTICE = re.compile(r"\[(?:公式(?:结构)?|特殊字符)待(?:核对|复核)(?:[：:][^\]\n]{0,200})?\]")
_WRAPPER = re.compile(r"\\(?:text|mathrm|mbox)\s*\{(\[(?:公式(?:结构)?|特殊字符)待(?:核对|复核)(?:[：:][^\]\n]{0,200})?\])\}")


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
