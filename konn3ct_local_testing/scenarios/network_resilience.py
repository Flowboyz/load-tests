"""Upgraded Network Offline/Online & Reconnect Recovery (real Linux NetEm, audio+video+roster)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_roster_integrity
from scenarios.base import (
    BaseScenario,
    LogCallback,
    make_check,
    parse_outage_durations,
    wait_for_media_recovery,
)


class NetworkResilienceScenario(BaseScenario):
    id = "network_resilience"
    name = "Network Offline/Online & Reconnect Recovery"
    category = "browser"
    description = (
        "Tests real Linux NetEm WebRTC UDP/TCP outages (configurable durations) verifying "
        "actual rendered remote moving video, remote audio signal, zero duplicates, and recovery time."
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
                "checks": [make_check("NET-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        room_id = options.get("room") or config.room or f"playwright-net-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-net-{uuid.uuid4().hex[:6]}"
        quick = bool(options.get("quick_mode", False))
        drops = parse_outage_durations(options, [3, 5] if quick else [5, 15])
        run_tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"

        async with BrowserHarness(config, use_netem=True) as harness:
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

            for d_sec in drops:
                log_cb(f"[NetResilience] Simulating {d_sec}s outage ({shaping_mode})...")
                mode = await sender.simulate_network_drop(float(d_sec))
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                ok = rec["recovered"] and rost["status"] == "PASS"
                if not ok:
                    await receiver.screenshot(report_dir / "screenshots" / f"netres_fail_{d_sec}s.png")
                rtc_id = {3: "RTC-026", 5: "RTC-027", 10: "RTC-028", 15: "RTC-029", 20: "RTC-030", 30: "RTC-031", 60: "RTC-032"}.get(d_sec, "RTC-029")
                checks.append(make_check(
                    f"NET-{d_sec}S", f"Outage Drop ({d_sec}s) Full Media Recovery",
                    "PASS" if ok else "FAIL",
                    f"mode={mode}, vid={rec['video']['status']}({rec['video']['failure_reason']}), aud={rec['audio']['classification']}, roster={rost['status']}",
                    rtc_ids=[rtc_id], recovery_s=rec["recovery_s"],
                ))
                log_cb(f"[NetResilience] {d_sec}s -> {'PASS' if ok else 'FAIL'} @{rec['recovery_s']}s")

            await receiver.screenshot(report_dir / "screenshots" / "after_network_recovery.png")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "summary": f"Network resilience ({shaping_mode}) completed in `{room_id}`.",
        }
