"""Canonical status aggregation, failure classification, and release-readiness gate."""

from __future__ import annotations

from typing import Any, Dict, List

CANONICAL_STATUSES = (
    "PASS",
    "QUICK_SMOKE_PASS",
    "FAIL",
    "BLOCKED",
    "SKIPPED",
    "PENDING HUMAN DEVICE TEST",
)


def normalize_status(raw: str) -> str:
    """Normalizes legacy/raw status strings into canonical gate statuses (never silently turning WARN into PASS)."""
    s = str(raw or "").strip().upper()
    if s in ("PASS", "OK", "PASSED"):
        return "PASS"
    if s.startswith("QUICK_SMOKE_PASS"):
        return "QUICK_SMOKE_PASS"
    if s.startswith("PASS") and "PENDING HUMAN" in s:
        return "PENDING HUMAN DEVICE TEST"
    if "PENDING HUMAN" in s or s == "PENDING_HUMAN":
        return "PENDING HUMAN DEVICE TEST"
    if "BLOCKED" in s:
        return "BLOCKED"
    if "SKIP" in s:
        return "SKIPPED"
    if s in ("WARN", "WARNING"):
        # WARN is never silently promoted to PASS
        return "FAIL"
    if "FAIL" in s or "ERROR" in s or "CRASH" in s:
        return "FAIL"
    return "FAIL"


def count_checks(checks: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {
        "pass": 0,
        "fail": 0,
        "blocked": 0,
        "skipped": 0,
        "pending_human": 0,
        "total": 0,
    }
    for chk in checks:
        st = normalize_status(chk.get("status", ""))
        counts["total"] += 1
        if st in ("PASS", "QUICK_SMOKE_PASS"):
            counts["pass"] += 1
        elif st == "FAIL":
            counts["fail"] += 1
        elif st == "BLOCKED":
            counts["blocked"] += 1
        elif st == "SKIPPED":
            counts["skipped"] += 1
        elif st == "PENDING HUMAN DEVICE TEST":
            counts["pending_human"] += 1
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

    if counts["skipped"] > 0:
        blocking_reasons.append(f"{counts['skipped']} mandatory check(s) skipped.")
    if counts["blocked"] > 0:
        blocking_reasons.append(f"{counts['blocked']} check(s) blocked (requirement/preflight).")
    if counts["pending_human"] > 0:
        blocking_reasons.append(f"{counts['pending_human']} check(s) PENDING HUMAN DEVICE TEST.")
    if quick_mode:
        blocking_reasons.append("Executed in Quick Smoke mode (NOT Full Regression).")
    if not b_info.get("verified"):
        blocking_reasons.append("Deployed build identity (commit SHA) is unverified.")
    if require_sfu_metrics and sfu.get("status") != "ok":
        blocking_reasons.append(f"SFU metrics unavailable ({sfu.get('status', 'missing')}).")
    if not reconciliation_ok:
        blocking_reasons.append("Report Markdown/JSON count reconciliation failed.")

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
