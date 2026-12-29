"""Centralised modular telemetry collection service (QA-21..25).

Coordinates Browser/WebRTC, Mediasoup SFU API, read-only Kubernetes/DO monitoring,
Signaling/Redis consistency state, host infrastructure, and build identity.
Unavailable optional integrations explicitly report UNAVAILABLE without crashing tests.
"""

from __future__ import annotations

import asyncio
import datetime
import os
from typing import Any, Dict, Optional

import aiohttp

from core.build_verifier import verify_deployed_build
from core.config import TargetConfig
from core.redactor import redact_obj, redact_text
from core.resource_monitor import capture_host_resources
from core.sfu_metrics import fetch_sfu_metrics


async def fetch_kubernetes_metrics(timeout_s: float = 6.0) -> Dict[str, Any]:
    """Read-only Kubernetes/DO telemetry adapter (QA-24). Never mutates clusters or retrieves secrets."""
    url = (os.getenv("QA_K8S_METRICS_URL") or "").strip()
    token = (os.getenv("QA_K8S_METRICS_TOKEN") or "").strip()
    if not url:
        return {
            "status": "UNAVAILABLE",
            "source": "kubernetes_adapter",
            "reason": "QA_K8S_METRICS_URL not configured (awaiting DevOps read-only monitoring endpoint).",
            "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "freshness_s": None,
            "pods": [],
            "udp_buffer_errors": "UNAVAILABLE",
        }
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as sess:
            async with sess.get(url, headers=headers) as resp:
                if resp.status in (401, 403):
                    return {
                        "status": "auth_error",
                        "http_status": resp.status,
                        "source": "kubernetes_adapter",
                        "reason": f"Monitoring endpoint returned HTTP {resp.status}.",
                        "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        "pods": [],
                    }
                data = await resp.json(content_type=None)
                return {
                    "status": "ok" if resp.status == 200 else f"http_{resp.status}",
                    "source": "kubernetes_adapter",
                    "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
                    "freshness_s": 0.0,
                    "data": redact_obj(data, extra_secrets=[token] if token else []),
                }
    except Exception as exc:
        return {
            "status": "error",
            "source": "kubernetes_adapter",
            "reason": redact_text(str(exc), extra_secrets=[token] if token else []),
            "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "pods": [],
        }


def annotate_sfu_metrics_sources(sfu_raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Explicitly labels SFU measurements as sfu_api vs UNAVAILABLE (QA-23)."""
    raw = sfu_raw or {}
    st = raw.get("status", "UNAVAILABLE")
    is_ok = st == "ok" and isinstance(raw.get("metrics"), dict)
    return {
        "status": st,
        "source": "sfu_api" if is_ok else "UNAVAILABLE",
        "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "note": raw.get("note") or ("SFU metrics collected via external API." if is_ok else "SFU API metrics unavailable."),
        "metrics": raw.get("metrics") if is_ok else None,
        "history": raw.get("history") if is_ok else None,
    }


async def collect_execution_telemetry_bundle(
    config: TargetConfig,
    room_id: str,
    *,
    phase: str = "during",
    previous_build_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Collects non-blocking telemetry snapshot across all configured providers (QA-21)."""
    sfu_raw, k8s_raw, build_raw = await asyncio.gather(
        fetch_sfu_metrics(config, room_id),
        fetch_kubernetes_metrics(),
        verify_deployed_build(config, previous_build_info=previous_build_info, phase=phase),
        return_exceptions=True,
    )
    host_res = capture_host_resources()

    sfu_out = (
        annotate_sfu_metrics_sources(sfu_raw)
        if isinstance(sfu_raw, dict)
        else {"status": "error", "source": "UNAVAILABLE", "reason": redact_text(str(sfu_raw))}
    )
    k8s_out = (
        k8s_raw
        if isinstance(k8s_raw, dict)
        else {"status": "error", "source": "UNAVAILABLE", "reason": redact_text(str(k8s_raw))}
    )
    build_out = (
        build_raw
        if isinstance(build_raw, dict)
        else {"build_status": "UNVERIFIED", "verified": False, "note": redact_text(str(build_raw))}
    )
    return {
        "phase": phase,
        "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "sfu_metrics": sfu_out,
        "kubernetes_metrics": k8s_out,
        "build_verification": build_out,
        "host_infrastructure": host_res,
    }


async def check_telemetry_health(config: TargetConfig) -> Dict[str, Any]:
    """Returns availability & freshness status for every telemetry provider (for live dashboard QA-26)."""
    has_sfu_key = bool((config.external_api_key or "").strip())
    has_k8s_url = bool((os.getenv("QA_K8S_METRICS_URL") or "").strip())
    has_neos_url = bool((os.getenv("QA_NEOS_WEBHOOK_URL") or "").strip())
    host_res = capture_host_resources()
    build_info = await verify_deployed_build(config, timeout_s=5.0)
    return {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "providers": {
            "browser_webrtc": {"status": "available", "source": "browser_stats", "note": "RTCPeerConnection.getStats + rVFC + Web Audio FFT"},
            "host_infrastructure": {
                "status": "healthy" if host_res.get("infra_healthy") else "warning",
                "source": "local_host",
                "cpu_util_pct": host_res.get("cpu_util_pct"),
                "mem_available_mb": host_res.get("mem_available_mb"),
                "disk_free_gb": host_res.get("disk_free_gb"),
                "netns_count": host_res.get("netns_count"),
            },
            "build_identity": {
                "status": build_info.get("build_status"),
                "verified": build_info.get("verified"),
                "source": build_info.get("source"),
            },
            "sfu_external_api": {
                "status": "configured" if has_sfu_key else "UNAVAILABLE",
                "source": "sfu_api" if has_sfu_key else "UNAVAILABLE",
                "note": "QA_EDGE_EXTERNAL_API_KEY configured." if has_sfu_key else "Set QA_EDGE_EXTERNAL_API_KEY to enable server-side SFU metrics.",
            },
            "kubernetes_do": {
                "status": "configured" if has_k8s_url else "UNAVAILABLE",
                "source": "kubernetes_adapter" if has_k8s_url else "UNAVAILABLE",
                "note": "Read-only K8s endpoint configured." if has_k8s_url else "Set QA_K8S_METRICS_URL for read-only pod/UDP error metrics.",
            },
            "signaling_redis": {
                "status": "partial",
                "source": "browser_stats",
                "note": "Reads exposed client fields; pod ID & Redis timestamps report UNAVAILABLE until exposed by app.",
            },
            "neos_integration": {
                "status": "configured" if has_neos_url else "dry_run_only",
                "mode": (os.getenv("QA_NEOS_MODE") or "dry_run").strip().lower(),
                "note": "Dry-run payload preview active; live POST disabled until QA_NEOS_MODE=live & URL authorized.",
            },
        },
        "host_resources": host_res,
    }
