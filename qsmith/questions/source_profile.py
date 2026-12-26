"""Pure multi-course provenance parsing without mutating ``Question.source``.

Extracts year, region, exam kind, authority tier, item number, relative slot
band, and adaptation status for Chinese high school Math/Physics and AP Physics
C (Mechanics & E&M). AP FRQ items deliberately keep ``source_slot_band`` as
``unknown`` because the 2027 CED structures FRQs by practice type rather than
monotonic difficulty.
"""

from __future__ import annotations

from collections.abc import Iterable
import re


SOURCE_EXAM_KINDS = (
    "gaokao",
    "ap_official",
    "mock_exam",
    "joint_exam",
    "final_exam",
    "midterm_exam",
    "monthly_exam",
    "contest_qiangji",
    "workbook",
    "unknown",
)
SOURCE_TIERS = (
    "national",
    "provincial",
    "municipal_key",
    "school",
    "workbook",
    "unknown",
)
SOURCE_SLOT_BANDS = ("entry", "mid", "tail", "unknown")

_AP_COURSES = frozenset({"ap_physics_c_mechanics", "ap_physics_c_em"})
_CN_PROVINCES = (
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "内蒙古", "广西", "西藏", "宁夏", "新疆",
)
_PROVINCE_RE = re.compile("|".join(_CN_PROVINCES))
_NATIONAL_GAOKAO_RE = re.compile(
    r"(?:全国|新课标|新高考)\s*(?:[甲乙丙一二三123ⅠⅡⅢ]|I{1,3}|IV|V)?\s*(?:卷|文|理)?"
)
_GAOKAO_WORD_RE = re.compile(r"高考|选考|学业水平选择性考试|普通高等学校招生全国统一考试")
_ALLIANCE_RE = re.compile(
    r"九省联考|八省联考|T8\s*联考|T8|名校协作体|新高考联盟|天一大联考|金太阳|"
    r"百校联考|百校联盟|金考卷|江南十校|皖南八校|浙南名校|湖湘名校|齐鲁名校|"
    r"名师联盟|大湾区联考|粤港澳大湾区"
)
_KEY_SCHOOL_HINT_RE = re.compile(
    r"附中|一中|实验中学|省示范|省级示范|省重点|重点中学|名校|雅礼|长郡|师大附|"
    r"华师一|衡水|镇海|学军|杭二|四中|人大附|清华附|北大附|复旦附|上中|南师附|"
    r"成都七中|巴蜀|南开|绵阳中学|深圳中学"
)
_MUNICIPAL_RE = re.compile(r"[\u4e00-\u9fff]{1,6}(?:市|州|盟|区)\s*(?:统考|联考|质检|调研|模拟|一模|二模|三模|期末|期中|评估|诊断)")
_ADAPTED_RE = re.compile(r"改编|变式|选编|原创|节选|\badapted\b|\bmodified\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?<!\d)(199\d|20[0-2]\d|203[0-5])(?!\d)")
_ITEM_NO_PATTERNS = (
    re.compile(r"第\s*([1-9]\d?)\s*题"),
    re.compile(r"\b(?:FRQ|MCQ)\s*#?\s*([1-9]\d?)(?!\d)", re.IGNORECASE),
    re.compile(r"(?:^|[\s·•,，、:：\-/（(\[【])[TtQq#]\s*([1-9]\d?)(?![\dA-Za-z])"),
    re.compile(r"[·•,，、:：\-]\s*([1-9]\d?)\s*$"),
)
_CONTEST_NATIONAL_RE = re.compile(r"全国.*联赛|CMO|CPhO|奥赛|冬令营|决赛|全国中学生(?:数学|物理)竞赛", re.IGNORECASE)
_CONTEST_RE = re.compile(r"强基|竞赛|预赛|复赛|自招|自主招生|清北营|联赛|培优营|数学营|物理营")
_MOCK_RE = re.compile(r"一模|二模|三模|四模|适应性|诊断|模拟|押题|预测|仿真|模考|mock|practice\s+exam", re.IGNORECASE)
_JOINT_RE = re.compile(r"联考|统考|质检|质量检测|调研|协作体|联盟|评估|检测")
_FINAL_RE = re.compile(r"期末|final\s+exam", re.IGNORECASE)
_MIDTERM_RE = re.compile(r"期中|midterm", re.IGNORECASE)
_MONTHLY_RE = re.compile(r"月考|周测|周练|阶段考|阶段测试|开学考|摸底")
_WORKBOOK_RE = re.compile(
    r"必刷题|五三|五年高考|步步高|优化设计|金版教程|学案|讲义|同步练习|"
    r"课时作业|课时练习|教材|课本|习题集|作业本|练习册|校本作业|"
    r"barron'?s|princeton\s+review|5\s*steps|halliday|openstax|"
    r"university\s+physics|textbook|worksheet|homework|problem\s+set",
    re.IGNORECASE,
)
_AP_OFFICIAL_RE = re.compile(
    r"college\s*board|\bAP\s+Physics\s+C\b|\bAP\s+Phys(?:ics)?\s*C\b",
    re.IGNORECASE,
)
_AP_PRACTICE_RE = re.compile(
    r"AP\s+Classroom|Progress\s+Check|Practice\s+Exam|Mock\s+Exam|Sample\s+Questions",
    re.IGNORECASE,
)


