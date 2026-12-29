"""Canonical status aggregation, evidence-based failure classification, and release-readiness gate."""

from __future__ import annotations

from typing import Any, Dict, List

CANONICAL_STATUSES = (
    "PASS",
    "QUICK_SMOKE_PASS",
    "FAIL",
    "INCONCLUSIVE",
    "FLAKY",
    "BLOCKED",
    "SKIPPED",
    "PENDING HUMAN DEVICE TEST",
    "NOT_APPLICABLE",
)

FAILURE_CLASSES = (
    "NONE",
    "APP_DEFECT",
    "TEST_HARNESS_ERROR",
    "INFRASTRUCTURE_ERROR",
    "NETWORK_SIMULATION_ERROR",
    "FLAKY",
    "INCONCLUSIVE",
    "BLOCKED_REQUIREMENT",
    "BLOCKED_DEPENDENCY",
    "PENDING_HUMAN",
    "PENDING_HUMAN_TEST",
    "NOT_APPLICABLE",
)


def normalize_failure_class(raw: str | None, canonical_status: str) -> str:
    """Normalizes failure classifications into the CTO-approved QA-03 taxonomy."""
    fc = str(raw or "").strip().upper()
    if fc == "INFRA_FAILURE":
        fc = "INFRASTRUCTURE_ERROR"
    if fc == "PENDING_HUMAN":
        fc = "PENDING_HUMAN_TEST"
    if fc in FAILURE_CLASSES:
        return fc
    st = str(canonical_status or "").upper()
    if st in ("PASS", "QUICK_SMOKE_PASS"):
        return "NONE"
    if st == "PENDING HUMAN DEVICE TEST":
        return "PENDING_HUMAN_TEST"
    if st == "NOT_APPLICABLE":
        return "NOT_APPLICABLE"
    if st == "BLOCKED":
        return "BLOCKED_REQUIREMENT"
    if st == "INCONCLUSIVE":
        return "INCONCLUSIVE"
    if st == "FLAKY":
        return "FLAKY"
    if st == "SKIPPED":
        return "BLOCKED_DEPENDENCY"
    return "INCONCLUSIVE"


def normalize_status(raw: str) -> str:
    """Normalizes legacy/raw status strings into canonical gate statuses (never silently turning WARN into PASS)."""
    s = str(raw or "").strip().upper()
    if s in ("PASS", "OK", "PASSED"):
        return "PASS"
    if s in ("NOT_APPLICABLE", "N/A", "NA"):
        return "NOT_APPLICABLE"
    if s.startswith("QUICK_SMOKE_PASS"):
        return "QUICK_SMOKE_PASS"
    if s.startswith("PASS") and "PENDING HUMAN" in s:
        return "PENDING HUMAN DEVICE TEST"
    if "PENDING HUMAN" in s or s in ("PENDING_HUMAN", "PENDING_HUMAN_TEST"):
        return "PENDING HUMAN DEVICE TEST"
    if "INCONCLUSIVE" in s:
        return "INCONCLUSIVE"
    if "FLAKY" in s:
        return "FLAKY"
    if "BLOCKED" in s:
        return "BLOCKED"
    if "SKIP" in s:
        return "SKIPPED"
    if s in ("WARN", "WARNING"):
        # WARN is never silently promoted to PASS
        return "FAIL"
    if "FAIL" in s or "ERROR" in s or "CRASH" in s:
        return "FAIL"
    return "INCONCLUSIVE"


