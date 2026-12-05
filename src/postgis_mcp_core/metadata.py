"""Geospatial metadata catalog (postgis_mcp_metadata) for tables/layers and provenance."""

from __future__ import annotations

import json
from typing import Any

from psycopg import sql as psql

from .db import DatabaseManager, PermissionDeniedError

METADATA_SCHEMA = "postgis_mcp_meta"
METADATA_TABLE = "layer_metadata"


class MetadataService:
    """Stores, updates, reads, and exports structured geospatial metadata linked to database layers."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def ensure_store(self, *, database: str | None = None) -> None:
        with self.db.connection(database=database) as (conn, _):
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(METADATA_SCHEMA)))
            conn.execute(
                psql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {}.{} (
                        id BIGSERIAL PRIMARY KEY,
                        schema_name TEXT NOT NULL,
                        table_name TEXT NOT NULL,
                        title TEXT,
                        description TEXT,
                        source TEXT,
                        data_date TEXT,
                        imported_at TIMESTAMPTZ DEFAULT now(),
                        updated_at TIMESTAMPTZ DEFAULT now(),
                        responsible_party TEXT,
                        positional_accuracy TEXT,
                        license TEXT,
                        usage_constraints TEXT,
                        field_descriptions JSONB DEFAULT '{{}}'::jsonb,
                        crs_authority TEXT,
                        srid INTEGER,
                        extent_json JSONB,
                        lineage JSONB DEFAULT '[]'::jsonb,
                        UNIQUE (schema_name, table_name)
                    );
                    """
                ).format(psql.Identifier(METADATA_SCHEMA), psql.Identifier(METADATA_TABLE))
            )
            conn.commit()

    def upsert_metadata(
        self,
        *,
        schema: str,
        table: str,
        metadata: dict[str, Any],
        database: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Updating metadata requires write permission.")
        self.ensure_store(database=database)

        # Inspect real CRS / extent from PostGIS when available, never fabricating missing numbers
        srid = metadata.get("srid")
        crs_authority = metadata.get("crs_authority")
        extent_json = metadata.get("extent_json")

        with self.db.connection(database=database) as (conn, target):
            try:
                ginfo = conn.execute(
                    """
                    SELECT f_geometry_column, srid FROM public.geometry_columns
                    WHERE f_table_schema = %s AND f_table_name = %s
                    LIMIT 1
                    """,
                    [schema, table],
                ).fetchone()
                if ginfo:
                    if srid is None:
                        srid = ginfo["srid"]
                    if not crs_authority and srid:
                        srs = conn.execute(
                            "SELECT auth_name || ':' || auth_srid AS auth FROM public.spatial_ref_sys WHERE srid = %s",
                            [srid],
                        ).fetchone()
                        if srs and srs["auth"]:
                            crs_authority = srs["auth"]
                    if extent_json is None:
                        ext = conn.execute(
                            psql.SQL(
                                "SELECT ST_XMin(e) AS minx, ST_YMin(e) AS miny, ST_XMax(e) AS maxx, ST_YMax(e) AS maxy "
                                "FROM (SELECT ST_Extent({}) AS e FROM {}.{}) t"
                            ).format(
                                psql.Identifier(ginfo["f_geometry_column"]),
                                psql.Identifier(schema),
                                psql.Identifier(table),
                            )
                        ).fetchone()
                        if ext and ext["minx"] is not None:
                            extent_json = dict(ext)
            except Exception:
                conn.rollback()

            fields_json = json.dumps(metadata.get("field_descriptions") or {}, ensure_ascii=False)
            lineage_json = json.dumps(metadata.get("lineage") or [], ensure_ascii=False)
            ext_str = json.dumps(extent_json) if extent_json is not None else None

            row = conn.execute(
                psql.SQL(
                    """
                    INSERT INTO {}.{} (
                        schema_name, table_name, title, description, source, data_date,
                        responsible_party, positional_accuracy, license, usage_constraints,
                        field_descriptions, crs_authority, srid, extent_json, lineage, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s::jsonb, %s, %s, %s::jsonb, %s::jsonb, now()
                    )
                    ON CONFLICT (schema_name, table_name) DO UPDATE SET
                        title = COALESCE(EXCLUDED.title, {tbl}.title),
                        description = COALESCE(EXCLUDED.description, {tbl}.description),
                        source = COALESCE(EXCLUDED.source, {tbl}.source),
                        data_date = COALESCE(EXCLUDED.data_date, {tbl}.data_date),
                        responsible_party = COALESCE(EXCLUDED.responsible_party, {tbl}.responsible_party),
                        positional_accuracy = COALESCE(EXCLUDED.positional_accuracy, {tbl}.positional_accuracy),
                        license = COALESCE(EXCLUDED.license, {tbl}.license),
                        usage_constraints = COALESCE(EXCLUDED.usage_constraints, {tbl}.usage_constraints),
                        field_descriptions = CASE
                            WHEN EXCLUDED.field_descriptions = '{{}}'::jsonb THEN {tbl}.field_descriptions
                            ELSE {tbl}.field_descriptions || EXCLUDED.field_descriptions
                        END,
                        crs_authority = COALESCE(EXCLUDED.crs_authority, {tbl}.crs_authority),
                        srid = COALESCE(EXCLUDED.srid, {tbl}.srid),
                        extent_json = COALESCE(EXCLUDED.extent_json, {tbl}.extent_json),
                        lineage = {tbl}.lineage || EXCLUDED.lineage,
                        updated_at = now()
                    RETURNING *;
                    """
                ).format(
                    psql.Identifier(METADATA_SCHEMA),
                    psql.Identifier(METADATA_TABLE),
                    tbl=psql.Identifier(METADATA_TABLE),
                ),
                [
                    schema,
                    table,
                    metadata.get("title"),
                    metadata.get("description"),
                    metadata.get("source"),
                    metadata.get("data_date"),
                    metadata.get("responsible_party"),
                    metadata.get("positional_accuracy"),
                    metadata.get("license"),
                    metadata.get("usage_constraints"),
                    fields_json,
                    crs_authority,
                    srid,
                    ext_str,
                    lineage_json,
                ],
            ).fetchone()

            # Also attach PostgreSQL table comment if title/description provided
            comment_parts = [p for p in [metadata.get("title"), metadata.get("description")] if p]
            if comment_parts:
                try:
                    conn.execute(
                        psql.SQL("COMMENT ON TABLE {}.{} IS %s").format(
                            psql.Identifier(schema), psql.Identifier(table)
                        ),
                        [" — ".join(comment_parts)],
                    )
                except Exception:
                    pass

            conn.commit()
            self.db.audit.record(
                operation="upsert_metadata",
                status="ok",
                target={"database": target.database, "schema": schema, "table": table},
            )
            return {"ok": True, "metadata": _normalize_meta_row(dict(row)) if row else None}

    def get_metadata(
        self,
        *,
        schema: str,
        table: str,
        database: str | None = None,
    ) -> dict[str, Any]:
        with self.db.connection(database=database) as (conn, target):
            exists = conn.execute(
                "SELECT to_regclass(%s) AS reg",
                [f"{METADATA_SCHEMA}.{METADATA_TABLE}"],
            ).fetchone()
            if not exists or not exists["reg"]:
                return {
                    "ok": True,
                    "target": {"database": target.database, "schema": schema, "table": table},
                    "metadata": None,
                    "note": "No PostGIS MCP metadata catalog initialized yet for this database.",
                }
            row = conn.execute(
                psql.SQL("SELECT * FROM {}.{} WHERE schema_name = %s AND table_name = %s").format(
                    psql.Identifier(METADATA_SCHEMA), psql.Identifier(METADATA_TABLE)
                ),
                [schema, table],
            ).fetchone()
            return {
                "ok": True,
                "target": {"database": target.database, "schema": schema, "table": table},
                "metadata": _normalize_meta_row(dict(row)) if row else None,
            }

    def export_metadata_json(
        self,
        *,
        schema: str,
        table: str,
        output_file: str,
        database: str | None = None,
    ) -> dict[str, Any]:
        res = self.get_metadata(schema=schema, table=table, database=database)
        if not res.get("ok"):
            return res
        from pathlib import Path

        out = Path(output_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "postgis-mcp-metadata-v1",
            "note": "Custom PostGIS MCP metadata profile (not claiming ISO 19115/FGDC full compliance).",
            "target": res["target"],
            "metadata": res["metadata"],
        }
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"ok": True, "output_file": str(out), "metadata": res["metadata"]}


def _normalize_meta_row(row: dict[str, Any]) -> dict[str, Any]:
    for k in ("imported_at", "updated_at"):
        if row.get(k) is not None and hasattr(row[k], "isoformat"):
            row[k] = row[k].isoformat()
    return row
