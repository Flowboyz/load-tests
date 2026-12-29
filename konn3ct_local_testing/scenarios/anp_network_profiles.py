"""BOT-01..08 Upgraded ANP Network Profiles, Baseline Gate, Fixed BOT-03 Logic & 12-Ping Probe."""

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
from core.resource_monitor import capture_host_resources
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    establish_healthy_baseline,
    make_blocked_dependent_check,
    make_check,
    parse_outage_durations,
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)


def evaluate_anp_profile_verdict(
    bot_id: str,
    *,
    audio_ok: bool,
    video_ok: bool,
    scaled_ok: bool,
    banner_shown: bool,
    policy_suppressed: bool = False,
) -> bool:
    """Pure, auditable acceptance logic for BOT-01..06 (QA-04 fixes BOT-03 false positive)."""
    if bot_id in ("BOT-01", "BOT-02"):
        return bool(audio_ok and video_ok and (not banner_shown))
    if bot_id == "BOT-03":
        # Fixed QA-04: Constrained profile MUST keep moving video visible (scaled down) AND audio healthy.
        return bool(audio_ok and video_ok and scaled_ok)
    if bot_id == "BOT-04":
        # Poor profile: audio MUST stay healthy; video either stays visible or Audio-Only notice explains fallback.
        return bool(audio_ok and (video_ok or banner_shown))
    # BOT-06 Extreme: audio MUST stay usable; video either suppressed by policy/banner or still visible.
    return bool(audio_ok and (video_ok or policy_suppressed or banner_shown))


