# -*- coding: utf-8 -*-
"""教师版 Word 区块、例题号和题号必须进入来源，正文不得重复题号。"""

import io
import re
import zipfile

from qsmith.ingestion.word.docx_helper import extract_docx_markdown
from qsmith.ingestion.word.word_structure import apply_teacher_structure
from qsmith.questions.content_locks import (
    _source_parts,
    lock_visible_math,
    reconcile_visible_math,
)


def _create_mock_docx(paragraphs) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""")
        paragraphs_xml = "".join(
            f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
        )
        archive.writestr("word/document.xml", f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>{paragraphs_xml}</w:body>
</w:document>""")
        archive.writestr("word/_rels/document.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>""")
    return buf.getvalue()


def _teacher_section_paragraphs():
    paragraphs = [
        "知识点一 牛顿第二定律的表达式",
        "例1 基础例题",
        "1. 第一题题干。",
        "2. 第二题题干。",
        "例2 变式例题",
        "3. 第三题题干。",
        "4. 第四题题干。",
        "知识点二 牛顿第二定律的简单应用",
        "例3 应用例题",
        "5. 第五题题干。",
        "6. 第六题题干。",
        "例4 综合例题",
        "7. 第七题题干。",
        "8. 第八题题干。",
        "即学即练",
        "9. 第九题题干。",
        "10. 第十题题干。",
        "变式训练",
        "11. 第十一题题干。",
        "12. 第十二题题干。",
        "专题强化1",
        "13. 第十三题题干。",
        "14. 第十四题题干。",
        "15. 第十五题题干。",
        "16. 第十六题题干。",
        "17. 第十七题题干。",
        "18. 第十八题题干。",
        "19. 第十九题题干。",
    ]
    return paragraphs


def _questions_from_source(source):
    _, locks = lock_visible_math(source, "sectionteach")
    parts = _source_parts(source, locks)
    questions = [
        {"content": part.text.strip(), "question_type": "detailed_answer"}
        for part in parts if part.field == "content"
    ]
    diagnostics = reconcile_visible_math(questions, locks, source)
    return questions, diagnostics


def test_teacher_sections_produce_distinct_sources_and_strip_body_numbers():
    docx = _create_mock_docx(_teacher_section_paragraphs())
    result = extract_docx_markdown(docx)
    assert result["success"] is True
    source = result["markdown"]

    questions, diagnostics = _questions_from_source(source)
    assert len(questions) == 19

    final = apply_teacher_structure(questions, source, diagnostics)

    assert len(final) == 19
    sources = [question["source"] for question in final]
    assert len(set(sources)) == 19
    assert all(re.search(r"知识点[一二]|专题强化\d+", source_label) for source_label in sources)
    assert all(re.search(r"例\d|即学即练|变式训练|专题强化", source_label) for source_label in sources)
    assert all(re.search(r"第\d+题", source_label) for source_label in sources)
    for question in final:
        assert not re.match(r"^\s*\d{1,3}[.．、]", question["content"])


def test_decimal_leading_text_is_not_treated_as_question_number():
    source = "知识点一 科学记数法\n\n3.0×10^6 N 的力使物体产生加速度。"
    final = apply_teacher_structure(
        [{"content": "3.0×10^6 N 的力使物体产生加速度。", "question_type": "detailed_answer"}],
        source,
        {},
    )

    assert final[0]["source_number"] is None
    assert "第3题" not in final[0]["source"]


def test_local_source_number_and_section_override_model_conflicts():
    source = "知识点一 牛顿第二定律\n\n1. 第一题题干求 $F=ma$。"
    _, locks = lock_visible_math(source, "conflict")
    parts = _source_parts(source, locks)
    part = next(item for item in parts if item.field == "content" and item.number == 1)
    question = {
        "content": "1. 第一题题干求 $F=ma$。",
        "source_number": 2,
        "section_path": "错误区块 > 例9",
        "question_type": "detailed_answer",
    }
    diagnostics = {
        "source_matches": [
            {
                "question_index": 0,
                "field": "content",
                "source_number": 1,
                "source_excerpt": part.text,
                "source_start": part.source_start,
                "source_end": part.source_end,
            }
        ]
    }

    final = apply_teacher_structure([question], source, diagnostics)

    assert final[0]["source_number"] == 1
    assert "错误区块" not in final[0]["section_path"]
    assert "错误区块" not in final[0]["source"]
    assert final[0]["content"].startswith("第一题题干")
    assert diagnostics["source_number_conflicts"][0]["model"] == 2
    assert diagnostics["source_number_conflicts"][0]["local"] == 1
    assert diagnostics["section_path_conflicts"][0]["model"] == "错误区块 > 例9"


def test_model_extra_section_labels_keep_same_number_sources_distinct():
    source = "知识点一 牛顿第二定律\n\n1. 第一组第一题。\n\n1. 第二组第一题。"
    questions = [
        {"content": "1. 第一组第一题。", "section_path": "知识点一 > 易错辨析",
         "question_type": "detailed_answer"},
        {"content": "1. 第二组第一题。", "section_path": "知识点一 > 即学即练",
         "question_type": "detailed_answer"},
    ]

    final = apply_teacher_structure(questions, source, {})

    assert len(final) == 2
    assert len({item["source"] for item in final}) == 2
    assert "易错辨析" in final[0]["source"]
    assert "即学即练" in final[1]["source"]
