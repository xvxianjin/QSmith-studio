
import pymupdf as fitz

from qsmith.ingestion.pdf.pdf_fidelity import (
    clean_empty_fraction_wrappers, enforce_source_fields,
    normalize_tabular_choice_options, protect_choice_grids,
)
from qsmith.ingestion.pdf.pdf_inspector_helper import _has_math_formula_loss
from qsmith.ingestion.pdf.pdf_raster_guard import _clean_local_graph_frame


def test_nested_empty_fraction_unwraps_only_complete_operand():
    original = r'$\tan(\alpha+\beta)=\dfrac{\frac{2+3}{1-2\cdot3}}{}=-1$'
    expected = r'$\tan(\alpha+\beta)=\frac{2+3}{1-2\cdot3}=-1$'
    assert clean_empty_fraction_wrappers(original) == (expected, 1, 0)
    invalid = r'$\frac{x+1}{}$'
    assert clean_empty_fraction_wrappers(invalid) == (invalid, 0, 1)
    fenced = '~~~latex\n' + original + '\n~~~'
    assert clean_empty_fraction_wrappers(fenced) == (fenced, 0, 0)


def test_corrupt_option_table_with_floating_labels_uses_visual_route():
    document = '|1. A. B. C.|一、选择 下列关于|函数|\n|---|---|---|\n|D.|||\n||内容|'
    assert _has_math_formula_loss(document)
    assert not _has_math_formula_loss(document.replace('|D.|||', '|D.|22||'))


def test_original_inline_answer_and_its_distinct_solution_are_preserved():
    original = '4. 已知函数对其定义域内任意的实数满足以下条件。\n\n【答案】 1\n\n【解析】 分段结论不等于答案栏。\n\n【标注】解析法'
    edited = {'content': '已知函数对其定义域内任意的实数满足以下条件。', 'answer_markdown': '【答案】 分段结论'}
    assert enforce_source_fields([edited], original, {'pages': []})['answer_blocks_restored'] == 1
    assert edited['answer_markdown'] == '【答案】 1\n\n【解析】 分段结论不等于答案栏。'
    unrelated = {'content': '设两条直线相交，计算所夹的锐角。', 'answer_markdown': '保留旧值'}
    enforce_source_fields([unrelated], original, {'pages': []})
    assert unrelated['answer_markdown'] == '保留旧值'
    assert enforce_source_fields([edited, dict(edited)], original, {'pages': []})['answer_blocks_restored'] == 0


def test_stroked_table_stays_in_its_actual_option_if_splitter_omits_it():
    stem = '下列关于变量之间的关系符合函数定义的是'
    source = '1. ' + stem + '。\n' + r'\begin{choices}' + '\n' + r'\item 1 \item 2 \item 3 \item 错版表格' + '\n' + r'\end{choices}'
    layout = {'pages': [{'page_index': 0, 'figures': [], 'candidates': [1]}], 'page_texts': [source]}
    with fitz.open() as document:
        page = document.new_page(width=595, height=800)
        page.insert_text((30, 80), '1.', fontsize=12)
        page.insert_text((47, 80), stem, fontname='china-s', fontsize=12)
        page.insert_text((48, 180), 'D.', fontsize=12)
        for row in range(2):
            for col in range(3):
                x, y = 60 + 60 * col, 170 + 23 * row
                page.draw_rect((x, y, x+60, y+23), width=0.5)
        protect_choice_grids(layout, document, crop=lambda page, box, id: '/static/uploads/tmp/x.png',
                             check_cancelled=lambda: None)
    assert '![选项表格](/static/uploads/tmp/x.png)' in layout['page_texts'][0]
    assert layout['pages'][0]['figures'][0]['option'] == 'D'
    cards = [{'content': stem + '\nA.   1\nB.    2\nC.    3\nD.    错版表格'}]
    assert enforce_source_fields(cards, layout['page_texts'][0], layout)['choice_tables_restored'] == 1
    assert 'D.     ![选项表格]' in cards[0]['content'] or (
        cards[0]['content'].splitlines()[-1].startswith('D.') and '/static/uploads/tmp/x.png' in cards[0]['content'])
    assert 'C.    3' in cards[0]['content']


