"""
Live PostgreSQL 18 + PostGIS 3.7 end-to-end integration tests.
Requires PGPASSWORD in environment (never hardcoded) or skips live DB tests gracefully.
"""

from __future__ import annotations

import os
from pathlib import Path

import openpyxl
import pyogrio
import pytest

from postgis_mcp_core.config import ConnectionTarget
from postgis_mcp_core.db import PermissionDeniedError
from postgis_mcp_server.engine import PostgisMcpEngine
from sample_data.generate_sample_data import generate_all

pytestmark = pytest.mark.skipif(
    not os.environ.get("PGPASSWORD"),
    reason="Set PGPASSWORD in memory (via run_integration_tests.ps1) to execute live PostgreSQL/PostGIS tests.",
)


@pytest.fixture()
def live_engine(tmp_path: Path):
    eng = PostgisMcpEngine(data_dir=tmp_path / "data")
    cfg = eng.config_store.get()
    cfg.active_target = ConnectionTarget(
        server_name="Test Local PG18",
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5432")),
        database="postgres",
        maintenance_db="postgres",
        username=os.environ.get("PGUSER", "postgres"),
        pg_bin_dir=r"C:\Program Files\PostgreSQL\18\bin",
    )
    cfg.limits.permission_mode = "admin"
    cfg.limits.allowed_io_dirs = [str(tmp_path)]
    eng.config_store.update(cfg)
    return eng


