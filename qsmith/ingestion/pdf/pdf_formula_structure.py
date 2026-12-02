"""公式结构证据：先看原页几何，再决定是否接受模型给出的 LaTeX。

原生 PDF 的文本层会把分式、上下标、根号压平成一行。视觉模型可以恢复结构，
但只有原页的几何证据才能证明那里确实有分式横线、上标偏移或根号字形。本模块
把证据与模型回执分开保存：模型可以写出通顺的 ``\\dfrac``，但若原页没有对应
的横线或上下叠层，该回执不会被采用。

本模块只做判定，不改写正文；是否替换、是否插入待核对标记由调用方决定。
"""

from __future__ import annotations

import re
from collections import Counter

# 回执状态：verified 可以采用；uncertain 保留原文并请人工核对（插入待核对标记）；
# rejected 与可见证据矛盾（保留原文并标记）；not_formula 候选本身不是公式（不改正文）。
VERIFIED = "verified"
UNCERTAIN = "uncertain"
REJECTED = "rejected"
NOT_FORMULA = "not_formula"

_FRACTION = re.compile(r"\\(?:dfrac|tfrac|frac|cfrac)(?![A-Za-z])")
_RADICAL = re.compile(r"\\sqrt(?![A-Za-z])")
# 只要存在任一结构标记，就不要求回执再补上下标；否则说明模型把可见的上标/下标丢了。
_SCRIPT_STRUCTURE = re.compile(
    r"[\^_]|\\(?:[dtc]?frac|sqrt|overline|underline|vec|hat|bar|dot|ddot|tilde"
    r"|widehat|widetilde|overrightarrow|overleftarrow)(?![A-Za-z])")
_SIGN = re.compile(r"[-−]|\\pm|\\mp|\\text\{-\}")
# 分式的分子/分母出现两个以上相邻英文单词时，那里是原页的一行说明文字，
# 不是公式；\text{kinetic energy} 同样属于这种情况。
_WORD_PAIR = re.compile(r"[A-Za-z]{2,}[ \t]+[A-Za-z]{2,}")
_INLINE_MATH = re.compile(r"(?<!\\)\$\$(?P<display>[^$]+?)\$\$|(?<!\\)\$(?P<inline>[^$\n]+?)\$")
_RADICAL_GLYPHS = ("√", "∛", "∜")
_BEGIN_END = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")

# LaTeX 命令到"实际印出的字符"的真实映射。早期版本按希腊字母名的首字母
# 近似（omega→o、theta→t），结果把 ω 当成 o、θ 当成 t：正确回执 \omega 因为
# 凑不出可见的 ω 被判 missing_glyph，而页面上被 Symbol 字体编码成 w 的字形
# 又永远无法还原成 ω。这里按字形本身映射，字母形状与页面一致才算通过。
GREEK_GLYPHS = frozenset("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΥΦΨΩ")
_GREEK_COMMANDS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "omicron": "ο", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "ell": "ℓ", "hbar": "ℏ",
}
# 这些命令本身印出字母，不能像 \frac 一样整体丢弃。
_WORD_COMMANDS = {
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec",
    "csc": "csc", "arcsin": "arcsin", "arccos": "arccos", "arctan": "arctan",
    "log": "log", "ln": "ln", "exp": "exp", "lim": "lim", "max": "max",
    "min": "min", "sup": "sup", "inf": "inf", "det": "det", "gcd": "gcd",
    "mod": "mod",
}


def visible_glyphs(latex: str) -> str:
    """Every alphanumeric character the LaTeX would actually print."""
    value = _BEGIN_END.sub(" ", str(latex or ""))
    chars = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\":
            match = re.match(r"\\([A-Za-z]+|.)", value[index:])
            if not match:
                break
            name = match.group(1)
            index += match.end()
            if name in _GREEK_COMMANDS:
                chars.append(_GREEK_COMMANDS[name])
            elif name in _WORD_COMMANDS:
                chars.append(_WORD_COMMANDS[name])
            continue
        if char.isalnum():
            chars.append(char)
        index += 1
    return "".join(chars)


# Adobe Symbol 编码：PDF 里希腊字母常以 Symbol 字体的 ASCII 码位存放，文本层
# 因此读出 w、q、n 一类拉丁字母。只有字体名可确认是 Symbol 时才解码，避免把
# 普通拉丁字母误认成希腊字母。
SYMBOL_GREEK = {
    "a": "α", "b": "β", "c": "χ", "d": "δ", "e": "ε", "f": "φ", "g": "γ",
    "h": "η", "i": "ι", "k": "κ", "l": "λ", "m": "μ", "n": "ν",
    "p": "π", "q": "θ", "r": "ρ", "s": "σ", "t": "τ", "u": "υ",
    "w": "ω", "x": "ξ", "y": "ψ", "z": "ζ",
    "D": "Δ", "F": "Φ", "G": "Γ", "L": "Λ", "P": "Π", "Q": "Θ", "S": "Σ",
    "U": "Υ", "W": "Ω", "X": "Ξ", "Y": "Ψ",
}
# 反向表用于跨表示层比对：页面文本可能仍是 Symbol 码位，而回执已是希腊字母。
GREEK_TO_SYMBOL = {glyph: char for char, glyph in SYMBOL_GREEK.items()}


