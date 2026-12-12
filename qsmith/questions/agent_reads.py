"""Read-only, bounded question access shared by the Agent CLI and HTTP API.

This module deliberately does not import ``database`` or application startup.
Each reader owns one real SQLite read transaction; it never initializes a
schema, seeds catalogues, restores retained assets, or changes stored content.
"""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import stat

from qsmith.curriculum.curriculums import (
    DEFAULT_DIFFICULTIES, DEFAULT_QUESTION_TYPES,
)
from qsmith.curriculum.courses import MATH_COURSE_ID, get_course, normalize_course_id
from qsmith.curriculum.course_curriculum import resolve_curriculum_id
from qsmith.paths import DATABASE_FILE, DATA_BACKUP_DIR, PROJECT_ROOT, UPLOADS_DIR
from qsmith.storage.question_assets import embedded_question_assets
from qsmith.questions.source_comments import strip_source_attribution_comment
from qsmith.curriculum.sub_knowledge import detect_curriculum_version


PROFILES = ("candidate", "teaching", "evidence")
MAX_BATCH_SIZE = 100
MAX_IMAGE_HASH_BYTES = 32 * 1024 * 1024
MAX_IMAGE_HASH_BYTES_TOTAL = 64 * 1024 * 1024
MAX_TEACHING_TERMS = 8
_QUERY_SEPARATORS = re.compile(
    r"帮我|请给我|我想|想要|想练|希望|找一些|找几道|练一练|练习|复习|训练|题目|的题|"
    r"一些|相关|关于|同时|并且|以及|然后|请|找|求|后|[,，。;；!?！？、\s]+"
)
_QUERY_EXCLUSIONS = re.compile(r"(?:不要|排除|不含|不涉及|不包括|避免)([^,，。;；!?！？]+)")
_QUERY_NOISE = frozenset({"题", "一下", "看看", "内容", "问题", "练练", "有关", "这个", "那个", "需要"})
_AUDIT_FIELDS = ("scope", "evidence_source", "evidence", "reason", "origin")


class AgentReadError(RuntimeError):
    """A safe diagnostic which contains no local database or credential path."""


def _json(value, default):
    if value is None or value == "":
        return default
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return default


def _text(value, name, maximum=500):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ValueError(f"{name} 必须是不超过 {maximum} 字符的文本")
    return value.strip()


def _integer(value, name, minimum=1, maximum=2**63 - 1):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value


def _ids(values):
    if not isinstance(values, (list, tuple)) or not values or len(values) > MAX_BATCH_SIZE:
        raise ValueError(f"题目 ID 必须是 1 至 {MAX_BATCH_SIZE} 项的数组")
    result = []
    for value in values:
        value = _integer(value, "题目 ID")
        if value in result:
            raise ValueError("题目 ID 不能重复")
        result.append(value)
    return result


