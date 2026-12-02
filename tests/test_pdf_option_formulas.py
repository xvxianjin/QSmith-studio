"""选项级公式回归：Golden 选项不得被重排、丢字或被希腊字母混淆改写。

这里用合成的原生 PDF 页面复现 AP 选择题的五选项排版（A-E），覆盖：
叠层分式、上下标、Symbol 字体里的 ω、无横线的行内公式。模型回执由测试
桩给出，不访问真实服务。
"""
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from qsmith.ingestion.pdf import pdf_formula_review as review
from qsmith.ingestion.pdf import pdf_formula_structure as structure

PENDING = "[公式待核对]"

# Golden 数据：题目真实选项，不允许为了迁就 OCR 结果而修改。
GOLDEN = {
    "10": {"A": r"\frac{Rg}{v^2}", "B": r"\frac{Mv^2}{R}", "C": r"\frac{v^2}{g}",
           "D": r"\frac{v^2}{Rg}", "E": r"\frac{v^2}{2Rg}"},
    "20": {"A": r"\frac{F\omega}{m}", "B": r"\frac{Fr}{I}", "C": r"\frac{\omega^2}{r}",
           "D": r"I\omega", "E": r"\omega r"},
}

SUPERSCRIPT = ("2", "helv", 8, -6)


def emit(page, x, y, pieces):
    for text, font, size, rise in pieces:
        page.insert_text((x, y + rise), text, fontname=font, fontsize=size)
        x += fitz.get_text_length(text, fontname=font, fontsize=size)
    return x


def fraction(page, x, y, numerator, denominator):
    """画一个分子在上、分母在下、横线居中的叠层分式。"""
    top = emit(page, x, y - 11, numerator)
    bottom = emit(page, x, y + 9, denominator)
    width = max(top, bottom) - x
    page.draw_line(fitz.Point(x - 1, y - 1), fitz.Point(x + width + 1, y - 1),
                   color=(0, 0, 0), width=0.8)
    return x + width


def option_page(document, question: str, prompt: str, spots, items):
    page = document.new_page(width=560, height=600)
    page.insert_text((40, 60), prompt, fontsize=11)
    for (x, letter), item in zip(spots, items):
        page.insert_text((x - 26, 110), f"({letter})", fontsize=11)
        if item is None:
            continue
        numerator, denominator = item
        fraction(page, x, 110, numerator, denominator)
    return page


def build_option_pdf(path: Path) -> None:
    """两页：Q10 五个叠层分式，Q20 含 Symbol 字体 ω 的五个选项。"""
    with fitz.open() as document:
        spots = ((68, "A"), (158, "B"), (248, "C"), (338, "D"), (428, "E"))
        option_page(document, "10", "10. A car rounds a flat curve of radius R at speed v.",
                    spots, (
                        ([("R", "tiit", 11, 0), ("g", "tiit", 11, 0)],
                         [("v", "tiit", 11, 0), SUPERSCRIPT]),
                        ([("M", "tiit", 11, 0), ("v", "tiit", 11, 0), SUPERSCRIPT],
                         [("R", "tiit", 11, 0)]),
                        ([("v", "tiit", 11, 0), SUPERSCRIPT], [("g", "tiit", 11, 0)]),
                        ([("v", "tiit", 11, 0), SUPERSCRIPT],
                         [("R", "tiit", 11, 0), ("g", "tiit", 11, 0)]),
                        ([("v", "tiit", 11, 0), SUPERSCRIPT],
                         [("2", "helv", 11, 0), ("R", "tiit", 11, 0), ("g", "tiit", 11, 0)]),
                    ))
        page = document.new_page(width=560, height=600)
        page.insert_text((40, 60), "20. A wheel of moment of inertia I is acted on by a force.",
                         fontsize=11)
        for x, letter in ((40, "A"), (130, "B"), (220, "C"), (310, "D"), (400, "E")):
            page.insert_text((x, 110), f"({letter})", fontsize=11)
        fraction(page, 68, 110, [("F", "tiit", 11, 0), ("w", "symb", 11, 0)],
                 [("m", "tiit", 11, 0)])
        fraction(page, 158, 110, [("F", "tiit", 11, 0), ("r", "tiit", 11, 0)],
                 [("I", "tiit", 11, 0)])
        fraction(page, 248, 110, [("w", "symb", 11, 0), SUPERSCRIPT],
                 [("r", "tiit", 11, 0)])
        emit(page, 338, 110, [("I", "tiit", 11, 0), ("w", "symb", 11, 0)])
        emit(page, 428, 110, [("w", "symb", 11, 0), ("r", "tiit", 11, 0)])
        document.save(path)


