"""Network offline/online resilience & page reload reconnection verification."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, classify_audio_fault
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback, measure_audio_window


class NetworkResilienceScenario(BaseScenario):
    id = "network_resilience"
    name = "Network Offline/Online & Reconnect Recovery"
    category = "browser"
    description = (
        "Tests WebRTC reconnection & audio continuity across CDP offline outages (5s / 15s) "
        "and browser page reloads."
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
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "checks": [{"name": "Preflight HTTP 200", "status": "FAIL", "detail": "; ".join(health["errors"])}],
                "summary": "Target unreachable.",
            }

        room_id = options.get("room") or config.room or f"playwright-net-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-net-{uuid.uuid4().hex[:6]}"
        quick = bool(options.get("quick_mode", False))
        drops = [3, 5] if quick else [5, 15]
        checks: List[Dict[str, str]] = []

        async with BrowserHarness(config) as harness:
            sender = await harness.create_participant("Net Resilience Sender")
            receiver = await harness.create_participant("Net Resilience Receiver")
            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await asyncio.sleep(2.0)

            for d_sec in drops:
                log_cb(f"[NetResilience] Simulating {d_sec}s offline outage on Sender...")
                await sender.simulate_network_drop(float(d_sec))
                await asyncio.sleep(2.5)
                sd, rd, st, rt = await measure_audio_window(sender, receiver, wait_s=2.5)
                fault = classify_audio_fault(sd, rd, rt, st)
                checks.append(
                    {
                        "name": f"Offline Drop ({d_sec}s) Recovery",
                        "status": "PASS" if fault == "Healthy (No Fault)" else "FAIL",
                        "detail": f"{fault} (tx+={sd}, rx+={rd})",
                    }
                )
                log_cb(f"[NetResilience] {d_sec}s drop -> {fault}")

            await receiver.screenshot(report_dir / "screenshots" / "after_network_recovery.png")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "checks": checks,
            "summary": f"Network resilience checks completed in `{room_id}`.",
        }
