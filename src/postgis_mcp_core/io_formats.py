"""Multi-format geospatial, tabular, CAD, and raster inspection, import, and export engine."""

from __future__ import annotations

import csv
import math
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import ezdxf
import numpy as np
import openpyxl
import pyogrio
import pyogrio.raw
import rasterio
from psycopg import sql as psql
from pyproj import CRS
from shapely import wkb as shapely_wkb
from shapely import wkt as shapely_wkt
from shapely.geometry import LineString, Point, Polygon

from .admin_ops import _discover_pg_tool
from .db import DatabaseManager, PermissionDeniedError
from .metadata import MetadataService


def _safe_identifier(name: str, fallback: str = "col") -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(name).strip())
    cleaned = cleaned.strip("_").lower()
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"f_{cleaned}"
    return cleaned[:63]


def _extract_epsg_from_crs(crs_str: str | None) -> int | None:
    if not crs_str:
        return None
    try:
        c = CRS.from_user_input(crs_str)
        epsg = c.to_epsg()
        return int(epsg) if epsg else None
    except Exception:
        return None


def _pg_type_for_dtype(dtype: Any) -> str:
    s = str(dtype).lower()
    if "int64" in s:
        return "BIGINT"
    if "int" in s:
        return "INTEGER"
    if "float" in s:
        return "DOUBLE PRECISION"
    if "bool" in s:
        return "BOOLEAN"
    if "datetime" in s:
        return "TIMESTAMPTZ"
    if "date" in s:
        return "DATE"
    return "TEXT"