def test_final_column_pass_repeats_nothing_and_never_recrops_a_stroked_table():
    stem = '下列关于变量之间的关系符合函数定义的是'
    source = '1. ' + stem + '。\n' + r'\begin{choices}' + '\n' + r'\item 1 \item 2 \item 3 \item 错版表格' + '\n' + r'\end{choices}'
    layout = {'pages': [{'page_index': 0, 'figures': [], 'candidates': [1]}], 'page_texts': [source]}
    crop = lambda page, box, id: '/static/uploads/tmp/x.png'
    with fitz.open() as document:
        page = document.new_page(width=595, height=800)
        page.insert_text((30, 80), '1.', fontsize=12)
        page.insert_text((47, 80), stem, fontname='china-s', fontsize=12)
        page.insert_text((48, 180), 'D.', fontsize=12)
        for row in range(2):
            for col in range(3):
                x, y = 60 + 60 * col, 170 + 23 * row
                page.draw_rect((x, y, x+60, y+23), width=0.5)
        protect_choice_grids(layout, document, crop=crop, check_cancelled=lambda: None)
        first = layout['page_texts'][0]
        assert len(layout['pages'][0]['figures']) == 1
        # 公式复核后再跑一次列名还原：文本不变，也不会插入第二张裁图。
        protect_choice_grids(layout, document, crop=crop, check_cancelled=lambda: None,
                             columns_only=True)
    assert layout['page_texts'][0] == first
    assert len(layout['pages'][0]['figures']) == 1


def test_unique_scanned_graph_reframes_only_with_no_neighbor_content_loss():
    graph = {'bbox': (390, 195, 620, 274), 'labels': 5, 'core_bbox': (393, 200, 590, 272)}
    original = (370, 205, 600, 310)
    evidence = {'figures': [graph], 'large_components': 1,
                'text_rows': [(100, 288, 823, 302)], 'significant_components': [graph['core_bbox']]}
    assert _clean_local_graph_frame(evidence, original, allow_relocation=False) == graph
    evidence['significant_components'].append((450, 285, 500, 310))
    assert _clean_local_graph_frame(evidence, original, allow_relocation=False) is None


def test_number_only_page_requires_ink_free_body_outside_owned_footer():
    from qsmith.ingestion.pdf.pdf_blank_pages import is_confirmed_number_only_page

    with fitz.open() as document:
        page = document.new_page(width=595, height=800)
        page.draw_rect((0, 0, 595, 25), color=None, fill=(.91, .95, .99))
        page.insert_text((294, 780), "1", fontsize=12)
        assert is_confirmed_number_only_page(page)
        page.draw_line((25, 460), (65, 460), color=(.95, .95, .95))
        assert not is_confirmed_number_only_page(page)


def test_right_axis_unit_keeps_adjacent_glyph_but_not_prose_below():
    from qsmith.ingestion.pdf.pdf_raster_guard import _right_label_continuation

    core = (360, 260, 542, 354)
    near = [(551, 316, 567, 331)]
    continuation = (568, 317, 582, 331)
    unrelated = (568, 370, 589, 390)
    assert _right_label_continuation(near, [*near, continuation, unrelated], core, 14) == [
        *near, continuation,
    ]


def test_proven_graph_unit_can_extend_the_side_without_consuming_prose():
    from qsmith.ingestion.pdf.pdf_raster_guard import _clean_local_graph_frame

    graph = {"bbox": (389, 194, 635, 274), "labels": 6, "core_bbox": (391, 200, 589, 272)}
    old = (393, 206, 598, 313)
    evidence = {"figures": [graph], "large_components": 1,
                "text_rows": [(104, 286, 823, 300)], "significant_components": [graph["core_bbox"]]}
    assert _clean_local_graph_frame(evidence, old, allow_relocation=False) == graph


