# Supported Formats & Capability Matrix (PostGIS MCP)

This table documents the **actual bundled capabilities** inside `PostGISMCP-Setup.exe`, distinguishing vector, tabular, CAD, raster, and unsupported formats.

| Format | Category | Read / Import | Write / Export | Bundled Engine | Constraints & Potential Data Loss Warnings |
|---|---|---|---|---|---|
| **ESRI Shapefile** (`.shp` + `.dbf/.shx/.prj`) | Vector | Yes | Yes | `pyogrio` (GDAL `ESRI Shapefile`) | Multi-part sidecar files required (`.dbf`, `.shx`, `.prj`); field names truncated to 10 ASCII chars; 2 GB file limit; single geometry family per file; `NULL` dates/booleans may coerce. |
| **GeoPackage** (`.gpkg`) | Vector | Yes | Yes | `pyogrio` (GDAL `GPKG`) | Supports multiple layers, long field names, UTF-8, `NULL` values, and spatial index. Recommended exchange format. |
| **GeoJSON** (`.geojson`, `.json`) | Vector | Yes | Yes | `pyogrio` (GDAL `GeoJSON`) | RFC 7946 expects WGS84 (`EPSG:4326`) coordinates; reprojected automatically or warned if non-4326; large files verbose. |
| **KML / KMZ** (`.kml`, `.kmz`) | Vector | Yes | Yes | `pyogrio` (`LIBKML`/`KML`) + `zipfile` | Always WGS84 (`EPSG:4326`); 2D/3D attributes flattened into ExtendedData/Description; styling not preserved from PostGIS. |
| **GML** (`.gml`) | Vector | Yes | Yes | `pyogrio` (GDAL `GML`) | Complex nested GML schemas flatten on import; `.xsd` schema sidecar may accompany export. |
| **File Geodatabase** (`.gdb`) | Vector | Yes | Yes | `pyogrio` (GDAL `OpenFileGDB`) | Folder-based `.gdb` dataset; Esri proprietary subtypes/domains/relationship classes/annotations/symbology are not preserved. |
| **CSV** (`.csv`) | Tabular / XY / WKT | Yes | Yes | Python `csv` + `shapely` | Requires explicit `x_col`/`y_col` (or `wkt_col`) and explicit `srid` for geometry; never guesses CRS. |
| **Excel `.xlsx`** | Tabular / XY / WKT | Yes | Yes | `openpyxl` (`3.1.5`) + `pyogrio` | Multi-sheet selection supported; requires explicit coordinate columns & `srid` for spatial import; Excel cell types coerced. |
| **Excel `.xls` (legacy BIFF)** | Tabular | Limited (via GDAL if supported) | No | GDAL / Assessment | Legacy `.xls` writing is not bundled; convert `.xls` to `.xlsx` or `.csv`. |
| **WKT / WKB** | Geometry Text/Binary | Yes | Yes | `shapely` + PostGIS | Requires explicit `srid` (defaults to error if unknown `srid=0` for metric ops). |
| **DXF** (`.dxf`) | CAD | Yes (CAD-aware) | Yes (CAD-aware) | `ezdxf` (`1.4.5`) + GDAL `DXF` | **Not treated as plain GIS vector**: DXF lacks CRS metadata (explicit `srid` required), splits entities by CAD Layer/Block/EntityType, circles/arcs tessellated, blocks/styles simplified. |
| **DWG** (`.dwg`) | CAD | **No** | **No** | Proprietary (Not bundled) | **Blocked by licensing/redistribution**: DWG requires proprietary Autodesk RealDWG or ODA SDK (not redistributable under open-source EXE). Workaround: export to `.dxf` in CAD or ODA File Converter. |
| **GeoTIFF** (`.tif`, `.tiff`) | Raster | Inspect + PostGIS Raster (`raster2pgsql`) | Export via `rasterio` (from array/file) | `rasterio` (`1.5.2`) + PostgreSQL `raster2pgsql` | **Not treated as vector**: requires `postgis_raster` extension and PostgreSQL `raster2pgsql` CLI (if installed with PostGIS); inspected for bands, dtype, CRS, nodata, pixel size before loading. |
