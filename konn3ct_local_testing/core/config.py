"""Environment configuration loader, editable presets, and strict staging guards."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv

from core.netem_shaper import get_default_anp_copy

BASE_DIR = Path(__file__).resolve().parent.parent
LOCAL_CONFIG_PATH = BASE_DIR / "config.local.json"
ENV_PATH = BASE_DIR / ".env"

PRESETS: Dict[str, Dict[str, str]] = {
    "local": {
        "frontend_url": "http://localhost:3000",
        "api_url": "http://localhost:3001",
        "signal_domain": "localhost:3001",
    },
    "staging": {
        "frontend_url": "https://meet.konn3ct.net",
        "api_url": "https://meetingapi.konn3ct.net",
        "signal_domain": "meetingapi.konn3ct.net",
    },
    "custom": {
        "frontend_url": "http://localhost:3000",
        "api_url": "http://localhost:3001",
        "signal_domain": "localhost:3001",
    },
}


def _parse_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def derive_signal_domain(api_url: str) -> str:
    parsed = urlparse((api_url or "").strip())
    if parsed.netloc:
        return parsed.netloc
    return (api_url or "").replace("https://", "").replace("http://", "").split("/")[0]


def _is_loopback_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1")


@dataclass
class TargetConfig:
    env: str = "local"
    frontend_url: str = "http://localhost:3000"
    api_url: str = "http://localhost:3001"
    signal_domain: str = "localhost:3001"
    room: str = "playwright-dev-test"
    external_api_key: str = ""
    headed: bool = False
    timeout_ms: int = 45000
    executed_by: str = "Local Developer"
    commit_sha: str = ""
    deploy_ref: str = ""
    enable_linux_netem: bool = True
    anp_profiles: Dict[str, Dict[str, Any]] = field(default_factory=get_default_anp_copy)

    def validate(self) -> "TargetConfig":
        self.env = (self.env or "local").strip().lower()
        if self.env not in PRESETS:
            raise ValueError(f"Invalid env '{self.env}'. Must be one of: local, staging, custom.")

        self.frontend_url = (self.frontend_url or "").strip().rstrip("/")
        self.api_url = (self.api_url or "").strip().rstrip("/")
        if not self.frontend_url or not self.api_url:
            raise ValueError("Both frontend_url and api_url are required.")

        if not self.signal_domain:
            self.signal_domain = derive_signal_domain(self.api_url)
        else:
            self.signal_domain = derive_signal_domain(self.signal_domain)

        # Strict HF001.1 rule: staging must never silently fall back to localhost/127.0.0.1
        if self.env == "staging":
            if _is_loopback_url(self.frontend_url) or _is_loopback_url(self.api_url):
                raise ValueError(
                    "Staging mode strictly forbids localhost/127.0.0.1 fallback URLs. "
                    "Use https://meet.konn3ct.net and https://meetingapi.konn3ct.net."
                )
            if not self.frontend_url.startswith("https://") or not self.api_url.startswith("https://"):
                raise ValueError("Staging frontend_url and api_url must use https://.")

        if not self.room:
            self.room = "playwright-dev-test"
        return self

    def to_public_dict(self) -> Dict[str, Any]:
        """Returns config safe to render in UI/logs (masks external_api_key)."""
        data = asdict(self)
        raw_key = data.pop("external_api_key", "")
        data["has_external_api_key"] = bool(raw_key)
        if raw_key:
            suffix = raw_key[-4:] if len(raw_key) > 4 else "****"
            data["external_api_key_masked"] = f"***{suffix}"
        else:
            data["external_api_key_masked"] = ""
        return data


def _read_local_json() -> Dict[str, Any]:
    if not LOCAL_CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_config(overrides: Optional[Dict[str, Any]] = None) -> TargetConfig:
    """Loads defaults -> .env -> config.local.json -> runtime overrides."""
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=False)

    env_name = (os.getenv("KONN3CT_ENV") or "local").strip().lower()
    if env_name not in PRESETS:
        env_name = "custom"
    preset = PRESETS[env_name]

    merged: Dict[str, Any] = {
        "env": env_name,
        "frontend_url": os.getenv("KONN3CT_FRONTEND_URL") or preset["frontend_url"],
        "api_url": os.getenv("KONN3CT_API_URL") or preset["api_url"],
        "signal_domain": os.getenv("KONN3CT_SIGNAL_DOMAIN") or preset["signal_domain"],
        "room": os.getenv("KONN3CT_DEFAULT_ROOM") or "playwright-dev-test",
        "external_api_key": os.getenv("QA_EDGE_EXTERNAL_API_KEY") or "",
        "headed": _parse_bool(os.getenv("HEADED"), False),
        "timeout_ms": int(os.getenv("TEST_TIMEOUT_MS") or 45000),
        "executed_by": os.getenv("EXECUTED_BY") or "Local Developer",
        "commit_sha": os.getenv("COMMIT_SHA") or "",
        "deploy_ref": os.getenv("DEPLOY_REF") or "",
        "enable_linux_netem": _parse_bool(os.getenv("ENABLE_LINUX_NETEM"), True),
        "anp_profiles": get_default_anp_copy(),
    }

    # Optional fields that a user may explicitly clear to "" in config.local.json without falling back to .env
    optional_clearable = {"commit_sha", "deploy_ref"}
    local_data = _read_local_json()
    for k, v in local_data.items():
        if k == "anp_profiles" and isinstance(v, dict):
            base_anp = get_default_anp_copy()
            for pk, pv in v.items():
                if isinstance(pv, dict):
                    base_anp[pk] = {**base_anp.get(pk, {}), **pv}
            merged["anp_profiles"] = base_anp
        elif v is not None and (v != "" or k in optional_clearable):
            merged[k] = v

    if overrides:
        clean_ovr = {k: v for k, v in overrides.items() if v is not None}
        ovr_env = clean_ovr.get("env")
        if ovr_env and str(ovr_env).lower() in PRESETS:
            ovr_env_l = str(ovr_env).lower()
            merged["env"] = ovr_env_l
            # Apply preset defaults when switching env unless explicit URLs were also overridden
            if "frontend_url" not in clean_ovr:
                merged["frontend_url"] = PRESETS[ovr_env_l]["frontend_url"]
            if "api_url" not in clean_ovr:
                merged["api_url"] = PRESETS[ovr_env_l]["api_url"]
            if "signal_domain" not in clean_ovr:
                merged["signal_domain"] = PRESETS[ovr_env_l]["signal_domain"]
        for k, v in clean_ovr.items():
            if k == "external_api_key" and v == "":
                continue
            if k == "anp_profiles" and isinstance(v, dict):
                base_anp = get_default_anp_copy()
                for pk, pv in v.items():
                    if isinstance(pv, dict):
                        base_anp[pk] = {**base_anp.get(pk, {}), **pv}
                merged["anp_profiles"] = base_anp
                continue
            merged[k] = v

        # Keep signal_domain aligned with api_url if api_url was explicitly changed without signal_domain
        if "api_url" in clean_ovr and "signal_domain" not in clean_ovr:
            merged["signal_domain"] = derive_signal_domain(merged["api_url"])

    cfg = TargetConfig(
        env=str(merged.get("env", "local")),
        frontend_url=str(merged.get("frontend_url", PRESETS["local"]["frontend_url"])),
        api_url=str(merged.get("api_url", PRESETS["local"]["api_url"])),
        signal_domain=str(merged.get("signal_domain", PRESETS["local"]["signal_domain"])),
        room=str(merged.get("room", "dev-local-test")),
        external_api_key=str(merged.get("external_api_key", "")),
        headed=_parse_bool(merged.get("headed"), False),
        timeout_ms=int(merged.get("timeout_ms", 45000)),
        executed_by=str(merged.get("executed_by", "Local Developer")),
        commit_sha=str(merged.get("commit_sha", "")),
        deploy_ref=str(merged.get("deploy_ref", "")),
        enable_linux_netem=_parse_bool(merged.get("enable_linux_netem"), True),
        anp_profiles=merged.get("anp_profiles") or get_default_anp_copy(),
    )
    return cfg.validate()


def save_local_config(data: Dict[str, Any]) -> TargetConfig:
    """Validates and persists editable developer settings to gitignored config.local.json."""
    existing = _read_local_json()
    allowed_fields = {
        "env",
        "frontend_url",
        "api_url",
        "signal_domain",
        "room",
        "external_api_key",
        "headed",
        "timeout_ms",
        "executed_by",
        "commit_sha",
        "deploy_ref",
        "enable_linux_netem",
        "anp_profiles",
    }
    updates = {k: v for k, v in data.items() if k in allowed_fields and v is not None}

    if data.get("reset_anp_profiles"):
        existing.pop("anp_profiles", None)
        updates["anp_profiles"] = get_default_anp_copy()

    if "api_url" in updates and "signal_domain" not in updates:
        updates["signal_domain"] = derive_signal_domain(str(updates["api_url"]))

    # Preserve existing key unless user explicitly supplies a non-empty new key or clear_api_key flag
    if data.get("clear_api_key"):
        existing.pop("external_api_key", None)
        updates.pop("external_api_key", None)
    elif updates.get("external_api_key", "") == "":
        updates.pop("external_api_key", None)

    merged = {**existing, **updates}
    # Validate before writing to disk
    cfg = load_config(merged)
    LOCAL_CONFIG_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return cfg