def test_full_end_to_end_geospatial_workflow(live_engine: PostgisMcpEngine, tmp_path: Path):
    sdir = tmp_path / "sample"
    edir = tmp_path / "exports"
    edir.mkdir(parents=True, exist_ok=True)
    files = generate_all(sdir)

    test_db = "postgis_mcp_e2e_test"

    # 1. Test connection on maintenance DB
    conn_res = live_engine.db.test_connection()
    assert conn_res["ok"] and "PostgreSQL 18" in conn_res["postgresql_version"]

    # 2. Clean up any leftover test DB using confirmation token flow
    drop_gate = live_engine.admin.drop_database(name=test_db)
    assert drop_gate.get("confirmation_required") is True
    drop_ok = live_engine.admin.drop_database(name=test_db, confirmation_token=drop_gate["confirmation_token"])
    assert drop_ok["ok"]

    # 3. Create database + enable PostGIS
    cdb = live_engine.admin.create_database(name=test_db, enable_postgis=True)
    assert cdb["ok"] and cdb["created"] and cdb["postgis"]["enabled"]

    # Switch active target to test_db
    cfg = live_engine.config_store.get()
    cfg.active_target.database = test_db
    live_engine.config_store.update(cfg)

    db_conn = live_engine.db.test_connection()
    assert db_conn["ok"] and db_conn["postgis_installed"]

    try:
        # 4. Import Shapefile (parcels), CSV (schools), GPKG (roads), DXF (roads_cad)
        imp_parcels = live_engine.io.import_file(
            file_path=files["parcels_shp"], schema="public", table="parcels", mode="create"
        )
        assert imp_parcels["ok"] and imp_parcels["inserted_count"] == 5 and imp_parcels["srid"] == 4326

        imp_schools = live_engine.io.import_file(
            file_path=files["schools_csv"],
            schema="public",
            table="schools",
            mode="create",
            x_col="lon",
            y_col="lat",
            srid=4326,
        )
        assert imp_schools["ok"] and imp_schools["inserted_count"] == 3 and imp_schools["srid"] == 4326

        imp_roads = live_engine.io.import_file(
            file_path=files["roads_gpkg"], schema="public", table="roads", mode="create"
        )
        assert imp_roads["ok"] and imp_roads["inserted_count"] == 3 and imp_roads["srid"] == 32636

        imp_dxf = live_engine.io.import_file(
            file_path=files["roads_dxf"], schema="public", table="roads_cad", mode="create", srid=32636
        )
        assert imp_dxf["ok"] and imp_dxf["inserted_count"] == 3

        # 5. Catalog exploration & metadata
        layers = live_engine.catalog.list_layers_and_tables(spatial_only=True)
        layer_names = {r["table_name"] for r in layers["rows"]}
        assert {"parcels", "schools", "roads", "roads_cad"}.issubset(layer_names)

        desc = live_engine.catalog.describe_table(schema="public", table="parcels")
        assert desc["ok"] and desc["row_count"] == 5 and desc["spatial_columns"][0]["srid"] == 4326

        meta_up = live_engine.metadata.upsert_metadata(
            schema="public",
            table="parcels",
            metadata={"title": "Training Land Parcels", "source": "Lecture Sample", "license": "CC-BY-4.0"},
        )
        assert meta_up["ok"] and meta_up["metadata"]["title"] == "Training Land Parcels"

        # 6. Deterministic spatial analysis: parcels within 500m of schools
        # Expect exact 3 matches: PCL-001 (~100m), PCL-002 (~350m), PCL-004 (~150m)
        within_res = live_engine.spatial.spatial_within_distance(
            source_schema="public",
            source_table="parcels",
            reference_schema="public",
            reference_table="schools",
            distance_meters=500.0,
            output_schema="public",
            output_table="parcels_near_schools",
        )
        assert within_res["ok"] and within_res["total_matches"] == 3
        matched_ids = {r["parcel_id"] for r in within_res["sample_rows"]}
        assert matched_ids == {"PCL-001", "PCL-002", "PCL-004"}

        # 7. Buffer & CRS transform
        buf = live_engine.spatial.buffer_layer(
            schema="public",
            table="schools",
            distance_meters=500.0,
            output_schema="public",
            output_table="school_buffers_500m",
        )
        assert buf["ok"] and buf["feature_count"] == 3

        tr = live_engine.spatial.transform_layer_crs(
            schema="public",
            table="parcels",
            target_srid=32636,
            output_schema="public",
            output_table="parcels_utm36n",
        )
        assert tr["ok"] and tr["target_srid"] == 32636 and tr["feature_count"] == 5

        # 8. Quality audit & ST_MakeValid repair on intentional bowtie polygon
        live_engine.admin.create_spatial_table(
            schema="public",
            table="qa_test",
            geometry_type="POLYGON",
            srid=4326,
            columns=[{"name": "label", "type": "TEXT"}],
        )
        live_engine.spatial.insert_feature(
            schema="public",
            table="qa_test",
            attributes={"label": "bowtie"},
            wkt="POLYGON((0 0, 2 2, 2 0, 0 2, 0 0))",
            srid=4326,
        )
        qa_before = live_engine.spatial.check_layer_quality(schema="public", table="qa_test")
        assert qa_before["summary"]["invalid_geometries"] == 1
        rep = live_engine.spatial.repair_geometries(schema="public", table="qa_test", dry_run=False)
        assert rep["ok"] and rep["repaired_rows"] == 1
        qa_after = live_engine.spatial.check_layer_quality(schema="public", table="qa_test")
        assert qa_after["summary"]["invalid_geometries"] == 0

        # 9. Transaction rollback on failure
        bad_sql = live_engine.db.execute_query(
            sql_text="INSERT INTO public.qa_test (label) VALUES ('should_rollback'); SELECT 1/0;"
        )
        assert not bad_sql["ok"] and bad_sql["rolled_back"] is True
        cnt_after = live_engine.db.execute_query(sql_text="SELECT COUNT(*) AS cnt FROM public.qa_test WHERE label='should_rollback'")
        assert cnt_after["rows"][0]["cnt"] == 0

        # 10. Multi-format export & real verification of output files
        gpkg_out = edir / "parcels_near.gpkg"
        shp_out = edir / "parcels_near.shp"
        geojson_out = edir / "parcels_near.geojson"
        kml_out = edir / "parcels_near.kml"
        kmz_out = edir / "parcels_near.kmz"
        csv_out = edir / "parcels_near.csv"
        xlsx_out = edir / "parcels_near.xlsx"
        dxf_out = edir / "parcels_near.dxf"

        for out_p in (gpkg_out, shp_out, geojson_out, kml_out, kmz_out, csv_out, xlsx_out, dxf_out):
            ex = live_engine.io.export_layer(
                schema="public", table="parcels_near_schools", output_file=str(out_p)
            )
            assert ex["ok"] and out_p.exists() and out_p.stat().st_size > 0

        assert pyogrio.read_info(gpkg_out, force_feature_count=True)["features"] == 3
        assert pyogrio.read_info(shp_out, force_feature_count=True)["features"] == 3
        assert pyogrio.read_info(geojson_out, force_feature_count=True)["features"] == 3
        wb = openpyxl.load_workbook(xlsx_out, read_only=True)
        assert wb.active.max_row == 4  # header + 3 rows
        wb.close()

        # 11. EXPLAIN safety & Permission mode enforcement
        ex_plan = live_engine.admin.explain_query(sql_text="SELECT * FROM public.parcels", analyze=False)
        assert ex_plan["ok"]
        ex_block = live_engine.admin.explain_query(sql_text="DELETE FROM public.qa_test", analyze=True)
        assert not ex_block["ok"]

        cfg = live_engine.config_store.get()
        cfg.limits.permission_mode = "read_only"
        live_engine.config_store.update(cfg)
        with pytest.raises(PermissionDeniedError):
            live_engine.db.execute_query(sql_text="DELETE FROM public.qa_test WHERE id=1")

        # 12. Backup & TOC verification
        bak_path = edir / "gis_demo.backup"
        bak_res = live_engine.admin.backup_database(output_file=str(bak_path))
        assert bak_res["ok"] and bak_res["verified_toc"] and bak_res["toc_items"] > 0

    finally:
        # Restore admin mode & clean up test DB
        cfg = live_engine.config_store.get()
        cfg.limits.permission_mode = "admin"
        cfg.active_target.database = "postgres"
        live_engine.config_store.update(cfg)
        g = live_engine.admin.drop_database(name=test_db)
        if g.get("confirmation_required"):
            live_engine.admin.drop_database(name=test_db, confirmation_token=g["confirmation_token"])