def _like(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_text(value):
    decoded = _json(value, value)
    return decoded if isinstance(decoded, str) else json.dumps(decoded, ensure_ascii=False)


class AgentReader:
    """Use as a context manager. Paths are injected by trusted local callers."""

    def __init__(self, db_path=DATABASE_FILE, *, uploads_dir=UPLOADS_DIR,
                 metadata_path=None, active_version_code=None, include_local_paths=False,
                 course_id=MATH_COURSE_ID):
        self.course_id = normalize_course_id(course_id)
        self.course = get_course(self.course_id)
        self.db_path = Path(db_path).resolve()
        self.uploads_dir = Path(uploads_dir).resolve()
        self.uploads_url_prefix = "static/test_uploads" if self.uploads_dir.name == "test_uploads" else "static/uploads"
        self.metadata_path = Path(metadata_path) if metadata_path is not None else (
            DATA_BACKUP_DIR / "custom_metadata.json" if self.db_path == DATABASE_FILE.resolve()
            else self.db_path.parent / "data_backup" / "custom_metadata.json"
        )
        self._active_version = active_version_code
        self.include_local_paths = bool(include_local_paths)
        self.connection = None
        self._sequences = None
        self._code_aliases = None

    def __enter__(self):
        if self.connection is not None:
            raise AgentReadError("读取会话已经打开")
        if not self.db_path.is_file():
            raise FileNotFoundError("题库数据库不存在；只读查询不会创建数据库")
        try:
            self.connection = sqlite3.connect(
                self.db_path.as_uri() + "?mode=ro", uri=True, timeout=5, isolation_level=None,
            )
            self.connection.row_factory = sqlite3.Row
            self.connection.create_function(
                "agent_json_text", 1,
                _json_text,
                deterministic=True,
            )
            self.connection.execute("PRAGMA query_only=ON")
            self.connection.execute("BEGIN")
            self._sequences = None
            self._catalog_fingerprint = None
            self.tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if "questions" not in self.tables:
                raise AgentReadError("当前文件不是可读取的题库：缺少 questions 表")
            self.columns = {row[1] for row in self.connection.execute("PRAGMA table_info(questions)")}
            self._table_columns = {"questions": self.columns}
            if not {"id", "content"}.issubset(self.columns):
                raise AgentReadError("题库结构不兼容；只读查询不会迁移数据库")
            try:
                self.metadata = (json.loads(self.metadata_path.read_text(encoding="utf-8"))
                                 if self.course_id == MATH_COURSE_ID else {})
                if not isinstance(self.metadata, dict):
                    self.metadata = {}
            except (OSError, ValueError):
                self.metadata = {}
            self.active_version_code = resolve_curriculum_id(
                self.course,
                self._active_version if self.course_id == MATH_COURSE_ID else None,
                math_version=detect_curriculum_version(self.metadata),
            )
            return self
        except Exception:
            self.close()
            raise

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        if self.connection is not None:
            try:
                self.connection.rollback()
            finally:
                self.connection.close()
                self.connection = None

    def _execute(self, statement, params=()):
        if self.connection is None:
            raise AgentReadError("请在 with AgentReader(...) 读取会话中执行查询")
        return self.connection.execute(statement, params)

    def _version(self, version_code):
        return resolve_curriculum_id(self.course, version_code or self.active_version_code)

    def _scope(self, table="questions", alias=""):
        """Legacy tables without ownership belong exclusively to mathematics."""
        if table not in self._table_columns:
            self._table_columns[table] = {
                row[1] for row in self._execute(f"PRAGMA table_info({table})")
            }
        if "course_id" not in self._table_columns[table]:
            return ("1=1" if self.course_id == MATH_COURSE_ID else "0=1"), []
        prefix = alias + "." if alias else ""
        return f"{prefix}course_id=?", [self.course_id]

    def _sequence_map(self):
        if self._sequences is None:
            order = "COALESCE(display_order,id),id" if "display_order" in self.columns else "id"
            scope, params = self._scope()
            self._sequences = {row[0]: index for index, row in enumerate(
                self._execute(f"SELECT id FROM questions WHERE {scope} ORDER BY {order}", params), 1
            )}
        return self._sequences

    def _has(self, *tables):
        return all(table in self.tables for table in tables)

    def _enum(self, field, metadata_key, defaults):
        scope, params = self._scope()
        labels = {item["value"]: item.get("label", item["value"]) for item in defaults}
        configured = self.metadata.get(metadata_key, [])
        if isinstance(configured, list):
            labels.update({item["value"]: item.get("label", item["value"])
                           for item in configured if isinstance(item, dict)
                           and isinstance(item.get("value"), str)
                           and isinstance(item.get("label", item["value"]), str)})
        counts = {row[0]: row[1] for row in self._execute(
            f"SELECT {field},COUNT(*) FROM questions WHERE {scope} GROUP BY {field}", params,
        )} if field in self.columns else {}
        return [{"value": value, "label": labels.get(value, value), "count": counts.get(value, 0)}
                for value in dict.fromkeys([*labels, *counts]) if value is not None]

    def capabilities(self):
        scope, params = self._scope()
        return {
            "course_id": self.course_id,
            "read_only": True, "schema_version": self._execute("PRAGMA user_version").fetchone()[0],
            "total_questions": self._execute("SELECT COUNT(*) FROM questions WHERE " + scope, params).fetchone()[0],
            "active_version_code": self.active_version_code,
            "curriculum_versions": [{"value": item["id"], "label": item["name"]}
                                    for item in self.course["curriculums"]],
            "question_types": self._enum("question_type", "question_types", DEFAULT_QUESTION_TYPES),
            "difficulties": self._enum("difficulty", "difficulties", DEFAULT_DIFFICULTIES),
            "profiles": list(PROFILES), "default_page_size": 20, "max_page_size": 100,
            "max_batch_size": MAX_BATCH_SIZE,
            "knowledge_points_available": self._has("knowledge_points", "question_knowledge_points"),
            "curriculum_mappings_available": self._has("question_curriculums"),
            "query_is_literal": True,
            "identity_note": "id 是当前题库内的题目身份；seq_num 是随增删和整理顺序变化的展示序号",
            "quality_note": "has_answer 仅表示有答案；知识点标注状态不证明题文或答案已核验",
            "content_sources_note": "逐题 source 保留具体出处；公共资料来源声明见 qsmith/resources/content_sources.json",
        }

    def _point_codes(self, codes):
        if codes is None:
            return []
        if isinstance(codes, str) or not isinstance(codes, (list, tuple)) or len(codes) > 64:
            raise ValueError("知识点编码必须是不超过64项的数组")
        normalized = []
        for value in codes:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("知识点编码必须是非空文本")
            normalized.append(self._canonical_point_code(_text(value, "知识点编码", 100)))
        return list(dict.fromkeys(normalized))

    def _canonical_point_code(self, code):
        """Reuse the catalogue's shipped identity aliases without seeding it."""
        if self.course_id != MATH_COURSE_ID:
            return code
        if self._code_aliases is None:
            path = PROJECT_ROOT / "qsmith" / "resources" / "knowledge_points.json"
            try:
                resource = json.loads(path.read_text(encoding="utf-8"))
                aliases = resource.get("source_code_aliases", {})
                self._code_aliases = aliases if isinstance(aliases, dict) else {}
            except (OSError, ValueError, AttributeError):
                self._code_aliases = {}
        return self._code_aliases.get(code, code)

    def _knowledge_sql(self, query, version_code, compulsory, chapter, knowledge):
        if not self._has("knowledge_points"):
            raise AgentReadError("当前题库没有独立知识点目录；请使用正文或教材分类检索")
        scope, params = self._scope("knowledge_points", "k")
        clauses = [scope]
        if query:
            if query.startswith("#"):
                clauses.append("k.code=?")
                params.append(self._canonical_point_code(query[1:].strip()))
            else:
                clauses.append("(" + " OR ".join(f"{field} LIKE ? ESCAPE '\\'"
                               for field in ("k.code", "k.name", "k.original_name", "agent_json_text(k.aliases)")) + ")")
                params.extend([_like(query)] * 4)
        paths = {"compulsory": compulsory, "chapter": chapter, "knowledge": knowledge}
        paths = {key: _text(value, key, 100) for key, value in paths.items() if value}
        if paths:
            if not self._has("knowledge_point_curriculums"):
                raise AgentReadError("当前题库没有知识点教材关联")
            path_sql = " AND ".join(f"p.{key}=?" for key in paths)
            path_scope, path_params = self._scope("knowledge_point_curriculums", "p")
            clauses.append("EXISTS(SELECT 1 FROM knowledge_point_curriculums p WHERE "
                           "p.point_code=k.code AND " + path_scope +
                           " AND p.version_code=? AND " + path_sql + ")")
            params.extend([*path_params, version_code, *paths.values()])
        return " AND ".join(clauses) or "1=1", params

    def knowledge_points(self, query="", version_code=None, compulsory="", chapter="", knowledge="",
                         limit=20, offset=0):
        query = _text(query, "知识点搜索", 200)
        limit = _integer(limit, "目录返回条数", 1, 100)
        offset = _integer(offset, "目录偏移", 0)
        version = self._version(version_code)
        where, params = self._knowledge_sql(query, version, compulsory, chapter, knowledge)
        total = self._execute("SELECT COUNT(*) FROM knowledge_points k WHERE " + where, params).fetchone()[0]
        rows = self._execute("SELECT k.* FROM knowledge_points k WHERE " + where +
                             " ORDER BY k.name,k.code LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["aliases"] = _json(item.get("aliases"), [])
            item["curriculum_paths"] = self._point_paths(item["code"])
            items.append(item)
        return {"items": items, "total": total, "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None,
                "truncated": offset + len(items) < total, "version_code": version,
                "course_id": self.course_id}

    def _point_paths(self, code):
        if not self._has("knowledge_point_curriculums"):
            return []
        fields = "version_code,compulsory,chapter,knowledge,reference_section,level"
        scope, params = self._scope("knowledge_point_curriculums")
        return [dict(row) for row in self._execute(
            f"SELECT {fields} FROM knowledge_point_curriculums WHERE {scope} AND point_code=? ORDER BY id",
            [*params, code],
        )]

    def association_group(self, question_id):
        question_id = _integer(question_id, "关联题目 ID")
        if "association_group_id" not in self.columns:
            return None
        scope, params = self._scope()
        row = self._execute("SELECT association_group_id FROM questions WHERE " + scope + " AND id=?",
                            [*params, question_id]).fetchone()
        return str(row[0] or "").strip() or None if row else None

    def search(self, query="", source="", compulsory="", chapter="", knowledge="",
               knowledge_point_codes=None, knowledge_query="", knowledge_point_mode="any",
               knowledge_point_role="main", knowledge_point_status="all", qtype="", difficulty="",
               page=1, page_size=20, related_to=None, profile="candidate", include_answers=False,
               sort="desc", version_code=None, include_seq_num=True, teaching_query=""):
        profile = self._profile(profile)
        page = _integer(page, "页码")
        page_size = _integer(page_size, "每页条数", 1, 100)
        version = self._version(version_code)
        query, source = _text(query, "关键词"), _text(source, "来源")
        knowledge_query = _text(knowledge_query, "知识点名称", 200)
        teaching_query = _text(teaching_query, "教学目标")
        if knowledge_point_mode not in {"any", "all"}:
            raise ValueError("知识点匹配方式必须是 any 或 all")
        if knowledge_point_role not in {"main", "auxiliary", "all"}:
            raise ValueError("知识点角色必须是 main、auxiliary 或 all")
        if knowledge_point_status not in {"all", "confirmed", "suggested"}:
            raise ValueError("知识点状态必须是 all、confirmed 或 suggested")
        scope, params = self._scope(alias="q")
        clauses, resolved_points = [scope], []
        teaching_plan = None
        score_sql, score_params = "0", []
        if teaching_query:
            teaching_plan = self._teaching_plan(teaching_query)
            teaching_where, teaching_params, score_sql, score_params = self._teaching_filter(teaching_plan)
            topic_fallback = teaching_plan.pop("_topic_fallback", None)
            topic_preferred = teaching_plan.pop("_topic_preferred", False)
            if topic_fallback:
                detailed_match = None if topic_preferred else self._execute(
                    "SELECT 1 FROM questions q WHERE " + scope + " AND " + teaching_where + " LIMIT 1",
                    [*params, *teaching_params],
                ).fetchone()
                if topic_preferred or not detailed_match:
                    teaching_plan = topic_fallback
                    teaching_where, teaching_params, score_sql, score_params = self._teaching_filter(teaching_plan)
            clauses.append(teaching_where)
            params.extend(teaching_params)
        if query:
            fields = [field for field in ("category_compulsory", "category_chapter", "category_knowledge",
                      "content", "source", "tags", "answer_markdown", "review") if field in self.columns]
            clauses.append("(" + " OR ".join(f"q.{field} LIKE ? ESCAPE '\\'" for field in fields) + ")")
            params.extend([_like(query)] * len(fields))
        if source:
            clauses.append("q.source LIKE ? ESCAPE '\\'")
            params.append(_like(source))
        for field, value in (("question_type", qtype), ("difficulty", difficulty)):
            if value:
                clauses.append(f"q.{field}=?")
                params.append(_text(value, field, 100))
        path = {key: _text(value, key, 100) for key, value in
                (("compulsory", compulsory), ("chapter", chapter), ("knowledge", knowledge)) if value}
        if path:
            if version == self.active_version_code:
                clauses.extend(f"q.category_{field}=?" for field in path)
                params.extend(path.values())
            elif self._has("question_curriculums"):
                mapping_scope, mapping_params = self._scope("question_curriculums", "c")
                clauses.append("EXISTS(SELECT 1 FROM question_curriculums c WHERE c.question_id=q.id "
                               "AND " + mapping_scope + " AND c.version_code=? AND " +
                               " AND ".join(f"c.{field}=?" for field in path) + ")")
                params.extend([*mapping_params, version, *path.values()])
            else:
                raise AgentReadError("当前题库没有指定教材版本的定位；不会切换全局教材设置")
        codes = self._point_codes(knowledge_point_codes)
        if codes or knowledge_query:
            if not self._has("knowledge_points", "question_knowledge_points"):
                raise AgentReadError("当前题库没有独立知识点标注")
            if knowledge_query:
                point_where, point_params = self._knowledge_sql(knowledge_query, version, "", "", "")
                resolved_points = [dict(row) for row in self._execute(
                    "SELECT k.code,k.name FROM knowledge_points k WHERE " + point_where + " ORDER BY k.name,k.code",
                    point_params,
                )]
                if len(resolved_points) > 64:
                    raise ValueError("知识点名称匹配超过64项，请先查询目录并选择明确编码")
                if not resolved_points:
                    clauses.append("0=1")
            explicit = list(codes)
            resolved_codes = [point["code"] for point in resolved_points]
            code_groups = []
            if explicit:
                code_groups.extend([[code] for code in explicit] if knowledge_point_mode == "all" else [explicit])
            if resolved_codes:
                # A broad name is a set of alternatives, even in explicit all-mode.
                code_groups.append(resolved_codes)
            for group in code_groups:
                placeholders = ",".join("?" for _ in group)
                restriction = f"r.point_code IN ({placeholders})"
                group_params = list(group)
                if knowledge_point_role != "all":
                    restriction += " AND r.role=?"
                    group_params.append(knowledge_point_role)
                if knowledge_point_status != "all":
                    restriction += " AND r.status=?"
                    group_params.append(knowledge_point_status)
                point_scope, point_params = self._scope("knowledge_points", "k")
                clauses.append("EXISTS(SELECT 1 FROM question_knowledge_points r "
                               "JOIN knowledge_points k ON k.code=r.point_code "
                               "WHERE r.question_id=q.id AND " + point_scope + " AND " + restriction + ")")
                params.extend([*point_params, *group_params])
        related_status = None
        if related_to is not None:
            related_to = _integer(related_to, "关联题目 ID")
            related_scope, related_params = self._scope()
            exists = self._execute("SELECT 1 FROM questions WHERE " + related_scope + " AND id=?",
                                   [*related_params, related_to]).fetchone()
            group = self.association_group(related_to)
            related_status = "not_found" if not exists else ("no_group" if not group else "found")
            if group:
                clauses.append("q.association_group_id=? AND q.id!=?")
                params.extend([group, related_to])
            else:
                clauses.append("0=1")
        where = " AND ".join(clauses) or "1=1"
        total = self._execute("SELECT COUNT(*) FROM questions q WHERE " + where, params).fetchone()[0]
        order = self._order(sort)
        if teaching_query and self._has("question_annotation_states"):
            state_scope, state_params = self._scope("question_annotation_states", "a")
            # Use saved review metadata for paging. Actual source/image freshness
            # is checked only for the bounded result page, never for the full bank.
            order = ("EXISTS(SELECT 1 FROM question_annotation_states a WHERE a.question_id=q.id AND "
                     + state_scope + " AND a.state='reviewed' AND a.review_status='approved') DESC," + order)
        else:
            state_params = []
        if teaching_query:
            order = "agent_relevance DESC," + order
        rows = self._execute("SELECT q.*" + ("," + score_sql + " AS agent_relevance" if teaching_query else "") +
                             " FROM questions q WHERE " + where + " ORDER BY " + order +
                             " LIMIT ? OFFSET ?", [*score_params, *params, *state_params, page_size, (page - 1) * page_size]).fetchall()
        items = self._project_rows(rows, profile, include_answers, version, include_seq_num,
                                   teaching_terms=teaching_plan["terms"] if teaching_plan else [])
        matched_codes = set(codes) | {point["code"] for point in resolved_points}
        for item, row in zip(items, rows):
            reasons = []
            if query:
                reasons.extend({"field": field, "query": query} for field in
                               ("category_compulsory", "category_chapter", "category_knowledge", "content",
                                "source", "tags", "answer_markdown", "review")
                               if field in row.keys() and query.casefold() in str(row[field] or "").casefold())
            if source:
                reasons.append({"field": "source", "query": source})
            if matched_codes:
                reasons.extend({"field": "knowledge_points", "code": point["code"], "name": point["name"]}
                               for point in item["knowledge_points"] if point["code"] in matched_codes)
            if teaching_plan:
                item["teaching_relevance"] = row["agent_relevance"]
            item["match_reasons"] = reasons
        if teaching_query:
            items.sort(key=lambda item: (
                -item["teaching_relevance"],
                not (item["teaching_evidence"]["annotation_state"]["review_status"] == "approved"
                     and item["teaching_evidence"]["annotation_state"]["state"] == "reviewed"),
                bool(item["teaching_evidence"]["annotation_state"]["stale"]),
            ))
        result = {"items": items, "total": total, "page": page, "page_size": page_size,
                  "total_pages": max(1, (total + page_size - 1) // page_size),
                  "next_page": page + 1 if page * page_size < total else None,
                  "truncated": page * page_size < total, "profile": profile,
                  "version_code": version, "active_version_code": self.active_version_code,
                  "resolved_knowledge_points": resolved_points, "course_id": self.course_id}
        if teaching_query or profile != "candidate":
            result["teaching_index"] = self._teaching_index()
        if teaching_query:
            result["teaching_order"] = "relevance_then_saved_review_then_page_freshness"
            result["teaching_query_plan"] = teaching_plan
        if related_to is not None:
            result.update(related_to=related_to, related_status=related_status)
        return result

    def _teaching_plan(self, query):
        """Resolve a bounded local query against saved vocabulary, not a model."""
        excluded = []
        def exclude(match):
            excluded.extend(part for part in _QUERY_SEPARATORS.split(match.group(1)) if len(part) >= 2)
            return " "
        positive = _QUERY_EXCLUSIONS.sub(exclude, query)
        from qsmith.questions.question_topics import resolve_topic_query
        topic_resolution = resolve_topic_query(positive, self.course_id)
        topic_matches = topic_resolution["topics"]
        topic_phrase_hits = [
            hit
            for match in topic_matches
            for hit in match.get("matched_phrases", [])
        ]
        exact_topic_hits = [
            hit for hit in topic_phrase_hits if hit["match_kind"] != "fuzzy"
        ]
        prefer_topic = any(
            hit["normalized"] == topic_resolution["normalized"]
            and hit["phrase"] == match["name"]
            for match in topic_matches
            for hit in match.get("matched_phrases", [])
        )
        use_topic = (
            bool(topic_matches)
            and (
                len(exact_topic_hits) >= 2
                or (len(topic_resolution["normalized"]) <= 8
                    and any(hit["match_kind"] == "fuzzy" for hit in topic_phrase_hits))
                or any(hit["normalized"] == topic_resolution["normalized"]
                       and len(hit["normalized"]) <= 8
                       for hit in exact_topic_hits)
            )
        )
        topic_fallback = None
        if use_topic:
            topic_fallback = {
                "status": "recognized",
                "strategy": "topic_catalog_alias",
                "terms": list(dict.fromkeys(match["name"] for match in topic_matches)),
                "excluded_terms": list(dict.fromkeys(excluded))[:8],
                "recognized_points": [],
                "unrecognized_terms": [],
                "truncated": False,
                "combination": "matched_topics_any",
                "semantic_inference": False,
                "matched_topics": topic_matches,
            }
        segments = [part for part in _QUERY_SEPARATORS.split(positive)
                    if len(part) >= 2 and part not in _QUERY_NOISE]
        candidates = []
        for segment in segments:
            # The whole sentence is never used as a LIKE pattern. Only bounded
            # literal sub-phrases are offered to the saved vocabulary, so a
            # teaching goal cannot degrade into a generic full-text keyword
            # search when no saved annotation recognises it.
            for run in re.findall(r"[\u3400-\u9fff]+|[A-Za-z0-9][A-Za-z0-9:_-]+", segment):
                if run.isascii():
                    candidates.append(run)
                else:
                    candidates.extend(run[start:start + size] for size in range(min(8, len(run)), 1, -1)
                                      for start in range(len(run) - size + 1))
        candidates = [term for term in candidates if term not in _QUERY_NOISE]
        candidates = list(dict.fromkeys(candidates))[:96]
        points = []
        if self._has("knowledge_points"):
            scope, params = self._scope("knowledge_points")
            points = [dict(row) for row in self._execute(
                "SELECT code,name,original_name,aliases FROM knowledge_points WHERE " + scope +
                " ORDER BY code LIMIT 5001", params,
            )]
        catalog_truncated = len(points) > 5000
        points = points[:5000]
        matched_points = defaultdict(list)
        for point in points:
            labels = [point["code"] or "", point["name"] or "", point["original_name"] or "",
                      *_json(point["aliases"], [])]
            labels = [label.casefold() for label in labels if isinstance(label, str)]
            for term in candidates:
                if any(term.casefold() in label for label in labels):
                    matched_points[term].append({"code": point["code"], "name": point["name"]})
        recognized = set(matched_points)
        # A term may describe a saved method/condition without naming a taxonomy
        # point. Confirm it through SQLite, without loading question bodies.
        if candidates:
            values = ",".join("(?,?)" for _ in candidates)
            table_params = [value for term in candidates for value in (term, _like(term))]
            tests, test_params = [], []
            if self._has("question_teaching_facets"):
                scope, scoped = self._scope("question_teaching_facets", "f")
                qscope, qparams = self._scope(alias="owner")
                tests.append("EXISTS(SELECT 1 FROM question_teaching_facets f JOIN questions owner ON owner.id=f.question_id "
                             "WHERE " + scope + " AND " + qscope + " AND f.content LIKE terms.pattern ESCAPE '\\')")
                test_params.extend([*scoped, *qparams])
            if self._has("knowledge_points", "question_knowledge_points"):
                scope, scoped = self._scope("knowledge_points", "k")
                qscope, qparams = self._scope(alias="owner")
                tests.append("EXISTS(SELECT 1 FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code "
                             "JOIN questions owner ON owner.id=r.question_id WHERE " + scope + " AND " + qscope +
                             " AND (" + " OR ".join("agent_json_text(r." + field + ") LIKE terms.pattern ESCAPE '\\'"
                                                     for field in ("scope", "evidence", "reason")) + "))")
                test_params.extend([*scoped, *qparams])
            if tests:
                recognized.update(row[0] for row in self._execute(
                    f"WITH terms(term,pattern) AS (VALUES {values}) SELECT term FROM terms WHERE " + " OR ".join(tests),
                    [*table_params, *test_params],
                ))
        # Longest saved phrases suppress their own shorter n-grams. Independent
        # phrases remain separate AND constraints; exclusions are never synonyms.
        terms = []
        for term in sorted(recognized, key=lambda item: (-len(item), candidates.index(item))):
            if not any(term.casefold() in existing.casefold() for existing in terms):
                terms.append(term)
        truncated = len(terms) > MAX_TEACHING_TERMS or len(set(candidates)) == 96 or len(excluded) > 8
        terms = terms[:MAX_TEACHING_TERMS]
        resolved = {}
        for term in terms:
            if len(matched_points.get(term, [])) > 8:
                truncated = True
            for point in matched_points.get(term, [])[:8]:
                item = resolved.setdefault(point["code"], {**point, "matched_terms": []})
                item["matched_terms"].append(term)
        plan = {
            "status": "recognized" if terms else "no_recognized_terms",
            "strategy": "saved_vocabulary_and_literal_fragments",
            "terms": terms, "excluded_terms": list(dict.fromkeys(excluded))[:8],
            "recognized_points": list(resolved.values()),
            "unrecognized_terms": [segment for segment in segments if not any(term in segment for term in terms)],
            "truncated": truncated or catalog_truncated,
            "combination": "all_terms", "semantic_inference": False,
        }
        if topic_fallback:
            plan["_topic_fallback"] = topic_fallback
            plan["_topic_preferred"] = prefer_topic
        return plan

    def _topic_recipes(self, plan):
        from qsmith.questions.question_topics import course_topics, topic_filter_recipe
        topics = {topic["id"]: topic for topic in course_topics(self.course_id)}
        return [
            topic_filter_recipe(self.course_id, topics[match["id"]])
            for match in plan.get("matched_topics", [])
            if match["id"] in topics
        ]

    def _topic_where(self, plan):
        topic_clauses, topic_params = [], []
        for recipe in self._topic_recipes(plan):
            alternatives, params = [], []
            terms = recipe["terms"]
            if "tags" in self.columns and terms:
                alternatives.append("(" + " OR ".join(
                    "q.tags LIKE ? ESCAPE '\\'" for _ in terms
                ) + ")")
                params.extend(_like(term) for term in terms)
            if recipe["point_codes"] and self._has("question_knowledge_points"):
                placeholders = ",".join("?" for _ in recipe["point_codes"])
                alternatives.append(
                    "EXISTS(SELECT 1 FROM question_knowledge_points r "
                    "WHERE r.question_id=q.id AND r.point_code IN (" + placeholders + "))"
                )
                params.extend(recipe["point_codes"])
            if terms and self._has("question_teaching_facets"):
                scope, scoped = self._scope("question_teaching_facets", "f")
                alternatives.append(
                    "EXISTS(SELECT 1 FROM question_teaching_facets f "
                    "WHERE f.question_id=q.id AND " + scope + " AND (" +
                    " OR ".join("f.content LIKE ? ESCAPE '\\'" for _ in terms) + "))"
                )
                params.extend([*scoped, *(_like(term) for term in terms)])
            if alternatives:
                topic_clauses.append("(" + " OR ".join(alternatives) + ")")
                topic_params.extend(params)
        return "(" + " OR ".join(topic_clauses or ["0=1"]) + ")", topic_params

    def _topic_score(self, plan):
        pieces, params = [], []
        for recipe in self._topic_recipes(plan):
            terms = recipe["terms"]
            if "tags" in self.columns and terms:
                pieces.append("10*CASE WHEN (" + " OR ".join(
                    "q.tags LIKE ? ESCAPE '\\'" for _ in terms
                ) + ") THEN 1 ELSE 0 END")
                params.extend(_like(term) for term in terms)
            if recipe["point_codes"] and self._has("question_knowledge_points"):
                placeholders = ",".join("?" for _ in recipe["point_codes"])
                pieces.append(
                    "8*EXISTS(SELECT 1 FROM question_knowledge_points r "
                    "WHERE r.question_id=q.id AND r.point_code IN (" + placeholders + "))"
                )
                params.extend(recipe["point_codes"])
            if terms and self._has("question_teaching_facets"):
                scope, scoped = self._scope("question_teaching_facets", "f")
                pieces.append(
                    "COALESCE((SELECT MAX(CASE f.facet_type WHEN 'core' THEN 10 "
                    "WHEN 'method' THEN 8 WHEN 'condition' THEN 6 ELSE 4 END) "
                    "FROM question_teaching_facets f WHERE f.question_id=q.id AND " +
                    scope + " AND (" +
                    " OR ".join("f.content LIKE ? ESCAPE '\\'" for _ in terms) + ")),0)"
                )
                params.extend([*scoped, *(_like(term) for term in terms)])
        return "(" + "+".join(pieces) + ")" if pieces else "0", params

    def _context_where(self, term):
        fields = [field for field in ("content", "answer_markdown", "review", "source", "tags")
                  if field in self.columns]
        return ("(" + " OR ".join(f"q.{field} LIKE ? ESCAPE '\\'" for field in fields) + ")",
                [_like(term)] * len(fields))

    def _teaching_filter(self, plan):
        if plan["status"] == "no_recognized_terms":
            # Exclusions only refine a positive teaching goal; they must not
            # turn an otherwise unrecognized sentence into a broad bank query.
            return "0=1", [], "0", []
        clauses, params, scores, score_params = [], [], [], []
        if plan.get("matched_topics"):
            topic_where, topic_values = self._topic_where(plan)
            clauses.append(topic_where)
            params.extend(topic_values)
            score, score_values = self._topic_score(plan)
            scores.append(score)
            score_params.extend(score_values)
        else:
            for term in plan["terms"]:
                codes = [point["code"] for point in plan["recognized_points"] if term in point["matched_terms"]]
                saved, saved_values = self._teaching_where(term, codes)
                clauses.append(saved)
                params.extend(saved_values)
                score, score_values = self._teaching_score(term, codes)
                scores.append(score)
                score_params.extend(score_values)
        for term in plan["excluded_terms"]:
            saved, saved_values = self._teaching_where(term)
            context, context_values = self._context_where(term)
            clauses.append("NOT (" + saved + " OR " + context + ")")
            params.extend([*saved_values, *context_values])
        if not clauses:
            # A teaching query that matches no saved vocabulary is a valid empty
            # result. Returning an empty SQL fragment would leave a trailing
            # "AND" in the caller and turn the expected empty page into a 503.
            return "0=1", params, "0", score_params
        return " AND ".join(clauses), params, "+".join(scores) or "0", score_params

    def _teaching_score(self, term, codes):
        pieces, params = [], []
        if self._has("knowledge_points", "question_knowledge_points"):
            scope, scope_values = self._scope("knowledge_points", "k")
            fields = [("k.name", 8), ("k.original_name", 8), ("agent_json_text(k.aliases)", 7)]
            for field, weight in fields:
                pieces.append(f"{weight}*EXISTS(SELECT 1 FROM question_knowledge_points r JOIN knowledge_points k "
                              "ON k.code=r.point_code WHERE r.question_id=q.id AND " + scope +
                              f" AND {field} LIKE ? ESCAPE '\\')")
                params.extend([*scope_values, _like(term)])
            if codes:
                pieces.append("5*EXISTS(SELECT 1 FROM question_knowledge_points r JOIN knowledge_points k "
                              "ON k.code=r.point_code WHERE r.question_id=q.id AND " + scope +
                              " AND r.point_code IN (" + ",".join("?" for _ in codes) + "))")
                params.extend([*scope_values, *codes])
        if self._has("question_teaching_facets"):
            scope, scope_values = self._scope("question_teaching_facets", "f")
            pieces.append("COALESCE((SELECT MAX(CASE f.facet_type WHEN 'core' THEN 10 WHEN 'method' THEN 8 "
                          "WHEN 'condition' THEN 6 ELSE 4 END) FROM question_teaching_facets f "
                          "WHERE f.question_id=q.id AND " + scope + " AND f.content LIKE ? ESCAPE '\\'),0)")
            params.extend([*scope_values, _like(term)])
        return "(" + "+".join(pieces) + ")" if pieces else "0", params

    def _teaching_index(self):
        available = self._has("knowledge_points")
        scope, params = self._scope("knowledge_points")
        total = (self._execute("SELECT COUNT(*) FROM knowledge_points WHERE " + scope, params).fetchone()[0]
                 if available else 0)
        return {"status": ("unavailable" if not available else "ready" if total else "empty_catalog"),
                "catalog_total": total,
                "annotation_states_available": self._has("question_annotation_states"),
                "facets_available": self._has("question_teaching_facets")}

    def _teaching_where(self, query, codes=()):
        """Literal recall over saved annotations; no inferred labels or model calls."""
        alternatives, params = [], []
        if self._has("knowledge_points", "question_knowledge_points"):
            scope, scope_params = self._scope("knowledge_points", "k")
            fields = ("k.name", "k.original_name", "agent_json_text(k.aliases)",
                      "agent_json_text(r.scope)", "agent_json_text(r.evidence)", "agent_json_text(r.reason)")
            code_sql = " OR r.point_code IN (" + ",".join("?" for _ in codes) + ")" if codes else ""
            alternatives.append(
                "EXISTS(SELECT 1 FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code "
                "WHERE r.question_id=q.id AND " + scope + " AND (" +
                " OR ".join(f"{field} LIKE ? ESCAPE '\\'" for field in fields) + code_sql + "))"
            )
            params.extend([*scope_params, *([_like(query)] * len(fields)), *codes])
        if self._has("question_teaching_facets"):
            scope, scope_params = self._scope("question_teaching_facets", "f")
            alternatives.append("EXISTS(SELECT 1 FROM question_teaching_facets f WHERE f.question_id=q.id AND "
                                + scope + " AND f.content LIKE ? ESCAPE '\\')")
            params.extend([*scope_params, _like(query)])
        return "(" + " OR ".join(alternatives) + ")" if alternatives else "0=1", params

    def _order(self, sort):
        if sort not in {"asc", "desc", "id_asc", "id_desc"}:
            raise ValueError("排序必须是 asc、desc、id_asc 或 id_desc")
        direction = "DESC" if sort.endswith("desc") else "ASC"
        if sort.startswith("id_"):
            return "q.id " + direction
        scope, params = self._scope()
        custom = "display_order" in self.columns and self._execute(
            "SELECT 1 FROM questions WHERE " + scope + " AND display_order IS NOT NULL LIMIT 1", params,
        ).fetchone()
        if custom:
            return f"COALESCE(q.display_order,q.id) {direction},q.id {direction}"
        if "created_at" in self.columns:
            return f"q.created_at {direction},q.id {direction}"
        return "q.id " + direction

    def _profile(self, profile):
        if profile not in PROFILES:
            raise ValueError("读取层次必须是 candidate、teaching 或 evidence")
        return profile

    def get_questions(self, ids, profile="teaching", include_answers=True, version_code=None,
                      *, include_seq_num=True):
        ids, profile = _ids(ids), self._profile(profile)
        version = self._version(version_code)
        scope, params = self._scope()
        rows = {row["id"]: row for row in self._execute(
            "SELECT * FROM questions WHERE " + scope + " AND id IN (" + ",".join("?" for _ in ids) + ")",
            [*params, *ids],
        )}
        ordered_rows = [rows[qid] for qid in ids if qid in rows]
        result = {"items": self._project_rows(ordered_rows, profile, include_answers, version, include_seq_num),
                "requested_ids": ids, "missing_ids": [qid for qid in ids if qid not in rows],
                "profile": profile, "version_code": version, "active_version_code": self.active_version_code,
                "course_id": self.course_id}
        if profile != "candidate":
            result["teaching_index"] = self._teaching_index()
        return result

    def _points(self, ids, placeholders, evidence, include_origin=True):
        result = defaultdict(list)
        if not self._has("question_knowledge_points", "knowledge_points"):
            return result
        audit_fields = tuple(field for field in _AUDIT_FIELDS if include_origin or field != "origin")
        audit = "," + ",".join("r." + field for field in audit_fields) if evidence else ""
        names = ",k.original_name,k.aliases" if evidence else ""
        scope, params = self._scope("knowledge_points", "k")
        rows = self._execute(
            "SELECT r.question_id,k.code,k.name,r.role,r.status" + audit + names +
            " FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code "
            f"WHERE {scope} AND r.question_id IN ({placeholders}) ORDER BY r.question_id,r.position,r.id",
            [*params, *ids],
        )
        for row in rows:
            point = dict(row)
            qid = point.pop("question_id")
            if evidence:
                for field in audit_fields:
                    point[field] = _json(point[field], point[field])
                point["aliases"] = _json(point["aliases"], [])
            result[qid].append(point)
        return result

    def _facets(self, ids, placeholders, include_origin):
        result = defaultdict(list)
        if not self._has("question_teaching_facets"):
            return result
        scope, params = self._scope("question_teaching_facets")
        fields = ("id,question_id,facet_type,content,evidence_source,evidence_quote,status,confidence,position"
                  + (",origin" if include_origin else ""))
        for row in self._execute(
            f"SELECT {fields} FROM question_teaching_facets WHERE {scope} AND question_id IN ({placeholders}) "
            "ORDER BY question_id,position,id", [*params, *ids],
        ):
            item = dict(row)
            result[item.pop("question_id")].append(item)
        return result

    def _annotation_states(self, rows_by_id, placeholders):
        states = {}
        if self._has("question_annotation_states"):
            scope, params = self._scope("question_annotation_states")
            states = {row["question_id"]: dict(row) for row in self._execute(
                f"SELECT * FROM question_annotation_states WHERE {scope} AND question_id IN ({placeholders})",
                [*params, *rows_by_id],
            )}
        annotation_hashes = self._annotation_hashes(states) if states else {}
        result = {}
        for qid, question in rows_by_id.items():
            state = states.get(qid)
            if state is None:
                result[qid] = {"state": "unannotated", "review_status": "pending", "generation": None,
                               "stale": False, "stale_reasons": ["unannotated"]}
                continue
            from qsmith.questions.question_annotations import (
                annotation_stale_reasons, catalog_digest, source_fingerprint,
            )
            if self._catalog_fingerprint is None:
                scope, params = self._scope("knowledge_points")
                points = [dict(row) for row in self._execute(
                    "SELECT * FROM knowledge_points WHERE " + scope, params,
                )] if self._has("knowledge_points") else []
                for point in points:
                    point["aliases"] = _json(point.get("aliases"), [])
                self._catalog_fingerprint = catalog_digest(points)
            manifest, unavailable = self._image_manifest(question)
            reasons = annotation_stale_reasons(
                state, source_fingerprint=source_fingerprint(question, manifest),
                catalog_digest=self._catalog_fingerprint,
                annotation_digest=annotation_hashes[qid],
            )
            if unavailable:
                reasons.append("source_unavailable")
            result[qid] = {key: state.get(key) for key in
                           ("state", "review_status", "generation", "reviewer_id", "review_note", "updated_at")}
            result[qid].update(stale=bool(reasons), stale_reasons=reasons)
        return result

    def _annotation_hashes(self, states):
        """Read private audit fields only for the selected annotated questions."""
        from qsmith.questions.question_annotations import annotation_digest

        points, facets = defaultdict(list), defaultdict(list)
        placeholders = ",".join("?" for _ in states)
        if self._has("question_knowledge_points", "knowledge_points"):
            scope, scoped = self._scope("knowledge_points", "k")
            fields = "r.question_id,r.point_code AS code,r.role,r.status,r.position," + ",".join("r." + field for field in _AUDIT_FIELDS)
            for row in self._execute(
                f"SELECT {fields} FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code "
                f"WHERE {scope} AND r.question_id IN ({placeholders})", [*scoped, *states],
            ):
                point = dict(row)
                for field in _AUDIT_FIELDS:
                    point[field] = _json(point[field], point[field])
                points[point.pop("question_id")].append(point)
        if self._has("question_teaching_facets"):
            scope, scoped = self._scope("question_teaching_facets")
            for row in self._execute(
                f"SELECT * FROM question_teaching_facets WHERE {scope} AND question_id IN ({placeholders})",
                [*scoped, *states],
            ):
                facet = dict(row)
                facets[facet.pop("question_id")].append(facet)
        return {qid: annotation_digest(points[qid], facets[qid]) for qid in states}

    def _image_manifest(self, row):
        from qsmith.storage.asset_security import (
            AssetSecurityError, InvalidImageError, UploadTooLargeError, resolve_upload_asset,
        )
        from qsmith.storage.tiered_storage import readable_path, TieredStorageError

        manifest, unavailable, total = {}, False, 0
        for reference in self._asset_roles(row):
            digest = "missing"
            canonical = reference.lstrip("/")
            try:
                local = resolve_upload_asset(reference, uploads_dir=self.uploads_dir,
                                             url_prefix=self.uploads_url_prefix, require_file=False)
                canonical = "static/uploads/" + local.relative_to(self.uploads_dir).as_posix()
                if canonical in manifest:
                    continue
                local = readable_path(local)
                flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                with os.fdopen(os.open(local, flags), "rb") as stream:
                    before = os.fstat(stream.fileno())
                    if (not stat.S_ISREG(before.st_mode)
                            or before.st_size > MAX_IMAGE_HASH_BYTES
                            or total + before.st_size > MAX_IMAGE_HASH_BYTES_TOTAL
                            or not os.path.samestat(before, local.stat(follow_symlinks=False))):
                        raise OSError("asset exceeds hash budget or changed")
                    hasher = hashlib.sha256()
                    size = 0
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        size += len(chunk)
                        total += len(chunk)
                        if size > MAX_IMAGE_HASH_BYTES or total > MAX_IMAGE_HASH_BYTES_TOTAL:
                            raise OSError("asset exceeds hash budget")
                        hasher.update(chunk)
                    after = os.fstat(stream.fileno())
                    if ((before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
                            or not os.path.samestat(after, local.stat(follow_symlinks=False))):
                        raise OSError("asset changed")
                    digest = hasher.hexdigest()
            except (AssetSecurityError, TieredStorageError, UploadTooLargeError,
                    InvalidImageError, OSError, ValueError):
                unavailable = True
            manifest[canonical] = {"path": canonical, "sha256": digest}
            if total > MAX_IMAGE_HASH_BYTES_TOTAL:
                break
        return [manifest[key] for key in sorted(manifest)], unavailable

    def _mappings(self, ids, placeholders):
        result = defaultdict(list)
        if not self._has("question_curriculums"):
            return result
        mappings = {}
        scope, params = self._scope("question_curriculums")
        for row in self._execute(
            f"SELECT * FROM question_curriculums WHERE {scope} AND question_id IN ({placeholders}) "
            "ORDER BY question_id,version_code", [*params, *ids],
        ):
            mapping = dict(row)
            mapping["sub_knowledge"] = []
            mappings[mapping["id"]] = mapping
            result[mapping["question_id"]].append(mapping)
        if mappings and self._has("question_sub_knowledge"):
            for row in self._execute(
                "SELECT s.curriculum_id,s.compulsory,s.chapter,s.knowledge "
                "FROM question_sub_knowledge s JOIN question_curriculums c ON c.id=s.curriculum_id "
                f"WHERE c.question_id IN ({placeholders}) ORDER BY s.curriculum_id,s.position,s.id", ids,
            ):
                child = dict(row)
                mapping = mappings.get(child.pop("curriculum_id"))
                if mapping is not None:
                    mapping["sub_knowledge"].append(child)
        return result

    def _references(self, rows_by_id, placeholders, sequences):
        result = defaultdict(list)
        if not self._has("question_references"):
            return result
        scope, params = self._scope(alias="target")
        for value in self._execute(
            "SELECT r.*,target.id AS existing_target_id FROM question_references r "
            "LEFT JOIN questions target ON target.id=r.target_question_id AND " + scope + " "
            f"WHERE r.source_question_id IN ({placeholders}) ORDER BY r.source_question_id,r.field,r.start,r.id",
            [*params, *rows_by_id],
        ):
            item = dict(value)
            target_id = item.pop("existing_target_id")
            if target_id is None:
                item["target_question_id"] = None
            row = rows_by_id[item["source_question_id"]]
            text = str(row.get(item["field"]) or "")
            current = _hash(text) == item["field_sha256"] and text[item["start"]:item["end"]] == item["text"]
            if not current:
                status, reason = "stale", "source_text_changed"
            elif item["resolution_state"] == "resolved":
                status = "resolved" if target_id is not None else "target_deleted"
                reason = "" if status == "resolved" else "target_deleted"
            else:
                status, reason = "unresolved", item.get("reason", "")
            item.update(status=status, reason=reason)
            if sequences is not None:
                item["seq_num"] = sequences.get(target_id) if status == "resolved" else None
            result[row["id"]].append(item)
        return result

    def _source_labels(self, ids, placeholders):
        result = defaultdict(list)
        if self._has("question_source_labels"):
            for row in self._execute(
                "SELECT question_id,book_key,label_key,original_label FROM question_source_labels "
                f"WHERE question_id IN ({placeholders}) ORDER BY question_id,id", ids,
            ):
                label = dict(row)
                result[label.pop("question_id")].append(label)
        return result

    def _project_rows(self, rows, profile, include_answers, version, include_seq_num, teaching_terms=()):
        if not rows:
            return []
        rows_by_id = {row["id"]: dict(row) for row in rows}
        for row in rows_by_id.values():
            row.pop("agent_relevance", None)
        ids = tuple(rows_by_id)
        placeholders = ",".join("?" for _ in ids)
        include_details = profile != "candidate"
        include_evidence = profile == "evidence"
        teaching = include_details or bool(teaching_terms)
        sequences = self._sequence_map() if include_seq_num else None
        points = self._points(ids, placeholders, teaching, include_origin=include_evidence)
        mappings = (self._mappings(ids, placeholders)
                    if include_details or version != self.active_version_code else {})
        references = self._references(rows_by_id, placeholders, sequences) if include_details else {}
        labels = self._source_labels(ids, placeholders) if include_evidence else {}
        facets = self._facets(ids, placeholders, include_evidence) if teaching else {}
        states = self._annotation_states(rows_by_id, placeholders) if teaching else {}
        items = []
        for qid, row in rows_by_id.items():
            question_points = points.get(qid, [])
            item = self._project(
                row, profile, include_answers, version,
                seq_num=sequences.get(qid) if sequences is not None else None,
                points=(question_points if include_evidence else [
                    {key: point[key] for key in ("code", "name", "role", "status")} for point in question_points
                ]), mappings=mappings.get(qid, []),
                references=references.get(qid, []), source_labels=labels.get(qid, []),
            )
            if teaching:
                item["teaching_evidence"] = {
                    "knowledge_points": question_points, "facets": facets.get(qid, []),
                    "annotation_state": states[qid],
                }
                reasons = []
                for teaching_query in teaching_terms:
                    for point in question_points:
                        for field in ("name", "original_name", "aliases", "scope", "evidence", "reason"):
                            value = point.get(field)
                            text = json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else str(value or "")
                            if teaching_query.casefold() in text.casefold():
                                reasons.append({"field": "knowledge_points." + field,
                                                "query": teaching_query, "code": point["code"]})
                    for facet in facets.get(qid, []):
                        if teaching_query.casefold() in facet["content"].casefold():
                            reasons.append({"field": "facets.content", "query": teaching_query,
                                            "facet_id": facet["id"]})
                item["teaching_match_reasons"] = reasons
            items.append(item)
        return items

    def _project(self, row, profile, include_answers, version, *, seq_num,
                 points, mappings, references, source_labels):
        content = str(row.get("content") or "")
        asset_roles = self._asset_roles(row)
        item = {key: row.get(key, "") for key in (
            "id", "question_type", "category_compulsory", "category_chapter", "category_knowledge",
            "difficulty", "source", "association_group_id", "tags", "created_at",
        )}
        if seq_num is not None:
            item["seq_num"] = seq_num
        item.update(
            course_id=self.course_id,
            content_sha256=_hash(content),
            revision_sha256=_hash(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))),
            has_answer=bool(str(row.get("answer_markdown") or "").strip()),
            has_review=bool(str(row.get("review") or "").strip()),
            image_count=len(asset_roles), has_images=bool(asset_roles),
            knowledge_points=points,
            version_code=version, active_version_code=self.active_version_code,
            quality={"content_verification": "unknown", "answer_verification": "unknown"},
        )
        if version != self.active_version_code:
            mapping = next((value for value in mappings if value["version_code"] == version), None)
            for key in ("compulsory", "chapter", "knowledge"):
                item["category_" + key] = mapping.get(key) if mapping else None
            item["curriculum_mapping_found"] = mapping is not None
        if profile == "candidate":
            preview = " ".join(strip_source_attribution_comment(content).split())
            item["content_preview"] = preview[:320] + ("…" if len(preview) > 320 else "")
            item["content_truncated"] = len(preview) > 320
            return item
        assets = self._assets(row)
        item.update(content=content, review=str(row.get("review") or ""),
                    curriculum_mappings=mappings, question_references=references,
                    assets=assets, image_paths=[asset["url"] for asset in assets
                                               if asset["url"] and "reference" not in asset["roles"]])
        for key in ("figure_align", "figure_align_custom", "figure_size", "usage_count"):
            item[key] = row.get(key)
        item["image_layouts"] = _json(row.get("image_layouts"), {})
        if include_answers:
            item["answer_markdown"] = str(row.get("answer_markdown") or "")
        if profile == "evidence":
            for key in ("tikz_code", "tikz_reference_image_path"):
                item[key] = row.get(key) or ""
            for key in ("content_tikz_assets", "answer_tikz_assets"):
                item[key] = _json(row.get(key), [])
            item["source_labels"] = source_labels
        return item

    def _asset_roles(self, row):
        result = {}

        def add(path, role):
            if isinstance(path, str) and path.strip():
                path = path.strip()
                # The same URL with/without a leading slash is one asset.
                key = "/" + path.lstrip("/") if path.lstrip("/").startswith("static/") else path
                roles = result.setdefault(key, [])
                if role not in roles:
                    roles.append(role)

        for field, role in (("content", "content"), ("answer_markdown", "answer"), ("review", "review")):
            for path in embedded_question_assets(str(row.get(field) or "")):
                add(path, role)
        for field, role in (("content_tikz_assets", "content"), ("answer_tikz_assets", "answer")):
            values = _json(row.get(field), [])
            for value in values if isinstance(values, list) else []:
                if isinstance(value, dict):
                    add(value.get("image_path"), role)
                    add(value.get("reference_image_path"), "reference")
        add(row.get("tikz_reference_image_path"), "reference")
        paths = _json(row.get("image_paths"), [])
        for path in paths if isinstance(paths, list) else []:
            key = "/" + path.lstrip("/") if isinstance(path, str) and path.lstrip("/").startswith("static/") else path
            if isinstance(key, str) and key not in result:
                add(key, "content")  # Ordinary legacy attachment without a prose anchor.
        return result

    def _assets(self, row):
        from qsmith.storage.asset_security import (
            AssetSecurityError, InvalidImageError, UploadTooLargeError, resolve_upload_asset,
        )
        from PIL import Image, UnidentifiedImageError

        result = []
        for reference, roles in self._asset_roles(row).items():
            item = {"url": None, "roles": roles, "exists": False, "status": "invalid_reference",
                    "width": None, "height": None, "media_type": None, "size_bytes": None}
            try:
                # require_file=False is essential: the normal true branch may
                # restore quarantined assets, which is forbidden in a reader.
                path = resolve_upload_asset(reference, uploads_dir=self.uploads_dir,
                                            url_prefix=self.uploads_url_prefix, require_file=False)
                item["url"] = "/" + self.uploads_url_prefix + "/" + path.relative_to(self.uploads_dir).as_posix()
                if self.include_local_paths:
                    item["local_path"] = str(path)
                from qsmith.storage.tiered_storage import readable_path, TieredStorageError
                try:
                    path = readable_path(path)
                except TieredStorageError:
                    item["status"] = "external_unavailable"
                    result.append(item)
                    continue
                except (UploadTooLargeError, InvalidImageError, ValueError):
                    item["status"] = "unavailable"
                    result.append(item)
                    continue
                item["exists"] = path.is_file()
                item["status"] = "missing" if not item["exists"] else "available"
                if item["exists"]:
                    item["size_bytes"] = path.stat().st_size
                    item["media_type"] = mimetypes.guess_type(path.name)[0]
                    try:
                        with Image.open(path) as image:
                            item["width"], item["height"] = image.size
                            item["media_type"] = Image.MIME.get(image.format, item["media_type"])
                    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
                        item["status"] = "invalid_image"
            except AssetSecurityError:
                pass
            except (UploadTooLargeError, InvalidImageError, ValueError):
                item["status"] = "unavailable"
            except OSError:
                item["status"] = "unreadable"
            result.append(item)
        return result

    def assets(self, ids):
        ids = _ids(ids)
        scope, params = self._scope()
        rows = {row["id"]: dict(row) for row in self._execute(
            "SELECT * FROM questions WHERE " + scope + " AND id IN (" + ",".join("?" for _ in ids) + ")",
            [*params, *ids],
        )}
        return {"items": [{"id": qid, "assets": self._assets(rows[qid])} for qid in ids if qid in rows],
                "requested_ids": ids, "missing_ids": [qid for qid in ids if qid not in rows],
                "course_id": self.course_id}