def is_symbol_font(font: str) -> bool:
    name = re.sub(r"^[A-Z]{6}\+", "", str(font or "")).removesuffix("-Identity-H").lower()
    return "symbol" in name and "helvetica" not in name


def symbol_glyph(char: str, font: str) -> str:
    """Decode one Symbol-font character; other fonts are returned unchanged."""
    if is_symbol_font(font):
        return SYMBOL_GREEK.get(char, char)
    return char


def _argument(value: str, index: int) -> tuple[str | None, int]:
    """Read one LaTeX argument (braced group or single token) starting at index."""
    while index < len(value) and value[index].isspace():
        index += 1
    if index >= len(value):
        return None, index
    if value[index] == "{":
        depth = 0
        cursor = index
        while cursor < len(value):
            char = value[cursor]
            if char == "\\":
                cursor += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return value[index + 1:cursor], cursor + 1
            cursor += 1
        return None, index
    if value[index] == "\\":
        match = re.match(r"\\(?:[A-Za-z]+|.)", value[index:])
        if not match:
            return None, index
        return match.group(), index + match.end()
    return value[index], index + 1


def fraction_operands(value: str) -> list[tuple[str, str | None, str | None]]:
    """Return (command, numerator, denominator) for every fraction command."""
    found = []
    for match in _FRACTION.finditer(value):
        numerator, cursor = _argument(value, match.end())
        denominator, _ = _argument(value, cursor)
        found.append((match.group(), numerator, denominator))
    return found


def swap_fraction_operands(value: str) -> str | None:
    """Swap the two operands of the only fraction; None when not applicable."""
    if not isinstance(value, str):
        return None
    matches = list(_FRACTION.finditer(value))
    if len(matches) != 1:
        return None
    match = matches[0]
    numerator, cursor = _argument(value, match.end())
    if numerator is None:
        return None
    denominator, end = _argument(value, cursor)
    if denominator is None:
        return None
    return f"{value[:match.end()]}{{{denominator}}}{{{numerator}}}{value[end:]}"


def _prose_like(value: str | None) -> bool:
    """True when an operand holds ordinary sentences instead of a formula."""
    if not value:
        return False
    return bool(_WORD_PAIR.search(value))


def _minus_evidence(text: str) -> bool:
    """A printed minus sign that a reply must not drop."""
    value = text.strip()
    if len(value) < 2:
        return False
    for match in re.finditer(r"[-−]", value):
        if match.start() == len(value) - 1:
            # A trailing hyphen is far more likely a line-break hyphen.
            continue
        return True
    return False


def build_evidence(*, kind: str, rows: int, fraction_bar: bool, scripts: int,
                   glyphs: int, fractions: list[dict] | None = None) -> dict:
    """Collect the geometry that a model reply must be consistent with."""
    return {
        "kind": str(kind),
        "rows": max(1, int(rows)),
        "fraction_bar": bool(fraction_bar),
        "scripts": max(0, int(scripts)),
        "glyphs": max(0, int(glyphs)),
        "fractions": [
            {"numerator": str(item.get("numerator") or ""),
             "denominator": str(item.get("denominator") or "")}
            for item in (fractions or []) if isinstance(item, dict)
        ],
    }


def _operand_matches(latex_operand: str | None, visible: str) -> bool:
    """The printed operand must hold exactly the visible letters and digits."""
    produced = Counter(visible_glyphs(latex_operand or ""))
    shown = Counter(char for char in str(visible or "") if char.isalnum())
    return produced == shown