def test_dropped_choice_set_is_restored_only_with_exact_unique_stem():
    stem = r"已知半径为 1，所求为 $x+\dfrac{1}{a_n}$"
    options = (
        r"\begin{choices}" "\n" r"\item $1$" "\n" r"\item $2$" "\n"
        r"\item $3$" "\n" r"\item $\dfrac{8\pi}{3}$" "\n" r"\end{choices}"
    )
    source = "7. " + stem + "\n" + options
    candidate = {"question_type": "single_choice", "content": stem.replace(r"\dfrac", r"\frac")}
    other = {"question_type": "single_choice", "content": candidate["content"].replace("半径为 1", "半径为 2")}
    report = enforce_source_fields([candidate, other], source, {"pages": []})
    assert report["choice_blocks_restored"] == 1 and candidate["content"].endswith(options)
    assert r"\begin{choices}" not in other["content"]
    # A second source stem with a different option set is ambiguous.
    duplicate = source + "\n\n" + "8. " + stem + "\n" + options.replace(r"\dfrac{8\pi}{3}", r"\dfrac{9\pi}{3}")
    candidate["content"] = stem
    assert not enforce_source_fields([candidate], duplicate, {"pages": []}).get("choice_blocks_restored")


def test_anchor_keeps_english_stems():
    from qsmith.ingestion.pdf import pdf_fidelity

    assert len(pdf_fidelity._anchor("4. The position x as a function of time")) >= 10
    assert pdf_fidelity._anchor("26. 如图，光滑水平面上").startswith("如图")


def test_same_stem_ignores_the_model_question_number():
    from qsmith.ingestion.pdf import pdf_fidelity

    stem = "4. The position $x$ as a function of time $t$ for an object"
    line = "The position x as a function of time t for an object"
    assert pdf_fidelity._same_stem(line, stem)
    assert not pdf_fidelity._same_stem(line, "A block slides down a rough ramp")


def test_labeled_option_uses_plain_values():
    from qsmith.ingestion.pdf import pdf_fidelity

    assert pdf_fidelity._labeled_option(
        ["Speed", "Direction of Motion"], ["Decreasing", "Positive"], "Decreasing Positive"
    ) == "Speed: Decreasing; Direction of Motion: Positive"


def test_labeled_option_splits_existing_latex():
    from qsmith.ingestion.pdf import pdf_fidelity

    assert pdf_fidelity._labeled_option(
        ["Tension in I", "Tension in II"], ["9", "9"],
        r"$\frac{3}{4}Mg$ \quad $\frac{1}{4}Mg$",
    ) == r"Tension in I: $\frac{3}{4}Mg$; Tension in II: $\frac{1}{4}Mg$"


def test_labeled_option_refuses_to_guess():
    from qsmith.ingestion.pdf import pdf_fidelity

    assert pdf_fidelity._labeled_option(["A", "B"], None, "7") is None


def test_labeled_option_splits_inline_column_pairs():
    from qsmith.ingestion.pdf import pdf_fidelity

    assert pdf_fidelity._labeled_option(
        ["Velocity", "Acceleration"], ["0", "0"], "$0$, $0$"
    ) == "Velocity: $0$; Acceleration: $0$"
    assert pdf_fidelity._labeled_option(
        ["Tension in I", "Tension in II"], ["75", "225"],
        r"$75\,\text{N}$ and $225\,\text{N}$",
    ) == r"Tension in I: $75\,\text{N}$; Tension in II: $225\,\text{N}$"
    # `\,` 是细间距，不是两列的分隔符。
    assert pdf_fidelity._labeled_option(
        ["Velocity", "Acceleration"], ["v", "a"],
        r"$v_0\cos\theta$, $9.8\,\mathrm{m/s^2}$",
    ) == r"Velocity: $v_0\cos\theta$; Acceleration: $9.8\,\mathrm{m/s^2}$"


