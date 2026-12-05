"""Spatial analysis, CRS guards, geometry quality auditing/repair, and feature editing."""

from __future__ import annotations

from typing import Any

from psycopg import sql as psql

from .db import DatabaseManager, PermissionDeniedError
from .metadata import MetadataService


class SpatialService:
    """Accurate PostGIS spatial analysis, quality validation, and feature editing."""

    def __init__(self, db: DatabaseManager, metadata: MetadataService) -> None:
        self.db = db
        self.metadata = metadata

    def inspect_geometry_column(
        self, *, schema: str, table: str, geom_col: str | None = None, database: str | None = None
    ) -> dict[str, Any]:
        with self.db.connection(database=database) as (conn, _):
            if geom_col:
                row = conn.execute(
                    """
                    SELECT f_geometry_column AS col, srid, type, coord_dimension, 'geometry' AS storage
                    FROM public.geometry_columns
                    WHERE f_table_schema = %s AND f_table_name = %s AND f_geometry_column = %s
                    UNION ALL
                    SELECT f_geography_column AS col, srid, type, coord_dimension, 'geography' AS storage
                    FROM public.geography_columns
                    WHERE f_table_schema = %s AND f_table_name = %s AND f_geography_column = %s
                    LIMIT 1
                    """,
                    [schema, table, geom_col, schema, table, geom_col],
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT f_geometry_column AS col, srid, type, coord_dimension, 'geometry' AS storage
                    FROM public.geometry_columns
                    WHERE f_table_schema = %s AND f_table_name = %s
                    UNION ALL
                    SELECT f_geography_column AS col, srid, type, coord_dimension, 'geography' AS storage
                    FROM public.geography_columns
                    WHERE f_table_schema = %s AND f_table_name = %s
                    LIMIT 1
                    """,
                    [schema, table, schema, table],
                ).fetchone()
            if not row:
                raise ValueError(f"No spatial column found on '{schema}.{table}'.")
            info = dict(row)
            srid = int(info["srid"] or 0)
            info["is_geographic"] = info["storage"] == "geography"
            info["unit"] = "meters" if info["storage"] == "geography" else "unknown"
            if srid > 0:
                srs = conn.execute(
                    "SELECT srtext, proj4text, auth_name || ':' || auth_srid AS authority FROM public.spatial_ref_sys WHERE srid = %s",
                    [srid],
                ).fetchone()
                if srs:
                    srtext = srs["srtext"] or ""
                    info["authority"] = srs["authority"]
                    if srtext.lstrip().upper().startswith("GEOGCS"):
                        info["is_geographic"] = True
                        info["unit"] = "degrees"
                    else:
                        info["is_geographic"] = False
                        if "UNIT[\"metre\"" in srtext or "UNIT[\"meter\"" in srtext.lower() or "+units=m" in (srs["proj4text"] or ""):
                            info["unit"] = "meters"
                        elif "foot" in srtext.lower() or "+units=ft" in (srs["proj4text"] or ""):
                            info["unit"] = "feet"
            return info

    def _metric_expr(self, col_expr: psql.Composable, info: dict[str, Any]) -> tuple[psql.Composable, str]:
        """
        Return an expression guaranteed to measure in meters (either geography cast or existing metric CRS).
        Raises ValueError if SRID == 0 (never calculates meters from unknown SRID!).
        """
        srid = int(info["srid"] or 0)
        if srid <= 0:
            raise ValueError(
                f"Column '{info['col']}' has SRID=0 (unknown coordinate system). "
                "Define the true SRID first (set_srid) before computing metric distances or buffers."
            )
        if info["storage"] == "geography":
            return col_expr, "geography(meters)"
        if info.get("is_geographic"):
            return psql.SQL("({}::geography)").format(col_expr), f"ST_Transform/cast SRID {srid} -> geography(meters)"
        if info.get("unit") == "meters":
            return col_expr, f"projected_meters(SRID {srid})"
        # Non-meter projected CRS (e.g. feet): transform to WGS84 geography for accurate metric math
        return psql.SQL("(ST_Transform({}, 4326)::geography)").format(col_expr), f"ST_Transform(SRID {srid} -> 4326::geography)"

    def check_layer_quality(
        self,
        *,
        schema: str,
        table: str,
        geom_col: str | None = None,
        unique_key_col: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        info = self.inspect_geometry_column(schema=schema, table=table, geom_col=geom_col, database=database)
        gcol = info["col"]
        q_table = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        q_geom = psql.Identifier(gcol)
        geom_as_geom = q_geom if info["storage"] == "geometry" else psql.SQL("{}::geometry").format(q_geom)

        with self.db.connection(database=database) as (conn, target):
            summary = conn.execute(
                psql.SQL(
                    """
                    SELECT
                        COUNT(*) AS total_rows,
                        COUNT(*) FILTER (WHERE {g} IS NULL) AS null_geometries,
                        COUNT(*) FILTER (WHERE {g} IS NOT NULL AND ST_IsEmpty({gg})) AS empty_geometries,
                        COUNT(*) FILTER (WHERE {g} IS NOT NULL AND NOT ST_IsEmpty({gg}) AND NOT ST_IsValid({gg})) AS invalid_geometries,
                        COUNT(DISTINCT ST_AsBinary({gg})) FILTER (WHERE {g} IS NOT NULL) AS distinct_geometries,
                        COUNT(*) FILTER (WHERE {g} IS NOT NULL) AS non_null_geometries
                    FROM {tbl};
                    """
                ).format(g=q_geom, gg=geom_as_geom, tbl=q_table)
            ).fetchone()

            invalid_samples = [
                dict(r)
                for r in conn.execute(
                    psql.SQL(
                        """
                        SELECT ctid::text AS row_ctid, ST_IsValidReason({gg}) AS reason
                        FROM {tbl}
                        WHERE {g} IS NOT NULL AND NOT ST_IsEmpty({gg}) AND NOT ST_IsValid({gg})
                        LIMIT 15;
                        """
                    ).format(g=q_geom, gg=geom_as_geom, tbl=q_table)
                ).fetchall()
            ]

            srid_counts = [
                dict(r)
                for r in conn.execute(
                    psql.SQL("SELECT ST_SRID({gg}) AS srid, COUNT(*) AS cnt FROM {tbl} WHERE {g} IS NOT NULL GROUP BY 1").format(
                        g=q_geom, gg=geom_as_geom, tbl=q_table
                    )
                ).fetchall()
            ]

            geom_types = [
                dict(r)
                for r in conn.execute(
                    psql.SQL("SELECT GeometryType({gg}) AS geom_type, ST_CoordDim({gg}) AS dims, COUNT(*) AS cnt FROM {tbl} WHERE {g} IS NOT NULL GROUP BY 1, 2").format(
                        g=q_geom, gg=geom_as_geom, tbl=q_table
                    )
                ).fetchall()
            ]

            dup_keys = None
            if unique_key_col:
                dups = conn.execute(
                    psql.SQL(
                        "SELECT COUNT(*) AS dup_groups FROM (SELECT {k} FROM {tbl} GROUP BY {k} HAVING COUNT(*) > 1) s"
                    ).format(k=psql.Identifier(unique_key_col), tbl=q_table)
                ).fetchone()
                dup_keys = dups["dup_groups"] if dups else 0

            s = dict(summary)
            dup_geom_count = max(0, int(s["non_null_geometries"]) - int(s["distinct_geometries"]))
            suggestions = []
            if s["invalid_geometries"] > 0:
                suggestions.append("Run repair_geometries (ST_MakeValid) to fix self-intersections or ring errors.")
            if s["null_geometries"] > 0 or s["empty_geometries"] > 0:
                suggestions.append("Review NULL/empty geometries and filter or remove if unintended.")
            if dup_geom_count > 0:
                suggestions.append(f"Found {dup_geom_count} duplicate geometry rows; inspect before spatial joins/dissolves.")
            if int(info["srid"] or 0) == 0:
                suggestions.append("SRID is 0; assign known SRID via set_srid (never guess CRS).")

            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table, "geometry_column": gcol},
                "spatial_info": info,
                "summary": {**s, "duplicate_geometries": dup_geom_count, "duplicate_key_groups": dup_keys},
                "srid_distribution": srid_counts,
                "geometry_types": geom_types,
                "invalid_samples": invalid_samples,
                "suggestions": suggestions,
            }

    def repair_geometries(
        self,
        *,
        schema: str,
        table: str,
        geom_col: str | None = None,
        dry_run: bool = True,
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if not dry_run and cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Repairing geometries requires write permission.")
        info = self.inspect_geometry_column(schema=schema, table=table, geom_col=geom_col, database=database)
        if info["storage"] == "geography":
            return {"ok": False, "error": "ST_MakeValid operates on geometry columns; cast or store as geometry first."}
        q_table = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        q_geom = psql.Identifier(info["col"])

        with self.db.connection(database=database) as (conn, target):
            inv_row = conn.execute(
                psql.SQL("SELECT COUNT(*) AS cnt FROM {} WHERE {} IS NOT NULL AND NOT ST_IsValid({})").format(
                    q_table, q_geom, q_geom
                )
            ).fetchone()
            invalid_count = int(inv_row["cnt"]) if inv_row else 0
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "target": {"database": target.database, "schema": schema, "table": table},
                    "invalid_geometries_to_repair": invalid_count,
                }
            cur = conn.execute(
                psql.SQL("UPDATE {} SET {} = ST_MakeValid({}) WHERE {} IS NOT NULL AND NOT ST_IsValid({})").format(
                    q_table, q_geom, q_geom, q_geom, q_geom
                )
            )
            repaired = cur.rowcount
            conn.commit()
            self.db.audit.record(
                operation="repair_geometries",
                status="ok",
                target={"database": target.database, "schema": schema, "table": table},
                details={"repaired_rows": repaired},
            )
            return {
                "ok": True,
                "dry_run": False,
                "target": {"database": target.database, "schema": schema, "table": table},
                "repaired_rows": repaired,
            }

    def spatial_within_distance(
        self,
        *,
        source_schema: str,
        source_table: str,
        reference_schema: str,
        reference_table: str,
        distance_meters: float,
        output_schema: str | None = None,
        output_table: str | None = None,
        overwrite_output: bool = False,
        confirmation_token: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        """Extract features from source_table within `distance_meters` of any feature in reference_table."""
        if distance_meters <= 0:
            return {"ok": False, "error": "distance_meters must be > 0."}
        src_info = self.inspect_geometry_column(schema=source_schema, table=source_table, database=database)
        ref_info = self.inspect_geometry_column(schema=reference_schema, table=reference_table, database=database)

        if int(src_info["srid"] or 0) <= 0 or int(ref_info["srid"] or 0) <= 0:
            return {
                "ok": False,
                "error": "Both layers must have a known SRID (> 0) before computing metric distance.",
            }

        src_tbl = psql.SQL("{}.{}").format(psql.Identifier(source_schema), psql.Identifier(source_table))
        ref_tbl = psql.SQL("{}.{}").format(psql.Identifier(reference_schema), psql.Identifier(reference_table))
        src_g = psql.SQL("s.{}").format(psql.Identifier(src_info["col"]))
        ref_g = psql.SQL("r.{}").format(psql.Identifier(ref_info["col"]))

        # Use geography if either is geographic or SRIDs differ; use native ST_DWithin if both same metric CRS
        if (
            not src_info["is_geographic"]
            and not ref_info["is_geographic"]
            and src_info["unit"] == "meters"
            and ref_info["unit"] == "meters"
            and src_info["srid"] == ref_info["srid"]
        ):
            dwithin_cond = psql.SQL("ST_DWithin({}, {}, %s)").format(src_g, ref_g)
            dist_expr = psql.SQL("MIN(ST_Distance({}, {}))").format(src_g, ref_g)
            method_note = f"Projected metric CRS (SRID {src_info['srid']}, meters)"
        else:
            src_geog = src_g if src_info["storage"] == "geography" else psql.SQL("ST_Transform({}, 4326)::geography").format(src_g)
            ref_geog = ref_g if ref_info["storage"] == "geography" else psql.SQL("ST_Transform({}, 4326)::geography").format(ref_g)
            dwithin_cond = psql.SQL("ST_DWithin({}, {}, %s)").format(src_geog, ref_geog)
            dist_expr = psql.SQL("MIN(ST_Distance({}, {}))").format(src_geog, ref_geog)
            method_note = "Geodesic geography (WGS84 meters via ST_DWithin)"

        if output_table:
            out_schema = output_schema or source_schema
            cfg = self.db.config_store.get()
            if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
                raise PermissionDeniedError("Saving spatial output table requires write/DDL permission.")
            if overwrite_output:
                gate = self.db.check_permission(
                    sql_class="destructive",
                    operation="spatial_within_distance_overwrite",
                    scope_obj={"schema": out_schema, "table": output_table},
                    confirmation_token=confirmation_token,
                    summary=f"Overwrite output layer {out_schema}.{output_table}",
                )
                if gate is not None:
                    return gate

        with self.db.connection(database=database) as (conn, target):
            # Discover non-geom columns of source_table so we keep attributes cleanly
            cols = [
                r["column_name"]
                for r in conn.execute(
                    """
                    SELECT a.attname AS column_name
                    FROM pg_catalog.pg_attribute a
                    JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                    ORDER BY a.attnum;
                    """,
                    [source_schema, source_table],
                ).fetchall()
            ]
            select_cols = psql.SQL(", ").join(psql.SQL("s.{}").format(psql.Identifier(c)) for c in cols)
            group_cols = select_cols

            core_select = psql.SQL(
                """
                SELECT {sel}, ROUND({dist}::numeric, 2) AS min_distance_m
                FROM {src} s
                JOIN {ref} r ON {cond}
                GROUP BY {grp}
                """
            ).format(sel=select_cols, dist=dist_expr, src=src_tbl, ref=ref_tbl, cond=dwithin_cond, grp=group_cols)

            saved_layer = None
            if output_table:
                out_schema = output_schema or source_schema
                out_qual = psql.SQL("{}.{}").format(psql.Identifier(out_schema), psql.Identifier(output_table))
                conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(out_schema)))
                if overwrite_output:
                    conn.execute(psql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(out_qual))
                conn.execute(psql.SQL("CREATE TABLE {} AS {}").format(out_qual, core_select), [distance_meters])
                idx_name = f"idx_{output_table}_{src_info['col']}_gist"
                conn.execute(
                    psql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING GIST ({})").format(
                        psql.Identifier(idx_name), out_qual, psql.Identifier(src_info["col"])
                    )
                )
                count_row = conn.execute(psql.SQL("SELECT COUNT(*) AS cnt FROM {}").format(out_qual)).fetchone()
                total_matches = int(count_row["cnt"]) if count_row else 0
                conn.commit()
                self.metadata.upsert_metadata(
                    schema=out_schema,
                    table=output_table,
                    database=target.database,
                    metadata={
                        "title": f"{source_table} within {distance_meters}m of {reference_table}",
                        "description": f"Extracted via {method_note}.",
                        "srid": src_info["srid"],
                        "lineage": [
                            {
                                "operation": "spatial_within_distance",
                                "source": f"{source_schema}.{source_table}",
                                "reference": f"{reference_schema}.{reference_table}",
                                "distance_meters": distance_meters,
                                "method": method_note,
                            }
                        ],
                    },
                )
                saved_layer = {"schema": out_schema, "table": output_table, "spatial_index": idx_name}
            else:
                cnt_row = conn.execute(
                    psql.SQL("SELECT COUNT(*) AS cnt FROM ({}) sub").format(core_select),
                    [distance_meters],
                ).fetchone()
                total_matches = int(cnt_row["cnt"]) if cnt_row else 0

            # Fetch limited sample (non-geom + WKT preview)
            preview_cols = [
                psql.SQL("LEFT(ST_AsText(s.{}), 120) AS geom_wkt").format(psql.Identifier(c))
                if c == src_info["col"]
                else psql.SQL("s.{}").format(psql.Identifier(c))
                for c in cols
            ]
            preview_sql = psql.SQL(
                """
                SELECT {psel}, ROUND({dist}::numeric, 2) AS min_distance_m
                FROM {src} s
                JOIN {ref} r ON {cond}
                GROUP BY {grp}
                ORDER BY min_distance_m ASC
                LIMIT 20;
                """
            ).format(
                psel=psql.SQL(", ").join(preview_cols),
                dist=dist_expr,
                src=src_tbl,
                ref=ref_tbl,
                cond=dwithin_cond,
                grp=group_cols,
            )
            samples = [dict(r) for r in conn.execute(preview_sql, [distance_meters]).fetchall()]
            for s_row in samples:
                for k, v in list(s_row.items()):
                    if hasattr(v, "__float__") and not isinstance(v, (int, float)):
                        s_row[k] = float(v)

            self.db.audit.record(
                operation="spatial_within_distance",
                status="ok",
                target={"database": target.database, "source": f"{source_schema}.{source_table}", "reference": f"{reference_schema}.{reference_table}"},
                details={"distance_meters": distance_meters, "total_matches": total_matches, "saved_layer": saved_layer},
            )
            return {
                "ok": True,
                "target": {"database": target.database},
                "source_layer": f"{source_schema}.{source_table}",
                "reference_layer": f"{reference_schema}.{reference_table}",
                "distance_meters": distance_meters,
                "calculation_method": method_note,
                "total_matches": total_matches,
                "returned_sample_rows": len(samples),
                "sample_rows": samples,
                "saved_layer": saved_layer,
            }

    def buffer_layer(
        self,
        *,
        schema: str,
        table: str,
        distance_meters: float,
        output_schema: str,
        output_table: str,
        dissolve: bool = False,
        overwrite_output: bool = False,
        confirmation_token: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("Creating buffer layer requires write/DDL permission.")
        if distance_meters <= 0:
            return {"ok": False, "error": "distance_meters must be > 0."}
        if overwrite_output:
            gate = self.db.check_permission(
                sql_class="destructive",
                operation="buffer_layer_overwrite",
                scope_obj={"schema": output_schema, "table": output_table},
                confirmation_token=confirmation_token,
                summary=f"Overwrite output layer {output_schema}.{output_table}",
            )
            if gate is not None:
                return gate

        info = self.inspect_geometry_column(schema=schema, table=table, database=database)
        gcol = info["col"]
        metric_expr, method_note = self._metric_expr(psql.Identifier(gcol), info)
        if info["storage"] == "geometry" and info.get("is_geographic"):
            buf_expr = psql.SQL("ST_Buffer({}, %s)::geometry").format(metric_expr)
        elif info["storage"] == "geography":
            buf_expr = psql.SQL("ST_Buffer({}, %s)").format(metric_expr)
        elif info.get("unit") == "meters":
            buf_expr = psql.SQL("ST_Buffer({}, %s)").format(metric_expr)
        else:
            buf_expr = psql.SQL("ST_Transform(ST_Buffer({}, %s)::geometry, {})").format(
                metric_expr, psql.Literal(int(info["srid"]))
            )

        src_qual = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        out_qual = psql.SQL("{}.{}").format(psql.Identifier(output_schema), psql.Identifier(output_table))

        with self.db.connection(database=database) as (conn, target):
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(output_schema)))
            if overwrite_output:
                conn.execute(psql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(out_qual))
            if dissolve:
                geom_sql = psql.SQL("ST_Union({})").format(buf_expr)
                create_sql = psql.SQL("CREATE TABLE {} AS SELECT 1 AS id, {} AS {}").format(
                    out_qual, geom_sql, psql.Identifier(gcol)
                )
            else:
                cols = [
                    r["column_name"]
                    for r in conn.execute(
                        """
                        SELECT a.attname AS column_name
                        FROM pg_catalog.pg_attribute a
                        JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                            AND a.attname <> %s
                        ORDER BY a.attnum;
                        """,
                        [schema, table, gcol],
                    ).fetchall()
                ]
                attr_sql = psql.SQL(", ").join(psql.Identifier(c) for c in cols)
                if cols:
                    create_sql = psql.SQL("CREATE TABLE {} AS SELECT {}, {} AS {} FROM {}").format(
                        out_qual, attr_sql, buf_expr, psql.Identifier(gcol), src_qual
                    )
                else:
                    create_sql = psql.SQL("CREATE TABLE {} AS SELECT {} AS {} FROM {}").format(
                        out_qual, buf_expr, psql.Identifier(gcol), src_qual
                    )
            conn.execute(create_sql, [distance_meters])
            idx_name = f"idx_{output_table}_{gcol}_gist"
            conn.execute(
                psql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING GIST ({})").format(
                    psql.Identifier(idx_name), out_qual, psql.Identifier(gcol)
                )
            )
            cnt = conn.execute(psql.SQL("SELECT COUNT(*) AS cnt FROM {}").format(out_qual)).fetchone()["cnt"]
            conn.commit()
            self.metadata.upsert_metadata(
                schema=output_schema,
                table=output_table,
                database=target.database,
                metadata={
                    "title": f"Buffer {distance_meters}m of {schema}.{table}",
                    "description": f"Buffered via {method_note}. Dissolved={dissolve}.",
                    "srid": info["srid"],
                    "lineage": [{"operation": "buffer", "source": f"{schema}.{table}", "distance_meters": distance_meters}],
                },
            )
            return {
                "ok": True,
                "target": {"database": target.database, "schema": output_schema, "table": output_table},
                "feature_count": int(cnt),
                "distance_meters": distance_meters,
                "calculation_method": method_note,
                "spatial_index": idx_name,
            }

    def transform_layer_crs(
        self,
        *,
        schema: str,
        table: str,
        target_srid: int,
        output_schema: str,
        output_table: str,
        overwrite_output: bool = False,
        confirmation_token: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only" or not cfg.limits.allow_ddl:
            raise PermissionDeniedError("Transforming CRS to a new layer requires write/DDL permission.")
        info = self.inspect_geometry_column(schema=schema, table=table, database=database)
        if int(info["srid"] or 0) <= 0:
            return {"ok": False, "error": "Source layer has SRID=0. Use set_srid before ST_Transform."}
        if overwrite_output:
            gate = self.db.check_permission(
                sql_class="destructive",
                operation="transform_crs_overwrite",
                scope_obj={"schema": output_schema, "table": output_table},
                confirmation_token=confirmation_token,
                summary=f"Overwrite {output_schema}.{output_table}",
            )
            if gate is not None:
                return gate

        gcol = info["col"]
        src_qual = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        out_qual = psql.SQL("{}.{}").format(psql.Identifier(output_schema), psql.Identifier(output_table))
        with self.db.connection(database=database) as (conn, target):
            cols = [
                r["column_name"]
                for r in conn.execute(
                    """
                    SELECT a.attname AS column_name
                    FROM pg_catalog.pg_attribute a
                    JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                        AND a.attname <> %s
                    ORDER BY a.attnum;
                    """,
                    [schema, table, gcol],
                ).fetchall()
            ]
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(output_schema)))
            if overwrite_output:
                conn.execute(psql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(out_qual))
            t_expr = psql.SQL("ST_Transform({}, %s)").format(psql.Identifier(gcol))
            if cols:
                attr_sql = psql.SQL(", ").join(psql.Identifier(c) for c in cols)
                conn.execute(
                    psql.SQL("CREATE TABLE {} AS SELECT {}, {} AS {} FROM {}").format(
                        out_qual, attr_sql, t_expr, psql.Identifier(gcol), src_qual
                    ),
                    [int(target_srid)],
                )
            else:
                conn.execute(
                    psql.SQL("CREATE TABLE {} AS SELECT {} AS {} FROM {}").format(
                        out_qual, t_expr, psql.Identifier(gcol), src_qual
                    ),
                    [int(target_srid)],
                )
            idx_name = f"idx_{output_table}_{gcol}_gist"
            conn.execute(
                psql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING GIST ({})").format(
                    psql.Identifier(idx_name), out_qual, psql.Identifier(gcol)
                )
            )
            cnt = conn.execute(psql.SQL("SELECT COUNT(*) AS cnt FROM {}").format(out_qual)).fetchone()["cnt"]
            conn.commit()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": output_schema, "table": output_table},
                "source_srid": info["srid"],
                "target_srid": int(target_srid),
                "feature_count": int(cnt),
                "spatial_index": idx_name,
            }

    def set_srid(
        self, *, schema: str, table: str, srid: int, geom_col: str | None = None, database: str | None = None
    ) -> dict[str, Any]:
        """Assign SRID metadata to geometries via UpdateGeometrySRID (does NOT reproject coordinates)."""
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Updating SRID requires write permission.")
        info = self.inspect_geometry_column(schema=schema, table=table, geom_col=geom_col, database=database)
        with self.db.connection(database=database) as (conn, target):
            conn.execute(
                "SELECT UpdateGeometrySRID(%s, %s, %s, %s)",
                [schema, table, info["col"], int(srid)],
            )
            conn.commit()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table},
                "assigned_srid": int(srid),
                "note": "Assigned SRID label only (UpdateGeometrySRID); coordinates were not transformed.",
            }

    def insert_feature(
        self,
        *,
        schema: str,
        table: str,
        attributes: dict[str, Any],
        wkt: str | None = None,
        srid: int | None = None,
        geom_col: str = "geom",
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Inserting features requires write permission.")
        cols: list[psql.Identifier] = []
        vals_sql: list[psql.Composable] = []
        params: list[Any] = []
        for k, v in attributes.items():
            cols.append(psql.Identifier(k))
            vals_sql.append(psql.SQL("%s"))
            params.append(v)

        if wkt is not None:
            info = self.inspect_geometry_column(schema=schema, table=table, geom_col=geom_col, database=database)
            target_srid = int(srid or info["srid"] or 4326)
            cols.append(psql.Identifier(info["col"]))
            if info["srid"] and int(info["srid"]) != target_srid:
                vals_sql.append(psql.SQL("ST_Transform(ST_GeomFromText(%s, %s), %s)"))
                params.extend([wkt, target_srid, int(info["srid"])])
            else:
                vals_sql.append(psql.SQL("ST_GeomFromText(%s, %s)"))
                params.extend([wkt, target_srid])

        if not cols:
            return {"ok": False, "error": "No attributes or geometry provided to insert."}

        stmt = psql.SQL("INSERT INTO {}.{} ({}) VALUES ({}) RETURNING *").format(
            psql.Identifier(schema),
            psql.Identifier(table),
            psql.SQL(", ").join(cols),
            psql.SQL(", ").join(vals_sql),
        )
        with self.db.connection(database=database) as (conn, target):
            row = conn.execute(stmt, params).fetchone()
            conn.commit()
            return {"ok": True, "target": {"database": target.database, "schema": schema, "table": table}, "inserted": dict(row) if row else None}

    def check_network_routing_support(self, *, database: str | None = None) -> dict[str, Any]:
        """Distinguish road network routing from geometric distance and report exact pgRouting availability."""
        with self.db.connection(database=database) as (conn, target):
            ext = conn.execute(
                "SELECT default_version, installed_version FROM pg_available_extensions WHERE name = 'pgrouting'"
            ).fetchone()
            return {
                "ok": True,
                "database": target.database,
                "pgrouting_available_on_server": bool(ext),
                "pgrouting_installed_in_db": bool(ext and ext["installed_version"]),
                "details": dict(ext) if ext else None,
                "note": (
                    "Road network routing requires pgRouting extension + topologically noded road network (source/target/cost columns), "
                    "which is distinct from Euclidean/geodesic distance."
                ),
            }