class ANPNetworkProfilesScenario(BaseScenario):
    id = "anp_network_profiles"
    name = "BOT-01..08: ANP Network Profiles, Outages & Audio-Only"
    category = "browser"
    description = (
        "Executes BOT-01..08 with mandatory healthy baseline gate, fixed BOT-03/04/06 acceptance logic, "
        "real Linux tc netem 12-ping + tc qdisc probes, clean-link checks before each outage, and full diagnostics."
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
                "checks": [make_check("ANP-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRASTRUCTURE_ERROR")],
                "bot_results": [],
                "outage_results": [],
                "summary": f"Blocked during preflight: {err}",
            }

        quick = bool(options.get("quick_mode", False))
        selected = set(options.get("selected_bots") or self.default_options["selected_bots"])
        if options.get("bots_filter"):
            selected = {b.strip().upper() for b in str(options["bots_filter"]).split(",") if b.strip()}

        room_id, iso_mode = resolve_isolated_room(config, options, "anp")
        sample_s = 2.2 if quick else 3.2
        settle_s = 3.0 if quick else 5.0
        bot_results: List[Dict[str, Any]] = []
        outage_results: List[Dict[str, Any]] = []
        checks: List[Dict[str, Any]] = []
        profiles = config.anp_profiles
        browser_version = "unknown"
        shaping_mode = "cdp_fallback"
        sfu_metrics: Dict[str, Any] = {"status": "not_queried"}

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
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
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            # QA-01: Mandatory healthy media baseline gate before any ANP profile or outage
            base_ok, base_chk, _ = await establish_healthy_baseline(
                sender,
                receiver,
                check_id="ANP-BASELINE",
                name="Clean Link & Healthy Media Baseline",
                log_cb=log_cb,
                report_dir=report_dir,
                timeout_s=12.0,
                poll_wait_s=sample_s,
                rtc_ids=["RTC-001", "RTC-016"],
                sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)

            if not base_ok:
                for bid in ("BOT-01", "BOT-02", "BOT-03", "BOT-04", "BOT-06", "BOT-07", "BOT-08", "BOT-05"):
                    if bid in selected:
                        checks.append(make_blocked_dependent_check(
                            bid, f"{bid} (Blocked by Baseline)", base_chk,
                            execution_scope="stateful" if bid == "BOT-08" else "independent",
                        ))
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "bot_results": bot_results,
                    "outage_results": outage_results,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"ANP suite stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}` to prevent cascading defects.",
                }

            notice_under_strong = False
            baseline_width = 0

            anp_map = [
                ("BOT-01", "ANP-01", "P1", ["RTC-041"], "HD audio/video without unnecessary adaptation"),
                ("BOT-02", "ANP-02", "P1", ["RTC-042"], "Stable audio and adaptive video; no Audio-Only banner"),
                ("BOT-03", "ANP-03", "P1", ["RTC-043"], "Video scales down visibly; controlled audio signal protected"),
                ("BOT-04", "ANP-04", "P0", ["RTC-044"], "Audio prioritized, video reduced or explained by banner"),
                ("BOT-06", "ANP-06", "P0", ["RTC-046"], "Video suppressed or extreme fallback activated; audio usable"),
            ]

            for bot_id, anp_key, prio, rtc_ids, expectation in anp_map:
                if bot_id not in selected and not (bot_id == "BOT-01" and "BOT-07" in selected):
                    continue
                prof = profiles.get(anp_key, {})
                await receiver.apply_network_profile(prof)
                probe = await receiver.shaper.measure_link_probe(count=12) if receiver.shaper else {"probe_mode": "cdp", "verified_effective": False}
                await asyncio.sleep(settle_s)
                notice = await receiver.detect_audio_only_notice()
                if bot_id == "BOT-01":
                    notice_under_strong = bool(notice.get("hasBanner"))

                policy_sup = (bot_id == "BOT-06") and bool(notice.get("hasBanner"))
                host_res = capture_host_resources()
                res = await verify_pair_media(
                    sender, receiver, wait_s=sample_s,
                    check_video=True, check_audio=True,
                    policy_suppressed_video=policy_sup,
                    sfu_metrics=sfu_metrics,
                    net_probe=probe,
                    require_net_probe=bool(receiver.shaper and receiver.shaper.use_netem),
                    host_resources=host_res,
                )
                m = res["metrics"]
                if bot_id == "BOT-01" and m["rx_width"] > 0:
                    baseline_width = m["rx_width"]

                audio_ok = res["audio"]["status"] == "PASS"
                video_ok = res["video"]["status"] in ("PASS", "POLICY_SUPPRESSED")
                scaled_ok = (baseline_width == 0) or (m["rx_width"] <= baseline_width)

                net_ok = (not (receiver.shaper and receiver.shaper.use_netem)) or bool(probe.get("verified_effective"))
                passed = net_ok and evaluate_anp_profile_verdict(
                    bot_id,
                    audio_ok=audio_ok,
                    video_ok=video_ok,
                    scaled_ok=scaled_ok,
                    banner_shown=bool(notice.get("hasBanner")),
                    policy_suppressed=policy_sup,
                )

                if bot_id in selected:
                    st = "PASS" if passed else ("FAIL" if not net_ok else res.get("attributed_status", "FAIL"))
                    fc = "NONE" if passed else ("NETWORK_SIMULATION_ERROR" if not net_ok else res.get("failure_class", "APP_DEFECT"))
                    detail = (
                        f"Audio={res['audio']['classification']}(rms={res['audio']['measurements'].get('maxRms')}), "
                        f"Video={res['video']['status']}({m['rx_width']}x{m['rx_height']}, mad={res['video']['measurements'].get('frameMad')}), "
                        f"Banner={notice.get('hasBanner')}, ProbeRtt={probe.get('avg_rtt_ms')}ms(loss={probe.get('loss_pct')}%, ver={probe.get('verified_effective')}) "
                        f"| {res['diag_summary']} | {expectation}"
                    )
                    bot_results.append({
                        "bot_id": bot_id, "rtc_ids": rtc_ids, "profile": f"{anp_key} ({prof.get('name', '')})",
                        "priority": prio, "status": st, "failure_class": fc, "mode": shaping_mode, "probe": probe, "detail": detail,
                    })
                    checks.append(make_check(
                        bot_id, f"{anp_key} ({prof.get('name', '')})", st, detail,
                        rtc_ids=rtc_ids, failure_class=fc, diagnostics=res["diagnostics"],
                    ))
                    log_cb(f"[{bot_id}] -> {st} ({fc}): {detail}")
                if bot_id == "BOT-04":
                    await receiver.screenshot(report_dir / "screenshots" / "bot04_anp04_poor.png")

            # BOT-07 & BOT-08
            if "BOT-07" in selected or "BOT-08" in selected:
                poor_prof = profiles.get("ANP-06") or profiles.get("ANP-04", {})
                await receiver.apply_network_profile(poor_prof)
                notice_poor: Dict[str, Any] = {}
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
                        f"restoreClicked={restored_clicked}, vid={r8['video']['status']}, aud={r8['audio']['classification']} "
                        f"| {r8.get('diag_summary', '')}"
                    )
                    st = "PASS" if b8_ok else r8.get("attributed_status", "FAIL")
                    fc = "NONE" if b8_ok else r8.get("failure_class", "APP_DEFECT")
                    bot_results.append({"bot_id": "BOT-08", "rtc_ids": ["RTC-048", "RTC-064", "RTC-066", "RTC-067"], "profile": "Dismiss/Reset/Restore", "priority": "P1", "status": st, "failure_class": fc, "mode": shaping_mode, "recovery_s": r8["recovery_s"], "detail": det})
                    checks.append(make_check(
                        "BOT-08", "Dismiss/Reset/Restore Video", st, det,
                        rtc_ids=["RTC-048", "RTC-064", "RTC-066", "RTC-067"],
                        failure_class=fc, recovery_s=r8["recovery_s"],
                        diagnostics=r8.get("diagnostics"), execution_scope="stateful",
                    ))
                    log_cb(f"[BOT-08] -> {st} ({fc}): {det}")

            await sender.clear_network_profile()
            await receiver.clear_network_profile()
            await asyncio.sleep(2.0)

            # BOT-05: Independent outages with verified clean link before each outage
            if "BOT-05" in selected:
                default_durs = [5, 10, 15] if quick else list((profiles.get("ANP-05") or {}).get("outage_durations") or [5, 10, 15, 20])
                durations = parse_outage_durations(options, default_durs)
                b5_all_pass = True

                for d_sec in durations:
                    clean_s = await sender.shaper.clear_shaping(verify=True) if sender.shaper else {"clean": True}
                    clean_r = await receiver.shaper.clear_shaping(verify=True) if receiver.shaper else {"clean": True}
                    if not (clean_s and clean_s.get("clean", True) and clean_r and clean_r.get("clean", True)):
                        b5_all_pass = False
                        checks.append(make_check(
                            f"BOT-05-{d_sec}S", f"Outage Recovery ({d_sec}s)",
                            "FAIL", f"Link not clean before outage: s={clean_s}, r={clean_r}",
                            rtc_ids=["RTC-045"], failure_class="NETWORK_SIMULATION_ERROR",
                        ))
                        continue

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

                    st = "PASS" if out_ok else rec.get("attributed_status", "FAIL")
                    fc = "NONE" if out_ok else rec.get("failure_class", "APP_DEFECT")
                    outage_results.append({
                        "duration_s": d_sec, "status": st, "failure_class": fc, "drop_mode": drop_mode,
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
                        st,
                        f"mode={drop_mode}, sig={sig_ok}, prod={prod_ok}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, dupes={dupes} | {rec.get('diag_summary', '')}",
                        rtc_ids=[rtc_ref], failure_class=fc, recovery_s=rec["recovery_s"],
                        diagnostics=rec.get("diagnostics"),
                    ))
                    log_cb(f"[BOT-05] {d_sec}s -> {st} ({fc}, rec={rec['recovery_s']}s, mode={drop_mode}, sig={sig_ok}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, dupes={dupes})")

                bot_results.append({
                    "bot_id": "BOT-05", "rtc_ids": ["RTC-045"], "profile": "ANP-05 (Intermittent)",
                    "priority": "P0", "status": "PASS" if b5_all_pass else "FAIL", "mode": shaping_mode,
                    "detail": "; ".join(f"{o['duration_s']}s:{o['status']}@{o['recovery_s']}s" for o in outage_results),
                })

            sfu_metrics = await fetch_sfu_metrics(config, room_id)

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        status = "FAIL" if any_fail else "PASS"
        return {
            "status": status,
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "bot_results": bot_results,
            "outage_results": outage_results,
            "sfu_metrics": sfu_metrics,
            "summary": f"ANP suite ({shaping_mode}) ran {len(checks)} checks in `{room_id}`. Overall: {status}.",
        }