def test_labeled_option_closes_one_math_span_split_by_quad():
    from qsmith.ingestion.pdf import pdf_fidelity

    # 单个 $...$ 里有 \quad 时，分列后要把各自的行内定界符补回来。
    assert pdf_fidelity._labeled_option(
        ["Velocity", "Acceleration"], ["0", "0"], r"$0\quad 0$"
    ) == "Velocity: $0$; Acceleration: $0$"
    # \quad 只是间距，格子本身仍是纯文字，可回退到页面取值。
    assert pdf_fidelity._labeled_option(
        ["Speed", "Direction of Motion"], ["Decreasing", "Positive"],
        r"Decreasing \quad Positive",
    ) == "Speed: Decreasing; Direction of Motion: Positive"


def test_parenthesized_options_are_patched_by_column_values():
    from qsmith.ingestion.pdf import pdf_fidelity

    stem = "A horizontal uniform plank is supported by ropes I and II"
    text = (stem + " at points P and Q.\n"
            "(A) 75 N 225 N\n(B) 100 N 200 N\n(C) 112.5 N 112.5 N\n"
            "(D) 112.5 N 187.5 N\n(E) 150 N 300 N")
    items = [{"question_number": 12, "stem": stem, "option": letter,
              "top": 149.2 + index * 15, "line_height": 11.0,
              "spans": [(105, 110), (177, 182)], "label_right": 80.6,
              "column_right": 300.0, "values": values,
              "headers": ["Tension in I", "Tension in II"]}
             for index, (letter, values) in enumerate(zip("ABCDE", [
                 ["75 N", "225 N"], ["100 N", "200 N"], ["112.5 N", "112.5 N"],
                 ["112.5 N", "187.5 N"], ["150 N", "300 N"]]))]
    layout = {"pages": [{"page_index": 0, "figures": [], "candidates": []}],
              "page_texts": [text]}
    original = {name: getattr(pdf_fidelity, name) for name in ("find_choice_grids", "find_column_choices")}
    pdf_fidelity.find_choice_grids = lambda page: []
    pdf_fidelity.find_column_choices = lambda page: items
    try:
        with fitz.open() as document:
            document.new_page(width=595, height=800)
            pdf_fidelity.protect_choice_grids(
                layout, document, crop=lambda *args: "/static/uploads/tmp/x.png",
                check_cancelled=lambda: None)
    finally:
        for name, value in original.items():
            setattr(pdf_fidelity, name, value)
    result = layout["page_texts"][0]
    assert "(E) Tension in I: 150 N; Tension in II: 300 N" in result
    assert result.count("Tension in I:") == 5


def test_tabular_column_cells_are_split_by_their_own_preamble():
    from qsmith.ingestion.pdf import pdf_fidelity

    # 视觉转译会把整张两列表格抄成 tabular；列定义里的 @{} 不能混进格子。
    assert pdf_fidelity._labeled_option(
        ["Velocity", "Acceleration"], ["0", "0"],
        r"\begin{tabular}[t]{@{}cc@{}} $v_0\cos\theta$ & $0$ \end{tabular}",
    ) == r"Velocity: $v_0\cos\theta$; Acceleration: $0$"
    assert pdf_fidelity._labeled_option(
        ["Speed", "Direction of Motion"], None,
        r"\begin{tabular}[t]{@{}ll@{}}Decreasing & Positive\end{tabular}",
    ) == "Speed: Decreasing; Direction of Motion: Positive"
    # 列定义里的 \hspace 会再套一层花括号，不能把内层括号当成列定义结尾。
    assert pdf_fidelity._labeled_option(
        ["Velocity", "Acceleration"], None,
        r"\begin{tabular}[t]{@{}c@{\hspace{2em}}c@{}} $v_0\cos\theta$ & $0$ \end{tabular}",
    ) == r"Velocity: $v_0\cos\theta$; Acceleration: $0$"


