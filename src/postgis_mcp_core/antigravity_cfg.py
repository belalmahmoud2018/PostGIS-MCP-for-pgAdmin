"""Safe Antigravity mcp_config.json integration (backup, surgical merge, uninstall cleanup)."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any


def detect_antigravity_config_paths() -> list[Path]:
    """Return actual Antigravity MCP config paths present on Windows (without guessing blindly)."""
    home = Path.home()
    candidates = [
        home / ".gemini" / "antigravity" / "mcp_config.json",
        home / ".gemini" / "config" / "mcp_config.json",
    ]
    existing = [p for p in candidates if p.exists()]
    return existing if existing else [candidates[0]]


def build_mcp_server_entry(
    *,
    command: str,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "command": command,
        "args": args if args is not None else ["--stdio"],
    }
    if env:
        entry["env"] = env
    return entry


def configure_antigravity_mcp(
    *,
    server_key: str = "postgis-mcp",
    command: str,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    config_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Safely add or update ONLY `server_key` in Antigravity mcp_config.json, creating backups first."""
    targets = config_paths or detect_antigravity_config_paths()
    updated: list[dict[str, Any]] = []
    entry = build_mcp_server_entry(command=command, args=args, env=env)

    for cfg_path in targets:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path: Path | None = None
        data: dict[str, Any] = {"mcpServers": {}}
        if cfg_path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_path = cfg_path.with_name(f"{cfg_path.name}.bak-postgis-mcp-{stamp}")
            shutil.copy2(cfg_path, backup_path)
            raw_text = cfg_path.read_text(encoding="utf-8")
            if raw_text.strip():
                loaded = json.loads(raw_text)
                if isinstance(loaded, dict):
                    data = loaded
        if not isinstance(data.get("mcpServers"), dict):
            data["mcpServers"] = {}
        data["mcpServers"][server_key] = entry
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        updated.append(
            {
                "path": str(cfg_path),
                "backup": str(backup_path) if backup_path else None,
                "preserved_servers": [k for k in data["mcpServers"].keys() if k != server_key],
            }
        )

    return {
        "ok": True,
        "server_key": server_key,
        "entry": entry,
        "updated_files": updated,
        "restart_note": "If Antigravity does not auto-reload mcp_config.json, open Additional Options (...) > MCP Servers and refresh or restart Antigravity.",
    }


def remove_antigravity_mcp(
    *,
    server_key: str = "postgis-mcp",
    config_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Remove ONLY `server_key` during uninstall, preserving all other Antigravity MCP servers."""
    targets = config_paths or detect_antigravity_config_paths()
    cleaned: list[dict[str, Any]] = []
    for cfg_path in targets:
        if not cfg_path.exists():
            continue
        raw_text = cfg_path.read_text(encoding="utf-8")
        if not raw_text.strip():
            continue
        data = json.loads(raw_text)
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and server_key in servers:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_path = cfg_path.with_name(f"{cfg_path.name}.bak-uninstall-{stamp}")
            shutil.copy2(cfg_path, backup_path)
            del servers[server_key]
            cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            cleaned.append({"path": str(cfg_path), "removed": True, "backup": str(backup_path)})
    return {"ok": True, "server_key": server_key, "cleaned_files": cleaned}
