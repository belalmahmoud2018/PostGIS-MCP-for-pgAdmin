"""Localhost HTTP control server (127.0.0.1) for pgAdmin PostGIS MCP UI & STDIO bridge."""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

from postgis_mcp_core.antigravity_cfg import configure_antigravity_mcp, detect_antigravity_config_paths
from postgis_mcp_core.config import AppConfig, ConnectionTarget, ExecutionLimits

from .engine import PostgisMcpEngine


def create_tool_dispatch(engine: PostgisMcpEngine) -> dict[str, tuple[str, Callable[..., dict[str, Any]]]]:
    """Map of MCP tool name -> (short description, callable)."""
    return {
        "get_active_context": (
            "Return active bound PostgreSQL server, database, permission mode, and execution limits.",
            lambda **kw: engine.get_status(),
        ),
        "test_connection": (
            "Verify PostgreSQL & PostGIS versions and role privileges on the target database.",
            lambda database=None: engine.db.test_connection(
                target_override=engine.db.resolve_target(database=database)
            ),
        ),
        "list_databases": (
            "List non-template databases, owners, encodings, and sizes on the PostgreSQL server.",
            lambda: engine.catalog.list_databases(),
        ),
        "create_database": (
            "Create a new database (via maintenance DB) and optionally enable PostGIS extension.",
            lambda name, enable_postgis=True, owner=None, maintenance_db=None: engine.admin.create_database(
                name=name, enable_postgis=enable_postgis, owner=owner, maintenance_db=maintenance_db
            ),
        ),
        "enable_postgis": (
            "Enable PostGIS extension in a target database.",
            lambda database: engine.admin.enable_postgis(database=database),
        ),
        "drop_database": (
            "Drop a database (requires scope-bound confirmation_token).",
            lambda name, confirmation_token=None: engine.admin.drop_database(
                name=name, confirmation_token=confirmation_token
            ),
        ),
        "list_schemas": (
            "List schemas in a database.",
            lambda database=None, include_system=False: engine.catalog.list_schemas(
                database=database, include_system=include_system
            ),
        ),
        "create_schema": (
            "Create a schema in a database.",
            lambda schema, database=None: engine.admin.create_schema(schema=schema, database=database),
        ),
        "list_layers_and_tables": (
            "List tables, views, materialized views, geometry types, SRID, CRS authority, and comments.",
            lambda database=None, schema=None, spatial_only=False: engine.catalog.list_layers_and_tables(
                database=database, schema=schema, spatial_only=spatial_only
            ),
        ),
        "describe_table": (
            "Inspect exact columns, types, constraints, indexes, row count, SRID, extent, and sample rows.",
            lambda schema, table, database=None, sample_limit=5: engine.catalog.describe_table(
                schema=schema, table=table, database=database, sample_limit=sample_limit
            ),
        ),
        "create_spatial_table": (
            "Create an empty spatial or non-spatial table with columns, SRID, dimension, and GiST index.",
            lambda schema, table, geometry_type="POINT", srid=4326, geom_column="geom", coord_dimension=2, storage_type="geometry", columns=None, create_spatial_index=True, database=None: engine.admin.create_spatial_table(
                schema=schema,
                table=table,
                geometry_type=geometry_type,
                srid=srid,
                geom_column=geom_column,
                coord_dimension=coord_dimension,
                storage_type=storage_type,
                columns=columns,
                create_spatial_index=create_spatial_index,
                database=database,
            ),
        ),
        "create_view": (
            "Create a regular or materialized view from a read-only SELECT/WITH query.",
            lambda schema, name, select_sql, materialized=False, replace=False, database=None: engine.admin.create_view(
                schema=schema, name=name, select_sql=select_sql, materialized=materialized, replace=replace, database=database
            ),
        ),
        "create_index": (
            "Create a spatial (GIST/SPGIST) or attribute (BTREE/GIN/BRIN) index on a table.",
            lambda schema, table, columns, method="btree", index_name=None, unique=False, concurrently=False, database=None: engine.admin.create_index(
                schema=schema, table=table, columns=columns, method=method, index_name=index_name, unique=unique, concurrently=concurrently, database=database
            ),
        ),
        "execute_sql": (
            "Execute PostgreSQL/PostGIS SQL with permission checks, timeout, row capping, and rollback on error.",
            lambda sql, database=None, max_rows=None, confirmation_token=None: engine.db.execute_query(
                sql_text=sql, database=database, max_rows=max_rows, confirmation_token=confirmation_token
            ),
        ),
        "cancel_query": (
            "Cancel an active running SQL query by query_id via pg_cancel_backend.",
            lambda query_id: engine.db.cancel_query(query_id=query_id),
        ),
        "explain_query": (
            "Return EXPLAIN (FORMAT JSON) execution plan without executing destructive queries.",
            lambda sql, analyze=False, buffers=False, database=None: engine.admin.explain_query(
                sql_text=sql, analyze=analyze, buffers=buffers, database=database
            ),
        ),
        "maintain_table": (
            "Run ANALYZE, VACUUM, VACUUM ANALYZE, or REINDEX TABLE.",
            lambda schema, table, action="VACUUM ANALYZE", database=None: engine.admin.maintain_table(
                schema=schema, table=table, action=action, database=database
            ),
        ),
        "backup_database": (
            "Create and verify a pg_dump backup file.",
            lambda output_file, database=None, fmt="custom": engine.admin.backup_database(
                output_file=output_file, database=database, fmt=fmt
            ),
        ),
        "restore_backup": (
            "Restore a pg_dump archive to a separate or target database.",
            lambda backup_file, target_database, create_target_db=True, clean_existing=False, confirmation_token=None: engine.admin.restore_backup(
                backup_file=backup_file, target_database=target_database, create_target_db=create_target_db, clean_existing=clean_existing, confirmation_token=confirmation_token
            ),
        ),
        "get_format_capabilities": (
            "Return supported vector, tabular, CAD, and raster formats and their constraints.",
            lambda: engine.io.get_capabilities(),
        ),
        "inspect_source_file": (
            "Inspect Shapefile, GeoPackage, GeoJSON, KML/KMZ, GML, GDB, CSV, XLSX, DXF, or GeoTIFF before importing.",
            lambda file_path, layer=None: engine.io.inspect_file(file_path=file_path, layer=layer),
        ),
        "import_file": (
            "Import a spatial, tabular (CSV/XLSX), or CAD (DXF) file into PostGIS with explicit SRID and mode.",
            lambda file_path, schema, table, mode="create", layer=None, srid=None, x_col=None, y_col=None, wkt_col=None, geom_col="geom", encoding=None, confirmation_token=None, database=None: engine.io.import_file(
                file_path=file_path,
                schema=schema,
                table=table,
                mode=mode,
                layer=layer,
                srid=srid,
                x_col=x_col,
                y_col=y_col,
                wkt_col=wkt_col,
                geom_col=geom_col,
                encoding=encoding,
                confirmation_token=confirmation_token,
                database=database,
            ),
        ),
        "export_layer": (
            "Export a PostGIS table or view to Shapefile, GeoPackage, GeoJSON, KML/KMZ, GML, CSV, XLSX, or DXF.",
            lambda schema, table, output_file, fmt=None, target_srid=None, columns=None, where_clause=None, database=None: engine.io.export_layer(
                schema=schema,
                table=table,
                output_file=output_file,
                fmt=fmt,
                target_srid=target_srid,
                columns=columns,
                where_clause=where_clause,
                database=database,
            ),
        ),
        "check_layer_quality": (
            "Audit geometries for invalidity, empty/null shapes, SRID consistency, duplicates, and type mix.",
            lambda schema, table, geom_col=None, unique_key_col=None, database=None: engine.spatial.check_layer_quality(
                schema=schema, table=table, geom_col=geom_col, unique_key_col=unique_key_col, database=database
            ),
        ),
        "repair_geometries": (
            "Preview (dry_run=True) or repair invalid geometries with ST_MakeValid.",
            lambda schema, table, geom_col=None, dry_run=True, database=None: engine.spatial.repair_geometries(
                schema=schema, table=table, geom_col=geom_col, dry_run=dry_run, database=database
            ),
        ),
        "spatial_within_distance": (
            "Extract features from source_table within distance_meters of reference_table using geodesic/metric ST_DWithin.",
            lambda source_schema, source_table, reference_schema, reference_table, distance_meters, output_schema=None, output_table=None, overwrite_output=False, confirmation_token=None, database=None: engine.spatial.spatial_within_distance(
                source_schema=source_schema,
                source_table=source_table,
                reference_schema=reference_schema,
                reference_table=reference_table,
                distance_meters=distance_meters,
                output_schema=output_schema,
                output_table=output_table,
                overwrite_output=overwrite_output,
                confirmation_token=confirmation_token,
                database=database,
            ),
        ),
        "buffer_layer": (
            "Create metric buffer polygons around a spatial layer and save as a new indexed table.",
            lambda schema, table, distance_meters, output_schema, output_table, dissolve=False, overwrite_output=False, confirmation_token=None, database=None: engine.spatial.buffer_layer(
                schema=schema,
                table=table,
                distance_meters=distance_meters,
                output_schema=output_schema,
                output_table=output_table,
                dissolve=dissolve,
                overwrite_output=overwrite_output,
                confirmation_token=confirmation_token,
                database=database,
            ),
        ),
        "transform_layer_crs": (
            "Reproject a spatial layer to target_srid via ST_Transform into a new indexed table.",
            lambda schema, table, target_srid, output_schema, output_table, overwrite_output=False, confirmation_token=None, database=None: engine.spatial.transform_layer_crs(
                schema=schema,
                table=table,
                target_srid=target_srid,
                output_schema=output_schema,
                output_table=output_table,
                overwrite_output=overwrite_output,
                confirmation_token=confirmation_token,
                database=database,
            ),
        ),
        "set_srid": (
            "Assign known SRID metadata (UpdateGeometrySRID) without transforming coordinates.",
            lambda schema, table, srid, geom_col=None, database=None: engine.spatial.set_srid(
                schema=schema, table=table, srid=srid, geom_col=geom_col, database=database
            ),
        ),
        "insert_feature": (
            "Insert a single attribute/geometry feature (WKT + SRID) into a table.",
            lambda schema, table, attributes, wkt=None, srid=None, geom_col="geom", database=None: engine.spatial.insert_feature(
                schema=schema, table=table, attributes=attributes, wkt=wkt, srid=srid, geom_col=geom_col, database=database
            ),
        ),
        "check_network_routing_support": (
            "Check if pgRouting is available for road network routing (distinct from geometric distance).",
            lambda database=None: engine.spatial.check_network_routing_support(database=database),
        ),
        "upsert_layer_metadata": (
            "Create or update metadata (title, description, source, date, license, field descriptions, lineage) for a layer.",
            lambda schema, table, metadata, database=None: engine.metadata.upsert_metadata(
                schema=schema, table=table, metadata=metadata, database=database
            ),
        ),
        "get_layer_metadata": (
            "Read stored metadata for a table or layer.",
            lambda schema, table, database=None: engine.metadata.get_metadata(
                schema=schema, table=table, database=database
            ),
        ),
        "export_layer_metadata": (
            "Export stored layer metadata as JSON.",
            lambda schema, table, output_file, database=None: engine.metadata.export_metadata_json(
                schema=schema, table=table, output_file=output_file, database=database
            ),
        ),
    }