def _indented_option_table_page(document):
    page = document.new_page(width=612, height=792)
    page.insert_text(
        (58, 120),
        "22. Which of the following best describes the frictional forces exerted on the box "
        "and on the floor while the box is sliding?",
        fontsize=11,
    )
    page.insert_text((178, 190), "Box", fontsize=11)
    page.insert_text((300, 190), "Floor", fontsize=11)
    rows = [
        ("None", "None"),
        ("To the right", "To the right"),
        ("To the right", "To the left"),
        ("To the left", "None"),
        ("To the left", "To the right"),
    ]
    for index, (box, floor) in enumerate(rows):
        y = 210 + index * 16
        page.insert_text((150, y), f"({chr(ord('A') + index)})", fontsize=11)
        page.insert_text((178, y), box, fontsize=11)
        page.insert_text((300, y), floor, fontsize=11)
    return page


def test_indented_option_columns_are_owned_by_the_question():
    from qsmith.ingestion.pdf import pdf_fidelity

    with fitz.open() as document:
        _indented_option_table_page(document)
        found = pdf_fidelity.find_column_choices(document[0])
    assert [(item["question_number"], item["option"], item["headers"])
            for item in found] == [
        (22, "A", ["Box", "Floor"]),
        (22, "B", ["Box", "Floor"]),
        (22, "C", ["Box", "Floor"]),
        (22, "D", ["Box", "Floor"]),
        (22, "E", ["Box", "Floor"]),
    ]


def test_indented_option_columns_replace_tabular_choices():
    source_rows = [
        ("None", "None"),
        ("To the right", "To the right"),
        ("To the right", "To the left"),
        ("To the left", "None"),
        ("To the left", "To the right"),
    ]
    choices = "\n".join(
        rf"\item \begin{{tabular}}{{ll}}{box} & {floor}\end{{tabular}}"
        for box, floor in source_rows
    )
    source = (
        "22. Which of the following best describes the frictional forces exerted on the box "
        "and on the floor while the box is sliding?\n\n"
        "\\begin{choices}\n" + choices + "\n\\end{choices}"
    )
    layout = {
        "pages": [{"page_index": 0, "figures": [], "candidates": []}],
        "page_texts": [source],
    }
    with fitz.open() as document:
        _indented_option_table_page(document)
        protect_choice_grids(
            layout, document,
            crop=lambda *args: "/static/uploads/tmp/x.png",
            check_cancelled=lambda: None,
        )
    result = layout["page_texts"][0]
    assert "Box: None; Floor: None" in result
    assert "Box: To the right; Floor: To the left" in result
    assert result.count("Box:") == 5
    assert "\\begin{tabular}" not in result


def test_tabular_choices_are_normalized_from_the_column_headers():
    rows = [
        ("None", "None"),
        ("To the right", "To the right"),
        ("To the right", "To the left"),
        ("To the left", "None"),
        ("To the left", "To the right"),
    ]
    choices = "\n".join(
        rf"\item \begin{{tabular}}{{ll}}{box} & {floor}\end{{tabular}}"
        for box, floor in rows
    )
    question = {"content": (
        "Which of the following best describes the frictional forces?\n\n"
        "\\begin{tabular}{ll}\n\\underline{Box} & \\underline{Floor}\n\\end{tabular}\n\n"
        "\\begin{choices}\n" + choices + "\n\\end{choices}"
    )}
    assert normalize_tabular_choice_options([question]) == {"normalized": 1}
    assert "\\begin{tabular}" not in question["content"]
    assert "Box: None; Floor: None" in question["content"]
    assert "Box: To the left; Floor: To the right" in question["content"]
    assert normalize_tabular_choice_options([question]) == {"normalized": 0}


