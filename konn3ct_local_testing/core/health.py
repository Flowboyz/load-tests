"""Pre-flight HTTP 200 availability checks for frontend and signaling API."""

from __future__ import annotations

from typing import Any, Dict, List

import aiohttp

from core.config import TargetConfig
from core.redactor import redact_text


async def preflight_check(config: TargetConfig, timeout_s: float = 10.0) -> Dict[str, Any]:
    """Verifies frontend URL and signaling /health both return HTTP 200 without falling back."""
    config.validate()
    errors: List[str] = []
    fe_status = None
    api_status = None
    api_body: Any = None

    timeout = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # 1. Frontend check
        try:
            async with session.get(config.frontend_url, allow_redirects=True) as resp:
                fe_status = resp.status
                if resp.status != 200:
                    errors.append(f"Frontend {config.frontend_url} returned HTTP {resp.status} (expected 200)")
        except Exception as exc:
            errors.append(f"Frontend {config.frontend_url} unreachable: {redact_text(str(exc))}")

        # 2. Signaling / API /health check
        health_url = f"{config.api_url}/health"
        try:
            async with session.get(health_url, allow_redirects=True) as resp:
                api_status = resp.status
                raw = await resp.text()
                try:
                    import json

                    api_body = json.loads(raw)
                except Exception:
                    api_body = raw[:300]
                if resp.status != 200:
                    errors.append(f"Signaling API {health_url} returned HTTP {resp.status} (expected 200)")
        except Exception as exc:
            errors.append(f"Signaling API {health_url} unreachable: {redact_text(str(exc))}")

    return {
        "ok": (fe_status == 200 and api_status == 200 and not errors),
        "env": config.env,
        "frontend_url": config.frontend_url,
        "frontend_status": fe_status,
        "api_url": config.api_url,
        "health_url": f"{config.api_url}/health",
        "api_status": api_status,
        "api_body": api_body,
        "errors": errors,
    }