class IOFormatsService:
    """Inspects, imports, and exports vector, tabular, CAD, and raster files with explicit loss warnings."""

    def __init__(self, db: DatabaseManager, metadata: MetadataService) -> None:
        self.db = db
        self.metadata = metadata

    def _validate_path_allowed(self, file_path: Path) -> None:
        cfg = self.db.config_store.get()
        allowed = cfg.limits.allowed_io_dirs
        if not allowed:
            return
        resolved = file_path.resolve()
        for d in allowed:
            try:
                base = Path(d).resolve()
                if resolved == base or base in resolved.parents:
                    return
            except Exception:
                continue
        # If user set allowed_io_dirs explicitly, block paths outside them unless wildcard '*' is present
        if "*" in allowed:
            return
        raise PermissionDeniedError(
            f"Path '{resolved}' is outside allowed_io_dirs ({allowed}). Add the folder in pgAdmin -> PostGIS MCP settings."
        )

    def get_capabilities(self) -> dict[str, Any]:
        """Return actual runtime format capabilities detected from bundled libraries."""
        drivers = pyogrio.list_drivers()
        return {
            "ok": True,
            "formats": [
                {
                    "format": "ESRI Shapefile",
                    "extensions": [".shp"],
                    "category": "vector",
                    "read": "ESRI Shapefile" in drivers,
                    "write": "ESRI Shapefile" in drivers,
                    "constraints": [
                        "Requires sidecar files (.dbf, .shx, optional .prj/.cpg).",
                        "Field names truncated to 10 characters.",
                        "2 GB file size limit; single geometry family.",
                    ],
                },
                {
                    "format": "GeoPackage",
                    "extensions": [".gpkg"],
                    "category": "vector",
                    "read": "GPKG" in drivers,
                    "write": "GPKG" in drivers,
                    "constraints": ["Multi-layer SQLite container; recommended lossless exchange format."],
                },
                {
                    "format": "GeoJSON",
                    "extensions": [".geojson", ".json"],
                    "category": "vector",
                    "read": "GeoJSON" in drivers,
                    "write": "GeoJSON" in drivers,
                    "constraints": ["RFC 7946 uses WGS84 (EPSG:4326)."],
                },
                {
                    "format": "KML / KMZ",
                    "extensions": [".kml", ".kmz"],
                    "category": "vector",
                    "read": ("LIBKML" in drivers or "KML" in drivers),
                    "write": ("LIBKML" in drivers or "KML" in drivers),
                    "constraints": ["Always EPSG:4326; rich schemas/styles flatten to ExtendedData."],
                },
                {
                    "format": "GML",
                    "extensions": [".gml"],
                    "category": "vector",
                    "read": "GML" in drivers,
                    "write": "GML" in drivers,
                    "constraints": ["Nested GML schemas flatten on import."],
                },
                {
                    "format": "File Geodatabase",
                    "extensions": [".gdb"],
                    "category": "vector",
                    "read": "OpenFileGDB" in drivers,
                    "write": "OpenFileGDB" in drivers,
                    "constraints": ["Directory-based dataset; Esri domains/subtypes/symbology not preserved."],
                },
                {
                    "format": "CSV",
                    "extensions": [".csv"],
                    "category": "tabular",
                    "read": True,
                    "write": True,
                    "constraints": ["Requires explicit x_col/y_col or wkt_col and explicit srid for spatial layers."],
                },
                {
                    "format": "Excel XLSX",
                    "extensions": [".xlsx"],
                    "category": "tabular",
                    "read": True,
                    "write": True,
                    "constraints": ["Multi-sheet support via openpyxl; requires explicit coordinate columns & srid."],
                },
                {
                    "format": "DXF (CAD)",
                    "extensions": [".dxf"],
                    "category": "cad",
                    "read": True,
                    "write": True,
                    "constraints": ["Lacks CRS metadata (explicit srid required); CAD layers/blocks simplified."],
                },
                {
                    "format": "DWG (CAD)",
                    "extensions": [".dwg"],
                    "category": "cad",
                    "read": False,
                    "write": False,
                    "constraints": ["Not bundled due to proprietary ODA/Autodesk licensing; convert to DXF first."],
                },
                {
                    "format": "GeoTIFF",
                    "extensions": [".tif", ".tiff"],
                    "category": "raster",
                    "read": True,
                    "write": False,
                    "constraints": [
                        f"Inspected via rasterio {rasterio.__version__}; PostGIS loading requires postgis_raster + raster2pgsql."
                    ],
                },
            ],
        }

    def inspect_file(self, *, file_path: str, layer: str | None = None) -> dict[str, Any]:
        """Inspect a geospatial, tabular, CAD, or raster file before importing (zero guessing)."""
        p = Path(file_path)
        self._validate_path_allowed(p)
        if not p.exists():
            return {"ok": False, "error": f"File or dataset not found: {file_path}"}

        ext = p.suffix.lower()
        if ext == ".dwg":
            return {
                "ok": False,
                "format": "DWG",
                "error": "DWG is not supported due to proprietary licensing restrictions. Convert DWG to DXF (e.g., via CAD or ODA File Converter) and import the DXF.",
            }

        if ext in (".tif", ".tiff"):
            return self._inspect_raster(p)

        if ext == ".dxf":
            return self._inspect_dxf(p)

        if ext == ".csv":
            return self._inspect_csv(p)

        if ext == ".xlsx":
            return self._inspect_xlsx(p, sheet_name=layer)

        if ext == ".kmz":
            with tempfile.TemporaryDirectory() as tmp:
                kml_path = self._extract_kmz(p, Path(tmp))
                return self._inspect_vector(kml_path, display_path=str(p), layer=layer, original_ext=".kmz")

        return self._inspect_vector(p, display_path=str(p), layer=layer, original_ext=ext)

    def _inspect_vector(self, p: Path, *, display_path: str, layer: str | None, original_ext: str) -> dict[str, Any]:
        warnings: list[str] = []
        if original_ext == ".shp":
            missing = [s for s in (".dbf", ".shx") if not p.with_suffix(s).exists()]
            if missing:
                return {"ok": False, "error": f"Shapefile missing required sidecar files: {missing}"}
            if not p.with_suffix(".prj").exists():
                warnings.append("Missing .prj sidecar file: CRS will be unknown and must be supplied explicitly.")

        layers_raw = pyogrio.list_layers(p)
        layers = [{"name": str(row[0]), "geometry_type": str(row[1]) if row[1] else None} for row in layers_raw]
        chosen_layer = layer or (layers[0]["name"] if layers else None)
        info = pyogrio.read_info(p, layer=chosen_layer, force_feature_count=True, force_total_bounds=True)
        epsg = _extract_epsg_from_crs(info.get("crs"))
        if not epsg:
            warnings.append("CRS/EPSG could not be automatically resolved to an EPSG code; specify srid explicitly on import.")
        fields = [
            {"name": str(n), "dtype": str(dt)}
            for n, dt in zip(info.get("fields", []), info.get("dtypes", []))
        ]
        # Read small 5-feature sample
        meta, _, _, field_arrays = pyogrio.raw.read(p, layer=chosen_layer, max_features=5)
        samples = []
        n_samp = len(field_arrays[0]) if field_arrays else 0
        for i in range(n_samp):
            samples.append({str(fn): _py_val(arr[i]) for fn, arr in zip(meta["fields"], field_arrays)})

        return {
            "ok": True,
            "file": display_path,
            "category": "vector",
            "driver": info.get("driver"),
            "layers": layers,
            "inspected_layer": chosen_layer,
            "feature_count": info.get("features"),
            "geometry_type": info.get("geometry_type"),
            "crs": info.get("crs"),
            "detected_epsg": epsg,
            "encoding": info.get("encoding"),
            "bounds": list(info["total_bounds"]) if info.get("total_bounds") is not None else None,
            "fields": fields,
            "sample_rows": samples,
            "warnings": warnings,
        }

    def _inspect_csv(self, p: Path) -> dict[str, Any]:
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            headers = list(reader.fieldnames or [])
            samples = []
            count = 0
            for row in reader:
                count += 1
                if len(samples) < 5:
                    samples.append(dict(row))
        return {
            "ok": True,
            "file": str(p),
            "category": "tabular",
            "format": "CSV",
            "row_count": count,
            "fields": [{"name": h, "dtype": "text/inferred"} for h in headers],
            "sample_rows": samples,
            "warnings": ["CSV has no embedded CRS; specify x_col/y_col (or wkt_col) and srid explicitly if spatial."],
        }

    def _inspect_xlsx(self, p: Path, *, sheet_name: str | None = None) -> dict[str, Any]:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        try:
            sheets = list(wb.sheetnames)
            chosen = sheet_name or sheets[0]
            ws = wb[chosen]
            rows_iter = ws.iter_rows(values_only=True)
            headers = [str(c) if c is not None else f"col_{idx}" for idx, c in enumerate(next(rows_iter, ()), 1)]
            samples = []
            count = 0
            for r in rows_iter:
                count += 1
                if len(samples) < 5:
                    samples.append({h: _py_val(v) for h, v in zip(headers, r)})
            return {
                "ok": True,
                "file": str(p),
                "category": "tabular",
                "format": "XLSX",
                "sheets": sheets,
                "inspected_sheet": chosen,
                "row_count": count,
                "fields": [{"name": h, "dtype": "excel"} for h in headers],
                "sample_rows": samples,
                "warnings": ["Excel XLSX has no embedded CRS; specify x_col/y_col (or wkt_col) and srid explicitly if spatial."],
            }
        finally:
            wb.close()

    def _inspect_dxf(self, p: Path) -> dict[str, Any]:
        doc = ezdxf.readfile(str(p))
        msp = doc.modelspace()
        counts: dict[str, int] = {}
        layers: set[str] = set()
        for ent in msp:
            etype = ent.dxftype()
            counts[etype] = counts.get(etype, 0) + 1
            layers.add(str(ent.dxf.layer))
        return {
            "ok": True,
            "file": str(p),
            "category": "cad",
            "format": "DXF",
            "dxf_version": doc.dxfversion,
            "cad_layers": sorted(layers),
            "entity_counts": counts,
            "total_entities": sum(counts.values()),
            "warnings": [
                "CAD DXF is distinct from GIS vector: no embedded CRS/SRID (you must provide target SRID explicitly).",
                "Circles/arcs are tessellated to polylines; blocks/annotations are simplified.",
            ],
        }

    def _inspect_raster(self, p: Path) -> dict[str, Any]:
        with rasterio.open(p) as ds:
            epsg = ds.crs.to_epsg() if ds.crs else None
            return {
                "ok": True,
                "file": str(p),
                "category": "raster",
                "format": ds.driver,
                "width": ds.width,
                "height": ds.height,
                "band_count": ds.count,
                "dtypes": list(ds.dtypes),
                "crs": str(ds.crs) if ds.crs else None,
                "detected_epsg": epsg,
                "bounds": list(ds.bounds),
                "res": list(ds.res),
                "nodata": ds.nodata,
                "warnings": [
                    "GeoTIFF is Raster data (not Vector). Loading into PostGIS requires postgis_raster extension and raster2pgsql."
                ],
            }

    @staticmethod
    def _extract_kmz(kmz_path: Path, tmp_dir: Path) -> Path:
        with zipfile.ZipFile(kmz_path, "r") as zf:
            kmls = [n for n in zf.namelist() if n.lower().endswith(".kml")]
            if not kmls:
                raise ValueError(f"KMZ archive '{kmz_path}' contains no .kml file.")
            extracted = Path(zf.extract(kmls[0], tmp_dir))
            return extracted

    def import_file(
        self,
        *,
        file_path: str,
        schema: str,
        table: str,
        mode: str = "create",
        layer: str | None = None,
        srid: int | None = None,
        x_col: str | None = None,
        y_col: str | None = None,
        wkt_col: str | None = None,
        geom_col: str = "geom",
        encoding: str | None = None,
        confirmation_token: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        """Import vector, CSV/XLSX (spatial or non-spatial), or DXF into PostgreSQL/PostGIS."""
        cfg = self.db.config_store.get()
        if cfg.limits.permission_mode == "read_only":
            raise PermissionDeniedError("Importing data requires write permission.")
        if mode not in ("create", "append", "replace"):
            return {"ok": False, "error": "mode must be 'create', 'append', or 'replace'."}
        if mode == "replace":
            gate = self.db.check_permission(
                sql_class="destructive",
                operation="import_replace_table",
                scope_obj={"schema": schema, "table": table, "file": file_path},
                confirmation_token=confirmation_token,
                summary=f"Replace existing table {schema}.{table} from {file_path}",
            )
            if gate is not None:
                return gate

        p = Path(file_path)
        self._validate_path_allowed(p)
        if not p.exists():
            return {"ok": False, "error": f"File not found: {file_path}"}

        ext = p.suffix.lower()
        if ext == ".dwg":
            return {"ok": False, "error": "Direct DWG import is unsupported (proprietary format). Convert to DXF first."}
        if ext in (".tif", ".tiff"):
            return self.import_raster_geotiff(
                file_path=file_path, schema=schema, table=table, srid=srid, mode=mode, database=database
            )

        if ext == ".csv":
            return self._import_tabular(
                p, kind="csv", schema=schema, table=table, mode=mode, sheet_name=None,
                x_col=x_col, y_col=y_col, wkt_col=wkt_col, srid=srid, geom_col=geom_col, database=database
            )
        if ext == ".xlsx":
            return self._import_tabular(
                p, kind="xlsx", schema=schema, table=table, mode=mode, sheet_name=layer,
                x_col=x_col, y_col=y_col, wkt_col=wkt_col, srid=srid, geom_col=geom_col, database=database
            )
        if ext == ".dxf":
            return self._import_dxf(
                p, schema=schema, table=table, mode=mode, srid=srid, geom_col=geom_col,
                layer_filter=layer, database=database
            )

        if ext == ".kmz":
            with tempfile.TemporaryDirectory() as tmp:
                kml_path = self._extract_kmz(p, Path(tmp))
                return self._import_vector(
                    kml_path, display_path=str(p), schema=schema, table=table, mode=mode,
                    layer=layer, srid=srid, geom_col=geom_col, encoding=encoding, database=database
                )

        return self._import_vector(
            p, display_path=str(p), schema=schema, table=table, mode=mode,
            layer=layer, srid=srid, geom_col=geom_col, encoding=encoding, database=database
        )

    def _import_vector(
        self,
        p: Path,
        *,
        display_path: str,
        schema: str,
        table: str,
        mode: str,
        layer: str | None,
        srid: int | None,
        geom_col: str,
        encoding: str | None,
        database: str | None,
    ) -> dict[str, Any]:
        meta, _, geom_wkb, field_arrays = pyogrio.raw.read(p, layer=layer, encoding=encoding)
        detected_epsg = _extract_epsg_from_crs(meta.get("crs"))
        effective_srid = srid if srid is not None else detected_epsg
        if effective_srid is None:
            return {
                "ok": False,
                "error": (
                    f"Source file '{display_path}' has no recognizable EPSG SRID (crs={meta.get('crs')}). "
                    "Supply 'srid' explicitly rather than guessing."
                ),
            }

        raw_fields = [str(f) for f in meta.get("fields", [])]
        col_names = [_safe_identifier(f, f"col_{i}") for i, f in enumerate(raw_fields, 1)]
        # Deduplicate column names
        seen: dict[str, int] = {}
        unique_cols: list[str] = []
        for c in col_names:
            if c in seen:
                seen[c] += 1
                unique_cols.append(f"{c}_{seen[c]}")
            else:
                seen[c] = 0
                unique_cols.append(c)

        col_types = [_pg_type_for_dtype(arr.dtype) for arr in field_arrays]
        n_rows = len(geom_wkb) if geom_wkb is not None else (len(field_arrays[0]) if field_arrays else 0)
        has_geom = geom_wkb is not None

        records: list[tuple[list[Any], bytes | None]] = []
        for i in range(n_rows):
            attrs = [_py_val(arr[i]) for arr in field_arrays]
            g = bytes(geom_wkb[i]) if (has_geom and geom_wkb[i] is not None) else None
            records.append((attrs, g))

        return self._write_records_to_pg(
            schema=schema,
            table=table,
            mode=mode,
            col_names=unique_cols,
            col_types=col_types,
            records=records,
            has_geom=has_geom,
            geom_col=geom_col,
            srid=int(effective_srid),
            geom_type="GEOMETRY",
            source_file=display_path,
            database=database,
        )

    def _import_tabular(
        self,
        p: Path,
        *,
        kind: str,
        schema: str,
        table: str,
        mode: str,
        sheet_name: str | None,
        x_col: str | None,
        y_col: str | None,
        wkt_col: str | None,
        srid: int | None,
        geom_col: str,
        database: str | None,
    ) -> dict[str, Any]:
        is_spatial = bool((x_col and y_col) or wkt_col)
        if is_spatial and not srid:
            return {
                "ok": False,
                "error": f"{kind.upper()} spatial import requires an explicit 'srid' (e.g., 4326). Never guess CRS.",
            }

        raw_rows: list[dict[str, Any]] = []
        headers: list[str] = []
        if kind == "csv":
            with p.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                headers = list(reader.fieldnames or [])
                for r in reader:
                    raw_rows.append(dict(r))
        else:
            wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
            try:
                ws = wb[sheet_name or wb.sheetnames[0]]
                it = ws.iter_rows(values_only=True)
                headers = [str(c) if c is not None else f"col_{idx}" for idx, c in enumerate(next(it, ()), 1)]
                for r in it:
                    raw_rows.append({h: _py_val(v) for h, v in zip(headers, r)})
            finally:
                wb.close()

        col_names = [_safe_identifier(h, f"col_{i}") for i, h in enumerate(headers, 1)]
        col_types = ["TEXT"] * len(col_names)
        records: list[tuple[list[Any], bytes | None]] = []
        rejected: list[dict[str, Any]] = []

        for idx, row in enumerate(raw_rows, 1):
            attrs = [row.get(h) for h in headers]
            wkb_bytes: bytes | None = None
            if is_spatial:
                try:
                    if wkt_col:
                        geom = shapely_wkt.loads(str(row[wkt_col]))
                        wkb_bytes = shapely_wkb.dumps(geom)
                    else:
                        xv = float(row[x_col])  # type: ignore[index]
                        yv = float(row[y_col])  # type: ignore[index]
                        if not (math.isfinite(xv) and math.isfinite(yv)):
                            raise ValueError("Non-finite coordinate")
                        wkb_bytes = shapely_wkb.dumps(Point(xv, yv))
                except Exception as exc:
                    rejected.append({"row_index": idx, "reason": f"Invalid geometry/coordinates: {exc}"})
                    continue
            records.append((attrs, wkb_bytes))

        res = self._write_records_to_pg(
            schema=schema,
            table=table,
            mode=mode,
            col_names=col_names,
            col_types=col_types,
            records=records,
            has_geom=is_spatial,
            geom_col=geom_col,
            srid=int(srid or 0),
            geom_type="POINT" if (x_col and y_col) else "GEOMETRY",
            source_file=str(p),
            database=database,
        )
        if res.get("ok"):
            res["rejected_count"] = len(rejected) + res.get("rejected_count", 0)
            res["rejected_samples"] = (rejected + res.get("rejected_samples", []))[:20]
        return res

    def _import_dxf(
        self,
        p: Path,
        *,
        schema: str,
        table: str,
        mode: str,
        srid: int | None,
        geom_col: str,
        layer_filter: str | None,
        database: str | None,
    ) -> dict[str, Any]:
        if not srid:
            return {
                "ok": False,
                "error": "DXF files lack embedded CRS. Supply target 'srid' explicitly.",
            }
        doc = ezdxf.readfile(str(p))
        msp = doc.modelspace()
        col_names = ["cad_layer", "entity_type", "handle", "color"]
        col_types = ["TEXT", "TEXT", "TEXT", "INTEGER"]
        records: list[tuple[list[Any], bytes | None]] = []
        rejected: list[dict[str, Any]] = []

        for idx, ent in enumerate(msp, 1):
            cad_layer = str(ent.dxf.layer)
            if layer_filter and cad_layer != layer_filter:
                continue
            etype = ent.dxftype()
            handle = str(ent.dxf.handle)
            color = int(getattr(ent.dxf, "color", 256))
            geom = None
            try:
                if etype == "POINT":
                    loc = ent.dxf.location
                    geom = Point(float(loc.x), float(loc.y))
                elif etype == "LINE":
                    s, e = ent.dxf.start, ent.dxf.end
                    geom = LineString([(float(s.x), float(s.y)), (float(e.x), float(e.y))])
                elif etype == "LWPOLYLINE":
                    pts = [(float(pt[0]), float(pt[1])) for pt in ent.get_points("xy")]
                    if len(pts) >= 3 and ent.closed:
                        geom = Polygon(pts)
                    elif len(pts) >= 2:
                        geom = LineString(pts)
                elif etype == "POLYLINE":
                    pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
                    if len(pts) >= 3 and ent.is_closed:
                        geom = Polygon(pts)
                    elif len(pts) >= 2:
                        geom = LineString(pts)
                elif etype == "CIRCLE":
                    c = ent.dxf.center
                    r = float(ent.dxf.radius)
                    geom = Point(float(c.x), float(c.y)).buffer(r, quad_segs=16)
                else:
                    rejected.append({"entity_index": idx, "entity_type": etype, "reason": "Unsupported CAD entity type"})
                    continue
                if geom is None or geom.is_empty:
                    rejected.append({"entity_index": idx, "entity_type": etype, "reason": "Empty CAD geometry"})
                    continue
                records.append(([cad_layer, etype, handle, color], shapely_wkb.dumps(geom)))
            except Exception as exc:
                rejected.append({"entity_index": idx, "entity_type": etype, "reason": str(exc)})

        res = self._write_records_to_pg(
            schema=schema,
            table=table,
            mode=mode,
            col_names=col_names,
            col_types=col_types,
            records=records,
            has_geom=True,
            geom_col=geom_col,
            srid=int(srid),
            geom_type="GEOMETRY",
            source_file=str(p),
            database=database,
        )
        if res.get("ok"):
            res["rejected_count"] = len(rejected) + res.get("rejected_count", 0)
            res["rejected_samples"] = (rejected + res.get("rejected_samples", []))[:20]
        return res

    def _write_records_to_pg(
        self,
        *,
        schema: str,
        table: str,
        mode: str,
        col_names: list[str],
        col_types: list[str],
        records: list[tuple[list[Any], bytes | None]],
        has_geom: bool,
        geom_col: str,
        srid: int,
        geom_type: str,
        source_file: str,
        database: str | None,
    ) -> dict[str, Any]:
        qualified = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
        rejected: list[dict[str, Any]] = []
        inserted = 0

        with self.db.connection(database=database) as (conn, target):
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(schema)))
            exists = conn.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_schema = %s AND table_name = %s",
                [schema, table],
            ).fetchone()

            if mode == "create" and exists:
                return {"ok": False, "error": f"Table '{schema}.{table}' already exists. Use mode='append' or 'replace'."}

            if mode == "replace" and exists:
                conn.execute(psql.SQL("DROP TABLE {} CASCADE").format(qualified))
                exists = None

            if not exists:
                defs: list[psql.Composable] = [psql.SQL("id BIGSERIAL PRIMARY KEY")]
                for cname, ctype in zip(col_names, col_types):
                    if cname == "id":
                        cname = "src_id"
                    defs.append(psql.SQL("{} {}").format(psql.Identifier(cname), psql.SQL(ctype)))
                if has_geom:
                    defs.append(
                        psql.SQL("{} geometry({}, {})").format(
                            psql.Identifier(geom_col), psql.SQL(geom_type), psql.Literal(int(srid))
                        )
                    )
                conn.execute(psql.SQL("CREATE TABLE {} ({})").format(qualified, psql.SQL(", ").join(defs)))

            # Align columns against actual target table (handles append schema mismatch cleanly)
            actual_cols = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
                    [schema, table],
                ).fetchall()
            }
            active_indices = [i for i, c in enumerate(col_names) if (c if c != "id" else "src_id") in actual_cols]
            active_names = [(col_names[i] if col_names[i] != "id" else "src_id") for i in active_indices]
            use_geom = has_geom and geom_col in actual_cols

            insert_cols = [psql.Identifier(c) for c in active_names]
            placeholders = [psql.SQL("%s") for _ in active_names]
            if use_geom:
                insert_cols.append(psql.Identifier(geom_col))
                placeholders.append(psql.SQL("ST_GeomFromWKB(%s, %s)"))

            if not insert_cols:
                return {"ok": False, "error": f"No matching columns found in '{schema}.{table}'."}

            insert_sql = psql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                qualified,
                psql.SQL(", ").join(insert_cols),
                psql.SQL(", ").join(placeholders),
            )

            for row_idx, (attrs, wkb_bytes) in enumerate(records, 1):
                vals = [attrs[i] for i in active_indices]
                if use_geom:
                    if wkb_bytes is None:
                        rejected.append({"row_index": row_idx, "reason": "NULL geometry"})
                        continue
                    vals.extend([wkb_bytes, int(srid)])
                try:
                    conn.execute("SAVEPOINT sp_row")
                    conn.execute(insert_sql, vals)
                    conn.execute("RELEASE SAVEPOINT sp_row")
                    inserted += 1
                except Exception as exc:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_row")
                    rejected.append({"row_index": row_idx, "reason": str(exc)})

            idx_name = None
            if use_geom:
                idx_name = f"idx_{table}_{geom_col}_gist"
                conn.execute(
                    psql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING GIST ({})").format(
                        psql.Identifier(idx_name), qualified, psql.Identifier(geom_col)
                    )
                )
            total_in_table = conn.execute(psql.SQL("SELECT COUNT(*) AS cnt FROM {}").format(qualified)).fetchone()["cnt"]
            conn.commit()

        self.metadata.upsert_metadata(
            schema=schema,
            table=table,
            database=database,
            metadata={
                "source": source_file,
                "srid": int(srid) if use_geom else None,
                "lineage": [{"operation": f"import_{mode}", "source_file": source_file, "inserted_rows": inserted}],
            },
        )
        self.db.audit.record(
            operation="import_file",
            status="ok",
            target={"database": database or self.db.resolve_target().database, "schema": schema, "table": table},
            details={"source_file": source_file, "inserted": inserted, "rejected": len(rejected)},
        )
        return {
            "ok": True,
            "target": {"database": target.database, "schema": schema, "table": table},
            "mode": mode,
            "inserted_count": inserted,
            "rejected_count": len(rejected),
            "rejected_samples": rejected[:20],
            "total_table_rows": int(total_in_table),
            "srid": int(srid) if use_geom else None,
            "spatial_index": idx_name,
        }

    def import_raster_geotiff(
        self,
        *,
        file_path: str,
        schema: str,
        table: str,
        srid: int | None = None,
        mode: str = "create",
        database: str | None = None,
    ) -> dict[str, Any]:
        """Load GeoTIFF into PostGIS Raster using raster2pgsql (requires postgis_raster)."""
        p = Path(file_path)
        info = self._inspect_raster(p)
        if not info.get("ok"):
            return info
        eff_srid = srid or info.get("detected_epsg")
        if not eff_srid:
            return {"ok": False, "error": "GeoTIFF CRS has no EPSG code; pass 'srid' explicitly."}
        target = self.db.resolve_target(database=database)
        r2p = _discover_pg_tool("raster2pgsql", target.pg_bin_dir)
        psql_bin = _discover_pg_tool("psql", target.pg_bin_dir)
        if not r2p or not psql_bin:
            return {
                "ok": False,
                "raster_inspection": info,
                "error": "raster2pgsql or psql CLI not found in PostgreSQL bin directory.",
            }
        # Ensure postgis_raster extension
        with self.db.connection(database=target.database) as (conn, _):
            conn.execute("CREATE EXTENSION IF NOT EXISTS postgis_raster")
            conn.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(schema)))
            conn.commit()

        flag = "-d" if mode == "replace" else ("-a" if mode == "append" else "-c")
        pwd = self.db.config_store.get_password(host=target.host, port=target.port, username=target.username)
        env = dict(**subprocess.os.environ)
        if pwd is not None:
            env["PGPASSWORD"] = pwd
        r_proc = subprocess.run(
            [str(r2p), "-s", str(eff_srid), "-I", "-C", "-M", flag, str(p), f"{schema}.{table}"],
            capture_output=True,
            timeout=120,
        )
        if r_proc.returncode != 0:
            return {"ok": False, "error": r_proc.stderr.decode("utf-8", errors="replace")}
        p_proc = subprocess.run(
            [str(psql_bin), "-h", target.host, "-p", str(target.port), "-U", target.username, "-d", target.database, "-v", "ON_ERROR_STOP=1"],
            input=r_proc.stdout,
            env=env,
            capture_output=True,
            timeout=180,
        )
        return {
            "ok": p_proc.returncode == 0,
            "target": {"database": target.database, "schema": schema, "table": table},
            "raster_info": info,
            "srid": int(eff_srid),
            "stderr": p_proc.stderr.decode("utf-8", errors="replace").strip() or None,
        }

    def export_layer(
        self,
        *,
        schema: str,
        table: str,
        output_file: str,
        fmt: str | None = None,
        target_srid: int | None = None,
        columns: list[str] | None = None,
        where_clause: str | None = None,
        database: str | None = None,
    ) -> dict[str, Any]:
        """Export a PostGIS table/view to Shapefile, GeoPackage, GeoJSON, KML, KMZ, GML, CSV, XLSX, or DXF."""
        out = Path(output_file)
        self._validate_path_allowed(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        ext = out.suffix.lower()
        fmt_norm = (fmt or ext.lstrip(".")).lower()

        if fmt_norm == "dwg":
            return {"ok": False, "error": "DWG export is not supported due to proprietary licensing. Export to DXF instead."}

        warnings: list[str] = []
        with self.db.connection(database=database) as (conn, target):
            cols_meta = conn.execute(
                """
                SELECT a.attname AS column_name, pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type
                FROM pg_catalog.pg_attribute a
                JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum;
                """,
                [schema, table],
            ).fetchall()
            if not cols_meta:
                return {"ok": False, "error": f"Table or view '{schema}.{table}' not found."}

            geom_row = conn.execute(
                """
                SELECT f_geometry_column AS col, srid, type
                FROM public.geometry_columns
                WHERE f_table_schema = %s AND f_table_name = %s
                LIMIT 1
                """,
                [schema, table],
            ).fetchone()
            geom_col = geom_row["col"] if geom_row else None
            src_srid = int(geom_row["srid"]) if geom_row and geom_row["srid"] else None

            attr_cols = [c["column_name"] for c in cols_meta if c["column_name"] != geom_col]
            if columns:
                attr_cols = [c for c in attr_cols if c in set(columns)]

            eff_srid = target_srid or src_srid
            if fmt_norm in ("geojson", "kml", "kmz") and geom_col and eff_srid and eff_srid != 4326:
                warnings.append(f"{fmt_norm.upper()} requires WGS84 (EPSG:4326); reprojected from SRID {eff_srid} to 4326.")
                eff_srid = 4326

            select_parts = [psql.Identifier(c) for c in attr_cols]
            if geom_col:
                g_expr: psql.Composable = psql.Identifier(geom_col)
                if eff_srid and src_srid and eff_srid != src_srid:
                    g_expr = psql.SQL("ST_Transform({}, {})").format(g_expr, psql.Literal(int(eff_srid)))
                select_parts.append(psql.SQL("ST_AsBinary({}) AS __geom_wkb").format(g_expr))

            q_tbl = psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))
            query = psql.SQL("SELECT {} FROM {}").format(psql.SQL(", ").join(select_parts), q_tbl)
            if where_clause:
                # Reject semicolons in filter
                if ";" in where_clause:
                    return {"ok": False, "error": "Semicolons are not allowed in where_clause."}
                query = psql.SQL("{} WHERE {}").format(query, psql.SQL(where_clause))

            rows = [dict(r) for r in conn.execute(query).fetchall()]

        if fmt_norm in ("csv", "xlsx"):
            return self._export_tabular(out, fmt_norm, attr_cols, rows, has_geom=bool(geom_col), warnings=warnings)

        if not geom_col:
            return {"ok": False, "error": f"'{schema}.{table}' has no geometry column; export to CSV or XLSX."}

        if fmt_norm == "dxf":
            return self._export_dxf(out, rows, warnings=warnings)

        driver_map = {
            "shp": "ESRI Shapefile",
            "shapefile": "ESRI Shapefile",
            "gpkg": "GPKG",
            "geopackage": "GPKG",
            "geojson": "GeoJSON",
            "json": "GeoJSON",
            "kml": "KML",
            "kmz": "KML",
            "gml": "GML",
            "gdb": "OpenFileGDB",
        }
        driver = driver_map.get(fmt_norm)
        if not driver:
            return {"ok": False, "error": f"Unsupported export format '{fmt_norm}'."}

        if driver == "ESRI Shapefile":
            long_cols = [c for c in attr_cols if len(c) > 10]
            if long_cols:
                warnings.append(f"Shapefile 10-char DBF field truncation applies to: {long_cols[:10]}")

        geometries = np.array([bytes(r["__geom_wkb"]) if r.get("__geom_wkb") is not None else None for r in rows], dtype=object)
        field_data = [
            np.array(["" if r.get(c) is None else str(r.get(c)) for r in rows], dtype=object)
            for c in attr_cols
        ]
        # Preserve numeric dtypes cleanly when uniform
        for idx, c in enumerate(attr_cols):
            vals = [r.get(c) for r in rows]
            non_null = [v for v in vals if v is not None]
            if non_null and all(isinstance(v, bool) for v in non_null):
                field_data[idx] = np.array([bool(v) if v is not None else False for v in vals], dtype=bool)
            elif non_null and all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
                field_data[idx] = np.array([float(v) if any(x is None for x in vals) else int(v) for v in vals])
            elif non_null and all(isinstance(v, (int, float)) for v in non_null):
                field_data[idx] = np.array([float(v) if v is not None else np.nan for v in vals], dtype=float)

        crs_str = f"EPSG:{eff_srid}" if eff_srid else None
        inferred_gtype = _infer_export_geometry_type(geometries, geom_row["type"] if geom_row else None)
        if fmt_norm == "kmz":
            with tempfile.TemporaryDirectory() as tmp:
                kml_tmp = Path(tmp) / f"{out.stem}.kml"
                pyogrio.raw.write(
                    kml_tmp, geometry=geometries, field_data=field_data, fields=attr_cols,
                    driver="KML", geometry_type=inferred_gtype, crs=crs_str
                )
                with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.write(kml_tmp, arcname="doc.kml")
        else:
            pyogrio.raw.write(
                out, geometry=geometries, field_data=field_data, fields=attr_cols,
                driver=driver, geometry_type=inferred_gtype, crs=crs_str
            )

        self.db.audit.record(
            operation="export_layer",
            status="ok",
            target={"schema": schema, "table": table},
            details={"output_file": str(out), "format": fmt_norm, "exported_rows": len(rows)},
        )
        return {
            "ok": True,
            "output_file": str(out),
            "format": fmt_norm,
            "driver": driver,
            "srid": eff_srid,
            "exported_rows": len(rows),
            "size_bytes": out.stat().st_size if out.exists() else 0,
            "warnings": warnings,
        }

    def _export_tabular(
        self, out: Path, fmt: str, attr_cols: list[str], rows: list[dict[str, Any]], *, has_geom: bool, warnings: list[str]
    ) -> dict[str, Any]:
        headers = list(attr_cols) + (["wkt"] if has_geom else [])
        out_rows = []
        for r in rows:
            line = [r.get(c) for c in attr_cols]
            if has_geom:
                w = r.get("__geom_wkb")
                line.append(shapely_wkb.loads(bytes(w)).wkt if w else "")
            out_rows.append(line)
        if fmt == "csv":
            with out.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                writer.writerows(out_rows)
        else:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Export"
            ws.append(headers)
            for row in out_rows:
                ws.append([str(v) if isinstance(v, (dict, list)) else v for v in row])
            wb.save(out)
        return {
            "ok": True,
            "output_file": str(out),
            "format": fmt,
            "exported_rows": len(out_rows),
            "size_bytes": out.stat().st_size,
            "warnings": warnings,
        }

    def _export_dxf(self, out: Path, rows: list[dict[str, Any]], *, warnings: list[str]) -> dict[str, Any]:
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        written = 0
        for r in rows:
            w = r.get("__geom_wkb")
            if not w:
                continue
            geom = shapely_wkb.loads(bytes(w))
            layer_name = str(r.get("cad_layer") or "EXPORT")[:31]
            if layer_name not in doc.layers:
                doc.layers.add(layer_name)
            written += _write_shapely_to_dxf(msp, geom, layer_name)
        doc.saveas(str(out))
        warnings.append("DXF export stores geometry only (GIS attribute table is not embedded in standard DXF entities).")
        return {
            "ok": True,
            "output_file": str(out),
            "format": "dxf",
            "exported_entities": written,
            "size_bytes": out.stat().st_size,
            "warnings": warnings,
        }


