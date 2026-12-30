"""Read-only PostgreSQL access. Every call uses a fresh, short-lived connection."""

import json
import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg

from postgres_mcp.config import MAX_ROWS, Settings
from postgres_mcp.validator import validate_select

logger = logging.getLogger(__name__)

MAX_CELL_CHARS = 2_000
MAX_RESULT_CHARS = 100_000

# Ordinary, partitioned and foreign tables, views and materialized views.
_RELATIONS = """
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'f', 'v', 'm')
      AND has_any_column_privilege(c.oid, 'SELECT')
"""

_KIND = """CASE c.relkind WHEN 'v' THEN 'view' WHEN 'm' THEN 'materialized view'
           WHEN 'f' THEN 'foreign table' ELSE 'table' END"""

_COLUMNS = """
    SELECT c.relname, {kind}, a.attname,
           format_type(a.atttypid, a.atttypmod),
           NOT a.attnotnull,
           pg_get_expr(d.adbin, d.adrelid),
           col_description(c.oid, a.attnum)
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_catalog.pg_attribute a
      ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'f', 'v', 'm')
      AND has_column_privilege(c.oid, a.attnum, 'SELECT')
      AND (%(table)s::text IS NULL OR c.relname = %(table)s)
    ORDER BY c.relname, a.attnum
""".format(kind=_KIND)


class DatabaseError(RuntimeError):
    """A database problem with a message that is safe to show the client."""


def _cell(value: Any) -> Any:
    """Convert a database value to a bounded, JSON-safe value."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if isinstance(value, (dict, list)):
        text = json.dumps(value, default=str)
        if len(text) <= MAX_CELL_CHARS:
            return json.loads(text)
    else:
        text = str(value)
    if len(text) > MAX_CELL_CHARS:
        return text[:MAX_CELL_CHARS] + "...[truncated]"
    return text


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @contextmanager
    def _session(self) -> Iterator[psycopg.Connection]:
        """A read-only transaction with timeouts, always rolled back."""
        timeout = str(self.settings.statement_timeout_ms)
        try:
            with psycopg.connect(
                self.settings.database_url,
                connect_timeout=10,
                application_name="postgres-mcp",
                client_encoding="utf8",
            ) as conn:
                conn.read_only = True  # psycopg issues BEGIN READ ONLY
                try:
                    # SET LOCAL equivalents: also safe behind transaction poolers.
                    conn.execute(
                        """SELECT set_config('statement_timeout', %s, true),
                                  set_config('lock_timeout', '3000', true),
                                  set_config('idle_in_transaction_session_timeout', '15000', true),
                                  set_config('search_path', 'pg_catalog, public', true),
                                  set_config('standard_conforming_strings', 'on', true)""",
                        (timeout,),
                    )
                    yield conn
                finally:
                    conn.rollback()
        except psycopg.errors.QueryCanceled:
            raise DatabaseError(
                f"Query exceeded the {timeout} ms statement timeout. Add filters or aggregate less data."
            ) from None
        except psycopg.Error as exc:
            if exc.sqlstate is None:
                logger.error("Database connection failed: %s", type(exc).__name__)
                raise DatabaseError(
                    "Could not talk to the database. Check DATABASE_URL and that PostgreSQL is running."
                ) from None
            hint = f" Hint: {exc.diag.message_hint}" if exc.diag.message_hint else ""
            raise DatabaseError(f"PostgreSQL error: {exc.diag.message_primary}{hint}") from None

    def list_tables(self) -> list[dict[str, Any]]:
        query = f"""SELECT c.relname, {_KIND},
                           CASE WHEN c.reltuples >= 0 THEN c.reltuples::bigint END,
                           obj_description(c.oid, 'pg_class')
                    {_RELATIONS} ORDER BY c.relname"""
        with self._session() as conn:
            rows = conn.execute(query).fetchall()
        return [
            {"name": name, "type": kind, "estimated_rows": est, "comment": comment}
            for name, kind, est, comment in rows
        ]

    def _tables_with_columns(self, conn: psycopg.Connection, table: str | None) -> list[dict[str, Any]]:
        tables: dict[str, dict[str, Any]] = {}
        for rel, kind, column, type_, nullable, default, comment in conn.execute(
            _COLUMNS, {"table": table}
        ):
            entry = tables.setdefault(rel, {"name": rel, "type": kind, "columns": []})
            entry["columns"].append(
                {"name": column, "type": type_, "nullable": nullable, "default": default, "comment": comment}
            )
        return list(tables.values())

    def schema(self) -> dict[str, Any]:
        with self._session() as conn:
            return {"schema": "public", "tables": self._tables_with_columns(conn, None)}

    def describe_table(self, table: str) -> dict[str, Any]:
        with self._session() as conn:
            found = self._tables_with_columns(conn, table)
            if not found:
                raise DatabaseError(
                    f"No readable table or view named '{table}' in schema public. Call list_tables."
                )
            constraints = conn.execute(
                f"""SELECT k.conname, pg_get_constraintdef(k.oid)
                    FROM pg_catalog.pg_constraint k
                    WHERE k.conrelid = (SELECT c.oid {_RELATIONS} AND c.relname = %s)
                    ORDER BY k.conname""",
                (table,),
            ).fetchall()
        return {**found[0], "constraints": [{"name": n, "definition": d} for n, d in constraints]}

    def run_select(self, sql: str, max_rows: int = MAX_ROWS) -> dict[str, Any]:
        validate_select(sql, self.settings.extra_functions)
        limit = max(1, min(max_rows, MAX_ROWS))
        with self._session() as conn:
            # A server-side cursor transfers only the rows we fetch, and
            # PostgreSQL itself refuses to DECLARE one for a data-modifying query.
            with conn.cursor(name="mcp_select") as cur:
                cur.execute(sql)
                columns = [c.name for c in cur.description or []]
                fetched = cur.fetchmany(limit + 1)

        rows: list[list[Any]] = []
        size = 0
        truncated = len(fetched) > limit
        for record in fetched[:limit]:
            row = [_cell(v) for v in record]
            size += len(json.dumps(row, default=str))
            if size > MAX_RESULT_CHARS:
                truncated = True
                break
            rows.append(row)
        return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated}
