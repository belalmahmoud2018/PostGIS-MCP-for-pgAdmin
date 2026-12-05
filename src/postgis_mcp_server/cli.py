"""CLI entrypoint for PostGIS MCP Server (STDIO for Antigravity, local control daemon, setup helpers)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from postgis_mcp_core.antigravity_cfg import configure_antigravity_mcp, remove_antigravity_mcp

from .control_api import run_control_server
from .engine import PostgisMcpEngine
from .mcp_app import build_mcp_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="postgis-mcp-server", description="PostGIS MCP for pgAdmin Server")
    parser.add_argument("--stdio", action="store_true", help="Run MCP server over STDIO for Antigravity.")
    parser.add_argument("--control-daemon", action="store_true", help="Run localhost control API daemon.")
    parser.add_argument("--port", type=int, default=None, help="Override localhost control port.")
    parser.add_argument("--configure-antigravity", action="store_true", help="Safely add postgis-mcp to Antigravity mcp_config.json.")
    parser.add_argument("--remove-antigravity", action="store_true", help="Remove postgis-mcp from Antigravity mcp_config.json.")
    parser.add_argument("--command-path", type=str, default=None, help="Explicit executable path when configuring Antigravity.")
    args = parser.parse_args(argv)

    if args.configure_antigravity:
        cmd = args.command_path or sys.executable
        cmd_args = ["--stdio"] if getattr(sys, "frozen", False) or str(cmd).lower().endswith(".exe") and "python" not in Path(cmd).name.lower() else ["-m", "postgis_mcp_server.cli", "--stdio"]
        res = configure_antigravity_mcp(command=cmd, args=cmd_args)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.remove_antigravity:
        res = remove_antigravity_mcp()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    engine = PostgisMcpEngine()
    if args.control_daemon:
        run_control_server(engine, port=args.port)
        return 0

    # Default or --stdio: run MCP server over STDIO
    mcp = build_mcp_server(engine)
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
