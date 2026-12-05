"""Secret-redacting audit log and operation history for PostGIS MCP."""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SECRET_PATTERNS = [
    re.compile(r"(password\s*=\s*)([^\s;'\"]+)", re.IGNORECASE),
    re.compile(r"(pwd\s*=\s*)([^\s;'\"]+)", re.IGNORECASE),
    re.compile(r"(postgresql://[^:\s]+:)([^@\s]+)(@)", re.IGNORECASE),
    re.compile(r"(postgres://[^:\s]+:)([^@\s]+)(@)", re.IGNORECASE),
    re.compile(r"(bearer\s+)([A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
]

_SECRET_KEYS = {"password", "pwd", "secret", "token", "auth_token", "pgpassword", "dsn"}


def redact_text(text: str) -> str:
    """Mask any credential patterns in free text before logging or returning."""
    if not text:
        return text
    result = text
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx in (2, 3):
            result = pat.sub(r"\1***\3", result)
        else:
            result = pat.sub(r"\1***", result)
    return result


def redact_dict(data: Any) -> Any:
    """Recursively redact sensitive keys in dictionaries/lists."""
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            if str(k).lower() in _SECRET_KEYS:
                out[k] = "***" if v else ""
            else:
                out[k] = redact_dict(v)
        return out
    if isinstance(data, list):
        return [redact_dict(item) for item in data]
    if isinstance(data, str):
        return redact_text(data)
    return data


class AuditLogger:
    """Thread-safe ring-buffer + JSONL operation and error logger."""

    def __init__(self, log_file: Path, max_memory: int = 500) -> None:
        self._log_file = log_file
        self._log_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=max_memory)
        self._load_tail(max_memory)

    def _load_tail(self, max_memory: int) -> None:
        if not self._log_file.exists():
            return
        try:
            lines = self._log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines[-max_memory:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    self._entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass

    def record(
        self,
        *,
        operation: str,
        status: str,
        target: dict[str, Any] | None = None,
        details: dict[str, Any] | None = None,
        sql: str | None = None,
        duration_ms: float | None = None,
        error: str | None = None,
        source: str = "mcp",
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "operation": operation,
            "status": status,
            "target": redact_dict(target or {}),
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
            "sql": redact_text(sql) if sql else None,
            "details": redact_dict(details or {}),
            "error": redact_text(error) if error else None,
        }
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            self._entries.append(entry)
            try:
                with self._log_file.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        return entry

    def list_entries(self, limit: int = 100, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._entries)
        if status:
            items = [e for e in items if e.get("status") == status]
        return list(reversed(items[-limit:]))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            try:
                self._log_file.write_text("", encoding="utf-8")
            except OSError:
                pass
