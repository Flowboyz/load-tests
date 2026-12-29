"""BOT-12 Upgraded Long-Running Stability Soak (30m/60m, periodic NetEm drops, resource leak checks)."""

from __future__ import annotations

import asyncio
import datetime
import time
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
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)


class SoakTestScenario(BaseScenario):
    id = "soak_test"
    name = "BOT-12: Long-Running Media Stability Soak (30m / 60m)"
    category = "browser"
    description = (
        "Sustains two-party distinct audio + video over configurable duration (Full: 30/60m, Quick: 2m) "
        "with optional periodic Linux NetEm interruptions (RTC-091), pixel/audio checks, and JS heap/DOM leak tracking (RTC-096)."
    )
    default_options = {"quick_mode": False, "soak_minutes": 30, "periodic_drop_s": 0}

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
                "checks": [make_check("SOAK-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "samples": [],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        soak_minutes = 2.0 if quick else max(1.0, float(options.get("soak_minutes", 30)))
        periodic_drop_s = int(options.get("periodic_drop_s") or 0)
        interval_s = 15.0 if quick else 30.0
        total_seconds = soak_minutes * 60.0
        room_id, iso_mode = resolve_isolated_room(config, options, "soak")
        run_tag = uuid.uuid4().hex[:4]

        samples: List[Dict[str, Any]] = []
        checks: List[Dict[str, Any]] = []
        sustained_failures = 0
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"Soak Sender {run_tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"Soak Receiver {run_tag}", shaped=True, media_profile_index=1)
            shaping_mode = sender.shaper.mode if sender.shaper else "cdp_fallback"
            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await asyncio.sleep(2.5)
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            base_ok, base_chk, _ = await establish_healthy_baseline(
                sender, receiver,
                check_id="BOT-12-BASELINE", name="Clean Link & Healthy Media Baseline",
                log_cb=log_cb, report_dir=report_dir,
                timeout_s=12.0, poll_wait_s=2.2,
                rtc_ids=["RTC-001", "RTC-016"], sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)
            if not base_ok:
                checks.append(make_blocked_dependent_check("BOT-12-MEDIA", "Sustained Media Stability", base_chk, execution_scope="stateful"))
                checks.append(make_blocked_dependent_check("BOT-12-RES", "Resource Leak Check", base_chk, execution_scope="stateful"))
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "soak_minutes": soak_minutes,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "samples": samples,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"BOT-12 soak stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}`.",
                }

            base_res = await receiver.collect_resource_metrics()
            started = time.monotonic()
            tick = 0
            while (time.monotonic() - started) < total_seconds:
                tick += 1
                rec_s = None
                if periodic_drop_s > 0 and tick % 3 == 0:
                    log_cb(f"[BOT-12 #{tick}] Injecting periodic {periodic_drop_s}s NetEm interruption...")
                    await sender.simulate_network_drop(float(periodic_drop_s))
                    res = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                    rec_s = res["recovery_s"]
                else:
                    res = await verify_pair_media(sender, receiver, wait_s=2.5)

                rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                res_mem = await receiver.collect_resource_metrics()
                ok = res["ok"] and rost["status"] == "PASS"
                if not ok:
                    sustained_failures += 1
                    await receiver.screenshot(report_dir / "screenshots" / f"soak_fail_tick{tick}.png")

                row = {
                    "tick": tick,
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                    "rx_audio_delta": res["metrics"]["rx_audio_delta"],
                    "rx_video_delta": res["metrics"]["rx_video_delta"],
                    "frames_decoded_delta": res["metrics"]["frames_decoded_delta"],
                    "video_status": res["video"]["status"],
                    "fault": res["audio"]["classification"],
                    "duplicates": 0 if rost["status"] == "PASS" else 1,
                    "console_errors": len(receiver.console_errors) + len(sender.console_errors),
                    "js_heap_mb": res_mem.get("jsHeapUsedMB"),
                    "dom_nodes": res_mem.get("domNodes"),
                    "active_pcs": res_mem.get("activePeerConnections"),
                    "recovery_s": rec_s,
                    "ok": ok,
                }
                samples.append(row)
                log_cb(
                    f"[BOT-12 #{tick}] vid={row['video_status']} aud={row['fault']} "
                    f"heap={row['js_heap_mb']}MB dom={row['dom_nodes']} pcs={row['active_pcs']}"
                )
                remaining = total_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    break
                await asyncio.sleep(min(interval_s, remaining))

            end_res = await receiver.collect_resource_metrics()
            await receiver.screenshot(report_dir / "screenshots" / "soak_end.png")
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

        heap_growth = None
        if base_res.get("jsHeapUsedMB") is not None and end_res.get("jsHeapUsedMB") is not None:
            heap_growth = round(end_res["jsHeapUsedMB"] - base_res["jsHeapUsedMB"], 2)
        dom_growth = int(end_res.get("domNodes") or 0) - int(base_res.get("domNodes") or 0)

        rtc_soak = ["RTC-089"] if soak_minutes < 55 else ["RTC-089", "RTC-090"]
        if periodic_drop_s > 0:
            rtc_soak.append("RTC-091")
        end_host = capture_host_resources()
        checks.append(make_check(
            "BOT-12-MEDIA", f"Sustained Media Stability ({soak_minutes}m, {len(samples)} ticks)",
            "PASS" if (sustained_failures == 0 and len(samples) > 0) else "FAIL",
            f"failed_ticks={sustained_failures}/{len(samples)}, shaping={shaping_mode}",
            rtc_ids=rtc_soak, execution_scope="stateful",
        ))
        # Resource leak guard (flag excessive heap growth > 150 MB or DOM explosion > 1500 nodes)
        leak_ok = (heap_growth is None or heap_growth <= 150.0) and dom_growth <= 1500 and bool(end_host.get("infra_healthy", True))
        checks.append(make_check(
            "BOT-12-RES", "Resource Leak Check (Heap / DOM / PCs / Host)",
            "PASS" if leak_ok else "FAIL",
            f"heapDeltaMB={heap_growth}, domDelta={dom_growth}, activePCs={end_res.get('activePeerConnections')}, hostCpu={end_host.get('cpu_util_pct')}%, memAvailMB={end_host.get('mem_available_mb')}",
            rtc_ids=["RTC-096"], execution_scope="stateful",
            diagnostics={"host_resources_end": end_host},
        ))

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "soak_minutes": soak_minutes,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "samples": samples,
            "sfu_metrics": sfu_metrics,
            "summary": f"BOT-12 soak ({soak_minutes}m, {len(samples)} ticks) in `{room_id}`. Failed ticks: {sustained_failures}.",
        }
