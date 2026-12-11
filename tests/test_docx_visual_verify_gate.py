# -*- coding: utf-8 -*-
"""视觉核验开启但渲染器缺失时，不得显示成“已核验”。"""

from qsmith.ingestion.word.docx_source_verify import verify_docx_source_suspicions


def test_requested_visual_verification_without_renderer_reports_visible_skip():
    source = "1. 求 $x+1$ 的值。\n\n2. 求 $y+1$ 的值。"
    questions = [
        {
            "content": "求 $x+1$ 的值。",
            "answer_markdown": "",
            "source_review": {
                "required": True,
                "reasons": ["题干文字或公式位置与原文未能完整对应，请对照原文核对。"],
            },
        }
    ]
    diagnostics = {
        "source_matches": [
            {
                "question_index": 0,
                "field": "content",
                "source_number": 1,
                "source_start": 0,
                "source_end": source.index("2."),
                "source_excerpt": source[:source.index("2.")],
            }
        ]
    }
    evidence = {
        "status": "unavailable",
        "notes": ["未找到本地LibreOffice，暂时无法取得原Word页面图像；请保留人工核对。"],
        "pages": [],
    }

    report = verify_docx_source_suspicions(
        questions,
        diagnostics,
        source,
        evidence,
    )

    assert report["status"] == "unavailable"
    assert report["calls"] == 0
    assert report["checked"] == 0
    assert report["visual_verification_performed"] is False
    assert report["verified"] is False
    assert "LibreOffice" in report["skipped_reason"]
    assert report["skipped"] == 1
