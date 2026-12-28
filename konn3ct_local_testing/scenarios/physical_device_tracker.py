"""Physical-Device Test Evidence Tracker (surfaces all 6 hardware packs as PENDING HUMAN DEVICE TEST)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from core.config import TargetConfig
from core.history_store import human_evidence_store
from scenarios.base import BaseScenario, LogCallback, make_check


class PhysicalDeviceTrackerScenario(BaseScenario):
    id = "physical_device_tracker"
    name = "Physical-Device Test Evidence Packs (Manual QA)"
    category = "manual"
    description = (
        "Reports all 6 physical-device test packs (Android Chrome, iOS Safari, Native Android, Native iOS, "
        "iPadOS, Desktop browsers) as PENDING HUMAN DEVICE TEST until attributable human evidence is submitted."
    )
    default_options = {}

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        data = human_evidence_store.list_packs()
        checks: List[Dict[str, Any]] = []
        for p in data["packs"]:
            st = p["status"]
            norm = "PASS" if st == "HUMAN PASS" else ("FAIL" if st == "HUMAN FAIL" else "PENDING HUMAN DEVICE TEST")
            detail = (
                f"{len(p['submissions'])} human submission(s). Latest: {p['submissions'][0]['verdict']} by {p['submissions'][0]['tester']}"
                if p["submissions"]
                else f"Requires real hardware: {'; '.join(p['checks'][:2])}"
            )
            checks.append(make_check(f"DEV-{p['pack_id'].upper()}", p["platform"], norm, detail, rtc_ids=p["rtc_ids"]))
            log_cb(f"[PhysicalDevices] {p['platform']} -> {norm}: {detail}")

        any_pending = any(c["status"] == "PENDING HUMAN DEVICE TEST" for c in checks)
        any_fail = any(c["status"] == "FAIL" for c in checks)
        status = "FAIL" if any_fail else ("PENDING HUMAN DEVICE TEST" if any_pending else "PASS")
        return {
            "status": status,
            "room_id": config.room,
            "checks": checks,
            "packs": data["packs"],
            "summary": f"Physical-device pack status: {data['total_submissions']} total human submissions recorded.",
        }
