# PostGIS MCP for pgAdmin

Natural-language PostgreSQL/PostGIS database administration and geospatial analysis via **Model Context Protocol (MCP)** for **Antigravity**, paired with a dedicated **PostGIS MCP** management module integrated inside **pgAdmin 4** (`REL-9_19`), and packaged as a standalone Windows installer (`PostGISMCP-Setup.exe`).

## Key Capabilities
- **Database & Schema Administration:** Inspect databases, schemas, tables, views, materialized views, constraints, and indexes; create databases (`CREATE DATABASE`), enable PostGIS (`CREATE EXTENSION postgis`), create schemas, spatial tables (`GiST` indexes), views, indexes, run `EXPLAIN`, `VACUUM ANALYZE`, and `pg_dump` / `pg_restore`.
- **Geospatial Analysis & Quality Assurance:** Geometry quality auditing (`ST_IsValid`, null/empty checks, SRID checks), repair (`ST_MakeValid`), metric/geodesic spatial proximity (`ST_DWithin` over `geography`), metric buffering, CRS reprojection (`ST_Transform`), explicit SRID assignment (`UpdateGeometrySRID`), and pgRouting capability detection.
- **Multi-Format Spatial & Tabular I/O:** Inspection, import, and export across `GeoPackage (.gpkg)`, `Shapefile (.shp)`, `GeoJSON`, `KML/KMZ`, `GML`, `File Geodatabase (.gdb)`, `CSV`, `Excel (.xlsx)`, `DXF` (CAD-aware), and `GeoTIFF` metadata inspection + `raster2pgsql` loading.
- **Safety & Credential Protection:** Per-mode permissions (`read_only`, `read_write`, `admin`), scope-bound `confirmation_token` gates for destructive actions, `statement_timeout`, `max_rows`, allowed I/O directories, secret-redacting JSONL audit logs, and Windows DPAPI encrypted credential storage.
- **pgAdmin 4 Control Center:** Built-in `Tools -> PostGIS MCP...` dialog to bind the active PostgreSQL/PostGIS target, test connections, toggle Start/Stop MCP, configure Antigravity `mcp_config.json` safely with automatic backups, inspect all 34 MCP tools, and view live operation logs.

## Download & Installation (Windows 10/11 x64)
1. Install **PostgreSQL 18** (`18.x`) and **PostGIS** (`3.7.x`) from the official Windows installers.
2. Download **`PostGISMCP-Setup.exe`** from [GitHub Releases](../../releases).
3. Run the installer and launch **`PostGIS MCP (pgAdmin 4)`** from the Start Menu, then open **`Tools -> PostGIS MCP...`**.
4. See the [Arabic User Guide (Markdown)](docs/GUIDE_AR.md) or [Arabic User Guide (PDF)](docs/PostGIS_MCP_Guide_AR.pdf) for full step-by-step instructions.

## Repository Structure
- `src/postgis_mcp_core/` — Core database, catalog, administration, spatial analysis, multi-format I/O, metadata, audit, safety, DPAPI config, and Antigravity config manager.
- `src/postgis_mcp_server/` — Standalone MCP server (`--stdio` transport + localhost control daemon on `127.0.0.1:18765`).
- `src/pgadmin_module/` — Native `PgAdminModule` Flask blueprint and React/MUI management panel (`Tools -> PostGIS MCP...`).
- `scripts/` — Setup, pgAdmin module integration, runtime staging, and verification scripts.
- `installer/` — PyInstaller specification and Inno Setup 6 script producing `PostGISMCP-Setup.exe`.
- `sample_data/` — Sample geospatial datasets (`parcels.shp`, `parcels.geojson`, `schools.csv`, `schools.xlsx`, `roads.gpkg`, `roads_cad.dxf`).
- `tests/` — Unit tests and PostgreSQL/PostGIS integration tests.
- `docs/` — Architecture, supported formats matrix, third-party licenses, and Arabic documentation.

## Documentation
- [Architecture & Design Decisions](docs/ARCHITECTURE.md)
- [Supported Formats & Capability Matrix](docs/SUPPORTED_FORMATS.md)
- [Third-Party Licenses](docs/THIRD_PARTY_LICENSES.md)
- [دليل التثبيت والتشغيل والإزالة (عربي)](docs/GUIDE_AR.md) | [PDF (RTL)](docs/PostGIS_MCP_Guide_AR.pdf)
- [سيناريو التطبيق العملي (عربي)](docs/LECTURE_SCENARIO_AR.md)

## Build from Source
1. Create a Python 3.12/3.13 virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -e ".[dev]"
   ```
2. Run unit tests:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests\test_core_unit.py -v
   ```
3. Run PostgreSQL/PostGIS integration tests (prompts securely for password in memory):
   ```powershell
   .\scripts\run_integration_tests.ps1
   ```
4. Build standalone `postgis-mcp-server.exe`:
   ```powershell
   .\.venv\Scripts\pyinstaller.exe --noconfirm --distpath dist\staged_mcp --workpath build\pyinstaller installer\postgis_mcp_server.spec
   ```
5. Apply the `postgis_mcp` module to `pgadmin_custom/pgadmin4`, bundle frontend assets (`webpack`), stage runtime (`scripts/stage_pgadmin_runtime.ps1`), and compile `dist\PostGISMCP-Setup.exe` via Inno Setup 6 (`ISCC.exe installer\PostGISMCP.iss`).

## License & Author
Released under the **PostgreSQL License**. See [Third-Party Licenses](docs/THIRD_PARTY_LICENSES.md) for bundled components.
Author: **Belal Mahmoud** (`belalmahmoud2018`).
