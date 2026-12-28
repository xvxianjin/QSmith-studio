"""Additive, bounded HTTP access to the same read-only reader used by the CLI."""

import sqlite3
from pathlib import Path
from typing import Callable, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query

from qsmith.questions.agent_reads import AgentReadError, AgentReader


Profile = Literal["card", "candidate", "teaching", "evidence"]


def _ids(value: str) -> list[int]:
    parts = value.split(",")
    if (not value or len(value) > 2200 or len(parts) > 100
            or any(len(part.strip()) > 19 or not part.strip().isascii() or not part.strip().isdigit()
                        or int(part.strip()) < 1 for part in parts)):
        raise HTTPException(status_code=400, detail="ids 必须为逗号分隔的正整数 ID")
    return [int(part.strip()) for part in parts]


def create_agent_router(
    *, database_path: Callable, uploads_dir: Callable,
    metadata_path: Callable, active_version_code: Callable,
) -> APIRouter:
    """Resolve application paths at request time; never initialize a database."""
    router = APIRouter(prefix="/api/agent", tags=["Agent read-only"])

    def read(method, *, course_id="cn_hs_math", **kwargs):
        try:
            with AgentReader(
                db_path=Path(database_path()), uploads_dir=Path(uploads_dir()),
                metadata_path=Path(metadata_path()),
                active_version_code=active_version_code() if course_id in ("cn_hs_math", "") else None,
                include_local_paths=False,
                course_id=course_id,
            ) as reader:
                return getattr(reader, method)(**kwargs)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except AgentReadError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (sqlite3.Error, OSError) as exc:
            # Driver and filesystem messages can contain private absolute paths.
            raise HTTPException(status_code=503, detail="题库读取暂不可用，请检查服务就绪状态后重试") from exc

    @router.get("/capabilities")
    def capabilities(course_id: str = "cn_hs_math"):
        return read("capabilities", course_id=course_id)

    @router.get("/paper-blueprints")
    def paper_blueprints(course_id: str = ""):
        from qsmith.papers.paper_blueprint import list_blueprints
        return {"course_id": course_id or None, "items": list_blueprints(course_id or None)}

    @router.post("/assemble-candidates")
    def assemble_candidates(payload: dict):
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="组卷请求必须是对象")
        blueprint_id = payload.get("blueprint_id")
        if not isinstance(blueprint_id, str) or not blueprint_id.strip():
            raise HTTPException(status_code=400, detail="缺少 blueprint_id")
        blueprint = payload.get("blueprint")
        if blueprint is not None and not isinstance(blueprint, dict):
            raise HTTPException(status_code=400, detail="自定义试卷配方格式无效")
        course_id = payload.get("course_id", "cn_hs_math")
        filters = payload.get("filters")
        candidate_limit = payload.get("candidate_limit", 600)
        excluded_ids = payload.get("excluded_ids", [])
        version_code = payload.get("version_code")
        try:
            return read(
                "assemble_candidates", course_id=course_id, blueprint_id=blueprint_id,
                blueprint=blueprint,
                filters=filters, candidate_limit=candidate_limit,
                excluded_ids=excluded_ids, version_code=version_code,
            )
        except HTTPException:
            raise

    @router.get("/knowledge-points")
    def knowledge_points(
        q: str = "", version_code: Optional[str] = None,
        compulsory: str = "", chapter: str = "", knowledge: str = "",
        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
        course_id: str = "cn_hs_math",
    ):
        return read("knowledge_points", query=q, version_code=version_code,
                    compulsory=compulsory, chapter=chapter, knowledge=knowledge,
                    limit=limit, offset=offset, course_id=course_id)

    @router.get("/inventory")
    def inventory(
        compulsory: str = "", chapter: str = "", knowledge: str = "",
        qtype: str = "", difficulty: str = "", exam_type: str = "",
        complexity_tiers: Optional[List[str]] = Query(None),
        roles: Optional[List[str]] = Query(None),
        roles_mode: Literal["any", "all"] = "any",
        training_goals: Optional[List[str]] = Query(None),
        training_goals_mode: Literal["any", "all"] = "any",
        solution_style: str = "",
        source_tiers: Optional[List[str]] = Query(None),
        source_exam_kinds: Optional[List[str]] = Query(None),
        source_slot_band: str = "",
        exclude_adapted: bool = False,
        topic_ids: Optional[List[str]] = Query(None),
        version_code: Optional[str] = None,
        course_id: str = "cn_hs_math",
    ):
        return read(
            "inventory", compulsory=compulsory, chapter=chapter, knowledge=knowledge,
            qtype=qtype, difficulty=difficulty, exam_type=exam_type,
            complexity_tiers=complexity_tiers, roles=roles, roles_mode=roles_mode,
            training_goals=training_goals, training_goals_mode=training_goals_mode,
            solution_style=solution_style,
            source_tiers=source_tiers, source_exam_kinds=source_exam_kinds,
            source_slot_band=source_slot_band, exclude_adapted=exclude_adapted,
            topic_ids=topic_ids, version_code=version_code, course_id=course_id,
        )

    @router.get("/questions")
    def search(
        q: str = "", source: str = "", compulsory: str = "", chapter: str = "",
        knowledge: str = "", knowledge_point_codes: Optional[List[str]] = Query(None),
        knowledge_query: str = "", knowledge_point_mode: Literal["any", "all"] = "any",
        knowledge_point_role: Literal["main", "auxiliary", "all"] = "main",
        knowledge_point_status: Literal["all", "confirmed", "suggested"] = "all",
        qtype: str = "", difficulty: str = "",
        complexity_tiers: Optional[List[str]] = Query(None),
        roles: Optional[List[str]] = Query(None),
        roles_mode: Literal["any", "all"] = "any",
        training_goals: Optional[List[str]] = Query(None),
        training_goals_mode: Literal["any", "all"] = "any",
        solution_style: str = "",
        source_tiers: Optional[List[str]] = Query(None),
        source_exam_kinds: Optional[List[str]] = Query(None),
        source_slot_band: str = "",
        topic_ids: Optional[List[str]] = Query(None),
        exclude_adapted: bool = False,
        max_usage_count: Optional[int] = Query(None, ge=0),
        exam_type: str = "",
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
        related_to: Optional[int] = Query(None, ge=1), profile: Profile = "candidate",
        include_answers: Optional[bool] = None, include_seq_num: bool = True,
        sort: Literal["asc", "desc"] = "desc",
        version_code: Optional[str] = None,
        course_id: str = "cn_hs_math",
        teaching_query: str = "",
    ):
        return read(
            "search", query=q, source=source, compulsory=compulsory, chapter=chapter,
            knowledge=knowledge, knowledge_point_codes=knowledge_point_codes,
            knowledge_query=knowledge_query, knowledge_point_mode=knowledge_point_mode,
            knowledge_point_role=knowledge_point_role,
            knowledge_point_status=knowledge_point_status, qtype=qtype,
            difficulty=difficulty, complexity_tiers=complexity_tiers,
            roles=roles, roles_mode=roles_mode,
            training_goals=training_goals, training_goals_mode=training_goals_mode,
            solution_style=solution_style,
            source_tiers=source_tiers,
            source_exam_kinds=source_exam_kinds, source_slot_band=source_slot_band,
            topic_ids=topic_ids, exclude_adapted=exclude_adapted,
            max_usage_count=max_usage_count, exam_type=exam_type,
            page=page, page_size=page_size, related_to=related_to,
            profile=profile, include_answers=(profile not in {"candidate", "card"} if include_answers is None
                                              else include_answers), sort=sort,
            version_code=version_code, include_seq_num=include_seq_num,
            course_id=course_id,
            teaching_query=teaching_query,
        )

    @router.get("/questions/batch")
    def batch(ids: str, profile: Profile = "teaching", include_answers: bool = True,
              version_code: Optional[str] = None, include_seq_num: bool = True,
              course_id: str = "cn_hs_math"):
        return read("get_questions", ids=_ids(ids), profile=profile,
                    include_answers=include_answers, version_code=version_code,
                    include_seq_num=include_seq_num, course_id=course_id)

    @router.get("/assets")
    def assets(ids: str, course_id: str = "cn_hs_math"):
        return read("assets", ids=_ids(ids), course_id=course_id)

    @router.get("/questions/{question_id}")
    def question(question_id: int, profile: Profile = "teaching", include_answers: bool = True,
                 version_code: Optional[str] = None, include_seq_num: bool = True,
                 course_id: str = "cn_hs_math"):
        result = read("get_questions", ids=[question_id], profile=profile,
                      include_answers=include_answers, version_code=version_code,
                      include_seq_num=include_seq_num, course_id=course_id)
        if result["missing_ids"]:
            raise HTTPException(status_code=404, detail="未找到对应的题目")
        return result["items"][0]

    @router.get("/questions/{question_id}/assets")
    def question_assets(question_id: int, course_id: str = "cn_hs_math"):
        result = read("assets", ids=[question_id], course_id=course_id)
        if result["missing_ids"]:
            raise HTTPException(status_code=404, detail="未找到对应的题目")
        return result

    return router
