"""F01-F13：公式结构证据与安全回写。

所有用例都在本机生成合成 PDF，或直接构造原页几何证据，不请求真实模型。
"""

from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from qsmith.ingestion.pdf import pdf_formula_review as review
from qsmith.ingestion.pdf import pdf_formula_structure as structure


def provider(api_key="test-key"):
    return SimpleNamespace(
        api_key=api_key,
        chat_completions_url="https://example.invalid/v1/chat/completions" if api_key else "",
        supports_image_input=bool(api_key),
        model_name="test-model",
    )


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("qsmith.ingestion.pdf.pdf_vision_request.PDF_VISION_RETRY_DELAY_SECONDS", 0)

    def fail(*args, **kwargs):
        raise AssertionError("Tests must not contact a model")

    monkeypatch.setattr("requests.sessions.Session.request", fail)


def blank_pdf() -> bytes:
    with fitz.open() as document:
        document.new_page(width=400, height=400)
        return document.tobytes()


def evidence(**overrides):
    value = {"kind": "glyph", "rows": 1, "glyphs": 4, "fraction_bar": False, "scripts": 0}
    value.update(overrides)
    return value


def block_for(text, *, block_id="p1-m1", alnum="25d", before="", after="",
              strict=True, **overrides):
    return {"id": block_id, "kind": "glyph", "option": "",
            "bbox": [100.0, 100.0, 160.0, 112.0], "text": text, "alnum": alnum,
            "context_before": before, "context_after": after,
            "strict_glyphs": strict, "evidence": evidence(**overrides)}


def run_page(monkeypatch, text, blocks, answers, *, pdf=None):
    """Run one refinement pass with fixed detector output and fixed replies."""
    monkeypatch.setattr(review, "detect_formula_blocks", lambda page, **kw: [dict(b) for b in blocks])

    def fake_request(image_path, page_blocks, **kwargs):
        return {block["id"]: answers[block["id"]] for block in page_blocks
                if block["id"] in answers}

    monkeypatch.setattr(review, "request_formula_blocks", fake_request)
    return review.refine_pdf_formulas(
        pdf or blank_pdf(), [text], ["page0.png"], [0], provider=provider())


def build_native_line(path: Path) -> None:
    """单行原生公式：F 斜体、运算符符号字体、指数缩小并上移。"""
    with fitz.open() as document:
        page = document.new_page(width=420, height=300)
        page.insert_text((40, 80), "20. A force is given by ", fontsize=11)
        cursor = 40 + fitz.get_text_length("20. A force is given by ", fontsize=11)
        for piece, font in (("F", "tiit"), ("=", "symb"), ("-", "symb"), ("kx", "tiit")):
            page.insert_text((cursor, 80), piece, fontname=font, fontsize=11)
            cursor += fitz.get_text_length(piece, fontname=font, fontsize=11)
        page.insert_text((cursor, 74), "3", fontsize=8)
        document.save(path)


# ---------------------------------------------------------------- F01 分式横线


def test_f01_fraction_needs_a_bar_under_the_stack():
    rows = [
        [{"c": "1", "y": 96.0, "size": 11.0, "bbox": (64.0, 88.0, 70.0, 96.0)}],
        [{"c": "2", "y": 116.0, "size": 11.0, "bbox": (64.0, 108.0, 70.0, 116.0)}],
    ]
    assert review._fraction_bar_between(rows, [(62.0, 104.0, 78.0, 104.0)], 11.0) is True
    assert review._fraction_bar_between(rows, [], 11.0) is False
    # 横线只盖住一个角，不能算分式横线
    assert review._fraction_bar_between(rows, [(64.0, 104.0, 66.0, 104.0)], 11.0) is False
    # 横线不在两条基线之间（例如下划线、上划线）
    assert review._fraction_bar_between(rows, [(62.0, 120.0, 78.0, 120.0)], 11.0) is False
    assert review._fraction_bar_between(rows[:1], [(62.0, 104.0, 78.0, 104.0)], 11.0) is False

    ok, _reason, status = structure.validate_structure(
        r"\dfrac{1}{2}", block_for("12", alnum="12", fraction_bar=True, rows=2, strict=False))
    assert (ok, status) == (True, structure.VERIFIED)