PAGE_TEXTS = [
    "<!-- MATHBANK_PDF_PAGE:1 -->\n"
    "10. A car rounds a flat curve of radius R at speed v.\n"
    "(A) Rgv2\n(B) Mv2R\n(C) v2g\n(D) v2Rg\n(E) v22Rg",
    "<!-- MATHBANK_PDF_PAGE:2 -->\n"
    "20. A wheel of moment of inertia I is acted on by a force.\n"
    "(A) Fwm\n(B) FrI\n(C) w2r\n(D) Iw\n(E) wr",
]


def provider():
    return SimpleNamespace(
        api_key="test-key",
        chat_completions_url="https://example.invalid/v1/chat/completions",
        supports_image_input=True,
        model_name="test-model",
    )


def render_pages(tmp_path: Path, pdf_path: Path) -> list[str]:
    images = []
    with fitz.open(pdf_path) as document:
        for index, page in enumerate(document):
            target = tmp_path / f"page{index}.png"
            page.get_pixmap(dpi=150).save(target)
            images.append(str(target))
    return images


def blocks_by_question(pdf_path: Path) -> dict[str, dict[str, dict]]:
    page_questions = {"10": 0, "20": 1}
    found = {}
    with fitz.open(pdf_path) as document:
        for question, index in page_questions.items():
            blocks = review.detect_formula_blocks(document[index], page_index=index)
            found[question] = {block["option"]: block for block in blocks}
    return found


def test_every_golden_option_is_detected_as_its_own_block(tmp_path):
    pdf_path = tmp_path / "options.pdf"
    build_option_pdf(pdf_path)
    found = blocks_by_question(pdf_path)
    for question, options in GOLDEN.items():
        assert set(found[question]) == set(options), question
        assert len(found[question]) == 5
        for letter, latex in options.items():
            block = found[question][letter]
            assert block["question_number"] == int(question)
            ok, reason, status = structure.validate_structure(latex, block)
            assert (ok, status) == (True, structure.VERIFIED), (question, letter, reason)


def test_native_review_writes_each_golden_option_back(tmp_path, monkeypatch):
    pdf_path = tmp_path / "options.pdf"
    build_option_pdf(pdf_path)
    images = render_pages(tmp_path, pdf_path)

    def fake_request(image_path, items, **_kwargs):
        number = "10" if Path(image_path).stem.endswith("0") else "20"
        return {item["id"]: GOLDEN[number][item["option"]] for item in items}

    monkeypatch.setattr(review, "request_formula_blocks", fake_request)
    result = review.refine_pdf_formulas(
        pdf_path.read_bytes(), PAGE_TEXTS, images, [0, 1], provider=provider())

    for index, text in enumerate(result["page_texts"]):
        number = "10" if index == 0 else "20"
        for letter, latex in GOLDEN[number].items():
            assert f"({letter}) ${latex}$" in text, (number, letter)
        assert PENDING not in text
    report = result["diagnostics"]
    assert report["accepted"] == report["matched"] == 10
    assert report["rejected"] == 0


def test_reordered_fraction_is_repaired_and_other_errors_are_rejected(tmp_path, monkeypatch):
    """Q10A 上下颠倒由证据纠正；Q10D 分母丢 g、Q10E 的 2 跑到分子、Q20 的 ω 写成 w 仍拒绝。"""
    pdf_path = tmp_path / "options.pdf"
    build_option_pdf(pdf_path)
    images = render_pages(tmp_path, pdf_path)
    wrong = {
        "10": {"A": r"\frac{v^2}{Rg}", "B": r"\frac{Mv^2}{R}", "C": r"\frac{v^2}{g}",
               "D": r"\frac{v^2}{R}", "E": r"\frac{2v^2}{Rg}"},
        "20": {"A": r"\frac{Fw}{m}", "B": r"\frac{Fr}{I}", "C": r"\frac{\omega^2}{r}",
               "D": r"I\omega", "E": r"\omega r"},
    }

    def fake_request(image_path, items, **_kwargs):
        number = "10" if Path(image_path).stem.endswith("0") else "20"
        return {item["id"]: wrong[number][item["option"]] for item in items}

    monkeypatch.setattr(review, "request_formula_blocks", fake_request)
    result = review.refine_pdf_formulas(
        pdf_path.read_bytes(), PAGE_TEXTS, images, [0, 1], provider=provider())

    # 上下颠倒由页面上横线两侧的字形直接纠正；其余错读不写进正文。
    first, second = result["page_texts"]
    assert r"\frac{Rg}{v^2}" in first
    for wrong_latex in (r"\frac{v^2}{Rg}", r"\frac{v^2}{R}", r"\frac{2v^2}{Rg}"):
        assert wrong_latex not in first
    assert r"\frac{Fw}{m}" not in second
    assert "v2Rg" in first and "v22Rg" in first
    assert "Fwm" in second
    assert result["diagnostics"]["rejected"] == 3
    repairs = result["diagnostics"]["repairs"]
    assert [item["repair"] for item in repairs] == ["fraction_swapped"]
    assert repairs[0]["latex"] == r"\frac{Rg}{v^2}"
    # 相邻选项的标记会合并，避免一行堆满提示；D、E 两条并成一处。
    assert first.count(PENDING) == 1
    assert second.count(PENDING) == 1