def _infer_export_geometry_type(geometries: np.ndarray, pg_type: str | None) -> str:
    type_map = {
        "POINT": "Point",
        "LINESTRING": "LineString",
        "POLYGON": "Polygon",
        "MULTIPOINT": "MultiPoint",
        "MULTILINESTRING": "MultiLineString",
        "MULTIPOLYGON": "MultiPolygon",
        "GEOMETRYCOLLECTION": "GeometryCollection",
    }
    if pg_type and pg_type.upper() in type_map:
        return type_map[pg_type.upper()]
    for g in geometries:
        if g is not None:
            return shapely_wkb.loads(g).geom_type
    return "Unknown"


def _write_shapely_to_dxf(msp: Any, geom: Any, layer: str) -> int:
    gtype = geom.geom_type
    if gtype == "Point":
        msp.add_point((geom.x, geom.y), dxfattribs={"layer": layer})
        return 1
    if gtype == "LineString":
        msp.add_lwpolyline(list(geom.coords), dxfattribs={"layer": layer})
        return 1
    if gtype == "Polygon":
        msp.add_lwpolyline(list(geom.exterior.coords), close=True, dxfattribs={"layer": layer})
        return 1
    if hasattr(geom, "geoms"):
        return sum(_write_shapely_to_dxf(msp, sub, layer) for sub in geom.geoms)
    return 0


def _py_val(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    return v
