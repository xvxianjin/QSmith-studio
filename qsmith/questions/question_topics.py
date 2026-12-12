"""Teacher-facing topic resolution shared by library and paper selection."""

from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

from sqlalchemy import exists, false, or_


_TOPIC_CATALOG_PATH = (
    Path(__file__).resolve().parents[1]
    / "resources"
    / "physics"
    / "topics"
    / "topics_high_school_physics.v1.json"
)
_QUERY_FILLERS = re.compile(
    r"^(?:我|我们|老师|学生|想|要|需要|请|帮我|给我|来|练|练习|找|搜|检索|查|看看|"
    r"关于|有关|高中物理|物理|题目|题|专题|专项|问题|模型|相关)+|"
    r"(?:的题目|的题|练习题|专项训练|专题训练|相关题目|相关问题|问题|题目)$"
)
_NON_WORD = re.compile(r"[\s,，;；、。.!！?？:：/\\|（）()\[\]【】<>《》“”\"'_-]+")
_MAX_TOPIC_QUERY_LENGTH = 80
_FUZZY_MIN_LENGTH = 4
_FUZZY_THRESHOLD = 0.72


def _normalize(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = _NON_WORD.sub("", text)
    previous = None
    while text and text != previous:
        previous = text
        text = _QUERY_FILLERS.sub("", text)
    return text


def _catalog_data() -> dict:
    with _TOPIC_CATALOG_PATH.open(encoding="utf-8") as source:
        data = json.load(source)
    if data.get("schema_version") != "qsmith-physics-topics-v1":
        raise ValueError("专题目录版本不受支持")
    topics = data.get("topics")
    if not isinstance(topics, list):
        raise ValueError("专题目录结构无效")
    seen = set()
    for topic in topics:
        if not isinstance(topic, dict):
            raise ValueError("专题项结构无效")
        topic_id = str(topic.get("id") or "").strip()
        name = str(topic.get("name") or "").strip()
        aliases = topic.get("aliases")
        if not topic_id or not name or topic_id in seen:
            raise ValueError("专题 id 或名称无效")
        if not isinstance(aliases, list) or any(
                not isinstance(alias, str) or not alias.strip() for alias in aliases):
            raise ValueError(f"专题 {topic_id} 的别名无效")
        seen.add(topic_id)
    return data


@lru_cache(maxsize=1)
def topic_catalog() -> dict:
    """Return the validated immutable-by-convention catalog payload."""
    return _catalog_data()


def course_topics(course_id: str) -> list[dict]:
    """Return topic records available to the course without copying caller-owned data."""
    data = topic_catalog()
    if course_id not in data["course_knowledge_prefixes"]:
        return []
    return list(data["topics"])


def _best_phrase_match(query: str, phrase: str) -> tuple[float, str]:
    candidate = _normalize(phrase)
    if not query or not candidate:
        return 0.0, ""
    if query == candidate:
        return 1.0, "exact"
    if len(candidate) >= 3 and candidate in query:
        return 0.96, "alias"
    if len(query) >= 3 and query in candidate:
        return 0.9, "partial"
    if min(len(query), len(candidate)) < _FUZZY_MIN_LENGTH:
        return 0.0, ""

    target_length = len(candidate)
    widths = {max(_FUZZY_MIN_LENGTH, target_length - 1), target_length, target_length + 1}
    best = 0.0
    for width in sorted(widths):
        if width > len(query):
            continue
        for start in range(len(query) - width + 1):
            ratio = SequenceMatcher(None, query[start:start + width], candidate).ratio()
            if ratio > best:
                best = ratio
    return (best, "fuzzy") if best >= _FUZZY_THRESHOLD else (0.0, "")


def resolve_topic_query(query: str | None, course_id: str) -> dict:
    """Resolve teacher wording to one or more controlled catalog topics.

    Exact aliases win. If no alias occurs literally, only the best bounded
    fuzzy candidate is used so a one-character variation is useful without
    turning a broad sentence into several unrelated filters.
    """
    raw = str(query or "").strip()
    if len(raw) > _MAX_TOPIC_QUERY_LENGTH:
        raise ValueError(f"专题检索词不能超过 {_MAX_TOPIC_QUERY_LENGTH} 个字符")
    normalized = _normalize(raw)
    if not normalized:
        return {"query": raw, "normalized": "", "status": "empty", "topics": [], "fallback_terms": []}

    exact_matches = []
    fuzzy_matches = []
    for topic in course_topics(course_id):
        phrases = [topic["name"], *topic["aliases"]]
        scored = [(*_best_phrase_match(normalized, phrase), phrase) for phrase in phrases]
        score, kind, _ = max(scored, key=lambda item: item[0])
        if not score:
            continue
        matched_phrases = [{
            "phrase": phrase,
            "normalized": _normalize(phrase),
            "score": phrase_score,
            "match_kind": phrase_kind,
        } for phrase_score, phrase_kind, phrase in scored if phrase_score]
        matched_phrases.sort(key=lambda item: (-item["score"], len(item["normalized"]), item["phrase"]))
        match = {
            "id": topic["id"],
            "name": topic["name"],
            "domain": topic["domain"],
            "aliases": list(topic["aliases"]),
            "score": score,
            "match_kind": kind,
            "matched_phrases": matched_phrases,
        }
        if kind in {"exact", "alias", "partial"}:
            exact_matches.append(match)
        else:
            fuzzy_matches.append(match)

    if exact_matches:
        most_phrase_hits = max(len(item["matched_phrases"]) for item in exact_matches)
        matches = [
            item for item in exact_matches
            if len(item["matched_phrases"]) == most_phrase_hits
        ]
    else:
        matches = sorted(fuzzy_matches, key=lambda item: (-item["score"], item["name"]))[:1]
    matches.sort(key=lambda item: (-item["score"], item["name"]))
    return {
        "query": raw,
        "normalized": normalized,
        "status": "matched" if matches else "unmatched",
        "topics": matches,
        "fallback_terms": [] if matches else [normalized],
    }


def _topic_terms(topic: dict) -> list[str]:
    values = [topic["name"], *topic["aliases"], *topic["facet_terms"]]
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _point_codes(course_id: str, topic: dict) -> list[str]:
    prefix = topic_catalog()["course_knowledge_prefixes"].get(course_id, "")
    if not prefix:
        return []
    return [prefix + slug for slug in topic.get("knowledge_point_slugs", []) if slug]


def topic_filter_recipe(course_id: str, topic: dict) -> dict:
    """Return the shared terms and point codes used to recognize a topic."""
    return {
        "terms": _topic_terms(topic),
        "point_codes": _point_codes(course_id, topic),
    }


def _question_topic_conditions(course_id: str, topic: dict):
    from qsmith.storage.database import (
        KnowledgePoint,
        QuestionKnowledgePoint,
        QuestionTeachingFacet,
    )
    from qsmith.questions.question_search import literal_text_match
    from qsmith.storage.database import Question

    recipe = topic_filter_recipe(course_id, topic)
    terms = recipe["terms"]
    conditions = [
        literal_text_match(Question.tags, term)
        for term in terms
    ]
    point_codes = recipe["point_codes"]
    if point_codes:
        conditions.append(exists().where(
            QuestionKnowledgePoint.question_id == Question.id,
            QuestionKnowledgePoint.point_code.in_(point_codes),
        ))
    conditions.append(exists().where(
        QuestionTeachingFacet.question_id == Question.id,
        QuestionTeachingFacet.course_id == course_id,
        or_(*(QuestionTeachingFacet.content.contains(term, autoescape=True) for term in terms)),
    ))
    return conditions


def _fallback_conditions(course_id: str, terms: list[str]):
    from qsmith.storage.database import (
        KnowledgePoint,
        Question,
        QuestionKnowledgePoint,
        QuestionTeachingFacet,
    )
    from qsmith.questions.question_search import literal_text_match

    conditions = []
    for term in terms:
        conditions.append(literal_text_match(Question.tags, term))
        conditions.append(exists().where(
            QuestionKnowledgePoint.question_id == Question.id,
            KnowledgePoint.code == QuestionKnowledgePoint.point_code,
            or_(
                KnowledgePoint.name.contains(term, autoescape=True),
                KnowledgePoint.original_name.contains(term, autoescape=True),
                KnowledgePoint._aliases.contains(term, autoescape=True),
            ),
        ))
        conditions.append(exists().where(
            QuestionTeachingFacet.question_id == Question.id,
            QuestionTeachingFacet.course_id == course_id,
            QuestionTeachingFacet.content.contains(term, autoescape=True),
        ))
    return conditions


def apply_question_topic_filter(
    query,
    topic: str | None,
    *,
    course_id: str = "cn_hs_math",
    plan: dict | None = None,
):
    """Apply one shared teacher-topic query to library and paper candidates."""
    if not str(topic or "").strip():
        return query
    if not course_topics(course_id):
        from qsmith.questions.question_search import apply_question_topic_filter as exact_filter
        return exact_filter(query, topic)

    plan = plan or resolve_topic_query(topic, course_id)
    conditions = []
    for matched in plan["topics"]:
        topic_record = next(
            item for item in course_topics(course_id) if item["id"] == matched["id"]
        )
        conditions.extend(_question_topic_conditions(course_id, topic_record))
    if not conditions:
        conditions.extend(_fallback_conditions(course_id, plan["fallback_terms"]))
    return query.filter(or_(*conditions) if conditions else false())


def _question_has_topic(
    topic: dict,
    *,
    course_id: str,
    tags: str,
    point_codes: set[str],
    facet_contents: list[str],
) -> tuple[bool, list[str]]:
    terms = [_normalize(term) for term in _topic_terms(topic)]
    tag_text = _normalize(tags)
    matched_by = []
    if tag_text and any(term and term in tag_text for term in terms):
        matched_by.append("topic_tag")
    if point_codes & set(_point_codes(course_id, topic)):
        matched_by.append("knowledge_point")
    if any(
        term and term in _normalize(content)
        for term in terms
        for content in facet_contents
    ):
        matched_by.append("teaching_annotation")
    return bool(matched_by), matched_by


def topic_matches_for_questions(db, course_id: str, question_ids: list[int]) -> dict[int, list[dict]]:
    """Return compact automatic topic labels for visible question summaries."""
    topics = course_topics(course_id)
    if not topics or not question_ids:
        return {}
    from qsmith.storage.database import Question, QuestionKnowledgePoint, QuestionTeachingFacet

    ids = list(dict.fromkeys(int(qid) for qid in question_ids))
    tag_rows = db.query(Question.id, Question.tags).filter(Question.id.in_(ids)).all()
    tags_by_id = {qid: tags or "" for qid, tags in tag_rows}
    points_by_id = {qid: set() for qid in ids}
    for qid, code in db.query(
            QuestionKnowledgePoint.question_id, QuestionKnowledgePoint.point_code,
    ).filter(QuestionKnowledgePoint.question_id.in_(ids)):
        points_by_id[qid].add(code)
    facets_by_id = {qid: [] for qid in ids}
    for qid, content in db.query(
            QuestionTeachingFacet.question_id, QuestionTeachingFacet.content,
    ).filter(
        QuestionTeachingFacet.question_id.in_(ids),
        QuestionTeachingFacet.course_id == course_id,
    ):
        facets_by_id[qid].append(content or "")

    result: dict[int, list[dict]] = {}
    for qid in ids:
        labels = []
        for topic in topics:
            matched, matched_by = _question_has_topic(
                topic,
                course_id=course_id,
                tags=tags_by_id[qid],
                point_codes=points_by_id[qid],
                facet_contents=facets_by_id[qid],
            )
            if matched:
                labels.append({
                    "id": topic["id"],
                    "name": topic["name"],
                    "domain": topic["domain"],
                    "matched_by": matched_by,
                })
        if labels:
            result[qid] = labels
    return result


def topic_catalog_payload(course_id: str, stored_topics: list[str] | None = None) -> dict:
    """Return catalog metadata plus user-created tags in one stable list."""
    catalog = course_topics(course_id)
    known = {topic["name"] for topic in catalog}
    items = [{
        "id": topic["id"],
        "name": topic["name"],
        "domain": topic["domain"],
        "aliases": list(topic["aliases"]),
        "source": "catalog",
    } for topic in catalog]
    for name in sorted(set(stored_topics or []) - known):
        items.append({
            "id": "custom:" + name,
            "name": name,
            "domain": "自定义",
            "aliases": [],
            "source": "question_tag",
        })
    names = [item["name"] for item in items]
    return {"topics": names, "items": items, "total": len(items)}
