"""Conservative real-exam vs practice-question tagging.

Only explicit source evidence is used: the extracted source, the beginning of
the question stem, or the paper title.  Generic years and subject names are not
enough to call something a real exam.
"""
from __future__ import annotations

import re


REAL_EXAM = "real_exam"
PRACTICE = "practice"
UNKNOWN = "unknown"
EXAM_TYPES = (REAL_EXAM, PRACTICE, UNKNOWN)

_CN_PROVINCES = (
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "内蒙古", "广西", "西藏", "宁夏", "新疆",
)
_PROVINCE_PATTERN = "|".join(_CN_PROVINCES)
_EXAM_SUBJECT_PATTERN = (
    r"思想政治|理科综合|文科综合|生物学|语文|数学|英语|外语|物理|化学|生物|政治|历史|地理"
)
_OFFICIAL_GAOKAO_TITLE = re.compile(
    rf"^[（(【\[]*(?P<region>{_PROVINCE_PATTERN})(?:省|市|(?:壮族|回族|维吾尔)?自治区)?"
    r"(?P<year>(?:19|20)\d{2})(?:年)?"
    r"普通高等学校(?:招生全国统一考试|招生统一考试|统一招生考试)"
    rf"(?P<subject>{_EXAM_SUBJECT_PATTERN})"
    r"(?:试卷|试题)"
    r"(?:[·•,，、:：\-]*[（(【\[]?(?:第)?(?P<number>[1-9]\d?)(?:题|[.．])?"
    r"[）)】\]]?)?"
    r"[）)】\]]*$"
)
_REAL_EXAM = re.compile(
    r"(?:高考|中考|学考|学业水平|普通高等学校招生全国统一考试).{0,12}(?:真题|原卷|试题)"
    r"|(?:历年|全国|各省).{0,6}真题"
    r"|真题"
    r"|\bAP\s+(?:Physics|Calculus|Chemistry|Biology|Environmental Science|"
    r"Computer Science|Statistics|Microeconomics|Macroeconomics|Psychology)"
    r".{0,40}\b(?:19|20)\d{2}\b"
    r"|\b(?:IB|A[- ]?Level|SAT|ACT)\b.{0,40}\b(?:19|20)\d{2}\b"
    rf"|(?:19|20)\d{{2}}\s*年?\s*(?:全国|新课标|新高考|{_PROVINCE_PATTERN})\s*"
    r"(?:甲卷|乙卷|丙卷|卷|高考|统考|真题)",
    re.IGNORECASE,
)
_PRACTICE = re.compile(
    r"同步(?:练习|训练|作业|学案)|课后(?:练习|作业)|课时(?:练习|作业|训练)"
    r"|章节(?:练习|训练|测试)|单元(?:练习|测试|检测)|专项(?:练习|训练)"
    r"|(?:月考|期中|期末|模拟|预测|押题|仿真|适应性)(?:卷|考试|测试|练习|题)?"
    r"|讲义|学案|练习册|习题集|作业本|校本(?:作业|练习)"
    r"|\b(?:practice|worksheet|homework|mock|exercise|review\s+questions)\b",
    re.IGNORECASE,
)
_EXPLICIT_REAL = re.compile(r"真题|原卷", re.IGNORECASE)
_MARKUP = re.compile(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|\\[A-Za-z]+\{[^{}]*\}")


def _plain(value: str, limit: int | None = None) -> str:
    text = _MARKUP.sub(" ", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] if limit else text


def parse_official_gaokao_title(value: str) -> dict | None:
    """Parse a province-first full official high-school entrance exam title."""

    text = re.sub(r"\s+", "", _plain(value))
    if not text:
        return None
    match = _OFFICIAL_GAOKAO_TITLE.fullmatch(text)
    if not match:
        return None
    number = match.group("number")
    return {
        "region": match.group("region"),
        "year": int(match.group("year")),
        "subject": match.group("subject"),
        "number": int(number) if number else None,
    }


def classify_text(value: str) -> str:
    text = _plain(value)
    if not text:
        return UNKNOWN
    if _PRACTICE.search(text) and not _EXPLICIT_REAL.search(text):
        return PRACTICE
    if _REAL_EXAM.search(text) or parse_official_gaokao_title(text) is not None:
        return REAL_EXAM
    if _PRACTICE.search(text):
        return PRACTICE
    return UNKNOWN


def classify_exam_type(source: str = "", content: str = "", paper_title: str = "") -> str:
    """Prefer per-question evidence over the whole-paper title."""

    for value, limit in ((source, None), (content, 320), (paper_title, None)):
        result = classify_text(_plain(value, limit))
        if result != UNKNOWN:
            return result
    return UNKNOWN


def normalize_exam_type(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in EXAM_TYPES else UNKNOWN


def apply_exam_type(questions, paper_title: str = "") -> dict[str, int]:
    counts = {kind: 0 for kind in EXAM_TYPES}
    for question in questions or ():
        if not isinstance(question, dict):
            continue
        current = question.get("exam_type")
        result = classify_exam_type(
            question.get("source", ""), question.get("content", ""), paper_title,
        )
        if result == UNKNOWN and current in EXAM_TYPES:
            result = current
        question["exam_type"] = result
        counts[result] += 1
    return counts