def test_f01_detected_glyph_blocks_carry_page_geometry(tmp_path):
    pdf_path = tmp_path / "native.pdf"
    build_native_line(pdf_path)
    with fitz.open(pdf_path) as document:
        blocks = review.detect_formula_blocks(document[0], page_index=0)
    glyph = next(block for block in blocks if block["kind"] == "glyph")
    assert glyph["alnum"] == "3Fkx"
    # 上标单独占一条基线，但没有任何横线：这不是分式
    assert glyph["evidence"]["rows"] == 2
    assert glyph["evidence"]["scripts"] >= 1
    assert glyph["evidence"]["fraction_bar"] is False
    # 同一份几何证据既否定凭空的分式，也否定凭空的上标
    ok, reason, status = structure.validate_structure(r"\dfrac{25}{d}", glyph, "25d")
    assert (ok, reason, status) == (False, "fraction_without_visual_evidence", structure.NOT_FORMULA)
    ok, reason, _status = structure.validate_structure("3F=-kx", glyph, "3Fkx")
    assert (ok, reason) == (False, "missing_script")


# -------------------------------------------------------------- F02 换行误判


def test_f02_wrapped_prose_never_becomes_a_fraction():
    block = block_for("the kinetic energy of the block",
                      alnum="thekineticenergyoftheblock", rows=2, strict=False)
    ok, reason, status = structure.validate_structure(
        r"\frac{\text{kinetic energy}}{\text{of the block}}", block)
    assert (ok, reason, status) == (False, "fraction_prose_operands", structure.REJECTED)
    ok, reason, _status = structure.validate_structure(r"\frac{d}{t}", block)
    assert (ok, reason) == (False, "fraction_without_visual_evidence")


def test_f02_two_line_candidate_is_rejected_not_rewritten(monkeypatch):
    page = "The kinetic energy of the block is d25 and the speed is 3."
    result = run_page(monkeypatch, page,
                      [block_for("25d", alnum="25d", rows=2)],
                      {"p1-m1": r"\dfrac{25}{d}"})
    text = result["page_texts"][0]
    assert "d25" in text and "the speed is 3" in text
    assert r"\frac" not in text
    assert text.count("[公式待核对]") == 1
    report = result["diagnostics"]
    assert report["rejected"] == 1
    assert report["rejected_reasons"][0]["status"] == structure.REJECTED
    assert report["rejected_reasons"][0]["evidence"]["rows"] == 2


# ------------------------------------------------------------ F03 题号进分式


def test_f03_question_number_is_never_a_numerator(monkeypatch):
    # 原页这一行的公式字形已被文本层丢弃，剩余行文只隔一个空格。
    page = ("25. The kinetic energy of the block is determined by the speed "
            "when is the distance.")
    result = run_page(monkeypatch, page,
                      [block_for("25d", alnum="25d", before="when", after="is the distance")],
                      {"p1-m1": r"\dfrac{25}{d}"})
    text = result["page_texts"][0]
    assert text == page
    assert r"\frac" not in text and r"\dfrac" not in text
    assert "[公式待核对]" not in text
    report = result["diagnostics"]
    assert report["not_formula"] == 1
    assert report["status_counts"] == {structure.NOT_FORMULA: 1}
    assert report["not_formula_blocks"][0]["reason"] == "fraction_without_visual_evidence"


def test_f03_question_number_run_is_recognised_by_geometry():
    glyphs = [
        {"c": "2", "x": 40.0, "y": 100.0, "size": 11.0, "bbox": (40.0, 92.0, 45.5, 100.0)},
        {"c": "5", "x": 45.5, "y": 100.0, "size": 11.0, "bbox": (45.5, 92.0, 51.0, 100.0)},
        {"c": ".", "x": 51.0, "y": 100.0, "size": 11.0, "bbox": (51.0, 92.0, 54.0, 100.0)},
        {"c": "T", "x": 57.0, "y": 100.0, "size": 11.0, "bbox": (57.0, 92.0, 63.6, 100.0)},
    ]
    run = glyphs[:2]
    assert review._question_marker_run(run, glyphs, 11.0) is True
    # 同样的两个数字，后面没有 ". 字母" 时不是题号
    assert review._question_marker_run(run, glyphs[:2], 11.0) is False


# ------------------------------------------------------------ F04 上下标错位


def test_f04_missing_script_is_rejected():
    block = block_for("3Fkx", alnum="3Fkx", scripts=1)
    ok, reason, status = structure.validate_structure("3F=-kx", block, "3Fkx")
    assert (ok, reason, status) == (False, "missing_script", structure.REJECTED)
    ok, _reason, status = structure.validate_structure("3F=-kx^{3}", block, "3Fkx")
    assert (ok, status) == (True, structure.VERIFIED)


# -------------------------------------------------------------- F05 根号范围


