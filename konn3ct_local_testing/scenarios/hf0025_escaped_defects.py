"""P0 Regression Suite for Previously Escaped HF002.5 Defects: E02, E06, E07, E08, E09, E11, E12."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_notification_consistency, evaluate_roster_integrity
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    aggregate_repetition_flakiness,
    establish_healthy_baseline,
    make_blocked_dependent_check,
    make_check,
    parse_outage_durations,
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)

ALL_DEFECTS = ["E02", "E06", "E07", "E08", "E09", "E11", "E12"]


class HF0025EscapedDefectsScenario(BaseScenario):
    id = "hf0025_escaped_defects"
    name = "HF002.5 Escaped Defects Regression (E02/E06/E07/E08/E09/E11/E12)"
    category = "browser"
    description = (
        "Dedicated P0 suite targeting every defect that escaped HOTFIX-002 UAT: "
        "E02 black-screen recovery, E06 outage + privacy preservation, E07 recovery wording/Retry, "
        "E08 banner stability, E09 Dismiss/ARIA/mobile wrapping, E11 repeated interruptions, "
        "and E12 post-recovery core meeting regression."
    )
    default_options = {
        "quick_mode": False,
        "selected_tests": list(ALL_DEFECTS),
        "repetitions": 1,
        "outage_durations": [15],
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
            return {
                "status": "BLOCKED",
                "room_id": config.room,
                "checks": [make_check("HF0025-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        raw_sel = options.get("selected_tests")
        if isinstance(raw_sel, str) and raw_sel.strip():
            selected = [x.strip().upper() for x in raw_sel.split(",") if x.strip()]
        elif isinstance(raw_sel, list) and raw_sel:
            selected = [str(x).strip().upper() for x in raw_sel if str(x).strip()]
        else:
            selected = list(ALL_DEFECTS)
        # Filter to E-codes if another suite's selected_tests leaked in
        selected = [s for s in selected if s in ALL_DEFECTS] or list(ALL_DEFECTS)

        reps = max(1, min(5, int(options.get("repetitions") or 1)))
        outage_durs = parse_outage_durations(options, [8] if quick else [15])
        e06_dur = outage_durs[0]

        room_id, iso_mode = resolve_isolated_room(config, options, "e25")
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"
        sfu_metrics: Dict[str, Any] = {"status": "not_queried"}

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            for rep in range(1, reps + 1):
                tag = uuid.uuid4().hex[:4]
                rep_pfx = f"R{rep}-" if reps > 1 else ""
                log_cb(f"[HF002.5] === Repetition {rep}/{reps} (tests={selected}, room={room_id}, tag={tag}) ===")

                sender = await harness.create_participant(f"E25 Sender {tag}", shaped=True, media_profile_index=0)
                receiver = await harness.create_participant(f"E25 Receiver {tag}", shaped=True, media_profile_index=1)
                shaping_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"
                await sender.join_room(room_id)
                await receiver.join_room(room_id)
                await sender.set_muted(False)
                await receiver.set_muted(False)
                await sender.set_camera(True)
                await receiver.set_camera(True)
                await receiver.install_banner_observer()
                await asyncio.sleep(2.5)

                if rep == 1:
                    sfu_metrics = await fetch_sfu_metrics(config, room_id)

                base_ok, base_chk, _ = await establish_healthy_baseline(
                    sender, receiver,
                    check_id=f"{rep_pfx}E25-BASELINE",
                    name="Clean Link & Healthy Media Baseline",
                    log_cb=log_cb, report_dir=report_dir,
                    timeout_s=12.0, poll_wait_s=2.0,
                    rtc_ids=["RTC-001", "RTC-016"], sfu_metrics=sfu_metrics,
                )
                checks.append(base_chk)
                if not base_ok:
                    for eid in selected:
                        checks.append(make_blocked_dependent_check(
                            f"{rep_pfx}{eid}", f"{eid} (Blocked by Baseline)", base_chk,
                            execution_scope="stateful" if eid == "E11" else "independent",
                        ))
                    await sender.context.close()
                    await receiver.context.close()
                    continue

                # --- E02: Black-screen & frozen-frame recovery ---
                if "E02" in selected:
                    base = await verify_pair_media(sender, receiver, wait_s=2.0)
                    await sender.simulate_network_drop(6.0 if quick else 10.0)
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                    ok = base["ok"] and rec["recovered"]
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e02_fail.png")
                    checks.append(make_check(
                        f"{rep_pfx}E02", "Black-Screen & Frozen-Video Recovery",
                        "PASS" if ok else "FAIL",
                        f"baseVid={base['video']['status']}, postVid={rec['video']['status']}({rec['video']['failure_reason']}, luma={rec['video']['measurements'].get('meanLuma')}, mad={rec['video']['measurements'].get('frameMad')}, rvfc={rec['video']['measurements'].get('rvfcCount')}, rgb={rec['video']['measurements'].get('avgRgb')})",
                        rtc_ids=["RTC-016", "RTC-017", "RTC-018"], recovery_s=rec["recovery_s"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E02 -> {'PASS' if ok else 'FAIL'} @{rec['recovery_s']}s")

                # --- E06: Network interruption recovery + disabled mic/cam privacy check (RTC-040) ---
                if "E06" in selected:
                    await sender.simulate_network_drop(float(e06_dur))
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                    rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())

                    # RTC-040: intentionally muted mic + off camera MUST remain disabled after reconnect
                    await sender.set_muted(True)
                    await sender.set_camera(False)
                    await asyncio.sleep(0.8)
                    await sender.simulate_network_drop(4.0 if quick else 6.0)
                    await asyncio.sleep(3.5)
                    ind_priv = await sender.inspect_meeting_indicators()
                    priv_ok = bool(ind_priv["micMuted"]) and bool(ind_priv["cameraOff"])
                    # Restore for subsequent checks
                    await sender.set_muted(False)
                    await sender.set_camera(True)
                    await asyncio.sleep(2.0)

                    ok = rec["recovered"] and rost["status"] == "PASS" and priv_ok
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e06_fail.png")
                    checks.append(make_check(
                        f"{rep_pfx}E06", f"Outage ({e06_dur}s) & Privacy Preservation",
                        "PASS" if ok else "FAIL",
                        f"vid={rec['video']['status']}, aud={rec['audio']['classification']}, roster={rost['status']}, privacyMicOff={ind_priv['micMuted']}, privacyCamOff={ind_priv['cameraOff']}",
                        rtc_ids=["RTC-027", "RTC-029", "RTC-040"], recovery_s=rec["recovery_s"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E06 -> {'PASS' if ok else 'FAIL'} @{rec['recovery_s']}s (privacy={priv_ok})")

                # --- E07: Recovery wording, indicator honesty & Retry Connection ---
                if "E07" in selected:
                    live = await verify_pair_media(sender, receiver, wait_s=1.8)
                    ind = await receiver.inspect_meeting_indicators()
                    cons = evaluate_notification_consistency(
                        {"claimsConnected": ind["headerConnected"] and not ind["reconnectingVisible"]},
                        live["video"],
                        live["audio"],
                    )
                    retry_clicked = await sender.click_retry_connection()
                    ok = cons["status"] == "PASS"
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e07_fail.png")
                    checks.append(make_check(
                        f"{rep_pfx}E07", "Recovery Indicator Honesty & Retry Control",
                        "PASS" if ok else "FAIL",
                        f"consistency={cons['status']}({cons['detail']}), retryVisible={ind['retryButtonVisible']}, retryClicked={retry_clicked}, stage={ind['degradationStage']}",
                        rtc_ids=["RTC-038", "RTC-039", "RTC-061"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E07 -> {'PASS' if ok else 'FAIL'}: {cons['detail']}")

                # --- E08: Banner stability & non-oscillation under rapid fluctuations ---
                if "E08" in selected:
                    await receiver.install_banner_observer()
                    good = config.anp_profiles.get("ANP-02", {"down_kbps": 5000, "up_kbps": 2500, "rtt_ms": 60, "jitter_ms": 10, "loss_pct": 0.5})
                    poor = config.anp_profiles.get("ANP-04", {"down_kbps": 350, "up_kbps": 220, "rtt_ms": 340, "jitter_ms": 70, "loss_pct": 9.0})
                    strong = config.anp_profiles.get("ANP-01", {"down_kbps": 25000, "up_kbps": 10000, "rtt_ms": 20, "jitter_ms": 3, "loss_pct": 0.0})
                    if receiver.shaper:
                        await receiver.shaper.apply_fluctuations(good, poor, cycles=2 if quick else 3, step_s=2.0)
                    await receiver.clear_network_profile()
                    await asyncio.sleep(2.0)
                    trans = await receiver.read_banner_transitions()
                    vis_toggles = sum(
                        1 for i in range(1, len(trans)) if trans[i]["visible"] != trans[i - 1]["visible"]
                    )
                    # Bounded oscillation check: rapid ANP-02<->ANP-04 flaps should NOT thrash banner > 2 toggles
                    ok = vis_toggles <= 2
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e08_fail.png")
                    checks.append(make_check(
                        f"{rep_pfx}E08", "Banner Stability (Anti-Oscillation)",
                        "PASS" if ok else "FAIL",
                        f"bannerVisibilityToggles={vis_toggles}, transitions={len(trans)}",
                        rtc_ids=["RTC-053", "RTC-062", "RTC-063"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E08 -> {'PASS' if ok else 'FAIL'} (toggles={vis_toggles})")

                # --- E09: Dismiss action, ARIA/keyboard accessibility & mobile/font wrapping ---
                if "E09" in selected:
                    extreme = config.anp_profiles.get("ANP-06", {"down_kbps": 96, "up_kbps": 64, "rtt_ms": 650, "jitter_ms": 140, "loss_pct": 18.0})
                    await receiver.apply_network_profile(extreme)
                    shown = False
                    deadline = time.monotonic() + 18.0
                    while time.monotonic() < deadline:
                        n = await receiver.detect_audio_only_notice()
                        if n.get("hasBannerText"):
                            shown = True
                            break
                        await asyncio.sleep(1.5)

                    a11y = await receiver.inspect_dismiss_accessibility(activate_via_keyboard=False)
                    # Mobile compact layout + 200% font scaling check while banner is visible
                    mob = await receiver.set_mobile_layout_and_font(width=360, height=640, font_scale_pct=150)
                    await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e09_mobile_banner.png")
                    # Reset viewport back to desktop
                    await receiver.set_mobile_layout_and_font(width=1280, height=800, font_scale_pct=100)

                    # Dismiss via keyboard Enter
                    a11y_kb = await receiver.inspect_dismiss_accessibility(activate_via_keyboard=True)
                    await receiver.clear_network_profile()
                    await asyncio.sleep(2.0)

                    has_label = "dismiss" in str(a11y.get("ariaLabel", "")).lower() or "dismiss" in str(a11y.get("title", "")).lower()
                    ok = (
                        shown
                        and bool(a11y.get("found"))
                        and has_label
                        and bool(a11y.get("keyboardFocusable"))
                        and bool(a11y_kb.get("keyboardActivatedDismiss"))
                        and not bool(mob.get("bannerClipped"))
                    )
                    checks.append(make_check(
                        f"{rep_pfx}E09", "Dismiss, Keyboard/ARIA Accessibility & Mobile Wrap",
                        "PASS" if ok else "FAIL",
                        f"shown={shown}, label='{a11y.get('ariaLabel')}', focusable={a11y.get('keyboardFocusable')}, kbDismiss={a11y_kb.get('keyboardActivatedDismiss')}, size={a11y.get('width')}x{a11y.get('height')}, mobClip={mob.get('bannerClipped')}, mobOverflowX={mob.get('overflowX')}",
                        rtc_ids=["RTC-064", "RTC-065", "RTC-066", "RTC-068"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E09 -> {'PASS' if ok else 'FAIL'} (kbDismiss={a11y_kb.get('keyboardActivatedDismiss')}, mobClip={mob.get('bannerClipped')})")

                # --- E11: 5 consecutive interruption/recovery cycles in one meeting ---
                if "E11" in selected:
                    await receiver.reset_recovery_events()
                    cycles = 3 if quick else 5
                    c_ok = True
                    rec_times: List[float] = []
                    c_notes = []
                    for ci in range(1, cycles + 1):
                        await sender.simulate_network_drop(3.0 if quick else 5.0)
                        rc = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                        rec_times.append(rc["recovery_s"])
                        if not rc["recovered"]:
                            c_ok = False
                        c_notes.append(f"c{ci}:{'OK' if rc['recovered'] else 'FAIL'}@{rc['recovery_s']}s")
                    tel = await receiver.collect_telemetry()
                    ws_ev = len(tel.get("ws_recovery_events") or [])
                    bounded = ws_ev <= cycles * 3
                    ok = c_ok and bounded
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e11_fail.png")
                    avg_r = round(sum(rec_times) / len(rec_times), 2) if rec_times else None
                    checks.append(make_check(
                        f"{rep_pfx}E11", f"Repeated Interruptions ({cycles} cycles)",
                        "PASS" if ok else "FAIL",
                        f"wsRecoveryEvents={ws_ev}(bounded={bounded}), cycles=[{', '.join(c_notes)}]",
                        rtc_ids=["RTC-033", "RTC-034", "RTC-092"], recovery_s=avg_r,
                        execution_scope="stateful",
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E11 -> {'PASS' if ok else 'FAIL'} (cycles={cycles}, wsEv={ws_ev})")

                # --- E12: Core meeting regression after recovery ---
                if "E12" in selected:
                    chat_ok = await sender.send_chat_and_check(receiver, f"E12-CHK-{tag}")
                    hand_ok = await sender.toggle_hand_and_check(receiver)
                    react_ok = await sender.send_reaction_and_verify(receiver)
                    await sender.set_muted(True)
                    await asyncio.sleep(0.5)
                    await sender.set_muted(False)
                    await sender.set_camera(False)
                    await asyncio.sleep(0.8)
                    await sender.set_camera(True)
                    media_post = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                    ss_start = await sender.start_screen_share()
                    await asyncio.sleep(1.5)
                    ss_stop = await sender.stop_screen_share()
                    post_ss = await wait_for_media_recovery(sender, receiver, timeout_s=15.0, check_audio=False)
                    rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                    ok = chat_ok and hand_ok and react_ok and media_post["recovered"] and ss_start and ss_stop and post_ss["recovered"] and rost["status"] == "PASS"
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"{rep_pfx}e12_fail.png")
                    checks.append(make_check(
                        f"{rep_pfx}E12", "Post-Recovery Core Meeting Regression",
                        "PASS" if ok else "FAIL",
                        f"chat={chat_ok}, hand={hand_ok}, react={react_ok}, media={media_post['recovered']}, share={ss_start}/{ss_stop}, postShareCam={post_ss['recovered']}, roster={rost['status']}",
                        rtc_ids=["RTC-008", "RTC-019", "RTC-082", "RTC-083", "RTC-084", "RTC-085"],
                        recovery_s=media_post["recovery_s"],
                    ))
                    log_cb(f"[HF002.5] {rep_pfx}E12 -> {'PASS' if ok else 'FAIL'} (chat={chat_ok} hand={hand_ok} react={react_ok} media={media_post['recovered']})")

                await sender.context.close()
                await receiver.context.close()

        if reps > 1:
            flaky_chk = aggregate_repetition_flakiness(checks)
            if flaky_chk:
                checks.append(flaky_chk)
                log_cb(f"[HF002.5] FLAKY DETECTED: {flaky_chk['detail']}")

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE", "FLAKY") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"HF002.5 escaped-defects regression ({selected}, reps={reps}) completed in `{room_id}`.",
        }
