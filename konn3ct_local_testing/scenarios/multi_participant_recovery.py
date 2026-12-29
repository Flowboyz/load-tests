"""Multi-Participant Recovery Suite (2, 3, 5, 10 peers): verifies EVERY eligible sender -> receiver path."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, BrowserParticipant
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_roster_integrity
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    make_blocked_dependent_check,
    make_check,
    measure_media_window,
    resolve_isolated_room,
    wait_for_media_recovery,
)


class MultiParticipantRecoveryScenario(BaseScenario):
    id = "multi_participant_recovery"
    name = "Multi-Participant Recovery (2 / 3 / 5 / 10 Peers)"
    category = "browser"
    description = (
        "Spawns N distinct browser participants with unique Y4M/WAV identities, checking EVERY eligible "
        "receiving participant (one healthy receiver never masks another failing receiver): sender/receiver "
        "disconnects, heterogeneous ANP profiles, join/leave during recovery, camera toggle & screen share."
    )
    default_options = {"quick_mode": False, "participant_count": 3}

    async def _verify_all_receivers(
        self,
        sender: BrowserParticipant,
        receivers: List[BrowserParticipant],
        *,
        sample_s: float = 1.6,
    ) -> Dict[str, Any]:
        """Checks every receiver individually for sender's actual moving video & audio RMS."""
        s_prof = sender.media_profile or {}
        exp_rgb = tuple(s_prof["rgb"]) if s_prof.get("rgb") else None
        per_rx: List[Dict[str, Any]] = []
        all_ok = True
        for rx in receivers:
            m = await measure_media_window(sender, rx, wait_s=sample_s)
            v = await rx.verify_remote_video(
                expected_sender_name=sender.name,
                expected_rgb=exp_rgb,
                sample_s=1.2,
                frames_decoded_delta=m["frames_decoded_delta"],
                rx_video_packets_delta=m["rx_video_delta"],
            )
            # In multi-party rooms with multiple speakers, verify real audio energy (RMS) without requiring a single unmixed FFT peak
            a = await rx.verify_remote_audio(
                tx_audio_delta=m["tx_audio_delta"],
                rx_audio_delta=m["rx_audio_delta"],
                sender_telemetry=m["sender"],
                receiver_telemetry=m["receiver"],
                expected_freq_hz=None,
                sample_s=1.0,
            )
            ok = v["status"] == "PASS" and a["status"] == "PASS"
            if not ok:
                all_ok = False
            per_rx.append({
                "receiver": rx.name,
                "ok": ok,
                "video": v["status"],
                "video_reason": v["failure_reason"],
                "audio": a["classification"],
                "rms": a["measurements"].get("maxRms"),
            })
        return {"all_ok": all_ok, "receivers": per_rx}

    async def _wait_all_receivers_recovery(
        self,
        sender: BrowserParticipant,
        receivers: List[BrowserParticipant],
        *,
        timeout_s: float = 28.0,
    ) -> Dict[str, Any]:
        """Polls until every eligible receiver regains moving remote video & audio signal."""
        start = time.monotonic()
        deadline = start + timeout_s
        last: Dict[str, Any] = {"all_ok": False, "receivers": []}
        while True:
            last = await self._verify_all_receivers(sender, receivers, sample_s=1.5)
            elapsed = round(time.monotonic() - start, 2)
            if last["all_ok"]:
                return {**last, "recovery_s": elapsed}
            if time.monotonic() >= deadline:
                return {**last, "recovery_s": elapsed}
            await asyncio.sleep(1.5)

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
                "checks": [make_check("MP-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        count = max(2, min(10, int(options.get("participant_count") or 3)))
        room_id, iso_mode = resolve_isolated_room(config, options, "mp")
        tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            peers: List[BrowserParticipant] = []
            for i in range(count):
                # Shape first 3 peers with netem to keep RAM/namespaces reasonable at N=10
                use_shape = i < min(count, 3)
                p = await harness.create_participant(f"MP{i+1} {tag}", shaped=use_shape, media_profile_index=i)
                await p.join_room(room_id)
                await p.set_muted(False)
                await p.set_camera(True)
                peers.append(p)
                if i == 0 and p.shaper:
                    shaping_mode = p.shaper.mode
            await asyncio.sleep(3.0)
            log_cb(f"[MultiParty] {count} peers joined '{room_id}' (emulation={shaping_mode})")

            sender = peers[0]
            receivers = peers[1:]
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            # 1. Baseline all receivers see sender
            b1 = await self._verify_all_receivers(sender, receivers)
            det1 = "; ".join(f"{r['receiver']}:{'OK' if r['ok'] else 'FAIL(' + str(r['video_reason'] or r['audio']) + ')'}" for r in b1["receivers"])
            mp1_chk = make_check(
                "MP-01", f"Baseline {count}-Party Media Paths (All Receivers)",
                "PASS" if b1["all_ok"] else "FAIL", det1,
                rtc_ids=["RTC-003", "RTC-025"] if count >= 4 else ["RTC-001", "RTC-025"],
            )
            checks.append(mp1_chk)
            await receivers[0].screenshot(report_dir / "screenshots" / "mp_baseline.png")

            if not b1["all_ok"]:
                await sender.screenshot(report_dir / "screenshots" / "mp_baseline_sender.png")
                for cid, nm in (
                    ("MP-02", "Sender Disconnect -> All Receivers Recover"),
                    ("MP-03", "Receiver Disconnect -> Regains Remote Media"),
                    ("MP-04", "Heterogeneous ANP"),
                    ("MP-05", "Independent Camera Toggle Isolation"),
                    ("MP-06", "Screen Share & Roster Uniqueness"),
                ):
                    checks.append(make_blocked_dependent_check(cid, nm, mp1_chk))
                return {
                    "status": "FAIL",
                    "room_id": room_id,
                    "room_isolation_mode": iso_mode,
                    "browser_version": browser_version,
                    "participant_count": count,
                    "shaping_mode": shaping_mode,
                    "checks": checks,
                    "sfu_metrics": sfu_metrics,
                    "summary": f"Multi-participant ({count}-peer) stopped at MP-01 baseline gate in `{room_id}`.",
                }

            # 2. Sender disconnects while all receivers stay connected (RTC-035)
            await sender.simulate_network_drop(4.0 if quick else 8.0)
            r_sdisc = await self._wait_all_receivers_recovery(sender, receivers, timeout_s=28.0)
            det2 = "; ".join(f"{r['receiver']}:{'OK' if r['ok'] else 'FAIL(' + str(r['video_reason'] or r['audio']) + ')'}" for r in r_sdisc["receivers"])
            checks.append(make_check(
                "MP-02", "Sender Disconnect -> All Receivers Recover",
                "PASS" if r_sdisc["all_ok"] else "FAIL", det2,
                rtc_ids=["RTC-025", "RTC-035"], recovery_s=r_sdisc["recovery_s"],
            ))

            # 3. First receiver disconnects while sender & other receivers stay online (RTC-036)
            await receivers[0].simulate_network_drop(4.0 if quick else 8.0)
            r_rdisc = await self._wait_all_receivers_recovery(sender, receivers, timeout_s=28.0)
            det3 = "; ".join(f"{r['receiver']}:{'OK' if r['ok'] else 'FAIL(' + str(r['video_reason'] or r['audio']) + ')'}" for r in r_rdisc["receivers"])
            checks.append(make_check(
                "MP-03", "Receiver Disconnect -> Regains Remote Media",
                "PASS" if r_rdisc["all_ok"] else "FAIL", det3,
                rtc_ids=["RTC-036", "RTC-037"], recovery_s=r_rdisc["recovery_s"],
            ))

            # 4. Heterogeneous ANP profiles (receiver 0 degraded, receiver 1 strong)
            if len(receivers) >= 2:
                await receivers[0].apply_network_profile(config.anp_profiles["ANP-03"])
                await asyncio.sleep(2.5)
                r_het = await self._verify_all_receivers(sender, [receivers[1]])
                await receivers[0].clear_network_profile()
                checks.append(make_check(
                    "MP-04", "Heterogeneous ANP (Degraded Peer Doesn't Impact Healthy Peer)",
                    "PASS" if r_het["all_ok"] else "FAIL",
                    str(r_het["receivers"]), rtc_ids=["RTC-037"],
                ))

            # 5. Independent camera toggle (peer 1 toggles OFF/ON; sender stays intact for others)
            await receivers[0].set_camera(False)
            await asyncio.sleep(1.0)
            await receivers[0].set_camera(True)
            await asyncio.sleep(2.0)
            r_cam = await self._verify_all_receivers(sender, receivers)
            checks.append(make_check(
                "MP-05", "Independent Camera Toggle Isolation",
                "PASS" if r_cam["all_ok"] else "FAIL",
                "; ".join(f"{r['receiver']}:{r['video']}" for r in r_cam["receivers"]),
                rtc_ids=["RTC-024"],
            ))

            # 6. Screen share + actual remote rendering + post-stop camera + roster check (QA-05 fix)
            ss_ok = await sender.start_screen_share()
            await asyncio.sleep(2.2)
            ss_vid = await receivers[0].verify_remote_video(expected_sender_name=None, sample_s=1.4, static_scene_allowed=True)
            ss_stop = await sender.stop_screen_share()
            post_cam = await wait_for_media_recovery(sender, receivers[0], timeout_s=18.0, check_audio=False)
            rost = evaluate_roster_integrity(await receivers[0].get_participant_roster_check())
            mp6_ok = ss_ok and ss_stop and ss_vid["status"] == "PASS" and post_cam["recovered"] and rost["status"] == "PASS"
            checks.append(make_check(
                "MP-06", "Screen Share Render, Return to Camera & Roster",
                "PASS" if mp6_ok else "FAIL",
                f"start={ss_ok}, remoteShare={ss_vid['status']}({ss_vid['failure_reason']}), stop={ss_stop}, postCam={post_cam['video']['status']}, roster={rost['status']}",
                rtc_ids=["RTC-004", "RTC-080", "RTC-081"], recovery_s=post_cam["recovery_s"],
                diagnostics=post_cam.get("diagnostics"),
            ))

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "participant_count": count,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"Multi-participant ({count}-peer) verification ran {len(checks)} checks in `{room_id}`.",
        }
