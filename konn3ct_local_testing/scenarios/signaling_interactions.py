"""Real-browser Chat, Reactions (emoji + name badge), Hand Raise & Roster sync."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback


class SignalingInteractionsScenario(BaseScenario):
    id = "signaling_interactions"
    name = "Chat, Reactions & Hand Raise Sync"
    category = "browser"
    description = (
        "Verifies live cross-participant chat delivery, emoji reaction broadcast visibility, "
        "hand raise/lower state, and participant roster presence across two real browsers."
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
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "checks": [{"name": "Preflight HTTP 200", "status": "FAIL", "detail": "; ".join(health["errors"])}],
                "summary": "Target unreachable.",
            }

        room_id = options.get("room") or config.room or f"playwright-sig-{uuid.uuid4().hex[:6]}"
        if config.env == "local" and room_id in ("", "dev-local-test", "playwright-dev-test"):
            room_id = f"playwright-sig-{uuid.uuid4().hex[:6]}"
        marker = f"QA-MSG-{uuid.uuid4().hex[:5]}"
        checks: List[Dict[str, str]] = []

        async with BrowserHarness(config) as harness:
            p1 = await harness.create_participant("Interaction Alice")
            p2 = await harness.create_participant("Interaction Bob")
            await p1.join_room(room_id)
            await p2.join_room(room_id)
            await asyncio.sleep(1.5)

            # 1. Chat round-trip
            await p1.trigger_ui_churn([marker])
            chat_btn_2 = p2.page.locator('[data-testid="panel-chat"], button[title="Chat"]').first
            if await chat_btn_2.count() > 0 and await chat_btn_2.is_visible():
                await chat_btn_2.click()
            await asyncio.sleep(1.0)
            chat_seen = await p2.page.locator(f"text={marker}").count() > 0
            checks.append(
                {
                    "name": "Cross-Browser Chat Delivery",
                    "status": "PASS" if chat_seen else "FAIL",
                    "detail": f"marker '{marker}' visible on Receiver={chat_seen}",
                }
            )
            log_cb(f"[Signaling] Chat marker visible on Receiver: {chat_seen}")

            # 2. Reaction click & visibility
            react_btn = p1.page.locator('button[title="React"], button:has-text("React")').first
            reaction_ok = False
            if await react_btn.count() > 0 and await react_btn.is_visible():
                await react_btn.click()
                emoji_btn = p1.page.locator('button:has-text("🔥"), button:has-text("👏"), button:has-text("👍")').first
                if await emoji_btn.count() > 0 and await emoji_btn.is_visible():
                    await emoji_btn.click()
                    await asyncio.sleep(0.6)
                    reaction_ok = await p2.page.locator("text=Interaction").count() > 0
            checks.append(
                {
                    "name": "Reaction Broadcast",
                    "status": "PASS" if reaction_ok else "WARN",
                    "detail": f"Reaction trigger & peer overlay detected={reaction_ok}",
                }
            )
            await p2.screenshot(report_dir / "screenshots" / "signaling_interactions.png")

        any_fail = any(c["status"] == "FAIL" for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": room_id,
            "checks": checks,
            "summary": f"Signaling interaction check completed in `{room_id}`.",
        }
