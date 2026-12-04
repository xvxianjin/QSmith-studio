"""Repair script-adjacent inline math without touching valid display math."""

from qsmith.questions.math_delimiters import repair_inline_math_delimiters


def test_repairs_delimiters_created_by_split_word_runs():
    cases = {
        "$v$_{0}$$ 沿半径方向": "$v_{0}$ 沿半径方向",
        "$mv$^{2}$$，解得": "$mv^{2}$，解得",
        "$t_{2}$$，": "$t_{2}$，",
        "$v_{n}$$_{+1}$": "$v_{n+1}$",
        "$r_{n}$∶r$_{n}$$_{+1}$=": "$r_{n}$∶r$_{n+1}$=",
        "$A$_{1}$$A$_{2}$$ 之间": "$A_{1}$A$_{2}$ 之间",
    }
    for source, expected in cases.items():
        assert repair_inline_math_delimiters(source) == expected


def test_keeps_valid_display_and_adjacent_inline_math():
    for source in ("$$x$$", "$a$$b$", "$a$ and $b$", "价格为 $5 元"):
        assert repair_inline_math_delimiters(source) == source
