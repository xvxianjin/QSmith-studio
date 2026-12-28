import datetime
import sqlite3
import json
from pathlib import Path
from sqlalchemy import (
    Float,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from qsmith.paths import DATABASE_FILE, sqlite_url
from qsmith.questions.question_types import normalize_section_order
from qsmith.storage.question_assets import without_review_only_assets
from qsmith.questions.question_search import register_search_functions
from qsmith.curriculum.sub_knowledge import normalize_sub_knowledge, resolve_active_version


FIGURE_ALIGN_VALUES = frozenset({"right", "center", "bottom_left", "bottom_right"})
FIGURE_SIZE_VALUES = frozenset({"auto", "small", "medium", "large"})


def normalize_figure_size(value) -> str:
    """Return the persisted figure-size enum or its safe default."""

    normalized = str(value or "").strip()
    return normalized if normalized in FIGURE_SIZE_VALUES else "auto"


# SQLite Database URL
SQLALCHEMY_DATABASE_URL = sqlite_url(DATABASE_FILE)

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


@event.listens_for(Engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record):
    """Apply relational safety settings to every SQLite connection."""

    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    register_search_functions(dbapi_connection)
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def _utcnow_naive():
    """Return UTC without tzinfo for the existing SQLite DateTime columns."""

    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def configure_sqlite_wal(database_engine: Engine) -> str | None:
    """Prefer WAL, but keep a local single-user database usable with DELETE."""

    database_name = database_engine.url.database
    if not database_name or database_name == ":memory:":
        return None
    wal_error = None
    try:
        with database_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            mode = str(
                connection.exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one()
            ).lower()
            if mode == "wal":
                connection.exec_driver_sql("PRAGMA synchronous=NORMAL")
                connection.exec_driver_sql("PRAGMA wal_autocheckpoint=1000")
            else:
                wal_error = f"journal_mode returned {mode}"
    except SQLAlchemyError as exc:
        mode = ""
        wal_error = f"{type(exc).__name__}: {exc}"

    if mode != "wal":
        try:
            with database_engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as connection:
                mode = str(
                    connection.exec_driver_sql("PRAGMA journal_mode=DELETE").scalar_one()
                ).lower()
                if mode != "delete":
                    raise RuntimeError(
                        f"SQLite 无法启用 WAL 或 DELETE 日志模式，当前模式: {mode}"
                    )
                connection.exec_driver_sql("PRAGMA synchronous=FULL")
        except SQLAlchemyError as exc:
            raise RuntimeError("SQLite WAL 降级至 DELETE 模式失败") from exc
        print(
            "[Database Warning] WAL mode is unavailable; using the safer "
            f"single-user DELETE journal fallback ({wal_error}).",
            flush=True,
        )
    try:
        Path(database_name).resolve().chmod(0o600)
    except OSError:
        pass
    return mode

class DocumentImportReceipt(Base):
    """A committed card remains idempotent after its seven-day project expires."""
    __tablename__ = "document_import_receipts"
    __table_args__ = (UniqueConstraint("project_id", "card_id", name="uq_document_import_card"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(String(36), nullable=False)
    card_id = Column(String(160), nullable=False)
    payload_sha256 = Column(String(64), nullable=False)
    draft_revision = Column(Integer, nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow_naive)


class LibraryImportReceipt(Base):
    """The latest successful import of an exact ZIP into this database."""
    __tablename__ = "library_import_receipts"
    archive_sha256 = Column(String(64), primary_key=True)
    imported_at = Column(DateTime, nullable=False)
    question_count = Column(Integer, nullable=False)


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        Index("idx_questions_created_at_id", "created_at", "id"),
        Index("idx_questions_display_order", "display_order"),
        Index("idx_questions_exam_type", "exam_type"),
        CheckConstraint("display_order IS NULL OR display_order > 0",
                        name="ck_questions_display_order_positive"),
        CheckConstraint("complexity_tier IS NULL OR (complexity_tier >= 1 AND complexity_tier <= 4)",
                        name="ck_questions_complexity_tier_range"),
        CheckConstraint("solution_style IS NULL OR solution_style IN ('standard', 'variation', 'unconventional')",
                        name="ck_questions_solution_style_values"),
    )

    id = Column(Integer, primary_key=True, index=True)
    display_order = Column(Integer, nullable=True)
    subject = Column(
        String(20), nullable=False, default="math", server_default="math", index=True
    )  # math / physics
    course_id = Column(
        String(64), nullable=False, default="cn_hs_math",
        server_default="cn_hs_math", index=True,
    )  # stable course identity from qsmith.resources.courses.json
    content = Column(Text, nullable=False)  # 题干 (LaTeX + markdown)
    question_type = Column(String(50), default="single_choice", index=True)  # single_choice, multi_choice, fill_in_blank, detailed_answer
    category_compulsory = Column(String(100), default="", index=True)  # 必修/选修/选择性必修
    category_chapter = Column(String(100), default="", index=True)  # 章节
    category_knowledge = Column(String(100), default="", index=True)  # 知识点
    difficulty = Column(String(50), default="medium", index=True)  # easy, medium, hard
    complexity_tier = Column(Integer, nullable=True, index=True)  # 1..4 structural complexity
    complexity_source = Column(String(20), nullable=False, default="unknown", server_default="unknown")
    _complexity_rubric_json = Column(Text, nullable=False, default="{}", server_default="{}", name="complexity_rubric_json")
    _pedagogical_roles_json = Column(Text, nullable=False, default="[]", server_default="[]", name="pedagogical_roles_json")
    _training_goals_json = Column(Text, nullable=False, default="[]", server_default="[]", name="training_goals_json")
    solution_style = Column(String(24), nullable=True, index=True)
    source = Column(String(200), default="")  # 来源
    exam_type = Column(
        String(20), nullable=False, default="unknown", server_default="unknown"
    )  # real_exam / practice / unknown
    answer_markdown = Column(Text, default="")  # 答案与解析 (LaTeX + markdown)
    review = Column(Text, default="")  # 评述 (允许空白)
    association_group_id = Column(String(100), default="", index=True)  # 关联题目分组ID (支持传递关系)
    _image_paths = Column(Text, default="[]", name="image_paths")  # 以JSON字符串形式存储相对路径列表
    tikz_code = Column(Text, default="")  # TikZ 几何绘图源代码
    tikz_reference_image_path = Column(Text, default="")  # 题干 TikZ 自动重绘时的原题参考图
    _content_tikz_assets = Column(Text, default="[]", name="content_tikz_assets")  # 题干多图 TikZ 源码与渲染图映射
    _answer_tikz_assets = Column(Text, default="[]", name="answer_tikz_assets")  # 解答多图 TikZ 源码与渲染图映射
    figure_align = Column(String(50), default="right")  # 插图排版位置: right (题干右侧), center (下方居中), bottom_left (下方居左), bottom_right (下方居右)
    figure_align_custom = Column(
        Boolean, nullable=False, default=False, server_default="0"
    )  # 是否由用户明确选择过插图位置
    figure_size = Column(
        String(20), nullable=False, default="auto", server_default="auto"
    )  # 题末可分离插图尺寸: auto, small, medium, large
    _image_layouts = Column(Text, nullable=False, default="{}", server_default="{}", name="image_layouts")
    tags = Column(Text, default="")  # 自定义标签 (逗号分隔或字符串)
    usage_count = Column(Integer, default=0, index=True)  # 组卷引用次数
    created_at = Column(DateTime, default=_utcnow_naive)

    curriculum_mappings = relationship("QuestionCurriculum", back_populates="question", cascade="all, delete-orphan")
    knowledge_points = relationship(
        "QuestionKnowledgePoint", back_populates="question",
        cascade="all, delete-orphan", order_by="QuestionKnowledgePoint.position",
        lazy="selectin",
    )

    def sub_knowledge_for_version(self, version_code: str | None = None):
        version_code = version_code or resolve_active_version()
        mapping = next((row for row in self.curriculum_mappings if row.version_code == version_code), None)
        return mapping.sub_knowledge if mapping is not None else []

    @property
    def sub_knowledge(self):
        return self.sub_knowledge_for_version()

    @property
    def image_layouts(self):
        from qsmith.rendering.image_layout import normalize_image_layouts
        try:
            return normalize_image_layouts(self._image_layouts or "{}", self.content)
        except ValueError:
            return {}

    @image_layouts.setter
    def image_layouts(self, value):
        from qsmith.rendering.image_layout import normalize_image_layouts
        self._image_layouts = json.dumps(normalize_image_layouts(value, self.content), ensure_ascii=False)

    @property
    def image_paths(self):
        try:
            value = json.loads(self._image_paths)
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @image_paths.setter
    def image_paths(self, value):
        if isinstance(value, list):
            self._image_paths = json.dumps(value)
        else:
            self._image_paths = "[]"

    @property
    def answer_tikz_assets(self):
        try:
            value = json.loads(self._answer_tikz_assets or "[]")
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @answer_tikz_assets.setter
    def answer_tikz_assets(self, value):
        if isinstance(value, list):
            self._answer_tikz_assets = json.dumps(value, ensure_ascii=False)
        else:
            self._answer_tikz_assets = "[]"

    @property
    def content_tikz_assets(self):
        try:
            value = json.loads(self._content_tikz_assets or "[]")
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @content_tikz_assets.setter
    def content_tikz_assets(self, value):
        if isinstance(value, list):
            self._content_tikz_assets = json.dumps(value, ensure_ascii=False)
        else:
            self._content_tikz_assets = "[]"

    @property
    def complexity_rubric(self):
        from qsmith.questions.complexity import normalize_rubric
        try:
            return normalize_rubric(self._complexity_rubric_json or "{}")
        except ValueError:
            return {}

    @complexity_rubric.setter
    def complexity_rubric(self, value):
        from qsmith.questions.complexity import normalize_rubric
        self._complexity_rubric_json = json.dumps(normalize_rubric(value), ensure_ascii=False)

    @property
    def pedagogical_roles(self):
        from qsmith.questions.complexity import normalize_pedagogical_roles
        try:
            return normalize_pedagogical_roles(
                self._pedagogical_roles_json or "[]",
                course_id=self.course_id or "cn_hs_math",
            )
        except ValueError:
            return []

    @pedagogical_roles.setter
    def pedagogical_roles(self, value):
        from qsmith.questions.complexity import normalize_pedagogical_roles
        self._pedagogical_roles_json = json.dumps(
            normalize_pedagogical_roles(value, course_id=self.course_id or "cn_hs_math"),
            ensure_ascii=False,
        )

    @property
    def training_goals(self):
        from qsmith.questions.complexity import normalize_training_goals
        try:
            return normalize_training_goals(self._training_goals_json or "[]")
        except ValueError:
            return []

    @training_goals.setter
    def training_goals(self, value):
        from qsmith.questions.complexity import normalize_training_goals
        self._training_goals_json = json.dumps(normalize_training_goals(value), ensure_ascii=False)


    @property
    def display_image_paths(self):
        """Return ordinary figures, hiding AI references and review-only images."""

        hidden_references = {
            str(self.tikz_reference_image_path or "").strip()
        }
        for asset in [*self.content_tikz_assets, *self.answer_tikz_assets]:
            if not isinstance(asset, dict):
                continue
            reference = str(asset.get("reference_image_path") or "").strip()
            if reference:
                hidden_references.add(reference)
        hidden_references.discard("")
        return without_review_only_assets(
            [path for path in self.image_paths if path not in hidden_references],
            self.content or "", self.answer_markdown or "", self.review or "",
        )

    def to_dict(self, version_code: str | None = None, *, sub_knowledge=None):
        return {
            "id": self.id,
            "subject": self.subject or "math",
            "course_id": self.course_id or "cn_hs_math",
            "content": self.content,
            "question_type": self.question_type,
            "category_compulsory": self.category_compulsory,
            "category_chapter": self.category_chapter,
            "category_knowledge": self.category_knowledge,
            "sub_knowledge": self.sub_knowledge_for_version(version_code) if sub_knowledge is None else sub_knowledge,
            "knowledge_points": [row.to_dict() for row in self.knowledge_points],
            "difficulty": self.difficulty,
            "complexity_tier": self.complexity_tier,
            "complexity_source": self.complexity_source or "unknown",
            "complexity_rubric": self.complexity_rubric,
            "pedagogical_roles": self.pedagogical_roles,
            "training_goals": self.training_goals,
            "solution_style": self.solution_style,
            "source": self.source,
            "exam_type": self.exam_type or "unknown",
            "answer_markdown": self.answer_markdown,
            "has_answer": bool((self.answer_markdown or "").strip()),
            "review": self.review,
            "association_group_id": self.association_group_id,
            "image_paths": self.display_image_paths,
            "tikz_code": self.tikz_code,
            "tikz_reference_image_path": self.tikz_reference_image_path or "",
            "content_tikz_assets": self.content_tikz_assets,
            "answer_tikz_assets": self.answer_tikz_assets,
            "figure_align": self.figure_align or "right",
            "figure_align_custom": bool(self.figure_align_custom),
            "figure_size": normalize_figure_size(self.figure_size),
            "image_layouts": self.image_layouts,
            "tags": self.tags,
            "usage_count": self.usage_count or 0,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }

    def to_summary_dict(
        self, version_code: str | None = None, *, compact_knowledge_points: bool = False
    ):
        return {
            "id": self.id,
            "subject": self.subject or "math",
            "course_id": self.course_id or "cn_hs_math",
            "content": self.content,
            "question_type": self.question_type,
            "category_compulsory": self.category_compulsory,
            "category_chapter": self.category_chapter,
            "category_knowledge": self.category_knowledge,
            "sub_knowledge": self.sub_knowledge_for_version(version_code),
            "knowledge_points": [
                row.to_summary_dict() if compact_knowledge_points else row.to_dict()
                for row in self.knowledge_points
            ],
            "difficulty": self.difficulty,
            "complexity_tier": self.complexity_tier,
            "complexity_source": self.complexity_source or "unknown",
            "complexity_rubric": self.complexity_rubric,
            "pedagogical_roles": self.pedagogical_roles,
            "training_goals": self.training_goals,
            "solution_style": self.solution_style,
            "source": self.source,
            "exam_type": self.exam_type or "unknown",
            "has_answer": bool((self.answer_markdown or "").strip()),
            "association_group_id": self.association_group_id,
            "image_paths": self.display_image_paths,
            "tikz_code": self.tikz_code,
            "figure_align": self.figure_align or "right",
            "figure_align_custom": bool(self.figure_align_custom),
            "figure_size": normalize_figure_size(self.figure_size),
            "image_layouts": self.image_layouts,
            "tags": self.tags,
            "usage_count": self.usage_count or 0,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }

@event.listens_for(Question, "before_insert")
def _append_question_to_display_order(_mapper, connection, question):
    from qsmith.questions.question_ordering import assign_append_order
    assign_append_order(connection, question)


class QuestionCurriculum(Base):
    __tablename__ = "question_curriculums"

    __table_args__ = (
        UniqueConstraint(
            "question_id",
            "version_code",
            name="uq_question_curriculum_version",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    version_code = Column(String(50), index=True, nullable=False)  # 'A', 'B', 'S'
    course_id = Column(
        String(64), nullable=False, default="cn_hs_math",
        server_default="cn_hs_math", index=True,
    )
    compulsory = Column(String(100), default="", index=True)
    chapter = Column(String(100), default="", index=True)
    knowledge = Column(String(100), default="", index=True)
    question = relationship("Question", back_populates="curriculum_mappings")
    sub_knowledge_rows = relationship("QuestionSubKnowledge", back_populates="curriculum", cascade="all, delete-orphan", order_by="QuestionSubKnowledge.position")

    @property
    def sub_knowledge(self):
        return [row.to_dict() for row in sorted(self.sub_knowledge_rows, key=lambda row: row.position)]

    @sub_knowledge.setter
    def sub_knowledge(self, value):
        paths = normalize_sub_knowledge(value)
        existing = {(row.compulsory, row.chapter, row.knowledge): row for row in self.sub_knowledge_rows}
        rows = []
        for position, path in enumerate(paths):
            key = (path["compulsory"], path["chapter"], path["knowledge"])
            row = existing.get(key) or QuestionSubKnowledge(**path)
            row.position = position
            rows.append(row)
        self.sub_knowledge_rows = rows

    def to_dict(self):
        return {
            "id": self.id,
            "question_id": self.question_id,
            "course_id": self.course_id or "cn_hs_math",
            "version_code": self.version_code,
            "compulsory": self.compulsory,
            "chapter": self.chapter,
            "knowledge": self.knowledge,
            "sub_knowledge": self.sub_knowledge,
        }


class QuestionSubKnowledge(Base):
    __tablename__ = "question_sub_knowledge"
    __table_args__ = (
        UniqueConstraint("curriculum_id", "compulsory", "chapter", "knowledge", name="uq_question_sub_knowledge_path"),
        CheckConstraint("position >= 0", name="ck_question_sub_knowledge_position"),
    )

    id = Column(Integer, primary_key=True)
    curriculum_id = Column(Integer, ForeignKey("question_curriculums.id", ondelete="CASCADE"), nullable=False, index=True)
    compulsory = Column(String(100), nullable=False)
    chapter = Column(String(100), nullable=False)
    knowledge = Column(String(100), nullable=False)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    curriculum = relationship("QuestionCurriculum", back_populates="sub_knowledge_rows")

    def to_dict(self):
        return {"compulsory": self.compulsory, "chapter": self.chapter, "knowledge": self.knowledge}


class KnowledgePoint(Base):
    """A stable, textbook-independent point identity and its searchable names."""

    __tablename__ = "knowledge_points"
    code = Column(String(100), primary_key=True)
    course_id = Column(
        String(64), nullable=False, default="cn_hs_math",
        server_default="cn_hs_math", index=True,
    )
    name = Column(String(200), nullable=False, index=True)
    original_name = Column(String(200), nullable=False)
    source = Column(String(50), nullable=False)
    _aliases = Column(Text, nullable=False, default="[]", server_default="[]", name="aliases")
    curriculum_paths = relationship(
        "KnowledgePointCurriculum", back_populates="point",
        cascade="all, delete-orphan", lazy="selectin",
        order_by="KnowledgePointCurriculum.id",
    )

    @property
    def aliases(self):
        return json.loads(self._aliases or "[]")

    @aliases.setter
    def aliases(self, value):
        self._aliases = json.dumps(value, ensure_ascii=False)

    def to_dict(self):
        return {
            "code": self.code, "name": self.name,
            "course_id": self.course_id,
            "original_name": self.original_name, "source": self.source,
            "aliases": self.aliases,
            "curriculum_paths": [row.to_dict() for row in self.curriculum_paths],
        }


class KnowledgePointCurriculum(Base):
    """Textbook recommendations; these never assign a question's chapter."""

    __tablename__ = "knowledge_point_curriculums"
    __table_args__ = (
        UniqueConstraint("point_code", "version_code", "compulsory", "chapter", "knowledge", "reference_section", "level", name="uq_knowledge_point_curriculum_path"),
        CheckConstraint("level IN ('leaf', 'parent', 'chapter')", name="ck_knowledge_point_curriculum_level"),
        Index("idx_knowledge_point_curriculums_lookup", "version_code", "compulsory", "chapter", "knowledge", "point_code"),
    )
    id = Column(Integer, primary_key=True)
    point_code = Column(String(100), ForeignKey("knowledge_points.code", ondelete="CASCADE"), nullable=False, index=True)
    version_code = Column(String(50), nullable=False)
    course_id = Column(
        String(64), nullable=False, default="cn_hs_math",
        server_default="cn_hs_math", index=True,
    )
    compulsory = Column(String(100), nullable=False)
    chapter = Column(String(100), nullable=False)
    knowledge = Column(String(100), nullable=False, default="", server_default="")
    reference_section = Column(String(200), nullable=False, default="", server_default="")
    level = Column(String(20), nullable=False)
    point = relationship("KnowledgePoint", back_populates="curriculum_paths")

    def to_dict(self):
        return {field: getattr(self, field) for field in (
            "version_code", "compulsory", "chapter", "knowledge",
            "reference_section", "level",
        )}


class QuestionKnowledgePoint(Base):
    """Confirmed selections and suggestions, with their evidence kept intact."""

    __tablename__ = "question_knowledge_points"
    __table_args__ = (
        UniqueConstraint("question_id", "point_code", name="uq_question_knowledge_point"),
        CheckConstraint("position >= 0", name="ck_question_knowledge_point_position"),
        CheckConstraint("role IN ('main', 'auxiliary')", name="ck_question_knowledge_point_role"),
        CheckConstraint("status IN ('confirmed', 'suggested')", name="ck_question_knowledge_point_status"),
        Index("idx_question_knowledge_points_filter", "point_code", "role", "status", "question_id"),
    )
    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    point_code = Column(String(100), ForeignKey("knowledge_points.code", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False, default="main", server_default="main")
    status = Column(String(20), nullable=False, default="confirmed", server_default="confirmed")
    position = Column(Integer, nullable=False, default=0, server_default="0")
    # JSON supports legacy string evidence and structured research evidence.
    scope = Column(Text, nullable=False, default="null", server_default="null")
    evidence_source = Column(Text, nullable=False, default="null", server_default="null")
    evidence = Column(Text, nullable=False, default="null", server_default="null")
    reason = Column(Text, nullable=False, default="null", server_default="null")
    origin = Column(Text, nullable=False, default="null", server_default="null")
    question = relationship("Question", back_populates="knowledge_points")
    point = relationship("KnowledgePoint", lazy="joined")

    def to_summary_dict(self):
        """Only the fields needed by a question-list label, with no audit JSON."""
        return {
            "code": self.point_code, "name": self.point.name,
            "role": self.role, "status": self.status,
        }

    def to_dict(self):
        return {
            "code": self.point_code, "name": self.point.name,
            "role": self.role, "status": self.status,
            **{field: json.loads(getattr(self, field) or "null") for field in (
                "scope", "evidence_source", "evidence", "reason", "origin",
            )},
        }


class QuestionAnnotationState(Base):
    """A compact revision guard; source bodies and annotation arrays stay elsewhere."""

    __tablename__ = "question_annotation_states"
    __table_args__ = (
        CheckConstraint("generation >= 1", name="ck_annotation_generation"),
        CheckConstraint("state IN ('pending', 'reviewed', 'stale', 'needs_evidence')", name="ck_annotation_state"),
        CheckConstraint("review_status IN ('pending', 'approved', 'rejected')", name="ck_annotation_review"),
        Index("idx_annotation_course_state", "course_id", "state"),
    )
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    generation = Column(Integer, nullable=False, default=1)
    course_id = Column(String(64), nullable=False)
    source_fingerprint = Column(String(64), nullable=False)
    catalog_digest = Column(String(64), nullable=False)
    policy_version = Column(String(100), nullable=False)
    state = Column(String(20), nullable=False, default="pending")
    review_status = Column(String(20), nullable=False, default="pending")
    proposal_digest = Column(String(64), nullable=False, default="")
    annotation_digest = Column(String(64), nullable=False)
    batch_id = Column(String(200), nullable=False, default="")
    annotator_id = Column(String(200), nullable=False, default="")
    reviewer_id = Column(String(200), nullable=False, default="")
    review_note = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=_utcnow_naive)

    def to_dict(self):
        return {
            column.name: (
                self.updated_at.isoformat() if self.updated_at else None
            ) if column.name == "updated_at" else getattr(self, column.name)
            for column in self.__table__.columns
        }


class QuestionTeachingFacet(Base):
    """Question-specific teaching observations, separate from point identities."""

    __tablename__ = "question_teaching_facets"
    __table_args__ = (
        CheckConstraint("facet_type IN ('core', 'condition', 'method', 'pitfall')", name="ck_teaching_facet_type"),
        CheckConstraint("status IN ('suggested', 'confirmed')", name="ck_teaching_facet_status"),
        CheckConstraint("evidence_source IN ('content', 'answer_markdown', 'review', 'inferred')", name="ck_teaching_facet_source"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="ck_teaching_facet_confidence"),
        CheckConstraint("position >= 0", name="ck_teaching_facet_position"),
        CheckConstraint("(evidence_quote = '' AND evidence_source = 'inferred') OR (evidence_quote != '' AND evidence_source != 'inferred')", name="ck_teaching_facet_evidence"),
        Index("idx_teaching_facets_course_type", "course_id", "facet_type", "question_id"),
    )
    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id = Column(String(64), nullable=False)
    facet_type = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    evidence_source = Column(String(30), nullable=False)
    evidence_quote = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="suggested")
    confidence = Column(Float, nullable=True)
    origin = Column(Text, nullable=False)
    position = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {key: getattr(self, key) for key in (
            "facet_type", "content", "evidence_source", "evidence_quote",
            "status", "confidence", "origin", "position",
        )}


class QuestionDerivedProfile(Base):
    """100% rebuildable scalar search & inventory cache keyed by question ID."""

    __tablename__ = "question_derived_profile"
    __table_args__ = (
        CheckConstraint("effective_tier IS NULL OR (effective_tier >= 1 AND effective_tier <= 4)",
                        name="ck_derived_effective_tier_range"),
        Index("idx_derived_profile_course_tier", "course_id", "effective_tier"),
        Index("idx_derived_profile_course_source", "course_id", "source_tier", "source_exam_kind"),
        Index("idx_derived_profile_course_slot", "course_id", "source_slot_band"),
        Index("idx_derived_profile_course_roles", "course_id", "effective_roles_mask"),
    )
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    course_id = Column(String(64), nullable=False)
    profile_version = Column(Integer, nullable=False, default=1)
    topic_catalog_digest = Column(String(64), nullable=False, default="")
    effective_tier = Column(Integer, nullable=True)
    effective_tier_source = Column(String(24), nullable=False, default="unknown")
    calc_load = Column(Integer, nullable=True)
    synthesis_span = Column(Integer, nullable=False, default=0)
    effective_roles_mask = Column(Integer, nullable=False, default=0)
    source_year = Column(Integer, nullable=True)
    source_exam_kind = Column(String(32), nullable=False, default="unknown")
    source_tier = Column(String(24), nullable=False, default="unknown")
    source_item_no = Column(Integer, nullable=True)
    source_slot_band = Column(String(16), nullable=False, default="unknown")
    source_adapted = Column(Boolean, nullable=False, default=False)
    stem_chars = Column(Integer, nullable=False, default=0)
    subquestion_count = Column(Integer, nullable=False, default=0)
    has_figure = Column(Boolean, nullable=False, default=False)
    has_pitfall_facet = Column(Boolean, nullable=False, default=False)
    annotation_fresh = Column(Boolean, nullable=False, default=False)


class QuestionDerivedTopic(Base):
    """Rebuildable narrow index for O(1) index-only topic facet counting."""

    __tablename__ = "question_derived_topics"
    __table_args__ = (
        Index("idx_derived_topics_qid", "question_id"),
    )
    course_id = Column(String(64), primary_key=True, nullable=False)
    topic_id = Column(String(100), primary_key=True, nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True, nullable=False)
    match_strength = Column(Integer, nullable=False, default=1)


@event.listens_for(Base.metadata, "after_create")
def _ensure_question_fts_after_create(_target, connection, tables=None, **_kw):
    if connection.dialect.name != "sqlite":
        return
    if tables is not None and QuestionDerivedProfile.__table__ not in tables:
        return
    from qsmith.questions.fts_search import ensure_fts_table
    ensure_fts_table(connection)


@event.listens_for(Base.metadata, "after_drop")
def _drop_question_fts_after_drop(_target, connection, tables=None, **_kw):
    if connection.dialect.name != "sqlite":
        return
    if tables is not None and QuestionDerivedProfile.__table__ not in tables:
        return
    connection.exec_driver_sql("DROP TABLE IF EXISTS question_fts")


class QuestionSourceLabel(Base):
    """Explicit book source numbers; duplicate targets remain detectable."""

    __tablename__ = "question_source_labels"
    __table_args__ = (
        UniqueConstraint("question_id", "book_key", "label_key", name="uq_question_source_label"),
        Index("idx_question_source_labels_lookup", "book_key", "label_key", "question_id"),
    )
    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    book_key = Column(String(200), nullable=False)
    label_key = Column(String(100), nullable=False)
    original_label = Column(String(200), nullable=False)


class QuestionReference(Base):
    """One prose occurrence bound to an identity, independently of variants."""

    __tablename__ = "question_references"
    __table_args__ = (
        UniqueConstraint("source_question_id", "field", "start", "end", "label_key", name="uq_question_reference_occurrence"),
        CheckConstraint("field IN ('content', 'answer_markdown', 'review')", name="ck_question_reference_field"),
        CheckConstraint("start >= 0 AND end > start", name="ck_question_reference_span"),
        CheckConstraint("resolution_state IN ('resolved', 'unresolved', 'ambiguous')", name="ck_question_reference_state"),
        CheckConstraint("resolution_state = 'resolved' OR target_question_id IS NULL", name="ck_question_reference_target_state"),
        Index("idx_question_references_unresolved", "book_key", "label_key", "resolution_state"),
    )
    id = Column(Integer, primary_key=True)
    source_question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    target_question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    field = Column(String(30), nullable=False)
    start = Column(Integer, nullable=False)
    end = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    label_key = Column(String(100), nullable=False, default="", server_default="")
    book_key = Column(String(200), nullable=False, default="", server_default="")
    field_sha256 = Column(String(64), nullable=False)
    prefix = Column(Text, nullable=False, default="", server_default="")
    suffix = Column(Text, nullable=False, default="", server_default="")
    resolution_state = Column(String(20), nullable=False, default="unresolved", server_default="unresolved")
    reason = Column(String(100), nullable=False, default="", server_default="")


class QuestionFingerprint(Base):
    """Rebuildable duplicate-detection indexes derived from question content."""

    __tablename__ = "question_fingerprints"

    __table_args__ = (
        Index(
            "idx_question_fingerprints_exact",
            "fingerprint_version",
            "exact_hash",
        ),
        Index(
            "idx_question_fingerprints_band0",
            "fingerprint_version",
            "band0",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band1",
            "fingerprint_version",
            "band1",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band2",
            "fingerprint_version",
            "band2",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band3",
            "fingerprint_version",
            "band3",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band4",
            "fingerprint_version",
            "band4",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band5",
            "fingerprint_version",
            "band5",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band6",
            "fingerprint_version",
            "band6",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band7",
            "fingerprint_version",
            "band7",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band0",
            "fingerprint_version",
            "text_band0",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band1",
            "fingerprint_version",
            "text_band1",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band2",
            "fingerprint_version",
            "text_band2",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band3",
            "fingerprint_version",
            "text_band3",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band4",
            "fingerprint_version",
            "text_band4",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band5",
            "fingerprint_version",
            "text_band5",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band6",
            "fingerprint_version",
            "text_band6",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band7",
            "fingerprint_version",
            "text_band7",
            "token_count",
        ),
    )

    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    fingerprint_version = Column(Integer, primary_key=True, nullable=False)
    content_revision_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    exact_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    critical_math_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    answer_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    simhash_hex = Column(
        String(32), default="", server_default=text("''"), nullable=False
    )
    token_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    choice_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    figure_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    visible_image_hashes = Column(
        Text, default="[]", server_default=text("'[]'"), nullable=False
    )
    tikz_hashes = Column(
        Text, default="[]", server_default=text("'[]'"), nullable=False
    )
    text_band0 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band1 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band2 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band3 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band4 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band5 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band6 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band7 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    band0 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band1 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band2 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band3 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band4 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band5 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band6 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band7 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    status = Column(
        String(20),
        default="pending",
        server_default=text("'pending'"),
        nullable=False,
    )
    updated_at = Column(
        DateTime,
        default=_utcnow_naive,
        onupdate=_utcnow_naive,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

class Paper(Base):
    __tablename__ = "papers"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    subtitle = Column(String(200), default="")
    paper_type = Column(String(50), default="exam")  # exam, quiz, handout
    total_score = Column(Integer, default=150)
    metadata_json = Column(Text, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive)

    def to_dict(self):
        meta = {}
        try:
            parsed_meta = json.loads(self.metadata_json or "{}")
            meta = parsed_meta if isinstance(parsed_meta, dict) else {}
        except Exception:
            meta = {}
        return {
            "id": self.id,
            "title": self.title,
            "subtitle": self.subtitle,
            "paper_type": self.paper_type,
            "total_score": self.total_score,
            "course_id": meta.get("course_id", "cn_hs_math"),
            "curriculum_id": meta.get("curriculum_id"),
            "show_secret": meta.get("show_secret", True),
            "show_notice": meta.get("show_notice", True),
            "subject_label": meta.get("subject_label"),
            "section_order": normalize_section_order(meta.get("section_order")),
            "custom_sections": meta.get("custom_sections") or [],
            "province_group_id": meta.get("province_group_id"),
            "exam_structure": meta.get("exam_structure"),
            "metadata_json": self.metadata_json,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }

class PaperQuestion(Base):
    __tablename__ = "paper_questions"

    __table_args__ = (
        UniqueConstraint("paper_id", "order_index", name="uq_paper_question_order"),
        CheckConstraint("score >= 0", name="ck_paper_question_score_nonnegative"),
    )

    id = Column(Integer, primary_key=True, index=True)
    paper_id = Column(
        Integer,
        ForeignKey("papers.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    order_index = Column(Integer, default=0)
    score = Column(Integer, default=5)

    def to_dict(self):
        return {
            "id": self.id,
            "paper_id": self.paper_id,
            "question_id": self.question_id,
            "order_index": self.order_index,
            "score": self.score
        }

# Dependency to get db session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Create tables
def init_db():
    from qsmith.storage.db_migrations import (
        LEGACY_REQUIRED_TABLES,
        LATEST_SCHEMA_VERSION,
        REQUIRED_TABLES,
        create_pre_migration_backup,
        ensure_question_sort_index,
        migrate_database,
        schema_version,
    )

    # Refuse a future schema before create_all or any legacy ALTER can mutate it.
    current_version = schema_version(engine)
    if current_version > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库版本 {current_version} 高于程序支持版本 "
            f"{LATEST_SCHEMA_VERSION}，请升级程序。"
        )
    with engine.connect() as connection:
        existing_tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        core_tables = existing_tables & LEGACY_REQUIRED_TABLES
        if existing_tables:
            upgradeable_layouts = (
                {"questions"},
                {"questions", "question_curriculums"},
                LEGACY_REQUIRED_TABLES,
            )
            if current_version != 0:
                upgradeable_layouts = (LEGACY_REQUIRED_TABLES,)
            if core_tables not in upgradeable_layouts:
                missing = ", ".join(sorted(LEGACY_REQUIRED_TABLES - core_tables))
                raise RuntimeError(f"数据库结构不完整，缺少必要数据表: {missing}")
            if current_version >= LATEST_SCHEMA_VERSION:
                missing = REQUIRED_TABLES - existing_tables
                if missing:
                    raise RuntimeError(
                        "数据库结构不完整，缺少必要数据表: "
                        + ", ".join(sorted(missing))
                    )

            # Old releases legitimately had only the question tables.  Accept
            # those known layouts, but reject a similarly named damaged table
            # before create_all can disguise the missing core columns.
            required_columns = {
                "questions": {
                    "id", "content", "question_type", "category_compulsory",
                    "category_chapter", "category_knowledge", "difficulty",
                    "source", "answer_markdown", "image_paths", "created_at",
                },
                "question_curriculums": {
                    "id", "question_id", "version_code", "compulsory",
                    "chapter", "knowledge",
                },
                "papers": {
                    "id", "title", "subtitle", "paper_type", "total_score",
                    "metadata_json", "created_at",
                },
                "paper_questions": {
                    "id", "paper_id", "question_id", "order_index", "score",
                },
            }
            if current_version >= 3:
                required_columns["questions"].add("answer_tikz_assets")
            if current_version >= 4:
                required_columns["questions"].add("tikz_reference_image_path")
            if current_version >= 5:
                required_columns["questions"].add("content_tikz_assets")
            if current_version >= 10:
                required_columns["questions"].add("image_layouts")
            if current_version >= 17:
                required_columns["questions"].update({"subject", "course_id"})
                required_columns["question_curriculums"].add("course_id")
            if current_version >= 9:
                required_columns["questions"].add("figure_size")
                required_columns["questions"].add("figure_align_custom")
            for table_name in core_tables:
                columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                }
                missing_columns = required_columns[table_name] - columns
                if missing_columns:
                    missing = ", ".join(sorted(missing_columns))
                    raise RuntimeError(
                        f"数据库表 {table_name} 缺少核心字段: {missing}"
                    )
    pre_migration_backup = None
    if current_version < LATEST_SCHEMA_VERSION and existing_tables:
        pre_migration_backup = create_pre_migration_backup(
            engine,
            from_version=current_version,
            to_version=LATEST_SCHEMA_VERSION,
        )

    if existing_tables:
        # Existing databases must leave fingerprint table/index creation or
        # replacement to the explicit migration transaction below.  create_all
        # remains responsible only for filling the known legacy core layout
        # when upgrading very old question-only databases.
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Question.__table__,
                QuestionCurriculum.__table__,
                Paper.__table__,
                PaperQuestion.__table__,
            ],
        )
    else:
        Base.metadata.create_all(bind=engine)
    # Create indexes manually and execute automatic migrations for SQLite databases to ensure maximum performance at scale
    try:
        with engine.begin() as conn:
            # Check column existence
            cursor = conn.execute(text("PRAGMA table_info(questions)"))
            columns = [row[1] for row in cursor.fetchall()]

            if "review" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN review TEXT DEFAULT ''"))
                print("Added column 'review' to questions table successfully.")

            if "association_group_id" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN association_group_id VARCHAR(100) DEFAULT ''"))
                print("Added column 'association_group_id' to questions table successfully.")

            if "tikz_code" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN tikz_code TEXT DEFAULT ''"))
                print("Added column 'tikz_code' to questions table successfully.")

            if "figure_align" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN figure_align VARCHAR(50) DEFAULT 'right'"))
                print("Added column 'figure_align' to questions table successfully.")

            if "tags" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN tags TEXT DEFAULT ''"))
                print("Added column 'tags' to questions table successfully.")

            if "usage_count" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN usage_count INTEGER DEFAULT 0"))
                print("Added column 'usage_count' to questions table successfully.")

            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_compulsory ON questions (category_compulsory)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_chapter ON questions (category_chapter)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_knowledge ON questions (category_knowledge)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_question_type ON questions (question_type)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_difficulty ON questions (difficulty)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_association_group_id ON questions (association_group_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_tags ON questions (tags)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_usage_count ON questions (usage_count)"))

            # Create indexes on question_curriculums
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_question_curriculums_lookup ON question_curriculums (version_code, compulsory, chapter, knowledge)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_question_curriculums_qid ON question_curriculums (question_id)"))

            # Auto-migrate legacy data to A-version question_curriculums
            cursor = conn.execute(text("SELECT COUNT(*) FROM question_curriculums"))
            count = cursor.fetchone()[0]
            if count == 0:
                conn.execute(text("""
                    INSERT INTO question_curriculums (question_id, version_code, compulsory, chapter, knowledge)
                    SELECT id, 'A', category_compulsory, category_chapter, category_knowledge
                    FROM questions
                """))
                print("Successfully auto-migrated legacy question categories to A-version question_curriculums mapping.")
    except Exception as e:
        raise RuntimeError("数据库旧字段或索引迁移失败，服务已停止启动") from e

    migration_result = migrate_database(
        engine, pre_migration_backup=pre_migration_backup
    )
    migration_result.update(ensure_question_sort_index(
        engine,
        pre_migration_backup=(pre_migration_backup or migration_result.get("backup")),
    ))
    from qsmith.questions.fts_search import ensure_fts_table
    with engine.begin() as conn:
        ensure_fts_table(conn)
    from qsmith.curriculum.knowledge_points import seed_all_catalogs
    with sessionmaker(bind=engine)() as catalog_session:
        seed_all_catalogs(catalog_session)
        catalog_session.commit()
    configure_sqlite_wal(engine)
    if (migration_result.get("from_version") != migration_result.get("to_version")
            or migration_result.get("added_question_sort_indexes")):
        print(f"[Database] Schema migration complete: {migration_result}")