def make_control_handler(engine: PostgisMcpEngine) -> type[BaseHTTPRequestHandler]:
    dispatch = create_tool_dispatch(engine)
    token = engine.config_store.get_or_create_control_token()

    class ControlHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Suppress noisy stderr logging; audit log records operational events
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _is_authorized(self) -> bool:
            auth = self.headers.get("Authorization", "")
            return auth == f"Bearer {token}"

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(200, {"ok": True, "pid": os.getpid()})
                return
            if not self._is_authorized():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            if parsed.path == "/api/status":
                status = engine.get_status()
                status["pid"] = os.getpid()
                status["tools_count"] = len(dispatch)
                self._send_json(200, status)
            elif parsed.path == "/api/tools":
                tools_list = [{"name": k, "description": v[0]} for k, v in dispatch.items()]
                self._send_json(200, {"ok": True, "tools": tools_list})
            elif parsed.path == "/api/logs":
                entries = engine.audit.list_entries(limit=150)
                self._send_json(200, {"ok": True, "entries": entries})
            elif parsed.path == "/api/antigravity":
                paths = [str(p) for p in detect_antigravity_config_paths()]
                exe_path = sys.executable if getattr(sys, "frozen", False) else f"{sys.executable}"
                self._send_json(200, {"ok": True, "config_paths": paths, "executable": exe_path})
            else:
                self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._is_authorized():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if parsed.path == "/api/config":
                cfg = engine.config_store.get()
                if "active_target" in body:
                    cfg.active_target = ConnectionTarget.model_validate(body["active_target"])
                if "limits" in body:
                    cfg.limits = ExecutionLimits.model_validate(body["limits"])
                if "mcp_enabled" in body:
                    cfg.control.mcp_enabled = bool(body["mcp_enabled"])
                updated = engine.config_store.update(cfg)

                pwd = body.get("password")
                if pwd is not None and pwd != "":
                    engine.config_store.set_password(
                        host=updated.active_target.host,
                        port=updated.active_target.port,
                        username=updated.active_target.username,
                        password=str(pwd),
                        persist_dpapi=bool(updated.active_target.save_password_encrypted),
                    )
                engine.audit.record(
                    operation="update_config",
                    status="ok",
                    source="pgadmin",
                    target=updated.active_target.model_dump(),
                    details={"mcp_enabled": updated.control.mcp_enabled, "mode": updated.limits.permission_mode},
                )
                self._send_json(200, engine.get_status())
            elif parsed.path == "/api/test-connection":
                target_dict = body.get("target")
                target_override = ConnectionTarget.model_validate(target_dict) if target_dict else None
                pwd = body.get("password")
                res = engine.db.test_connection(
                    target_override=target_override,
                    password_override=pwd if pwd else None,
                )
                self._send_json(200, res)
            elif parsed.path == "/api/antigravity/configure":
                cmd = body.get("command") or sys.executable
                args = body.get("args")
                if args is None:
                    args = ["--stdio"] if getattr(sys, "frozen", False) else ["-m", "postgis_mcp_server.cli", "--stdio"]
                res = configure_antigravity_mcp(command=cmd, args=args)
                engine.audit.record(operation="configure_antigravity", status="ok", source="pgadmin", details=res)
                self._send_json(200, res)
            elif parsed.path == "/api/logs/clear":
                engine.audit.clear()
                self._send_json(200, {"ok": True})
            elif parsed.path == "/api/tools/call":
                tname = body.get("tool")
                targs = body.get("arguments") or {}
                if tname not in dispatch:
                    self._send_json(404, {"ok": False, "error": f"Unknown tool: {tname}"})
                    return
                try:
                    result = dispatch[tname][1](**targs)
                    self._send_json(200, result)
                except Exception as exc:
                    engine.audit.record(operation=tname, status="error", error=str(exc))
                    self._send_json(200, {"ok": False, "error": str(exc)})
            else:
                self._send_json(404, {"ok": False, "error": "Not found"})

    return ControlHandler


def run_control_server(engine: PostgisMcpEngine, *, host: str = "127.0.0.1", port: int | None = None) -> None:
    cfg = engine.config_store.get()
    bind_host = host if host in ("127.0.0.1", "localhost", "::1") else "127.0.0.1"
    bind_port = port or cfg.control.control_port
    handler_cls = make_control_handler(engine)
    httpd = ThreadingHTTPServer((bind_host, bind_port), handler_cls)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
