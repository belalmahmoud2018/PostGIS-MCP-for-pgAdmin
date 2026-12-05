# Third-Party Components & Licenses Bundled in PostGISMCP-Setup.exe

All components distributed inside `PostGISMCP-Setup.exe` are open-source and redistributable under permissive or compatible licenses (verified against package metadata).

| Component | Version | License | Role in Package |
|---|---|---|---|
| **pgAdmin 4** | 9.19 (`REL-9_19`) | PostgreSQL License | Host desktop UI & runtime (`PostGIS MCP` integrated module) |
| **Electron** | Pinned by pgAdmin `runtime/yarn.lock` | MIT License | Desktop window shell for custom pgAdmin 4 |
| **CPython (Embeddable)** | 3.13 / 3.15 | PSF License 2.0 | Embedded Python runtime (no user-installed Python needed) |
| **PostgreSQL Client Libs (`libpq`, `pg_dump`, `pg_restore`, `psql`)** | 18.x | PostgreSQL License | Client utilities bundled for pgAdmin & backup/restore |
| **MIT Kerberos (`krb5`)** | 1.22.2 | MIT-style Kerberos License | Runtime GSSAPI dependency of `libpq.dll` |
| **psycopg & psycopg-binary** | 3.3.9 | LGPL-3.0-only | PostgreSQL driver (dynamically linked/bundled wheel) |
| **mcp (Model Context Protocol Python SDK)** | 2.3.0 | MIT License | MCP STDIO & protocol engine |
| **pyogrio (includes GDAL/OGR wheels)** | 0.13.0 | MIT License (GDAL: MIT/X) | Multi-format vector read/write (SHP, GPKG, GeoJSON, KML, GML, OpenFileGDB) |
| **shapely** | 2.2.0 | BSD-3-Clause (GEOS: LGPL-2.1) | Geometry WKT/WKB & spatial validation helpers |
| **pyproj (includes PROJ)** | 3.8.0 | MIT License | CRS inspection & coordinate transformations |
| **rasterio** | 1.5.2 | BSD-3-Clause | GeoTIFF raster inspection |
| **openpyxl** | 3.1.5 | MIT License | Excel `.xlsx` tabular read/write |
| **ezdxf** | 1.4.5 | MIT License | CAD `.dxf` read/write |
| **pydantic / pydantic-core** | 2.14.4 / 2.50.5 | MIT License | Schema validation & config models |

## Formats Not Bundled Due to Licensing
- **DWG (`.dwg`):** Proprietary Autodesk/ODA format (`RealDWG` / `ODA SDK` cannot be redistributed in an open-source installer). Explicitly reported as unsupported with DXF conversion guidance.
