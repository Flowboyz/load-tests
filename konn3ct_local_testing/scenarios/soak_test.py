"""BOT-12: Long-running stability soak verification (sustained media, errors, DOM stability)."""

from __future__ import annotations

import asyncio
import datetime
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, classify_audio_fault
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback, measure_media_window


class SoakTestScenario(BaseScenario):
    id = "soak_test"
    name = "BOT-12: Long-Running Media Stability Soak"
    category = "browser"
    description = (
        "Sustains two-party audio + video over a configurable duration (default 15m, quick 2m), "
        "checking every 30s for sustained RTP flow, console/page errors, and zero phantom duplicates."
    )
    default_options = {"quick_mode": False, "soak_minutes": 15}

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
                "samples": [],
                "summary": "Target unreachable during preflight.",
            }

        quick = bool(options.get("quick_mode", False))
        soak_minutes = 2.0 if quick else max(1.0, float(options.get("soak_minutes", 15)))
        interval_s = 15.0 if quick else 30.0
        total_seconds = soak_minutes * 60.0
        room_id = options.get("room") or config.room or f"playwright-soak-{uuid.uuid4().hex[:6]}"
        if room_id in ("dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-soak-{uuid.uuid4().hex[:6]}"

        samples: List[Dict[str, Any]] = []
        sustained_failures = 0

        async with BrowserHarness(config) as harness:
            sender = await harness.create_participant("BOT-12 Soak Sender")
            receiver = await harness.create_participant("BOT-12 Soak Receiver")
            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await asyncio.sleep(3.0)

            started = asyncio.get_event_loop().time()
            tick = 0
            while (asyncio.get_event_loop().time() - started) < total_seconds:
                tick += 1
                m = await measure_media_window(sender, receiver, wait_s=3.0)
                fault = classify_audio_fault(m["tx_audio_delta"], m["rx_audio_delta"], m["receiver"], m["sender"])
                roster = await receiver.get_participant_roster_check()
                ok = (fault == "Healthy (No Fault)") and m["rx_video_delta"] > 0 and roster["duplicateIds"] == 0
                if not ok:
                    sustained_failures += 1
                row = {
                    "tick": tick,
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                    "rx_audio_delta": m["rx_audio_delta"],
                    "rx_video_delta": m["rx_video_delta"],
                    "frames_decoded_delta": m["frames_decoded_delta"],
                    "fault": fault,
                    "duplicates": roster["duplicateIds"],
                    "console_errors": len(receiver.console_errors) + len(sender.console_errors),
                    "ok": ok,
                }
                samples.append(row)
                log_cb(
                    f"[BOT-12 #{tick}] rxAud+={row['rx_audio_delta']} rxVid+={row['rx_video_delta']} "
                    f"frames+={row['frames_decoded_delta']} fault={fault} err={row['console_errors']}"
                )
                remaining = total_seconds - (asyncio.get_event_loop().time() - started)
                if remaining <= 0:
                    break
                await asyncio.sleep(min(interval_s, remaining))

            await receiver.screenshot(report_dir / "screenshots" / "soak_end.png")

        status = "PASS" if sustained_failures == 0 and len(samples) > 0 else "FAIL"
        return {
            "status": status,
            "room_id": room_id,
            "soak_minutes": soak_minutes,
            "samples": samples,
            "summary": f"BOT-12 soak ran {soak_minutes}m ({len(samples)} samples) in `{room_id}`. Failed samples: {sustained_failures}.",
        }
