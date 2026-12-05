# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for self-contained postgis-mcp-server.exe (bundles GDAL/pyogrio, rasterio, pyproj, shapely, psycopg, mcp)."""

import os
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = []
binaries = []
hiddenimports = [
    "postgis_mcp_core",
    "postgis_mcp_core.config",
    "postgis_mcp_core.audit",
    "postgis_mcp_core.safety",
    "postgis_mcp_core.db",
    "postgis_mcp_core.catalog",
    "postgis_mcp_core.admin_ops",
    "postgis_mcp_core.spatial_ops",
    "postgis_mcp_core.io_formats",
    "postgis_mcp_core.metadata",
    "postgis_mcp_core.antigravity_cfg",
    "postgis_mcp_server",
    "postgis_mcp_server.engine",
    "postgis_mcp_server.control_api",
    "postgis_mcp_server.mcp_app",
    "postgis_mcp_server.cli",
    "psycopg_binary",
    "openpyxl",
    "ezdxf",
]

for pkg in ("pyogrio", "rasterio", "pyproj", "shapely", "mcp_types", "psycopg", "psycopg_binary"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

datas += collect_data_files("mcp")
binaries += collect_dynamic_libs("mcp")
hiddenimports += collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli"))

a = Analysis(
    [os.path.join(ROOT, "installer", "pyinstaller_entry.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PyQt5", "PySide6", "matplotlib", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="postgis-mcp-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="postgis-mcp-server",
)
