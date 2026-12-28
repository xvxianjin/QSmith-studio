"""Bounded, read-only candidate and exam-reference planning for paper selection.

Source labels are local evidence, not independent verification of an official
paper. These helpers never mutate questions or infer numeric difficulty from
QSmith's teaching-purpose labels.
"""

from collections import Counter
import hashlib
import json
import re

from sqlalchemy import and_, func, or_

from qsmith.storage.database import KnowledgePoint, Question, QuestionKnowledgePoint
from qsmith.questions.exam_type import parse_official_gaokao_title
from qsmith.questions.source_comments import strip_source_attribution_comment


MAX_CANDIDATES = 120
MAX_REFERENCE_ROWS = 6000
QUESTION_TYPES = ("single_choice", "multi_choice", "fill_in_blank", "detailed_answer")
AGENT_MAX_ADDITIONS = 60
AGENT_MAX_SCOPES = 240
AGENT_MAX_SELECTION_SCOPES = 12
AGENT_MAX_HISTORY = 30
AGENT_MAX_MESSAGE_CHARS = 4000
AGENT_CLEARABLE_FILTERS = (
    "curriculum", "sub_knowledge", "knowledge_points",
    "question_type", "difficulty", "exam_type", "topic",
    "keyword", "search_rules",
)
AGENT_ALLOWED_DIFFICULTIES = (
    "normal", "easy_error", "challenge", "qiangji", "medium", "hard", "easy",
)
_TOPIC_ALIASES = {
    "集合": ("集合",), "复数": ("复数",), "函数": ("函数",),
    "导数": ("导数", "导函数"), "数列": ("数列",),
    "三角函数": ("三角函数", "三角恒等"), "解三角形": ("解三角形", "正弦定理", "余弦定理"),
    "平面向量": ("平面向量", "向量"), "立体几何": ("立体几何", "空间几何", "空间向量"),
    "概率": ("概率",), "统计": ("统计",), "排列组合": ("排列", "组合", "计数原理"),
    "解析几何": ("解析几何", "圆锥曲线", "椭圆", "双曲线", "抛物线", "直线与圆"),
    "圆锥曲线": ("圆锥曲线", "椭圆", "双曲线", "抛物线"), "不等式": ("不等式",),
}
_BOOK_ALIASES = {
    "必修一": ("必修一", "必修第一册", "必修1", "必修第一册"),
    "必修二": ("必修二", "必修第二册", "必修2", "必修第二册"),
    "必修三": ("必修三", "必修第三册", "必修3", "必修第三册"),
    "选修一": ("选修一", "选修第一册", "选修一", "选择性必修一", "选择性必修第一册", "选必一", "选必第一册"),
    "选修二": ("选修二", "选修第二册", "选修二", "选择性必修二", "选择性必修第二册", "选必二", "选必第二册"),
    "选修三": ("选修三", "选修第三册", "选修三", "选择性必修三", "选择性必修第三册", "选必三", "选必第三册"),
}
_TYPE_WORDS = {
    "single_choice": ("单选", "单项选择"), "multi_choice": ("多选", "多项选择"),
    "fill_in_blank": ("填空",), "detailed_answer": ("解答",),
}
_EXAM_NOISE = re.compile(r"模拟|一模|二模|三模|联考|适应|预测|改编|原创|讲义|专题|复习|选编|汇编|精选|链接|练习|月考|期中|期末|押题|备考|练考|训练")
_PROVINCES = "北京|天津|上海|重庆|浙江|江苏|山东|海南"
_EXAM_NAME = re.compile(
    rf"^(?:(?:高考真题|高考|数学|物理)[:：·•,，、-]*)?"
    rf"(?P<name>(?:(?:全国|新课标|新高考)(?P<volume>[一二三123ⅠⅡⅢIVI]+)卷|(?:{_PROVINCES})(?:高考)?(?:数学|物理)?卷?))"
    r"(?P<track>[（(]?[文理](?:科)?[）)]?)?(?:数学|物理)?(?:高考真题|高考|真题)?$"
)


def _positive_integer(value, field, *, maximum=30):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{field}须为1至{maximum}的整数。")
    return value


def _cn_number(value):
    if value.isdigit():
        return int(value)
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
    if value == "十":
        return 10
    if value.count("十") == 1:
        left, right = value.split("十")
        if (not left or left in digits) and (not right or right in digits):
            return digits.get(left, 1) * 10 + digits.get(right, 0)
    return digits.get(value)


def _negated_at(prompt, start):
    """Recognize only explicit local exclusion, with a small list scope.

    Arbitrary text between the exclusion verb and target is not interpreted;
    e.g. 不选题型为解答题 is deliberately left to the model/teacher.
    """
    prefix = prompt[max(0, start - 24):start]
    prior_targets = [word + "题?" for words in _TYPE_WORDS.values() for word in words]
    prior_targets += ["选择题", "旧题", "重做", "错题", "做过的?", "考过的?", "已抽过的?", "已用过的?"]
    prior_targets += list(_TOPIC_ALIASES)
    targets = "|".join(prior_targets)
    tail = rf"(?:\s|再|已经|曾经|曾|已|任何|所有|的|(?:{targets})|[、和与及或])*"
    return bool(re.search(rf"(?:不要|不选|排除|不含|不考){tail}$", prefix))


def _agent_action_negated(message, start, end):
    before = re.split(
        r"[，。；;,.!?！？\n]", message[:start],
    )[-1]
    before = re.split(r"(?:但|不过|而是|改为|改成|只要|而要)", before)[-1]
    if re.search(r"(?:不要|别|无需|不用|勿|暂不|先别|不建议|不需要)", before):
        return True
    after = re.split(r"[，。；;,.!?！？\n]", message[end:])[0].lstrip()
    return bool(re.match(r"^(?:先|暂时|这件事|这个)?(?:不要|算了|暂不)", after))


def _agent_action_present(message, pattern):
    return any(
        not _agent_action_negated(message, match.start(), match.end())
        for match in re.finditer(pattern, message)
    )


def _agent_action_is_negated(message, pattern):
    return any(
        _agent_action_negated(message, match.start(), match.end())
        for match in re.finditer(pattern, message)
    )


def _agent_scope_negated(message, start, end):
    before = re.split(
        r"[，。；;,.!?！？\n]", message[:start],
    )[-1]
    before = re.split(r"(?:但|不过|而是|改为|改成|只要|而要)", before)[-1]
    if re.search(r"(?:不要|不选|排除|不含|避开|略过|不考虑|不用|无需|不是)", before):
        return True
    after = re.split(r"[，。；;,.!?！？\n]", message[end:])[0].lstrip()
    return bool(re.match(r"^(?:不要|不算|排除|不考虑)", after))


