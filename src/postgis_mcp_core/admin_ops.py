"""PostgreSQL/PostGIS administrative operations: DB/schema/table/view/index/role management, EXPLAIN, VACUUM, backup/restore."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from psycopg import sql as psql

from .db import DatabaseManager, PermissionDeniedError
from .safety import classify_sql


def _discover_pg_tool(tool_name: str, configured_bin_dir: str = "") -> Path | None:
    """Locate PostgreSQL CLI binary (pg_dump, pg_restore, psql, raster2pgsql) safely without relying on dev PATH."""
    exe = f"{tool_name}.exe" if not tool_name.endswith(".exe") else tool_name
    candidates: list[Path] = []
    if configured_bin_dir:
        candidates.append(Path(configured_bin_dir) / exe)
    for ver in ("19", "18", "17", "16", "15"):
        candidates.append(Path(rf"C:\Program Files\PostgreSQL\{ver}\bin") / exe)
    for c in candidates:
        if c.is_file():
            return c
    found = shutil.which(tool_name)
    return Path(found) if found else None


class AdminService:
    """Database, schema, table, view, index, role, performance, maintenance, and backup operations."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def create_database(
        self,
        *,
        name: str,
        enable_postgis: bool = True,
        owner: str | None = None,
        maintenance_db: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_database_create:
            raise PermissionDeniedError(
                "Creating a database is not allowed under current permission settings."
            )
        target = self.db.resolve_target()
        maint_db = maintenance_db or target.maintenance_db or "postgres"

        # Check role privilege first
        priv_res = self.db.execute_query(
            sql_text="SELECT rolsuper, rolcreatedb FROM pg_roles WHERE rolname = current_user",
            database=maint_db,
            operation_name="check_createdb_priv",
        )
        if priv_res.get("ok") and priv_res.get("rows"):
            row = priv_res["rows"][0]
            if not (row.get("rolsuper") or row.get("rolcreatedb")):
                return {
                    "ok": False,
                    "error": f"Current role '{target.username}' lacks CREATEDB or superuser privilege on '{target.host}:{target.port}'.",
                }

        # Check if database already exists
        exists_res = self.db.execute_query(
            sql_text="SELECT 1 AS exists FROM pg_database WHERE datname = %s",
            params=[name],
            database=maint_db,
            operation_name="check_database_exists",
        )
        already_exists = bool(exists_res.get("rows"))

        created = False
        if not already_exists:
            with self.db.connection(database=maint_db, autocommit=True) as (conn, _):
                tpl_row = conn.execute(
                    "SELECT pg_encoding_to_char(encoding) AS enc FROM pg_database WHERE datname = 'template1'"
                ).fetchone()
                tpl_is_utf8 = (tpl_row or {}).get("enc", "").upper() == "UTF8"
                if owner and tpl_is_utf8:
                    create_sql = psql.SQL("CREATE DATABASE {} WITH OWNER {} ENCODING 'UTF8'").format(
                        psql.Identifier(name), psql.Identifier(owner)
                    )
                elif owner:
                    create_sql = psql.SQL(
                        "CREATE DATABASE {} WITH TEMPLATE template0 OWNER {} ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C'"
                    ).format(psql.Identifier(name), psql.Identifier(owner))
                elif tpl_is_utf8:
                    create_sql = psql.SQL("CREATE DATABASE {} WITH ENCODING 'UTF8'").format(
                        psql.Identifier(name)
                    )
                else:
                    create_sql = psql.SQL(
                        "CREATE DATABASE {} WITH TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C'"
                    ).format(psql.Identifier(name))
                conn.execute(create_sql)
            created = True

        postgis_status: dict[str, Any] = {"requested": enable_postgis, "enabled": False}
        if enable_postgis:
            ext_res = self.enable_postgis(database=name)
            postgis_status.update(ext_res)

        self.db.audit.record(
            operation="create_database",
            status="ok",
            target={"host": target.host, "port": target.port, "database": name},
            details={"created": created, "already_exists": already_exists, "postgis": postgis_status},
        )
        return {
            "ok": True,
            "target": {"server": target.server_name, "host": target.host, "port": target.port, "database": name},
            "created": created,
            "already_exists": already_exists,
            "maintenance_db": maint_db,
            "transactional": False,
            "postgis": postgis_status,
        }

    def enable_postgis(self, *, database: str) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("Enabling extensions requires write/DDL permission.")
        try:
            with self.db.connection(database=database, autocommit=False) as (conn, _):
                avail = conn.execute(
                    "SELECT name, default_version, installed_version FROM pg_available_extensions WHERE name = 'postgis'"
                ).fetchone()
                if not avail:
                    return {
                        "ok": False,
                        "enabled": False,
                        "error": "PostGIS extension is not installed/available on this PostgreSQL server.",
                    }
                conn.execute("CREATE EXTENSION IF NOT EXISTS postgis")
                conn.commit()
                full = conn.execute("SELECT PostGIS_Full_Version() AS v").fetchone()
                return {
                    "ok": True,
                    "enabled": True,
                    "version": avail["installed_version"] or avail["default_version"],
                    "postgis_full_version": full["v"] if full else None,
                }
        except Exception as exc:
            return {"ok": False, "enabled": False, "error": str(exc)}

    def drop_database(
        self, *, name: str, confirmation_token: str | None = None
    ) -> dict[str, Any]:
        if name in ("postgres", "template0", "template1"):
            raise PermissionDeniedError(f"Refusing to drop system database '{name}'.")
        target = self.db.resolve_target()
        scope = {"host": target.host, "port": target.port, "database": name, "action": "DROP DATABASE"}
        gate = self.db.check_permission(
            sql_class="destructive",
            operation="drop_database",
            scope_obj=scope,
            confirmation_token=confirmation_token,
            summary=f"DROP DATABASE {name} on {target.host}:{target.port}",
        )
        if gate is not None:
            return gate
        maint = target.maintenance_db or "postgres"
        with self.db.connection(database=maint, autocommit=True) as (conn, _):
            conn.execute(psql.SQL("DROP DATABASE IF EXISTS {}").format(psql.Identifier(name)))
        self.db.audit.record(
            operation="drop_database",
            status="ok",
            target={"host": target.host, "port": target.port, "database": name},
        )
        return {"ok": True, "dropped_database": name, "transactional": False}

    def create_schema(self, *, schema: str, database: str | None = None) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("CREATE SCHEMA requires DDL permission.")
        with self.db.connection(database=database) as (conn, target):
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(schema)))
            conn.commit()
            self.db.audit.record(
                operation="create_schema",
                status="ok",
                target={"database": target.database, "schema": schema},
            )
            return {"ok": True, "target": {"database": target.database, "schema": schema}}

    def create_spatial_table(
        self,
        *,
        schema: str,
        table: str,
        geometry_type: str = "POINT",
        srid: int = 4326,
        geom_column: str = "geom",
        coord_dimension: int = 2,
        storage_type: str = "geometry",
        columns: list[dict[str, Any]] | None = None,
        create_spatial_index: bool = True,
        if_not_exists: bool = True,
        database: str | None = None,
    ) -> dict[str, Any]:
        """Create an empty spatial table (or non-spatial if geometry_type=='NONE') with PK, columns, SRID, and GiST index."""
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("CREATE TABLE requires DDL permission.")

        allowed_types = {
            "POINT", "LINESTRING", "POLYGON", "MULTIPOINT",
            "MULTILINESTRING", "MULTIPOLYGON", "GEOMETRYCOLLECTION", "GEOMETRY", "NONE",
        }
        gtype_norm = geometry_type.upper().strip()
        if gtype_norm not in allowed_types:
            return {"ok": False, "error": f"Unsupported geometry_type '{geometry_type}'. Allowed: {sorted(allowed_types)}"}
        if storage_type not in ("geometry", "geography"):
            return {"ok": False, "error": "storage_type must be 'geometry' or 'geography'."}

        suffix = ""
        if coord_dimension == 3:
            suffix = "Z"
        elif coord_dimension == 4:
            suffix = "ZM"

        col_defs: list[psql.Composable] = [psql.SQL("id BIGSERIAL PRIMARY KEY")]
        for col in (columns or []):
            cname = str(col["name"]).strip()
            if cname.lower() in ("id", geom_column.lower()):
                continue
            ctype = _validate_pg_type(str(col.get("type", "TEXT")))
            nullable = "" if col.get("nullable", True) else " NOT NULL"
            default = col.get("default")
            if default is not None:
                col_defs.append(
                    psql.SQL("{} {} {} DEFAULT %s").format(
                        psql.Identifier(cname), psql.SQL(ctype), psql.SQL(nullable)
                    )
                )
            else:
                col_defs.append(
                    psql.SQL("{} {}{}").format(
                        psql.Identifier(cname), psql.SQL(ctype), psql.SQL(nullable)
                    )
                )

        if gtype_norm != "NONE":
            geom_type_expr = f"{storage_type}({gtype_norm}{suffix}, {int(srid)})"
            col_defs.append(psql.SQL("{} {}").format(psql.Identifier(geom_column), psql.SQL(geom_type_expr)))

        ine = psql.SQL("IF NOT EXISTS ") if if_not_exists else psql.SQL("")
        qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        create_sql = psql.SQL("CREATE TABLE {}{} ({})").format(
            ine, qualified, psql.SQL(", ").join(col_defs)
        )

        with self.db.connection(database=database) as (conn, target):
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(schema)))
            # Note: defaults with literals are uncommon here; if present, disallow arbitrary raw expressions
            conn.execute(create_sql)
            idx_name = None
            if gtype_norm != "NONE" and create_spatial_index:
                idx_name = f"idx_{table}_{geom_column}_gist"
                conn.execute(
                    psql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING GIST ({})").format(
                        psql.Identifier(idx_name), qualified, psql.Identifier(geom_column)
                    )
                )
            conn.commit()
            self.db.audit.record(
                operation="create_spatial_table",
                status="ok",
                target={"database": target.database, "schema": schema, "table": table},
                details={"geometry_type": gtype_norm, "srid": srid, "storage_type": storage_type, "index": idx_name},
            )
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table},
                "geometry_type": gtype_norm,
                "srid": srid,
                "storage_type": storage_type,
                "spatial_index": idx_name,
            }

    def create_view(
        self,
        *,
        schema: str,
        name: str,
        select_sql: str,
        materialized: bool = False,
        replace: bool = False,
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("CREATE VIEW requires DDL permission.")
        if classify_sql(select_sql) != "read":
            raise PermissionDeniedError("View definition must be a read-only SELECT/WITH query.")
        qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(name))
        with self.db.connection(database=database) as (conn, target):
            if materialized:
                if replace:
                    conn.execute(psql.SQL("DROP MATERIALIZED VIEW IF EXISTS {}").format(qualified))
                conn.execute(
                    psql.SQL("CREATE MATERIALIZED VIEW {} AS {}").format(qualified, psql.SQL(select_sql))
                )
            else:
                prefix = "CREATE OR REPLACE VIEW" if replace else "CREATE VIEW"
                conn.execute(
                    psql.SQL("{} {} AS {}").format(psql.SQL(prefix), qualified, psql.SQL(select_sql))
                )
            conn.commit()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "view": name},
                "materialized": materialized,
            }

    def create_index(
        self,
        *,
        schema: str,
        table: str,
        columns: list[str],
        method: str = "btree",
        index_name: str | None = None,
        unique: bool = False,
        concurrently: bool = False,
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("CREATE INDEX requires DDL permission.")
        allowed_methods = {"btree", "gist", "gin", "spgist", "brin", "hash"}
        m = method.lower().strip()
        if m not in allowed_methods:
            return {"ok": False, "error": f"Unsupported index method '{method}'."}
        idx = index_name or f"idx_{table}_{'_'.join(columns)}_{m}"
        qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        cols_sql = psql.SQL(", ").join(psql.Identifier(c) for c in columns)
        uniq_sql = psql.SQL("UNIQUE ") if unique else psql.SQL("")
        conc_sql = psql.SQL("CONCURRENTLY ") if concurrently else psql.SQL("")
        stmt = psql.SQL("CREATE {}INDEX {}IF NOT EXISTS {} ON {} USING {} ({})").format(
            uniq_sql, conc_sql, psql.Identifier(idx), qualified, psql.SQL(m.upper()), cols_sql
        )
        with self.db.connection(database=database, autocommit=concurrently) as (conn, target):
            conn.execute(stmt)
            if not concurrently:
                conn.commit()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table},
                "index_name": idx,
                "method": m,
                "transactional": not concurrently,
            }

    def explain_query(
        self,
        *,
        sql_text: str,
        analyze: bool = False,
        buffers: bool = False,
        database: str | None = None,
    ) -> dict[str, Any]:
        """Explain query plan; blocks EXPLAIN ANALYZE on mutating statements unless read-only."""
        inner_class = classify_sql(sql_text)
        if analyze and inner_class != "read":
            return {
                "ok": False,
                "error": (
                    f"Refusing EXPLAIN ANALYZE on non-read SQL ({inner_class}) because EXPLAIN ANALYZE actually executes the statement. "
                    "Use analyze=False for a cost-only plan without executing."
                ),
            }
        opts = ["FORMAT JSON"]
        if analyze:
            opts.append("ANALYZE TRUE")
            if buffers:
                opts.append("BUFFERS TRUE")
        explain_sql = f"EXPLAIN ({', '.join(opts)}) {sql_text}"
        return self.db.execute_query(
            sql_text=explain_sql,
            database=database,
            operation_name="explain_query",
        )

    def maintain_table(
        self,
        *,
        schema: str,
        table: str,
        action: str = "VACUUM ANALYZE",
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Maintenance commands are disabled in read_only mode.")
        allowed = {"ANALYZE", "VACUUM", "VACUUM ANALYZE", "REINDEX TABLE"}
        act = action.upper().strip()
        if act not in allowed:
            return {"ok": False, "error": f"Unsupported maintenance action '{action}'. Allowed: {sorted(allowed)}"}
        qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        stmt = psql.SQL("{} {}").format(psql.SQL(act), qualified)
        autocommit = act != "ANALYZE"
        with self.db.connection(database=database, autocommit=autocommit) as (conn, target):
            conn.execute(stmt)
            if not autocommit:
                conn.commit()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table},
                "action": act,
                "transactional": not autocommit,
            }

    def backup_database(
        self,
        *,
        output_file: str,
        database: str | None = None,
        fmt: str = "custom",
    ) -> dict[str, Any]:
        target = self.db.resolve_target(database=database)
        pg_dump = _discover_pg_tool("pg_dump", target.pg_bin_dir)
        if not pg_dump:
            return {
                "ok": False,
                "error": "pg_dump executable not found. Configure pg_bin_dir in PostGIS MCP settings inside pgAdmin.",
            }
        out_path = Path(output_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fmt_flag = {"custom": "c", "plain": "p", "tar": "t"}.get(fmt.lower(), "c")
        pwd = self.db.config_store.get_password(host=target.host, port=target.port, username=target.username)
        env = dict(**subprocess.os.environ)
        if pwd is not None:
            env["PGPASSWORD"] = pwd
        cmd = [
            str(pg_dump),
            "-h", target.host,
            "-p", str(target.port),
            "-U", target.username,
            "-F", fmt_flag,
            "-f", str(out_path),
            target.database,
        ]
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
        dt = (time.perf_counter() - t0) * 1000
        if proc.returncode != 0:
            self.db.audit.record(
                operation="backup_database", status="error", target={"database": target.database}, error=proc.stderr
            )
            return {"ok": False, "error": proc.stderr.strip(), "tool": str(pg_dump)}

        # Verify dump archive if custom/tar using pg_restore -l
        verified = False
        verify_items = 0
        if fmt_flag in ("c", "t"):
            pg_restore = _discover_pg_tool("pg_restore", target.pg_bin_dir)
            if pg_restore:
                vproc = subprocess.run([str(pg_restore), "-l", str(out_path)], capture_output=True, text=True, timeout=60)
                if vproc.returncode == 0:
                    verified = True
                    verify_items = len([ln for ln in vproc.stdout.splitlines() if ln.strip() and not ln.startswith(";")])

        self.db.audit.record(
            operation="backup_database",
            status="ok",
            target={"database": target.database},
            duration_ms=dt,
            details={"output_file": str(out_path), "verified": verified, "toc_items": verify_items},
        )
        return {
            "ok": True,
            "target": {"database": target.database},
            "output_file": str(out_path),
            "size_bytes": out_path.stat().st_size if out_path.exists() else 0,
            "format": fmt,
            "verified_toc": verified,
            "toc_items": verify_items,
            "pg_dump_path": str(pg_dump),
            "duration_ms": round(dt, 2),
        }

    def restore_backup(
        self,
        *,
        backup_file: str,
        target_database: str,
        create_target_db: bool = True,
        clean_existing: bool = False,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("Restore requires write/DDL permission.")
        in_path = Path(backup_file)
        if not in_path.is_file():
            return {"ok": False, "error": f"Backup file not found: {backup_file}"}

        if clean_existing:
            gate = self.db.check_permission(
                sql_class="destructive",
                operation="restore_backup",
                scope_obj={"target_database": target_database, "backup_file": str(in_path), "clean": True},
                confirmation_token=confirmation_token,
                summary=f"Restore with --clean into database '{target_database}'",
            )
            if gate is not None:
                return gate

        target = self.db.resolve_target()
        pg_restore = _discover_pg_tool("pg_restore", target.pg_bin_dir)
        if not pg_restore:
            return {"ok": False, "error": "pg_restore executable not found."}

        if create_target_db:
            self.create_database(name=target_database, enable_postgis=False)

        pwd = self.db.config_store.get_password(host=target.host, port=target.port, username=target.username)
        env = dict(**subprocess.os.environ)
        if pwd is not None:
            env["PGPASSWORD"] = pwd
        cmd = [
            str(pg_restore),
            "-h", target.host,
            "-p", str(target.port),
            "-U", target.username,
            "-d", target_database,
        ]
        if clean_existing:
            cmd.extend(["--clean", "--if-exists"])
        cmd.append(str(in_path))

        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
        return {
            "ok": proc.returncode == 0,
            "target_database": target_database,
            "backup_file": str(in_path),
            "warnings_or_errors": proc.stderr.strip() or None,
            "returncode": proc.returncode,
        }


def _validate_pg_type(raw_type: str) -> str:
    """Allow safe common PostgreSQL data types without arbitrary SQL injection."""
    cleaned = raw_type.strip().upper()
    allowed_prefixes = (
        "TEXT", "VARCHAR", "CHAR", "INTEGER", "INT", "BIGINT", "SMALLINT",
        "DOUBLE PRECISION", "REAL", "NUMERIC", "DECIMAL", "BOOLEAN", "BOOL",
        "DATE", "TIMESTAMP", "TIMESTAMPTZ", "JSON", "JSONB", "UUID", "BYTEA",
    )
    for prefix in allowed_prefixes:
        if cleaned == prefix or cleaned.startswith(f"{prefix}("):
            # Ensure only safe characters inside parentheses
            if all(ch.isalnum() or ch in " (),_" for ch in cleaned):
                return cleaned
    return "TEXT"
