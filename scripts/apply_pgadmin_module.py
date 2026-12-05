"""Reproducibly install/update the PostGIS MCP module inside the custom pgAdmin 4 source tree."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_MOD = ROOT / "src" / "pgadmin_module"
PGADMIN_WEB = ROOT / "pgadmin_custom" / "pgadmin4" / "web"
DST_MOD = PGADMIN_WEB / "pgadmin" / "tools" / "postgis_mcp"


def patch_file(path: Path, anchor: str, addition: str) -> None:
    text = path.read_text(encoding="utf-8")
    if addition.strip() in text:
        print(f"Already patched: {path.name}")
        return
    if anchor not in text:
        raise RuntimeError(f"Anchor not found in {path}: {anchor!r}")
    updated = text.replace(anchor, anchor + addition, 1)
    path.write_text(updated, encoding="utf-8")
    print(f"Patched: {path.relative_to(ROOT)}")


def main() -> None:
    if not PGADMIN_WEB.is_dir():
        raise RuntimeError(f"pgAdmin 4 web dir not found: {PGADMIN_WEB}")

    if DST_MOD.exists():
        shutil.rmtree(DST_MOD)
    shutil.copytree(SRC_MOD, DST_MOD)
    print(f"Copied module to {DST_MOD.relative_to(ROOT)}")

    # 1. Register Flask blueprint in web/pgadmin/tools/__init__.py
    patch_file(
        PGADMIN_WEB / "pgadmin" / "tools" / "__init__.py",
        "        from .search_objects import blueprint as module\n        app.register_blueprint(module)\n",
        "\n        from .postgis_mcp import blueprint as module\n        app.register_blueprint(module)\n",
    )

    # 2. Register BROWSER_PANELS.POSTGIS_MCP in constants.js
    patch_file(
        PGADMIN_WEB / "pgadmin" / "browser" / "static" / "js" / "constants.js",
        "  SEARCH_OBJECTS: 'id-search-objects',\n",
        "  POSTGIS_MCP: 'id-postgis-mcp',\n",
    )

    # 3. Register webpack shim alias
    patch_file(
        PGADMIN_WEB / "webpack.shim.js",
        "    'pgadmin.tools.search_objects': path.join(__dirname, './pgadmin/tools/search_objects/static/js/'),\n",
        "    'pgadmin.tools.postgis_mcp': path.join(__dirname, './pgadmin/tools/postgis_mcp/static/js/'),\n",
    )

    # 4. Load module in webpack browser bundle
    patch_file(
        PGADMIN_WEB / "webpack.config.js",
        "            'pure|pgadmin.tools.search_objects',\n",
        "            'pure|pgadmin.tools.postgis_mcp',\n",
    )


if __name__ == "__main__":
    main()