def _extract_year(text: str) -> int | None:
    match = _YEAR_RE.search(text)
    return int(match.group(1)) if match else None


def _extract_item_no(text: str) -> int | None:
    for pattern in _ITEM_NO_PATTERNS:
        match = pattern.search(text)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 60:
                return value
    return None


def _slot_band(
    *,
    course_id: str,
    exam_kind: str,
    question_type: str,
    item_no: int | None,
) -> str:
    if item_no is None:
        return "unknown"
    if course_id in _AP_COURSES:
        if exam_kind not in {"ap_official", "mock_exam", "final_exam", "midterm_exam"}:
            return "unknown"
        if question_type in {"single_choice", "multi_choice"} and 1 <= item_no <= 42:
            if item_no <= 14:
                return "entry"
            if item_no <= 30:
                return "mid"
            return "tail"
        # AP 2027 CED assigns FRQs 1-4 to distinct practice types, not rising difficulty.
        return "unknown"
    if exam_kind not in {"gaokao", "mock_exam", "joint_exam", "final_exam", "midterm_exam"}:
        return "unknown"
    if course_id == "cn_hs_physics":
        if question_type == "single_choice":
            if item_no <= 3:
                return "entry"
            if item_no <= 6:
                return "mid"
            if item_no <= 10:
                return "tail"
        elif question_type == "multi_choice":
            if 7 <= item_no <= 9:
                return "mid"
            if 10 <= item_no <= 12:
                return "tail"
        elif question_type == "detailed_answer":
            if item_no == 13:
                return "entry"
            if item_no == 14:
                return "mid"
            if 15 <= item_no <= 18:
                return "tail"
        return "unknown"
    # Default: cn_hs_math (supports both 19-item new Gaokao and 22-item legacy).
    if question_type == "single_choice":
        if item_no <= 4:
            return "entry"
        if item_no <= 6:
            return "mid"
        if item_no <= 12:
            return "tail"
    elif question_type == "multi_choice":
        if item_no == 9:
            return "entry"
        if item_no == 10:
            return "mid"
        if 11 <= item_no <= 12:
            return "tail"
    elif question_type == "fill_in_blank":
        if item_no == 12:
            return "entry"
        if item_no == 13:
            return "mid"
        if 14 <= item_no <= 16:
            return "tail"
    elif question_type == "detailed_answer":
        if item_no == 15:
            return "entry"
        if item_no in (16, 17):
            return "mid"
        if 18 <= item_no <= 23:
            return "tail"
    return "unknown"


