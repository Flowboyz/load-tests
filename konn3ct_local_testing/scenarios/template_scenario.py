"""Starter Template: Copy this file to add a new local developer test scenario.

How to register a new scenario:
1. Copy `template_scenario.py` -> `my_new_scenario.py` inside `scenarios/`.
2. Subclass `BaseScenario`, set unique `id`, `name`, `category`, and `description`.
3. Implement `async def run(self, config, options, log_cb, report_dir) -> dict`.
4. Import and register an instance in `scenarios/__init__.py` inside `SCENARIO_LIST`.
   It will immediately appear in both `python cli.py list` and the Local Web Dashboard!
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from core.browser_harness import BrowserHarness
from core.config import TargetConfig
from core.health import preflight_check
from scenarios.base import BaseScenario, LogCallback


class TemplateScenario(BaseScenario):
    id = "template_example"
    name = "Developer Template Example"
    category = "browser"
    description = "Example skeleton showing how developers can add custom real-browser or bot checks."
    default_options = {"quick_mode": True}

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
                "summary": "Preflight failed.",
            }

        async with BrowserHarness(config) as harness:
            bot = await harness.create_participant("Template Dev Bot")
            await bot.join_room(options.get("room") or config.room)
            telemetry = await bot.collect_telemetry()
            await bot.screenshot(report_dir / "screenshots" / "template_check.png")
            log_cb(f"[Template] Joined room; PCs={telemetry['pc_count']}")

        return {
            "status": "PASS",
            "room_id": options.get("room") or config.room,
            "checks": [
                {
                    "name": "Sample Room Join Check",
                    "status": "PASS",
                    "detail": f"Connected with pc_count={telemetry['pc_count']}",
                }
            ],
            "summary": "Template scenario completed cleanly.",
        }
