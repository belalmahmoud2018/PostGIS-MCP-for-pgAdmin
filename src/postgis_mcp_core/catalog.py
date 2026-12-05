"""PostgreSQL/PostGIS catalog discovery: databases, schemas, tables, geometry metadata, indexes, constraints."""

from __future__ import annotations

from typing import Any

from psycopg import sql as psql

from .db import DatabaseManager


class CatalogService:
    """Read-only metadata & spatial schema inspection without guessing table or column names."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def list_databases(self) -> dict[str, Any]:
        sql_text = """
            SELECT
                d.datname AS name,
                pg_catalog.pg_get_userbyid(d.datdba) AS owner,
                pg_catalog.pg_encoding_to_char(d.encoding) AS encoding,
                d.datallowconn AS allow_connections,
                pg_database_size(d.datname) AS size_bytes,
                pg_size_pretty(pg_database_size(d.datname)) AS size_pretty
            FROM pg_catalog.pg_database d
            WHERE NOT d.datistemplate
            ORDER BY d.datname;
        """
        return self.db.execute_query(sql_text=sql_text, operation_name="list_databases")

    def list_schemas(self, *, database: str | None = None, include_system: bool = False) -> dict[str, Any]:
        where_clause = (
            ""
            if include_system
            else "WHERE LEFT(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'"
        )
        sql_text = f"""
            SELECT
                n.nspname AS schema_name,
                pg_catalog.pg_get_userbyid(n.nspowner) AS owner,
                pg_catalog.obj_description(n.oid, 'pg_namespace') AS description
            FROM pg_catalog.pg_namespace n
            {where_clause}
            ORDER BY n.nspname;
        """
        return self.db.execute_query(sql_text=sql_text, database=database, operation_name="list_schemas")

    def list_layers_and_tables(
        self,
        *,
        database: str | None = None,
        schema: str | None = None,
        spatial_only: bool = False,
    ) -> dict[str, Any]:
        params: list[Any] = []
        filters = [
            "c.relkind IN ('r', 'p', 'v', 'm', 'f')",
            "LEFT(n.nspname, 3) <> 'pg_'",
            "n.nspname <> 'information_schema'",
        ]
        if schema:
            filters.append("n.nspname = %s")
            params.append(schema)
        if spatial_only:
            filters.append("(gc.f_geometry_column IS NOT NULL OR gg.f_geography_column IS NOT NULL)")

        where_sql = " AND ".join(filters)
        sql_text = f"""
            SELECT
                n.nspname AS schema_name,
                c.relname AS table_name,
                CASE c.relkind
                    WHEN 'r' THEN 'table'
                    WHEN 'p' THEN 'partitioned_table'
                    WHEN 'v' THEN 'view'
                    WHEN 'm' THEN 'materialized_view'
                    WHEN 'f' THEN 'foreign_table'
                END AS object_type,
                pg_catalog.pg_get_userbyid(c.relowner) AS owner,
                c.reltuples::bigint AS estimated_rows,
                pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size,
                COALESCE(gc.f_geometry_column, gg.f_geography_column) AS geometry_column,
                CASE
                    WHEN gc.f_geometry_column IS NOT NULL THEN 'geometry'
                    WHEN gg.f_geography_column IS NOT NULL THEN 'geography'
                    ELSE NULL
                END AS spatial_storage_type,
                COALESCE(gc.type, gg.type) AS geometry_type,
                COALESCE(gc.coord_dimension, gg.coord_dimension) AS coord_dimension,
                COALESCE(gc.srid, gg.srid) AS srid,
                srs.auth_name || ':' || srs.auth_srid AS crs_authority,
                pg_catalog.obj_description(c.oid, 'pg_class') AS comment
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            LEFT JOIN public.geometry_columns gc
                ON gc.f_table_schema = n.nspname AND gc.f_table_name = c.relname
            LEFT JOIN public.geography_columns gg
                ON gg.f_table_schema = n.nspname AND gg.f_table_name = c.relname
            LEFT JOIN public.spatial_ref_sys srs
                ON srs.srid = COALESCE(gc.srid, gg.srid)
            WHERE {where_sql}
            ORDER BY n.nspname, c.relname;
        """
        res = self.db.execute_query(
            sql_text=sql_text,
            params=params,
            database=database,
            operation_name="list_layers_and_tables",
        )
        # Fallback if PostGIS is not yet enabled (geometry_columns does not exist)
        if not res.get("ok") and "geometry_columns" in str(res.get("error", "")):
            fallback_filters = [
                "c.relkind IN ('r', 'p', 'v', 'm', 'f')",
                "LEFT(n.nspname, 3) <> 'pg_'",
                "n.nspname <> 'information_schema'",
            ]
            fb_params: list[Any] = []
            if schema:
                fallback_filters.append("n.nspname = %s")
                fb_params.append(schema)
            fb_sql = f"""
                SELECT
                    n.nspname AS schema_name,
                    c.relname AS table_name,
                    CASE c.relkind
                        WHEN 'r' THEN 'table'
                        WHEN 'p' THEN 'partitioned_table'
                        WHEN 'v' THEN 'view'
                        WHEN 'm' THEN 'materialized_view'
                        WHEN 'f' THEN 'foreign_table'
                    END AS object_type,
                    pg_catalog.pg_get_userbyid(c.relowner) AS owner,
                    c.reltuples::bigint AS estimated_rows,
                    pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size,
                    NULL::text AS geometry_column,
                    NULL::text AS spatial_storage_type,
                    NULL::text AS geometry_type,
                    NULL::int AS coord_dimension,
                    NULL::int AS srid,
                    NULL::text AS crs_authority,
                    pg_catalog.obj_description(c.oid, 'pg_class') AS comment
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE {' AND '.join(fallback_filters)}
                ORDER BY n.nspname, c.relname;
            """
            res = self.db.execute_query(
                sql_text=fb_sql,
                params=fb_params,
                database=database,
                operation_name="list_layers_and_tables_no_postgis",
            )
            res["postgis_enabled"] = False
        else:
            res["postgis_enabled"] = True
        return res

    def describe_table(
        self,
        *,
        schema: str,
        table: str,
        database: str | None = None,
        sample_limit: int = 5,
    ) -> dict[str, Any]:
        """Inspect columns, constraints, indexes, exact row count, spatial metadata, extent, and sample rows."""
        with self.db.connection(database=database) as (conn, target):
            cols = conn.execute(
                """
                SELECT
                    a.attnum AS ordinal_position,
                    a.attname AS column_name,
                    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                    NOT a.attnotnull AS is_nullable,
                    pg_catalog.pg_get_expr(d.adbin, d.adrelid) AS column_default,
                    pg_catalog.col_description(a.attrelid, a.attnum) AS description
                FROM pg_catalog.pg_attribute a
                JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE n.nspname = %s AND c.relname = %s
                    AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum;
                """,
                [schema, table],
            ).fetchall()

            if not cols:
                return {
                    "ok": False,
                    "error": f"Table or view '{schema}.{table}' not found in database '{target.database}'.",
                    "target": {"database": target.database, "schema": schema, "table": table},
                }

            constraints = conn.execute(
                """
                SELECT
                    con.conname AS constraint_name,
                    con.contype AS constraint_type,
                    pg_catalog.pg_get_constraintdef(con.oid, true) AS definition
                FROM pg_catalog.pg_constraint con
                JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relname = %s
                ORDER BY con.conname;
                """,
                [schema, table],
            ).fetchall()

            indexes = conn.execute(
                """
                SELECT
                    indexname,
                    indexdef
                FROM pg_catalog.pg_indexes
                WHERE schemaname = %s AND tablename = %s
                ORDER BY indexname;
                """,
                [schema, table],
            ).fetchall()

            qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
            count_row = conn.execute(psql.SQL("SELECT COUNT(*) AS cnt FROM {}").format(qualified)).fetchone()
            exact_count = int(count_row["cnt"]) if count_row else 0

            spatial_info: list[dict[str, Any]] = []
            try:
                geom_cols = conn.execute(
                    """
                    SELECT f_geometry_column AS column_name, coord_dimension, srid, type AS geometry_type, 'geometry' AS storage_type
                    FROM public.geometry_columns
                    WHERE f_table_schema = %s AND f_table_name = %s
                    UNION ALL
                    SELECT f_geography_column AS column_name, coord_dimension, srid, type AS geometry_type, 'geography' AS storage_type
                    FROM public.geography_columns
                    WHERE f_table_schema = %s AND f_table_name = %s;
                    """,
                    [schema, table, schema, table],
                ).fetchall()
                for gcol in geom_cols:
                    gcol_dict = dict(gcol)
                    if gcol_dict.get("srid") and gcol_dict["srid"] > 0:
                        srs = conn.execute(
                            "SELECT auth_name, auth_srid, srtext, proj4text FROM public.spatial_ref_sys WHERE srid = %s",
                            [gcol_dict["srid"]],
                        ).fetchone()
                        if srs:
                            gcol_dict["srs"] = dict(srs)
                    # Compute 2D extent safely
                    col_ident = psql.Identifier(gcol_dict["column_name"])
                    if gcol_dict["storage_type"] == "geometry":
                        ext = conn.execute(
                            psql.SQL(
                                "SELECT ST_XMin(e) AS minx, ST_YMin(e) AS miny, ST_XMax(e) AS maxx, ST_YMax(e) AS maxy "
                                "FROM (SELECT ST_Extent({}) AS e FROM {}) t"
                            ).format(col_ident, qualified)
                        ).fetchone()
                    else:
                        ext = conn.execute(
                            psql.SQL(
                                "SELECT ST_XMin(e) AS minx, ST_YMin(e) AS miny, ST_XMax(e) AS maxx, ST_YMax(e) AS maxy "
                                "FROM (SELECT ST_Extent({}::geometry) AS e FROM {}) t"
                            ).format(col_ident, qualified)
                        ).fetchone()
                    if ext:
                        gcol_dict["extent"] = dict(ext)
                    spatial_info.append(gcol_dict)
            except Exception:
                conn.rollback()

            # Sample rows (convert geometry/geography to WKT/GeoJSON snippet to keep readable)
            geom_names = {g["column_name"]: g["storage_type"] for g in spatial_info}
            select_exprs = []
            for c in cols:
                cname = c["column_name"]
                c_ident = psql.Identifier(cname)
                if cname in geom_names:
                    if geom_names[cname] == "geometry":
                        select_exprs.append(
                            psql.SQL("LEFT(ST_AsText({}), 160) AS {}").format(c_ident, c_ident)
                        )
                    else:
                        select_exprs.append(
                            psql.SQL("LEFT(ST_AsText({}::geometry), 160) AS {}").format(c_ident, c_ident)
                        )
                else:
                    select_exprs.append(c_ident)

            sample_sql = psql.SQL("SELECT {} FROM {} LIMIT %s").format(
                psql.SQL(", ").join(select_exprs),
                qualified,
            )
            samples = [dict(r) for r in conn.execute(sample_sql, [max(1, min(sample_limit, 25))]).fetchall()]

            return {
                "ok": True,
                "target": {
                    "server": target.server_name,
                    "host": target.host,
                    "port": target.port,
                    "database": target.database,
                    "schema": schema,
                    "table": table,
                },
                "row_count": exact_count,
                "columns": [dict(c) for c in cols],
                "constraints": [dict(c) for c in constraints],
                "indexes": [dict(i) for i in indexes],
                "spatial_columns": spatial_info,
                "sample_rows": samples,
            }
