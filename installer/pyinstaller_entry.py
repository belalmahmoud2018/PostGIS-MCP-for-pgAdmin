"""PyInstaller absolute-import entrypoint for postgis-mcp-server.exe."""

import sys
from postgis_mcp_server.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
