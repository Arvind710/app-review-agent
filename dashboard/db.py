"""Data access layer: ReadOnlyDB + GuardedWriter + migration runner (arch §2.1–§2.2).

Two connection types, and only two:
- ReadOnlyDB: mode=ro — structurally cannot write.
- GuardedWriter: every statement is checked against the write-path allowlist
  (design §11.3) BEFORE execution; anything else raises WritePathViolation.
  This is a runtime mechanism, not a convention (ADR-5); test_write_paths
  exercises it, including adversarial shapes (edgecases §13.5).
"""
from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_S = 30.0

# Tables the dashboard may write, by scope (arch §2.1; §3.1 ownership matrix).
UI_WRITABLE = {
    "actions": {"insert", "update"},
    "recommendations": {"insert", "update"},
    "theme_lineage": {"insert", "update", "delete"},
}
# postrun additionally owns its bookkeeping tables (dashboard-owned objects).
POSTRUN_WRITABLE = {
    **UI_WRITABLE,
    "schema_migrations": {"insert"},
    "dq_results": {"insert", "update", "delete"},
    "postrun_log": {"insert", "delete"},
    "postrun_lock": {"insert", "update", "delete"},
}

_FORBIDDEN_TOKENS = re.compile(
    r"(?<![a-z_])(attach|detach|pragma|vacuum|reindex)(?![a-z_])", re.IGNORECASE
)
_DML = re.compile(
    r"^(?:insert(?:\s+or\s+(?:ignore|replace|abort|fail|rollback))?\s+into"
    r"|update(?:\s+or\s+\w+)?"
    r"|delete\s+from)\s+([\"'`\[]?)([a-zA-Z_][a-zA-Z0-9_]*)",
    re.IGNORECASE,
)
_DDL_MIGRATION = re.compile(
    r"^(?:create\s+(?:table|index|unique\s+index|view|virtual\s+table)(?:\s+if\s+not\s+exists)?"
    r"|alter\s+table"
    r"|drop\s+(?:view|index|table)(?:\s+if\s+exists)?)\s",
    re.IGNORECASE,
)


class WritePathViolation(Exception):
    """A statement outside the design-§11.3 write paths reached the writer."""


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return sql.strip()


def _check_statement(sql: str, writable: dict, allow_ddl: bool) -> None:
    """Raise WritePathViolation unless `sql` is a single allowed statement."""
    text = _strip_comments(sql).strip().rstrip(";").strip()
    if not text:
        raise WritePathViolation("empty statement")
    if ";" in text:
        raise WritePathViolation("multi-statement strings are not allowed")
    if _FORBIDDEN_TOKENS.search(text):
        raise WritePathViolation("forbidden token (ATTACH/PRAGMA/...) in statement")
    lowered = text.lower()
    if lowered.startswith("with"):
        # CTE-wrapped writes are denied outright (edgecases §13.5).
        raise WritePathViolation("CTE-wrapped statements are not allowed on the writer")
    if lowered.startswith("select"):
        return  # reads are harmless on the writer (used for check-and-set flows)
    m = _DML.match(text)
    if m:
        table = m.group(2).lower()
        verb = lowered.split(None, 1)[0]
        if verb == "insert" or lowered.startswith("insert"):
            op = "insert"
        elif verb == "update":
            op = "update"
        else:
            op = "delete"
        if table in writable and op in writable[table]:
            return
        raise WritePathViolation(f"{op} on '{table}' is outside the write paths")
    if _DDL_MIGRATION.match(text):
        if allow_ddl:
            return
        raise WritePathViolation("DDL is only allowed from the migration runner")
    raise WritePathViolation(f"statement not recognized as an allowed write: {text[:60]!r}")


