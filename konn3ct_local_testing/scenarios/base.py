"""Base interface and shared anti-false-positive telemetry, baseline gating & recovery helpers."""

from __future__ import annotations

import asyncio
import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.browser_harness import BrowserParticipant
from core.config import TargetConfig
from core.media_verifier import (
    build_attribution_diagnostics,
    classify_media_failure,
    format_diag_summary,
)
from core.release_gate import normalize_failure_class, normalize_status
from core.resource_monitor import capture_host_resources
from core.root_cause import localize_root_cause

LogCallback = Callable[[str], None]


def make_check(
    check_id: str,
    name: str,
    status: str,
    detail: str = "",
    *,
    rtc_ids: Optional[List[str]] = None,
    failure_class: Optional[str] = None,
    recovery_s: Optional[float] = None,
    expected: str = "",
    actual: str = "",
    diagnostics: Optional[Dict[str, Any]] = None,
    execution_scope: str = "independent",
    suspected_component: Optional[str] = None,
    confidence: Optional[str] = None,
    recommended_owner: Optional[str] = None,
    originating_defect_id: Optional[str] = None,
    is_dependent_failure: bool = False,
    root_cause: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    st_norm = normalize_status(status)
    fc = normalize_failure_class(failure_class, st_norm)
    rc = root_cause
    if rc is None and isinstance(diagnostics, dict) and st_norm not in ("PASS", "QUICK_SMOKE_PASS", "NOT_APPLICABLE"):
        rc = localize_root_cause(
            sender_diag=diagnostics.get("sender"),
            receiver_diag=diagnostics.get("receiver"),
            sfu_diag=diagnostics.get("media_server"),
            network_diag=diagnostics.get("network"),
        )
    ev_comp = (diagnostics or {}).get("evidence_completeness_pct") if isinstance(diagnostics, dict) else None
    return {
        "id": check_id,
        "rtc_ids": list(rtc_ids or []),
        "name": name,
        "status": status,
        "verdict": st_norm,
        "failure_class": fc,
        "suspected_component": suspected_component or ((rc or {}).get("suspected_component") if rc else ("NONE" if st_norm in ("PASS", "QUICK_SMOKE_PASS") else "UNATTRIBUTED")),
        "confidence": confidence or ((rc or {}).get("confidence") if rc else ("HIGH" if st_norm in ("PASS", "QUICK_SMOKE_PASS") else "LOW")),
        "evidence_completeness": ev_comp if ev_comp is not None else "UNAVAILABLE",
        "recommended_owner": recommended_owner or ((rc or {}).get("recommended_owner") if rc else None),
        "originating_defect_id": originating_defect_id,
        "is_dependent_failure": bool(is_dependent_failure),
        "execution_scope": execution_scope,
        "recovery_s": round(float(recovery_s), 2) if isinstance(recovery_s, (int, float)) else None,
        "expected": expected,
        "actual": actual,
        "detail": detail,
        "diagnostics": diagnostics,
        "root_cause": rc,
    }


def make_blocked_dependent_check(
    check_id: str,
    name: str,
    baseline_check: Dict[str, Any],
    *,
    rtc_ids: Optional[List[str]] = None,
    execution_scope: str = "independent",
) -> Dict[str, Any]:
    """Marks a dependent check BLOCKED (BLOCKED_DEPENDENCY) when baseline failed (prevents false cascade)."""
    base_id = baseline_check.get("id", "BASELINE")
    base_fc = baseline_check.get("failure_class", "APP_DEFECT")
    return make_check(
        check_id,
        name,
        "BLOCKED",
        f"Blocked by unhealthy baseline `{base_id}` (status={baseline_check.get('status')}, class={base_fc}).",
        rtc_ids=rtc_ids,
        failure_class="BLOCKED_DEPENDENCY",
        execution_scope=execution_scope,
        originating_defect_id=base_id,
        is_dependent_failure=True,
        suspected_component=baseline_check.get("suspected_component"),
        recommended_owner=baseline_check.get("recommended_owner"),
    )


def block_dependent_checks(
    specs: List[Tuple[str, str, List[str]]],
    baseline_check: Dict[str, Any],
    *,
    execution_scope: str = "independent",
) -> List[Dict[str, Any]]:
    """Batch-builds BLOCKED_DEPENDENCY checks linked to a single originating baseline failure."""
    return [
        make_blocked_dependent_check(cid, cname, baseline_check, rtc_ids=rids, execution_scope=execution_scope)
        for cid, cname, rids in specs
    ]


def resolve_isolated_room(
    config: TargetConfig,
    options: Dict[str, Any],
    prefix: str,
) -> Tuple[str, str]:
    """Resolves room slug and records isolation mode (unique per run on local or when requested)."""
    explicit = (options.get("room") or "").strip()
    force_unique = bool(options.get("unique_room_per_run", False))
    run_tag = uuid.uuid4().hex[:6]
    if config.env == "local" and (explicit in ("", "dev-local-test", "playwright-dev-test") or force_unique):
        return f"playwright-{prefix}-{run_tag}", "isolated_unique_room"
    if force_unique:
        sha = (config.commit_sha or "nosh").strip()[:7]
        return f"hf-{prefix}-{sha}-{run_tag}", "isolated_unique_room"
    room = explicit or config.room or f"playwright-{prefix}-{run_tag}"
    return room, "configured_shared_room"


def aggregate_repetition_flakiness(checks: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Detects checks that flipped PASS <-> FAIL across R1-, R2-, ... repetitions."""
    by_base: Dict[str, List[str]] = {}
    for c in checks:
        cid = str(c.get("id") or "")
        if cid.startswith("R") and "-" in cid:
            pfx, base = cid.split("-", 1)
            if pfx[1:].isdigit():
                st = normalize_status(c.get("status", ""))
                by_base.setdefault(base, []).append(st)

    flaky_notes = []
    for base, sts in sorted(by_base.items()):
        has_pass = any(s in ("PASS", "QUICK_SMOKE_PASS") for s in sts)
        has_fail = any(s in ("FAIL", "INCONCLUSIVE") for s in sts)
        if has_pass and has_fail:
            p_cnt = sum(1 for s in sts if s in ("PASS", "QUICK_SMOKE_PASS"))
            f_cnt = sum(1 for s in sts if s in ("FAIL", "INCONCLUSIVE"))
            flaky_notes.append(f"{base}({p_cnt}P/{f_cnt}F)")

    if not flaky_notes:
        return None
    return make_check(
        "FLAKY-SUMMARY",
        "Cross-Repetition Repeatability Check",
        "FLAKY",
        f"Inconsistent outcomes across repetitions: {', '.join(flaky_notes)}",
        failure_class="FLAKY",
        execution_scope="stateful",
    )


async def measure_audio_window(
    sender: BrowserParticipant,
    receiver: BrowserParticipant,
    wait_s: float = 3.0,
) -> Tuple[int, int, Dict[str, Any], Dict[str, Any]]:
    """Samples audio RTP counters before and after wait_s to compute real packet deltas."""
    s_before = await sender.collect_telemetry()
    r_before = await receiver.collect_telemetry()
    await asyncio.sleep(wait_s)
    s_after = await sender.collect_telemetry()
    r_after = await receiver.collect_telemetry()

    sender_delta = int(s_after["outbound_audio_packets"]) - int(s_before["outbound_audio_packets"])
    receiver_delta = int(r_after["inbound_audio_packets"]) - int(r_before["inbound_audio_packets"])
    return sender_delta, receiver_delta, s_after, r_after


def _max_video_current_time(tel: Dict[str, Any]) -> float:
    """Returns max currentTime across REMOTE active <video> elements (excludes local self-preview)."""
    vids = tel.get("video_elements") or []
    remote_active = [
        float(v.get("currentTime") or 0.0)
        for v in vids
        if (not v.get("isLocal", False)) and (v.get("hasSrcObject") or v.get("videoWidth", 0) > 0)
    ]
    return max(remote_active) if remote_active else 0.0


async def measure_media_window(
    sender: BrowserParticipant,
    receiver: BrowserParticipant,
    wait_s: float = 3.0,
) -> Dict[str, Any]:
    """Samples audio, video, encoder, decoder, and WebRTC media-path RTT/loss deltas over wait_s."""
    s_before = await sender.collect_telemetry()
    r_before = await receiver.collect_telemetry()
    await asyncio.sleep(wait_s)
    s_after = await sender.collect_telemetry()
    r_after = await receiver.collect_telemetry()

    return {
        "tx_audio_delta": int(s_after["outbound_audio_packets"]) - int(s_before["outbound_audio_packets"]),
        "rx_audio_delta": int(r_after["inbound_audio_packets"]) - int(r_before["inbound_audio_packets"]),
        "tx_video_delta": int(s_after["outbound_video_packets"]) - int(s_before["outbound_video_packets"]),
        "rx_video_delta": int(r_after["inbound_video_packets"]) - int(r_before["inbound_video_packets"]),
        "frames_encoded_delta": int(s_after.get("frames_encoded") or 0) - int(s_before.get("frames_encoded") or 0),
        "frames_received_delta": int(r_after.get("frames_received") or 0) - int(r_before.get("frames_received") or 0),
        "frames_decoded_delta": int(r_after["frames_decoded"]) - int(r_before["frames_decoded"]),
        "frames_dropped_delta": int(r_after.get("frames_dropped") or 0) - int(r_before.get("frames_dropped") or 0),
        "inbound_video_lost_delta": int(r_after.get("inbound_video_packets_lost") or 0) - int(r_before.get("inbound_video_packets_lost") or 0),
        "video_time_delta": _max_video_current_time(r_after) - _max_video_current_time(r_before),
        "inbound_pli_delta": int(r_after["inbound_pli_count"]) - int(r_before["inbound_pli_count"]),
        "outbound_pli_delta": int(s_after["outbound_pli_count"]) - int(s_before["outbound_pli_count"]),
        "media_rtt_ms": r_after.get("media_rtt_ms") if r_after.get("media_rtt_ms") is not None else s_after.get("media_rtt_ms"),
        "inbound_video_jitter_ms": r_after.get("inbound_video_jitter_ms"),
        "rx_width": int(r_after.get("frame_width") or 0),
        "rx_height": int(r_after.get("frame_height") or 0),
        "sender": s_after,
        "receiver": r_after,
    }


async def verify_pair_media(
    sender: BrowserParticipant,
    receiver: BrowserParticipant,
    *,
    wait_s: float = 2.5,
    check_video: bool = True,
    check_audio: bool = True,
    intentionally_video_off: bool = False,
    policy_suppressed_video: bool = False,
    intentionally_muted: bool = False,
    static_scene_allowed: bool = False,
    sfu_metrics: Optional[Dict[str, Any]] = None,
    net_probe: Optional[Dict[str, Any]] = None,
    require_net_probe: bool = False,
    host_resources: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Runs RTP delta + rendered pixel/rVFC + Web Audio FFT + full CTO §7 attribution diagnostics."""
    m = await measure_media_window(sender, receiver, wait_s=wait_s)
    s_prof = sender.media_profile or {}
    expected_rgb = tuple(s_prof["rgb"]) if s_prof.get("rgb") else None
    expected_freq = float(s_prof["freq_hz"]) if s_prof.get("freq_hz") else None

    vid_verdict = {"status": "SKIPPED", "failure_reason": None, "measurements": {}}
    if check_video:
        vid_verdict = await receiver.verify_remote_video(
            expected_sender_name=sender.name,
            expected_rgb=expected_rgb,
            sample_s=min(1.6, wait_s),
            frames_decoded_delta=m["frames_decoded_delta"],
            rx_video_packets_delta=m["rx_video_delta"],
            intentionally_off=intentionally_video_off,
            policy_suppressed=policy_suppressed_video,
            static_scene_allowed=static_scene_allowed,
        )

    aud_verdict = {"status": "SKIPPED", "classification": "Skipped", "measurements": {}}
    if check_audio:
        aud_verdict = await receiver.verify_remote_audio(
            tx_audio_delta=m["tx_audio_delta"],
            rx_audio_delta=m["rx_audio_delta"],
            sender_telemetry=m["sender"],
            receiver_telemetry=m["receiver"],
            expected_freq_hz=expected_freq,
            sample_s=1.2,
            intentionally_muted=intentionally_muted,
        )

    vid_ok = (not check_video) or vid_verdict["status"] in ("PASS", "INTENTIONALLY_OFF", "POLICY_SUPPRESSED")
    aud_ok = (not check_audio) or aud_verdict["status"] in ("PASS", "INTENTIONALLY_MUTED")
    cam_meta = {
        "camera_requested": getattr(sender, "camera_requested", None),
        "camera_click_succeeded": getattr(sender, "camera_click_succeeded", None),
        "camera_already_on": getattr(sender, "camera_already_on", None),
    }
    diagnostics = build_attribution_diagnostics(
        m["sender"],
        m["receiver"],
        vid_verdict,
        aud_verdict,
        m,
        sender_camera_meta=cam_meta,
        sfu_metrics=sfu_metrics,
        net_probe=net_probe,
        host_resources=host_resources,
    )
    attr_status, failure_class = classify_media_failure(
        diagnostics,
        vid_verdict,
        aud_verdict,
        net_probe=net_probe,
        require_net_probe=require_net_probe,
        host_resources=host_resources,
        check_video=check_video,
        check_audio=check_audio,
    )
    return {
        "ok": vid_ok and aud_ok,
        "video": vid_verdict,
        "audio": aud_verdict,
        "metrics": m,
        "diagnostics": diagnostics,
        "diag_summary": format_diag_summary(diagnostics),
        "attributed_status": attr_status,
        "failure_class": failure_class,
    }


async def establish_healthy_baseline(
    sender: BrowserParticipant,
    receiver: BrowserParticipant,
    *,
    check_id: str = "BASELINE",
    name: str = "Healthy Media Baseline Gate",
    log_cb: LogCallback,
    report_dir: Path,
    timeout_s: float = 12.0,
    poll_wait_s: float = 2.2,
    require_video: bool = True,
    require_audio: bool = True,
    rtc_ids: Optional[List[str]] = None,
    sfu_metrics: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Dict[str, Any], Dict[str, Any]]:
    """Mandatory QA-01 pre-test gate: verifies clean network link + healthy moving video & audio.

    Does NOT toggle/retry cameras to hide defects — waits boundedly for initial handshake only.
    Returns (ok, baseline_check_dict, last_verify_result).
    """
    host_res = capture_host_resources()
    # 1. Verify clean network before touching media baseline
    for label, peer in (("sender", sender), ("receiver", receiver)):
        if peer.shaper is not None and peer.shaper.use_netem:
            clean = await peer.shaper.verify_clean_link()
            if not clean.get("clean"):
                await sender.screenshot(report_dir / "screenshots" / f"{check_id.lower()}_sender.png")
                await receiver.screenshot(report_dir / "screenshots" / f"{check_id.lower()}_receiver.png")
                chk = make_check(
                    check_id,
                    name,
                    "FAIL",
                    f"Dirty {label} link before test: {clean.get('reason')}",
                    rtc_ids=rtc_ids or ["RTC-001", "RTC-016"],
                    failure_class="NETWORK_SIMULATION_ERROR",
                    diagnostics={"network": {"clean_check": clean}, "host_resources": host_res},
                )
                log_cb(f"[Baseline] {check_id} -> FAIL (NETWORK_SIMULATION_ERROR): {chk['detail']}")
                return False, chk, {"ok": False, "failure_class": "NETWORK_SIMULATION_ERROR", "clean": clean}

    start = time.monotonic()
    deadline = start + timeout_s
    last_res: Dict[str, Any] = {}
    while True:
        last_res = await verify_pair_media(
            sender,
            receiver,
            wait_s=poll_wait_s,
            check_video=require_video,
            check_audio=require_audio,
            sfu_metrics=sfu_metrics,
            host_resources=host_res,
        )
        if last_res["ok"]:
            elapsed = round(time.monotonic() - start, 2)
            det = (
                f"vid={last_res['video']['status']}(mad={last_res['video']['measurements'].get('frameMad')}, "
                f"rgb={last_res['video']['measurements'].get('avgRgb')}) "
                f"aud={last_res['audio']['classification']} | {last_res['diag_summary']}"
            )
            chk = make_check(
                check_id,
                name,
                "PASS",
                det,
                rtc_ids=rtc_ids or ["RTC-001", "RTC-016"],
                failure_class="NONE",
                recovery_s=elapsed,
                diagnostics=last_res["diagnostics"],
            )
            log_cb(f"[Baseline] {check_id} -> PASS ({elapsed}s): {det}")
            return True, chk, last_res
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(1.0)

    # Baseline failed — capture BOTH sender & receiver screenshots for indisputable attribution
    await sender.screenshot(report_dir / "screenshots" / f"{check_id.lower()}_sender.png")
    await receiver.screenshot(report_dir / "screenshots" / f"{check_id.lower()}_receiver.png")
    elapsed = round(time.monotonic() - start, 2)
    attr_status = last_res.get("attributed_status", "FAIL")
    fc = last_res.get("failure_class", "APP_DEFECT")
    det = (
        f"vid={last_res['video']['status']}({last_res['video']['failure_reason']}) "
        f"aud={last_res['audio']['classification']} | {last_res['diag_summary']}"
    )
    chk = make_check(
        check_id,
        name,
        attr_status,
        det,
        rtc_ids=rtc_ids or ["RTC-001", "RTC-016"],
        failure_class=fc,
        recovery_s=elapsed,
        diagnostics=last_res.get("diagnostics"),
    )
    log_cb(f"[Baseline] {check_id} -> {attr_status} ({fc}): {det}")
    return False, chk, last_res


async def wait_for_media_recovery(
    sender: BrowserParticipant,
    receiver: BrowserParticipant,
    *,
    timeout_s: float = 25.0,
    check_video: bool = True,
    check_audio: bool = True,
    poll_window_s: float = 1.8,
) -> Dict[str, Any]:
    """Polls until actual rendered remote video & audio signal recover, returning elapsed recovery_s."""
    start = time.monotonic()
    deadline = start + timeout_s
    last_res: Dict[str, Any] = {}
    while True:
        res = await verify_pair_media(
            sender,
            receiver,
            wait_s=poll_window_s,
            check_video=check_video,
            check_audio=check_audio,
        )
        last_res = res
        elapsed = time.monotonic() - start
        if res["ok"]:
            return {**res, "recovered": True, "recovery_s": round(elapsed, 2)}
        if time.monotonic() >= deadline:
            return {**res, "recovered": False, "recovery_s": round(elapsed, 2)}
        await asyncio.sleep(1.0)


def parse_outage_durations(options: Dict[str, Any], default: List[int]) -> List[int]:
    raw = options.get("outage_durations")
    if isinstance(raw, list) and raw:
        vals = []
        for x in raw:
            try:
                v = int(float(x))
                if v > 0:
                    vals.append(v)
            except Exception:
                pass
        return vals or default
    if isinstance(raw, str) and raw.strip():
        vals = []
        for tok in raw.split(","):
            try:
                v = int(float(tok.strip()))
                if v > 0:
                    vals.append(v)
            except Exception:
                pass
        return vals or default
    return default


class BaseScenario(ABC):
    id: str = ""
    name: str = ""
    category: str = "browser"  # "browser" | "bots" | "manual" | "self_test"
    description: str = ""
    default_options: Dict[str, Any] = {}

    @abstractmethod
    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        """Executes the scenario and returns a structured report dictionary."""
