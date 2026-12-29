"""Advanced Linux NetEm Suite: baseline gate, 12-ping probe, clean-link checks & 3..60s outage matrix."""

from __future__ import annotations

import asyncio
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

ALL_NET_TESTS = [
    "asym_up",
    "asym_down",
    "high_latency",
    "high_jitter",
    "combined",
    "gradual_ramp",
    "rapid_fluct",
    "outage_matrix",
    "repeated_outages",
]


class AdvancedNetEmRecoveryScenario(BaseScenario):
    id = "advanced_netem_recovery"
    name = "Advanced Network Impairment & Outage Matrix (3s–60s)"
    category = "browser"
    description = (
        "Tests asymmetric upload/download loss, high latency (0% loss), high jitter, combined impairment, "
        "gradual ramp down/up, rapid fluctuations, and 3/5/10/15/20/30/60s outages with mandatory baseline "
        "gating, clean-link verification, 12-ping + tc qdisc probes, and full media attribution."
    )
    default_options = {
        "quick_mode": False,
        "selected_tests": list(ALL_NET_TESTS),
        "outage_durations": [3, 5, 10, 15, 20, 30, 60],
        "impairment_direction": "both",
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
                "checks": [make_check("ADVNET-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRASTRUCTURE_ERROR")],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        raw_sel = options.get("selected_tests")
        if isinstance(raw_sel, str) and raw_sel.strip():
            selected = [x.strip() for x in raw_sel.split(",") if x.strip()]
        elif isinstance(raw_sel, list) and raw_sel:
            selected = [str(x).strip() for x in raw_sel if str(x).strip()]
        else:
            selected = list(ALL_NET_TESTS)
        selected = [s for s in selected if s in ALL_NET_TESTS] or list(ALL_NET_TESTS)

        outages = parse_outage_durations(options, [3, 5] if quick else [3, 5, 10, 15, 20, 30, 60])
        direction = str(options.get("impairment_direction") or "both").lower()

        room_id, iso_mode = resolve_isolated_room(config, options, "advnet")
        tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        outage_results: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"AdvNet Sender {tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"AdvNet Receiver {tag}", shaped=True, media_profile_index=1)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await asyncio.sleep(2.5)
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            # QA-01: Mandatory healthy media baseline gate
            base_ok, base_chk, _ = await establish_healthy_baseline(
                sender,
                receiver,
                check_id="ADV-BASELINE",
                name="Clean Link & Healthy Media Baseline",
                log_cb=log_cb,
                report_dir=report_dir,
                timeout_s=12.0,
                poll_wait_s=2.2,
                rtc_ids=["RTC-001", "RTC-016"],
                sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)

            if not base_ok:
                for sel in selected:
                    checks.append(make_blocked_dependent_check(
                        f"ADV-BLK-{sel.upper()}", f"{sel} (Blocked by Baseline)", base_chk,
                        execution_scope="stateful" if sel == "repeated_outages" else "independent",
                    ))
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "outage_results": outage_results,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"Advanced NetEm stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}`.",
                }

            async def _impair_and_verify(
                cid: str,
                name: str,
                prof: Dict[str, Any],
                rtc_ids: List[str],
                *,
                target: str = "receiver",
                check_no_ao_banner: bool = False,
            ) -> None:
                peer = sender if target == "sender" else receiver
                clean_pre = await peer.shaper.clear_shaping(verify=True) if peer.shaper else {"clean": True}
                if clean_pre and not clean_pre.get("clean", True):
                    checks.append(make_check(
                        cid, name, "FAIL", f"Pre-test link not clean: {clean_pre.get('reason')}",
                        rtc_ids=rtc_ids, failure_class="NETWORK_SIMULATION_ERROR",
                    ))
                    return

                await peer.apply_network_profile(prof)
                probe = await peer.shaper.measure_link_probe(count=12) if peer.shaper else {"verified_effective": False}
                net_ok = (not (peer.shaper and peer.shaper.use_netem)) or bool(probe.get("verified_effective"))
                await asyncio.sleep(2.5 if quick else 4.0)
                host_res = capture_host_resources()
                during = await verify_pair_media(
                    sender, receiver, wait_s=2.0, check_video=True, check_audio=True,
                    sfu_metrics=sfu_metrics, net_probe=probe,
                    require_net_probe=bool(peer.shaper and peer.shaper.use_netem),
                    host_resources=host_res,
                )
                notice = await receiver.detect_audio_only_notice()
                clean_post = await peer.shaper.clear_shaping(verify=True) if peer.shaper else {"clean": True}
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                banner_ok = (not check_no_ao_banner) or (not bool(notice.get("hasBannerText")))
                ok = net_ok and during["audio"]["status"] == "PASS" and rec["recovered"] and banner_ok
                st = "PASS" if ok else ("FAIL" if not net_ok else rec.get("attributed_status", "FAIL"))
                fc = "NONE" if ok else ("NETWORK_SIMULATION_ERROR" if not net_ok else rec.get("failure_class", "APP_DEFECT"))
                if not ok:
                    await receiver.screenshot(report_dir / "screenshots" / f"{cid.lower()}_fail.png")
                det = (
                    f"probeRtt={probe.get('avg_rtt_ms')}ms(loss={probe.get('loss_pct')}%, jit={probe.get('jitter_mdev_ms')}ms, ver={probe.get('verified_effective')}), "
                    f"postClean={clean_post.get('clean') if clean_post else True}, "
                    f"duringAud={during['audio']['classification']}, duringVid={during['video']['status']}, "
                    f"banner={notice.get('hasBannerText')}, recVid={rec['video']['status']}, recAud={rec['audio']['classification']} "
                    f"| {rec.get('diag_summary', '')}"
                )
                checks.append(make_check(
                    cid, name, st, det, rtc_ids=rtc_ids, failure_class=fc,
                    recovery_s=rec["recovery_s"], diagnostics=rec.get("diagnostics"),
                ))
                log_cb(f"[AdvNet] {cid} -> {st} ({fc}) @{rec['recovery_s']}s: {det}")

            if "asym_up" in selected:
                await _impair_and_verify(
                    "ADV-ASYM-UP", "Asymmetric Uplink Loss (8% up / 0% down)",
                    {"direction": "uplink", "up_kbps": 600, "up_rtt_ms": 50, "up_jitter_ms": 15, "up_loss_pct": 8.0},
                    ["RTC-049"], target="sender",
                )
            if "asym_down" in selected:
                await _impair_and_verify(
                    "ADV-ASYM-DOWN", "Asymmetric Downlink Loss (8% down / 0% up)",
                    {"direction": "downlink", "down_kbps": 800, "down_rtt_ms": 50, "down_jitter_ms": 15, "down_loss_pct": 8.0},
                    ["RTC-050"], target="receiver",
                )
            if "high_latency" in selected:
                await _impair_and_verify(
                    "ADV-HIGH-LAT", "High Latency (320ms RTT, 0% loss)",
                    {"direction": direction, "down_kbps": 5000, "up_kbps": 2500, "rtt_ms": 320, "jitter_ms": 5, "loss_pct": 0.0},
                    ["RTC-051"], target="receiver", check_no_ao_banner=True,
                )
            if "high_jitter" in selected:
                await _impair_and_verify(
                    "ADV-HIGH-JIT", "High Jitter (120ms jitter, 1% loss)",
                    {"direction": direction, "down_kbps": 3000, "up_kbps": 1500, "rtt_ms": 100, "jitter_ms": 120, "loss_pct": 1.0},
                    ["RTC-052"], target="receiver",
                )
            if "combined" in selected:
                await _impair_and_verify(
                    "ADV-COMBINED", "Combined Impairment (Loss + Latency + Jitter)",
                    {"direction": direction, "down_kbps": 500, "up_kbps": 350, "rtt_ms": 280, "jitter_ms": 60, "loss_pct": 7.0},
                    ["RTC-054"], target="receiver",
                )
            if "gradual_ramp" in selected and receiver.shaper:
                seq_down = [config.anp_profiles[k] for k in ("ANP-01", "ANP-02", "ANP-03", "ANP-04")]
                seq_up = list(reversed(seq_down))
                await receiver.shaper.apply_gradual_ramp(seq_down + seq_up, step_s=2.0 if quick else 3.5)
                await receiver.shaper.clear_shaping(verify=True)
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                st = "PASS" if rec["recovered"] else rec.get("attributed_status", "FAIL")
                fc = "NONE" if rec["recovered"] else rec.get("failure_class", "APP_DEFECT")
                checks.append(make_check(
                    "ADV-RAMP", "Gradual Degradation & Recovery Ramp",
                    st, f"vid={rec['video']['status']}, aud={rec['audio']['classification']} | {rec.get('diag_summary', '')}",
                    rtc_ids=["RTC-047", "RTC-048"], failure_class=fc, recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"),
                ))
            if "rapid_fluct" in selected and receiver.shaper:
                await receiver.install_banner_observer()
                await receiver.shaper.apply_fluctuations(
                    config.anp_profiles["ANP-01"], config.anp_profiles["ANP-04"],
                    cycles=2 if quick else 4, step_s=1.8 if quick else 2.5,
                )
                await receiver.shaper.clear_shaping(verify=True)
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                trans = await receiver.read_banner_transitions()
                toggles = sum(1 for i in range(1, len(trans)) if trans[i]["visible"] != trans[i - 1]["visible"])
                ok = rec["recovered"] and toggles <= 4
                st = "PASS" if ok else rec.get("attributed_status", "FAIL")
                fc = "NONE" if ok else rec.get("failure_class", "APP_DEFECT")
                checks.append(make_check(
                    "ADV-FLUCT", "Rapid Network Fluctuations",
                    st, f"bannerToggles={toggles}, vid={rec['video']['status']}, aud={rec['audio']['classification']} | {rec.get('diag_summary', '')}",
                    rtc_ids=["RTC-053", "RTC-063"], failure_class=fc, recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"),
                ))
            if "outage_matrix" in selected:
                for d_sec in outages:
                    if sender.shaper:
                        await sender.shaper.clear_shaping(verify=True)
                    if receiver.shaper:
                        await receiver.shaper.clear_shaping(verify=True)
                    await asyncio.sleep(1.5)
                    log_cb(f"[AdvNet] Blackout {d_sec}s ({shaping_mode})...")
                    mode = await sender.simulate_network_drop(float(d_sec))
                    await sender.click_retry_connection()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=max(30.0, d_sec * 0.8 + 15.0))
                    rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                    ok = rec["recovered"] and rost["status"] == "PASS"
                    st = "PASS" if ok else rec.get("attributed_status", "FAIL")
                    fc = "NONE" if ok else rec.get("failure_class", "APP_DEFECT")
                    if not ok:
                        await receiver.screenshot(report_dir / "screenshots" / f"adv_outage_{d_sec}s_fail.png")
                    rtc_id = {3: "RTC-026", 5: "RTC-027", 10: "RTC-028", 15: "RTC-029", 20: "RTC-030", 30: "RTC-031", 60: "RTC-032"}.get(d_sec, "RTC-029")
                    outage_results.append({
                        "duration_s": d_sec, "drop_mode": mode, "status": st, "failure_class": fc,
                        "signaling_ok": True, "producer_ok": rec["metrics"]["tx_audio_delta"] > 0,
                        "rx_packets_delta": rec["metrics"]["rx_audio_delta"],
                        "rx_video_delta": rec["metrics"]["rx_video_delta"],
                        "playback_fault": rec["audio"]["classification"],
                        "duplicates": 0 if rost["status"] == "PASS" else 1,
                        "recovery_s": rec["recovery_s"],
                    })
                    checks.append(make_check(
                        f"ADV-DROP-{d_sec}S", f"Blackout {d_sec}s Recovery",
                        st,
                        f"mode={mode}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, roster={rost['status']} | {rec.get('diag_summary', '')}",
                        rtc_ids=[rtc_id], failure_class=fc, recovery_s=rec["recovery_s"],
                        diagnostics=rec.get("diagnostics"),
                    ))
            if "repeated_outages" in selected:
                cycles = 3 if quick else 5
                rep_ok = True
                notes = []
                for ci in range(1, cycles + 1):
                    await sender.simulate_network_drop(4.0 if quick else 10.0)
                    rc = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                    if not rc["recovered"]:
                        rep_ok = False
                    notes.append(f"c{ci}:{'OK' if rc['recovered'] else 'FAIL'}@{rc['recovery_s']}s")
                checks.append(make_check(
                    "ADV-REP-LONG", f"Repeated Prolonged Interruptions ({cycles} cycles)",
                    "PASS" if rep_ok else "FAIL", f"cycles=[{', '.join(notes)}]",
                    rtc_ids=["RTC-034", "RTC-093", "RTC-094"], execution_scope="stateful",
                ))

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "outage_results": outage_results,
            "sfu_metrics": sfu_metrics,
            "summary": f"Advanced NetEm suite ({shaping_mode}) ran {len(checks)} checks in `{room_id}`.",
        }
