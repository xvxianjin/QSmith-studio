"""Bounded structural parser for legacy Word EQ formula fields.

Legacy Word documents (.doc converted to .docx, or older Word templates) encode
fractions, radicals, stacked scripts, brackets and integrals as ``EQ`` field
instructions (``w:fldSimple`` or ``w:fldChar`` / ``w:instrText``) without OMML
or MathType OLE records, and often with an empty cached field result.

Only unambiguous, well-formed ``EQ`` instructions are converted to LaTeX here.
Unknown switches, malformed parentheses, or unsupported private characters raise
``EqFieldUnsupported`` so ``docx_helper`` retains the exact instruction evidence
and any visible cached text for review instead of guessing a formula.
"""
from __future__ import annotations

import re
from typing import Tuple

from qsmith.ingestion.word.omml_helper import (
    SYMBOL_MAP,
    WORD_MATH_PRIVATE_USE_MAP,
    normalize_word_formula_latex,
)


MAX_EQ_FIELD_CHARS = 4096
MAX_EQ_DEPTH = 24

_FULLWIDTH_ASCII_MAP = {
    "＋": "+",
    "－": "-",
    "＝": "=",
    "（": "(",
    "）": ")",
    "［": "[",
    "］": "]",
    "＜": r"\lt ",
    "＞": r"\gt ",
    "′": "'",
    "″": "''",
    "\u3000": " ",
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_EQ_HEAD_RE = re.compile(r"^\s*eq(?=\s|\\|$)", re.IGNORECASE)


class EqFieldUnsupported(ValueError):
    """Raised when a legacy Word EQ field uses unsupported syntax or switches."""


def is_eq_field_instruction(instruction: str) -> bool:
    return bool(_EQ_HEAD_RE.match(instruction or ""))


def format_eq_instruction_piece(text: str, vert_align: str = "") -> str:
    """Serialize one styled ``w:instrText`` piece while preserving sub/superscripts."""
    if not text:
        return ""
    align = (vert_align or "").strip().lower()
    if align not in {"superscript", "subscript"}:
        return text
    # Keep structural delimiters outside the script wrapper if a run happens
    # to include leading/trailing spaces or commas.
    match = re.fullmatch(r"([ \t,()]*)([^,()]+?)([ \t,()]*)", text)
    if not match:
        return text
    lead, body, tail = match.groups()
    marker = "^" if align == "superscript" else "_"
    return f"{lead}\ue010{marker}{{{body}}}\ue011{tail}"


def _is_pua(ch: str) -> bool:
    code = ord(ch)
    return (
        (0xE000 <= code <= 0xF8FF and ch not in {"\ue010", "\ue011"})
        or 0xF0000 <= code <= 0xFFFFD
        or 0x100000 <= code <= 0x10FFFD
    )


def _translate_atom_text(raw: str) -> str:
    """Translate literal text inside an EQ argument into valid math-mode LaTeX."""
    out: list[str] = []
    idx = 0
    length = len(raw)
    while idx < length:
        if raw[idx] == "\ue010":
            end = raw.find("\ue011", idx + 1)
            if end < 0 or idx + 3 >= end or raw[idx + 1] not in {"^", "_"} or raw[idx + 2] != "{" or raw[end - 1] != "}":
                raise EqFieldUnsupported("malformed_styled_script_marker")
            marker = raw[idx + 1]
            inner = _translate_atom_text(raw[idx + 3:end - 1]).strip()
            if not inner:
                raise EqFieldUnsupported("empty_styled_script")
            out.append(f"{marker}{{{inner}}}")
            idx = end + 1
            continue
        ch = raw[idx]
        if ch in {"{", "}", "$", "%", "&", "#", "_", "^", "\ue011"}:
            raise EqFieldUnsupported(f"unsafe_literal_char:{ch}")
        if ch in WORD_MATH_PRIVATE_USE_MAP:
            out.append(WORD_MATH_PRIVATE_USE_MAP[ch])
            idx += 1
            continue
        if _is_pua(ch):
            raise EqFieldUnsupported(f"private_use:U+{ord(ch):04X}")
        if ch in _FULLWIDTH_ASCII_MAP:
            out.append(_FULLWIDTH_ASCII_MAP[ch])
            idx += 1
            continue
        if ch in SYMBOL_MAP:
            out.append(SYMBOL_MAP[ch])
            idx += 1
            continue
        cjk = _CJK_RE.match(raw, idx)
        if cjk:
            out.append(rf"\text{{{cjk.group(0)}}}")
            idx = cjk.end()
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _read_paren_group(source: str, pos: int, list_sep: str) -> Tuple[list[str], int]:
    """Read ``(arg1, arg2, ...)`` respecting nested parens and styled markers."""
    if pos >= len(source) or source[pos] != "(":
        raise EqFieldUnsupported("missing_open_paren")
    pos += 1
    args: list[str] = []
    buf: list[str] = []
    paren_depth = 0
    marker_depth = 0
    while pos < len(source):
        ch = source[pos]
        if ch == "\\" and pos + 1 < len(source) and source[pos + 1] in {"(", ")", ",", ";", "\\"}:
            # Word EQ escapes literal (, ), , or \ with a preceding backslash
            buf.append(source[pos:pos + 2])
            pos += 2
            continue
        if ch == "\ue010":
            marker_depth += 1
            buf.append(ch)
            pos += 1
            continue
        if ch == "\ue011":
            marker_depth = max(0, marker_depth - 1)
            buf.append(ch)
            pos += 1
            continue
        if marker_depth == 0:
            if ch == "(":
                paren_depth += 1
                if paren_depth > MAX_EQ_DEPTH:
                    raise EqFieldUnsupported("max_depth_exceeded")
                buf.append(ch)
                pos += 1
                continue
            if ch == ")":
                if paren_depth == 0:
                    args.append("".join(buf))
                    return args, pos + 1
                paren_depth -= 1
                buf.append(ch)
                pos += 1
                continue
            if ch == list_sep and paren_depth == 0:
                args.append("".join(buf))
                buf = []
                pos += 1
                continue
        buf.append(ch)
        pos += 1
    raise EqFieldUnsupported("unclosed_paren_group")


def _parse_switches(source: str, pos: int, list_sep: str) -> Tuple[str, list[Tuple[str, list[str]]], list[str], int]:
    """Parse one primary EQ command switch, its modifier switches, and its argument tuple."""
    if pos >= len(source) or source[pos] != "\\":
        raise EqFieldUnsupported("expected_backslash_switch")
    match = re.match(r"\\([A-Za-z])(?![A-Za-z])", source[pos:])
    if not match:
        raise EqFieldUnsupported("invalid_switch_name")
    primary = match.group(1).lower()
    pos += len(match.group(0))
    modifiers: list[Tuple[str, list[str]]] = []
    while pos < len(source):
        while pos < len(source) and source[pos] in " \t":
            pos += 1
        if pos < len(source) and source[pos] == "(":
            args, pos = _read_paren_group(source, pos, list_sep)
            return primary, modifiers, args, pos
        if pos < len(source) and source[pos] == "\\":
            mod_match = re.match(r"\\([A-Za-z]+)", source[pos:])
            if not mod_match:
                raise EqFieldUnsupported("invalid_modifier_switch")
            mod_name = mod_match.group(1).lower()
            pos += len(mod_match.group(0))
            while pos < len(source) and source[pos] in " \t":
                pos += 1
            mod_args: list[str] = []
            if mod_name in {"up", "do", "ai", "di", "co", "vs", "hs"}:
                number = re.match(r"[+-]?\d+", source[pos:])
                if number:
                    mod_args.append(number.group(0))
                    pos += len(number.group(0))
            elif mod_name in {"lc", "rc", "bc", "fc", "vc"}:
                if pos >= len(source):
                    raise EqFieldUnsupported("missing_modifier_character")
                if source[pos] == "\\" and pos + 1 < len(source):
                    mod_args.append(source[pos + 1])
                    pos += 2
                else:
                    mod_args.append(source[pos])
                    pos += 1
            if any(name == mod_name for name, _ in modifiers):
                raise EqFieldUnsupported("duplicate_modifier")
            modifiers.append((mod_name, mod_args))
            continue
        break
    raise EqFieldUnsupported(f"missing_arguments_for:\\{primary}")


def _delimiter_latex(ch: str, side: str) -> str:
    mapping = {
        "(": "(", ")": ")",
        "[": "[", "]": "]",
        "{": r"\{", "}": r"\}",
        "|": "|",
        "<": r"\langle ", ">": r"\rangle ",
        "（": "(", "）": ")",
        "［": "[", "］": "]",
        "": ".",
    }
    if ch not in mapping:
        raise EqFieldUnsupported(f"unsupported_bracket_delimiter:{ch!r}")
    return (r"\left" if side == "left" else r"\right") + mapping[ch]


def _convert_stacked_overstrike(raw_args: list[str], parsed_args: list[str]) -> str:
    """Convert Word EQ ``\\o(...)`` overstrike used for dual scripts or accents."""
    # Case 1: Dual sub/superscript stacked right after a base variable,
    # e.g. `v` + `eq \o\al(^{2},_{0})` -> `^{2}_{0}`
    if len(raw_args) == 2:
        first_raw, second_raw = raw_args[0].strip(), raw_args[1].strip()
        first_sup = first_raw.startswith("\ue010^{") and first_raw.endswith("}\ue011")
        first_sub = first_raw.startswith("\ue010_{") and first_raw.endswith("}\ue011")
        second_sup = second_raw.startswith("\ue010^{") and second_raw.endswith("}\ue011")
        second_sub = second_raw.startswith("\ue010_{") and second_raw.endswith("}\ue011")
        if (first_sup and second_sub) or (first_sub and second_sup):
            return f"{parsed_args[0].strip()}{parsed_args[1].strip()}"
        # Common accent overstrikes: \o(x,¯) / \o(AB,→) / \o(x,˙)
        accents = {
            "¯": r"\overline", "－": r"\overline", "-": r"\overline", "—": r"\overline",
            "→": r"\overrightarrow",
            "^": r"\widehat", "ˆ": r"\widehat",
            "~": r"\widetilde", "˜": r"\widetilde",
            "˙": r"\dot", "·": r"\dot",
            "¨": r"\ddot",
        }
        if second_raw in accents and parsed_args[0].strip():
            return f"{accents[second_raw]}{{{parsed_args[0].strip()}}}"
        if first_raw in accents and parsed_args[1].strip():
            return f"{accents[first_raw]}{{{parsed_args[1].strip()}}}"
    raise EqFieldUnsupported("unsupported_overstrike")


def _parse_eq_expression(source: str, depth: int = 0, list_sep: str = ",") -> str:
    if depth > MAX_EQ_DEPTH:
        raise EqFieldUnsupported("max_depth_exceeded")
    parts: list[str] = []
    pos = 0
    length = len(source)
    while pos < length:
        if source[pos] == "\\":
            if pos + 1 < length and source[pos + 1] in {"(", ")", ",", ";", "\\"}:
                escaped = source[pos + 1]
                parts.append(r"\backslash " if escaped == "\\" else escaped)
                pos += 2
                continue
            primary, modifiers, raw_args, next_pos = _parse_switches(source, pos, list_sep)
            mod_names = {name for name, _ in modifiers}
            if primary == "f":
                if modifiers or len(raw_args) != 2:
                    raise EqFieldUnsupported("invalid_fraction_switch")
                num = _parse_eq_expression(raw_args[0], depth + 1, list_sep).strip()
                den = _parse_eq_expression(raw_args[1], depth + 1, list_sep).strip()
                if not num or not den:
                    raise EqFieldUnsupported("empty_fraction_operand")
                parts.append(rf"\dfrac{{{num}}}{{{den}}}")
            elif primary == "r":
                if modifiers or len(raw_args) not in {1, 2}:
                    raise EqFieldUnsupported("invalid_radical_switch")
                if len(raw_args) == 1:
                    rad = _parse_eq_expression(raw_args[0], depth + 1, list_sep).strip()
                    if not rad:
                        raise EqFieldUnsupported("empty_radical_operand")
                    parts.append(rf"\sqrt{{{rad}}}")
                else:
                    deg = _parse_eq_expression(raw_args[0], depth + 1, list_sep).strip()
                    rad = _parse_eq_expression(raw_args[1], depth + 1, list_sep).strip()
                    if not rad:
                        raise EqFieldUnsupported("empty_radical_operand")
                    parts.append(rf"\sqrt[{deg}]{{{rad}}}" if deg else rf"\sqrt{{{rad}}}")
            elif primary == "s":
                if mod_names not in ({"up"}, {"do"}) or len(raw_args) != 1 or not raw_args[0].strip():
                    raise EqFieldUnsupported(f"unsupported_script_modifiers:{sorted(mod_names)}")
                parsed = [_parse_eq_expression(a, depth + 1, list_sep).strip() for a in raw_args]
                if "up" in mod_names:
                    parts.append(f"^{{{parsed[0]}}}")
                else:
                    parts.append(f"_{{{parsed[0]}}}")
            elif primary == "o":
                if not mod_names <= {"al", "ac", "ar"}:
                    raise EqFieldUnsupported(f"unsupported_overstrike_modifiers:{sorted(mod_names)}")
                if len(mod_names) > 1:
                    raise EqFieldUnsupported("conflicting_overstrike_alignment")
                parsed = [_parse_eq_expression(a, depth + 1, list_sep).strip() for a in raw_args]
                parts.append(_convert_stacked_overstrike(raw_args, parsed))
            elif primary == "b":
                if not mod_names <= {"lc", "rc", "bc"} or len(raw_args) != 1:
                    raise EqFieldUnsupported("unsupported_bracket_modifiers")
                mod_dict = {name: vals[0] if vals else "" for name, vals in modifiers}
                if "bc" in mod_dict:
                    left_ch = mod_dict.get("lc", mod_dict["bc"])
                    right_ch = mod_dict.get("rc", {"(": ")", "[": "]", "{": "}", "<": ">"}.get(mod_dict["bc"], mod_dict["bc"]))
                else:
                    left_ch = mod_dict.get("lc", "(" if "rc" not in mod_dict else "")
                    right_ch = mod_dict.get("rc", ")" if "lc" not in mod_dict else "")
                inner = _parse_eq_expression(raw_args[0], depth + 1, list_sep).strip()
                parts.append(f"{_delimiter_latex(left_ch, 'left')} {inner} {_delimiter_latex(right_ch, 'right')}")
            elif primary == "i":
                if len(raw_args) != 3 or len(mod_names) > 1 or not mod_names <= {"su", "pr", "in"}:
                    raise EqFieldUnsupported("invalid_integral_arity")
                op = r"\int"
                for name, vals in modifiers:
                    if name == "su":
                        op = r"\sum"
                    elif name == "pr":
                        op = r"\prod"
                    elif name == "in":
                        op = r"\int\nolimits"
                    else:
                        raise EqFieldUnsupported(f"unsupported_integral_modifier:{name}")
                lower = _parse_eq_expression(raw_args[0], depth + 1, list_sep).strip()
                upper = _parse_eq_expression(raw_args[1], depth + 1, list_sep).strip()
                body = _parse_eq_expression(raw_args[2], depth + 1, list_sep).strip()
                limits = (f"_{{{lower}}}" if lower else "") + (f"^{{{upper}}}" if upper else "")
                if "in" not in mod_names:
                    op += r"\limits"
                parts.append(f"{op}{limits} {body}".strip())
            elif primary == "a":
                # Array / matrix: \a\co2\al(a,b,c,d)
                cols = 1
                align = "c"
                if len(mod_names & {"al", "ac", "ar"}) > 1:
                    raise EqFieldUnsupported("conflicting_array_alignment")
                for name, vals in modifiers:
                    if name == "co" and vals and vals[0].isdigit():
                        if len(vals[0]) > 2 or not 1 <= int(vals[0]) <= 64:
                            raise EqFieldUnsupported("array_column_limit")
                        cols = int(vals[0])
                    elif name == "al":
                        align = "l"
                    elif name == "ac":
                        align = "c"
                    elif name == "ar":
                        align = "r"
                    else:
                        raise EqFieldUnsupported(f"unsupported_array_modifier:{name}")
                cells = [_parse_eq_expression(a, depth + 1, list_sep).strip() for a in raw_args]
                if not cells or len(cells) % cols != 0:
                    raise EqFieldUnsupported("ragged_eq_array")
                rows = [
                    " & ".join(cells[row_start:row_start + cols])
                    for row_start in range(0, len(cells), cols)
                ]
                col_spec = align * cols
                parts.append(rf"\begin{{array}}{{{col_spec}}}" + r" \\ ".join(rows) + r"\end{array}")
            else:
                raise EqFieldUnsupported(f"unsupported_primary_switch:\\{primary}")
            pos = next_pos
            continue

        # Keep literal variables, including names ending in "eq", intact.
        start = pos
        while pos < length and source[pos] != "\\":
            pos += 1
        parts.append(_translate_atom_text(source[start:pos]))

    return "".join(parts)


def eq_field_to_latex(styled_instruction: str) -> str:
    """Convert a styled Word EQ field instruction to normalized LaTeX."""
    if not isinstance(styled_instruction, str) or len(styled_instruction) > MAX_EQ_FIELD_CHARS:
        raise EqFieldUnsupported("eq_instruction_too_long_or_invalid")
    head = _EQ_HEAD_RE.match(styled_instruction)
    if not head:
        raise EqFieldUnsupported("not_an_eq_instruction")
    body = styled_instruction[head.end():].strip()
    if not body:
        raise EqFieldUnsupported("empty_eq_instruction")
    # Support optional locale list-separator declaration or detect `;` when no `,` exists in `\f(a;b)`
    list_sep = ","
    if "," not in body and ";" in body:
        list_sep = ";"
    raw_latex = _parse_eq_expression(body, depth=0, list_sep=list_sep).strip()
    if not raw_latex:
        raise EqFieldUnsupported("empty_converted_latex")
    diag: dict = {}
    normalized = normalize_word_formula_latex(raw_latex, diag).strip()
    if diag.get("unsupported_math_tokens"):
        raise EqFieldUnsupported("unsupported_math_tokens:" + ",".join(diag["unsupported_math_tokens"]))
    return normalized
