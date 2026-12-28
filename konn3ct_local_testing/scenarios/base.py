"""Base interface and shared telemetry helpers for extensible developer/QA scenarios."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from core.browser_harness import BrowserParticipant
from core.config import TargetConfig

LogCallback = Callable[[str], None]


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
    wait_s: float = 3.5,
) -> Dict[str, Any]:
    """Samples both audio and video RTP/DOM metrics over wait_s for ANP & HF002.4 checks."""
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


class BaseScenario(ABC):
    id: str = ""
    name: str = ""
    category: str = "browser"  # "browser" | "bots"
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
