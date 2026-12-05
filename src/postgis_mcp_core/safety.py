"""Permission enforcement, SQL classification, and scope-bound confirmation tokens."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class ConfirmationChallenge:
    token: str
    operation: str
    scope: str
    summary: str
    expires_at: float
    used: bool = False


class SafetyManager:
    """Enforces permission modes and issues scope-bound destructive confirmation tokens."""

    VALID_MODES = ("read_only", "read_write", "admin")

    def __init__(self, ttl_seconds: int = 300) -> None:
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._challenges: dict[str, ConfirmationChallenge] = {}

    @staticmethod
    def _scope_digest(operation: str, scope_obj: dict[str, Any]) -> str:
        canonical = f"{operation}:{sorted((str(k), str(v)) for k, v in scope_obj.items())}"
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def create_confirmation(
        self,
        *,
        operation: str,
        scope_obj: dict[str, Any],
        summary: str,
    ) -> dict[str, Any]:
        token = f"confirm-{secrets.token_urlsafe(12)}"
        digest = self._scope_digest(operation, scope_obj)
        now = time.time()
        challenge = ConfirmationChallenge(
            token=token,
            operation=operation,
            scope=digest,
            summary=summary,
            expires_at=now + self._ttl_seconds,
        )
        with self._lock:
            self._prune_expired_locked(now)
            self._challenges[token] = challenge
        return {
            "confirmation_required": True,
            "confirmation_token": token,
            "operation": operation,
            "scope": scope_obj,
            "summary": summary,
            "expires_in_seconds": self._ttl_seconds,
            "message": (
                f"Confirmation required for destructive operation '{operation}' ({summary}). "
                "Re-invoke the same tool with confirmation_token to proceed."
            ),
        }

    def verify_and_consume(
        self,
        *,
        token: str | None,
        operation: str,
        scope_obj: dict[str, Any],
    ) -> tuple[bool, str | None]:
        if not token:
            return False, "Missing confirmation_token."
        digest = self._scope_digest(operation, scope_obj)
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            challenge = self._challenges.get(token)
            if not challenge:
                return False, "Invalid or expired confirmation_token."
            if challenge.used:
                return False, "Confirmation token has already been used."
            if challenge.expires_at < now:
                return False, "Confirmation token has expired."
            if challenge.operation != operation or challenge.scope != digest:
                return (
                    False,
                    "Confirmation token does not match the requested operation or target scope.",
                )
            challenge.used = True
            return True, None

    def _prune_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._challenges.items() if v.expires_at < now or v.used]
        for k in expired:
            del self._challenges[k]


def classify_sql(sql: str) -> str:
    """
    Classify SQL statement into 'read', 'explain', 'write', 'ddl', 'destructive', or 'non_tx'.
    Strips leading SQL comments and whitespace before inspecting leading keywords.
    """
    cleaned = _strip_sql_comments_and_ws(sql).lower()
    if not cleaned:
        return "read"

    # Multi-statement detection (outside quotes)
    if _has_multiple_statements(cleaned):
        # Classify conservatively by scanning all statements
        stmts = _split_statements(cleaned)
        classes = [classify_sql(s) for s in stmts if s.strip()]
        priority = ["destructive", "non_tx", "ddl", "write", "explain", "read"]
        for p in priority:
            if p in classes:
                return p
        return "read"

    first_word = cleaned.split(None, 1)[0]
    if first_word == "explain":
        if "analyze" in cleaned[:64]:
            # EXPLAIN ANALYZE executes the query! Check the inner statement.
            rest = cleaned.split("analyze", 1)[1].strip()
            inner = classify_sql(rest) if rest else "read"
            return inner if inner != "read" else "explain"
        return "explain"

    if first_word in ("vacuum", "cluster", "reindex"):
        return "non_tx"
    if first_word == "create" and ("concurrently" in cleaned[:80] or "database" in cleaned[:40]):
        return "non_tx"
    if first_word == "drop" and "database" in cleaned[:40]:
        return "destructive"
    if first_word in ("drop", "truncate"):
        return "destructive"
    if first_word in ("delete", "update"):
        # Bulk delete/update without WHERE is destructive
        if " where " not in f" {cleaned} ":
            return "destructive"
        return "write"
    if first_word in ("insert", "merge", "copy"):
        return "write"
    if first_word in ("create", "alter", "grant", "revoke", "comment"):
        return "ddl"
    if first_word in ("select", "with", "show", "values"):
        # Check for data-modifying CTEs
        if first_word == "with" and re.search(r"\b(insert|update|delete|merge)\b", cleaned):
            return "write"
        return "read"
    return "write"


def _strip_sql_comments_and_ws(sql: str) -> str:
    s = sql.strip()
    while s:
        if s.startswith("--"):
            nl = s.find("\n")
            s = s[nl + 1 :].lstrip() if nl != -1 else ""
        elif s.startswith("/*"):
            end = s.find("*/")
            s = s[end + 2 :].lstrip() if end != -1 else ""
        else:
            break
    return s


def _split_statements(sql: str) -> list[str]:
    stmts: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ";" and not in_single and not in_double:
            stmt = "".join(cur).strip()
            if stmt:
                stmts.append(stmt)
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _has_multiple_statements(sql: str) -> bool:
    return len(_split_statements(sql)) > 1