def test_f05_radical_requires_visible_root_and_radicand():
    rooted = block_for("√x+1", alnum="x1", strict=False)
    ok, reason, _status = structure.validate_structure("x+1", rooted, "x1")
    assert (ok, reason) == (False, "missing_radical")
    ok, reason, _status = structure.validate_structure(r"\sqrt{}", rooted, "x1")
    assert (ok, reason) == (False, "radical_missing_radicand")
    ok, _reason, status = structure.validate_structure(r"\sqrt{x+1}", rooted, "x1")
    assert (ok, status) == (True, structure.VERIFIED)
    plain = block_for("x+1", alnum="x1", strict=False)
    ok, reason, _status = structure.validate_structure(r"\sqrt{x+1}", plain, "x1")
    assert (ok, reason) == (False, "radical_without_visual_evidence")
    # 纯矢量块没有字符可比，根号可能画成线条：不采用，但只算待核对
    vector = block_for("x+1", alnum="x1", strict=False, kind="vector", glyphs=0)
    vector["kind"] = "vector"
    ok, reason, status = structure.validate_structure(r"\sqrt{x+1}", vector, "x1")
    assert (ok, reason, status) == (
        False, "radical_without_visual_evidence", structure.UNCERTAIN)


# ------------------------------------------------------- F06 数字/符号完整性


def test_f06_digits_and_signs_must_survive():
    block = block_for("3Fkx", alnum="3Fkx")
    ok, reason, _status = structure.validate_structure("F=-kx^{2}", block, "Fkx2")
    assert (ok, reason) == (False, "missing_numeric")
    ok, reason, _status = structure.validate_structure("3F=-kx^{3}", block, "3Fkx12345")
    assert (ok, reason) == (False, "extra_numeric")
    minus = block_for("F=-kx", alnum="Fkx")
    ok, reason, _status = structure.validate_structure("F=kx", minus, "Fkx")
    assert (ok, reason) == (False, "missing_sign")
    ok, _reason, status = structure.validate_structure("F=-kx", minus, "Fkx")
    assert (ok, status) == (True, structure.VERIFIED)


# ------------------------------------------------------- F07 行文断词插入


def test_f07_insertion_never_splits_a_word():
    block = {"context_before": "when", "context_after": "", "kind": "glyph"}
    assert review._context_insertion_span("whenever the block is slow", block) is None
    fine = "the block moves when the force acts"
    span = review._context_insertion_span(fine, block)
    assert span is not None and span[0] == fine.index("when") + len("when")


def test_f07_mid_word_anchor_leaves_page_untouched(monkeypatch):
    page = "whenever the block is slow"
    result = run_page(monkeypatch, page,
                      [block_for("m", alnum="m", before="when")],
                      {"p1-m1": "m"})
    assert result["page_texts"][0] == page
    assert result["diagnostics"]["unmatched"] == 1


# ------------------------------------------------------- F08 同页多块不串位


def test_f08_two_blocks_on_one_line_keep_their_own_spans(monkeypatch):
    page = "20. A force is given by F=-kx and the mass is m=2 kg in total."
    blocks = [
        block_for("F=-kx", block_id="p1-m1", alnum="Fkx", before="given by ", after=" and the"),
        block_for("m=2", block_id="p1-m2", alnum="m2", before="the mass is ", after=" kg in"),
    ]
    result = run_page(monkeypatch, page, blocks,
                      {"p1-m1": "F=-kx", "p1-m2": "m=2"})
    text = result["page_texts"][0]
    assert text == "20. A force is given by $F=-kx$ and the mass is $m=2$ kg in total."
    assert result["diagnostics"]["accepted"] == 2
    assert result["diagnostics"]["status_counts"] == {structure.VERIFIED: 2}


# ------------------------------------------------------- F09 空回执与标记数


def test_f09_null_reply_keeps_text_and_adds_one_marker(monkeypatch):
    page = "A force is given by F = -kx3, where it is defined."
    result = run_page(monkeypatch, page,
                      [block_for("F=-kx3", alnum="3Fkx", before="given by", after=", where")],
                      {"p1-m1": None})
    text = result["page_texts"][0]
    assert "F = -kx3" in text
    assert text.count("[公式待核对]") == 1
    assert result["diagnostics"]["rejected"] == 1
    assert result["diagnostics"]["rejected_reasons"][0]["reason"] == "empty"


# ---------------------------------------------------------- F10 二次处理幂等