def test_single_line_option_row_keeps_each_slot_apart(tmp_path, monkeypatch):
    """五选一常排成一行；选项边界必须按标号切，不能整行并进 (A)。"""
    pdf_path = tmp_path / "options.pdf"
    build_option_pdf(pdf_path)
    images = render_pages(tmp_path, pdf_path)
    pages = [
        "<!-- MATHBANK_PDF_PAGE:1 -->\n"
        "10. A car rounds a flat curve of radius R at speed v.\n"
        "(A) Rgv2   (B) Mv2R   (C) v2g   (D) v2Rg   (E) v22Rg",
        "<!-- MATHBANK_PDF_PAGE:2 -->\n"
        "20. A wheel of moment of inertia I is acted on by a force.\n"
        "(A) Fwm  (B) FrI  (C) w2r  (D) Iw  (E) wr",
    ]

    def fake_request(image_path, items, **_kwargs):
        number = "10" if Path(image_path).stem.endswith("0") else "20"
        return {item["id"]: GOLDEN[number][item["option"]] for item in items}

    monkeypatch.setattr(review, "request_formula_blocks", fake_request)
    result = review.refine_pdf_formulas(
        pdf_path.read_bytes(), pages, images, [0, 1], provider=provider())

    first, second = result["page_texts"]
    for letter, latex in GOLDEN["10"].items():
        assert f"({letter}) ${latex}$" in first
    for letter, latex in GOLDEN["20"].items():
        assert f"({letter}) ${latex}$" in second
    assert result["diagnostics"]["accepted"] == 10


def option_block(alnum: str, *, numerator: str | None = None, denominator: str | None = None,
                 scripts: int = 0, radical: bool = False, rows: int = 1) -> dict:
    fractions = ([{"numerator": numerator, "denominator": denominator}]
                 if numerator is not None else [])
    evidence = structure.build_evidence(
        kind="glyph", rows=rows, glyphs=len(alnum), fraction_bar=bool(fractions),
        scripts=scripts, fractions=fractions)
    text = ("√" if radical else "") + alnum
    return {"alnum": alnum, "text": text, "kind": "glyph", "evidence": evidence}


@pytest.mark.parametrize("question, letter, wrong, expected, status_expected", [
    # Q10：分子分母互换、分母少 g、系数 2 换边。
    ("10", "A", r"\frac{v^2}{Rg}", "fraction_numerator_changed", structure.REJECTED),
    ("10", "D", r"\frac{v^2}{R}", "fraction_denominator_changed", structure.REJECTED),
    ("10", "E", r"\frac{2v^2}{Rg}", "fraction_numerator_changed", structure.REJECTED),
    # Q21：B 多出分母 2（页面没有横线，整块被当作非公式丢弃）、C/D 丢上标。
    ("21", "B", r"\frac{I\omega^2}{2}", "fraction_without_visual_evidence",
     structure.NOT_FORMULA),
    ("21", "C", r"\omega r", "missing_script", structure.REJECTED),
    ("21", "D", r"Fr", "missing_script", structure.REJECTED),
    # Q29：C/D 系数互换、E 丢根号。
    ("29", "B", r"\frac{2mg}{k}", "fraction_numerator_changed", structure.REJECTED),
    ("29", "C", r"\frac{2mg\sin\theta}{k}", "fraction_numerator_changed", structure.REJECTED),
    ("29", "D", r"\frac{mg\sin\theta}{k}", "fraction_numerator_changed", structure.REJECTED),
    ("29", "E", r"\frac{mg\sin\theta}{k}", "missing_radical", structure.REJECTED),
])
def test_reported_option_errors_are_rejected(question, letter, wrong, expected, status_expected):
    blocks = {
        ("10", "A"): option_block("Rgv2", numerator="Rg", denominator="v2", scripts=1, rows=2),
        ("10", "D"): option_block("v2Rg", numerator="v2", denominator="Rg", scripts=1, rows=2),
        ("10", "E"): option_block("v22Rg", numerator="v2", denominator="2Rg", scripts=1, rows=2),
        ("21", "B"): option_block("Iw2", scripts=1),
        ("21", "C"): option_block("w2r", scripts=1),
        ("21", "D"): option_block("Fr2", scripts=1),
        ("29", "B"): option_block("mgk", numerator="mg", denominator="k", rows=2),
        ("29", "C"): option_block("mgsink", numerator="mgsin\u03b8", denominator="k", rows=2),
        ("29", "D"): option_block("2mgsink", numerator="2mgsin\u03b8", denominator="k", rows=2),
        ("29", "E"): option_block("mgsink", numerator="mgsin\u03b8", denominator="k",
                                  radical=True, rows=2),
    }
    ok, reason, status = structure.validate_structure(wrong, blocks[(question, letter)])
    assert ok is False, (question, letter)
    assert reason == expected, (question, letter, reason)
    assert status == status_expected


