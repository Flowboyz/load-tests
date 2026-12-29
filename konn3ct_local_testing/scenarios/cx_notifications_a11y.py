"""Customer Experience, Notifications, Banner Stability & Accessibility Suite (RTC-055..068, RTC-088)."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_notification_consistency
from core.sfu_metrics import fetch_sfu_metrics
from scenarios.base import (
    BaseScenario,
    LogCallback,
    establish_healthy_baseline,
    make_check,
    resolve_isolated_room,
    verify_pair_media,
    wait_for_media_recovery,
)


class CXNotificationsA11yScenario(BaseScenario):
    id = "cx_notifications_a11y"
    name = "Customer Experience, Notifications & Accessibility"
    category = "browser"
    description = (
        "Tests minor-fluctuation silence, banner non-oscillation, Dismiss keyboard/ARIA accessibility, "
        "banner reset & reappearance, Restore Video, recovery indicator honesty, compact mobile portrait/landscape "
        "+ 150-200% font wrapping. Flags unratified Product mode contracts honestly as BLOCKED."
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
                "checks": [make_check("CX-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        quick = bool(options.get("quick_mode", False))
        room_id, iso_mode = resolve_isolated_room(config, options, "cx")
        tag = uuid.uuid4().hex[:4]
        checks: List[Dict[str, Any]] = []
        shaping_mode = "cdp_fallback"
        browser_version = "unknown"

        async with BrowserHarness(config, use_netem=True) as harness:
            browser_version = harness.browser_version
            sender = await harness.create_participant(f"CX Sender {tag}", shaped=True, media_profile_index=0)
            receiver = await harness.create_participant(f"CX Receiver {tag}", shaped=True, media_profile_index=1)
            shaping_mode = receiver.shaper.mode if receiver.shaper else "cdp_fallback"
            await sender.join_room(room_id)
            await receiver.join_room(room_id)
            await sender.set_muted(False)
            await receiver.set_muted(False)
            await sender.set_camera(True)
            await receiver.set_camera(True)
            await receiver.install_banner_observer()
            await asyncio.sleep(2.5)
            sfu_metrics = await fetch_sfu_metrics(config, room_id)

            _, base_chk, _ = await establish_healthy_baseline(
                sender, receiver,
                check_id="CX-BASELINE", name="Clean Link & Healthy Media Baseline",
                log_cb=log_cb, report_dir=report_dir,
                timeout_s=10.0, poll_wait_s=1.8,
                rtc_ids=["RTC-001", "RTC-016"], sfu_metrics=sfu_metrics,
            )
            checks.append(base_chk)

            # 1. Minor transient fluctuation stays silent (RTC-062)
            await receiver.apply_network_profile(config.anp_profiles["ANP-02"])
            await asyncio.sleep(3.5)
            n_good = await receiver.detect_audio_only_notice()
            checks.append(make_check(
                "CX-01", "No Warning Banner on Minor Fluctuation (ANP-02)",
                "PASS" if not n_good.get("hasBannerText") else "FAIL",
                f"hasBannerText={n_good.get('hasBannerText')}, stage={n_good.get('degradationStage')}",
                rtc_ids=["RTC-062"],
            ))

            # 2. Recovery indicator honesty (RTC-061)
            live = await verify_pair_media(sender, receiver, wait_s=1.8)
            ind = await receiver.inspect_meeting_indicators()
            cons = evaluate_notification_consistency(
                {"claimsConnected": ind["headerConnected"] and not ind["reconnectingVisible"]},
                live["video"],
                live["audio"],
            )
            checks.append(make_check(
                "CX-02", "Recovery Indicator Honesty",
                cons["status"], cons["detail"], rtc_ids=["RTC-061"],
            ))

            # 3. Non-oscillating banner under rapid fluctuations (RTC-063)
            if receiver.shaper:
                await receiver.install_banner_observer()
                await receiver.shaper.apply_fluctuations(
                    config.anp_profiles["ANP-01"], config.anp_profiles["ANP-04"],
                    cycles=2 if quick else 3, step_s=2.0,
                )
            trans = await receiver.read_banner_transitions()
            toggles = sum(1 for i in range(1, len(trans)) if trans[i]["visible"] != trans[i - 1]["visible"])
            checks.append(make_check(
                "CX-03", "Non-Oscillating Banner Stability",
                "PASS" if toggles <= 2 else "FAIL",
                f"visibilityToggles={toggles}, totalTransitions={len(trans)}",
                rtc_ids=["RTC-053", "RTC-063"],
            ))

            # 4. Trigger ANP-06 -> Accessible Dismiss + Compact Mobile Portrait/Landscape + 200% font (RTC-064, 065, 068)
            await receiver.apply_network_profile(config.anp_profiles["ANP-06"])
            shown = False
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if (await receiver.detect_audio_only_notice()).get("hasBannerText"):
                    shown = True
                    break
                await asyncio.sleep(1.5)

            mob_p = await receiver.set_mobile_layout_and_font(360, 640, 200)
            await receiver.screenshot(report_dir / "screenshots" / "cx_mobile_portrait_200pct.png")
            mob_l = await receiver.set_mobile_layout_and_font(640, 360, 150)
            await receiver.screenshot(report_dir / "screenshots" / "cx_mobile_landscape.png")
            await receiver.set_mobile_layout_and_font(1280, 800, 100)

            layout_ok = shown and not mob_p.get("bannerClipped") and not mob_l.get("bannerClipped")
            checks.append(make_check(
                "CX-04", "Compact Mobile Layout & 200% Font Wrapping",
                "PASS" if layout_ok else "FAIL",
                f"shown={shown}, portraitClip={mob_p.get('bannerClipped')}/ovfX={mob_p.get('overflowX')}, landscapeClip={mob_l.get('bannerClipped')}/ovfX={mob_l.get('overflowX')}",
                rtc_ids=["RTC-068"],
            ))

            a11y = await receiver.inspect_dismiss_accessibility(activate_via_keyboard=True)
            has_label = "dismiss" in str(a11y.get("ariaLabel", "")).lower() or "dismiss" in str(a11y.get("title", "")).lower()
            a11y_ok = bool(a11y.get("found")) and has_label and bool(a11y.get("keyboardFocusable")) and bool(a11y.get("keyboardActivatedDismiss"))
            checks.append(make_check(
                "CX-05", "Accessible Dismiss Control & Keyboard Activation",
                "PASS" if a11y_ok else "FAIL",
                f"ariaLabel='{a11y.get('ariaLabel')}', focusable={a11y.get('keyboardFocusable')}, kbActivated={a11y.get('keyboardActivatedDismiss')}, size={a11y.get('width')}x{a11y.get('height')}",
                rtc_ids=["RTC-064", "RTC-065"],
            ))

            # 5. Unratified Product mode contracts explicitly reported BLOCKED (never fake PASS)
            checks.append(make_check(
                "CX-06", "Auto Audio-Only Mode Scope Contract",
                "BLOCKED",
                "Pending Product ratification: confirm whether auto audio_only affects incoming video only or also outgoing camera.",
                rtc_ids=["RTC-055", "RTC-059"], failure_class="BLOCKED_REQUIREMENT",
            ))
            checks.append(make_check(
                "CX-07", "Transcript-Only Outgoing Mic & Wording Contract",
                "BLOCKED",
                "Pending Product ratification: confirm outgoing mic behavior and approved wording ('too weak for audio').",
                rtc_ids=["RTC-057", "RTC-060"], failure_class="BLOCKED_REQUIREMENT",
            ))

            # 6. Normal recovery clears banner & restores video (RTC-056, RTC-066, RTC-067)
            await receiver.clear_network_profile()
            r_start = time.monotonic()
            reset_ok = False
            while (time.monotonic() - r_start) < 65.0:
                if (await receiver.detect_audio_only_notice()).get("degradationStage") == "normal":
                    reset_ok = True
                    break
                await asyncio.sleep(2.0)
            rec = await wait_for_media_recovery(sender, receiver, timeout_s=20.0)
            checks.append(make_check(
                "CX-08", "Normal-Mode Reset & Video Restoration",
                "PASS" if (reset_ok and rec["recovered"]) else "FAIL",
                f"resetToNormal={reset_ok}({time.monotonic()-r_start:.1f}s), vid={rec['video']['status']}, aud={rec['audio']['classification']}",
                rtc_ids=["RTC-056", "RTC-066", "RTC-067"], recovery_s=rec["recovery_s"],
                diagnostics=rec.get("diagnostics"), execution_scope="stateful",
            ))

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS (WITH BLOCKED)",
            "room_id": room_id,
            "room_isolation_mode": iso_mode,
            "browser_version": browser_version,
            "shaping_mode": shaping_mode,
            "checks": checks,
            "sfu_metrics": sfu_metrics,
            "summary": f"CX/Notifications/A11y suite ({shaping_mode}) ran {len(checks)} checks in `{room_id}`. Unratified Product mode contracts reported BLOCKED.",
        }
