"""BOT-01..BOT-08: ANP Network Profiles, BOT-05 Outage Recovery, Audio-Only & Restore Video."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, classify_audio_fault
from core.config import TargetConfig
from core.health import preflight_check
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import BaseScenario, LogCallback, measure_media_window


class ANPNetworkProfilesScenario(BaseScenario):
    id = "anp_network_profiles"
    name = "BOT-01..08: ANP Network Profiles, Outages & Audio-Only"
    category = "browser"
    description = (
        "Executes BOT-01..BOT-08 using real Linux tc netem WebRTC shaping (when run on server) or CDP fallback: "
        "ANP-01 Strong through ANP-06 Extreme, BOT-05 independent 5/10/15/20s outages, Audio-Only notice, and Dismiss/Restore Video."
    )
    default_options = {
        "quick_mode": False,
        "selected_bots": ["BOT-01", "BOT-02", "BOT-03", "BOT-04", "BOT-05", "BOT-06", "BOT-07", "BOT-08"],
    }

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
            log_cb(f"[ANP] PREFLIGHT BLOCKED: {err}")
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "bot_results": [],
                "outage_results": [],
                "summary": f"Blocked during preflight: {err}",
            }

        quick = bool(options.get("quick_mode", False))
        selected = set(options.get("selected_bots") or self.default_options["selected_bots"])
        if options.get("bots_filter"):
            selected = {b.strip().upper() for b in str(options["bots_filter"]).split(",") if b.strip()}

        room_id = options.get("room") or config.room or f"playwright-anp-{uuid.uuid4().hex[:6]}"
        if room_id in ("dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-anp-{uuid.uuid4().hex[:6]}"

        sample_s = 2.5 if quick else 4.0
        settle_s = 3.0 if quick else 6.0
        bot_results: List[Dict[str, Any]] = []
        outage_results: List[Dict[str, Any]] = []
        profiles = config.anp_profiles

        async with BrowserHarness(config, use_netem=True) as harness:
            run_tag = uuid.uuid4().hex[:4]
            sender = await harness.create_participant(f"ANP Sender {run_tag}", shaped=True)
            receiver = await harness.create_participant(f"ANP Receiver {run_tag}", shaped=True)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            log_cb(f"[ANP] Joining room '{room_id}' (network emulation mode: {shaping_mode})...")

            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await asyncio.sleep(2.5)

            notice_under_strong = False

            # BOT-01..BOT-04, BOT-06 profile sweeps
            anp_map = [
                ("BOT-01", "ANP-01", "P1", "HD audio/video without unnecessary adaptation"),
                ("BOT-02", "ANP-02", "P1", "Stable audio and adaptive video"),
                ("BOT-03", "ANP-03", "P1", "Video scales down; intelligible audio protected"),
                ("BOT-04", "ANP-04", "P0", "Audio prioritized, nonessential video reduced"),
                ("BOT-06", "ANP-06", "P0", "Video suppressed as designed; usable audio mode"),
            ]

            for bot_id, anp_key, prio, expectation in anp_map:
                if bot_id not in selected and not (bot_id == "BOT-01" and "BOT-07" in selected):
                    continue
                prof = profiles.get(anp_key, {})
                log_cb(f"[{bot_id}] Applying {anp_key} ({prof.get('name', '')}) via {shaping_mode}: {prof}")
                await receiver.apply_network_profile(prof)
                await asyncio.sleep(settle_s)
                m = await measure_media_window(sender, receiver, wait_s=sample_s)
                fault = classify_audio_fault(m["tx_audio_delta"], m["rx_audio_delta"], m["receiver"], m["sender"])
                notice = await receiver.detect_audio_only_notice()
                if bot_id == "BOT-01":
                    notice_under_strong = bool(notice.get("hasBanner"))

                audio_ok = fault == "Healthy (No Fault)"
                video_moving = (m["frames_decoded_delta"] > 0 or m["video_time_delta"] > 0.05) and m["rx_video_delta"] > 0

                if bot_id == "BOT-01":
                    passed = audio_ok and video_moving and (not notice_under_strong)
                elif bot_id == "BOT-02":
                    passed = audio_ok and video_moving and (not bool(notice.get("hasBanner")))
                elif bot_id == "BOT-03":
                    passed = audio_ok and m["rx_audio_delta"] > 0
                elif bot_id == "BOT-04":
                    passed = audio_ok
                else:  # BOT-06 Extreme
                    passed = audio_ok

                if bot_id in selected:
                    bot_results.append({
                        "bot_id": bot_id,
                        "profile": f"{anp_key} ({prof.get('name', '')})",
                        "priority": prio,
                        "status": "PASS" if passed else "FAIL",
                        "mode": shaping_mode,
                        "detail": (
                            f"Audio={fault} (rx+={m['rx_audio_delta']}), Video frames+={m['frames_decoded_delta']} "
                            f"({m['rx_width']}x{m['rx_height']}), AudioOnlyBanner={notice.get('hasBanner')} | {expectation}"
                        ),
                    })
                    log_cb(f"[{bot_id}] -> {bot_results[-1]['status']}: {bot_results[-1]['detail']}")

                if bot_id == "BOT-04":
                    await receiver.screenshot(report_dir / "screenshots" / "bot04_anp04_poor.png")

            # BOT-07 & BOT-08: Audio-Only notification + Dismiss / Reset / Restore Video
            if "BOT-07" in selected or "BOT-08" in selected:
                poor_prof = profiles.get("ANP-06") or profiles.get("ANP-04", {})
                await receiver.apply_network_profile(poor_prof)
                notice_poor = {}
                poll_deadline = time.monotonic() + 15.0
                while True:
                    notice_poor = await receiver.detect_audio_only_notice()
                    if notice_poor.get("hasBannerText") or notice_poor.get("hasBanner"):
                        break
                    if time.monotonic() >= poll_deadline:
                        break
                    await asyncio.sleep(1.5)
                if "BOT-07" in selected:
                    b7_ok = (not notice_under_strong) and bool(notice_poor.get("hasBanner"))
                    bot_results.append({
                        "bot_id": "BOT-07",
                        "profile": "Audio-Only Notice",
                        "priority": "P1",
                        "status": "PASS" if b7_ok else "WARN",
                        "mode": shaping_mode,
                        "detail": f"StrongBanner={notice_under_strong} (want False), DegradedBanner={notice_poor.get('hasBanner')} (want True)",
                    })
                    log_cb(f"[BOT-07] -> {bot_results[-1]['status']}: {bot_results[-1]['detail']}")

                if "BOT-08" in selected:
                    banner_shown = bool(notice_poor.get("hasBannerText") or notice_poor.get("hasBanner"))
                    dismissed = await receiver.dismiss_audio_only_notice()
                    await asyncio.sleep(1.0)
                    notice_after_dismiss = await receiver.detect_audio_only_notice()
                    hid_after_dismiss = not bool(notice_after_dismiss.get("hasBannerText")) and not bool(notice_after_dismiss.get("hasRestoreButton"))

                    # Clear shaping and wait for STD-RTC v1.2 upgrade dwell (~44s) until degradationStage resets to 'normal'
                    await receiver.clear_network_profile()
                    log_cb("[BOT-08] Waiting for STD-RTC upgrade dwell to reset degradationStage -> normal (up to 65s)...")
                    reset_start = time.monotonic()
                    reset_to_normal = False
                    reset_deadline = reset_start + 65.0
                    while True:
                        notice_chk = await receiver.detect_audio_only_notice()
                        if notice_chk.get("degradationStage") == "normal":
                            reset_to_normal = True
                            break
                        if time.monotonic() >= reset_deadline:
                            break
                        await asyncio.sleep(2.0)
                    reset_elapsed_s = time.monotonic() - reset_start

                    # Re-degrade to ANP-06 and poll up to 20s for the notice to reappear
                    await receiver.apply_network_profile(poor_prof)
                    reappeared_after_reset = False
                    reappear_deadline = time.monotonic() + 20.0
                    while True:
                        notice_reset = await receiver.detect_audio_only_notice()
                        if notice_reset.get("hasBannerText") or notice_reset.get("hasRestoreButton"):
                            reappeared_after_reset = True
                            break
                        if time.monotonic() >= reappear_deadline:
                            break
                        await asyncio.sleep(1.5)

                    # Clear shaping and immediately click Restore Video while the reappeared banner is still visible
                    await receiver.clear_network_profile()
                    restored_clicked = await receiver.click_restore_video()
                    await asyncio.sleep(settle_s)
                    m_rest = await measure_media_window(sender, receiver, wait_s=sample_s)
                    video_back = m_rest["frames_decoded_delta"] > 0
                    b8_ok = (
                        banner_shown
                        and dismissed
                        and hid_after_dismiss
                        and reset_to_normal
                        and reappeared_after_reset
                        and restored_clicked
                        and video_back
                        and (m_rest["rx_audio_delta"] > 0)
                    )
                    bot_results.append({
                        "bot_id": "BOT-08",
                        "profile": "Dismiss/Reset/Restore",
                        "priority": "P1",
                        "status": "PASS" if b8_ok else "FAIL",
                        "mode": shaping_mode,
                        "detail": (
                            f"bannerShown={banner_shown}, dismissClicked={dismissed}, hidAfterDismiss={hid_after_dismiss}, "
                            f"resetToNormal={reset_to_normal}({reset_elapsed_s:.1f}s), "
                            f"reappearedAfterReset={reappeared_after_reset}, restoreClicked={restored_clicked}, "
                            f"videoFrames+={m_rest['frames_decoded_delta']}, rxAudio+={m_rest['rx_audio_delta']}"
                        ),
                    })
                    log_cb(f"[BOT-08] -> {bot_results[-1]['status']}: {bot_results[-1]['detail']}")

            await receiver.clear_network_profile()
            await asyncio.sleep(2.0)

            # BOT-05: ANP-05 Intermittent — independent 5s, 10s, 15s, 20s outages
            if "BOT-05" in selected:
                p5 = profiles.get("ANP-05", {})
                durations = [5, 10, 15] if quick else list(p5.get("outage_durations") or [5, 10, 15, 20])
                b5_all_pass = True

                for d_sec in durations:
                    log_cb(f"[BOT-05] Returning to healthy baseline before independent {d_sec}s outage...")
                    await sender.clear_network_profile()
                    await receiver.clear_network_profile()
                    await asyncio.sleep(3.0)

                    pre = await measure_media_window(sender, receiver, wait_s=2.0)
                    if pre["rx_audio_delta"] <= 0:
                        log_cb(f"[BOT-05] Baseline pre-check warning before {d_sec}s drop (rx+={pre['rx_audio_delta']})")

                    sender_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"
                    log_cb(f"[BOT-05] Executing {d_sec}s blackout ({sender_mode})...")
                    drop_mode = await sender.simulate_network_drop(float(d_sec))
                    await asyncio.sleep(4.0 if quick else 6.0)

                    # Check Retry Connection if recovery UI is visible
                    retry_clicked = await sender.click_retry_connection()
                    if retry_clicked:
                        log_cb(f"[BOT-05] Clicked Retry Connection after {d_sec}s outage; waiting for recovery...")
                        await asyncio.sleep(4.0)

                    post = await measure_media_window(sender, receiver, wait_s=sample_s)
                    s_roster = await sender.get_participant_roster_check()
                    r_roster = await receiver.get_participant_roster_check()
                    fault = classify_audio_fault(post["tx_audio_delta"], post["rx_audio_delta"], post["receiver"], post["sender"])

                    sig_reconnected = bool(s_roster["connected"] and r_roster["connected"])
                    producer_restored = s_roster["hasLocalAudioProducer"] or post["tx_audio_delta"] > 0
                    rx_resumed = post["rx_audio_delta"] > 0
                    audio_playable = fault == "Healthy (No Fault)"
                    no_dupes = (
                        s_roster["duplicateIds"] == 0
                        and r_roster["duplicateIds"] == 0
                        and s_roster["duplicateSelfCount"] == 0
                        and r_roster["duplicateSelfCount"] == 0
                    )
                    dupes = max(
                        s_roster["duplicateIds"],
                        r_roster["duplicateIds"],
                        s_roster["duplicateSelfCount"],
                        r_roster["duplicateSelfCount"],
                    )

                    # WebSocket reconnection alone is NOT a PASS
                    outage_ok = all([sig_reconnected, producer_restored, rx_resumed, audio_playable, no_dupes])
                    if not outage_ok:
                        b5_all_pass = False

                    outage_results.append({
                        "duration_s": d_sec,
                        "status": "PASS" if outage_ok else "FAIL",
                        "drop_mode": drop_mode,
                        "signaling_ok": sig_reconnected,
                        "producer_ok": producer_restored,
                        "rx_packets_delta": post["rx_audio_delta"],
                        "playback_fault": fault,
                        "retry_clicked": retry_clicked,
                        "duplicates": dupes,
                    })
                    log_cb(
                        f"[BOT-05] {d_sec}s -> {outage_results[-1]['status']} "
                        f"(mode={drop_mode}, sig={sig_reconnected}, prod={producer_restored}, rx+={post['rx_audio_delta']}, fault={fault}, dupes={dupes})"
                    )

                bot_results.append({
                    "bot_id": "BOT-05",
                    "profile": "ANP-05 (Intermittent)",
                    "priority": "P0",
                    "status": "PASS" if b5_all_pass else "FAIL",
                    "mode": shaping_mode,
                    "detail": "; ".join(f"{r['duration_s']}s:{r['status']}(rx+={r['rx_packets_delta']})" for r in outage_results),
                })

            sfu_metrics = await fetch_sfu_metrics(config, room_id)

        any_fail = any(r["status"] == "FAIL" for r in bot_results)
        status = "FAIL" if any_fail else "PASS"
        return {
            "status": status,
            "room_id": room_id,
            "shaping_mode": shaping_mode,
            "bot_results": bot_results,
            "outage_results": outage_results,
            "sfu_metrics": sfu_metrics,
            "summary": f"ANP suite ({shaping_mode}) ran {len(bot_results)} bot checks in `{room_id}`. Overall: {status}.",
        }