def _agent_phrase_present(message, phrase):
    return any(
        not _agent_scope_negated(message, match.start(), match.end())
        for match in re.finditer(re.escape(phrase), message)
    )


def _agent_has_negated_scope(message, scopes):
    for scope in scopes or []:
        if scope.get("kind") == "book":
            phrases = _book_aliases(scope.get("compulsory", ""))
        elif scope.get("kind") == "chapter":
            phrases = (scope.get("chapter", ""),)
        elif scope.get("kind") == "knowledge":
            phrases = (scope.get("knowledge", ""),)
        else:
            phrases = ()
        for phrase in phrases:
            if not phrase:
                continue
            if any(
                _agent_scope_negated(message, match.start(), match.end())
                for match in re.finditer(re.escape(phrase), message)
            ):
                return True
    return False


def _question_type_intents(prompt):
    positive, negative = set(), set()
    spans = []
    for kind, words in _TYPE_WORDS.items():
        for word in words:
            for match in re.finditer(re.escape(word), prompt):
                spans.append((match.start(), match.end()))
                (negative if _negated_at(prompt, match.start()) else positive).add(kind)
    for match in re.finditer("选择题", prompt):
        # 单项选择题/多项选择题 already have a precise type.
        if any(left <= match.start() < right for left, right in spans):
            continue
        (negative if _negated_at(prompt, match.start()) else positive).update(("single_choice", "multi_choice"))
    return ([kind for kind in QUESTION_TYPES if kind in positive - negative],
            [kind for kind in QUESTION_TYPES if kind in negative])


def parse_question_types(prompt):
    """Infer a single positive type; mixed requests remain mixed."""
    positive, _negative = _question_type_intents(prompt)
    return positive[0] if len(positive) == 1 else ""


def extract_selection_topics(prompt):
    topics = []
    for name in _TOPIC_ALIASES:
        for match in re.finditer(re.escape(name), prompt):
            # An occurrence inside 三角函数 does not request general functions.
            # An independent 函数 occurrence in the same prompt still counts.
            if name == "函数" and prompt[max(0, match.start()-2):match.start()] == "三角":
                continue
            if _negated_at(prompt, match.start()):
                continue
            topics.append(name)
            break
    return topics


def parse_selection_request(payload, *, max_count=30):
    prompt = payload.get("prompt", "")
    if not isinstance(prompt, str) or len(prompt) > 4000:
        raise ValueError("组卷要求须为不超过4000字的文字。")
    max_count = _positive_integer(
        max_count, "题数上限", maximum=AGENT_MAX_ADDITIONS,
    )
    limit = _positive_integer(payload.get("limit", 5), "题数", maximum=max_count)
    # Only an overall count is inferred. Per-type numbers do not redefine it.
    matches = [match for match in re.finditer(r"(?<![第零一二两三四五六七八九十\d])([零一二两三四五六七八九十\d]+)\s*(?:道|题)(?![型目])", prompt)
               if not _negated_at(prompt, match.start())]
    overall = next((match for match in matches if re.search(
        r"(?:总计|总共|合计|一共|共|抽取|选取|挑选|组(?:一份|一套)?|出(?:一份|一套)?|选)\s*$",
        prompt[max(0, match.start()-8):match.start()])), None)
    count_match = overall or (matches[0] if len(matches) == 1 else None)
    if count_match is not None:
        inferred = _cn_number(count_match.group(1))
        if inferred is not None:
            limit = _positive_integer(
                inferred, "要求中的题数", maximum=max_count,
            )
    counts = payload.get("type_counts") or {}
    if not isinstance(counts, dict) or len(counts) > 12:
        raise ValueError("题型配额须为题型和非负整数的映射。")
    if not counts:
        inferred_counts = {}
        for kind, words in _TYPE_WORDS.items():
            choices = "|".join(re.escape(word) for word in words)
            match = re.search(rf"([零一二两三四五六七八九十\d]+)\s*(?:道|题)?\s*(?:{choices})(?:题)?", prompt)
            if match and not _negated_at(prompt, match.start()):
                count = _cn_number(match[1])
                if count is not None:
                    inferred_counts[kind] = count
        # A single scoped count (5道函数单选题) remains the ordinary count.
        if len(inferred_counts) > 1:
            counts = inferred_counts
    normalized_counts = {}
    for kind, count in counts.items():
        if (not isinstance(kind, str) or not kind or len(kind) > 50
                or type(count) is not int or not 0 <= count <= max_count):
            raise ValueError(f"题型配额须为题型和0至{max_count}的整数。")
        if count:
            normalized_counts[kind] = count
    if normalized_counts:
        total = sum(normalized_counts.values())
        _positive_integer(total, "配额总题数", maximum=max_count)
        limit = total
    excluded = payload.get("exclude_ids") or []
    if not isinstance(excluded, list) or len(excluded) > 2000 or any(type(qid) is not int or qid <= 0 for qid in excluded):
        raise ValueError("已选题目ID须为至多2000个正整数。")
    positive_types, excluded_types = _question_type_intents(prompt)
    single_type = payload.get("question_type") or (positive_types[0] if len(positive_types) == 1 else "")
    review = any(not _negated_at(prompt, match.start()) for match in re.finditer(
        r"做过|考过|已抽过|已用过|用过的|旧题|重做|错题|以往用题", prompt))
    return {
        "limit": limit,
        "question_type": single_type,
        "question_types": positive_types if not single_type and not normalized_counts else [],
        "excluded_question_types": excluded_types,
        "review": review,
        "topics": extract_selection_topics(prompt),
        "type_counts": normalized_counts,
        "excluded_ids": list(dict.fromkeys(excluded)),
    }


