"""Deployed build identity verifier — never trusts manual dashboard SHA input alone."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

import aiohttp

from core.config import TargetConfig
from core.redactor import redact_text

SHA_HEADER_CANDIDATES = (
    "x-commit-sha",
    "x-git-sha",
    "x-build-sha",
    "x-app-version",
    "x-build-id",
    "x-release-version",
)
SHA_JSON_KEYS = ("commit_sha", "commitSha", "git_sha", "gitSha", "build_sha", "buildSha", "sha")
BUILD_JSON_KEYS = ("build_id", "buildId", "version", "release", "image_digest", "imageDigest")
META_SHA_RE = re.compile(
    r'<meta[^>]+name=["\'](?:build-sha|commit-sha|git-sha|app-version|build-id)["\'][^>]+content=["\']([^"\']+)["\']',
    re.I,
)


async def verify_deployed_build(config: TargetConfig, timeout_s: float = 8.0) -> Dict[str, Any]:
    """Queries target API /health, /version, and frontend headers/meta to verify deployed build identity."""
    dashboard_sha = (config.commit_sha or "").strip()
    verified_sha: Optional[str] = None
    app_build_id: Optional[str] = None
    source = "unverified_dashboard_input"
    probes: Dict[str, Any] = {}

    timeout = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for ep_key, url in (
            ("api_health", f"{config.api_url}/health"),
            ("api_version", f"{config.api_url}/version"),
        ):
            try:
                async with session.get(url, allow_redirects=True) as resp:
                    info: Dict[str, Any] = {"status": resp.status}
                    for h in SHA_HEADER_CANDIDATES:
                        hv = resp.headers.get(h)
                        if hv:
                            info[f"header_{h}"] = hv
                            if "sha" in h and not verified_sha:
                                verified_sha = hv.strip()
                                source = f"{url} header {h}"
                            elif not app_build_id:
                                app_build_id = hv.strip()
                    if resp.status == 200:
                        raw = await resp.text()
                        try:
                            data = json.loads(raw)
                            if isinstance(data, dict):
                                for k in SHA_JSON_KEYS:
                                    if data.get(k) and not verified_sha:
                                        verified_sha = str(data[k]).strip()
                                        source = f"{url} json.{k}"
                                for k in BUILD_JSON_KEYS:
                                    if data.get(k) and not app_build_id:
                                        app_build_id = str(data[k]).strip()
                        except Exception:
                            pass
                    probes[ep_key] = info
            except Exception as exc:
                probes[ep_key] = {"error": redact_text(str(exc))}

        try:
            async with session.get(config.frontend_url, allow_redirects=True) as resp:
                fe_info: Dict[str, Any] = {"status": resp.status}
                for h in SHA_HEADER_CANDIDATES:
                    hv = resp.headers.get(h)
                    if hv:
                        fe_info[f"header_{h}"] = hv
                        if "sha" in h and not verified_sha:
                            verified_sha = hv.strip()
                            source = f"{config.frontend_url} header {h}"
                        elif not app_build_id:
                            app_build_id = hv.strip()
                if resp.status == 200 and (not verified_sha or not app_build_id):
                    html = await resp.text()
                    m = META_SHA_RE.search(html[:32768])
                    if m and not verified_sha:
                        verified_sha = m.group(1).strip()
                        source = f"{config.frontend_url} meta"
                probes["frontend"] = fe_info
        except Exception as exc:
            probes["frontend"] = {"error": redact_text(str(exc))}

    verified = bool(verified_sha)
    if verified:
        note = f"Verified deployed commit SHA '{verified_sha}' from {source}."
    else:
        note = (
            "Target endpoints did not expose a deployed commit SHA or build ID. "
            f"Dashboard-entered value '{dashboard_sha or 'unspecified'}' is UNVERIFIED."
        )

    return {
        "verified": verified,
        "verified_commit_sha": verified_sha,
        "app_build_id": app_build_id,
        "dashboard_reported_sha": dashboard_sha,
        "source": source,
        "note": note,
        "probes": probes,
    }