def count_checks(checks: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts: Dict[str, Any] = {
        "planned": 0,
        "executed": 0,
        "pass": 0,
        "fail": 0,
        "inconclusive": 0,
        "flaky": 0,
        "blocked": 0,
        "skipped": 0,
        "pending_human": 0,
        "not_applicable": 0,
        "total": 0,
        "unique_suspected_defects": 0,
        "dependent_failures": 0,
        "failure_class_breakdown": {},
    }
    fc_map: Dict[str, int] = {}
    unique_defect_ids = set()
    for chk in checks:
        st = normalize_status(chk.get("status", ""))
        fc = normalize_failure_class(chk.get("failure_class"), st)
        counts["total"] += 1
        counts["planned"] += 1
        fc_map[fc] = fc_map.get(fc, 0) + 1
        is_dep = bool(chk.get("is_dependent_failure")) or fc == "BLOCKED_DEPENDENCY"
        if is_dep and st in ("BLOCKED", "FAIL"):
            counts["dependent_failures"] += 1
        if st in ("PASS", "QUICK_SMOKE_PASS"):
            counts["pass"] += 1
            counts["executed"] += 1
        elif st == "FAIL":
            counts["fail"] += 1
            counts["executed"] += 1
            if not is_dep:
                unique_defect_ids.add(chk.get("originating_defect_id") or chk.get("id"))
        elif st == "INCONCLUSIVE":
            counts["inconclusive"] += 1
            counts["executed"] += 1
        elif st == "FLAKY":
            counts["flaky"] += 1
            counts["executed"] += 1
            unique_defect_ids.add(chk.get("originating_defect_id") or chk.get("id"))
        elif st == "BLOCKED":
            counts["blocked"] += 1
        elif st == "SKIPPED":
            counts["skipped"] += 1
        elif st == "PENDING HUMAN DEVICE TEST":
            counts["pending_human"] += 1
        elif st == "NOT_APPLICABLE":
            counts["not_applicable"] += 1
    counts["unique_suspected_defects"] = len(unique_defect_ids)
    counts["failure_class_breakdown"] = dict(sorted(fc_map.items()))
    return counts


def evaluate_release_gate(
    checks: List[Dict[str, Any]],
    *,
    quick_mode: bool,
    build_info: Dict[str, Any] | None = None,
    sfu_metrics: Dict[str, Any] | None = None,
    screenshots: List[str] | None = None,
    reconciliation_ok: bool = True,
    require_sfu_metrics: bool = False,
    host_resources: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Computes truthful suite status and NOT READY release-readiness gate from one canonical check list."""
    counts = count_checks(checks)
    b_info = build_info or {}
    sfu = sfu_metrics or {}
    shots = list(screenshots or [])
    blocking_reasons: List[str] = []

    if counts["total"] == 0:
        suite_status = "FAIL"
        blocking_reasons.append("No checks executed.")
    elif counts["fail"] > 0:
        suite_status = "FAIL"
        blocking_reasons.append(f"{counts['fail']} check(s) failed.")
    elif counts["flaky"] > 0:
        suite_status = "FLAKY"
        blocking_reasons.append(f"{counts['flaky']} check(s) classified FLAKY across repetitions.")
    elif counts["inconclusive"] > 0:
        suite_status = "INCONCLUSIVE"
        blocking_reasons.append(f"{counts['inconclusive']} check(s) INCONCLUSIVE (insufficient attribution evidence).")
    elif counts["pass"] == 0 and counts["blocked"] > 0 and counts["pending_human"] == 0:
        suite_status = "BLOCKED"
    elif counts["pass"] == 0 and counts["pending_human"] > 0:
        suite_status = "PENDING HUMAN DEVICE TEST"
    elif counts["pending_human"] > 0:
        suite_status = (
            "QUICK_SMOKE_PASS (PENDING HUMAN DEVICE TEST)"
            if quick_mode
            else "PASS (PENDING HUMAN DEVICE TEST)"
        )
    elif counts["blocked"] > 0:
        suite_status = "QUICK_SMOKE_PASS (WITH BLOCKED)" if quick_mode else "PASS (WITH BLOCKED)"
    else:
        suite_status = "QUICK_SMOKE_PASS" if quick_mode else "PASS"

    if counts["inconclusive"] > 0 and not any("INCONCLUSIVE" in r for r in blocking_reasons):
        blocking_reasons.append(f"{counts['inconclusive']} check(s) INCONCLUSIVE.")
    if counts["flaky"] > 0 and not any("FLAKY" in r for r in blocking_reasons):
        blocking_reasons.append(f"{counts['flaky']} check(s) FLAKY.")
    if counts["skipped"] > 0:
        blocking_reasons.append(f"{counts['skipped']} mandatory check(s) skipped.")
    if counts["blocked"] > 0:
        blocking_reasons.append(f"{counts['blocked']} check(s) blocked (requirement/dependency/preflight).")
    if counts["pending_human"] > 0:
        blocking_reasons.append(f"{counts['pending_human']} check(s) PENDING HUMAN DEVICE TEST.")
    if quick_mode:
        blocking_reasons.append("Executed in Quick Smoke mode (NOT Full Regression).")
    build_status = str(b_info.get("build_status") or ("VERIFIED" if b_info.get("verified") else "UNVERIFIED")).upper()
    if build_status in ("MISMATCH", "BUILD CHANGED"):
        blocking_reasons.append(f"Build verification status is {build_status}.")
    elif not b_info.get("verified"):
        blocking_reasons.append(f"Deployed build identity (commit SHA) is {build_status}.")
    if require_sfu_metrics and sfu.get("status") != "ok":
        blocking_reasons.append(f"SFU metrics unavailable ({sfu.get('status', 'missing')}).")
    if not reconciliation_ok:
        blocking_reasons.append("Report Markdown/JSON count reconciliation failed.")
    if isinstance(host_resources, dict) and host_resources.get("infra_healthy") is False:
        notes = "; ".join(host_resources.get("health_notes") or ["host resource threshold breached"])
        blocking_reasons.append(f"Host resource warning: {notes}.")

    readiness = "NOT READY" if blocking_reasons else "READY FOR INDEPENDENT QA"
    return {
        "execution_mode": "quick_smoke" if quick_mode else "full_regression",
        "counts": counts,
        "suite_status": suite_status,
        "release_readiness": readiness,
        "blocking_reasons": blocking_reasons,
        "screenshots_count": len(shots),
        "reconciliation_ok": bool(reconciliation_ok),
    }


def status_to_dashboard_state(suite_status: str) -> str:
    """Maps canonical suite status to dashboard badge state (never disguises Quick Smoke as Full PASS)."""
    s = str(suite_status or "").upper()
    if s.startswith("FAIL"):
        return "failed"
    if s == "FLAKY":
        return "flaky"
    if s == "INCONCLUSIVE":
        return "inconclusive"
    if s == "BLOCKED":
        return "blocked"
    if s == "PENDING HUMAN DEVICE TEST":
        return "pending_human"
    if s.startswith("QUICK_SMOKE_PASS"):
        return "quick_smoke_pass"
    if "PENDING HUMAN" in s:
        return "pending_human"
    if "WITH BLOCKED" in s:
        return "blocked"
    if s == "PASS":
        return "passed"
    return "failed"