def validate_structure(latex, block: dict, produced_alnum: str | None = None) -> tuple[bool, str, str]:
    """Check one model reply against visible structure.

    ``produced_alnum`` is the alphanumeric text the LaTeX would visibly print;
    callers that already have that helper pass it so digit integrity can be
    checked here instead of duplicating the command-to-glyph table.
    """
    if not isinstance(latex, str) or not latex.strip():
        return False, "empty", REJECTED
    value = latex.strip()
    for _command, numerator, denominator in fraction_operands(value):
        if not (numerator or "").strip():
            return False, "fraction_missing_numerator", REJECTED
        if not (denominator or "").strip():
            return False, "fraction_missing_denominator", REJECTED
        if _prose_like(numerator) or _prose_like(denominator):
            return False, "fraction_prose_operands", REJECTED
    for match in _RADICAL.finditer(value):
        radicand, _cursor = _argument(value, match.end())
        if not (radicand or "").strip():
            return False, "radical_missing_radicand", REJECTED
        if _prose_like(radicand):
            return False, "radical_prose_radicand", REJECTED

    evidence = block.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else None
    text = str(block.get("text") or "")
    kind = str(block.get("kind") or "glyph")
    if (fraction_operands(value) and evidence is not None
            and evidence.get("fraction_bar") is False and evidence.get("glyphs", 1) > 0):
        # 没有横线就是没有分式。一行普通文字被拼成分式时，候选本身就不是
        # 公式，直接跳过最安全；已经纵向叠层的候选则说明那里确有公式，
        # 需要留下待核对标记。带上标的单行不算叠层。
        status = (REJECTED if evidence.get("rows", 1) > 1 and not evidence.get("scripts")
                  else NOT_FORMULA)
        return False, "fraction_without_visual_evidence", status
    if evidence is not None and kind == "glyph":
        # 根号常常只画成矢量折线，文本层没有 U+221A；两种证据都算“确有根号”。
        visible_root = (any(glyph in text for glyph in _RADICAL_GLYPHS)
                        or bool(evidence.get("radical")))
        if visible_root and not _RADICAL.search(value):
            return False, "missing_radical", REJECTED
        if _RADICAL.search(value) and not visible_root:
            return False, "radical_without_visual_evidence", REJECTED
        if not _SCRIPT_STRUCTURE.search(value) and evidence.get("scripts", 0) > 0:
            return False, "missing_script", REJECTED
        if _minus_evidence(text) and not _SIGN.search(value):
            return False, "missing_sign", REJECTED
    elif evidence is not None and _RADICAL.search(value) and not any(
            glyph in text for glyph in _RADICAL_GLYPHS):
        # 纯矢量块没有字符可比：根号可能画成了线条，不能据此判定回执造假，
        # 但仍不采用，留给人工核对。
        return False, "radical_without_visual_evidence", UNCERTAIN

    if evidence is not None and kind != "vector":
        # 单个分式时，横线上下的可见字形必须与回执的分子、分母逐字一致。
        # 只比整块字形的多重集合无法发现上下颠倒、分母少一个字母或数字换位。
        visible_fractions = evidence.get("fractions")
        operands = fraction_operands(value)
        if (isinstance(visible_fractions, list) and len(visible_fractions) == 1
                and len(operands) == 1 and 0 < evidence.get("glyphs", 0) <= 14):
            expected = visible_fractions[0] if isinstance(visible_fractions[0], dict) else {}
            shown_num = str(expected.get("numerator") or "")
            shown_den = str(expected.get("denominator") or "")
            if 0 < len(shown_num) <= 8 and 0 < len(shown_den) <= 8:
                if not _operand_matches(operands[0][1], shown_num):
                    return False, "fraction_numerator_changed", REJECTED
                if not _operand_matches(operands[0][2], shown_den):
                    return False, "fraction_denominator_changed", REJECTED
        printed_greek = {char for char in text if char in GREEK_GLYPHS}
        if printed_greek and kind == "glyph":
            # 页面上印着 ω 就必须还原成 ω；写成 w 是把希腊字母换成了拉丁字母。
            if not printed_greek <= set(visible_glyphs(value)):
                return False, "greek_changed", REJECTED

    alnum = str(block.get("alnum") or "")
    if (produced_alnum is not None and block.get("option") and kind != "vector"
            and alnum):
        # 选项是一张短公式：页面上印着哪些字母数字，回执就必须原样给出。
        # 只比数字会漏掉 ω、上标 2 这类错误，这正是选项最常见的坏法。
        shown = Counter(char for char in alnum if char.isalnum())
        produced = Counter(char for char in produced_alnum if char.isalnum())
        if produced - shown:
            return False, "option_extra_glyph", REJECTED
        if shown - produced:
            return False, "option_missing_glyph", REJECTED
        visible_fractions = (evidence or {}).get("fractions") or []
        if isinstance(visible_fractions, list) and len(fraction_operands(value)) > len(visible_fractions):
            return False, "extra_fraction", REJECTED
    if produced_alnum is not None and block.get("strict_glyphs", True):
        required = Counter(char for char in alnum if char.isdigit())
        if required:
            produced = Counter(char for char in produced_alnum if char.isdigit())
            missing = required - produced
            if any(count > 0 for count in missing.values()):
                return False, "missing_numeric", REJECTED
            extra = sum((produced - required).values())
            if extra > max(2, sum(required.values())):
                return False, "extra_numeric", REJECTED
    return True, "", VERIFIED


def audit_inline_formulas(markdown: str, *, limit: int = 8) -> list[dict]:
    """Find inline math that is structurally impossible without page geometry.

    Vision-transcribed pages have no glyph evidence to compare against, so only
    contradictions inside the LaTeX itself are reported: empty or prose
    operands, an empty radicand. Nothing is rewritten here.
    """
    issues = []
    if not isinstance(markdown, str) or "$" not in markdown:
        return issues
    for match in _INLINE_MATH.finditer(markdown):
        latex = match.group("display") or match.group("inline") or ""
        if "\\" not in latex:
            continue
        ok, reason, status = validate_structure(
            latex, {"text": "", "alnum": "", "strict_glyphs": False})
        if ok or status != REJECTED:
            continue
        issues.append({"start": match.start(), "end": match.end(),
                       "latex": latex[:160], "reason": reason})
        if len(issues) >= limit:
            break
    return issues
