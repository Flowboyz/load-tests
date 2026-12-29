"""HF003.1 30-Scenario Verification Suite (HF003-R01..R30, QA-01..04, QA-15, QA-25)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness, parse_room_slug
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_roster_integrity
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    aggregate_repetition_flakiness,
    block_dependent_checks,
    establish_healthy_baseline,
    make_check,
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)

ALL_HF003_IDS = [f"HF003-R{i:02d}" for i in range(1, 31)]

HF003_META: Dict[str, tuple[str, List[str]]] = {
    "HF003-R01": ("Healthy initial camera connection", ["RTC-001", "RTC-016"]),
    "HF003-R02": ("Remote video rendering at 320x240 source", ["RTC-016", "RTC-017"]),
    "HF003-R03": ("Remote video rendering at 640x360 source", ["RTC-016", "RTC-017"]),
    "HF003-R04": ("Camera OFF -> ON restoration", ["RTC-018", "RTC-019"]),
    "HF003-R05": ("Camera intentionally disabled during degradation", ["RTC-044", "RTC-059"]),
    "HF003-R06": ("Screen sharing & camera restoration", ["RTC-079", "RTC-080"]),
    "HF003-R07": ("3-second interruption recovery", ["RTC-026"]),
    "HF003-R08": ("5-second interruption recovery", ["RTC-027"]),
    "HF003-R09": ("10-second interruption recovery", ["RTC-028"]),
    "HF003-R10": ("15-second interruption recovery", ["RTC-029"]),
    "HF003-R11": ("20-second interruption recovery", ["RTC-030"]),
    "HF003-R12": ("30-second interruption recovery", ["RTC-031"]),
    "HF003-R13": ("60-second interruption recovery", ["RTC-032"]),
    "HF003-R14": ("Asymmetric upload impairment", ["RTC-049"]),
    "HF003-R15": ("Asymmetric download impairment", ["RTC-050"]),
    "HF003-R16": ("High latency (320ms, 0% loss)", ["RTC-051"]),
    "HF003-R17": ("High jitter (120ms, 1% loss)", ["RTC-052"]),
    "HF003-R18": ("Combined packet loss, latency & jitter", ["RTC-054"]),
    "HF003-R19": ("Gradual degradation & restoration ramp", ["RTC-047", "RTC-048"]),
    "HF003-R20": ("Automatic Audio-Only activation", ["RTC-062"]),
    "HF003-R21": ("Manual Audio-Only selection", ["RTC-056"]),
    "HF003-R22": ("Restore Video action", ["RTC-066", "RTC-067"]),
    "HF003-R23": ("Notification dismissal & accessibility", ["RTC-064", "RTC-065"]),
    "HF003-R24": ("Repeated interruptions (bounded recovery)", ["RTC-033", "RTC-034"]),
    "HF003-R25": ("Multiple participants (3-party media)", ["RTC-003", "RTC-035"]),
    "HF003-R26": ("Cross-pod signaling verification", ["RTC-085"]),
    "HF003-R27": ("Stale participant snapshot rejection", ["RTC-085"]),
    "HF003-R28": ("Adaptation epoch reset consistency", ["RTC-063", "RTC-085"]),
    "HF003-R29": ("Camera privacy preservation", ["RTC-018", "RTC-059"]),
    "HF003-R30": ("Combined audio, video & meeting regression", ["RTC-082", "RTC-083", "RTC-097"]),
}


class HF003VerificationScenario(BaseScenario):
    id = "hf003_verification"
    name = "HF003.1 Mandatory Verification (HF003-R01..R30)"
    category = "browser"
    description = (
        "Executes the CTO's 30 HF003.1 verification scenarios with mandatory baseline gating, "
        "configurable camera fixtures (320x240 default, 640x360 widescreen), asymmetric NetEm, "
        "signaling/Redis consistency state inspection, and zero-cascade dependency blocking."
    )
    default_options = {
        "quick_mode": False,
        "selected_tests": list(ALL_HF003_IDS),
        "camera_resolution": "320x240",
        "repetitions": 1,
    }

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
                "room_id": parse_room_slug(options.get("room") or config.room),
                "checks": [make_check("HF003-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRASTRUCTURE_ERROR")],
                "summary": err,
            }

        raw_sel = options.get("selected_tests")
        if isinstance(raw_sel, str) and raw_sel.strip():
            selected = [x.strip().upper() for x in raw_sel.split(",") if x.strip()]
        elif isinstance(raw_sel, list) and raw_sel:
            selected = [str(x).strip().upper() for x in raw_sel if str(x).strip()]
        else:
            selected = list(ALL_HF003_IDS)
        selected = [s for s in selected if s in HF003_META] or list(ALL_HF003_IDS)

        quick = bool(options.get("quick_mode", False))
        cam_res = str(options.get("camera_resolution") or "320x240")
        reps = max(1, min(5, int(options.get("repetitions") or 1)))
        room_input = options.get("room") or config.room
        room_id, iso_mode = resolve_isolated_room(config, {**options, "room": parse_room_slug(room_input)}, "hf003")
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        sfu_metrics: Dict[str, Any] = {"status": "UNAVAILABLE"}

        async with BrowserHarness(config, use_netem=True) as harness:
            for rep in range(1, reps + 1):
                pfx = f"R{rep}-" if reps > 1 else ""
                tag = uuid.uuid4().hex[:4]
                sender = await harness.create_participant(
                    f"[QA] HF003 Sender {tag}", shaped=True, media_profile_index=0, camera_resolution=cam_res,
                )
                receiver = await harness.create_participant(
                    f"[QA] HF003 Receiver {tag}", shaped=True, media_profile_index=1, camera_resolution=cam_res,
                )
                shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
                await sender.join_room(room_id)
                await receiver.join_room(room_id)
                await sender.set_muted(False)
                await receiver.set_muted(False)
                await sender.set_camera(True)
                await receiver.set_camera(True)
                await asyncio.sleep(2.0)
                sfu_metrics = await fetch_sfu_metrics(config, room_id)

                # QA-01: Mandatory healthy baseline
                base_ok, base_chk, base_res = await establish_healthy_baseline(
                    sender, receiver,
                    check_id=f"{pfx}HF003-R01",
                    name=HF003_META["HF003-R01"][0],
                    log_cb=log_cb, report_dir=report_dir,
                    timeout_s=12.0 if quick else 18.0,
                    rtc_ids=HF003_META["HF003-R01"][1],
                    sfu_metrics=sfu_metrics,
                )
                if "HF003-R01" in selected:
                    checks.append(base_chk)

                if not base_ok:
                    dep_specs = [
                        (f"{pfx}{sid}", HF003_META[sid][0], HF003_META[sid][1])
                        for sid in selected if sid != "HF003-R01"
                    ]
                    checks.extend(block_dependent_checks(dep_specs, base_chk))
                    continue

                if "HF003-R02" in selected:
                    res = await verify_pair_media(sender, receiver, wait_s=2.0, sfu_metrics=sfu_metrics)
                    ok = res["ok"] if cam_res == "320x240" else (res["ok"] and res["metrics"]["rx_width"] > 0)
                    checks.append(make_check(
                        f"{pfx}HF003-R02", HF003_META["HF003-R02"][0],
                        res["attributed_status"] if not ok else "PASS",
                        f"src={cam_res} | {res['diag_summary']}",
                        rtc_ids=HF003_META["HF003-R02"][1],
                        failure_class="NONE" if ok else res["failure_class"],
                        diagnostics=res["diagnostics"],
                    ))

                if "HF003-R03" in selected:
                    if cam_res == "640x360":
                        res = await verify_pair_media(sender, receiver, wait_s=2.0, sfu_metrics=sfu_metrics)
                        checks.append(make_check(
                            f"{pfx}HF003-R03", HF003_META["HF003-R03"][0],
                            "PASS" if res["ok"] else res["attributed_status"],
                            f"src=640x360 | {res['diag_summary']}",
                            rtc_ids=HF003_META["HF003-R03"][1],
                            failure_class="NONE" if res["ok"] else res["failure_class"],
                            diagnostics=res["diagnostics"],
                        ))
                    else:
                        p640 = await harness.create_participant(
                            f"[QA] HF003 Widescreen {tag}", shaped=False, media_profile_index=2, camera_resolution="640x360",
                        )
                        try:
                            await p640.join_room(room_id)
                            await p640.set_camera(True)
                            await p640.set_muted(False)
                            await asyncio.sleep(2.5)
                            r640 = await verify_pair_media(p640, receiver, wait_s=2.0, sfu_metrics=sfu_metrics)
                            checks.append(make_check(
                                f"{pfx}HF003-R03", HF003_META["HF003-R03"][0],
                                "PASS" if r640["ok"] else r640["attributed_status"],
                                f"src=640x360 | {r640['diag_summary']}",
                                rtc_ids=HF003_META["HF003-R03"][1],
                                failure_class="NONE" if r640["ok"] else r640["failure_class"],
                                diagnostics=r640["diagnostics"],
                            ))
                        finally:
                            await p640.context.close()

                if "HF003-R04" in selected:
                    await sender.set_camera(False)
                    await asyncio.sleep(1.2)
                    await sender.set_camera(True)
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                    checks.append(make_check(
                        f"{pfx}HF003-R04", HF003_META["HF003-R04"][0],
                        "PASS" if rec["recovered"] else rec.get("attributed_status", "FAIL"),
                        rec.get("diag_summary", ""),
                        rtc_ids=HF003_META["HF003-R04"][1],
                        failure_class="NONE" if rec["recovered"] else rec.get("failure_class", "APP_DEFECT"),
                        recovery_s=rec["recovery_s"], diagnostics=rec.get("diagnostics"),
                    ))

                if "HF003-R05" in selected or "HF003-R29" in selected:
                    await sender.set_camera(False)
                    await asyncio.sleep(1.0)
                    await receiver.apply_network_profile(config.anp_profiles["ANP-04"])
                    await asyncio.sleep(2.5)
                    v_off = await verify_pair_media(sender, receiver, wait_s=1.8, intentionally_video_off=True)
                    await receiver.clear_network_profile()
                    await asyncio.sleep(1.5)
                    after_off = await receiver.verify_remote_video(expected_sender_name=sender.name, sample_s=1.0)
                    priv_ok = after_off["status"] != "PASS"
                    if "HF003-R05" in selected:
                        checks.append(make_check(
                            f"{pfx}HF003-R05", HF003_META["HF003-R05"][0],
                            "PASS" if priv_ok else "FAIL",
                            f"cameraStayedOffDuringRecovery={priv_ok}",
                            rtc_ids=HF003_META["HF003-R05"][1],
                            failure_class="NONE" if priv_ok else "APP_DEFECT",
                            diagnostics=v_off["diagnostics"],
                        ))
                    if "HF003-R29" in selected:
                        checks.append(make_check(
                            f"{pfx}HF003-R29", HF003_META["HF003-R29"][0],
                            "PASS" if priv_ok else "FAIL",
                            f"privacyPreserved={priv_ok}, remoteAfterRecovery={after_off['status']}",
                            rtc_ids=HF003_META["HF003-R29"][1],
                            failure_class="NONE" if priv_ok else "APP_DEFECT",
                        ))
                    await sender.set_camera(True)
                    await wait_for_media_recovery(sender, receiver, timeout_s=18.0)

                if "HF003-R06" in selected:
                    started = await sender.start_screen_share()
                    await asyncio.sleep(2.0)
                    ss = await receiver.verify_remote_video(sample_s=1.2, static_scene_allowed=True)
                    stopped = await sender.stop_screen_share()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=20.0, check_audio=False)
                    ok = started and stopped and ss["status"] == "PASS" and rec["recovered"]
                    checks.append(make_check(
                        f"{pfx}HF003-R06", HF003_META["HF003-R06"][0],
                        "PASS" if ok else "FAIL",
                        f"started={started}, remoteShare={ss['status']}, stopped={stopped}, postCam={rec['video']['status']}",
                        rtc_ids=HF003_META["HF003-R06"][1], recovery_s=rec["recovery_s"],
                        failure_class="NONE" if ok else "APP_DEFECT", diagnostics=rec.get("diagnostics"),
                    ))

                outage_map = [
                    ("HF003-R07", 3), ("HF003-R08", 5), ("HF003-R09", 10),
                    ("HF003-R10", 15), ("HF003-R11", 20), ("HF003-R12", 30), ("HF003-R13", 60),
                ]
                for oid, d_sec in outage_map:
                    if oid not in selected:
                        continue
                    if quick and d_sec > 10:
                        checks.append(make_check(
                            f"{pfx}{oid}", HF003_META[oid][0], "SKIPPED",
                            f"Skipped in Quick Smoke mode (duration={d_sec}s).",
                            rtc_ids=HF003_META[oid][1], failure_class="BLOCKED_DEPENDENCY",
                        ))
                        continue
                    await sender.clear_network_profile()
                    await receiver.clear_network_profile()
                    mode = await sender.simulate_network_drop(float(d_sec))
                    await sender.click_retry_connection()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=max(30.0, d_sec * 0.6 + 15.0))
                    rost = evaluate_roster_integrity(await receiver.get_participant_roster_check())
                    ok = rec["recovered"] and rost["status"] == "PASS"
                    checks.append(make_check(
                        f"{pfx}{oid}", HF003_META[oid][0],
                        "PASS" if ok else rec.get("attributed_status", "FAIL"),
                        f"mode={mode}, actualDrop={sender.shaper.last_blackout_actual_s if sender.shaper else d_sec}s, roster={rost['status']} | {rec.get('diag_summary', '')}",
                        rtc_ids=HF003_META[oid][1],
                        failure_class="NONE" if ok else rec.get("failure_class", "APP_DEFECT"),
                        recovery_s=rec["recovery_s"], diagnostics=rec.get("diagnostics"),
                    ))

                imp_specs = [
                    ("HF003-R14", "sender", {"direction": "uplink", "up_kbps": 600, "up_rtt_ms": 50, "up_jitter_ms": 15, "up_loss_pct": 8.0}),
                    ("HF003-R15", "receiver", {"direction": "downlink", "down_kbps": 800, "down_rtt_ms": 50, "down_jitter_ms": 15, "down_loss_pct": 8.0}),
                    ("HF003-R16", "receiver", {"direction": "both", "down_kbps": 5000, "up_kbps": 2500, "rtt_ms": 320, "jitter_ms": 5, "loss_pct": 0.0}),
                    ("HF003-R17", "receiver", {"direction": "both", "down_kbps": 3000, "up_kbps": 1500, "rtt_ms": 100, "jitter_ms": 120, "loss_pct": 1.0}),
                    ("HF003-R18", "receiver", {"direction": "both", "down_kbps": 500, "up_kbps": 350, "rtt_ms": 280, "jitter_ms": 60, "loss_pct": 7.0}),
                ]
                for iid, who, prof in imp_specs:
                    if iid not in selected:
                        continue
                    peer = sender if who == "sender" else receiver
                    await peer.apply_network_profile(prof)
                    probe = await peer.shaper.measure_link_probe(count=20) if peer.shaper else {"verified_effective": False}
                    await asyncio.sleep(2.0 if quick else 3.5)
                    during = await verify_pair_media(sender, receiver, wait_s=1.8, net_probe=probe, sfu_metrics=sfu_metrics)
                    await peer.clear_network_profile()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=22.0)
                    ok = during["audio"]["status"] == "PASS" and rec["recovered"]
                    checks.append(make_check(
                        f"{pfx}{iid}", HF003_META[iid][0],
                        "PASS" if ok else rec.get("attributed_status", "FAIL"),
                        f"probeRtt={probe.get('avg_rtt_ms')}ms(loss={probe.get('loss_pct')}%) | {rec.get('diag_summary', '')}",
                        rtc_ids=HF003_META[iid][1],
                        failure_class="NONE" if ok else rec.get("failure_class", "APP_DEFECT"),
                        recovery_s=rec["recovery_s"], diagnostics=rec.get("diagnostics"),
                    ))

                if "HF003-R19" in selected and receiver.shaper:
                    seq = [config.anp_profiles[k] for k in ("ANP-01", "ANP-02", "ANP-03", "ANP-04", "ANP-03", "ANP-02", "ANP-01")]
                    await receiver.shaper.apply_gradual_ramp(seq, step_s=1.5 if quick else 2.5)
                    await receiver.clear_network_profile()
                    rec = await wait_for_media_recovery(sender, receiver, timeout_s=22.0)
                    checks.append(make_check(
                        f"{pfx}HF003-R19", HF003_META["HF003-R19"][0],
                        "PASS" if rec["recovered"] else "FAIL",
                        rec.get("diag_summary", ""),
                        rtc_ids=HF003_META["HF003-R19"][1], recovery_s=rec["recovery_s"],
                        failure_class="NONE" if rec["recovered"] else rec.get("failure_class", "APP_DEFECT"),
                        diagnostics=rec.get("diagnostics"),
                    ))

                if any(x in selected for x in ("HF003-R20", "HF003-R22", "HF003-R23")):
                    await receiver.apply_network_profile(config.anp_profiles["ANP-06"])
                    await asyncio.sleep(5.0 if quick else 8.0)
                    notice = await receiver.detect_audio_only_notice()
                    if "HF003-R20" in selected:
                        ao_ok = bool(notice.get("hasBanner"))
                        checks.append(make_check(
                            f"{pfx}HF003-R20", HF003_META["HF003-R20"][0],
                            "PASS" if ao_ok else "FAIL", f"banner={notice}",
                            rtc_ids=HF003_META["HF003-R20"][1],
                        ))
                    if "HF003-R23" in selected:
                        a11y = await receiver.inspect_dismiss_accessibility(activate_via_keyboard=False)
                        dis_ok = await receiver.dismiss_audio_only_notice()
                        ok23 = dis_ok and bool(a11y.get("found"))
                        checks.append(make_check(
                            f"{pfx}HF003-R23", HF003_META["HF003-R23"][0],
                            "PASS" if ok23 else "FAIL", f"dismissed={dis_ok}, a11y={a11y}",
                            rtc_ids=HF003_META["HF003-R23"][1],
                        ))
                    await receiver.clear_network_profile()
                    if "HF003-R22" in selected:
                        clicked = await receiver.click_restore_video()
                        rec22 = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
                        ok22 = rec22["recovered"]
                        checks.append(make_check(
                            f"{pfx}HF003-R22", HF003_META["HF003-R22"][0],
                            "PASS" if ok22 else "FAIL", f"restoreClicked={clicked} | {rec22.get('diag_summary', '')}",
                            rtc_ids=HF003_META["HF003-R22"][1], recovery_s=rec22["recovery_s"],
                            diagnostics=rec22.get("diagnostics"),
                        ))

                if "HF003-R21" in selected:
                    checks.append(make_check(
                        f"{pfx}HF003-R21", HF003_META["HF003-R21"][0], "BLOCKED",
                        "Manual Audio-Only UI contract requires Product specification confirmation.",
                        rtc_ids=HF003_META["HF003-R21"][1], failure_class="BLOCKED_REQUIREMENT",
                    ))

                if "HF003-R24" in selected:
                    cycles = 3 if quick else 5
                    ok24 = True
                    notes = []
                    for ci in range(1, cycles + 1):
                        await sender.simulate_network_drop(3.0 if quick else 6.0)
                        rc = await wait_for_media_recovery(sender, receiver, timeout_s=22.0)
                        if not rc["recovered"]:
                            ok24 = False
                        notes.append(f"c{ci}:{'OK' if rc['recovered'] else 'FAIL'}@{rc['recovery_s']}s")
                    checks.append(make_check(
                        f"{pfx}HF003-R24", HF003_META["HF003-R24"][0],
                        "PASS" if ok24 else "FAIL", f"cycles=[{', '.join(notes)}]",
                        rtc_ids=HF003_META["HF003-R24"][1], execution_scope="stateful_recovery",
                    ))

                if "HF003-R25" in selected:
                    p3 = await harness.create_participant(f"[QA] HF003 Peer3 {tag}", shaped=False, media_profile_index=2, camera_resolution=cam_res)
                    try:
                        await p3.join_room(room_id)
                        await p3.set_muted(False)
                        await p3.set_camera(True)
                        await asyncio.sleep(2.5)
                        r12 = await verify_pair_media(sender, receiver, wait_s=1.8)
                        r13 = await verify_pair_media(sender, p3, wait_s=1.8)
                        ok25 = r12["ok"] and r13["ok"]
                        checks.append(make_check(
                            f"{pfx}HF003-R25", HF003_META["HF003-R25"][0],
                            "PASS" if ok25 else "FAIL",
                            f"r12={r12['video']['status']}/{r12['audio']['status']}, r13={r13['video']['status']}/{r13['audio']['status']}",
                            rtc_ids=HF003_META["HF003-R25"][1],
                        ))
                    finally:
                        await p3.context.close()

                # QA-25 Signaling & Redis consistency checks (R26..R28) — NEVER fake cross-pod proof
                if any(x in selected for x in ("HF003-R26", "HF003-R27", "HF003-R28")):
                    sig_state = await receiver.collect_signaling_consistency_state()
                    for rid_k, field_k, desc in (
                        ("HF003-R26", "signaling_pod_id", "Signaling pod ID not exposed by client/API; cannot verify cross-pod routing."),
                        ("HF003-R27", "participant_state_revision", "Participant snapshot revision/Redis timestamp not exposed by client/API."),
                        ("HF003-R28", "adaptation_epoch", "Adaptation epoch / stale_event_rejection counter not exposed by client/API."),
                    ):
                        if rid_k not in selected:
                            continue
                        exposed = sig_state.get(field_k) not in (None, "UNAVAILABLE", "")
                        checks.append(make_check(
                            f"{pfx}{rid_k}", HF003_META[rid_k][0],
                            "INCONCLUSIVE" if exposed else "BLOCKED",
                            f"{field_k}={sig_state.get(field_k)} — {desc if not exposed else 'Field exposed; awaiting multi-pod fault fixture.'}",
                            rtc_ids=HF003_META[rid_k][1],
                            failure_class="INCONCLUSIVE" if exposed else "BLOCKED_DEPENDENCY",
                            diagnostics={"signaling_consistency": sig_state},
                        ))

                if "HF003-R30" in selected:
                    chat_ok = await sender.send_chat_and_check(receiver, f"hf003-chk-{tag}")
                    hand_ok = await sender.toggle_hand_and_check(receiver)
                    media_ok = (await verify_pair_media(sender, receiver, wait_s=1.8))["ok"]
                    ok30 = chat_ok and hand_ok and media_ok
                    checks.append(make_check(
                        f"{pfx}HF003-R30", HF003_META["HF003-R30"][0],
                        "PASS" if ok30 else "FAIL",
                        f"chat={chat_ok}, hand={hand_ok}, media={media_ok}",
                        rtc_ids=HF003_META["HF003-R30"][1],
                    ))

        if reps > 1:
            flaky = aggregate_repetition_flakiness(checks)
            if flaky:
                checks.append(flaky)

        any_fail = any(c["status"] in ("FAIL", "FLAKY") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "shaping_mode": shaping_mode,
            "camera_resolution": cam_res,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"HF003.1 verification ran {len(checks)} check(s) at {cam_res} in `{room_id}`.",
        }
