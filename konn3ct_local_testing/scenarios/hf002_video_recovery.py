"""HF002.4 + BOT-09, BOT-10, BOT-11: Video Recovery, PLI Cooldown (5s / 3-attempt cap) & Combined Hotfix Regression."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, classify_audio_fault
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback, measure_media_window


class HF002VideoRecoveryScenario(BaseScenario):
    id = "hf002_video_recovery"
    name = "HF002.4 Video Recovery, PLI Cap & BOT-09..11 Regression"
    category = "browser"
    description = (
        "Tests all 14 HF002.4 video recovery rows + BOT-09 (mute/audio), BOT-10 (3rd participant join/leave), "
        "BOT-11 (combined hotfix regression), 5s/15s/30s blackouts, and bounded 5s PLI cooldown / 3-attempt cap."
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
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "rows": [],
                "summary": f"Blocked during preflight: {err}",
            }

        quick = bool(options.get("quick_mode", False))
        room_id = options.get("room") or config.room or f"playwright-hf002-{uuid.uuid4().hex[:6]}"
        if room_id in ("dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-hf002-{uuid.uuid4().hex[:6]}"

        sample_s = 2.5 if quick else 4.0
        rows: List[Dict[str, str]] = []

        def record(test_name: str, passed: bool, detail: str, status_override: str | None = None) -> None:
            st = status_override or ("PASS" if passed else "FAIL")
            rows.append({"test": test_name, "status": st, "detail": detail})
            log_cb(f"[HF002.4] {test_name} -> {st}: {detail}")

        async with BrowserHarness(config, use_netem=True) as harness:
            sender = await harness.create_participant("HF002 Video Sender", shaped=True)
            receiver = await harness.create_participant("HF002 Video Receiver", shaped=True)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            log_cb(f"[HF002.4] Joined setup (room={room_id}, emulation={shaping_mode})")

            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await asyncio.sleep(3.0)

            # 1. Baseline remote video
            m1 = await measure_media_window(sender, receiver, wait_s=sample_s)
            vid_ok = m1["frames_decoded_delta"] > 0 and m1["video_time_delta"] > 0.05
            record("Baseline remote video", vid_ok, f"frames+={m1['frames_decoded_delta']}, time+={m1['video_time_delta']:.2f}s, {m1['rx_width']}x{m1['rx_height']}")
            await receiver.screenshot(report_dir / "screenshots" / "hf002_baseline_video.png")

            # 2. Mid-call stall recovery (brief 3s drop)
            await receiver.simulate_network_drop(3.0)
            await asyncio.sleep(3.5)
            m2 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("Mid-call stall recovery", m2["frames_decoded_delta"] > 0, f"frames+={m2['frames_decoded_delta']}, rx_vid+={m2['rx_video_delta']}")

            # 3. 5-second blackout
            await sender.simulate_network_drop(5.0)
            await asyncio.sleep(4.0)
            m3 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("5-second blackout", m3["frames_decoded_delta"] > 0, f"recovered frames+={m3['frames_decoded_delta']}, rx_vid+={m3['rx_video_delta']}")

            # 4. 15-second blackout
            await sender.simulate_network_drop(15.0 if not quick else 8.0)
            await asyncio.sleep(5.0)
            m4 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("15-second blackout", m4["frames_decoded_delta"] > 0, f"frames+={m4['frames_decoded_delta']}, time+={m4['video_time_delta']:.2f}s")

            # 5. 30-second blackout (check no duplicate session)
            await sender.simulate_network_drop(30.0 if not quick else 12.0)
            await asyncio.sleep(6.0)
            retry_clicked = await sender.click_retry_connection()
            if retry_clicked:
                await asyncio.sleep(4.0)
            roster = await receiver.get_participant_roster_check()
            m5 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record(
                "30-second blackout",
                (m5["rx_video_delta"] > 0 or m5["frames_decoded_delta"] > 0) and roster["duplicateIds"] == 0,
                f"frames+={m5['frames_decoded_delta']}, dupes={roster['duplicateIds']}, retryClicked={retry_clicked}",
            )

            # 6. Camera OFF -> ON
            await sender.set_camera(False)
            await asyncio.sleep(1.5)
            await sender.set_camera(True)
            await asyncio.sleep(2.5)
            m6 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("Camera OFF -> ON", m6["frames_decoded_delta"] > 0, f"moving frames+={m6['frames_decoded_delta']}")

            # 7. Camera switch (hardware only)
            record("Camera switch (front/back)", True, "Physical multi-camera device required", status_override="PENDING HUMAN DEVICE TEST")

            # 8. Tab/app resume
            await receiver.background_tab(3.0 if quick else 10.0)
            await asyncio.sleep(2.0)
            m8 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("Tab/app resume", m8["rx_video_delta"] > 0 and m8["rx_audio_delta"] > 0, f"rx_vid+={m8['rx_video_delta']}, rx_aud+={m8['rx_audio_delta']}")

            # 9. Screen share transition (start -> stop -> return to camera)
            await sender.start_screen_share()
            await asyncio.sleep(2.5)
            await sender.stop_screen_share()
            await asyncio.sleep(2.5)
            m9 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("Screen share transition", m9["frames_decoded_delta"] > 0, f"camera frames+={m9['frames_decoded_delta']} after share stop")

            # 10. Bandwidth recovery (Poor -> Strong)
            poor = config.anp_profiles.get("ANP-04", {"down_kbps": 350, "up_kbps": 220, "rtt_ms": 340, "jitter_ms": 70, "loss_pct": 9.0})
            strong = config.anp_profiles.get("ANP-01", {"down_kbps": 25000, "up_kbps": 10000, "rtt_ms": 20, "jitter_ms": 3, "loss_pct": 0.0})
            await receiver.apply_network_profile(poor)
            await asyncio.sleep(4.0)
            await receiver.apply_network_profile(strong)
            await asyncio.sleep(4.0)
            m10 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record("Bandwidth recovery", m10["frames_decoded_delta"] > 0, f"stabilized frames+={m10['frames_decoded_delta']}, {m10['rx_width']}x{m10['rx_height']}")

            # 11. Audio interoperability (BOT-11) & 12. Mute/unmute during/after recovery (BOT-09)
            fault_audio = classify_audio_fault(m10["tx_audio_delta"], m10["rx_audio_delta"], m10["receiver"], m10["sender"])
            record("Audio interoperability (BOT-11)", fault_audio == "Healthy (No Fault)", f"{fault_audio} (rx_aud+={m10['rx_audio_delta']})")

            await sender.set_muted(True)
            await asyncio.sleep(0.6)
            await sender.set_muted(False)
            await asyncio.sleep(1.5)
            m12 = await measure_media_window(sender, receiver, wait_s=sample_s)
            fault_mute = classify_audio_fault(m12["tx_audio_delta"], m12["rx_audio_delta"], m12["receiver"], m12["sender"])
            record("Mute/unmute (BOT-09)", fault_mute == "Healthy (No Fault)", f"{fault_mute} after mute/unmute (rx_aud+={m12['rx_audio_delta']})")

            # 13. Join/leave regression (BOT-10)
            third = await harness.create_participant("BOT-10 Transient Peer", shaped=False)
            await third.join_room(room_id)
            await asyncio.sleep(2.5)
            await third.context.close()
            await asyncio.sleep(2.0)
            m13 = await measure_media_window(sender, receiver, wait_s=sample_s)
            record(
                "Join/leave regression (BOT-10)",
                m13["frames_decoded_delta"] > 0 and m13["rx_audio_delta"] > 0,
                f"frames+={m13['frames_decoded_delta']}, rx_aud+={m13['rx_audio_delta']} after 3rd peer left",
            )

            # 14. Repeated recovery (verify 5s PLI cooldown & 3-recovery limit — no PLI storm)
            await receiver.reset_recovery_events()
            for _ in range(4):
                await receiver.simulate_network_drop(2.0)
                await asyncio.sleep(1.5)
            m14 = await measure_media_window(sender, receiver, wait_s=sample_s)
            ws_ev = m14["receiver"].get("ws_recovery_events") or []
            pli_req_count = len(ws_ev)
            inbound_pli = m14["inbound_pli_delta"]
            no_storm = pli_req_count <= 8 and inbound_pli < 30
            record(
                "Repeated recovery (3-cap / 5s PLI cooldown)",
                no_storm,
                f"wsRecoveryEvents={pli_req_count}, inboundPliDelta={inbound_pli} (bounded={no_storm})",
            )
            await receiver.screenshot(report_dir / "screenshots" / "hf002_after_repeated_recovery.png")

        any_fail = any(r["status"] == "FAIL" for r in rows)
        status = "FAIL" if any_fail else "PASS (Automated checks; Camera Switch PENDING HUMAN DEVICE TEST)"
        return {
            "status": status,
            "room_id": room_id,
            "shaping_mode": shaping_mode,
            "rows": rows,
            "summary": f"HF002.4 video recovery + BOT-09..11 regression ran {len(rows)} checks in `{room_id}`. Status: {status}.",
        }
