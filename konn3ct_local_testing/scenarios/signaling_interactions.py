"""Upgraded Chat, Reactions (true delta check), Hand Raise & Roster Sync (no WARN->PASS)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from core.media_verifier import evaluate_roster_integrity
from scenarios.base import BaseScenario, LogCallback, make_check


class SignalingInteractionsScenario(BaseScenario):
    id = "signaling_interactions"
    name = "Chat, Reactions & Hand Raise Sync"
    category = "browser"
    description = (
        "Verifies live cross-participant chat delivery, real reaction emoji delta on receiver, "
        "receiver-side hand raise visibility, and duplicate-free participant roster."
    )
    default_options = {}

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
                "checks": [make_check("SIG-PRE", "Preflight Health", "BLOCKED", err, failure_class="INFRA_FAILURE")],
                "summary": err,
            }

        room_id = options.get("room") or config.room or f"playwright-sig-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-sig-{uuid.uuid4().hex[:6]}"
        run_tag = uuid.uuid4().hex[:4]
        marker = f"QA-MSG-{run_tag}"
        checks: List[Dict[str, Any]] = []

        async with BrowserHarness(config) as harness:
            p1 = await harness.create_participant(f"Alice {run_tag}")
            p2 = await harness.create_participant(f"Bob {run_tag}")
            await p1.join_room(room_id)
            await p2.join_room(room_id)
            await asyncio.sleep(1.8)

            # 1. Cross-browser chat delivery
            chat_ok = await p1.send_chat_and_check(p2, marker)
            checks.append(make_check("SIG-01", "Cross-Browser Chat Delivery", "PASS" if chat_ok else "FAIL", f"marker '{marker}' seen={chat_ok}", rtc_ids=["RTC-083"]))
            log_cb(f"[Signaling] Chat visible on Receiver: {chat_ok}")

            # 2. Reaction broadcast (true emoji delta, NOT static tile name)
            react_ok = await p1.send_reaction_and_verify(p2)
            checks.append(make_check("SIG-02", "Reaction Broadcast (Peer Emoji Delta)", "PASS" if react_ok else "FAIL", f"new emoji appeared on receiver={react_ok}", rtc_ids=["RTC-005"]))
            log_cb(f"[Signaling] Reaction delta detected on Receiver: {react_ok}")

            # 3. Hand raise & lower visibility on receiver
            hand_ok = await p1.toggle_hand_and_check(p2)
            checks.append(make_check("SIG-03", "Hand Raise/Lower Sync", "PASS" if hand_ok else "FAIL", f"hand badge appeared on receiver={hand_ok}", rtc_ids=["RTC-085"]))
            log_cb(f"[Signaling] Hand raise detected on Receiver: {hand_ok}")

            # 4. Roster integrity (no duplicates)
            rost = evaluate_roster_integrity(await p2.get_participant_roster_check())
            checks.append(make_check("SIG-04", "Roster Integrity", rost["status"], rost["detail"], rtc_ids=["RTC-004", "RTC-084"]))
            await p2.screenshot(report_dir / "screenshots" / "signaling_interactions.png")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "checks": checks,
            "summary": f"Signaling interaction checks completed in `{room_id}`.",
        }
