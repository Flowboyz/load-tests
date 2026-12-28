"""Base interface and shared anti-false-positive telemetry & recovery helpers."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.browser_harness import BrowserParticipant
from core.config import TargetConfig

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
) -> Dict[str, Any]:
    st = str(status).upper()
    if failure_class is None:
        if st in ("PASS", "QUICK_SMOKE_PASS"):
            failure_class = "NONE"
        elif "PENDING HUMAN" in st:
            failure_class = "PENDING_HUMAN"
        elif "BLOCKED" in st:
            failure_class = "BLOCKED_REQUIREMENT"
        else:
            failure_class = "APP_DEFECT"
    return {
        "id": check_id,
        "rtc_ids": list(rtc_ids or []),
        "name": name,
        "status": status,
        "failure_class": failure_class,
        "recovery_s": round(float(recovery_s), 2) if isinstance(recovery_s, (int, float)) else None,
        "expected": expected,
        "actual": actual,
        "detail": detail,
    }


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
    """Samples both audio and video RTP/DOM metrics over wait_s (remote-only video currentTime)."""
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
        "frames_decoded_delta": int(r_after["frames_decoded"]) - int(r_before["frames_decoded"]),
        "video_time_delta": _max_video_current_time(r_after) - _max_video_current_time(r_before),
        "inbound_pli_delta": int(r_after["inbound_pli_count"]) - int(r_before["inbound_pli_count"]),
        "outbound_pli_delta": int(s_after["outbound_pli_count"]) - int(s_before["outbound_pli_count"]),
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
) -> Dict[str, Any]:
    """Runs combined RTP delta + rendered video pixel/rVFC + Web Audio FFT verification for sender -> receiver."""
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
    return {
        "ok": vid_ok and aud_ok,
        "video": vid_verdict,
        "audio": aud_verdict,
        "metrics": m,
    }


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
    category: str = "browser"  # "browser" | "bots" | "manual"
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
