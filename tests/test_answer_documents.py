from qsmith.ingestion.answer_documents import (
    apply_answer_records,
    extract_numbered_answers,
    validate_alignment_payload,
)


def test_numbered_answer_document_extracts_explicit_blocks():
    source = """# 参考答案

第 1 题
$A$，见解析。

2. **$x=2$**
  因此 $x+1=3$。

### 第 3 题：$4$
"""
    records, report = extract_numbered_answers(source)
    assert report["status"] == "numbered"
    assert [item["source_number"] for item in records] == [1, 2, 3]
    assert records[0]["answer_markdown"].startswith("$A$")
    assert "$x+1=3$" in records[1]["answer_markdown"]
    assert records[2]["answer_markdown"] == "$4$"


def test_compact_inline_answer_key_is_parsed():
    records, report = extract_numbered_answers("1. A 2. B 3. C")
    assert [item["source_number"] for item in records] == [1, 2, 3]
    assert [item["answer_markdown"] for item in records] == ["A", "B", "C"]
    assert report["status"] == "inline"
    assert report["inline_answers"] == 3


def test_prose_that_only_resembles_an_inline_key_is_not_guessed():
    records, report = extract_numbered_answers("1. A、B两物体受力，2. B物体运动")
    assert records == []
    assert report["ambiguous"] == [1]


def test_answer_tables_and_marked_headings_are_parsed_together():
    source = r"""
\begin{tabular}{|c|c|c|c|c|}
\hline
题号 & 1 & 2 & 3 & 4 \\
\hline
答案 & B & A & B & D \\
\hline
\end{tabular}

\begin{tabular}{|c|c|c|c|c|}
\hline
题号 & 5 & 6 & 7 & 8 \\
\hline
答案 & BC & BD & AC & AD \\
\hline
\end{tabular}

V13．（5分）
（1）红（1分）

14．（10分）
解：$x=2$。
"""
    records, report = extract_numbered_answers(source)
    assert [item["source_number"] for item in records] == [1, 2, 3, 4, 5, 6, 7, 8, 13, 14]
    assert records[0]["answer_markdown"] == "B"
    assert records[4]["answer_markdown"] == "BC"
    assert records[8]["source_number"] == 13
    assert "解：$x=2$。" in records[9]["answer_markdown"]
    assert report["status"] == "mixed"
    assert report["table_answers"] == 8


def test_choice_answer_ranges_are_expanded_without_changing_the_answer_text():
    records, report = extract_numbered_answers("选择题 1-4：B A B D")
    assert [item["source_number"] for item in records] == [1, 2, 3, 4]
    assert [item["answer_markdown"] for item in records] == ["B", "A", "B", "D"]
    assert report["status"] == "compact"
    assert report["range_answers"] == 4


def test_duplicate_numbers_are_not_guessed():
    records, report = extract_numbered_answers("1. A\n2. B\n1. C")
    assert [item["source_number"] for item in records] == [2]
    assert report["duplicate_numbers"] == [1]


def test_answer_merge_preserves_existing_answer_and_reports_conflict():
    questions = [
        {"source_number": 1, "content": "甲", "answer_markdown": ""},
        {"source_number": 2, "content": "乙", "answer_markdown": "原答案"},
        {"source_number": 3, "content": "丙", "answer_markdown": ""},
    ]
    report = apply_answer_records(
        questions,
        [
            {"source_number": 1, "answer_markdown": "独立答案一"},
            {"source_number": 2, "answer_markdown": "独立答案二"},
            {"source_number": 9, "answer_markdown": "无对应题目"},
        ],
        source_name="answers.pdf",
        alignment="numbered_blocks",
    )
    assert questions[0]["answer_markdown"] == "独立答案一"
    assert questions[1]["answer_markdown"] == "原答案"
    assert questions[2]["answer_markdown"] == ""
    assert report["matched"] == 1
    assert report["unmatched_numbers"] == [9]
    assert report["conflicts"] == [
        {"question_index": 1, "source_number": 2, "reason": "existing_answer_preserved"}
    ]


def test_model_alignment_requires_verbatim_grounding_and_matching_number():
    answer_document = "1. 答案 $2$\n2. 答案 $3$\n3. 答案 $4$\n"
    questions = [
        {"source_number": 1, "content": "第一题", "answer_markdown": ""},
        {"source_number": 2, "content": "第二题", "answer_markdown": ""},
        {"source_number": 3, "content": "第三题", "answer_markdown": ""},
    ]
    payload = {
        "answers": [
            {
                "question_index": 0,
                "source_number": 1,
                "answer_markdown": "答案 $2$",
                "source_excerpt": "1. 答案 $2$",
            },
            {
                "question_index": 1,
                "source_number": 2,
                "answer_markdown": "模型自行补写",
                "source_excerpt": "1. 答案 $2$",
            },
            {
                "question_index": 2,
                "source_number": 9,
                "answer_markdown": "答案 $4$",
                "source_excerpt": "3. 答案 $4$",
            },
        ]
    }
    records, report = validate_alignment_payload(payload, questions, answer_document)
    assert records == [{
        "question_index": 0,
        "source_number": 1,
        "answer_markdown": "答案 $2$",
        "source_excerpt": "1. 答案 $2$",
        "alignment": "source_number",
    }]
    assert report["rejected_counts"]["answer_not_grounded"] == 1
    assert report["rejected_counts"]["source_number_mismatch"] == 1


def test_model_alignment_rejects_answer_text_beyond_source_excerpt():
    answer_document = "1. 答案 $2$\n"
    questions = [{"source_number": 1, "content": "第一题", "answer_markdown": ""}]
    payload = {
        "answers": [{
            "question_index": 0,
            "source_number": 1,
            "answer_markdown": "答案 $2$，模型自行补写解析。",
            "source_excerpt": "1. 答案 $2$",
        }]
    }
    records, report = validate_alignment_payload(payload, questions, answer_document)
    assert records == []
    assert report["rejected_counts"]["answer_not_grounded"] == 1
