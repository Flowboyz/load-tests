"""HF002.4 + BOT-09..11 Upgraded Video Recovery, Black-Screen Detection & Bounded PLI Suite."""

from __future__ import annotations

import asyncio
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
    establish_healthy_baseline,
    make_blocked_dependent_check,
    make_check,
    resolve_isolated_room,
    wait_for_media_recovery,
)


class HF002VideoRecoveryScenario(BaseScenario):
    id = "hf002_video_recovery"
    name = "HF002.4 Video Recovery, Pixel/Black-Screen & PLI Cap"
    category = "browser"
    description = (
        "Tests all 14 HF002.4 video recovery checks + BOT-09/10/11 with distinct Y4M/WAV streams, "
        "rVFC + canvas black/frozen-frame detection, Web Audio FFT signal checks, strict post-recovery "
        "checks after repeated drops (#14), and zero local self-preview false positives."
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
                "checks": [make_check("HF002-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "rows": [],
                "summary": f"Blocked during preflight: {err}",
            }

        quick = bool(options.get("quick_mode", False))
        room_id, iso_mode = resolve_isolated_room(config, options, "hf002")

        sample_s = 2.0 if quick else 3.2
        run_tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        rows: List[Dict[str, Any]] = []
        browser_version = "unknown"

        def record(
            cid: str,
            test_name: str,
            passed: bool,
            detail: str,
            *,
            rtc_ids: List[str],
            recovery_s: float | None = None,
            status_override: str | None = None,
            failure_class: str | None = None,
            diagnostics: Dict[str, Any] | None = None,
            execution_scope: str = "independent",
        ) -> None:
            st = status_override or ("PASS" if passed else "FAIL")
            rows.append({"id": cid, "rtc_ids": rtc_ids, "test": test_name, "status": st, "recovery_s": recovery_s, "detail": detail})
            checks.append(make_check(
                cid, test_name, st, detail, rtc_ids=rtc_ids, recovery_s=recovery_s,
                failure_class=failure_class, diagnostics=diagnostics, execution_scope=execution_scope,
            ))
            log_cb(f"[HF002.4] {cid} {test_name} -> {st}: {detail}")

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"HF002 Sender {run_tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"HF002 Receiver {run_tag}", shaped=True, media_profile_index=1)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            log_cb(f"[HF002.4] Room={room_id}, emulation={shaping_mode}, tag={run_tag}")

            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await asyncio.sleep(2.5)
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            # 1. Mandatory baseline gate with full QA-02 attribution
            base_ok, base_chk, _ = await establish_healthy_baseline(
                sender, receiver,
                check_id="HF002-01", name="Baseline remote video & audio",
                log_cb=log_cb, report_dir=report_dir,
                timeout_s=12.0, poll_wait_s=sample_s,
                rtc_ids=["RTC-001", "RTC-016"], sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)
            rows.append({"id": "HF002-01", "rtc_ids": ["RTC-001", "RTC-016"], "test": "Baseline remote video & audio", "status": base_chk["status"], "recovery_s": base_chk["recovery_s"], "detail": base_chk["detail"]})
            await receiver.screenshot(report_dir / "screenshots" / "hf002_baseline.png")

            if not base_ok:
                for cid, nm in (
                    ("HF002-02", "Mid-call stall recovery (3s)"),
                    ("HF002-03", "5-second blackout recovery"),
                    ("HF002-04", "15s blackout recovery"),
                    ("HF002-05", "30s blackout recovery"),
                    ("HF002-06", "Camera OFF -> ON"),
                    ("HF002-08", "Tab/app resume"),
                    ("HF002-09", "Screen share transition"),
                    ("HF002-10", "Bandwidth recovery (Poor -> Strong)"),
                    ("HF002-11", "Audio interoperability (BOT-11)"),
                    ("HF002-12", "Mute/unmute (BOT-09)"),
                    ("HF002-13", "Join/leave regression (BOT-10)"),
                    ("HF002-14", "Repeated recovery (PLI cap)"),
                ):
                    checks.append(make_blocked_dependent_check(cid, nm, base_chk))
                record("HF002-07", "Camera switch (front/back)", True, "Physical multi-camera device required", rtc_ids=["RTC-020", "RTC-021"], status_override="PENDING HUMAN DEVICE TEST")
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "rows": rows,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"HF002.4 stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}`.",
                }

            # 2. Mid-call stall recovery (3s drop)
            d_mode = await receiver.simulate_network_drop(3.0)
            r2 = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
            record(
                "HF002-02", "Mid-call stall recovery (3s)", r2["recovered"],
                f"mode={d_mode}, vid={r2['video']['status']}({r2['video']['failure_reason']}), aud={r2['audio']['classification']}",
                rtc_ids=["RTC-017", "RTC-026"], recovery_s=r2["recovery_s"],
            )

            # 3. 5-second blackout
            d_mode = await sender.simulate_network_drop(5.0)
            r3 = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
            record(
                "HF002-03", "5-second blackout recovery", r3["recovered"],
                f"mode={d_mode}, vid={r3['video']['status']}({r3['video']['failure_reason']}), mad={r3['video']['measurements'].get('frameMad')}, aud={r3['audio']['classification']}",
                rtc_ids=["RTC-018", "RTC-027"], recovery_s=r3["recovery_s"],
            )

            # 4. 15-second blackout
            dur15 = 15.0 if not quick else 8.0
            await sender.simulate_network_drop(dur15)
            r4 = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
            if not r4["recovered"]:
                await receiver.screenshot(report_dir / "screenshots" / "hf002_fail_15s.png")
            record(
                "HF002-04", f"{int(dur15)}s blackout recovery", r4["recovered"],
                f"vid={r4['video']['status']}({r4['video']['failure_reason']}), mad={r4['video']['measurements'].get('frameMad')}, aud={r4['audio']['classification']}",
                rtc_ids=["RTC-018", "RTC-029"], recovery_s=r4["recovery_s"],
            )

            # 5. 30-second blackout (NO packet-only `or` loophole; checks dupes too!)
            dur30 = 30.0 if not quick else 12.0
            await sender.simulate_network_drop(dur30)
            await asyncio.sleep(3.0)
            retry_clicked = await sender.click_retry_connection()
            r5 = await wait_for_media_recovery(sender, receiver, timeout_s=35.0)
            roster5 = evaluate_roster_integrity(await receiver.get_participant_roster_check())
            ok5 = r5["recovered"] and roster5["status"] == "PASS"
            if not ok5:
                await receiver.screenshot(report_dir / "screenshots" / "hf002_fail_30s.png")
            record(
                "HF002-05", f"{int(dur30)}s blackout recovery", ok5,
                f"vid={r5['video']['status']}({r5['video']['failure_reason']}), aud={r5['audio']['classification']}, roster={roster5['status']}({roster5['detail']}), retry={retry_clicked}",
                rtc_ids=["RTC-031"], recovery_s=r5["recovery_s"],
            )

            # 6. Camera OFF -> ON (verifies INTENTIONALLY_OFF + restored moving video)
            await sender.set_camera(False)
            await asyncio.sleep(1.5)
            v_off = await receiver.verify_remote_video(intentionally_off=True)
            await sender.set_camera(True)
            r6 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0, check_audio=False)
            record(
                "HF002-06", "Camera OFF -> ON", v_off["status"] == "INTENTIONALLY_OFF" and r6["recovered"],
                f"offState={v_off['status']}, restoredVid={r6['video']['status']}(mad={r6['video']['measurements'].get('frameMad')}, rgb={r6['video']['measurements'].get('avgRgb')})",
                rtc_ids=["RTC-019"], recovery_s=r6["recovery_s"],
            )

            # 7. Camera switch (hardware only)
            record("HF002-07", "Camera switch (front/back)", True, "Physical multi-camera device required", rtc_ids=["RTC-020", "RTC-021"], status_override="PENDING HUMAN DEVICE TEST")

            # 8. Tab/app resume (strict rendered video + audio signal)
            await receiver.background_tab(3.0 if quick else 10.0)
            r8 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
            record(
                "HF002-08", "Tab/app resume", r8["recovered"],
                f"vid={r8['video']['status']}({r8['video']['failure_reason']}), aud={r8['audio']['classification']}",
                rtc_ids=["RTC-074"], recovery_s=r8["recovery_s"],
            )

            # 9. Screen share transition (start -> stop -> return to camera pixels)
            started_ss = await sender.start_screen_share()
            await asyncio.sleep(2.0)
            await sender.stop_screen_share()
            r9 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0, check_audio=False)
            record(
                "HF002-09", "Screen share transition", started_ss and r9["recovered"],
                f"shareStarted={started_ss}, postStopVid={r9['video']['status']}(mad={r9['video']['measurements'].get('frameMad')}, rgb={r9['video']['measurements'].get('avgRgb')})",
                rtc_ids=["RTC-079"], recovery_s=r9["recovery_s"],
            )

            # 10. Bandwidth recovery (Poor -> Strong)
            poor = config.anp_profiles.get("ANP-04", {"down_kbps": 350, "up_kbps": 220, "rtt_ms": 340, "jitter_ms": 70, "loss_pct": 9.0})
            await receiver.apply_network_profile(poor)
            await asyncio.sleep(4.0)
            await receiver.clear_network_profile()
            r10 = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
            record(
                "HF002-10", "Bandwidth recovery (Poor -> Strong)", r10["recovered"],
                f"vid={r10['video']['status']}({r10['video']['failure_reason']}, {r10['metrics']['rx_width']}x{r10['metrics']['rx_height']}), aud={r10['audio']['classification']}",
                rtc_ids=["RTC-048"], recovery_s=r10["recovery_s"],
            )

            # 11. Audio interoperability (BOT-11)
            record(
                "HF002-11", "Audio interoperability (BOT-11)", r10["audio"]["status"] == "PASS",
                f"{r10['audio']['classification']} (rms={r10['audio']['measurements'].get('maxRms')})",
                rtc_ids=["RTC-007"],
            )

            # 12. Mute/unmute (BOT-09)
            await sender.set_muted(True)
            await asyncio.sleep(0.8)
            await sender.set_muted(False)
            r12 = await wait_for_media_recovery(sender, receiver, timeout_s=15.0, check_video=False, check_audio=True)
            record(
                "HF002-12", "Mute/unmute (BOT-09)", r12["recovered"],
                f"{r12['audio']['classification']} (rms={r12['audio']['measurements'].get('maxRms')}, hz={r12['audio']['measurements'].get('dominantHz')})",
                rtc_ids=["RTC-008"], recovery_s=r12["recovery_s"],
            )

            # 13. Join/leave regression (BOT-10)
            third = await harness.create_participant(f"BOT10 Peer {run_tag}", shaped=False)
            await third.join_room(room_id)
            await asyncio.sleep(2.0)
            await third.context.close()
            r13 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
            record(
                "HF002-13", "Join/leave regression (BOT-10)", r13["recovered"],
                f"vid={r13['video']['status']}, aud={r13['audio']['classification']}",
                rtc_ids=["RTC-002", "RTC-004"], recovery_s=r13["recovery_s"],
            )

            # 14. Repeated recovery: MUST verify BOTH bounded PLI AND actual media recovery!
            await receiver.reset_recovery_events()
            cycles = 3 if quick else 5
            all_cycles_ok = True
            cycle_notes = []
            for ci in range(1, cycles + 1):
                await receiver.simulate_network_drop(2.0)
                rc = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                if not rc["recovered"]:
                    all_cycles_ok = False
                cycle_notes.append(f"c{ci}:{'OK' if rc['recovered'] else 'FAIL'}@{rc['recovery_s']}s")
            tel14 = await receiver.collect_telemetry()
            ws_ev = tel14.get("ws_recovery_events") or []
            bounded = len(ws_ev) <= (cycles * 3)
            ok14 = all_cycles_ok and bounded
            if not ok14:
                await receiver.screenshot(report_dir / "screenshots" / "hf002_fail_repeated.png")
            record(
                "HF002-14", f"Repeated recovery ({cycles} cycles + PLI cap)", ok14,
                f"wsRecoveryEvents={len(ws_ev)} (bounded={bounded}), cycles=[{', '.join(cycle_notes)}]",
                rtc_ids=["RTC-033", "RTC-092"], execution_scope="stateful",
            )

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        status = "FAIL" if any_fail else "PASS (PENDING HUMAN DEVICE TEST)"
        return {
            "status": status,
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "rows": rows,
            "sfu_metrics": sfu_metrics,
            "summary": f"HF002.4 video recovery ({shaping_mode}) ran {len(checks)} checks in `{room_id}`.",
        }