def test_centered_column_header_block_is_removed_with_its_environment():
    from qsmith.ingestion.pdf import pdf_fidelity

    choices = "\\begin{choices}\n" + "\n".join(
        r"\item Velocity: $0$; Acceleration: $0$" for _ in range(5)) + "\n\\end{choices}"
    titled = ("28. A ball is kicked from the ground.\n\n\\begin{center}\n"
              "\\begin{tabular}{@{}c@{\\hspace{2em}}c@{}}\n"
              "\\underline{Velocity} & \\underline{Acceleration}\n"
              "\\end{tabular}\n\\end{center}\n\n" + choices)
    span = pdf_fidelity._column_header_span(titled, ["Velocity", "Acceleration"])
    assert span and titled[span[0]:span[1]].startswith("\\begin{center}")
    assert titled[span[1]:].startswith("\\begin{choices}")
    stripped = titled[:span[0]] + titled[span[1]:]
    assert "tabular" not in stripped and "center" not in stripped


def test_centered_plain_header_line_is_removed_with_its_environment():
    from qsmith.ingestion.pdf import pdf_fidelity

    choices = "\\begin{choices}\n" + "\n".join(
        r"\item Speed: Increasing; Direction of Motion: Positive" for _ in range(5)) + "\n\\end{choices}"
    titled = ("4. The position $x$ as a function of time.\n\n"
              "\\begin{center}\\underline{Speed}\\qquad\\underline{Direction of Motion}\\end{center}\n\n"
              + choices)
    span = pdf_fidelity._column_header_span(titled, ["Speed", "Direction of Motion"])
    assert span and titled[span[0]:span[1]].startswith("\\begin{center}")
    assert titled[span[1]:].startswith("\\begin{choices}")
    stripped = titled[:span[0]] + titled[span[1]:]
    assert "underline" not in stripped and "center" not in stripped


def test_column_header_row_is_dropped_once_each_option_names_its_column():
    from qsmith.ingestion.pdf import pdf_fidelity

    choices = ("\\begin{choices}\n" + "\n".join(
        r"\item Speed: %s; Direction of Motion: %s" % pair
        for pair in [("Decreasing", "Positive"), ("Increasing", "Positive"),
                     ("Constant", "Positive"), ("Decreasing", "Negative"),
                     ("Increasing", "Negative")]) + "\n\\end{choices}")
    tabular = ("4. The position $x$ as a function of time.\n\n"
               "\\begin{tabular}{ll}\n\\underline{Speed} & \\underline{Direction of Motion}\n"
               "\\end{tabular}\n" + choices)
    span = pdf_fidelity._column_header_span(tabular, ["Speed", "Direction of Motion"])
    assert span and "tabular" in tabular[span[0]:span[1]]
    heading = tabular.replace(
        "\\begin{tabular}{ll}\n\\underline{Speed} & \\underline{Direction of Motion}\n\\end{tabular}",
        "## Speed Direction of Motion")
    assert pdf_fidelity._column_header_span(heading, ["Speed", "Direction of Motion"])
    # 不同列名（另一题的标题）不能被当成这一题的重复标题删掉。
    assert pdf_fidelity._column_header_span(heading, ["Tension in I", "Tension in II"]) is None


def test_column_headers_do_not_reach_into_the_next_column():
    from qsmith.ingestion.pdf import pdf_fidelity

    words = [(93, 130.9, 131, 141.9, "Velocity"), (156, 130.9, 212, 141.9, "Acceleration"),
             (330, 130.9, 400, 141.9, "spring"), (410, 130.9, 470, 141.9, "constant")]
    headers = pdf_fidelity._column_headers(list(words), [(105, 110), (177, 182)],
                                           149.2, 11.0, left_edge=82.6, right_edge=320)
    assert headers == ["Velocity", "Acceleration"]