@pytest.mark.parametrize("printed, reply, reason", [
    ("0", "o", "missing_numeric"),
    ("O", "0", "missing_glyph"),
    ("I", "l", "missing_glyph"),
    ("l", "I", "missing_glyph"),
    ("\u03bd", "v", "missing_glyph"),
    ("\u03b8", "0", "missing_glyph"),
    ("\u03c9", "w", "missing_glyph"),
])
def test_ascii_greek_confusables_are_never_silently_swapped(printed, reply, reason):
    """0/o、O/0、I/l、v/ν、θ/0、ω/w 这类同形字必须拦下，不能按字形相近放过。"""
    block = {"text": printed, "alnum": printed, "strict_glyphs": True}
    ok, got = review.validate_formula_latex(reply, block)
    assert ok is False and got == reason, (printed, reply, got)


@pytest.mark.parametrize("printed, reply", [
    ("0", "0"), ("O", "O"), ("I", "I"), ("\u03c9", r"\omega"), ("\u03b8", r"\theta"),
])
def test_correct_confusable_reading_is_still_accepted(printed, reply):
    block = {"text": printed, "alnum": printed, "strict_glyphs": True}
    assert review.validate_formula_latex(reply, block) == (True, "")


@pytest.mark.parametrize("question, letter", [
    ("21", "A"), ("21", "B"), ("21", "C"), ("21", "D"), ("21", "E"),
    ("29", "A"), ("29", "B"), ("29", "C"), ("29", "D"), ("29", "E"),
])
def test_golden_options_accept_their_own_geometry(question, letter):
    """Golden 回执必须能通过同一套结构校验，避免修好误报又拦下正确结果。"""
    golden = {
        **{("21", k): v for k, v in {
            "A": r"Fr", "B": r"I\omega^2", "C": r"\omega^2 r", "D": r"Fr^2",
            "E": r"\frac{1}{2}I\omega^2"}.items()},
        **{("29", k): v for k, v in {
            "A": r"\frac{2mg}{k}", "B": r"\frac{mg}{k}", "C": r"\frac{mg\sin\theta}{k}",
            "D": r"\frac{2mg\sin\theta}{k}", "E": r"\sqrt{\frac{mg\sin\theta}{k}}"}.items()},
    }
    blocks = {
        ("21", "A"): option_block("Fr"),
        ("21", "B"): option_block("Iw2", scripts=1),
        ("21", "C"): option_block("w2r", scripts=1),
        ("21", "D"): option_block("Fr2", scripts=1),
        ("21", "E"): option_block("12I2", numerator="1", denominator="2", scripts=1, rows=2),
        ("29", "A"): option_block("2mgk", numerator="2mg", denominator="k", rows=2),
        ("29", "B"): option_block("mgk", numerator="mg", denominator="k", rows=2),
        ("29", "C"): option_block("mgsink", numerator="mgsin\u03b8", denominator="k", rows=2),
        ("29", "D"): option_block("2mgsink", numerator="2mgsin\u03b8", denominator="k", rows=2),
        ("29", "E"): option_block("mgsink", numerator="mgsin\u03b8", denominator="k",
                                  radical=True, rows=2),
    }
    ok, reason, status = structure.validate_structure(golden[(question, letter)],
                                                      blocks[(question, letter)])
    assert (ok, status) == (True, structure.VERIFIED), (question, letter, reason)
