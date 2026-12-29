"""QA Harness Self-Test Suite (QA-10): runs NC-01..12, PC-01..03, and Linux NetEm clean-link check."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from core.config import TargetConfig
from core.netem_shaper import NetemShaper, is_linux_netem_available
from scenarios.base import BaseScenario, LogCallback, make_check
from tests.negative_controls.test_negative_controls import run_all_controls, write_reports


class HarnessSelfTestScenario(BaseScenario):
    id = "harness_self_test"
    name = "QA Harness Self-Test (Positive & Negative Controls)"
    category = "self_test"
    description = (
        "Certifies the testing instrument itself before judging Konn3ct: runs all 12 negative controls "
        "(missing/frozen/black/wrong-source video, silent audio, closed producer, misleading banner, dupes, "
        "missing evidence, unavailable camera, unverified NetEm, INCONCLUSIVE mad=None), 3 positive controls, "
        "production safety guard, and Linux NetEm apply->verify->restore self-check."
    )
    default_options = {"quick_mode": False}

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        log_cb("[SelfTest] Running NC-01..NC-12 and PC-01..PC-03 in real Playwright Chromium...")
        rep = await run_all_controls()
        write_reports(rep)

        checks: List[Dict[str, Any]] = []
        checks.append(make_check(
            "GUARD-PROD",
            "Production Fault-Injection Guard",
            "PASS" if rep["production_guard_verified"] else "FAIL",
            f"production_guard_verified={rep['production_guard_verified']}",
            failure_class="NONE" if rep["production_guard_verified"] else "TEST_HARNESS_ERROR",
        ))
        for r in rep["results"]:
            ok = bool(r["detected"])
            checks.append(make_check(
                r["id"],
                r["fault"],
                "PASS" if ok else "FAIL",
                f"expected={r['expected']} | actual={r['actual']}",
                failure_class="NONE" if ok else "TEST_HARNESS_ERROR",
                expected=r["expected"],
                actual=r["actual"],
            ))
            log_cb(f"[SelfTest] {r['id']} -> {'PASS' if ok else 'FAIL'}: {r['actual']}")

        shaping_mode = "linux_netem" if is_linux_netem_available() else "cdp_fallback"
        if is_linux_netem_available():
            log_cb("[SelfTest] Verifying Linux NetEm apply -> 12-ping probe -> clear -> clean check...")
            sh = NetemShaper(enabled=True)
            try:
                sh.setup_namespace()
                await sh.apply_profile({"down_kbps": 1000, "up_kbps": 600, "rtt_ms": 160, "jitter_ms": 20, "loss_pct": 5.0})
                probe = await sh.measure_link_probe(count=12)
                clean = await sh.clear_shaping(verify=True)
                net_ok = bool(probe.get("verified_effective")) and bool(clean and clean.get("clean"))
                det = (
                    f"impairedRtt={probe.get('avg_rtt_ms')}ms(loss={probe.get('loss_pct')}%, ver={probe.get('verified_effective')}), "
                    f"postClean={clean.get('clean') if clean else False}(rtt={clean.get('avg_rtt_ms') if clean else None}ms, tcClean={clean.get('tc_clean') if clean else False})"
                )
                checks.append(make_check(
                    "NETEM-SELF-CHECK",
                    "Linux NetEm Apply -> Probe -> Restore Clean Link",
                    "PASS" if net_ok else "FAIL",
                    det,
                    failure_class="NONE" if net_ok else "NETWORK_SIMULATION_ERROR",
                    diagnostics={"probe": probe, "post_clean": clean},
                ))
                log_cb(f"[SelfTest] NETEM-SELF-CHECK -> {'PASS' if net_ok else 'FAIL'}: {det}")
            finally:
                sh.cleanup()
        else:
            checks.append(make_check(
                "NETEM-SELF-CHECK",
                "Linux NetEm Apply -> Probe -> Restore Clean Link",
                "SKIPPED",
                "Linux netns/tc not available on this host (requires Linux root).",
                failure_class="BLOCKED_DEPENDENCY",
            ))

        any_fail = any(c["status"] in ("FAIL", "INCONCLUSIVE") for c in checks)
        return {
            "status": "FAIL" if any_fail else "PASS",
            "room_id": "isolated-fixture",
            "room_isolation_mode": "isolated_synthetic_fixture",
            "shaping_mode": shaping_mode,
            "checks": checks,
            "summary": (
                f"QA Harness Self-Test: {rep['negative_controls_passed']}/{rep['negative_controls_total']} negative controls, "
                f"{rep['positive_controls_passed']}/{rep['positive_controls_total']} positive controls, "
                f"prod_guard={rep['production_guard_verified']}."
            ),
        }
