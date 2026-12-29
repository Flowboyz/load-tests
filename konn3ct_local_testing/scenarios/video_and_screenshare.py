"""Upgraded Video & Screen Share Rendering Verification (QA-01 baseline, QA-02 full diagnostics)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    establish_healthy_baseline,
    make_check,
    resolve_isolated_room,
    wait_for_media_recovery,
)


class VideoAndScreenShareScenario(BaseScenario):
    id = "video_and_screenshare"
    name = "Video & Screen Share Rendering Verification"
    category = "browser"
    description = (
        "Joins two Chromium tabs with distinct synthetic Y4M/WAV media, establishes a fully attributed "
        "moving-video + audio baseline (sender/SFU/receiver telemetry), verifies remote screen-share "
        "rendering, and verifies clean camera restoration after stopping share."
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
                "checks": [make_check("VID-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRASTRUCTURE_ERROR")],
                "summary": err,
            }

        room_id, iso_mode = resolve_isolated_room(config, options, "vid")
        wait_s = 2.0 if options.get("quick_mode") else 3.0
        run_tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        browser_version = "unknown"

        async with BrowserHarness(config) as harness:
            browser_version = harness.browser_version
            p1 = await harness.create_participant(f"Video Sender {run_tag}", media_profile_index=0)
            p2 = await harness.create_participant(f"Video Viewer {run_tag}", media_profile_index=1)
            await p1.join_room(room_id)
            await p2.join_room(room_id)
            await p1.set_muted(False)
            await p2.set_muted(False)
            await p1.set_camera(True)
            await p2.set_camera(True)
            await asyncio.sleep(2.5)
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            # 1. Baseline remote camera + audio with full QA-02 attribution
            base_ok, base_chk, _ = await establish_healthy_baseline(
                p1,
                p2,
                check_id="VID-01",
                name="Remote Camera Rendering & Audio Signal",
                log_cb=log_cb,
                report_dir=report_dir,
                timeout_s=12.0,
                poll_wait_s=wait_s,
                rtc_ids=["RTC-001", "RTC-016"],
                sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)
            await p2.screenshot(report_dir / "screenshots" / "video_baseline.png")

            # 2. Screen share start -> remote rendering check -> stop -> camera restoration
            started = await p1.start_screen_share()
            await asyncio.sleep(2.5)
            await p2.screenshot(report_dir / "screenshots" / "viewer_during_screenshare.png")
            ss_vid = await p2.verify_remote_video(expected_sender_name=None, sample_s=1.5, static_scene_allowed=True)
            stopped = await p1.stop_screen_share()

            if base_ok:
                post_cam = await wait_for_media_recovery(p1, p2, timeout_s=20.0, check_audio=False)
                ss_ok = started and stopped and ss_vid["status"] == "PASS" and post_cam["recovered"]
                ss_status = "PASS" if ss_ok else post_cam.get("attributed_status", "FAIL")
                ss_fc = "NONE" if ss_ok else (post_cam.get("failure_class") if not post_cam["recovered"] else "APP_DEFECT")
                det = (
                    f"started={started}, stopped={stopped}, remoteShare={ss_vid['status']}({ss_vid['failure_reason']}), "
                    f"postStopCam={post_cam['video']['status']}(mad={post_cam['video']['measurements'].get('frameMad')}) | "
                    f"{post_cam.get('diag_summary', '')}"
                )
                checks.append(make_check(
                    "VID-02",
                    "Screen Share Start, Remote Render & Return to Camera",
                    ss_status,
                    det,
                    rtc_ids=["RTC-079"],
                    failure_class=ss_fc,
                    recovery_s=post_cam["recovery_s"],
                    diagnostics=post_cam.get("diagnostics"),
                ))
            else:
                # Do NOT double-count an already-broken camera baseline as a post-stop camera defect
                if started and stopped and ss_vid["status"] == "PASS":
                    st, fc = "BLOCKED", "BLOCKED_DEPENDENCY"
                    det = (
                        f"started={started}, stopped={stopped}, remoteShare=PASS — "
                        f"postStopCam BLOCKED by unhealthy VID-01 baseline ({base_chk['failure_class']})."
                    )
                else:
                    st, fc = "FAIL", "APP_DEFECT"
                    det = (
                        f"started={started}, stopped={stopped}, remoteShare={ss_vid['status']}({ss_vid['failure_reason']}) — "
                        f"postStopCam skipped due to failed VID-01 baseline."
                    )
                checks.append(make_check(
                    "VID-02",
                    "Screen Share Start, Remote Render & Return to Camera",
                    st,
                    det,
                    rtc_ids=["RTC-079"],
                    failure_class=fc,
                ))
            log_cb(f"[Video/ScreenShare] VID-02 -> {checks[-1]['status']} ({checks[-1]['failure_class']}): {checks[-1]['detail']}")

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"Video & Screen Share verification completed in `{room_id}`.",
        }
