"""Upgraded Network Offline/Online & Reconnect Recovery (QA-01 baseline, clean-link verify, attribution)."""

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
    parse_outage_durations,
    resolve_isolated_room,
    wait_for_media_recovery,
)


class NetworkResilienceScenario(BaseScenario):
    id = "network_resilience"
    name = "Network Offline/Online & Reconnect Recovery"
    category = "browser"
    description = (
        "Tests real Linux NetEm WebRTC UDP/TCP outages with mandatory healthy baseline gating, "
        "verified clean link between drops, rendered remote moving video, audio signal, zero duplicates, "
        "and full sender/receiver attribution diagnostics."
    )
    default_options = {"quick_mode": False, "outage_durations": [5, 15]}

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
                "checks": [make_check("NET-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRASTRUCTURE_ERROR")],
                "summary": err,
            }

        room_id, iso_mode = resolve_isolated_room(config, options, "net")
        quick = bool(options.get("quick_mode", False))
        drops = parse_outage_durations(options, [3, 5] if quick else [5, 15])
        run_tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"NetRes Sender {run_tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"NetRes Receiver {run_tag}", shaped=True, media_profile_index=1)
            shaping_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"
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
                check_id="NET-BASELINE",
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
                for d_sec in drops:
                    checks.append(make_blocked_dependent_check(
                        f"NET-{d_sec}S", f"Outage Drop ({d_sec}s) Full Media Recovery", base_chk,
                    ))
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"Network resilience stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}`.",
                }

            for d_sec in drops:
                if sender.shaper:
                    clean_s = await sender.shaper.clear_shaping(verify=True)
                    if clean_s and not clean_s.get("clean", True):
                        checks.append(make_check(
                            f"NET-{d_sec}S", f"Outage Drop ({d_sec}s) Full Media Recovery",
                            "FAIL", f"Sender link dirty before drop: {clean_s.get('reason')}",
                            failure_class="NETWORK_SIMULATION_ERROR",
                        ))
                        continue
                log_cb(f"[NetResilience] Simulating {d_sec}s outage ({shaping_mode})...")
                mode = await sender.simulate_network_drop(float(d_sec))
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                ok = rec["recovered"] and rost["status"] == "PASS"
                st = "PASS" if ok else rec.get("attributed_status", "FAIL")
                fc = "NONE" if ok else rec.get("failure_class", "APP_DEFECT")
                if not ok:
                    await receiver.screenshot(report_dir / "screenshots" / f"netres_fail_{d_sec}s.png")
                rtc_id = {3: "RTC-026", 5: "RTC-027", 10: "RTC-028", 15: "RTC-029", 20: "RTC-030", 30: "RTC-031", 60: "RTC-032"}.get(d_sec, "RTC-029")
                checks.append(make_check(
                    f"NET-{d_sec}S", f"Outage Drop ({d_sec}s) Full Media Recovery",
                    st,
                    f"mode={mode}, vid={rec['video']['status']}({rec['video']['failure_reason']}), aud={rec['audio']['classification']}, roster={rost['status']} | {rec.get('diag_summary', '')}",
                    rtc_ids=[rtc_id], failure_class=fc, recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"),
                ))
                log_cb(f"[NetResilience] {d_sec}s -> {st} ({fc}) @{rec['recovery_s']}s")

            await receiver.screenshot(report_dir / "screenshots" / "after_network_recovery.png")

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"Network resilience ({shaping_mode}) completed in `{room_id}`.",
        }