def test_f10_second_pass_does_not_corrupt_a_correct_formula(monkeypatch):
    page = "A force is given by F = -kx3, where it is defined."
    block = block_for("F=-kx3", alnum="3Fkx", before="given by", after=", where")
    first = run_page(monkeypatch, page, [block], {"p1-m1": "F=-kx^{3}"})
    assert first["page_texts"][0].count("$F=-kx^{3}$") == 1
    assert first["diagnostics"]["accepted"] == 1
    second = run_page(monkeypatch, first["page_texts"][0], [block], {"p1-m1": "F=-kx^{3}"})
    # 已带定界符的公式不会被再次包裹，也不会插入待核对标记
    assert second["page_texts"][0] == first["page_texts"][0]
    assert "[公式待核对]" not in second["page_texts"][0]


# --------------------------------------------------------- F11 回执协议校验


def test_f11_reply_must_cover_every_block_exactly_once():
    blocks = [{"id": "p1-m1"}, {"id": "p1-m2"}]
    with pytest.raises(ValueError):
        review._parse_formula_reply('{"blocks":[{"id":"p1-m9","latex":"x"}]}', blocks)
    with pytest.raises(ValueError):
        review._parse_formula_reply(
            '{"blocks":[{"id":"p1-m1","latex":"x"},{"id":"p1-m1","latex":"y"}]}', blocks)
    with pytest.raises(ValueError):
        review._parse_formula_reply('{"blocks":[{"id":"p1-m1","latex":"x"}]}', blocks)
    assert review._parse_formula_reply(
        '{"blocks":[{"id":"p1-m1","latex":"x"},{"id":"p1-m2","latex":null}]}', blocks
    ) == {"p1-m1": "x", "p1-m2": None}


# ------------------------------------------------------ F12 状态与报告字段


def test_f12_report_keeps_status_and_evidence(monkeypatch):
    page = "25. The kinetic energy is d25 when is the distance."
    result = run_page(
        monkeypatch, page,
        [block_for("25q", block_id="p1-m1", alnum="25q",
                   before="when", after="is the distance"),
         block_for("d25", block_id="p1-m2", alnum="d25", rows=2)],
        {"p1-m1": r"\dfrac{25}{q}", "p1-m2": r"\dfrac{d}{25}"})
    report = result["diagnostics"]
    assert report["status"] == "completed"
    assert report["not_formula"] == 1
    assert report["rejected"] == 1
    assert report["status_counts"] == {structure.NOT_FORMULA: 1, structure.REJECTED: 1}
    assert report["pages"][0]["not_formula"] == 1
    assert report["not_formula_blocks"][0]["page_number"] == 1
    assert report["not_formula_blocks"][0]["text"] == "25q"
    assert report["rejected_reasons"][0]["block_id"] == "p1-m2"
    assert report["rejected_reasons"][0]["evidence"]["rows"] == 2
    assert result["page_texts"][0].count("[公式待核对]") == 1


# ---------------------------------------------------- F13 无密钥与 OCR 页审计


def test_f13_unavailable_provider_does_not_touch_text():
    page = "A force is given by F = -kx3."
    result = review.refine_pdf_formulas(
        blank_pdf(), [page], ["page0.png"], [0], provider=provider(api_key=""))
    assert result["page_texts"] == [page]
    assert result["diagnostics"]["status"] == "unavailable"


def test_f13_ocr_page_audit_flags_impossible_fraction():
    page = "A block moves. $\\frac{when d is}{the block}$ and $x^{2}$ remain."
    audited = review.audit_ocr_formulas([page], [0], {0})
    text = audited["page_texts"][0]
    report = audited["diagnostics"]
    assert report["status"] == "completed"
    assert report["flagged"] == 1
    assert report["issues"][0]["reason"] == "fraction_prose_operands"
    assert text.count("[公式待核对]") == 1
    # 原文和公式都保留，只在公式后追加标记
    assert r"\frac{when d is}{the block}" in text
    assert text.endswith("and $x^{2}$ remain.")
    assert review.audit_ocr_formulas([page], [0], set())["diagnostics"]["status"] == "no_ocr_pages"


@pytest.mark.parametrize("value, swapped", [
    (r"\frac{v^2}{Rg}", r"\frac{Rg}{v^2}"),
    (r"\dfrac{F\omega}{m}", r"\dfrac{m}{F\omega}"),
    (r"\frac{a}{b}+c", r"\frac{b}{a}+c"),
    (r"\sqrt{\frac{a}{b}}", r"\sqrt{\frac{b}{a}}"),
])
def test_swap_fraction_operands_reverses_the_only_fraction(value, swapped):
    assert structure.swap_fraction_operands(value) == swapped


@pytest.mark.parametrize("value", [
    "v^2/Rg",
    r"\frac{a}{b}+\frac{c}{d}",
    r"\frac{a}{b",
])
def test_swap_fraction_operands_leaves_other_shapes_alone(value):
    assert structure.swap_fraction_operands(value) is None
