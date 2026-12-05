"""Unit tests for PostGIS MCP core safety, audit redaction, DPAPI config, Antigravity config, and formats."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from postgis_mcp_core.antigravity_cfg import configure_antigravity_mcp, remove_antigravity_mcp
from postgis_mcp_core.audit import AuditLogger, redact_text
from postgis_mcp_core.config import ConfigStore, ConnectionTarget
from postgis_mcp_core.io_formats import IOFormatsService
from postgis_mcp_core.metadata import MetadataService
from postgis_mcp_core.safety import SafetyManager, classify_sql
from postgis_mcp_server.engine import PostgisMcpEngine
from postgis_mcp_server.mcp_app import build_mcp_server


def test_secret_redaction_and_audit(tmp_path: Path):
    txt = "postgresql://postgres:MySecret123@127.0.0.1:5432/gis password=abc bearer tok123"
    masked = redact_text(txt)
    assert "MySecret123" not in masked
    assert "abc" not in masked
    assert "tok123" not in masked

    log = AuditLogger(tmp_path / "ops.jsonl")
    entry = log.record(
        operation="test",
        status="ok",
        target={"database": "gis", "password": "secret"},
        error="password=topsecret",
    )
    assert entry["target"]["password"] == "***"
    assert "topsecret" not in (entry["error"] or "")


def test_sql_classifier():
    assert classify_sql("SELECT * FROM parcels;") == "read"
    assert classify_sql("-- comment\nWITH a AS (SELECT 1) SELECT * FROM a") == "read"
    assert classify_sql("WITH d AS (DELETE FROM x WHERE id=1) SELECT * FROM d") == "write"
    assert classify_sql("DELETE FROM parcels WHERE id = 1") == "write"
    assert classify_sql("DELETE FROM parcels") == "destructive"
    assert classify_sql("DROP TABLE parcels") == "destructive"
    assert classify_sql("VACUUM ANALYZE parcels") == "non_tx"
    assert classify_sql("EXPLAIN SELECT * FROM parcels") == "explain"
    assert classify_sql("EXPLAIN ANALYZE DELETE FROM parcels") == "destructive"


def test_confirmation_token_scope_binding():
    sm = SafetyManager(ttl_seconds=60)
    challenge = sm.create_confirmation(
        operation="drop_database",
        scope_obj={"database": "gis_demo"},
        summary="DROP DATABASE gis_demo",
    )
    tok = challenge["confirmation_token"]

    # Wrong operation or wrong scope must fail
    ok_wrong_op, _ = sm.verify_and_consume(token=tok, operation="other", scope_obj={"database": "gis_demo"})
    assert not ok_wrong_op
    ok_wrong_scope, _ = sm.verify_and_consume(token=tok, operation="drop_database", scope_obj={"database": "prod"})
    assert not ok_wrong_scope

    # Matching scope succeeds once, then cannot be reused
    ok, err = sm.verify_and_consume(token=tok, operation="drop_database", scope_obj={"database": "gis_demo"})
    assert ok and err is None
    ok_reuse, _ = sm.verify_and_consume(token=tok, operation="drop_database", scope_obj={"database": "gis_demo"})
    assert not ok_reuse


def test_config_dpapi_never_writes_plaintext_password(tmp_path: Path):
    cs = ConfigStore(data_dir=tmp_path)
    cs.set_password(host="127.0.0.1", port=5432, username="postgres", password="SuperSecretPassword!", persist_dpapi=True)
    raw_cfg = (tmp_path / "config.json").read_text(encoding="utf-8")
    raw_sec = (tmp_path / "credentials.dpapi.json").read_text(encoding="utf-8")
    assert "SuperSecretPassword!" not in raw_cfg
    assert "SuperSecretPassword!" not in raw_sec
    assert cs.get_password(host="127.0.0.1", port=5432, username="postgres") == "SuperSecretPassword!"


def test_antigravity_config_preserves_other_servers(tmp_path: Path):
    cfg_file = tmp_path / "mcp_config.json"
    cfg_file.write_text(
        json.dumps({"mcpServers": {"arcgis-pro": {"command": "ArcGISProMCP.exe", "args": ["--stdio"]}}}),
        encoding="utf-8",
    )
    res = configure_antigravity_mcp(command="C:\\Program Files\\PostGIS MCP\\postgis-mcp-server.exe", config_paths=[cfg_file])
    assert res["ok"]
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "arcgis-pro" in data["mcpServers"]
    assert "postgis-mcp" in data["mcpServers"]
    assert len(list(tmp_path.glob("mcp_config.json.bak-*"))) == 1

    # Uninstall removes only postgis-mcp
    remove_antigravity_mcp(config_paths=[cfg_file])
    data_after = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "arcgis-pro" in data_after["mcpServers"]
    assert "postgis-mcp" not in data_after["mcpServers"]


def test_format_inspection_and_capabilities(tmp_path: Path):
    from sample_data.generate_sample_data import generate_all

    sdir = tmp_path / "sample"
    files = generate_all(sdir)

    eng = PostgisMcpEngine(data_dir=tmp_path / "data")
    cfg = eng.config_store.get()
    cfg.limits.allowed_io_dirs = [str(sdir)]
    eng.config_store.update(cfg)

    caps = eng.io.get_capabilities()
    by_fmt = {f["format"]: f for f in caps["formats"]}
    assert by_fmt["ESRI Shapefile"]["read"] and by_fmt["ESRI Shapefile"]["write"]
    assert by_fmt["GeoPackage"]["read"] and by_fmt["GeoPackage"]["write"]
    assert by_fmt["DWG (CAD)"]["read"] is False

    shp_info = eng.io.inspect_file(file_path=files["parcels_shp"])
    assert shp_info["ok"] and shp_info["feature_count"] == 5 and shp_info["detected_epsg"] == 4326

    csv_info = eng.io.inspect_file(file_path=files["schools_csv"])
    assert csv_info["ok"] and csv_info["row_count"] == 3

    dxf_info = eng.io.inspect_file(file_path=files["roads_dxf"])
    assert dxf_info["ok"] and dxf_info["total_entities"] == 3

    dwg_file = sdir / "plan.dwg"
    dwg_file.write_bytes(b"AC1032")
    dwg_info = eng.io.inspect_file(file_path=str(dwg_file))
    assert not dwg_info["ok"] and "proprietary" in dwg_info["error"].lower()


def test_mcp_server_registers_tools(tmp_path: Path):
    eng = PostgisMcpEngine(data_dir=tmp_path / "data")
    mcp = build_mcp_server(eng)
    tools = mcp._tool_manager.list_tools()
    names = {t.name for t in tools}
    assert {"test_connection", "create_database", "import_file", "export_layer", "spatial_within_distance", "check_layer_quality"}.issubset(names)


def test_mcp_call_tool_with_name_kwarg_does_not_collide(tmp_path: Path, monkeypatch):
    import asyncio

    eng = PostgisMcpEngine(data_dir=tmp_path / "data")
    called = []
    monkeypatch.setattr(eng.admin, "create_database", lambda **kw: called.append(("create_database", kw)) or {"ok": True, **kw})
    monkeypatch.setattr(eng.admin, "create_view", lambda **kw: called.append(("create_view", kw)) or {"ok": True, **kw})
    mcp = build_mcp_server(eng)

    # Bypass live daemon if running so local dispatch executes cleanly
    import postgis_mcp_server.mcp_app as mcp_app_mod
    monkeypatch.setattr(mcp_app_mod.ControlBridgeClient, "is_daemon_alive", lambda self: False)

    res_db = asyncio.run(mcp.call_tool("create_database", {"name": "GIS_Demo", "enable_postgis": True}))
    res_view = asyncio.run(mcp.call_tool("create_view", {"schema": "public", "name": "v_test", "select_sql": "SELECT 1"}))
    assert res_db is not None and called[0] == ("create_database", {"name": "GIS_Demo", "enable_postgis": True, "owner": None, "maintenance_db": None})
    assert res_view is not None and called[1][0] == "create_view" and called[1][1]["name"] == "v_test"


def test_catalog_list_layers_sql_has_no_raw_like_percent(tmp_path: Path, monkeypatch):
    eng = PostgisMcpEngine(data_dir=tmp_path / "data")
    captured = []

    def fake_exec(*, sql_text, params=None, database=None, operation_name="execute_sql", **_kw):
        captured.append((sql_text, params))
        return {"ok": True, "rows": []}

    monkeypatch.setattr(eng.db, "execute_query", fake_exec)
    eng.catalog.list_layers_and_tables(schema="public", spatial_only=True)
    sql_sent, params_sent = captured[0]
    assert params_sent == ["public"]
    assert "LIKE 'pg_%'" not in sql_sent
    assert "(gc.f_geometry_column IS NOT NULL OR gg.f_geography_column IS NOT NULL)" in sql_sent
