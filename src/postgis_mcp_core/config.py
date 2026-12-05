"""Runtime configuration, permission profiles, and Windows DPAPI credential store."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def default_data_dir() -> Path:
    env_dir = os.environ.get("POSTGIS_MCP_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "PostGISMCP"
    return Path.home() / ".local" / "share" / "postgis-mcp"


class ConnectionTarget(BaseModel):
    """Explicit target PostgreSQL/PostGIS server and database (never relies on UI selection alone)."""

    server_name: str = "Local PostgreSQL 18"
    host: str = "127.0.0.1"
    port: int = 5432
    database: str = "postgres"
    maintenance_db: str = "postgres"
    username: str = "postgres"
    sslmode: str = "prefer"
    pg_bin_dir: str = ""
    save_password_encrypted: bool = False


class ExecutionLimits(BaseModel):
    """Configurable permission mode and resource safeguards."""

    permission_mode: str = Field(default="read_write", pattern="^(read_only|read_write|admin)$")
    allow_ddl: bool = True
    allow_database_create: bool = True
    allow_drop_replace: bool = True
    require_confirmation_for_destructive: bool = True
    statement_timeout_ms: int = Field(default=30000, ge=1000, le=600000)
    max_rows: int = Field(default=200, ge=1, le=5000)
    allowed_io_dirs: list[str] = Field(default_factory=list)


class ControlSettings(BaseModel):
    """Local control daemon and Antigravity bridge configuration."""

    control_host: str = "127.0.0.1"
    control_port: int = 18765
    mcp_enabled: bool = True


class AppConfig(BaseModel):
    """Top-level persisted configuration (never stores plaintext passwords)."""

    active_target: ConnectionTarget = Field(default_factory=ConnectionTarget)
    saved_targets: list[ConnectionTarget] = Field(default_factory=list)
    limits: ExecutionLimits = Field(default_factory=ExecutionLimits)
    control: ControlSettings = Field(default_factory=ControlSettings)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dpapi_protect(secret: str) -> str:
    """Encrypt a secret using Windows DPAPI (CurrentUser scope); fallback raises on non-Windows."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI credential protection is only available on Windows.")
    raw = secret.encode("utf-8")
    in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "PostGISMCP", None, None, None, 0, ctypes.byref(out_blob)):
        raise ctypes.WinError()
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(encoded: str) -> str:
    """Decrypt a Windows DPAPI-protected secret."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI credential protection is only available on Windows.")
    raw = base64.b64decode(encoded.encode("ascii"))
    in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise ctypes.WinError()
    try:
        decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return decrypted.decode("utf-8")
    finally:
        kernel32.LocalFree(out_blob.pbData)


class ConfigStore:
    """Thread-safe configuration and encrypted/in-memory credential store."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.secrets_path = self.data_dir / "credentials.dpapi.json"
        self.token_path = self.data_dir / "control.token"
        self.log_path = self.data_dir / "operations.jsonl"
        self._lock = threading.Lock()
        self._memory_passwords: dict[str, str] = {}
        self._config = self._load_or_init()

    @staticmethod
    def cred_key(host: str, port: int, username: str) -> str:
        return f"{host}:{port}:{username}"

    def _load_or_init(self) -> AppConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                return AppConfig.model_validate(raw)
            except Exception:
                pass
        cfg = AppConfig()
        # Empty list allows local GIS paths by default; user can restrict folders in pgAdmin UI
        cfg.limits.allowed_io_dirs = []
        self._save_locked(cfg)
        return cfg

    def _save_locked(self, cfg: AppConfig) -> None:
        self.config_path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")

    def get(self) -> AppConfig:
        with self._lock:
            return self._config.model_copy(deep=True)

    def update(self, cfg: AppConfig) -> AppConfig:
        with self._lock:
            # Force localhost for control plane unless explicitly loopback
            if cfg.control.control_host not in ("127.0.0.1", "localhost", "::1"):
                cfg.control.control_host = "127.0.0.1"
            self._config = cfg
            self._save_locked(cfg)
            return self._config.model_copy(deep=True)

    def get_or_create_control_token(self) -> str:
        with self._lock:
            if self.token_path.exists():
                tok = self.token_path.read_text(encoding="utf-8").strip()
                if tok:
                    return tok
            tok = secrets.token_urlsafe(32)
            self.token_path.write_text(tok, encoding="utf-8")
            return tok

    def set_password(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        persist_dpapi: bool = False,
    ) -> None:
        key = self.cred_key(host, port, username)
        with self._lock:
            self._memory_passwords[key] = password
            if persist_dpapi and sys.platform == "win32":
                data = self._read_dpapi_map_locked()
                data[key] = dpapi_protect(password)
                self.secrets_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_password(self, *, host: str, port: int, username: str) -> str | None:
        key = self.cred_key(host, port, username)
        with self._lock:
            if key in self._memory_passwords:
                return self._memory_passwords[key]
            if self.secrets_path.exists() and sys.platform == "win32":
                data = self._read_dpapi_map_locked()
                enc = data.get(key)
                if enc:
                    try:
                        pwd = dpapi_unprotect(enc)
                        self._memory_passwords[key] = pwd
                        return pwd
                    except Exception:
                        return None
        return os.environ.get("PGPASSWORD")

    def clear_password(self, *, host: str, port: int, username: str) -> None:
        key = self.cred_key(host, port, username)
        with self._lock:
            self._memory_passwords.pop(key, None)
            if self.secrets_path.exists():
                data = self._read_dpapi_map_locked()
                if key in data:
                    del data[key]
                    self.secrets_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _read_dpapi_map_locked(self) -> dict[str, str]:
        if not self.secrets_path.exists():
            return {}
        try:
            return json.loads(self.secrets_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