def parse_gaokao_source(source, current_year=None):
    """Recognize compact or formal whole-paper labels; never mine citations."""
    if not isinstance(source, str) or not source.strip() or len(source) > 100 or _EXAM_NOISE.search(source):
        return None
    official = parse_official_gaokao_title(source)
    if official is not None:
        year = official["year"]
        if current_year is not None and year > current_year:
            return None
        region = official["region"]
        subject = official["subject"]
        series = region if subject == "数学" else f"{region}{subject}"
        return {
            "key": f"{year}:{series}", "series": series,
            "title": f"{year}年{region}{subject}卷", "year": year,
            "number": official["number"],
        }
    text = re.sub(r"\s+", "", source).strip("（()）[]【】")
    year_match = re.match(r"^(20\d{2})(?:年)?[·•,，、:：-]*", text)
    if not year_match:
        return None
    year = int(year_match[1])
    if current_year is not None and year > current_year:
        return None
    rest = text[year_match.end():]
    number = None
    number_match = re.search(r"[·•,，、:：-]*(?:第)?([1-9]\d?)(?:题|[.．])?$", rest)
    if number_match:
        number = int(number_match[1])
        rest = rest[:number_match.start()]
    rest = rest.strip("·•,，、:：-()（）")
    name_match = _EXAM_NAME.fullmatch(rest)
    if not name_match:
        return None
    name = name_match["name"]
    volume = name_match["volume"]
    if volume:
        vol = {"一": "1", "二": "2", "三": "3", "Ⅰ": "1", "Ⅱ": "2", "Ⅲ": "3", "I": "1", "II": "2", "III": "3"}.get(volume, volume)
        if vol not in {"1", "2", "3"}:
            return None
        series = "national_" + vol
    else:
        series = re.sub(r"高考|数学|卷", "", name)
    track = name_match["track"] or ""
    if track:
        series += "_" + ("文" if "文" in track else "理")
    return {"key": f"{year}:{series}", "series": series, "title": f"{year}年{name}{track}",
            "year": year, "number": number}


def _reference_profiles(db, course_id=None):
    # Only compact scalar metadata is scanned, with a defensive upper bound.
    query = db.query(Question.id, Question.source, Question.question_type, Question.difficulty)
    if course_id is not None:
        query = query.filter(Question.course_id == course_id)
    rows = (query
            .filter(or_(Question.source.like("20%"), Question.source.contains("普通高等学校")),
                    Question.source.contains("卷"), func.length(Question.source) <= 100)
            .order_by(Question.source.desc(), Question.id.desc()).limit(MAX_REFERENCE_ROWS).all())
    groups = {}
    for row in rows:
        source = parse_gaokao_source(row.source)
        if source is None:
            continue
        group = groups.setdefault(source["key"], {**source, "rows": [], "numbers": set(), "duplicates": False})
        if source["number"] is not None:
            if source["number"] in group["numbers"]:
                group["duplicates"] = True
                continue
            group["numbers"].add(source["number"])
        group["rows"].append((row.id, row.question_type, row.difficulty, source["number"]))
    years = sorted({item["year"] for item in groups.values()}, reverse=True)[:3]
    profiles = []
    for item in groups.values():
        if item["year"] not in years:
            continue
        numbers = item["numbers"]
        # Broad source labels on scattered exercises must not pollute a numbered
        # paper imported with precise per-question provenance.
        if numbers:
            item["rows"] = [row for row in item["rows"] if row[3] is not None]
        largest = max(numbers, default=0)
        complete = (largest in {19, 22, 23} and numbers == set(range(1, largest+1))
                    and len(item["rows"]) == largest and not item["duplicates"])
        item["_ids"] = [row[0] for row in sorted(item["rows"], key=lambda row: (row[3] or 100, row[0]))]
        item["question_count"] = len(item["rows"])
        item["type_counts"] = dict(Counter(row[1] for row in item["rows"]))
        item["difficulty_labels"] = dict(Counter(row[2] or "未标注" for row in item["rows"]))
        item["complete"] = complete
        item["completeness_note"] = ("库内题号连续且数量符合常见整卷；来源未经外部核验。" if complete
            else "库内仅有部分题目或题号不完整，题型比例仅供观察，不作为整卷配额。")
        item["main_knowledge_counts"] = []
        profiles.append(item)
    profiles.sort(key=lambda item: (-item["year"], not item["complete"], item["series"]))
    profiles = profiles[:24]
    ids = [qid for item in profiles for qid in item["_ids"]]
    knowledge_by_id = {}
    if ids:
        labels = (db.query(QuestionKnowledgePoint.question_id, KnowledgePoint.code, KnowledgePoint.name)
                  .join(KnowledgePoint, KnowledgePoint.code == QuestionKnowledgePoint.point_code)
                  .filter(QuestionKnowledgePoint.question_id.in_(ids), QuestionKnowledgePoint.role == "main").all())
        for qid, code, name in labels:
            knowledge_by_id.setdefault(qid, []).append((code, name))
    for item in profiles:
        by_id = {row[0]: row for row in item["rows"]}
        item["slots"] = [
            {"number": by_id[qid][3], "question_type": by_id[qid][1],
             "difficulty_label": by_id[qid][2] or "未标注",
             "main_knowledge_points": [{"code": code, "name": name}
                                        for code, name in knowledge_by_id.get(qid, [])[:12]]}
            for qid in item["_ids"]
        ]
        points = Counter(point for qid in item["_ids"] for point in knowledge_by_id.get(qid, []))
        item["main_knowledge_counts"] = [{"code": code, "name": name, "count": count}
                                         for (code, name), count in points.most_common(20)]
    return profiles


def _public_profile(item):
    keys = ("key", "series", "title", "year", "question_count", "type_counts", "difficulty_labels",
            "complete", "completeness_note", "main_knowledge_counts", "slots")
    return {key: item[key] for key in keys}


def list_reference_exams(db, course_id=None):
    return [_public_profile(item) for item in _reference_profiles(db, course_id)]


def build_reference_context(db, reference_key=None, course_id=None):
    if reference_key == "none":
        return {"enabled": False, "reference_key": "none", "references": [], "warnings": []}
    if reference_key is not None and (not isinstance(reference_key, str) or len(reference_key) > 100):
        raise ValueError("参考卷标识无效。")
    profiles = _reference_profiles(db, course_id)
    if reference_key not in {None, "", "auto"}:
        selected = next((item for item in profiles if item["key"] == reference_key), None)
        if selected is None:
            raise ValueError("参考卷已不存在或不在最近三年收录范围内，请刷新参考卷列表。")
    else:
        selected = next((item for item in profiles if item["complete"]), profiles[0] if profiles else None)
    if selected is None:
        return {"enabled": True, "reference_key": "auto", "references": [],
                "warnings": ["题库中未找到可识别的近年高考卷来源，本次仅按教师要求选题。"]}
    related = [selected]
    if selected["complete"]:
        related += [item for item in profiles if item["complete"] and item["series"] == selected["series"]
                    and item["type_counts"] == selected["type_counts"] and item["year"] < selected["year"]][:2]
    context = []
    for item in related:
        # Spread at most five examples across the paper, including its last task.
        ids = item["_ids"]
        sample_ids = list(dict.fromkeys(ids[round(index * (len(ids)-1)/4)] for index in range(5))) if ids else []
        rows = (db.query(Question.id, Question.content, Question.question_type, Question.source)
                .filter(Question.id.in_(sample_ids)).all())
        by_id = {row.id: row for row in rows}
        profile = _public_profile(item)
        profile["samples"] = [{"id": qid, "question_type": by_id[qid].question_type,
                               "source": by_id[qid].source,
                               "stem_excerpt": strip_source_attribution_comment(by_id[qid].content or "")[:1200],
                               "excerpt_truncated": len(strip_source_attribution_comment(by_id[qid].content or "")) > 1200}
                              for qid in sample_ids if qid in by_id]
        context.append(profile)
    warnings = []
    if any(not item["complete"] for item in related):
        warnings.append("部分参考卷收录不完整，只参考可见设问与考点，不套用其题型比例。")
    return {"enabled": True, "reference_key": selected["key"], "references": context, "warnings": warnings}


