"""Combined End-to-End Customer Journeys J1–J5 (RTC-097..RTC-100) with continuous checkpoint capture."""

from __future__ import annotations

import asyncio
import time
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
    verify_pair_media,
    wait_for_media_recovery,
)

ALL_JOURNEYS = ["J1", "J2", "J3", "J4", "J5"]


class CustomerJourneysScenario(BaseScenario):
    id = "customer_journeys"
    name = "Combined Customer Journeys (J1–J5)"
    category = "browser"
    description = (
        "Executes continuous multi-step workflows capturing media & UI states at EVERY checkpoint: "
        "J1 (15s outage + mute/unmute), J2 (screen share + outage + stop), J3 (audio-only + dismiss + reset), "
        "J4 (tab BG + outage + resume), J5 (3-party repeated outages + join/leave + cam toggle + screen share)."
    )
    default_options = {"quick_mode": False, "selected_tests": list(ALL_JOURNEYS)}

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
                "checks": [make_check("J-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        raw_sel = options.get("selected_tests") or options.get("selected_journeys")
        if isinstance(raw_sel, str) and raw_sel.strip():
            selected = [x.strip().upper() for x in raw_sel.split(",") if x.strip()]
        elif isinstance(raw_sel, list) and raw_sel:
            selected = [str(x).strip().upper() for x in raw_sel if str(x).strip()]
        else:
            selected = list(ALL_JOURNEYS)
        selected = [s for s in selected if s in ALL_JOURNEYS] or list(ALL_JOURNEYS)

        room_id, iso_mode = resolve_isolated_room(config, options, "jrn")
        tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"JRN Sender {tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"JRN Receiver {tag}", shaped=True, media_profile_index=1)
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
                check_id="JRN-BASELINE", name="Clean Link & Healthy Media Baseline",
                log_cb=log_cb, report_dir=report_dir,
                timeout_s=12.0, poll_wait_s=2.0,
                rtc_ids=["RTC-001", "RTC-016"], sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)
            if not base_ok:
                for jid in selected:
                    checks.append(make_blocked_dependent_check(
                        jid, f"Journey {jid} (Blocked by Baseline)", base_chk, execution_scope="stateful",
                    ))
                return {
                    "status": base_chk["status"],
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"Customer journeys stopped at baseline gate ({base_chk['failure_class']}) in `{room_id}`.",
                }

            # J1: Join -> cam/mic -> 15s outage -> restore -> verify -> mute/unmute -> verify
            if "J1" in selected:
                cp1 = await verify_pair_media(sender, receiver, wait_s=1.8)
                await sender.simulate_network_drop(8.0 if quick else 15.0)
                cp2 = await wait_for_media_recovery(sender, receiver, timeout_s=30.0)
                await sender.set_muted(True)
                await asyncio.sleep(0.6)
                await sender.set_muted(False)
                cp3 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0, check_video=False, check_audio=True)
                ok = cp1["ok"] and cp2["recovered"] and cp3["recovered"]
                if not ok:
                    await receiver.screenshot(report_dir / "screenshots" / "j1_fail.png")
                checks.append(make_check(
                    "J1", "Join -> 15s Outage -> Recover -> Mute/Unmute",
                    "PASS" if ok else "FAIL",
                    f"base={cp1['ok']}, postOutage={cp2['recovered']}@{cp2['recovery_s']}s, postMute={cp3['recovered']}",
                    rtc_ids=["RTC-097"], recovery_s=cp2["recovery_s"],
                    diagnostics=cp2.get("diagnostics"), execution_scope="stateful",
                ))
                log_cb(f"[Journey] J1 -> {'PASS' if ok else 'FAIL'}")

            # J2: Screen share -> outage -> recover -> stop share -> verify camera + controls
            if "J2" in selected:
                started = await sender.start_screen_share()
                await asyncio.sleep(1.8)
                ss_vid = await receiver.verify_remote_video(expected_sender_name=None, sample_s=1.4, static_scene_allowed=True)
                await sender.simulate_network_drop(5.0 if quick else 10.0)
                cp_rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0, check_video=False, check_audio=True)
                stopped = await sender.stop_screen_share()
                cp_cam = await wait_for_media_recovery(sender, receiver, timeout_s=20.0, check_audio=False)
                chat_ok = await sender.send_chat_and_check(receiver, f"J2-OK-{tag}")
                ok = started and ss_vid["status"] == "PASS" and cp_rec["recovered"] and stopped and cp_cam["recovered"] and chat_ok
                if not ok:
                    await receiver.screenshot(report_dir / "screenshots" / "j2_fail.png")
                checks.append(make_check(
                    "J2", "Screen Share -> Outage -> Stop -> Camera & Controls",
                    "PASS" if ok else "FAIL",
                    f"start={started}, remoteShare={ss_vid['status']}, audRec={cp_rec['recovered']}, stop={stopped}, camRec={cp_cam['recovered']}, chat={chat_ok}",
                    rtc_ids=["RTC-080", "RTC-098"], recovery_s=cp_cam["recovery_s"],
                    diagnostics=cp_cam.get("diagnostics"), execution_scope="stateful",
                ))
                log_cb(f"[Journey] J2 -> {'PASS' if ok else 'FAIL'}")

            # J3: Degrade to audio-only -> dismiss -> recover normal -> re-degrade -> banner reappears
            if "J3" in selected:
                extreme = config.anp_profiles["ANP-06"]
                await receiver.apply_network_profile(extreme)
                shown = False
                deadline = time.monotonic() + 20.0
                while time.monotonic() < deadline:
                    if (await receiver.detect_audio_only_notice()).get("hasBannerText"):
                        shown = True
                        break
                    await asyncio.sleep(1.5)
                dismissed = await receiver.dismiss_audio_only_notice()
                await receiver.clear_network_profile()
                r0 = time.monotonic()
                reset_ok = False
                while (time.monotonic() - r0) < 65.0:
                    if (await receiver.detect_audio_only_notice()).get("degradationStage") == "normal":
                        reset_ok = True
                        break
                    await asyncio.sleep(2.0)
                await receiver.apply_network_profile(extreme)
                reappeared = False
                deadline2 = time.monotonic() + 20.0
                while time.monotonic() < deadline2:
                    if (await receiver.detect_audio_only_notice()).get("hasBannerText"):
                        reappeared = True
                        break
                    await asyncio.sleep(1.5)
                await receiver.clear_network_profile()
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                ok = shown and dismissed and reset_ok and reappeared and rec["recovered"]
                checks.append(make_check(
                    "J3", "Audio-Only -> Dismiss -> Reset -> Re-Degrade (NetEm Twin)",
                    "PASS" if ok else "FAIL",
                    f"shown={shown}, dismissed={dismissed}, reset={reset_ok}, reappeared={reappeared}, rec={rec['recovered']}",
                    rtc_ids=["RTC-066", "RTC-099"], recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"), execution_scope="stateful",
                ))
                log_cb(f"[Journey] J3 -> {'PASS' if ok else 'FAIL'}")

            # J4: Background tab -> outage -> resume -> verify media & indicators
            if "J4" in selected:
                await receiver.background_tab(3.0 if quick else 8.0)
                await sender.simulate_network_drop(4.0 if quick else 8.0)
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                ok = rec["recovered"] and rost["status"] == "PASS"
                checks.append(make_check(
                    "J4", "Background Tab -> Outage -> Resume -> Verify",
                    "PASS" if ok else "FAIL",
                    f"vid={rec['video']['status']}, aud={rec['audio']['classification']}, roster={rost['status']}",
                    rtc_ids=["RTC-074", "RTC-097"], recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"), execution_scope="stateful",
                ))
                log_cb(f"[Journey] J4 -> {'PASS' if ok else 'FAIL'}")

            # J5: 3-party -> repeated interruptions -> cam toggle -> join/leave -> share -> continue
            if "J5" in selected:
                p3 = await harness.create_participant(f"JRN Third {tag}", shaped=False, media_profile_index=2)
                await p3.join_room(room_id)
                await asyncio.sleep(2.0)
                await sender.simulate_network_drop(3.0 if quick else 6.0)
                await sender.set_camera(False)
                await asyncio.sleep(0.8)
                await sender.set_camera(True)
                await p3.context.close()
                await asyncio.sleep(1.5)
                ss_ok = await sender.start_screen_share()
                await asyncio.sleep(1.2)
                await sender.stop_screen_share()
                rec = await wait_for_media_recovery(sender, receiver, timeout_s=25.0)
                rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                ok = ss_ok and rec["recovered"] and rost["status"] == "PASS"
                checks.append(make_check(
                    "J5", "Multi-Party -> Outage -> Join/Leave -> Cam/Share -> Continue",
                    "PASS" if ok else "FAIL",
                    f"share={ss_ok}, vid={rec['video']['status']}, aud={rec['audio']['classification']}, roster={rost['status']}",
                    rtc_ids=["RTC-100"], recovery_s=rec["recovery_s"],
                    diagnostics=rec.get("diagnostics"), execution_scope="stateful",
                ))
                log_cb(f"[Journey] J5 -> {'PASS' if ok else 'FAIL'}")

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"Customer journeys ({selected}) ran {len(checks)} workflow checks in `{room_id}`.",
        }
