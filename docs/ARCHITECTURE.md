# PostGIS MCP for pgAdmin — Architecture & Design

## 1. Project Overview
**PostGIS MCP for pgAdmin** provides natural-language PostgreSQL/PostGIS database administration and geospatial analysis via the **Model Context Protocol (MCP)** in **Antigravity**, controlled by a dedicated **PostGIS MCP** management module built directly inside **pgAdmin 4**.

- **MCP Client:** Antigravity App / Antigravity IDE (`mcp_config.json` over local STDIO transport).
- **Control UI Host:** Standalone custom **pgAdmin 4** (`REL-9_19`, PostgreSQL License) including a native `postgis_mcp` tool module under **Tools -> PostGIS MCP...**.
- **Database Engine:** PostgreSQL 18.x + PostGIS 3.7.x (installed via official Windows installers).
- **Distribution:** Single self-contained `PostGISMCP-Setup.exe` (Inno Setup 6) bundling the custom pgAdmin 4 runtime, `postgis-mcp-server.exe`, and all required geospatial Python/GDAL libraries so target Windows machines need no Python, Node.js, GDAL, or Git installation.

## 2. Why a Custom pgAdmin 4 Build?
`pgAdmin 4` (`REL-9_19`) does not expose a dynamic runtime third-party plugin loader. Native tools live inside `web/pgadmin/tools/<module_name>/` as `PgAdminModule` Flask blueprints paired with React/JSX components bundled by Webpack.

Packaging a standalone custom pgAdmin 4 runtime installed into its own application directory (`PostGIS MCP\pgadmin4`) with an isolated profile (`%LOCALAPPDATA%\PostGISMCP\pgadmin4_profile`) and dedicated shortcut (`PostGIS MCP (pgAdmin 4)`) ensures:
1. Any pre-existing standard pgAdmin 4 installation and `%APPDATA%\pgAdmin` profile remain completely untouched.
2. Guaranteed binary and bundle compatibility between Python, Flask, React/MUI components, and `postgis_mcp`.
3. Clean install, upgrade (preserving `%LOCALAPPDATA%\PostGISMCP` configuration and DPAPI secrets), and uninstall without affecting PostgreSQL databases or other Antigravity MCP servers.

## 3. Component Separation
1. `src/postgis_mcp_core/` — Pure Python database and GIS engine (zero UI dependencies):
   - `config.py`: Target connection model, permission profiles, execution limits (`statement_timeout_ms`, `max_rows`, `allowed_io_dirs`), and Windows DPAPI credential storage.
   - `db.py`: `psycopg` 3 connection management, explicit target resolution, SQL classification, timeout/row-cap enforcement, transaction/rollback handling, and query cancellation (`pg_cancel_backend`).
   - `catalog.py`: Database, schema, table, view, materialized view, column, constraint, index, geometry/geography metadata, SRID, and extent discovery.
   - `admin_ops.py`: Autocommit `CREATE DATABASE`, PostGIS extension activation, schema/spatial-table/view/index creation, `EXPLAIN`, `VACUUM`/`ANALYZE`/`REINDEX`, and `pg_dump`/`pg_restore` discovery & verification.
   - `spatial_ops.py`: Metric/geodesic `ST_DWithin`, metric buffering, CRS reprojection (`ST_Transform`), explicit `UpdateGeometrySRID`, feature insertion, geometry QA (`ST_IsValid`/`ST_MakeValid`), and `pgRouting` detection.
   - `io_formats.py`: Inspection, import, and export across `pyogrio`/GDAL, `shapely`, `pyproj`, `openpyxl`, `ezdxf`, and `rasterio`/`raster2pgsql` with explicit CRS checks and format warnings.
   - `metadata.py`: Structured layer metadata storage (`postgis_mcp_meta.layer_metadata`) and JSON export.
   - `audit.py`: Secret-redacting JSONL audit log (`operations.jsonl`).
   - `safety.py`: Scope-bound `confirmation_token` challenges for destructive SQL/operations and SQL statement classification.
   - `antigravity_cfg.py`: Non-destructive `mcp_config.json` updater/remover that creates timestamped backups and preserves existing MCP servers.

2. `src/postgis_mcp_server/` — Standalone MCP Server & Local Control Plane:
   - Exposes 34 MCP tools over **STDIO** (`--stdio`) for Antigravity, routing calls through the active localhost control daemon (`127.0.0.1:18765`, protected by a per-user bearer token) when running, or falling back directly to the local core engine.

3. `src/pgadmin_module/` — Integrated pgAdmin 4 `postgis_mcp` Module:
   - Flask `PgAdminModule` blueprint + 5-tab React/MUI control panel (`Connection & Status`, `Antigravity Setup`, `Available Tools`, `Operations & Error Log`, `Permissions & Limits`).

4. `installer/` — PyInstaller spec and Inno Setup 6 script producing `PostGISMCP-Setup.exe`.

## 4. Antigravity MCP Integration
- Config locations managed by `antigravity_cfg.py`:
  - `%USERPROFILE%\.gemini\antigravity\mcp_config.json`
  - `%USERPROFILE%\.gemini\config\mcp_config.json`
- Transport: local **STDIO** (`postgis-mcp-server.exe --stdio`), synchronized with the pgAdmin control center via `127.0.0.1:18765` so password state (memory or DPAPI), active target binding, permission limits, start/stop status, and operation logs remain consistent.
