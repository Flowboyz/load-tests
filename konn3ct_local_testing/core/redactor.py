"""KV12-11 PII and credential redaction helpers."""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
BEARER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)([^\s,;\"']+)")
HEADER_SECRET_RE = re.compile(
    r"(?i)\b(x-api-key|api[-_]?key|set-cookie|cookie|turn[-_]?credential|password|secret|token)\b(\s*[:=]\s*)([^\s,;\"'}\]]+)"
)
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

SENSITIVE_KEYS = {
    "email",
    "user_email",
    "token",
    "jwt",
    "access_token",
    "refresh_token",
    "authorization",
    "cookie",
    "cookies",
    "set-cookie",
    "x-api-key",
    "api_key",
    "external_api_key",
    "qa_edge_external_api_key",
    "password",
    "secret",
    "credential",
    "credentials",
    "turn_credentials",
    "turncredentials",
    "ice_servers",
    "ip",
    "ip_address",
    "client_ip",
    "remote_ip",
}


def _scrub_ipv4(match: re.Match) -> str:
    ip = match.group(0)
    if ip in ("127.0.0.1", "0.0.0.0"):
        return ip
    parts = ip.split(".")
    if all(0 <= int(p) <= 255 for p in parts):
        return "[REDACTED_IP]"
    return ip


def redact_text(text: str, extra_secrets: Optional[Iterable[str]] = None) -> str:
    """Scrubs emails, JWTs, API keys, TURN creds, cookies, and personal IPs from text."""
    if not isinstance(text, str) or not text:
        return text

    out = text
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret) >= 4 and secret in out:
                out = out.replace(secret, "[REDACTED_SECRET]")

    out = JWT_RE.sub("[REDACTED_JWT]", out)
    out = EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = BEARER_RE.sub(r"\1[REDACTED_SECRET]", out)
    out = HEADER_SECRET_RE.sub(r"\1\2[REDACTED_SECRET]", out)
    out = IPV4_RE.sub(_scrub_ipv4, out)
    return out


def redact_obj(obj: Any, extra_secrets: Optional[Iterable[str]] = None) -> Any:
    """Recursively scrubs sensitive fields and strings in dicts/lists."""
    secrets = list(extra_secrets) if extra_secrets else []

    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if key_lower in SENSITIVE_KEYS:
                if key_lower in ("email", "user_email"):
                    cleaned[k] = "[REDACTED_EMAIL]"
                elif "ip" in key_lower:
                    cleaned[k] = "[REDACTED_IP]"
                else:
                    cleaned[k] = "[REDACTED_SECRET]"
            else:
                cleaned[k] = redact_obj(v, secrets)
        return cleaned
    if isinstance(obj, list):
        return [redact_obj(item, secrets) for item in obj]
    if isinstance(obj, tuple):
        return [redact_obj(item, secrets) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj, secrets)
    return obj
