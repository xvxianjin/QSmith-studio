"""Conservative repairs for adjacent inline-math delimiters.

Word commonly stores an italic letter and its subscript/superscript as
separate runs.  After conversion those runs can become a letter inside one
inline-math span followed by a script span, and a model may add one extra
closing dollar while rewriting the expression.  The resulting ``$v$_{0}$$``
is not a display-math opener; KaTeX instead treats the last two dollars as a
new block and leaves the visible formula uncompiled.

Only malformed combinations with an explicit script are joined here.  Valid
adjacent inline math such as ``$a$$b$`` and real display math ``$$x$$`` are
left byte-for-byte unchanged.
"""
from __future__ import annotations

import re


_SCRIPT = r"[_^]\{(?:[^{}]|\{[^{}]*\})*\}"
_MATH_BODY = r"[A-Za-z0-9\\{}_^'’.+\-*/=()<>|,\s]+?"
_MATH_BODY_OPTIONAL = r"[A-Za-z0-9\\{}_^'’.+\-*/=()<>|,\s]*?"

# "$v$_{0}$$" / "$mv$^{2}$$" -> "$v_{0}$" / "$mv^{2}$"
_SCRIPT_AFTER_DELIMITED_BASE = re.compile(
    r"(?<!\$)\$(?!\$)(?P<body>" + _MATH_BODY + r")\$(?!\$)"
    rf"(?P<script>{_SCRIPT})\$\$(?!\$)"
)

# "$t_{2}$$，" -> "$t_{2}$，" (the extra dollar is before prose punctuation).
_DOUBLE_AFTER_SCRIPT = re.compile(
    r"(?<!\$)\$(?!\$)(?P<body>" + _MATH_BODY + r")\$\$(?!\$)"
    r"(?=[\s，。、；：！？,.;:）)\]」』]|$)"
)

# "$v_{n}$_{+1}$" -> "$v_{n+1}$".  This is the two-run form Word creates for
# a compound subscript; keep the arithmetic sign from the second run.
_ADJACENT_COMPOUND_SCRIPT = re.compile(
    r"(?<!\$)\$(?!\$)(?P<body>" + _MATH_BODY_OPTIONAL + r")_\{(?P<first>[^{}]+)\}\$\$"
    r"_\{(?P<second>[+-][^{}]*)\}\$(?!\$)"
)


def repair_inline_math_delimiters(value: str) -> str:
    """Join only clearly malformed script-adjacent inline math delimiters."""
    text = str(value or "")
    for _ in range(4):
        previous = text
        text = _SCRIPT_AFTER_DELIMITED_BASE.sub(
            lambda match: f"${match.group('body')}{match.group('script')}$", text)
        text = _DOUBLE_AFTER_SCRIPT.sub(
            lambda match: f"${match.group('body')}$", text)
        text = _ADJACENT_COMPOUND_SCRIPT.sub(
            lambda match: f"${match.group('body')}_{{{match.group('first')}"
                          f"{match.group('second')}}}$", text)
        if text == previous:
            break
    return text
