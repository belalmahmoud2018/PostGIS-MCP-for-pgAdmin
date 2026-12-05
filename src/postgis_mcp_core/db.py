"""PostgreSQL/PostGIS connection manager, query execution, transactions, and cancellation."""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg import sql as psql
from psycopg.rows import dict_row

from .audit import AuditLogger
from .config import ConfigStore, ConnectionTarget
from .safety import SafetyManager, classify_sql


class TargetContextError(RuntimeError):
    """Raised when target connection or credentials are missing or invalid."""


class PermissionDeniedError(PermissionError):
    """Raised when an operation violates configured permission mode or limits."""


class DatabaseManager:
    """Manages PostgreSQL/PostGIS connections, timeouts, cancellation, and transactions."""

    def __init__(
        self,
        config_store: ConfigStore,
        audit: AuditLogger,
        safety: SafetyManager,
    ) -> None:
        self.config_store = config_store
        self.audit = audit
        self.safety = safety
        self._active_lock = threading.Lock()
        self._active_queries: dict[str, dict[str, Any]] = {}

    def resolve_target(
        self,
        *,
        database: str | None = None,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
    ) -> ConnectionTarget:
        cfg = self.config_store.get()
        target = cfg.active_target.model_copy(deep=True)
        if database:
            target.database = database
        if host:
            target.host = host
        if port:
            target.port = int(port)
        if username:
            target.username = username
        return target

    def _connect(
        self,
        target: ConnectionTarget,
        *,
        autocommit: bool = False,
        password_override: str | None = None,
        statement_timeout_ms: int | None = None,
    ) -> psycopg.Connection[dict[str, Any]]:
        pwd = (
            password_override
            if password_override is not None
            else self.config_store.get_password(
                host=target.host, port=target.port, username=target.username
            )
        )
        conn_kwargs: dict[str, Any] = {
            "host": target.host,
            "port": target.port,
            "dbname": target.database,
            "user": target.username,
            "sslmode": target.sslmode,
            "connect_timeout": 10,
            "autocommit": autocommit,
            "row_factory": dict_row,
            "application_name": "PostGIS_MCP",
        }
        if pwd is not None:
            conn_kwargs["password"] = pwd
        conn = psycopg.connect(**conn_kwargs)
        if statement_timeout_ms is not None and statement_timeout_ms > 0:
            conn.execute(f"SET statement_timeout = {int(statement_timeout_ms)}")
            if not autocommit:
                conn.commit()
        return conn

    @contextmanager
    def connection(
        self,
        *,
        database: str | None = None,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        autocommit: bool = False,
        statement_timeout_ms: int | None = None,
    ) -> Iterator[tuple[psycopg.Connection[dict[str, Any]], ConnectionTarget]]:
        target = self.resolve_target(database=database, host=host, port=port, username=username)
        limits = self.config_store.get().limits
        timeout = statement_timeout_ms if statement_timeout_ms is not None else limits.statement_timeout_ms
        conn = self._connect(target, autocommit=autocommit, statement_timeout_ms=timeout)
        try:
            yield conn, target
        finally:
            conn.close()

    def test_connection(
        self,
        *,
        target_override: ConnectionTarget | None = None,
        password_override: str | None = None,
    ) -> dict[str, Any]:
        target = target_override or self.resolve_target()
        t0 = time.perf_counter()
        try:
            with self._connect(
                target,
                autocommit=True,
                password_override=password_override,
                statement_timeout_ms=10000,
            ) as conn:
                ver_row = conn.execute("SELECT version() AS version, current_database() AS db, current_user AS usr").fetchone()
                pg_version = ver_row["version"] if ver_row else ""
                postgis_ext = conn.execute(
                    "SELECT extversion FROM pg_extension WHERE extname = 'postgis'"
                ).fetchone()
                postgis_full = None
                if postgis_ext:
                    row = conn.execute("SELECT PostGIS_Full_Version() AS full_ver").fetchone()
                    postgis_full = row["full_ver"] if row else None
                privs = conn.execute(
                    "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user"
                ).fetchone()
            dt = (time.perf_counter() - t0) * 1000
            result = {
                "ok": True,
                "target": target.model_dump(),
                "postgresql_version": pg_version,
                "postgis_installed": bool(postgis_ext),
                "postgis_version": postgis_ext["extversion"] if postgis_ext else None,
                "postgis_full_version": postgis_full,
                "role_privileges": dict(privs) if privs else {},
                "latency_ms": round(dt, 2),
            }
            self.audit.record(
                operation="test_connection",
                status="ok",
                target=target.model_dump(),
                duration_ms=dt,
                details={"postgis_installed": bool(postgis_ext)},
            )
            return result
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000
            self.audit.record(
                operation="test_connection",
                status="error",
                target=target.model_dump(),
                duration_ms=dt,
                error=str(exc),
            )
            return {
                "ok": False,
                "target": target.model_dump(),
                "error": str(exc),
                "latency_ms": round(dt, 2),
            }

    def check_permission(
        self,
        *,
        sql_class: str,
        operation: str,
        scope_obj: dict[str, Any],
        confirmation_token: str | None = None,
        summary: str | None = None,
    ) -> dict[str, Any] | None:
        """
        Validate permission mode and destructive confirmation.
        Returns None if permitted, or a structured response dict (e.g., confirmation_required).
        Raises PermissionDeniedError if forbidden by current policy.
        """
        limits = self.config_store.get().limits
        mode = limits.permission_mode

        if mode == "read_only" and sql_class not in ("read", "explain"):
            raise PermissionDeniedError(
                f"Operation '{operation}' ({sql_class}) is blocked because permission_mode is 'read_only'."
            )
        if sql_class in ("ddl", "non_tx") and not limits.allow_ddl and mode != "admin":
            raise PermissionDeniedError(
                f"DDL/maintenance operation '{operation}' is disabled in current settings (allow_ddl=False)."
            )
        if sql_class == "destructive":
            if mode == "read_only" or not limits.allow_drop_replace:
                raise PermissionDeniedError(
                    f"Destructive operation '{operation}' is disabled by policy."
                )
            if limits.require_confirmation_for_destructive:
                ok, err = self.safety.verify_and_consume(
                    token=confirmation_token,
                    operation=operation,
                    scope_obj=scope_obj,
                )
                if not ok:
                    if confirmation_token:
                        raise PermissionDeniedError(err or "Invalid confirmation token.")
                    return self.safety.create_confirmation(
                        operation=operation,
                        scope_obj=scope_obj,
                        summary=summary or operation,
                    )
        return None

    def execute_query(
        self,
        *,
        sql_text: str,
        params: list[Any] | dict[str, Any] | None = None,
        database: str | None = None,
        max_rows: int | None = None,
        confirmation_token: str | None = None,
        operation_name: str = "execute_sql",
        allow_non_tx: bool = False,
        source: str = "mcp",
    ) -> dict[str, Any]:
        """Execute SQL with safety checks, timeout, row capping, transaction/rollback, and audit logging."""
        cfg = self.config_store.get()
        if not cfg.control.mcp_enabled and source == "mcp":
            raise PermissionDeniedError(
                "PostGIS MCP service is currently paused/disabled inside pgAdmin. Enable it in Tools -> PostGIS MCP."
            )

        target = self.resolve_target(database=database)
        sql_class = classify_sql(sql_text)
        scope = {"host": target.host, "port": target.port, "database": target.database, "sql": sql_text.strip()[:200]}

        gate = self.check_permission(
            sql_class=sql_class,
            operation=operation_name,
            scope_obj=scope,
            confirmation_token=confirmation_token,
            summary=f"Execute SQL on {target.database}: {sql_text.strip()[:120]}",
        )
        if gate is not None:
            return gate

        if sql_class == "non_tx" and not allow_non_tx:
            # Non-transactional commands (VACUUM, CREATE DATABASE, REINDEX, CONCURRENTLY) cannot run inside a tx
            autocommit = True
        elif sql_class == "non_tx":
            autocommit = True
        else:
            autocommit = False

        effective_max_rows = min(max_rows or cfg.limits.max_rows, cfg.limits.max_rows)
        query_id = uuid.uuid4().hex[:10]
        t0 = time.perf_counter()

        try:
            with self._connect(
                target,
                autocommit=autocommit,
                statement_timeout_ms=cfg.limits.statement_timeout_ms,
            ) as conn:
                pid_row = conn.execute("SELECT pg_backend_pid() AS pid").fetchone()
                backend_pid = pid_row["pid"] if pid_row else None
                if not autocommit:
                    # Keep the SET/SELECT clean; start actual work
                    pass

                with self._active_lock:
                    self._active_queries[query_id] = {
                        "query_id": query_id,
                        "pid": backend_pid,
                        "host": target.host,
                        "port": target.port,
                        "database": target.database,
                        "username": target.username,
                        "operation": operation_name,
                        "started_at": time.time(),
                    }

                try:
                    cur = conn.execute(sql_text, params if params else None)
                    columns: list[str] = []
                    rows: list[dict[str, Any]] = []
                    total_fetched = 0
                    truncated = False

                    if cur.description is not None:
                        columns = [desc.name for desc in cur.description]
                        fetched = cur.fetchmany(effective_max_rows + 1)
                        if len(fetched) > effective_max_rows:
                            truncated = True
                            rows = [_serialize_row(r) for r in fetched[:effective_max_rows]]
                        else:
                            rows = [_serialize_row(r) for r in fetched]
                        total_fetched = len(rows)

                    rowcount = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else total_fetched

                    if not autocommit:
                        conn.commit()

                    dt = (time.perf_counter() - t0) * 1000
                    res = {
                        "ok": True,
                        "query_id": query_id,
                        "target": {
                            "server": target.server_name,
                            "host": target.host,
                            "port": target.port,
                            "database": target.database,
                        },
                        "sql": sql_text,
                        "sql_class": sql_class,
                        "transactional": not autocommit,
                        "columns": columns,
                        "rows": rows,
                        "returned_rows": len(rows),
                        "rowcount": rowcount,
                        "truncated": truncated,
                        "max_rows_limit": effective_max_rows,
                        "duration_ms": round(dt, 2),
                    }
                    self.audit.record(
                        operation=operation_name,
                        status="ok",
                        target=res["target"],
                        sql=sql_text,
                        duration_ms=dt,
                        details={"rowcount": rowcount, "returned_rows": len(rows), "truncated": truncated},
                        source=source,
                    )
                    return res
                except Exception as exc:
                    if not autocommit:
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                    raise exc
                finally:
                    with self._active_lock:
                        self._active_queries.pop(query_id, None)
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000
            self.audit.record(
                operation=operation_name,
                status="error",
                target={"server": target.server_name, "host": target.host, "port": target.port, "database": target.database},
                sql=sql_text,
                duration_ms=dt,
                error=str(exc),
                source=source,
            )
            return {
                "ok": False,
                "query_id": query_id,
                "target": {
                    "server": target.server_name,
                    "host": target.host,
                    "port": target.port,
                    "database": target.database,
                },
                "sql": sql_text,
                "transactional": not autocommit,
                "rolled_back": not autocommit,
                "error": str(exc),
                "duration_ms": round(dt, 2),
            }

    def list_active_queries(self) -> list[dict[str, Any]]:
        with self._active_lock:
            return list(self._active_queries.values())

    def cancel_query(self, query_id: str) -> dict[str, Any]:
        with self._active_lock:
            info = self._active_queries.get(query_id)
        if not info or not info.get("pid"):
            return {"ok": False, "error": f"Active query '{query_id}' not found or already completed."}
        target = ConnectionTarget(
            host=info["host"],
            port=info["port"],
            database=info["database"],
            username=info["username"],
        )
        try:
            with self._connect(target, autocommit=True, statement_timeout_ms=5000) as conn:
                row = conn.execute("SELECT pg_cancel_backend(%s) AS cancelled", [info["pid"]]).fetchone()
                cancelled = bool(row["cancelled"]) if row else False
                self.audit.record(
                    operation="cancel_query",
                    status="ok" if cancelled else "warning",
                    target={"database": target.database},
                    details={"query_id": query_id, "pid": info["pid"], "cancelled": cancelled},
                )
                return {"ok": cancelled, "query_id": query_id, "pid": info["pid"]}
        except Exception as exc:
            return {"ok": False, "query_id": query_id, "error": str(exc)}


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, (bytes, bytearray, memoryview)):
            out[k] = bytes(v).hex()
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif isinstance(v, (int, float, bool, str, list, dict)) or v is None:
            out[k] = v
        else:
            out[k] = str(v)
    return out


def quote_ident(name: str) -> str:
    """Safely render a single PostgreSQL identifier using psycopg.sql."""
    return psql.Identifier(name).as_string(None)
