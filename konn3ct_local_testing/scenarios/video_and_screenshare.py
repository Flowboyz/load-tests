"""Upgraded Video & Screen Share Rendering Verification (real pixels, source match, no WARN->PASS)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback, make_check, verify_pair_media, wait_for_media_recovery


class VideoAndScreenShareScenario(BaseScenario):
    id = "video_and_screenshare"
    name = "Video & Screen Share Rendering Verification"
    category = "browser"
    description = (
        "Joins two Chromium tabs with distinct synthetic Y4M/WAV media, verifies moving non-black "
        "remote camera pixels + audio signal, verifies remote screen-share track rendering, and "
        "verifies clean camera restoration after stopping share."
    )
    default_options = {"quick_mode": False}

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        health = await preflight_check(config)
        if not health["ok"]:
            err = "; ".join(health["errors"]) or "Preflight failed"
            return {
                "status": "BLOCKED",
                "room_id": config.room,
                "checks": [make_check("VID-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        room_id = options.get("room") or config.room or f"playwright-vid-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-vid-{uuid.uuid4().hex[:6]}"
        wait_s = 2.0 if options.get("quick_mode") else 3.5
        run_tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []

        async with BrowserHarness(config) as harness:
            p1 = await harness.create_participant(f"Video Sender {run_tag}", media_profile_index=0)
            p2 = await harness.create_participant(f"Video Viewer {run_tag}", media_profile_index=1)
            await p1.join_room(room_id)
            await p2.join_room(room_id)
            await p1.set_muted(False)
            await p2.set_muted(False)
            await p1.set_camera(True)
            await p2.set_camera(True)
            await asyncio.sleep(2.5)

            # 1. Two-way moving video & audio signal
            fwd = await verify_pair_media(p1, p2, wait_s=wait_s)
            checks.append(make_check(
                "VID-01", "Remote Camera Rendering & Audio Signal",
                "PASS" if fwd["ok"] else "FAIL",
                f"vid={fwd['video']['status']}({fwd['video']['failure_reason']}, mad={fwd['video']['measurements'].get('frameMad')}, rgb={fwd['video']['measurements'].get('avgRgb')}) aud={fwd['audio']['classification']}",
                rtc_ids=["RTC-001", "RTC-016"],
            ))
            await p2.screenshot(report_dir / "screenshots" / "video_baseline.png")

            # 2. Screen share start -> remote rendering check -> stop -> camera restoration
            started = await p1.start_screen_share()
            await asyncio.sleep(2.5)
            await p2.screenshot(report_dir / "screenshots" / "viewer_during_screenshare.png")
            ss_vid = await p2.verify_remote_video(expected_sender_name=None, sample_s=1.5, static_scene_allowed=True)
            stopped = await p1.stop_screen_share()
            post_cam = await wait_for_media_recovery(p1, p2, timeout_s=20.0, check_audio=False)
            ss_ok = started and stopped and ss_vid["status"] == "PASS" and post_cam["recovered"]
            checks.append(make_check(
                "VID-02", "Screen Share Start, Remote Render & Return to Camera",
                "PASS" if ss_ok else "FAIL",
                f"started={started}, stopped={stopped}, remoteShare={ss_vid['status']}({ss_vid['failure_reason']}), postStopCam={post_cam['video']['status']}(mad={post_cam['video']['measurements'].get('frameMad')})",
                rtc_ids=["RTC-079"], recovery_s=post_cam["recovery_s"],
            ))
            log_cb(f"[Video/ScreenShare] started={started} stopped={stopped} share={ss_vid['status']} postCam={post_cam['video']['status']}")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "checks": checks,
            "summary": f"Video & Screen Share verification completed in `{room_id}`.",
        }
