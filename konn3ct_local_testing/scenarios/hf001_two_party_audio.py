"""HF001.1 [HOTFIX-001] Upgraded Two-Party Audio Reliability & Signal Verification Suite."""

from __future__ import annotations

import asyncio
import datetime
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
    make_check,
    parse_outage_durations,
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)


class HF001TwoPartyAudioScenario(BaseScenario):
    id = "hf001_two_party_audio"
    name = "HF001.1 Comprehensive Audio Reliability & Signal Verification"
    category = "browser"
    description = (
        "Tests NS ON/OFF two-way audio with distinct speech-band tones, Web Audio RMS/FFT verification, "
        "single & rapid mute/unmute, UI churn AudioRenderer isolation, tab backgrounding, screen share continuity, "
        "and real Linux NetEm outages. Flags physical BT/mobile cases PENDING HUMAN DEVICE TEST."
    )
    default_options = {
        "quick_mode": False,
        "noise_suppression_modes": ["on", "off"],
        "outage_durations": [5, 15, 30],
    }

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        quick = bool(options.get("quick_mode", False))
        ns_modes = options.get("noise_suppression_modes") or ["on", "off"]
        if quick and not options.get("outage_durations"):
            drop_durations = [3, 5]
        else:
            drop_durations = parse_outage_durations(options, [3, 5] if quick else [5, 15, 30])
        sample_wait = 1.8 if quick else 3.0
        bg_wait = 3.0 if quick else 12.0

        log_cb(f"[HF001.1] Pre-flight health check on env={config.env} ({config.frontend_url} / {config.api_url})...")
        health = await preflight_check(config)
        if not health["ok"]:
            err_msg = "; ".join(health["errors"]) or "Preflight failed"
            log_cb(f"[HF001.1] PREFLIGHT BLOCKED: {err_msg}")
            return {
                "status": "BLOCKED",
                "room_id": config.room,
                "checks": [make_check("HF001-PRE", "Preflight Health", "BLOCKED", err_msg, failure_class="INFRA_FAILURE")],
                "matrix": [],
                "rca_rows": [],
                "sfu_metrics": {"status": "skipped_preflight"},
                "summary": f"Blocked during preflight: {err_msg}",
            }

        room_id, iso_mode = resolve_isolated_room(config, options, "hf001")

        checks: List[Dict[str, Any]] = []
        matrix_rows: List[Dict[str, Any]] = []
        rca_rows: List[Dict[str, Any]] = []
        per_mode_results: Dict[str, Dict[str, Dict[str, Any]]] = {}
        sfu_snapshot: Dict[str, Any] = {"status": "not_queried"}
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            for mode in ns_modes:
                ns_enabled = str(mode).lower() == "on"
                mode_label = "NS ON" if ns_enabled else "NS OFF"
                run_tag = uuid.uuid4().hex[:4]
                log_cb(f"[HF001.1] === Pass: {mode_label} (room={room_id}, tag={run_tag}) ===")

                sender = await harness.create_participant(f"HF001 Sender {run_tag}", shaped=True, media_profile_index=0)
                receiver = await harness.create_participant(f"HF001 Receiver {run_tag}", shaped=True, media_profile_index=1)
                shaping_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"

                mode_res: Dict[str, Dict[str, Any]] = {}
                per_mode_results[mode] = mode_res

                await sender.join_room(room_id)
                await receiver.join_room(room_id)
                await sender.set_muted(False)
                await receiver.set_muted(False)
                await sender.set_camera(True)
                await receiver.set_camera(True)
                ns_apply = await sender.set_noise_suppression(ns_enabled)
                await asyncio.sleep(2.5)

                # S1: Bidirectional baseline audio signal verification (not packets only!)
                fwd = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=True, check_audio=True)
                rev = await verify_pair_media(receiver, sender, wait_s=sample_wait, check_video=False, check_audio=True)
                s1_ok = fwd["ok"] and rev["ok"]
                s1_detail = (
                    f"fwdAud={fwd['audio']['classification']}(rms={fwd['audio']['measurements'].get('maxRms')}, "
                    f"hz={fwd['audio']['measurements'].get('dominantHz')}) | "
                    f"revAud={rev['audio']['classification']} | "
                    f"fwdVid={fwd['video']['status']}({fwd['video']['failure_reason']}) | ns={ns_apply.get('method')}"
                )
                mode_res["1"] = {"pass": s1_ok, "notes": s1_detail, "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S1", f"Baseline 2-Way Audio ({mode_label})",
                    "PASS" if s1_ok else fwd.get("attributed_status", "FAIL"),
                    f"{s1_detail} | {fwd.get('diag_summary', '')}",
                    rtc_ids=["RTC-001", "RTC-007", "RTC-010"],
                    failure_class="NONE" if s1_ok else fwd.get("failure_class", "APP_DEFECT"),
                    diagnostics=fwd.get("diagnostics"),
                ))
                rca_rows.append(_rca_row(f"1. Baseline ({mode_label})", fwd, sfu_snapshot))
                log_cb(f"[HF001.1] [{mode_label}] S1 -> {'PASS' if s1_ok else 'FAIL'}: {s1_detail}")
                await receiver.screenshot(report_dir / "screenshots" / f"hf001_s1_{mode}.png")
                if mode == ns_modes[0]:
                    sfu_snapshot = await fetch_sfu_metrics(config, room_id)

                # S2: Mute -> verify silence -> rapid toggles -> unmute -> verify signal returns
                await sender.set_muted(True)
                await asyncio.sleep(0.8)
                for _ in range(4):
                    await sender.toggle_mute()
                    await asyncio.sleep(0.25)
                await sender.set_muted(False)
                await asyncio.sleep(1.2)
                s2 = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                s2_ok = s2["audio"]["status"] == "PASS"
                s2_detail = f"{s2['audio']['classification']} (rms={s2['audio']['measurements'].get('maxRms')}, hz={s2['audio']['measurements'].get('dominantHz')})"
                mode_res["2"] = {"pass": s2_ok, "notes": s2_detail, "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S2", f"Single & Rapid Mute/Unmute ({mode_label})",
                    "PASS" if s2_ok else "FAIL", s2_detail, rtc_ids=["RTC-008", "RTC-009"],
                ))
                rca_rows.append(_rca_row(f"2. Mute/Unmute ({mode_label})", s2, sfu_snapshot))
                log_cb(f"[HF001.1] [{mode_label}] S2 -> {'PASS' if s2_ok else 'FAIL'}: {s2_detail}")

                # S3: UI Churn AudioRenderer isolation
                await receiver.reset_audio_play_counter()
                await receiver.trigger_ui_churn([f"HF001-churn-{run_tag}-1", f"HF001-churn-{run_tag}-2"])
                s3 = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                spurious = int(s3["metrics"]["receiver"].get("audio_play_calls", 0))
                s3_ok = s3["audio"]["status"] == "PASS" and spurious == 0
                s3_detail = f"{s3['audio']['classification']}; spurious AudioRenderer.play()={spurious}"
                mode_res["3"] = {"pass": s3_ok, "notes": s3_detail, "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S3", f"UI Churn AudioRenderer Isolation ({mode_label})",
                    "PASS" if s3_ok else "FAIL", s3_detail, rtc_ids=["RTC-083", "RTC-084"],
                ))
                log_cb(f"[HF001.1] [{mode_label}] S3 -> {'PASS' if s3_ok else 'FAIL'}: {s3_detail}")

                # S4: Sender Tab Background
                await sender.background_tab(bg_wait)
                s4 = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                s4_ok = s4["audio"]["status"] == "PASS"
                mode_res["4"] = {"pass": s4_ok, "notes": s4["audio"]["classification"], "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S4", f"Sender Tab BG {int(bg_wait)}s ({mode_label})",
                    "PASS" if s4_ok else "FAIL", s4["audio"]["classification"], rtc_ids=["RTC-074"],
                ))

                # S5: Receiver Tab Background
                await receiver.background_tab(bg_wait)
                s5 = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                s5_ok = s5["audio"]["status"] == "PASS"
                mode_res["5"] = {"pass": s5_ok, "notes": s5["audio"]["classification"], "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S5", f"Receiver Tab BG {int(bg_wait)}s ({mode_label})",
                    "PASS" if s5_ok else "FAIL", s5["audio"]["classification"], rtc_ids=["RTC-074"],
                ))

                # S7: Screen Share start/stop audio continuity
                started_ss = await sender.start_screen_share()
                await asyncio.sleep(1.5)
                s7_on = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                await sender.stop_screen_share()
                await asyncio.sleep(1.2)
                s7_off = await verify_pair_media(sender, receiver, wait_s=sample_wait, check_video=False, check_audio=True)
                s7_ok = started_ss and s7_on["audio"]["status"] == "PASS" and s7_off["audio"]["status"] == "PASS"
                s7_detail = f"btn={started_ss}, during={s7_on['audio']['classification']}, after={s7_off['audio']['classification']}"
                mode_res["7"] = {"pass": s7_ok, "notes": s7_detail, "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                checks.append(make_check(
                    f"HF001-{mode.upper()}-S7", f"Screen Share Audio Continuity ({mode_label})",
                    "PASS" if s7_ok else "FAIL", s7_detail, rtc_ids=["RTC-079", "RTC-082"],
                ))

                # S8: Real Linux NetEm outages + recovery duration
                drop_notes = []
                s8_ok = True
                for drop_s in drop_durations:
                    d_mode = await sender.simulate_network_drop(float(drop_s))
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0, check_video=False, check_audio=True)
                    if not rec["recovered"]:
                        s8_ok = False
                        await receiver.screenshot(report_dir / "screenshots" / f"hf001_fail_drop_{mode}_{drop_s}s.png")
                    drop_notes.append(f"{drop_s}s({d_mode}):{'OK' if rec['recovered'] else rec['audio']['classification']}@{rec['recovery_s']}s")
                    checks.append(make_check(
                        f"HF001-{mode.upper()}-DROP-{drop_s}S", f"NetEm Drop {drop_s}s ({mode_label})",
                        "PASS" if rec["recovered"] else "FAIL",
                        f"mode={d_mode}, audio={rec['audio']['classification']}, rms={rec['audio']['measurements'].get('maxRms')}",
                        rtc_ids=["RTC-027" if drop_s == 5 else "RTC-029" if drop_s == 15 else "RTC-031" if drop_s == 30 else "RTC-026"],
                        recovery_s=rec["recovery_s"],
                    ))
                mode_res["8"] = {"pass": s8_ok, "notes": "; ".join(drop_notes), "ts": datetime.datetime.now().strftime("%H:%M:%S")}
                log_cb(f"[HF001.1] [{mode_label}] S8 -> {'PASS' if s8_ok else 'FAIL'}: {mode_res['8']['notes']}")

                await sender.context.close()
                await receiver.context.close()

        # Physical device checks explicitly flagged PENDING HUMAN DEVICE TEST
        checks.append(make_check(
            "HF001-S6", "Bluetooth Headset Switch", "PENDING HUMAN DEVICE TEST",
            "Requires physical Bluetooth audio hardware.", rtc_ids=["RTC-011", "RTC-012"],
        ))
        checks.append(make_check(
            "HF001-S9", "Mobile Web / Android / iOS Audio Lifecycle", "PENDING HUMAN DEVICE TEST",
            "Requires real mobile devices & carriers.", rtc_ids=["RTC-006", "RTC-072", "RTC-073"],
        ))

        for num, label in (
            ("1", "Baseline two-way speech"),
            ("2", "Mute/unmute + rapid toggles"),
            ("3", "UI churn AudioRenderer isolation"),
            ("4", "Sender tab background"),
            ("5", "Receiver tab background"),
            ("6", "Bluetooth device switch"),
            ("7", "Screen share audio continuity"),
            ("8", "NetEm drop & reconnect"),
            ("9", "Mobile Web / Android / iOS"),
        ):
            if num in ("6", "9"):
                matrix_rows.append({"num": num, "scenario": label, "ns_on": "PENDING HUMAN DEVICE TEST", "ns_off": "PENDING HUMAN DEVICE TEST"})
            else:
                on_r = per_mode_results.get("on", {}).get(num)
                off_r = per_mode_results.get("off", {}).get(num)
                matrix_rows.append({
                    "num": num,
                    "scenario": label,
                    "ns_on": f"{'PASS' if on_r['pass'] else 'FAIL'} — {on_r['notes']}" if on_r else "SKIPPED",
                    "ns_off": f"{'PASS' if off_r['pass'] else 'FAIL'} — {off_r['notes']}" if off_r else "SKIPPED",
                })

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        status = "FAIL" if any_fail else "PASS (PENDING HUMAN DEVICE TEST)"
        return {
            "status": status,
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "matrix": matrix_rows,
            "rca_rows": rca_rows,
            "sfu_metrics": sfu_snapshot,
            "summary": f"HF001.1 verified audio signal & recovery ({shaping_mode}) in `{room_id}`. S6 & S9 remain PENDING HUMAN DEVICE TEST.",
        }


def _rca_row(label: str, res: Dict[str, Any], sfu: Dict[str, Any]) -> Dict[str, Any]:
    m = res["metrics"]
    return {
        "scenario": label,
        "mic_moving": "Yes" if m["tx_audio_delta"] > 0 else "No",
        "outbound_delta": f"+{m['tx_audio_delta']} pkts",
        "sfu_state": sfu.get("status", "not_queried"),
        "inbound_delta": f"+{m['rx_audio_delta']} pkts",
        "playback_state": f"rms={res['audio']['measurements'].get('maxRms', 0)}",
        "classification": res["audio"]["classification"],
    }
