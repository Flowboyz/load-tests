"""Role-based access control (RBAC), session hardening, and append-only audit log (QA-29)."""

from __future__ import annotations

import datetime
import hmac
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

from core.config import BASE_DIR
from core.redactor import redact_obj

AUDIT_LOG_PATH = BASE_DIR / "reports" / "audit_log.jsonl"

ROLE_PERMISSIONS: Dict[str, Set[str]] = {
    "CEO": {"view", "export"},
    "CTO": {"view", "run", "stop", "configure", "submit_human", "export", "submit_neos", "observe"},
    "PMO": {"view", "export", "observe", "submit_human"},
    "Engineering": {"view", "run", "stop", "export", "observe"},
    "Independent QA": {"view", "run", "stop", "configure", "submit_human", "export", "submit_neos", "observe"},
    "Product": {"view", "run", "submit_human", "export", "observe"},
    "DevOps": {"view", "run", "configure", "export", "observe"},
    "Observer": {"view", "observe"},
}

_AUDIT_LOCK = threading.Lock()


def has_permission(role: str, perm: str) -> bool:
    perms = ROLE_PERMISSIONS.get(role) or ROLE_PERMISSIONS["Observer"]
    return perm in perms


def _load_users_map() -> Dict[str, Tuple[str, str]]:
    """Returns username -> (password, role) map using env DASHBOARD_USERS_JSON or default admin."""
    raw = (os.getenv("DASHBOARD_USERS_JSON") or "").strip()
    users: Dict[str, Tuple[str, str]] = {}
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for uname, info in data.items():
                    if isinstance(info, dict) and info.get("password"):
                        role = info.get("role") if info.get("role") in ROLE_PERMISSIONS else "Observer"
                        users[str(uname)] = (str(info["password"]), role)
        except Exception:
            pass
    default_user = os.getenv("DASHBOARD_USERNAME") or "admin"
    default_pass = os.getenv("DASHBOARD_PASSWORD") or "adminpass"
    users.setdefault(default_user, (default_pass, "CTO"))
    return users


def authenticate_user(username: str, password: str) -> Optional[str]:
    """Constant-time credential check returning role name on success, else None."""
    u = (username or "").strip()
    p = password or ""
    users = _load_users_map()
    if u not in users:
        return None
    expected_pw, role = users[u]
    if hmac.compare_digest(p, expected_pw):
        return role
    return None


def append_audit_event(
    action: str,
    *,
    user: str = "anonymous",
    role: str = "CTO",
    detail: Optional[Dict[str, Any]] = None,
    path: Path = AUDIT_LOG_PATH,
) -> None:
    event = {
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
        "user": user,
        "role": role,
        "action": action,
        "detail": redact_obj(detail or {}),
    }
    with _AUDIT_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")
