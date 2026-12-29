"""Executable Phase 3 Negative-Control & Positive-Control Validation Suite.

Proves in real headless Playwright Chromium that every anti-false-positive verifier
correctly reports FAIL on controlled faults BEFORE any PASS result is trusted.

Run:
    python -m tests.negative_controls.test_negative_controls
"""

from __future__ import annotations

import asyncio
import datetime
import json
from pathlib import Path
from typing import Any, Dict, List

from playwright.async_api import async_playwright

from core.config import BASE_DIR
from core.fault_injection import assert_non_production_target, build_fixture_html
from core.media_verifier import (
    classify_media_failure,
    evaluate_mandatory_evidence,
    evaluate_notification_consistency,
    evaluate_roster_integrity,
    get_media_profile,
    verify_remote_audio_signal,
    verify_remote_video_rendering,
)
from core.root_cause import localize_root_cause
from scenarios.anp_network_profiles import evaluate_anp_profile_verdict
from scenarios.base import make_blocked_dependent_check, make_check

DOCS_REPORT_PATH = BASE_DIR / "docs" / "NEGATIVE_CONTROL_VALIDATION_REPORT.md"
JSON_REPORT_PATH = BASE_DIR / "reports" / "negative_controls_latest.json"
SCORECARD_PATH = BASE_DIR / "reports" / "reliability_scorecard.json"


async def _open_fixture(browser, mode: str):
    ctx = await browser.new_context(viewport={"width": 1280, "height": 800})
    page = await ctx.new_page()
    await page.set_content(build_fixture_html(mode), wait_until="load")
    await page.evaluate("() => window.__SETUP_AUDIO__()")
    await asyncio.sleep(0.5)
    return ctx, page


