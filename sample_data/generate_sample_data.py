"""Generate deterministic geospatial training datasets for PostGIS MCP demos and tests."""

from __future__ import annotations

import csv
from pathlib import Path

import ezdxf
import numpy as np
import openpyxl
import pyogrio.raw
from shapely import wkb as shapely_wkb
from shapely.geometry import LineString, Point, Polygon

# Reference origin around Cairo (EPSG:32636 UTM 36N: ~330000 E, 3325000 N) & WGS84 equivalents
from pyproj import Transformer

_TO_WGS84 = Transformer.from_crs("EPSG:32636", "EPSG:4326", always_xy=True)


def generate_all(out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}

    # 1. Schools (CSV in WGS84 EPSG:4326)
    # School A at UTM (330000, 3325000), School B at UTM (332500, 3325000)
    schools_utm = [
        ("SCH-01", "Al-Noor Primary School", "Public", 330000.0, 3325000.0, 450),
        ("SCH-02", "Future STEM High School", "Public", 332500.0, 3325000.0, 620),
        ("SCH-03", "Oasis International School", "Private", 331200.0, 3326800.0, 380),
    ]
    schools_csv = out_dir / "schools.csv"
    with schools_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["school_id", "school_name", "school_type", "lon", "lat", "capacity"])
        for sid, name, stype, x, y, cap in schools_utm:
            lon, lat = _TO_WGS84.transform(x, y)
            writer.writerow([sid, name, stype, round(lon, 7), round(lat, 7), cap])
    files["schools_csv"] = str(schools_csv)

    # 2. Parcels (Shapefile + GeoJSON in WGS84 EPSG:4326; deterministic distances to schools!)
    # P1: 100m..200m east of School 1 (distance ~100m -> WITHIN 500m)
    # P2: 350m..450m north of School 1 (distance ~350m -> WITHIN 500m)
    # P3: 800m..900m east of School 1 (distance ~800m -> OUTSIDE 500m)
    # P4: 150m..250m west of School 2 (distance ~150m -> WITHIN 500m)
    # P5: 1100m..1200m south of School 1 (distance ~1100m -> OUTSIDE 500m)
    parcels_spec = [
        ("PCL-001", "Residential", 10000.0, 330100, 3324950, 330200, 3325050),
        ("PCL-002", "Commercial", 10000.0, 329950, 3325350, 330050, 3325450),
        ("PCL-003", "Residential", 10000.0, 330800, 3324950, 330900, 3325050),
        ("PCL-004", "Mixed-Use", 10000.0, 332250, 3324950, 332350, 3325050),
        ("PCL-005", "Agricultural", 10000.0, 329950, 3323800, 330050, 3323900),
    ]
    geoms_wgs = []
    codes, landuses, areas = [], [], []
    for code, lu, area, x1, y1, x2, y2 in parcels_spec:
        corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]
        wgs_corners = [_TO_WGS84.transform(x, y) for x, y in corners]
        geoms_wgs.append(shapely_wkb.dumps(Polygon(wgs_corners)))
        codes.append(code)
        landuses.append(lu)
        areas.append(area)

    parcels_shp = out_dir / "parcels.shp"
    pyogrio.raw.write(
        parcels_shp,
        geometry=np.array(geoms_wgs, dtype=object),
        field_data=[
            np.array(codes, dtype=object),
            np.array(landuses, dtype=object),
            np.array(areas, dtype=float),
        ],
        fields=["parcel_id", "land_use", "area_sqm"],
        driver="ESRI Shapefile",
        geometry_type="Polygon",
        crs="EPSG:4326",
    )
    files["parcels_shp"] = str(parcels_shp)

    parcels_geojson = out_dir / "parcels.geojson"
    pyogrio.raw.write(
        parcels_geojson,
        geometry=np.array(geoms_wgs, dtype=object),
        field_data=[
            np.array(codes, dtype=object),
            np.array(landuses, dtype=object),
            np.array(areas, dtype=float),
        ],
        fields=["parcel_id", "land_use", "area_sqm"],
        driver="GeoJSON",
        geometry_type="Polygon",
        crs="EPSG:4326",
    )
    files["parcels_geojson"] = str(parcels_geojson)

    # 3. Roads (GeoPackage in EPSG:32636 UTM 36N + DXF CAD sample)
    roads_utm = [
        ("RD-01", "Al-Tahrir Avenue", "Arterial", [(329500, 3325000), (333000, 3325000)]),
        ("RD-02", "University Street", "Collector", [(330000, 3324000), (330000, 3326000)]),
        ("RD-03", "Ring Connector", "Local", [(331200, 3324800), (331200, 3327000)]),
    ]
    road_wkbs = [shapely_wkb.dumps(LineString(pts)) for _, _, _, pts in roads_utm]
    roads_gpkg = out_dir / "roads.gpkg"
    pyogrio.raw.write(
        roads_gpkg,
        geometry=np.array(road_wkbs, dtype=object),
        field_data=[
            np.array([r[0] for r in roads_utm], dtype=object),
            np.array([r[1] for r in roads_utm], dtype=object),
            np.array([r[2] for r in roads_utm], dtype=object),
        ],
        fields=["road_id", "road_name", "road_class"],
        layer="roads",
        driver="GPKG",
        geometry_type="LineString",
        crs="EPSG:32636",
    )
    files["roads_gpkg"] = str(roads_gpkg)

    # DXF CAD sample in UTM meters
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    doc.layers.add("ROADS_CENTERLINE")
    for _, _, _, pts in roads_utm:
        msp.add_lwpolyline(pts, dxfattribs={"layer": "ROADS_CENTERLINE"})
    dxf_path = out_dir / "roads_cad.dxf"
    doc.saveas(str(dxf_path))
    files["roads_dxf"] = str(dxf_path)

    # Excel XLSX sample (Districts reference)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Schools"
    ws.append(["school_id", "school_name", "lon", "lat", "capacity"])
    for sid, name, _, x, y, cap in schools_utm:
        lon, lat = _TO_WGS84.transform(x, y)
        ws.append([sid, name, round(lon, 7), round(lat, 7), cap])
    xlsx_path = out_dir / "schools.xlsx"
    wb.save(xlsx_path)
    files["schools_xlsx"] = str(xlsx_path)

    return files


if __name__ == "__main__":
    res = generate_all(Path(__file__).resolve().parent)
    for k, v in res.items():
        print(f"{k}: {v}")
