"""HF001.1 [HOTFIX-001] Live Two-Party Audio Reproduction & Telemetry Suite."""

from __future__ import annotations

import asyncio
import datetime
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, classify_audio_fault
from core.config import TargetConfig
from core.health import preflight_check
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import BaseScenario, LogCallback, measure_audio_window


class HF001TwoPartyAudioScenario(BaseScenario):
    id = "hf001_two_party_audio"
    name = "HF001.1 Two-Party Audio Reproduction & Telemetry"
    category = "browser"
    description = (
        "Automated staging/local reproduction suite for HF001.1 across Noise Suppression ON & OFF: "
        "baseline speech, rapid mute/unmute, UI churn AudioRenderer isolation, tab backgrounding, "
        "screen share layout remount, CDP network drops, and root-cause separation."
    )
    default_options = {
        "quick_mode": False,
        "noise_suppression_modes": ["on", "off"],
        "network_drop_durations": [5, 15, 30],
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
        drop_durations = [3, 5] if quick else list(options.get("network_drop_durations") or [5, 15, 30])
        sample_wait = 2.0 if quick else 3.5
        bg_wait = 3.0 if quick else 15.0

        log_cb(f"[HF001.1] Pre-flight health check on env={config.env} ({config.frontend_url} / {config.api_url})...")
        health = await preflight_check(config)
        if not health["ok"]:
            err_msg = "; ".join(health["errors"]) or "Preflight failed"
            log_cb(f"[HF001.1] PREFLIGHT FAILED: {err_msg}")
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "preflight": health,
                "matrix": [],
                "rca_rows": [],
                "baseline_summary": {},
                "sfu_metrics": {},
                "summary": f"Blocked during preflight health check: {err_msg}",
                "follow_ups": "Ensure target frontend and signaling API both return HTTP 200.",
            }
        log_cb(f"[HF001.1] Preflight HTTP 200 OK (frontend={health['frontend_status']}, api={health['api_status']}).")

        room_id = options.get("room") or config.room or f"playwright-hf001-{uuid.uuid4().hex[:6]}"
        # Append unique run suffix if default room was left static so prior room state doesn't interfere
        if room_id in ("dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-hf001-{uuid.uuid4().hex[:6]}"

        per_mode_results: Dict[str, Dict[str, Dict[str, Any]]] = {}
        rca_rows: List[Dict[str, Any]] = []
        baseline_summary: Dict[str, Any] = {
            "connect_audio": "PENDING",
            "audio_isolation": "PENDING",
            "baseline_play_count": 0,
            "churn_play_delta": 0,
            "console_errors": 0,
            "page_errors": 0,
        }
        sfu_snapshot: Dict[str, Any] = {"status": "not_queried", "note": ""}

        async with BrowserHarness(config) as harness:
            for mode in ns_modes:
                ns_enabled = str(mode).lower() == "on"
                mode_label = "NS ON" if ns_enabled else "NS OFF"
                log_cb(f"[HF001.1] === Starting Pass: Noise Suppression {mode_label} (room: {room_id}) ===")

                sender = await harness.create_participant(f"HF001 Sender ({mode_label})")
                receiver = await harness.create_participant(f"HF001 Receiver ({mode_label})")

                mode_res: Dict[str, Dict[str, Any]] = {}
                per_mode_results[mode] = mode_res

                await sender.join_room(room_id)
                await receiver.join_room(room_id)
                log_cb(f"[HF001.1] Both browsers joined room '{room_id}'. Applying Noise Suppression={ns_enabled}...")

                # Ensure Sender & Receiver unmuted for live two-way audio
                await sender.set_muted(False)
                await receiver.set_muted(False)
                ns_apply = await sender.set_noise_suppression(ns_enabled)
                await asyncio.sleep(2.5)

                # --- Scenario 1: Baseline two-way speech ---
                s_delta, r_delta, s_tel, r_tel = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                fault = classify_audio_fault(s_delta, r_delta, r_tel, s_tel)
                s1_pass = fault == "Healthy (No Fault)"
                mode_res["1"] = {
                    "pass": s1_pass,
                    "notes": f"{fault} (tx+={s_delta}, rx+={r_delta}, ns={ns_apply.get('method')})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"1. Baseline ({mode_label})", s_delta, r_delta, s_tel, r_tel, sfu_snapshot, fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S1 Baseline -> {mode_res['1']['notes']}")

                if mode == ns_modes[0]:
                    baseline_summary["connect_audio"] = "PASS" if s1_pass else "FAIL"
                    baseline_summary["baseline_play_count"] = r_tel.get("audio_play_calls", 0)
                    await receiver.screenshot(report_dir / "screenshots" / f"s1_baseline_{mode}.png")

                # Query SFU metrics while active
                if mode == ns_modes[0]:
                    sfu_snapshot = await fetch_sfu_metrics(config, room_id)
                    log_cb(f"[HF001.1] SFU Metrics status: {sfu_snapshot.get('status')}")

                # --- Scenario 2: Mute -> Unmute (single + rapid toggles) ---
                await sender.set_muted(True)
                await asyncio.sleep(0.5)
                for _ in range(4):
                    await sender.toggle_mute()
                    await asyncio.sleep(0.25)
                await sender.set_muted(False)
                await asyncio.sleep(1.0)
                s_delta, r_delta, s_tel, r_tel = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                fault = classify_audio_fault(s_delta, r_delta, r_tel, s_tel)
                s2_pass = fault == "Healthy (No Fault)"
                mode_res["2"] = {
                    "pass": s2_pass,
                    "notes": f"{fault} after 1+4 toggles (tx+={s_delta}, rx+={r_delta})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"2. Mute/Unmute ({mode_label})", s_delta, r_delta, s_tel, r_tel, sfu_snapshot, fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S2 Mute/Unmute -> {mode_res['2']['notes']}")

                # --- Scenario 3: UI Churn (AudioRenderer isolation check) ---
                await receiver.reset_audio_play_counter()
                await receiver.trigger_ui_churn(["HF001 UI churn check 1", "HF001 UI churn check 2"])
                s_delta, r_delta, s_tel, r_tel = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                spurious_plays = int(r_tel.get("audio_play_calls", 0))
                fault = classify_audio_fault(s_delta, r_delta, r_tel, s_tel)
                s3_pass = (fault == "Healthy (No Fault)") and (spurious_plays == 0)
                mode_res["3"] = {
                    "pass": s3_pass,
                    "notes": f"{fault}; spurious AudioRenderer.play()={spurious_plays} (tx+={s_delta}, rx+={r_delta})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                if mode == ns_modes[0]:
                    baseline_summary["churn_play_delta"] = spurious_plays
                    baseline_summary["audio_isolation"] = "PASS" if spurious_plays == 0 else "FAIL"
                rca_rows.append(
                    _make_rca_row(f"3. UI Churn ({mode_label})", s_delta, r_delta, s_tel, r_tel, sfu_snapshot, fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S3 UI Churn -> {mode_res['3']['notes']}")

                # --- Scenario 4: Tab Background -> Return (Sender) ---
                await sender.background_tab(bg_wait)
                s_delta, r_delta, s_tel, r_tel = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                fault = classify_audio_fault(s_delta, r_delta, r_tel, s_tel)
                s4_pass = fault == "Healthy (No Fault)"
                mode_res["4"] = {
                    "pass": s4_pass,
                    "notes": f"{fault} after {int(bg_wait)}s sender bg (tx+={s_delta}, rx+={r_delta})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"4. Sender BG ({mode_label})", s_delta, r_delta, s_tel, r_tel, sfu_snapshot, fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S4 Sender BG -> {mode_res['4']['notes']}")

                # --- Scenario 5: Tab Background -> Return (Receiver) ---
                await receiver.background_tab(bg_wait)
                s_delta, r_delta, s_tel, r_tel = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                fault = classify_audio_fault(s_delta, r_delta, r_tel, s_tel)
                s5_pass = fault == "Healthy (No Fault)"
                mode_res["5"] = {
                    "pass": s5_pass,
                    "notes": f"{fault} after {int(bg_wait)}s receiver bg (tx+={s_delta}, rx+={r_delta})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"5. Receiver BG ({mode_label})", s_delta, r_delta, s_tel, r_tel, sfu_snapshot, fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S5 Receiver BG -> {mode_res['5']['notes']}")

                # --- Scenario 7: Screen Share Start & Stop ---
                started_ss = await sender.start_screen_share()
                await asyncio.sleep(1.5)
                s_delta_on, r_delta_on, s_tel_on, r_tel_on = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                await sender.screenshot(report_dir / "screenshots" / f"s7_screenshare_{mode}.png")
                await sender.stop_screen_share()
                await asyncio.sleep(1.0)
                s_delta_off, r_delta_off, s_tel_off, r_tel_off = await measure_audio_window(
                    sender, receiver, wait_s=sample_wait
                )
                fault_ss = classify_audio_fault(s_delta_off, r_delta_off, r_tel_off, s_tel_off)
                s7_pass = (
                    (classify_audio_fault(s_delta_on, r_delta_on, r_tel_on, s_tel_on) == "Healthy (No Fault)")
                    and (fault_ss == "Healthy (No Fault)")
                )
                mode_res["7"] = {
                    "pass": s7_pass,
                    "notes": f"btn={started_ss}, {fault_ss} (during rx+={r_delta_on}, after rx+={r_delta_off})",
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"7. Screen Share ({mode_label})", s_delta_off, r_delta_off, s_tel_off, r_tel_off, sfu_snapshot, fault_ss)
                )
                log_cb(f"[HF001.1] [{mode_label}] S7 Screen Share -> {mode_res['7']['notes']}")

                # --- Scenario 8: Network Drop & Reconnect ---
                drop_results = []
                s8_pass = True
                last_s_tel, last_r_tel = s_tel_off, r_tel_off
                last_sd, last_rd, last_fault = s_delta_off, r_delta_off, "Healthy (No Fault)"
                for drop_s in drop_durations:
                    await sender.simulate_network_drop(float(drop_s))
                    await asyncio.sleep(2.5)
                    sd, rd, st, rt = await measure_audio_window(sender, receiver, wait_s=sample_wait)
                    fl = classify_audio_fault(sd, rd, rt, st)
                    ok = fl == "Healthy (No Fault)"
                    if not ok:
                        s8_pass = False
                    drop_results.append(f"{drop_s}s:{'OK' if ok else fl}")
                    last_s_tel, last_r_tel, last_sd, last_rd, last_fault = st, rt, sd, rd, fl

                mode_res["8"] = {
                    "pass": s8_pass,
                    "notes": "; ".join(drop_results),
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                }
                rca_rows.append(
                    _make_rca_row(f"8. Net Drop ({mode_label})", last_sd, last_rd, last_s_tel, last_r_tel, sfu_snapshot, last_fault)
                )
                log_cb(f"[HF001.1] [{mode_label}] S8 Network Drops -> {mode_res['8']['notes']}")

                baseline_summary["console_errors"] += len(sender.console_errors) + len(receiver.console_errors)
                baseline_summary["page_errors"] += len(sender.page_errors) + len(receiver.page_errors)

        scenario_titles = {
            "1": "**Baseline two-way speech** (Mic meter + RTP + remote `<audio>`)",
            "2": "**Mute -> Unmute** (Single toggle + 4 rapid consecutive toggles)",
            "3": "**UI Churn** (Chat, People panel, Raise/Lower hand)",
            "4": "**Tab Background -> Return (Sender)**",
            "5": "**Tab Background -> Return (Receiver)**",
            "6": "**Bluetooth / Audio Device Switch**",
            "7": "**Screen Share Start & Stop** (Layout remount audio continuity)",
            "8": "**Network Drop & Reconnect**",
            "9": "**Mobile Web / Android / iOS**",
        }

        matrix_rows = []
        any_fail = False
        for num in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
            if num in ("6", "9"):
                matrix_rows.append(
                    {
                        "num": num,
                        "scenario": scenario_titles[num],
                        "ns_on": "PENDING HUMAN DEVICE TEST (hardware required)",
                        "ns_off": "PENDING HUMAN DEVICE TEST (hardware required)",
                        "evidence": "Physical device required",
                    }
                )
                continue

            on_r = per_mode_results.get("on", {}).get(num)
            off_r = per_mode_results.get("off", {}).get(num)
            if on_r and not on_r["pass"]:
                any_fail = True
            if off_r and not off_r["pass"]:
                any_fail = True
            matrix_rows.append(
                {
                    "num": num,
                    "scenario": scenario_titles[num],
                    "ns_on": (f"{'PASS' if on_r['pass'] else 'FAIL'} — {on_r['notes']}" if on_r else "Not run"),
                    "ns_off": (f"{'PASS' if off_r['pass'] else 'FAIL'} — {off_r['notes']}" if off_r else "Not run"),
                    "evidence": f"{(on_r or off_r or {}).get('ts', '')} (`results.json`)",
                }
            )

        status = "FAIL" if any_fail else "PASS (Automated checks; Scenarios 6 & 9 PENDING HUMAN DEVICE TEST)"
        return {
            "status": status,
            "room_id": room_id,
            "preflight": health,
            "matrix": matrix_rows,
            "rca_rows": rca_rows,
            "baseline_summary": baseline_summary,
            "sfu_metrics": sfu_snapshot,
            "summary": (
                f"Executed automated HF001.1 two-party audio matrix on `{config.env}` (`{room_id}`) across modes {ns_modes}. "
                f"Status: {status}."
            ),
            "follow_ups": "Run Scenarios 6 (Bluetooth headset switch) and 9 (Physical Android/iOS device) manually on physical hardware.",
        }


def _make_rca_row(
    scenario_label: str,
    s_delta: int,
    r_delta: int,
    s_tel: Dict[str, Any],
    r_tel: Dict[str, Any],
    sfu: Dict[str, Any],
    classification: str,
) -> Dict[str, Any]:
    els = r_tel.get("audio_elements") or []
    paused_vals = [str(e.get("paused")).lower() for e in els]
    ac_vals = r_tel.get("audio_context_states") or ["none"]
    playback_str = (
        f"els={len(els)}, paused=[{','.join(paused_vals) or 'none'}], AC=[{','.join(ac_vals)}]"
    )
    return {
        "scenario": scenario_label,
        "mic_moving": "Yes" if (s_tel.get("speaking_local") or s_delta > 0) else "No",
        "outbound_delta": f"+{s_delta} pkts (total {s_tel.get('outbound_audio_packets', 0)})",
        "sfu_state": sfu.get("status", "not_queried"),
        "inbound_delta": f"+{r_delta} pkts (total {r_tel.get('inbound_audio_packets', 0)})",
        "playback_state": playback_str,
        "classification": classification,
    }