def _topic_terms(topics):
    return list(dict.fromkeys(term for topic in topics for term in _TOPIC_ALIASES.get(topic, (topic,))))


def _topic_filter(topics):
    terms = _topic_terms(topics)
    conditions = []
    for term in terms:
        conditions.extend(column.contains(term, autoescape=True) for column in (
            Question.category_chapter, Question.category_knowledge, Question.tags, Question.content))
        conditions.append(Question.knowledge_points.any(and_(
            QuestionKnowledgePoint.role == "main", QuestionKnowledgePoint.point.has(KnowledgePoint.name.contains(term, autoescape=True)))))
    return or_(*conditions) if conditions else None


def collect_candidates(query, limit=5, excluded_ids=(), topics=(), review=False, type_counts=None):
    """SQL filters precede bounded, stratified hydration; never scan full ORM rows."""
    if excluded_ids:
        query = query.filter(~Question.id.in_(list(excluded_ids)))
    topic_filter = _topic_filter(topics)
    if topic_filter is not None:
        query = query.filter(topic_filter)
    usage = func.coalesce(Question.usage_count, 0)
    ordering = (usage.desc() if review else usage.asc(), Question.id.desc())
    kinds = list(type_counts or {})
    if not kinds:
        kinds = [row[0] for row in query.enable_eagerloads(False).with_entities(Question.question_type)
                 .distinct().order_by(Question.question_type).limit(12).all()]
    if not kinds:
        return []
    # Proportional budgets protect large requested sections even when many
    # custom types coexist. Largest remainders keep the sum exactly bounded.
    weights = {kind: max(1, (type_counts or {}).get(kind, 1)) for kind in kinds}
    weight_total = sum(weights.values())
    budgets = {kind: MAX_CANDIDATES * weights[kind] // weight_total for kind in kinds}
    remainder = MAX_CANDIDATES - sum(budgets.values())
    ranked_remainders = sorted(kinds, key=lambda kind: -(MAX_CANDIDATES * weights[kind] % weight_total))
    for kind in ranked_remainders[:remainder]:
        budgets[kind] += 1
    records, seen = [], set()
    for kind in kinds:
        for question in query.filter(Question.question_type == kind).order_by(*ordering).limit(budgets[kind]).all():
            if question.id not in seen:
                records.append(question)
                seen.add(question.id)
    remaining = MAX_CANDIDATES - len(records)
    if remaining > 0:
        supplement = query
        if seen:
            supplement = supplement.filter(~Question.id.in_(seen))
        if type_counts:
            supplement = supplement.filter(Question.question_type.in_(kinds))
        records.extend(supplement.order_by(*ordering).limit(remaining).all())
    return records[:MAX_CANDIDATES]


def _content_key(question):
    content = strip_source_attribution_comment(question.content or "")
    # Legacy questions may keep their only diagram outside the Markdown stem.
    # Such figures distinguish problems with otherwise identical wording.
    assets = {"images": getattr(question, "image_paths", []) or [],
              "tikz": getattr(question, "tikz_code", "") or ""}
    material = re.sub(r"\s+", "", content) + json.dumps(assets, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


_EXPERIMENT_PATTERN = re.compile(
    r"实验|探究|测量|电表|多用电表|游标卡尺|螺旋测微器|打点计时器|伏安法|欧姆表|纸带|示波器|传感器|校准|改装电表|测电源|测电阻"
)
_DIFFICULTY_ORDER = {
    "easy": 0, "normal": 1, "": 1, None: 1,
    "medium": 2, "easy_error": 2,
    "hard": 3, "challenge": 3,
    "qiangji": 4,
}
_TYPE_LABELS_CN = {
    "single_choice": "单选题",
    "multi_choice": "多选题",
    "fill_in_blank": "填空/实验题",
    "detailed_answer": "解答/计算题",
}
_CN_PHYSICS_BLUEPRINTS = {
    "cn_physics_standard_100": {
        "source": "physics_exam",
        "label": "物理考试卷（100分标准卷）",
        "total_count": 15,
        "total_score": 100,
        "type_counts": {
            "single_choice": 7,
            "multi_choice": 3,
            "fill_in_blank": 2,
            "detailed_answer": 3,
        },
        "scores_by_type": {
            "single_choice": [4, 4, 4, 4, 4, 4, 4],
            "multi_choice": [6, 6, 6],
            "fill_in_blank": [8, 10],
            "detailed_answer": [10, 12, 14],
        },
        "experiment_count": 2,
        "strict_type_counts": False,
    },
    "cn_physics_northwest_2026": {
        "source": "cn_physics_northwest_2026",
        "label": "西北联合卷（晋陕宁青，100分）",
        "total_count": 16,
        "total_score": 100,
        "type_counts": {
            "single_choice": 7,
            "multi_choice": 6,
            "fill_in_blank": 1,
            "detailed_answer": 2,
        },
        "scores_by_type": {
            "single_choice": [4, 4, 4, 4, 4, 4, 4],
            "multi_choice": [5, 5, 5, 5, 5, 5],
            "fill_in_blank": [10],
            "detailed_answer": [14, 18],
        },
        "experiment_count": 1,
        "strict_type_counts": False,
    },
    "cn_physics_northeast_2026": {
        "source": "cn_physics_northeast_2026",
        "label": "东北联合卷（黑吉辽蒙，100分）",
        "total_count": 15,
        "total_score": 100,
        "type_counts": {
            "single_choice": 7,
            "multi_choice": 3,
            "fill_in_blank": 2,
            "detailed_answer": 3,
        },
        "scores_by_type": {
            "single_choice": [4, 4, 4, 4, 4, 4, 4],
            "multi_choice": [6, 6, 6],
            "fill_in_blank": [10, 12],
            "detailed_answer": [8, 10, 14],
        },
        "experiment_count": 2,
        "strict_type_counts": False,
    },
    "cn_physics_shandong_2026": {
        "source": "cn_physics_shandong_2026",
        "label": "山东卷（100分）",
        "total_count": 18,
        "total_score": 100,
        "type_counts": {
            "single_choice": 8,
            "multi_choice": 4,
            "fill_in_blank": 2,
            "detailed_answer": 4,
        },
        "scores_by_type": {
            "single_choice": [3, 3, 3, 3, 3, 3, 3, 3],
            "multi_choice": [4, 4, 4, 4],
            "fill_in_blank": [8, 10],
            "detailed_answer": [8, 8, 12, 14],
        },
        "experiment_count": 2,
        "strict_type_counts": False,
    },
}
_MATH_EXAM_19_BLUEPRINT = {
    "source": "exam_19",
    "label": "19题高考卷（150分）",
    "total_count": 19,
    "total_score": 150,
    "type_counts": {
        "single_choice": 8,
        "multi_choice": 3,
        "fill_in_blank": 3,
        "detailed_answer": 5,
    },
    "scores_by_type": {
        "single_choice": [5, 5, 5, 5, 5, 5, 5, 5],
        "multi_choice": [6, 6, 6],
        "fill_in_blank": [5, 5, 5],
        "detailed_answer": [13, 15, 15, 17, 17],
    },
    "strict_type_counts": False,
}


def is_physics_experiment_question(question):
    """Detect physics experiment items from metadata, knowledge points, or stem."""
    points = " ".join(
        row.point.name for row in getattr(question, "knowledge_points", ())
        if getattr(row, "point", None)
    )
    metadata = " ".join(
        str(getattr(question, field, "") or "")
        for field in ("category_chapter", "category_knowledge", "tags")
    )
    stem = strip_source_attribution_comment(getattr(question, "content", "") or "")[:600]
    return bool(_EXPERIMENT_PATTERN.search(f"{points} {metadata} {stem}"))


def select_local_candidates(
    candidates, limit, topics=(), review=False, type_counts=None,
    *, prefer_experiment_fill=False,
):
    """Conservative deterministic fallback with content de-duplication."""
    terms = _topic_terms(topics)
    def rank(question):
        points = " ".join(row.point.name for row in getattr(question, "knowledge_points", ()) if row.role == "main" and row.point)
        metadata = " ".join(str(getattr(question, field, "") or "") for field in ("category_chapter", "category_knowledge", "tags"))
        relevance = sum(5 * (term in points) + 3 * (term in metadata) + (term in (question.content or "")) for term in terms)
        experiment_boost = (
            1 if prefer_experiment_fill
            and question.question_type == "fill_in_blank"
            and is_physics_experiment_question(question)
            else 0
        )
        usage = question.usage_count or 0
        return (-experiment_boost, -relevance, -usage if review else usage, -question.id)
    ordered = sorted(candidates, key=rank)
    selected, seen, type_used = [], set(), Counter()
    # Distinct main targets break ties in local mode; they are not invented labels.
    covered = set()
    while ordered and len(selected) < limit:
        eligible = [question for question in ordered if not type_counts or type_used[question.question_type] < type_counts.get(question.question_type, 0)]
        if not eligible:
            break
        best_rank = rank(eligible[0])[:2]
        tied = [question for question in eligible if rank(question)[:2] == best_rank]
        def new_points(question):
            return len({row.point_code for row in getattr(question, "knowledge_points", ()) if row.role == "main"} - covered)
        question = max(tied, key=new_points)
        ordered.remove(question)
        key = _content_key(question)
        if key in seen:
            continue
        seen.add(key)
        selected.append(question)
        type_used[question.question_type] += 1
        covered.update(row.point_code for row in getattr(question, "knowledge_points", ()) if row.role == "main")
    return selected


def _scope_book_key(book):
    text = re.sub(r"\s+", "", str(book or ""))
    if "选择性必修" in text:
        for word, number in (("第一", "一"), ("第二", "二"), ("第三", "三")):
            if word in text:
                return "选修" + number
        for number in ("一", "二", "三"):
            if text.endswith(number):
                return "选修" + number
    if "必修" in text:
        for word, number in (("第一", "一"), ("第二", "二"), ("第三", "三")):
            if word in text:
                return "必修" + number
        for number in ("一", "二", "三"):
            if text.endswith(number):
                return "必修" + number
    return text


def _book_aliases(book):
    key = _scope_book_key(book)
    return tuple(dict.fromkeys((key, *_BOOK_ALIASES.get(key, ()), str(book or ""))))


def paper_agent_scopes(tree, *, max_scopes=AGENT_MAX_SCOPES):
    """Return bounded, addressable curriculum scopes for agent planning."""
    if not isinstance(tree, dict):
        return []
    books, chapters, knowledge = [], [], []
    for book_index, (book, chapter_map) in enumerate(tree.items(), start=1):
        if not isinstance(chapter_map, dict):
            continue
        books.append({
            "id": "", "kind": "book", "label": str(book), "compulsory": str(book),
            "chapter": "", "knowledge": "", "book_index": book_index,
            "chapter_index": 0, "children": [],
        })
        for chapter_index, (chapter, points) in enumerate(chapter_map.items(), start=1):
            chapter_item = {
                "kind": "chapter", "label": f"{book} · {chapter}",
                "compulsory": str(book), "chapter": str(chapter), "knowledge": "",
                "book_index": book_index, "chapter_index": chapter_index,
                "children": [],
            }
            chapters.append(chapter_item)
            books[-1]["children"].append(chapter_item)
            if not isinstance(points, list):
                continue
            for point in points[:40]:
                if not isinstance(point, str) or not point.strip():
                    continue
                point_item = {
                    "kind": "knowledge", "label": f"{book} · {chapter} · {point}",
                    "compulsory": str(book), "chapter": str(chapter),
                    "knowledge": point, "book_index": book_index,
                    "chapter_index": chapter_index, "children": [],
                }
                knowledge.append(point_item)
                chapter_item["children"].append(point_item)
    ordered = books + chapters + knowledge
    scopes = []
    for index, item in enumerate(ordered[:max_scopes], start=1):
        scopes.append({
            "id": f"s{index:03d}", **{key: item[key] for key in (
                "kind", "label", "compulsory", "chapter", "knowledge",
                "book_index", "chapter_index",
            )},
        })
    return scopes


def _agent_book_segments(message, scopes):
    book_scopes = [scope for scope in scopes if scope.get("kind") == "book"]
    alias_rows = []
    for scope in book_scopes:
        for alias in _book_aliases(scope["compulsory"]):
            alias_rows.append((alias, scope))
    alias_rows.sort(key=lambda item: len(item[0]), reverse=True)
    matches = []
    occupied = []
    for alias, scope in alias_rows:
        for match in re.finditer(re.escape(alias), message):
            span = (match.start(), match.end())
            if _agent_scope_negated(message, span[0], span[1]):
                continue
            if any(span[0] < right and span[1] > left for left, right in occupied):
                continue
            occupied.append(span)
            matches.append((span, scope))
    matches.sort(key=lambda item: item[0][0])
    segments = []
    for index, (span, scope) in enumerate(matches):
        end = matches[index + 1][0][0] if index + 1 < len(matches) else len(message)
        segments.append((scope, message[span[1]:end]))
    return segments


def resolve_local_agent_scopes(message, scopes):
    """Resolve common textbook and chapter phrases without a model call."""
    if not isinstance(message, str):
        return []
    ids = []
    chapter_scopes = [scope for scope in scopes if scope.get("kind") == "chapter"]
    knowledge_scopes = [scope for scope in scopes if scope.get("kind") == "knowledge"]
    book_segments = _agent_book_segments(message, scopes)
    for book_scope, tail in book_segments:
        chapter_match = re.search(
            r"第?\s*([一二三四五六七八九十\d]{1,2})\s*章", tail
        )
        chosen = None
        if chapter_match:
            number = _cn_number(chapter_match.group(1))
            chosen = next((
                scope for scope in chapter_scopes
                if scope["compulsory"] == book_scope["compulsory"]
                and scope["chapter_index"] == number
            ), None)
        ids.append((chosen or book_scope)["id"])
    if not ids:
        for scope in sorted(knowledge_scopes, key=lambda item: len(item["label"]), reverse=True):
            if scope["knowledge"] and _agent_phrase_present(message, scope["knowledge"]):
                ids.append(scope["id"])
                break
    if not ids:
        for scope in sorted(chapter_scopes, key=lambda item: len(item["chapter"]), reverse=True):
            if scope["chapter"] and _agent_phrase_present(message, scope["chapter"]):
                ids.append(scope["id"])
                break
    return list(dict.fromkeys(ids))


def explicit_question_count(message):
    matches = [
        match for match in re.finditer(
            r"(?<![第零一二两三四五六七八九十\d])([零一二两三四五六七八九十\d]+)\s*(?:道|题)(?![型目])",
            message,
        ) if not _negated_at(message, match.start())
    ]
    for match in matches:
        if re.search(r"(?:共|一共|总共|合计|选|选题|组|出|加|增加|补充|换|替换)\s*$",
                     message[max(0, match.start() - 8):match.start()]):
            number = _cn_number(match.group(1))
            if number is not None and 1 <= number <= AGENT_MAX_ADDITIONS:
                return number
    if len(matches) == 1:
        number = _cn_number(matches[0].group(1))
        if number is not None and 1 <= number <= AGENT_MAX_ADDITIONS:
            return number
    return None


def _agent_type_mentions(message):
    requested, excluded = _question_type_intents(message)
    return requested, excluded


def _agent_removal_negated(message, start, end):
    before = message[max(0, start - 12):start]
    after = message[end:min(len(message), end + 12)]
    if re.search(
        r"(?:保留|留着|不要|别|无需|不用|勿)\s*(?:把|将)?\s*"
        r"(?:删掉?|删除|删去|去掉|移除|动)?\s*$",
        before,
    ):
        return True
    return bool(re.match(
        r"^\s*(?:不要|别|无需|不用|勿|保留|留着)\s*"
        r"(?:删掉?|删除|删去|去掉|移除|动)?",
        after,
    ))


def _agent_type_removal_requested(message, requested):
    if not requested:
        return False
    for clause in re.split(r"[，。；;,.!?！？]", message):
        if re.search(r"不要|别|无需|不用|勿|保留|留着", clause):
            continue
        if not re.search(r"删|去掉|移除", clause):
            continue
        if any(
            word in clause
            for kind in requested
            for word in _TYPE_WORDS.get(kind, ())
        ):
            return True
    return False


def _agent_removed_ids(message, current_items):
    ids = []
    items = list(current_items or [])
    for match in re.finditer(r"第\s*([一二两三四五六七八九十\d]{1,3})\s*题", message):
        if _agent_removal_negated(message, match.start(), match.end()):
            continue
        number = _cn_number(match.group(1))
        if number and 1 <= number <= len(items):
            ids.append(items[number - 1]["id"])
    for match in re.finditer(r"最后\s*([一二两三四五六七八九十\d]{1,3})\s*(?:道|题)", message):
        if _agent_removal_negated(message, match.start(), match.end()):
            continue
        number = _cn_number(match.group(1)) or 1
        if number > 0:
            ids.extend(item["id"] for item in items[-number:])
    for match in re.finditer(r"前\s*([一二两三四五六七八九十\d]{1,3})\s*(?:道|题)", message):
        if _agent_removal_negated(message, match.start(), match.end()):
            continue
        number = _cn_number(match.group(1)) or 1
        if number > 0:
            ids.extend(item["id"] for item in items[:number])
    requested, _excluded = _agent_type_mentions(message)
    if _agent_type_removal_requested(message, requested):
        ids.extend(item["id"] for item in items if item.get("question_type") in requested)
    return list(dict.fromkeys(ids))


def _agent_difficulty_override(message):
    if re.search(
        r"难度递进|由浅入深|梯度|比例|占比|占\s*\d|基础.{0,10}(?:综合|挑战|压轴|提高)|"
        r"(?:综合|挑战|压轴|提高).{0,10}基础",
        message,
    ):
        return ""
    if re.search(r"强基", message):
        return "qiangji"
    if re.search(r"易错", message):
        return "easy_error"
    if re.search(r"压轴|挑战|更难|难度(?:高|提高|提高一点|增加|提升)|难一点|高难度", message):
        return "challenge"
    if re.search(r"基础|简单|容易", message):
        return "normal"
    return ""


def _clone_blueprint(raw):
    cloned = dict(raw)
    cloned["type_counts"] = dict(raw.get("type_counts") or {})
    if "scores_by_type" in raw:
        cloned["scores_by_type"] = {
            kind: list(scores) for kind, scores in raw["scores_by_type"].items()
        }
    return cloned


def template_paper_blueprint(paper_type, course, *, exam=None, province_group_id=None):
    """Return structured question-count and score blueprints for exam templates."""
    if paper_type == "ap_exam" and isinstance(exam, dict):
        choice_count = exam.get("multiple_choice")
        written_count = exam.get("free_response")
        if type(choice_count) is int and type(written_count) is int:
            return {
                "source": "ap_exam",
                "total_count": choice_count + written_count,
                "type_counts": {},
                "type_groups": {
                    "choice": {"count": choice_count, "question_types": [
                        "single_choice", "multi_choice",
                    ]},
                    "written": {"count": written_count, "question_types": [
                        "detailed_answer", "fill_in_blank",
                    ]},
                },
            }
    if course.get("subject") == "math" and paper_type == "exam_19":
        return _clone_blueprint(_MATH_EXAM_19_BLUEPRINT)
    if course.get("id") == "cn_hs_physics" and (
            paper_type == "physics_exam"
            or (paper_type == "exam" and province_group_id)):
        profile_id = None
        if province_group_id:
            from qsmith.curriculum.physics_groups import (
                PhysicsGroupError, load_physics_groups,
            )
            try:
                groups = load_physics_groups()["groups"]
            except PhysicsGroupError:
                groups = []
            matched = next(
                (row for row in groups if row["id"] == province_group_id), None,
            )
            if matched:
                profile_id = matched.get("exam_profile_id")
        chosen = _CN_PHYSICS_BLUEPRINTS.get(
            profile_id, _CN_PHYSICS_BLUEPRINTS["cn_physics_standard_100"],
        )
        return _clone_blueprint(chosen)
    return None


def resolve_blueprint_type_counts(blueprint, candidates):
    """Fit a soft-quota blueprint to available candidates while keeping total_count."""
    desired = dict((blueprint or {}).get("type_counts") or {})
    if not desired:
        return {}, []
    total_target = int(blueprint.get("total_count") or sum(desired.values()))
    available = Counter(question.question_type for question in candidates)
    if all(available[kind] >= count for kind, count in desired.items()):
        return desired, []
    total_available = sum(available[kind] for kind in QUESTION_TYPES)
    if total_available < total_target:
        return desired, []
    allocated = {
        kind: min(count, available[kind])
        for kind, count in desired.items()
    }
    remaining = {
        kind: max(0, available[kind] - allocated.get(kind, 0))
        for kind in QUESTION_TYPES
    }
    fallback_order = {
        "single_choice": ("multi_choice", "fill_in_blank", "detailed_answer"),
        "multi_choice": ("single_choice", "fill_in_blank", "detailed_answer"),
        "fill_in_blank": ("detailed_answer", "single_choice", "multi_choice"),
        "detailed_answer": ("fill_in_blank", "multi_choice", "single_choice"),
    }
    warnings = []
    for kind, target_count in desired.items():
        shortfall = target_count - allocated.get(kind, 0)
        if shortfall <= 0:
            continue
        substituted = []
        for donor in fallback_order.get(kind, QUESTION_TYPES):
            take = min(shortfall, remaining.get(donor, 0))
            if take <= 0:
                continue
            allocated[donor] = allocated.get(donor, 0) + take
            remaining[donor] -= take
            shortfall -= take
            substituted.append(f"{_TYPE_LABELS_CN.get(donor, donor)}{take}道")
            if shortfall == 0:
                break
        if substituted:
            warnings.append(
                f"当前筛选范围内{_TYPE_LABELS_CN.get(kind, kind)}仅有{available[kind]}道"
                f"（模板标准为{target_count}道），已用{'、'.join(substituted)}补足，"
                f"保持整卷{total_target}题。"
            )
    resolved = {kind: count for kind, count in allocated.items() if count > 0}
    return resolved, warnings


def assign_blueprint_scores(questions, blueprint, *, score_by_id=None, full_rebuild=False):
    """Assign realistic exam scores matching blueprint total_score on full rebuilds."""
    score_by_id = score_by_id or {}
    scores_by_type = (blueprint or {}).get("scores_by_type") or {}
    target_total = (blueprint or {}).get("total_score")
    if not scores_by_type:
        return [
            score_by_id.get(
                question.id, 12 if question.question_type == "detailed_answer" else 5,
            )
            for question in questions
        ]
    if not (full_rebuild and target_total and len(questions) == blueprint.get("total_count")):
        result = []
        for question in questions:
            if question.id in score_by_id:
                result.append(score_by_id[question.id])
                continue
            type_scores = scores_by_type.get(question.question_type)
            if type_scores:
                result.append(int(type_scores[0]))
            else:
                result.append(12 if question.question_type == "detailed_answer" else 5)
        return result

    assigned = [0] * len(questions)
    by_type = {}
    for index, question in enumerate(questions):
        by_type.setdefault(question.question_type, []).append(index)
    for kind, indexes in by_type.items():
        ordered_indexes = sorted(
            indexes,
            key=lambda idx: (
                _DIFFICULTY_ORDER.get(getattr(questions[idx], "difficulty", None), 1),
                idx,
            ),
        )
        template_scores = list(scores_by_type.get(kind) or [])
        fallback_score = (
            template_scores[-1] if template_scores
            else (12 if kind == "detailed_answer" else 5)
        )
        for slot, idx in enumerate(ordered_indexes):
            assigned[idx] = int(
                template_scores[slot] if slot < len(template_scores) else fallback_score
            )
    diff = int(target_total) - sum(assigned)
    if diff != 0:
        written_indexes = [
            idx for idx, question in enumerate(questions)
            if question.question_type == "detailed_answer"
        ] + [
            idx for idx, question in enumerate(questions)
            if question.question_type == "fill_in_blank"
        ]
        adjust_pool = list(reversed(written_indexes)) if written_indexes else list(
            reversed(range(len(questions)))
        )
        step = 1 if diff > 0 else -1
        guard = abs(diff) * max(1, len(adjust_pool)) + len(adjust_pool)
        cursor = 0
        while diff != 0 and guard > 0 and adjust_pool:
            idx = adjust_pool[cursor % len(adjust_pool)]
            cursor += 1
            guard -= 1
            if step < 0 and assigned[idx] <= 1:
                continue
            assigned[idx] += step
            diff -= step
    return assigned


def template_type_counts(blueprint, candidates, requested=None):
    """Allocate a template's broad sections across available question types."""
    groups = (blueprint or {}).get("type_groups") or {}
    if not groups:
        return dict((blueprint or {}).get("type_counts") or {})
    available = Counter(question.question_type for question in candidates)
    if requested:
        if any(available[kind] < count for kind, count in requested.items()):
            return None
        for group in groups.values():
            if sum(requested.get(kind, 0) for kind in group["question_types"]) != group["count"]:
                return None
        return dict(requested)
    required = Counter()
    for group in groups.values():
        remaining = group["count"]
        for question_type in group["question_types"]:
            count = min(remaining, available[question_type])
            if count:
                required[question_type] += count
                remaining -= count
            if not remaining:
                break
        if remaining:
            return None
    return dict(required)


def _agent_clear_filters(message):
    rules = (
        ("curriculum", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}(?:教材|范围|章节|册次|目录)"),
        ("sub_knowledge", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}附加章节"),
        ("knowledge_points", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}知识点"),
        ("question_type", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}题型"),
        ("difficulty", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}难度"),
        ("exam_type", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}(?:真题类型|真题要求)"),
        ("topic", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}专题"),
        ("keyword", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}关键词"),
        ("search_rules", r"(?:不限|不限制|不要限制|清空|清除|忽略).{0,8}(?:关键词条件|搜索条件|排除条件)"),
    )
    selected = {
        key for key, pattern in rules if re.search(pattern, message)
    }
    if "curriculum" in selected:
        selected.update({"sub_knowledge", "knowledge_points"})
    if re.search(r"(?:不限|清空|清除|忽略).{0,4}(?:全部|所有)?(?:筛选|过滤条件)", message):
        selected.update(AGENT_CLEARABLE_FILTERS)
    return [key for key in AGENT_CLEARABLE_FILTERS if key in selected]


def local_paper_agent_plan(
    message, scopes, current_items, *, default_limit=10, blueprint=None,
):
    """Deterministic fallback plan for common chat build/edit requests."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("请输入组卷要求。")
    message = message.strip()
    current_items = list(current_items or [])
    parsed = parse_selection_request(
        {"prompt": message, "limit": default_limit},
        max_count=AGENT_MAX_ADDITIONS,
    )
    scope_ids = resolve_local_agent_scopes(message, scopes)
    remove_ids = _agent_removed_ids(message, current_items)
    build_pattern = (
        r"帮我组|组一份|组一套|组个|重新组|重新选|换一套|另组|"
        r"生成.*(?:试卷|练习)|来(?:一份|一套|个).*(?:试卷|练习|题)"
    )
    append_pattern = r"再加|增加|额外|补充|追加|加\s*[一二两三四五六七八九十\d]+\s*道"
    replace_pattern = r"替换|换掉|更换|换成|改换"
    remove_pattern = r"删掉|删除|删去|去掉|移除"
    replace_words = _agent_action_present(message, replace_pattern)
    remove_words = _agent_action_present(message, remove_pattern)
    append_words = _agent_action_present(message, append_pattern)
    build_words = _agent_action_present(message, build_pattern)
    negated_action = any(
        _agent_action_is_negated(message, pattern)
        for pattern in (
            build_pattern, append_pattern, replace_pattern, remove_pattern,
        )
    )
    explicit_count = explicit_question_count(message)
    requested_types, excluded_types = _agent_type_mentions(message)
    type_counts = dict(parsed.get("type_counts") or {})
    remove_and_add = bool(remove_ids and append_words)
    clear_filters = _agent_clear_filters(message)
    negated_scope = _agent_has_negated_scope(message, scopes)

    intent = "edit"
    replace_current = False
    add_count = 0
    if negated_scope and not scope_ids:
        return {
            "intent": "clarify",
            "replace_current": False,
            "remove_ids": [],
            "add_count": 0,
            "type_counts": {},
            "question_types": [],
            "excluded_question_types": excluded_types,
            "difficulty": "",
            "topic": "",
            "scope_ids": [],
            "clear_filters": clear_filters,
            "title": "",
            "subtitle": "",
            "reply": "请说明要使用的教材范围；被排除的范围不会作为本轮候选题。",
        }
    if build_words:
        intent = "build"
        replace_current = True
        add_count = explicit_count or (
            blueprint["total_count"] if blueprint else default_limit
        )
    elif append_words and not remove_ids:
        intent = "edit"
        add_count = explicit_count or 2
    elif replace_words and not remove_ids:
        return {
            "intent": "clarify",
            "replace_current": False,
            "remove_ids": [],
            "add_count": 0,
            "type_counts": {},
            "question_types": [],
            "excluded_question_types": [],
            "difficulty": "",
            "topic": "",
            "scope_ids": scope_ids,
            "clear_filters": clear_filters,
            "title": "",
            "subtitle": "",
            "reply": "请明确要替换哪一道题，例如“把第 2 题换成一道解答题”。",
        }
    elif remove_ids or replace_words or remove_words:
        intent = "edit"
        add_count = (
            explicit_count or len(remove_ids)
        ) if (replace_words or remove_and_add) else 0
    elif negated_action:
        intent = "edit"
        add_count = 0
    else:
        return {
            "intent": "clarify",
            "replace_current": False,
            "remove_ids": [],
            "add_count": 0,
            "type_counts": {},
            "question_types": [],
            "excluded_question_types": [],
            "difficulty": "",
            "topic": "",
            "scope_ids": scope_ids,
            "clear_filters": clear_filters,
            "title": "",
            "subtitle": "",
            "reply": "请说明要增加、删除或替换哪些题，以及所需的教材范围、题量或题型。",
        }
    if type_counts:
        add_count = sum(type_counts.values())
    elif (replace_current and blueprint and blueprint["type_counts"]
          and not explicit_count):
        type_counts = dict(blueprint["type_counts"])
        add_count = blueprint["total_count"]
    return {
        "intent": intent,
        "replace_current": replace_current,
        "remove_ids": [] if replace_current else remove_ids,
        "add_count": add_count,
        "type_counts": type_counts,
        "question_types": requested_types if not type_counts else [],
        "excluded_question_types": excluded_types,
        "difficulty": _agent_difficulty_override(message),
        "topic": "",
        "scope_ids": scope_ids,
        "clear_filters": clear_filters,
        "title": "",
        "subtitle": "",
        "reply": "",
    }


def normalize_paper_agent_history(value):
    """Keep only bounded text turns from the browser conversation."""
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise ValueError("对话历史格式不正确。")
    result = []
    for item in value[-AGENT_MAX_HISTORY:]:
        if not isinstance(item, dict):
            raise ValueError("对话历史格式不正确。")
        role = item.get("role")
        content = item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            raise ValueError("对话历史格式不正确。")
        content = content.strip()
        if not content:
            continue
        result.append({"role": role, "content": content[:AGENT_MAX_MESSAGE_CHARS]})
    return result
