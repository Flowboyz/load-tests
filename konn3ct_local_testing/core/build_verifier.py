"""Deployed build identity verifier (QA-12) — supports all 5 canonical statuses & drift detection."""

from __future__ import annotations

import datetime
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
    "x-frontend-build-id",
    "x-backend-build-id",
    "x-signaling-build-id",
    "x-media-server-build-id",
)
SHA_JSON_KEYS = ("commit_sha", "commitSha", "git_sha", "gitSha", "build_sha", "buildSha", "sha")
BUILD_JSON_KEYS = ("build_id", "buildId", "version", "release", "image_digest", "imageDigest")
META_SHA_RE = re.compile(
    r'<meta[^>]+name=["\'](?:build-sha|commit-sha|git-sha|app-version|build-id)["\'][^>]+content=["\']([^"\']+)["\']',
    re.I,
)


def classify_build_status(
    verified_sha: Optional[str],
    app_build_id: Optional[str],
    expected_sha: str = "",
    previous_verified_sha: Optional[str] = None,
) -> str:
    """Computes canonical QA-12 build status: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, MISMATCH, BUILD CHANGED."""
    prev = (previous_verified_sha or "").strip().lower()
    curr = (verified_sha or "").strip().lower()
    exp = (expected_sha or "").strip().lower()

    if prev and curr and not (prev.startswith(curr) or curr.startswith(prev)):
        return "BUILD CHANGED"
    if prev and not curr:
        return "BUILD CHANGED"
    if curr and exp and not (curr.startswith(exp) or exp.startswith(curr)):
        return "MISMATCH"
    if curr:
        return "VERIFIED"
    if app_build_id:
        return "PARTIALLY VERIFIED"
    return "UNVERIFIED"


async def verify_deployed_build(
    config: TargetConfig,
    timeout_s: float = 8.0,
    *,
    previous_build_info: Optional[Dict[str, Any]] = None,
    phase: str = "pre_run",
) -> Dict[str, Any]:
    """Queries target API /health, /version, and frontend headers/meta to verify deployed build identity."""
    dashboard_sha = (config.commit_sha or "").strip()
    verified_sha: Optional[str] = None
    app_build_id: Optional[str] = None
    frontend_build_id: Optional[str] = None
    backend_build_id: Optional[str] = None
    signaling_build_id: Optional[str] = None
    media_server_build_id: Optional[str] = None
    container_image_digest: Optional[str] = None
    github_pr_ref: Optional[str] = None
    deploy_ref: Optional[str] = (config.deploy_ref or "").strip() or None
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
                            elif h == "x-frontend-build-id":
                                frontend_build_id = hv.strip()
                            elif h == "x-backend-build-id":
                                backend_build_id = hv.strip()
                            elif h == "x-signaling-build-id":
                                signaling_build_id = hv.strip()
                            elif h == "x-media-server-build-id":
                                media_server_build_id = hv.strip()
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
                                frontend_build_id = frontend_build_id or data.get("frontend_build_id") or data.get("frontendBuildId")
                                backend_build_id = backend_build_id or data.get("backend_build_id") or data.get("backendBuildId")
                                signaling_build_id = signaling_build_id or data.get("signaling_build_id") or data.get("signalingBuildId")
                                media_server_build_id = media_server_build_id or data.get("media_server_build_id") or data.get("mediaServerBuildId")
                                container_image_digest = container_image_digest or data.get("image_digest") or data.get("imageDigest")
                                github_pr_ref = github_pr_ref or data.get("pr_ref") or data.get("github_pr_reference")
                                deploy_ref = deploy_ref or data.get("deployment_reference") or data.get("deployRef")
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
                        elif h == "x-frontend-build-id":
                            frontend_build_id = hv.strip()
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

    prev_sha = (previous_build_info or {}).get("verified_commit_sha")
    build_status = classify_build_status(
        verified_sha,
        app_build_id,
        expected_sha=dashboard_sha,
        previous_verified_sha=prev_sha,
    )
    verified = build_status == "VERIFIED"

    if build_status == "VERIFIED":
        note = f"Verified deployed commit SHA '{verified_sha}' from {source}."
    elif build_status == "PARTIALLY VERIFIED":
        note = f"Build ID '{app_build_id}' returned, but commit SHA is unavailable."
    elif build_status == "MISMATCH":
        note = f"Deployed SHA '{verified_sha}' ({source}) does NOT match expected '{dashboard_sha}'."
    elif build_status == "BUILD CHANGED":
        note = f"Build changed during execution: previous='{prev_sha}', current='{verified_sha or 'UNAVAILABLE'}'."
    else:
        note = (
            "Target endpoints did not expose a deployed commit SHA or build ID. "
            f"Dashboard-entered value '{dashboard_sha or 'unspecified'}' is UNVERIFIED."
        )

    return {
        "phase": phase,
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "build_status": build_status,
        "verified": verified,
        "verified_commit_sha": verified_sha,
        "application_commit_sha": verified_sha or "UNAVAILABLE",
        "app_build_id": app_build_id,
        "frontend_build_id": frontend_build_id or "UNAVAILABLE",
        "backend_build_id": backend_build_id or "UNAVAILABLE",
        "signaling_build_id": signaling_build_id or "UNAVAILABLE",
        "media_server_build_id": media_server_build_id or "UNAVAILABLE",
        "container_image_digest": container_image_digest or "UNAVAILABLE",
        "github_pr_reference": github_pr_ref or "UNAVAILABLE",
        "deployment_reference": deploy_ref or "UNAVAILABLE",
        "dashboard_reported_sha": dashboard_sha,
        "source": source,
        "note": note,
        "probes": probes,
    }