class ReadOnlyDB:
    """mode=ro connection factory. WAL-aware; cannot write by construction."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_S
            )
            self._conn.row_factory = sqlite3.Row
        return self._conn

    @contextmanager
    def connect(self):
        """Expose the read-only connection (mode=ro: writes raise OperationalError)."""
        yield self._connection()

    def query(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        return self._connection().execute(sql, tuple(params)).fetchall()

    def one(self, sql: str, params: Iterable = ()) -> Optional[sqlite3.Row]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def data_version(self) -> int:
        """PRAGMA data_version — the reliable cross-connection change signal
        (edgecases §11.3; file mtime is unreliable under WAL)."""
        # A dummy SELECT might be needed to start a read transaction in SQLite 
        # to see the new data_version from other connections. 
        # Wait, the simplest is to just start a new read transaction if not in one, 
        # but execute in autocommit mode implicitly starts and commits one.
        return self._connection().execute("PRAGMA data_version").fetchone()[0]


class GuardedWriter:
    """Narrow writer with a statement allowlist checked before execution."""

    def __init__(self, db_path: str, scope: str = "ui"):
        if scope not in ("ui", "postrun"):
            raise ValueError(f"unknown writer scope: {scope}")
        self.db_path = db_path
        self.scope = scope
        self._writable = POSTRUN_WRITABLE if scope == "postrun" else UI_WRITABLE
        self._allow_ddl = False  # only the migration runner flips this
        self._conn: Optional[sqlite3.Connection] = None

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, timeout=BUSY_TIMEOUT_S)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        _check_statement(sql, self._writable, self._allow_ddl)
        return self._connection().execute(sql, tuple(params))

    def executemany(self, sql: str, seq) -> sqlite3.Cursor:
        _check_statement(sql, self._writable, self._allow_ddl)
        return self._connection().executemany(sql, seq)

    def commit(self) -> None:
        self._connection().commit()

    def rollback(self) -> None:
        self._connection().rollback()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "GuardedWriter":
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()


# ---------------------------------------------------------------------------
# Migrations & views (arch §3.3)
# ---------------------------------------------------------------------------

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
VIEWS_SQL = Path(__file__).parent / "views.sql"

_DUP_COLUMN = re.compile(r"duplicate column name", re.IGNORECASE)
_EXISTS = re.compile(r"(table|index|view) .* already exists", re.IGNORECASE)


def _split_statements(script: str) -> list[str]:
    return [s.strip() for s in _strip_comments(script).split(";") if s.strip()]


def apply_migrations(db_path: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations in order; one transaction per file, ledger row
    recorded in the same transaction (edgecases §3.4). Returns versions applied.

    'Duplicate column' on ADD COLUMN and 'already exists' on CREATE are treated
    as satisfied-and-recorded (edgecases §3.7).
    """
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_S)
    applied: list[str] = []
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
        done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
        for path in sorted(migrations_dir.glob("*.sql")):
            version = path.stem
            if version in done:
                continue
            statements = _split_statements(path.read_text())
            try:
                conn.execute("BEGIN")
                for stmt in statements:
                    try:
                        conn.execute(stmt)
                    except sqlite3.OperationalError as e:
                        if _DUP_COLUMN.search(str(e)) or _EXISTS.search(str(e)):
                            logger.info("migration %s: '%s' already satisfied", version, stmt[:40])
                            continue
                        raise
                conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
                conn.commit()
                applied.append(version)
            except Exception:
                conn.rollback()
                raise
        return applied
    finally:
        conn.close()


def pending_migrations(db_path: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_S)
    try:
        try:
            done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
        except sqlite3.OperationalError:
            done = set()
        return [p.stem for p in sorted(migrations_dir.glob("*.sql")) if p.stem not in done]
    finally:
        conn.close()


def apply_views(db_path: str, views_sql: Path = VIEWS_SQL) -> None:
    """Drop-and-recreate the layer-1 views, idempotently (arch §2.2)."""
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_S)
    try:
        for stmt in _split_statements(views_sql.read_text()):
            conn.execute(stmt)
        conn.commit()
    finally:
        conn.close()
