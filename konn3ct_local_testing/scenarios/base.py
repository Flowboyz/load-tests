"""Base interface and shared helpers for extensible developer test scenarios."""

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
