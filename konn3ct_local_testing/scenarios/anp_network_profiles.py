"""BOT-01..08 Upgraded ANP Network Profiles, Attributable NetEm Probe, Outages & Audio-Only Suite."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_roster_integrity
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    make_check,
    parse_outage_durations,
    verify_pair_media,
    wait_for_media_recovery,
)


class ANPNetworkProfilesScenario(BaseScenario):
    id = "anp_network_profiles"
    name = "BOT-01..08: ANP Network Profiles, Outages & Audio-Only"
    category = "browser"
    description = (
        "Executes BOT-01..08 via real Linux tc netem with attributable ICMP probes, distinct Y4M/WAV media, "
        "video scaling/suppression verification, strict BOT-07/08 notice checks, and independent BOT-05 outages."
    )
    default_options = {
        "quick_mode": False,
        "selected_bots": ["BOT-01", "BOT-02", "BOT-03", "BOT-04", "BOT-05", "BOT-06", "BOT-07", "BOT-08"],
        "outage_durations": [5, 10, 15, 20],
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
                "status": "BLOCKED",
                "room_id": config.room,
                "checks": [make_check("ANP-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "bot_results": [],
                "outage_results": [],
                "summary": f"Blocked during preflight: {err}",
            }

        quick = bool(options.get("quick_mode", False))
        selected = set(options.get("selected_bots") or self.default_options["selected_bots"])
        if options.get("bots_filter"):
            selected = {b.strip().upper() for b in str(options["bots_filter"]).split(",") if b.strip()}

        room_id = options.get("room") or config.room or f"playwright-anp-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-anp-{uuid.uuid4().hex[:6]}"

        sample_s = 2.2 if quick else 3.5
        settle_s = 3.0 if quick else 5.5
        bot_results: List[Dict[str, Any]] = []
        outage_results: List[Dict[str, Any]] = []
        checks: List[Dict[str, Any]] = []
        profiles = config.anp_profiles

        async with BrowserHarness(config, use_netem=True) as harness:
            run_tag = uuid.uuid4().hex[:4]
            sender = await harness.create_participant(f"ANP Sender {run_tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"ANP Receiver {run_tag}", shaped=True, media_profile_index=1)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            log_cb(f"[ANP] Room '{room_id}' (emulation={shaping_mode}, tag={run_tag})")

            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await asyncio.sleep(2.5)

            notice_under_strong = False
            baseline_width = 0

            anp_map = [
                ("BOT-01", "ANP-01", "P1", ["RTC-041"], "HD audio/video without unnecessary adaptation"),
                ("BOT-02", "ANP-02", "P1", ["RTC-042"], "Stable audio and adaptive video; no Audio-Only banner"),
                ("BOT-03", "ANP-03", "P1", ["RTC-043"], "Video scales down; controlled audio signal protected"),
                ("BOT-04", "ANP-04", "P0", ["RTC-044"], "Audio prioritized, video reduced"),
                ("BOT-06", "ANP-06", "P0", ["RTC-046"], "Video suppressed or extreme fallback activated"),
            ]

            for bot_id, anp_key, prio, rtc_ids, expectation in anp_map:
                if bot_id not in selected and not (bot_id == "BOT-01" and "BOT-07" in selected):
                    continue
                prof = profiles.get(anp_key, {})
                applied = await receiver.apply_network_profile(prof)
                probe = await receiver.shaper.measure_link_probe() if receiver.shaper else {"probe_mode": "cdp"}
                await asyncio.sleep(settle_s)
                notice = await receiver.detect_audio_only_notice()
                if bot_id == "BOT-01":
                    notice_under_strong = bool(notice.get("hasBanner"))

                policy_sup = (bot_id == "BOT-06") and bool(notice.get("hasBanner"))
                res = await verify_pair_media(
                    sender, receiver, wait_s=sample_s,
                    check_video=True, check_audio=True,
                    policy_suppressed_video=policy_sup,
                )
                m = res["metrics"]
                if bot_id == "BOT-01" and m["rx_width"] > 0:
                    baseline_width = m["rx_width"]

                audio_ok = res["audio"]["status"] == "PASS"
                video_ok = res["video"]["status"] in ("PASS", "POLICY_SUPPRESSED")
                if bot_id == "BOT-01":
                    passed = audio_ok and video_ok and (not notice_under_strong)
                elif bot_id == "BOT-02":
                    passed = audio_ok and video_ok and (not bool(notice.get("hasBanner")))
                elif bot_id == "BOT-03":
                    scaled_ok = (baseline_width == 0) or (m["rx_width"] <= baseline_width)
                    passed = audio_ok and scaled_ok
                elif bot_id == "BOT-04":
                    passed = audio_ok
                else:  # BOT-06 Extreme
                    passed = audio_ok or bool(notice.get("hasBanner"))

                if bot_id in selected:
                    detail = (
                        f"Audio={res['audio']['classification']}(rms={res['audio']['measurements'].get('maxRms')}), "
                        f"Video={res['video']['status']}({m['rx_width']}x{m['rx_height']}, mad={res['video']['measurements'].get('frameMad')}), "
                        f"Banner={notice.get('hasBanner')}, ProbeRtt={probe.get('avg_rtt_ms')}ms | {expectation}"
                    )
                    st = "PASS" if passed else "FAIL"
                    bot_results.append({
                        "bot_id": bot_id, "rtc_ids": rtc_ids, "profile": f"{anp_key} ({prof.get('name', '')})",
                        "priority": prio, "status": st, "mode": shaping_mode, "probe": probe, "detail": detail,
                    })
                    checks.append(make_check(bot_id, f"{anp_key} ({prof.get('name', '')})", st, detail, rtc_ids=rtc_ids))
                    log_cb(f"[{bot_id}] -> {st}: {detail}")
                if bot_id == "BOT-04":
                    await receiver.screenshot(report_dir / "screenshots" / "bot04_anp04_poor.png")

            # BOT-07 & BOT-08
            if "BOT-07" in selected or "BOT-08" in selected:
                poor_prof = profiles.get("ANP-06") or profiles.get("ANP-04", {})
                await receiver.apply_network_profile(poor_prof)
                notice_poor = {}
                deadline = time.monotonic() + 18.0
                while True:
                    notice_poor = await receiver.detect_audio_only_notice()
                    if notice_poor.get("hasBannerText") or notice_poor.get("hasBanner"):
                        break
                    if time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(1.5)

                if "BOT-07" in selected:
                    b7_ok = (not notice_under_strong) and bool(notice_poor.get("hasBanner"))
                    st = "PASS" if b7_ok else "FAIL"
                    det = f"StrongBanner={notice_under_strong} (want False), DegradedBanner={notice_poor.get('hasBanner')} (want True)"
                    bot_results.append({"bot_id": "BOT-07", "rtc_ids": ["RTC-059", "RTC-062"], "profile": "Audio-Only Notice", "priority": "P1", "status": st, "mode": shaping_mode, "detail": det})
                    checks.append(make_check("BOT-07", "Audio-Only Notice Trigger", st, det, rtc_ids=["RTC-062"]))
                    log_cb(f"[BOT-07] -> {st}: {det}")

                if "BOT-08" in selected:
                    banner_shown = bool(notice_poor.get("hasBannerText") or notice_poor.get("hasBanner"))
                    dismissed = await receiver.dismiss_audio_only_notice()
                    await asyncio.sleep(1.0)
                    after_dis = await receiver.detect_audio_only_notice()
                    hid = not bool(after_dis.get("hasBannerText")) and not bool(after_dis.get("hasRestoreButton"))

                    await receiver.clear_network_profile()
                    log_cb("[BOT-08] Waiting for STD-RTC upgrade dwell -> normal (up to 65s)...")
                    r_start = time.monotonic()
                    reset_ok = False
                    while (time.monotonic() - r_start) < 65.0:
                        chk = await receiver.detect_audio_only_notice()
                        if chk.get("degradationStage") == "normal":
                            reset_ok = True
                            break
                        await asyncio.sleep(2.0)
                    reset_elapsed = time.monotonic() - r_start

                    await receiver.apply_network_profile(poor_prof)
                    reappeared = False
                    rep_deadline = time.monotonic() + 20.0
                    while time.monotonic() < rep_deadline:
                        chk = await receiver.detect_audio_only_notice()
                        if chk.get("hasBannerText") or chk.get("hasRestoreButton"):
                            reappeared = True
                            break
                        await asyncio.sleep(1.5)

                    await receiver.clear_network_profile()
                    restored_clicked = await receiver.click_restore_video()
                    r8 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                    b8_ok = banner_shown and dismissed and hid and reset_ok and reappeared and restored_clicked and r8["recovered"]
                    if not b8_ok:
                        await receiver.screenshot(report_dir / "screenshots" / "bot08_fail.png")
                    det = (
                        f"bannerShown={banner_shown}, dismissed={dismissed}, hid={hid}, "
                        f"resetToNormal={reset_ok}({reset_elapsed:.1f}s), reappeared={reappeared}, "
                        f"restoreClicked={restored_clicked}, vid={r8['video']['status']}, aud={r8['audio']['classification']}"
                    )
                    st = "PASS" if b8_ok else "FAIL"
                    bot_results.append({"bot_id": "BOT-08", "rtc_ids": ["RTC-048", "RTC-064", "RTC-066", "RTC-067"], "profile": "Dismiss/Reset/Restore", "priority": "P1", "status": st, "mode": shaping_mode, "recovery_s": r8["recovery_s"], "detail": det})
                    checks.append(make_check("BOT-08", "Dismiss/Reset/Restore Video", st, det, rtc_ids=["RTC-048", "RTC-064", "RTC-066", "RTC-067"], recovery_s=r8["recovery_s"]))
                    log_cb(f"[BOT-08] -> {st}: {det}")

            await sender.clear_network_profile()
            await receiver.clear_network_profile()
            await asyncio.sleep(2.0)

            # BOT-05: Independent outages
            if "BOT-05" in selected:
                default_durs = [5, 10, 15] if quick else list((profiles.get("ANP-05") or {}).get("outage_durations") or [5, 10, 15, 20])
                durations = parse_outage_durations(options, default_durs)
                b5_all_pass = True

                for d_sec in durations:
                    await sender.clear_network_profile()
                    await receiver.clear_network_profile()
                    await asyncio.sleep(2.5)

                    sender_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"
                    log_cb(f"[BOT-05] Executing {d_sec}s blackout ({sender_mode})...")
                    drop_mode = await sender.simulate_network_drop(float(d_sec))
                    retry_clicked = await sender.click_retry_connection()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                    s_r = await sender.get_participant_roster_check()
                    r_r = await receiver.get_participant_roster_check()
                    sig_ok = bool(s_r["connected"] and r_r["connected"])
                    prod_ok = bool(s_r["hasLocalAudioProducer"] or rec["metrics"]["tx_audio_delta"] > 0)
                    rost_ok = evaluate_roster_integrity(s_r)["status"] == "PASS" and evaluate_roster_integrity(r_r)["status"] == "PASS"
                    dupes = max(s_r["duplicateIds"], r_r["duplicateIds"], s_r["duplicateSelfCount"], r_r["duplicateSelfCount"])
                    out_ok = sig_ok and prod_ok and rec["recovered"] and rost_ok
                    if not out_ok:
                        b5_all_pass = False
                        await receiver.screenshot(report_dir / "screenshots" / f"bot05_fail_{d_sec}s.png")

                    outage_results.append({
                        "duration_s": d_sec, "status": "PASS" if out_ok else "FAIL", "drop_mode": drop_mode,
                        "signaling_ok": sig_ok, "producer_ok": prod_ok,
                        "rx_packets_delta": rec["metrics"]["rx_audio_delta"],
                        "rx_video_delta": rec["metrics"]["rx_video_delta"],
                        "playback_fault": rec["audio"]["classification"],
                        "video_status": rec["video"]["status"],
                        "retry_clicked": retry_clicked, "duplicates": dupes,
                        "recovery_s": rec["recovery_s"],
                    })
                    rtc_ref = {5: "RTC-027", 10: "RTC-028", 15: "RTC-029", 20: "RTC-030", 30: "RTC-031"}.get(d_sec, "RTC-045")
                    checks.append(make_check(
                        f"BOT-05-{d_sec}S", f"Outage Recovery ({d_sec}s)",
                        "PASS" if out_ok else "FAIL",
                        f"mode={drop_mode}, sig={sig_ok}, prod={prod_ok}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, dupes={dupes}",
                        rtc_ids=[rtc_ref], recovery_s=rec["recovery_s"],
                    ))
                    log_cb(f"[BOT-05] {d_sec}s -> {'PASS' if out_ok else 'FAIL'} (rec={rec['recovery_s']}s, mode={drop_mode}, sig={sig_ok}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, dupes={dupes})")

                bot_results.append({
                    "bot_id": "BOT-05", "rtc_ids": ["RTC-045"], "profile": "ANP-05 (Intermittent)",
                    "priority": "P0", "status": "PASS" if b5_all_pass else "FAIL", "mode": shaping_mode,
                    "detail": "; ".join(f"{o['duration_s']}s:{o['status']}@{o['recovery_s']}s" for o in outage_results),
                })

            sfu_metrics = await fetch_sfu_metrics(config, room_id)

        any_fail = any(c["status"] == "FAIL" for c in checks)
        status = "FAIL" if any_fail else "PASS"
        return {
            "status": status,
            "room_id": room_id,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "bot_results": bot_results,
            "outage_results": outage_results,
            "sfu_metrics": sfu_metrics,
            "summary": f"ANP suite ({shaping_mode}) ran {len(checks)} checks in `{room_id}`. Overall: {status}.",
        }