def parse_source_profile(
    source: str | None,
    *,
    course_id: str = "cn_hs_math",
    question_type: str = "",
    custom_key_schools: Iterable[str] = (),
) -> dict:
    """Parse structured provenance signals from free-text ``source``."""

    text = str(source or "").strip()
    if not text:
        return {
            "source_year": None,
            "source_exam_kind": "unknown",
            "source_tier": "unknown",
            "source_item_no": None,
            "source_slot_band": "unknown",
            "source_adapted": False,
            "source_region": "",
        }
    adapted = bool(_ADAPTED_RE.search(text))
    year = _extract_year(text)
    item_no = _extract_item_no(text)
    region_match = _PROVINCE_RE.search(text)
    region = region_match.group(0) if region_match else ""
    if not region and _NATIONAL_GAOKAO_RE.search(text):
        region = "全国"

    exam_kind = "unknown"
    tier = "unknown"

    if course_id in _AP_COURSES or _AP_OFFICIAL_RE.search(text) or _AP_PRACTICE_RE.search(text):
        if _WORKBOOK_RE.search(text):
            exam_kind = "workbook"
            tier = "workbook"
        elif _AP_PRACTICE_RE.search(text) or _MOCK_RE.search(text):
            exam_kind = "mock_exam"
            tier = "provincial"
        elif _FINAL_RE.search(text):
            exam_kind = "final_exam"
            tier = "school"
        elif _MIDTERM_RE.search(text):
            exam_kind = "midterm_exam"
            tier = "school"
        elif _AP_OFFICIAL_RE.search(text) and year is not None:
            exam_kind = "ap_official"
            tier = "national"
            region = "College Board"
        elif _AP_OFFICIAL_RE.search(text):
            exam_kind = "ap_official"
            tier = "national"
            region = "College Board"
    else:
        custom_hit = any(
            school and str(school).strip() and str(school).strip() in text
            for school in (custom_key_schools or ())
        )
        has_alliance = bool(_ALLIANCE_RE.search(text))
        has_key_school = custom_hit or bool(_KEY_SCHOOL_HINT_RE.search(text))
        has_municipal = bool(_MUNICIPAL_RE.search(text))
        has_national_gaokao = bool(_NATIONAL_GAOKAO_RE.search(text))
        is_non_gaokao_exam = bool(
            _MOCK_RE.search(text) or _JOINT_RE.search(text)
            or _FINAL_RE.search(text) or _MIDTERM_RE.search(text) or _MONTHLY_RE.search(text)
        )
        if _CONTEST_RE.search(text):
            exam_kind = "contest_qiangji"
            tier = "national" if _CONTEST_NATIONAL_RE.search(text) else "provincial"
        elif _WORKBOOK_RE.search(text) and not is_non_gaokao_exam and not (
            (has_national_gaokao or _GAOKAO_WORD_RE.search(text)) and year is not None
        ):
            exam_kind = "workbook"
            tier = "workbook"
        elif _MOCK_RE.search(text):
            exam_kind = "mock_exam"
        elif _FINAL_RE.search(text):
            exam_kind = "final_exam"
        elif _MIDTERM_RE.search(text):
            exam_kind = "midterm_exam"
        elif _MONTHLY_RE.search(text):
            exam_kind = "monthly_exam"
        elif _JOINT_RE.search(text) or has_alliance:
            exam_kind = "joint_exam"
        elif has_national_gaokao or (
            (_GAOKAO_WORD_RE.search(text) or ("真题" in text and region))
            and not is_non_gaokao_exam
        ):
            exam_kind = "gaokao"
        elif _WORKBOOK_RE.search(text):
            exam_kind = "workbook"
            tier = "workbook"

        if tier == "unknown":
            if exam_kind == "gaokao":
                tier = "national" if has_national_gaokao else "provincial"
            elif has_alliance or (
                region and region != "全国" and re.search(r"省(?:统考|联考|质检|适应性|调研)", text)
            ):
                tier = "provincial"
            elif has_municipal or has_key_school or exam_kind == "joint_exam":
                tier = "municipal_key"
            elif exam_kind in {"final_exam", "midterm_exam", "monthly_exam"}:
                tier = "school"
            elif exam_kind == "mock_exam":
                tier = "municipal_key"

    slot_band = _slot_band(
        course_id=course_id,
        exam_kind=exam_kind,
        question_type=question_type,
        item_no=item_no,
    )
    return {
        "source_year": year,
        "source_exam_kind": exam_kind,
        "source_tier": tier,
        "source_item_no": item_no,
        "source_slot_band": slot_band,
        "source_adapted": adapted,
        "source_region": region,
    }