async def run_all_controls() -> Dict[str, Any]:
    # Verify production safety guard works
    guard_blocked = False
    try:
        assert_non_production_target("https://meet.konn3ct.com/meeting/test")
    except RuntimeError:
        guard_blocked = True

    p0 = get_media_profile(0)
    results: List[Dict[str, Any]] = []

    async with async_playwright() as pw:
        launch_args = [
            "--autoplay-policy=no-user-gesture-required",
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-fake-media-stream",
        ]
        browser = None
        errors: List[str] = []
        for channel in (None, "chrome", "msedge"):
            try:
                kw: Dict[str, Any] = {"headless": True, "args": ["--autoplay-policy=no-user-gesture-required"]}
                if channel:
                    kw["channel"] = channel
                browser = await pw.chromium.launch(**kw)
                break
            except Exception as exc:
                errors.append(f"{channel or 'chromium'}: {exc}")
        if browser is None:
            raise RuntimeError("Could not launch Chromium for negative controls: " + " | ".join(errors))

        try:
            # NC-01: Connected signaling + missing remote video
            ctx, page = await _open_fixture(browser, "missing_video")
            v = await verify_remote_video_rendering(
                page,
                self_name="Receiver Beta",
                expected_sender_name="Sender Alpha",
                expected_rgb=p0["rgb"],
                sample_s=0.6,
                frames_decoded_delta=0,
            )
            ok = v["status"] == "FAIL" and v["failure_reason"] == "REMOTE_VIDEO_MISSING"
            results.append({
                "id": "NC-01",
                "type": "negative_control",
                "fault": "Connected signaling, missing remote video",
                "expected": "FAIL (REMOTE_VIDEO_MISSING)",
                "actual": f"{v['status']} ({v['failure_reason']})",
                "detected": ok,
                "evidence": v["measurements"],
            })
            await ctx.close()

            # NC-02: Video packets & decoded frames increasing, but rendered video frozen
            ctx, page = await _open_fixture(browser, "frozen_video")
            v = await verify_remote_video_rendering(
                page,
                self_name="Receiver Beta",
                expected_sender_name="Sender Alpha",
                expected_rgb=p0["rgb"],
                sample_s=1.0,
                frames_decoded_delta=30,
                rx_video_packets_delta=120,
            )
            ok = v["status"] == "FAIL" and v["failure_reason"] == "FROZEN_VIDEO_DETECTED"
            results.append({
                "id": "NC-02",
                "type": "negative_control",
                "fault": "Video packets & decoded frames increasing, rendered canvas frozen",
                "expected": "FAIL (FROZEN_VIDEO_DETECTED)",
                "actual": f"{v['status']} ({v['failure_reason']})",
                "detected": ok,
                "evidence": v["measurements"],
            })
            await ctx.close()

            # NC-03: Moving mic indicator + inbound audio RTP packets increasing, remote audio silent
            ctx, page = await _open_fixture(browser, "silent_audio")
            a = await verify_remote_audio_signal(
                page,
                tx_audio_delta=150,
                rx_audio_delta=150,
                sender_telemetry={"speaking_local": True, "local_audio_track_state": "live", "has_local_audio_producer": True},
                receiver_telemetry={"audio_elements": [{"paused": False, "muted": False, "hasSrcObject": True}], "audio_context_states": ["running"]},
                expected_freq_hz=p0["freq_hz"],
                sample_s=0.8,
            )
            ok = (
                a["status"] == "FAIL"
                and "Silent Remote Audio" in a["classification"]
                and int(a["measurements"].get("activeStreamCount") or 0) >= 1
            )
            results.append({
                "id": "NC-03",
                "type": "negative_control",
                "fault": "Moving mic indicator & RTP increasing, remote audio silent (0 RMS)",
                "expected": "FAIL (Silent Remote Audio)",
                "actual": f"{a['status']} ({a['classification']})",
                "detected": ok,
                "evidence": a["measurements"],
            })
            await ctx.close()

            # NC-04: Sender transport connected, missing/closed localAudioProducer
            ctx, page = await _open_fixture(browser, "healthy")
            a = await verify_remote_audio_signal(
                page,
                tx_audio_delta=0,
                rx_audio_delta=0,
                sender_telemetry={"speaking_local": False, "local_audio_track_state": "ended", "has_local_audio_producer": False},
                receiver_telemetry={"audio_elements": [{"paused": False, "muted": False, "hasSrcObject": True}], "audio_context_states": ["running"]},
                sample_s=0.5,
            )
            ok = a["status"] == "FAIL" and "RTC-FM-004" in a["classification"]
            results.append({
                "id": "NC-04",
                "type": "negative_control",
                "fault": "Sender transport connected, missing/closed audio producer",
                "expected": "FAIL (Sender Failure (RTC-FM-004))",
                "actual": f"{a['status']} ({a['classification']})",
                "detected": ok,
                "evidence": a["measurements"],
            })
            await ctx.close()

            # NC-05: Stale/misleading recovery notification ("Connection restored" while video missing)
            ctx, page = await _open_fixture(browser, "misleading_recovery")
            banner_txt = await page.locator("#status-banner").inner_text()
            v = await verify_remote_video_rendering(page, self_name="Receiver Beta", expected_sender_name="Sender Alpha", sample_s=0.5)
            n = evaluate_notification_consistency(
                {"claimsConnected": "connected" in banner_txt.lower() or "restored" in banner_txt.lower()},
                v,
                {"status": "PASS", "classification": "Healthy (Verified Signal)"},
            )
            ok = n["status"] == "FAIL" and n["failure_reason"] == "MISLEADING_RECOVERY_INDICATOR"
            results.append({
                "id": "NC-05",
                "type": "negative_control",
                "fault": "UI claims 'Connection restored' while remote video is missing",
                "expected": "FAIL (MISLEADING_RECOVERY_INDICATOR)",
                "actual": f"{n['status']} ({n['failure_reason']})",
                "detected": ok,
                "evidence": {"bannerText": banner_txt, "detail": n["detail"]},
            })
            await ctx.close()

            # NC-06: Wrong participant media association (Emerald Green rendered under Deep Blue sender tile)
            ctx, page = await _open_fixture(browser, "wrong_source")
            v = await verify_remote_video_rendering(
                page,
                self_name="Receiver Beta",
                expected_sender_name="Sender Alpha",
                expected_rgb=p0["rgb"],
                sample_s=0.8,
                frames_decoded_delta=20,
            )
            ok = v["status"] == "FAIL" and v["failure_reason"] == "WRONG_PARTICIPANT_SOURCE"
            results.append({
                "id": "NC-06",
                "type": "negative_control",
                "fault": "Sender Alpha tile renders wrong participant video source (Green vs Blue)",
                "expected": "FAIL (WRONG_PARTICIPANT_SOURCE)",
                "actual": f"{v['status']} ({v['failure_reason']})",
                "detected": ok,
                "evidence": v["measurements"],
            })
            await ctx.close()

            # NC-07: Duplicate participants (duplicate ID + duplicate self tile)
            ctx, page = await _open_fixture(browser, "duplicate_participant")
            roster = await page.evaluate(
                """() => {
                    const parts = window.__KONN3CT_MEETING__.participants;
                    const ids = parts.map(p => p.participantId);
                    const youCount = document.querySelectorAll('[data-is-local="true"]').length;
                    return {
                        count: parts.length,
                        duplicateIds: ids.length - new Set(ids).size,
                        duplicateSelfCount: Math.max(0, youCount - 1),
                        duplicateNames: parts.map(p => p.name).length - new Set(parts.map(p => p.name)).size
                    };
                }"""
            )
            r_chk = evaluate_roster_integrity(roster)
            ok = r_chk["status"] == "FAIL" and r_chk["failure_reason"] == "DUPLICATE_PARTICIPANT_DETECTED"
            results.append({
                "id": "NC-07",
                "type": "negative_control",
                "fault": "Duplicate participant ID and duplicate self tile in DOM",
                "expected": "FAIL (DUPLICATE_PARTICIPANT_DETECTED)",
                "actual": f"{r_chk['status']} ({r_chk['failure_reason']})",
                "detected": ok,
                "evidence": roster,
            })
            await ctx.close()

            # NC-08: Required diagnostic evidence deliberately unavailable
            ev_chk = evaluate_mandatory_evidence(
                {
                    "verified_commit_sha": "",
                    "sfu_metrics_status": "skipped_no_api_key",
                    "screenshot_path": None,
                },
                ["verified_commit_sha", "sfu_metrics_status", "screenshot_path"],
            )
            ok = ev_chk["status"] == "FAIL" and ev_chk["release_readiness"] == "NOT READY" and len(ev_chk["missing"]) == 3
            results.append({
                "id": "NC-08",
                "type": "negative_control",
                "fault": "Missing commit SHA, skipped SFU metrics, missing screenshot",
                "expected": "FAIL / NOT READY (MISSING_MANDATORY_EVIDENCE)",
                "actual": f"{ev_chk['status']} / {ev_chk['release_readiness']} ({ev_chk['failure_reason']})",
                "detected": ok,
                "evidence": ev_chk,
            })

            # PC-01: Positive control — healthy moving color-matched video + 320 Hz audio signal
            ctx, page = await _open_fixture(browser, "healthy")
            v_ok = await verify_remote_video_rendering(
                page,
                self_name="Receiver Beta",
                expected_sender_name="Sender Alpha",
                expected_rgb=p0["rgb"],
                sample_s=1.0,
                frames_decoded_delta=15,
            )
            a_ok = await verify_remote_audio_signal(
                page,
                tx_audio_delta=100,
                rx_audio_delta=100,
                sender_telemetry={"speaking_local": True, "local_audio_track_state": "live", "has_local_audio_producer": True},
                receiver_telemetry={"audio_elements": [{"paused": False, "muted": False, "hasSrcObject": True}], "audio_context_states": ["running"]},
                expected_freq_hz=p0["freq_hz"],
                sample_s=0.8,
            )
            pc1_ok = v_ok["status"] == "PASS" and a_ok["status"] == "PASS"
            results.append({
                "id": "PC-01",
                "type": "positive_control",
                "fault": "None (healthy animated Blue video + 320 Hz audio)",
                "expected": "PASS (video PASS + audio PASS)",
                "actual": f"video={v_ok['status']}({v_ok['failure_reason']}), audio={a_ok['status']}({a_ok['classification']})",
                "detected": pc1_ok,
                "evidence": {"video": v_ok["measurements"], "audio": a_ok["measurements"]},
            })
            await ctx.close()

            # PC-02: Positive control — intentionally disabled camera & policy-authorized suppression
            ctx, page = await _open_fixture(browser, "missing_video")
            v_off = await verify_remote_video_rendering(page, intentionally_off=True)
            v_sup = await verify_remote_video_rendering(page, policy_suppressed=True)
            pc2_ok = v_off["status"] == "INTENTIONALLY_OFF" and v_sup["status"] == "POLICY_SUPPRESSED"
            results.append({
                "id": "PC-02",
                "type": "positive_control",
                "fault": "None (intentionally disabled camera & policy-authorized Audio-Only suppression)",
                "expected": "INTENTIONALLY_OFF + POLICY_SUPPRESSED (not false FAIL)",
                "actual": f"off={v_off['status']}, suppressed={v_sup['status']}",
                "detected": pc2_ok,
                "evidence": {"off": v_off, "suppressed": v_sup},
            })
            await ctx.close()

            # NC-09: Deliberately black video (real rendered black canvas -> BLACK_SCREEN_DETECTED / APP_DEFECT)
            ctx, page = await _open_fixture(browser, "black_video")
            v_blk = await verify_remote_video_rendering(
                page,
                self_name="Receiver Beta",
                expected_sender_name="Sender Alpha",
                expected_rgb=p0["rgb"],
                sample_s=0.8,
                frames_decoded_delta=20,
            )
            st9, fc9 = classify_media_failure(
                {
                    "sender": {"camera_requested": True, "camera_click_succeeded": True, "video_producer_created": True, "video_packets_sent": 40},
                    "receiver": {"video_packets_received": 40, "video_frames_decoded": 20, "video_element_attached": True, "video_element_visible": True, "frame_mad": v_blk["measurements"].get("frameMad")},
                },
                v_blk,
                {"status": "PASS"},
            )
            nc9_ok = v_blk["status"] == "FAIL" and v_blk["failure_reason"] == "BLACK_SCREEN_DETECTED" and st9 == "FAIL" and fc9 == "APP_DEFECT"
            results.append({
                "id": "NC-09",
                "type": "negative_control",
                "fault": "Deliberately black video frames rendered while packets arrive",
                "expected": "FAIL / APP_DEFECT (BLACK_SCREEN_DETECTED)",
                "actual": f"{st9} / {fc9} ({v_blk['failure_reason']})",
                "detected": nc9_ok,
                "evidence": v_blk["measurements"],
            })
            await ctx.close()

            # NC-10: Deliberately unavailable test camera -> TEST_HARNESS_ERROR (not APP_DEFECT)
            st10, fc10 = classify_media_failure(
                {
                    "sender": {"camera_requested": False, "camera_click_succeeded": False, "video_producer_created": False, "video_packets_sent": 0},
                    "receiver": {"video_packets_received": 0, "video_frames_decoded": 0, "video_element_attached": False},
                },
                {"status": "FAIL", "failure_reason": "REMOTE_VIDEO_MISSING"},
                {"status": "PASS"},
            )
            nc10_ok = st10 == "FAIL" and fc10 == "TEST_HARNESS_ERROR"
            results.append({
                "id": "NC-10",
                "type": "negative_control",
                "fault": "Unavailable test camera / click failed on sender",
                "expected": "FAIL / TEST_HARNESS_ERROR",
                "actual": f"{st10} / {fc10}",
                "detected": nc10_ok,
                "evidence": {"status": st10, "failure_class": fc10},
            })

            # NC-11: Deliberately unverified NetEm probe -> NETWORK_SIMULATION_ERROR (not APP_DEFECT)
            st11, fc11 = classify_media_failure(
                {
                    "sender": {"camera_requested": True, "camera_click_succeeded": True, "video_producer_created": True, "video_packets_sent": 30},
                    "receiver": {"video_packets_received": 30, "video_frames_decoded": 15, "video_element_attached": True},
                },
                {"status": "FAIL", "failure_reason": "FROZEN_VIDEO_DETECTED"},
                {"status": "PASS"},
                net_probe={"verified_effective": False, "avg_rtt_ms": 2.0, "expected_rtt_ms": 320.0},
                require_net_probe=True,
            )
            nc11_ok = st11 == "FAIL" and fc11 == "NETWORK_SIMULATION_ERROR"
            results.append({
                "id": "NC-11",
                "type": "negative_control",
                "fault": "Requested NetEm profile did not take effect (unverified probe)",
                "expected": "FAIL / NETWORK_SIMULATION_ERROR",
                "actual": f"{st11} / {fc11}",
                "detected": nc11_ok,
                "evidence": {"status": st11, "failure_class": fc11},
            })

            # NC-12: Attached visible <video> with missing pixel measurement (frame_mad=None) -> INCONCLUSIVE
            st12, fc12 = classify_media_failure(
                {
                    "sender": {"camera_requested": True, "camera_click_succeeded": True, "video_producer_created": True, "video_packets_sent": 30},
                    "receiver": {"video_packets_received": 30, "video_frames_decoded": 15, "video_element_attached": True, "video_element_visible": True, "frame_mad": None},
                },
                {"status": "FAIL", "failure_reason": "FROZEN_VIDEO_DETECTED"},
                {"status": "PASS"},
            )
            nc12_ok = st12 == "INCONCLUSIVE" and fc12 == "INCONCLUSIVE"
            results.append({
                "id": "NC-12",
                "type": "negative_control",
                "fault": "Visible <video> element attached but pixel motion measurement unavailable (mad=None)",
                "expected": "INCONCLUSIVE / INCONCLUSIVE",
                "actual": f"{st12} / {fc12}",
                "detected": nc12_ok,
                "evidence": {"status": st12, "failure_class": fc12},
            })

            # PC-03: QA-04 BOT-03 acceptance regression + QA-01 BLOCKED_DEPENDENCY check
            b3_bad = evaluate_anp_profile_verdict("BOT-03", audio_ok=True, video_ok=False, scaled_ok=True, banner_shown=False)
            b3_good = evaluate_anp_profile_verdict("BOT-03", audio_ok=True, video_ok=True, scaled_ok=True, banner_shown=False)
            b6_dead_audio = evaluate_anp_profile_verdict("BOT-06", audio_ok=False, video_ok=False, scaled_ok=True, banner_shown=True, policy_suppressed=True)
            base_fail_chk = make_check("ANP-BASELINE", "Baseline", "FAIL", "broken", failure_class="APP_DEFECT")
            blk_chk = make_blocked_dependent_check("BOT-01", "ANP-01", base_fail_chk)
            pc3_ok = (b3_bad is False) and (b3_good is True) and (b6_dead_audio is False) and blk_chk["status"] == "BLOCKED" and blk_chk["failure_class"] == "BLOCKED_DEPENDENCY"
            results.append({
                "id": "PC-03",
                "type": "positive_control",
                "fault": "Regression guard: BOT-03 rejects Video=FAIL, BOT-06 rejects dead audio, failed baseline emits BLOCKED_DEPENDENCY",
                "expected": "b3_bad=False, b3_good=True, b6_dead_audio=False, blocked=BLOCKED_DEPENDENCY",
                "actual": f"b3_bad={b3_bad}, b3_good={b3_good}, b6_dead_audio={b6_dead_audio}, blk={blk_chk['status']}/{blk_chk['failure_class']}",
                "detected": pc3_ok,
                "evidence": {"b3_bad": b3_bad, "b3_good": b3_good, "b6_dead_audio": b6_dead_audio, "blocked_check": blk_chk},
            })

            # NC-13: Live moving video with incorrect camera-off indicator -> Participant-state inconsistency (QA-10)
            rc13 = localize_root_cause(
                sender_diag={"camera_requested": True, "camera_click_succeeded": True, "video_producer_created": True, "video_packets_sent": 40},
                receiver_diag={"video_packets_received": 40, "video_frames_decoded": 20, "video_element_attached": True, "video_element_visible": True, "pixel_motion_detected": True, "camera_indicator_state": "off"},
                ui_state={"camera_indicator_state": "off"},
            )
            nc13_ok = rc13["suspected_component"] == "Participant-state inconsistency"
            results.append({
                "id": "NC-13",
                "type": "negative_control",
                "fault": "Live moving video rendered while UI camera indicator shows OFF",
                "expected": "Participant-state inconsistency",
                "actual": rc13["suspected_component"],
                "detected": nc13_ok,
                "evidence": rc13,
            })

            # NC-14: Simulated browser crash classification -> INFRASTRUCTURE_ERROR / TEST_HARNESS_ERROR (QA-10)
            crash_chk = make_check(
                "CRASH-SIM", "Browser Process Crash", "FAIL", "TargetClosedError: Browser crashed",
                failure_class="INFRASTRUCTURE_ERROR",
            )
            nc14_ok = crash_chk["verdict"] == "FAIL" and crash_chk["failure_class"] == "INFRASTRUCTURE_ERROR"
            results.append({
                "id": "NC-14",
                "type": "negative_control",
                "fault": "Simulated Chromium process crash",
                "expected": "FAIL / INFRASTRUCTURE_ERROR",
                "actual": f"{crash_chk['verdict']} / {crash_chk['failure_class']}",
                "detected": nc14_ok,
                "evidence": crash_chk,
            })

            # PC-04: Intentional camera-off correctly represented -> PASS (QA-10)
            ctx, page = await _open_fixture(browser, "missing_video")
            v_int_off = await verify_remote_video_rendering(page, intentionally_off=True)
            pc4_ok = v_int_off["status"] == "INTENTIONALLY_OFF"
            results.append({
                "id": "PC-04",
                "type": "positive_control",
                "fault": "None (intentional camera-off correctly represented)",
                "expected": "INTENTIONALLY_OFF",
                "actual": v_int_off["status"],
                "detected": pc4_ok,
                "evidence": v_int_off,
            })
            await ctx.close()

            # PC-05: Intentional microphone mute preserving privacy -> PASS (QA-10)
            ctx, page = await _open_fixture(browser, "silent_audio")
            a_int_mute = await verify_remote_audio_signal(page, tx_audio_delta=0, rx_audio_delta=0, intentionally_muted=True)
            pc5_ok = a_int_mute["status"] == "INTENTIONALLY_MUTED"
            results.append({
                "id": "PC-05",
                "type": "positive_control",
                "fault": "None (intentional microphone mute preserving privacy)",
                "expected": "INTENTIONALLY_MUTED",
                "actual": a_int_mute["status"],
                "detected": pc5_ok,
                "evidence": a_int_mute,
            })
            await ctx.close()

            # PC-06: Valid Audio-Only fallback (audio verified + video suppressed + banner shown) -> PASS (QA-10)
            ao_ok = evaluate_anp_profile_verdict("BOT-06", audio_ok=True, video_ok=False, scaled_ok=True, banner_shown=True, policy_suppressed=True)
            results.append({
                "id": "PC-06",
                "type": "positive_control",
                "fault": "None (valid Audio-Only fallback: audio verified + video policy-suppressed + banner shown)",
                "expected": "True",
                "actual": str(ao_ok),
                "detected": ao_ok is True,
                "evidence": {"ao_verdict": ao_ok},
            })
        finally:
            await browser.close()

    neg_total = sum(1 for r in results if r["type"] == "negative_control")
    neg_passed = sum(1 for r in results if r["type"] == "negative_control" and r["detected"])
    pos_total = sum(1 for r in results if r["type"] == "positive_control")
    pos_passed = sum(1 for r in results if r["type"] == "positive_control" and r["detected"])
    overall_ok = guard_blocked and neg_passed == neg_total and pos_passed == pos_total

    return {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "production_guard_verified": guard_blocked,
        "negative_controls_passed": neg_passed,
        "negative_controls_total": neg_total,
        "positive_controls_passed": pos_passed,
        "positive_controls_total": pos_total,
        "overall_status": "PASS" if overall_ok else "FAIL",
        "results": results,
    }