def test_unnumbered_transcript_still_gets_column_names():
    from qsmith.ingestion.pdf import pdf_fidelity

    items = [{"question_number": 28, "stem": "A ball is kicked from the ground",
              "option": letter, "top": 149.2 + index * 15, "line_height": 11.0,
              "spans": [(105, 110), (177, 182)], "label_right": 80.6,
              "column_right": 300.0, "values": ["0", "0"],
              "headers": ["Velocity", "Acceleration"]}
             for index, letter in enumerate("ABCDE")]
    text = ("A ball is kicked from the ground with an initial speed $v_0$.\n\n"
            "\\begin{choices}\n" + "\n".join(r"\item $0$, $0$" for _ in range(5))
            + "\n\\end{choices}")
    layout = {"pages": [{"page_index": 0, "figures": [], "candidates": []}],
              "page_texts": [text]}
    original = {name: getattr(pdf_fidelity, name) for name in ("find_choice_grids", "find_column_choices")}
    pdf_fidelity.find_choice_grids = lambda page: []
    pdf_fidelity.find_column_choices = lambda page: items
    try:
        with fitz.open() as document:
            document.new_page(width=595, height=800)
            pdf_fidelity.protect_choice_grids(
                layout, document, crop=lambda *args: "/static/uploads/tmp/x.png",
                check_cancelled=lambda: None)
    finally:
        for name, value in original.items():
            setattr(pdf_fidelity, name, value)
    assert "Velocity: $0$; Acceleration: $0$" in layout["page_texts"][0]
    assert layout["page_texts"][0].count("Velocity: $0$") == 5


def test_spaced_column_header_and_choices_are_normalized():
    question = {"content": (
        "A $20\\text{ kg}$ box slides to the right on a horizontal floor.\n\n"
        "Which of the following best describes the frictional forces exerted "
        "on the box and on the floor while the box is sliding?\n\n"
        "\\textbf{Box} \\qquad \\textbf{Floor}\n\n"
        "\\begin{choices}\n"
        "\\item None \\qquad None\n"
        "\\item To the right \\qquad To the right\n"
        "\\item To the right \\qquad To the left\n"
        "\\item To the left \\qquad None\n"
        "\\item To the left \\qquad To the right\n"
        "\\end{choices}"
    )}
    assert normalize_tabular_choice_options([question]) == {"normalized": 1}
    assert "\\textbf{Box}" not in question["content"]
    assert "\\qquad" not in question["content"]
    assert "Box: None; Floor: None" in question["content"]
    assert "Box: To the right; Floor: To the right" in question["content"]
    assert "Box: To the left; Floor: To the right" in question["content"]
    assert normalize_tabular_choice_options([question]) == {"normalized": 0}


def test_centered_hspace_header_and_mixed_math_options_are_normalized_without_touching_stem_table():
    question = {"content": (
        "Experimental data:\n\n"
        "\\begin{tabular}{cc}Trial & Mass \\\\ 1 & 2\\end{tabular}\n\n"
        "Which row matches the motion?\n\n"
        "\\begin{center}\n"
        "**Velocity** \\hspace{2em} **Direction**\n"
        "\\end{center}\n\n"
        "\\begin{choices}\n"
        "\\item $0$ \\qquad None\n"
        "\\item $v_0\\cos\\theta$ \\qquad To the right\n"
        "\\item $v_0\\sin\\theta$ \\qquad To the left\n"
        "\\item $2v_0$ \\qquad To the right\n"
        "\\end{choices}"
    )}
    assert normalize_tabular_choice_options([question]) == {"normalized": 1}
    assert "\\begin{tabular}{cc}Trial & Mass \\\\ 1 & 2\\end{tabular}" in question["content"]
    assert "\\begin{center}" not in question["content"]
    assert "Velocity: $0$; Direction: None" in question["content"]
    assert "Velocity: $v_0\\cos\\theta$; Direction: To the right" in question["content"]
    assert normalize_tabular_choice_options([question]) == {"normalized": 0}


def test_ordinary_choices_are_not_mistaken_for_spaced_column_options():
    question = {"content": (
        "Which of the following is true?\n\n"
        "\\begin{choices}\n"
        "\\item $x = 1$\n"
        "\\item $x = 2$\n"
        "\\item $x = 3$\n"
        "\\item $x = 4$\n"
        "\\end{choices}"
    )}
    original = question["content"]
    assert normalize_tabular_choice_options([question]) == {"normalized": 0}
    assert question["content"] == original
