"""SFU Room Metrics API client with KV12-11 redaction."""

from __future__ import annotations

from typing import Any, Dict

import aiohttp

from core.config import TargetConfig
from core.redactor import redact_obj, redact_text


async def fetch_sfu_metrics(config: TargetConfig, room_id: str, timeout_s: float = 10.0) -> Dict[str, Any]:
    """Queries /api/external/v1/meetings/<roomId>/metrics and /metrics/history using x-api-key."""
    api_key = (config.external_api_key or "").strip()
    if not api_key:
        return {
            "status": "skipped_no_api_key",
            "note": "QA_EDGE_EXTERNAL_API_KEY not configured; SFU API query skipped.",
            "metrics": None,
            "history": None,
        }

    headers = {"x-api-key": api_key}
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    result: Dict[str, Any] = {"status": "ok", "metrics": None, "history": None}

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for key, suffix in (("metrics", "metrics"), ("history", "metrics/history")):
            url = f"{config.api_url}/api/external/v1/meetings/{room_id}/{suffix}"
            try:
                async with session.get(url, headers=headers) as resp:
                    if resp.status in (401, 403):
                        return {
                            "status": "auth_error",
                            "http_status": resp.status,
                            "note": (
                                f"SFU metrics endpoint returned HTTP {resp.status}. "
                                "Check QA_EDGE_EXTERNAL_API_KEY (never log raw keys)."
                            ),
                            "metrics": None,
                            "history": None,
                        }
                    text = await resp.text()
                    try:
                        import json

                        payload = json.loads(text)
                    except Exception:
                        payload = {"raw": text[:500]}
                    result[key] = redact_obj(payload, extra_secrets=[api_key])
                    if resp.status != 200:
                        result["status"] = f"http_{resp.status}"
            except Exception as exc:
                result["status"] = "error"
                result[f"{key}_error"] = redact_text(str(exc), extra_secrets=[api_key])

    return result
