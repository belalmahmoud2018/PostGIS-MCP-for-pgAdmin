"""Unified PostGIS MCP engine combining core services, tool dispatch, and local control integration."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from postgis_mcp_core.admin_ops import AdminService
from postgis_mcp_core.antigravity_cfg import configure_antigravity_mcp, detect_antigravity_config_paths
from postgis_mcp_core.audit import AuditLogger
from postgis_mcp_core.catalog import CatalogService
from postgis_mcp_core.config import AppConfig, ConfigStore, ConnectionTarget
from postgis_mcp_core.db import DatabaseManager
from postgis_mcp_core.io_formats import IOFormatsService
from postgis_mcp_core.metadata import MetadataService
from postgis_mcp_core.safety import SafetyManager
from postgis_mcp_core.spatial_ops import SpatialService


class PostgisMcpEngine:
    """Facade holding all services and unified tool execution."""

    def __init__(self, data_dir=None) -> None:
        self.config_store = ConfigStore(data_dir=data_dir)
        self.audit = AuditLogger(self.config_store.log_path)
        self.safety = SafetyManager()
        self.db = DatabaseManager(self.config_store, self.audit, self.safety)
        self.catalog = CatalogService(self.db)
        self.admin = AdminService(self.db)
        self.metadata = MetadataService(self.db)
        self.spatial = SpatialService(self.db, self.metadata)
        self.io = IOFormatsService(self.db, self.metadata)

    def get_status(self) -> dict[str, Any]:
        cfg = self.config_store.get()
        return {
            "ok": True,
            "mcp_enabled": cfg.control.mcp_enabled,
            "control_endpoint": f"http://{cfg.control.control_host}:{cfg.control.control_port}",
            "active_target": cfg.active_target.model_dump(),
            "limits": cfg.limits.model_dump(),
            "active_queries": self.db.list_active_queries(),
            "antigravity_config_paths": [str(p) for p in detect_antigravity_config_paths()],
        }


class ControlBridgeClient:
    """
    Allows `--stdio` MCP workers spawned by Antigravity to route through the running
    local control daemon (sharing in-memory session passwords, active query cancel registry,
    and live pgAdmin start/stop state), falling back to direct local engine if daemon isn't running.
    """

    def __init__(self, config_store: ConfigStore) -> None:
        self.config_store = config_store

    def is_daemon_alive(self) -> bool:
        cfg = self.config_store.get()
        url = f"http://{cfg.control.control_host}:{cfg.control.control_port}/health"
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        cfg = self.config_store.get()
        token = self.config_store.get_or_create_control_token()
        url = f"http://{cfg.control.control_host}:{cfg.control.control_port}/api/tools/call"
        body = json.dumps({"tool": tool_name, "arguments": arguments}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=310) as resp:
            return json.loads(resp.read().decode("utf-8"))
