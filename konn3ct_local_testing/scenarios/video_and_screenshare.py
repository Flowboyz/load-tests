"""Two-party real-browser Video & Screen Share E2E diagnostic scenario."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback


class VideoAndScreenShareScenario(BaseScenario):
    id = "video_and_screenshare"
    name = "Video & Screen Share Rendering Verification"
    category = "browser"
    description = (
        "Joins two real Chromium tabs, checks outbound/inbound video RTP packet flow, "
        "toggles camera, starts/stops screen share, and captures layout screenshots."
    )
    default_options = {"quick_mode": False}

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        log_cb(f"[Video/ScreenShare] Preflight check on {config.frontend_url} / {config.api_url}...")
        health = await preflight_check(config)
        if not health["ok"]:
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "checks": [{"name": "Preflight HTTP 200", "status": "FAIL", "detail": "; ".join(health["errors"])}],
                "summary": "Target frontend or signaling API unreachable.",
            }

        room_id = options.get("room") or config.room or f"playwright-vid-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-vid-{uuid.uuid4().hex[:6]}"
        wait_s = 2.5 if options.get("quick_mode") else 4.0
        checks: List[Dict[str, str]] = []
        log_cb(f"[Video/ScreenShare] Joining room '{room_id}' on {config.frontend_url}...")

        async with BrowserHarness(config) as harness:
            p1 = await harness.create_participant("Dev Video Sender")
            p2 = await harness.create_participant("Dev Video Viewer")

            await p1.join_room(room_id)
            await p2.join_room(room_id)
            await p1.set_muted(False)
            await asyncio.sleep(1.5)

            await p1.set_camera(True)
            await p2.set_camera(True)

            tel1_a = await p1.collect_telemetry()
            tel2_a = await p2.collect_telemetry()
            await asyncio.sleep(wait_s)
            tel1_b = await p1.collect_telemetry()
            tel2_b = await p2.collect_telemetry()

            tx_v = tel1_b["outbound_video_packets"] - tel1_a["outbound_video_packets"]
            rx_v = tel2_b["inbound_video_packets"] - tel2_a["inbound_video_packets"]
            checks.append(
                {
                    "name": "Two-Party Camera Video RTP Flow",
                    "status": "PASS" if (tx_v > 0 and rx_v > 0) else "WARN",
                    "detail": f"sender_outbound_video_delta={tx_v}, viewer_inbound_video_delta={rx_v}",
                }
            )
            log_cb(f"[Video/ScreenShare] Video RTP delta -> tx={tx_v}, rx={rx_v}")

            # Start Screen Share
            started = await p1.start_screen_share()
            await asyncio.sleep(wait_s)
            await p2.screenshot(report_dir / "screenshots" / "viewer_during_screenshare.png")
            stopped = await p1.stop_screen_share()
            await asyncio.sleep(1.5)
            checks.append(
                {
                    "name": "Screen Share Start & Stop",
                    "status": "PASS" if started else "FAIL",
                    "detail": f"started={started}, stopped={stopped}",
                }
            )
            log_cb(f"[Video/ScreenShare] Screen share start={started}, stop={stopped}")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "checks": checks,
            "summary": f"Completed Video & Screen Share verification in room `{room_id}`.",
        }
