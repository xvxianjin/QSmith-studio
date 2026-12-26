"""Pure CJK-bigram + ASCII/LaTeX FTS5 tokenizer and query compiler.

Uses a regular rebuildable SQLite FTS5 virtual table (``question_fts``) with
``unicode61`` tokenization so DELETE/UPDATE work on Python 3.10 Windows SQLite
(< 3.43, where ``contentless_delete=1`` is unavailable). Overlapping CJK bigrams
index 2-char K12 terms (e.g. 导数/平抛/动量) and >=3-char terms compile to exact
ordered FTS5 phrases to prevent false-positive bag-of-bigrams matches.
"""

from __future__ import annotations

from collections.abc import Sequence
import re

from qsmith.questions.question_search import searchable_question_text


_TOKEN_RUN_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+|\\?[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"^[\u3400-\u9fff\uf900-\ufaff]+$")


def tokenize_for_fts(text: str | None, *, mask_image_targets: bool = True) -> str:
    """Convert raw text to space-separated CJK bigrams and normalized ASCII tokens."""

    raw = searchable_question_text(text) if mask_image_targets else str(text or "")
    if not raw:
        return ""
    tokens: list[str] = []
    for match in _TOKEN_RUN_RE.finditer(raw):
        piece = match.group(0)
        if _CJK_RE.match(piece):
            if len(piece) >= 2:
                for idx in range(len(piece) - 1):
                    tokens.append(piece[idx:idx + 2])
        else:
            normalized = piece.lstrip("\\").lower()
            if normalized:
                tokens.append(normalized)
    return " ".join(tokens)


def compile_fts_match_expression(keyword: str | None) -> str | None:
    """Compile a literal user search string to an FTS5 MATCH expression.

    Returns ``None`` whenever the query contains an isolated 1-char CJK term or
    no indexable tokens, signaling callers to fall back to exact SQL ``LIKE``.
    """

    raw = str(keyword or "").strip()
    if not raw or "\x00" in raw:
        return None
    parts: list[str] = []
    for segment in raw.split():
        runs = _TOKEN_RUN_RE.findall(segment)
        if not runs:
            return None
        for piece in runs:
            if _CJK_RE.match(piece):
                if len(piece) == 1:
                    return None
                bigrams = [piece[idx:idx + 2] for idx in range(len(piece) - 1)]
                parts.append('"' + " ".join(bigrams) + '"')
            else:
                normalized = piece.lstrip("\\").lower()
                if not normalized:
                    return None
                safe = normalized.replace('"', '""')
                parts.append(f'"{safe}"')
    return " AND ".join(parts) if parts else None


def _exec(db_or_conn, statement: str, params):
    if hasattr(db_or_conn, "exec_driver_sql"):
        return db_or_conn.exec_driver_sql(statement, params)
    if hasattr(db_or_conn, "execute"):
        # SQLAlchemy Session vs sqlite3 Connection
        if db_or_conn.__class__.__module__.startswith("sqlalchemy"):
            conn = db_or_conn.connection()
            return conn.exec_driver_sql(statement, params)
        return db_or_conn.execute(statement, params)
    raise TypeError("db_or_conn must be a SQLAlchemy Session/Connection or sqlite3.Connection")


def upsert_fts_row(db_or_conn, question_id: int, search_text: str) -> None:
    """Idempotently replace one row in ``question_fts`` keyed by question ID."""

    qid = int(question_id)
    _exec(db_or_conn, "DELETE FROM question_fts WHERE rowid = ?", (qid,))
    _exec(
        db_or_conn,
        "INSERT INTO question_fts(rowid, search_text) VALUES (?, ?)",
        (qid, str(search_text or "")),
    )


def delete_fts_rows(db_or_conn, question_ids: Sequence[int]) -> None:
    """Delete ``question_fts`` rows for removed questions."""

    ids = [int(qid) for qid in dict.fromkeys(question_ids or ())]
    if not ids:
        return
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        _exec(db_or_conn, f"DELETE FROM question_fts WHERE rowid IN ({placeholders})", tuple(batch))


def ensure_fts_table(connection) -> None:
    """Create the rebuildable FTS5 index table if absent."""

    ddl = "CREATE VIRTUAL TABLE IF NOT EXISTS question_fts USING fts5(search_text, tokenize='unicode61')"
    if hasattr(connection, "exec_driver_sql"):
        connection.exec_driver_sql(ddl)
    else:
        connection.execute(ddl)