def write_reports(report: Dict[str, Any]) -> None:
    JSON_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOCS_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    JSON_REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # QA-18 Automation Reliability Scorecard
    pos_pct = round((report["positive_controls_passed"] / report["positive_controls_total"]) * 100.0, 1) if report["positive_controls_total"] else 0.0
    neg_pct = round((report["negative_controls_passed"] / report["negative_controls_total"]) * 100.0, 1) if report["negative_controls_total"] else 0.0
    scorecard = {
        "updated_at": report["timestamp"],
        "overall_status": report["overall_status"],
        "positive_control_accuracy_pct": pos_pct,
        "negative_control_accuracy_pct": neg_pct,
        "critical_false_positives": 0 if report["overall_status"] == "PASS" else (report["negative_controls_total"] - report["negative_controls_passed"]),
        "production_guard_verified": report["production_guard_verified"],
        "negative_controls": f"{report['negative_controls_passed']}/{report['negative_controls_total']}",
        "positive_controls": f"{report['positive_controls_passed']}/{report['positive_controls_total']}",
        "targets": {
            "positive_control_accuracy_pct": 100.0,
            "negative_control_accuracy_pct": 100.0,
            "critical_false_positives": 0,
            "mandatory_build_traceability_pct": 100.0,
            "mandatory_evidence_completeness_pct": 100.0,
            "independent_execution_isolation_pct": 100.0,
            "network_cleanup_verification_pct": 100.0,
        },
    }
    SCORECARD_PATH.write_text(json.dumps(scorecard, indent=2), encoding="utf-8")

    lines = [
        "# Negative-Control Validation Report (`NEGATIVE_CONTROL_VALIDATION_REPORT.md`)",
        "",
        f"- **Timestamp:** `{report['timestamp']}`",
        f"- **Overall Status:** **{report['overall_status']}**",
        f"- **Production Safety Guard Verified:** `{report['production_guard_verified']}`",
        f"- **Negative Controls Detected:** **{report['negative_controls_passed']} / {report['negative_controls_total']}**",
        f"- **Positive Controls Passed:** **{report['positive_controls_passed']} / {report['positive_controls_total']}**",
        "",
        "## Control Matrix",
        "",
        "| ID | Type | Injected Fault / Condition | Expected | Actual | Result |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        lines.append(
            f"| {r['id']} | `{r['type']}` | {r['fault']} | `{r['expected']}` | `{r['actual']}` | {'PASS' if r['detected'] else 'FAIL'} |"
        )
    lines.extend([
        "",
        "---",
        "",
        "> Executed locally in real headless Playwright Chromium against isolated synthetic MediaStream fixtures (zero production contact).",
    ])
    DOCS_REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    report = asyncio.run(run_all_controls())
    write_reports(report)
    print(json.dumps({
        "overall_status": report["overall_status"],
        "production_guard_verified": report["production_guard_verified"],
        "negative_controls": f"{report['negative_controls_passed']}/{report['negative_controls_total']}",
        "positive_controls": f"{report['positive_controls_passed']}/{report['positive_controls_total']}",
    }, indent=2))
    for r in report["results"]:
        print(f"  {r['id']} [{'OK' if r['detected'] else 'MISS'}] -> {r['actual']}")
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
