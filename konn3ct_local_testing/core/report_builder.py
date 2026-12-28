"""Canonical report builder emitting reconciled report.md, results.json, execution_manifest.json, and coverage_matrix.json."""

from __future__ import annotations

import datetime
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.config import BASE_DIR, TargetConfig
from core.redactor import redact_obj, redact_text
from core.release_gate import evaluate_release_gate, normalize_status

REPORTS_ROOT = BASE_DIR / "reports"


def create_run_dir(suite_id: str) -> Path:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = REPORTS_ROOT / f"{stamp}-{suite_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "screenshots").mkdir(exist_ok=True)
    return run_dir


def _secret_list(config: TargetConfig) -> List[str]:
    return [config.external_api_key] if config.external_api_key else []


def _extract_canonical_checks(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Derives one canonical check list from any scenario result structure."""
    if isinstance(result.get("checks"), list) and result["checks"]:
        out = []
        for idx, c in enumerate(result["checks"], 1):
            out.append({
                "id": c.get("id") or f"CHK-{idx:02d}",
                "rtc_ids": c.get("rtc_ids") or [],
                "name": c.get("name") or c.get("test") or f"Check {idx}",
                "status": normalize_status(c.get("status", "")),
                "failure_class": c.get("failure_class") or ("NONE" if normalize_status(c.get("status", "")) in ("PASS", "QUICK_SMOKE_PASS") else "APP_DEFECT"),
                "recovery_s": c.get("recovery_s"),
                "expected": c.get("expected") or "",
                "actual": c.get("actual") or "",
                "detail": c.get("detail") or "",
            })
        return out

    out = []
    if result.get("bot_results"):
        for r in result["bot_results"]:
            out.append({
                "id": r.get("bot_id", "BOT"),
                "rtc_ids": r.get("rtc_ids") or [],
                "name": f"{r.get('bot_id')} {r.get('profile', '')}".strip(),
                "status": normalize_status(r.get("status", "")),
                "failure_class": r.get("failure_class") or ("NONE" if normalize_status(r.get("status", "")) in ("PASS", "QUICK_SMOKE_PASS") else "APP_DEFECT"),
                "recovery_s": r.get("recovery_s"),
                "expected": "",
                "actual": "",
                "detail": r.get("detail", ""),
            })
    elif result.get("rows"):
        for idx, r in enumerate(result["rows"], 1):
            out.append({
                "id": r.get("id") or f"HF002-{idx:02d}",
                "rtc_ids": r.get("rtc_ids") or [],
                "name": r.get("test", f"Row {idx}"),
                "status": normalize_status(r.get("status", "")),
                "failure_class": r.get("failure_class") or ("NONE" if normalize_status(r.get("status", "")) in ("PASS", "QUICK_SMOKE_PASS") else "APP_DEFECT"),
                "recovery_s": r.get("recovery_s"),
                "expected": "",
                "actual": "",
                "detail": r.get("detail", ""),
            })
    elif result.get("matrix"):
        for r in result["matrix"]:
            combined = f"{r.get('ns_on', '')} | {r.get('ns_off', '')}"
            if "PENDING HUMAN" in combined.upper():
                st = "PENDING HUMAN DEVICE TEST"
            elif "FAIL" in combined.upper():
                st = "FAIL"
            elif "PASS" in combined.upper():
                st = "PASS"
            else:
                st = "SKIPPED"
            out.append({
                "id": f"HF001-S{r.get('num')}",
                "rtc_ids": r.get("rtc_ids") or [],
                "name": r.get("scenario", f"Scenario {r.get('num')}"),
                "status": st,
                "failure_class": "NONE" if st == "PASS" else ("PENDING_HUMAN" if st == "PENDING HUMAN DEVICE TEST" else "APP_DEFECT"),
                "recovery_s": r.get("recovery_s"),
                "expected": "",
                "actual": "",
                "detail": combined,
            })
    elif result.get("samples"):
        for s in result["samples"]:
            st = "PASS" if s.get("ok") else "FAIL"
            out.append({
                "id": f"SOAK-{s.get('tick', 0):03d}",
                "rtc_ids": ["RTC-089", "RTC-090"],
                "name": f"Soak Tick #{s.get('tick')} ({s.get('ts')})",
                "status": st,
                "failure_class": "NONE" if st == "PASS" else "APP_DEFECT",
                "recovery_s": s.get("recovery_s"),
                "expected": "",
                "actual": "",
                "detail": f"aud+={s.get('rx_audio_delta')} vid+={s.get('rx_video_delta')} fault={s.get('fault')} dupes={s.get('duplicates')}",
            })
    return out


def _collect_screenshots(run_dir: Path) -> List[str]:
    shot_dir = run_dir / "screenshots"
    if not shot_dir.exists():
        return []
    return sorted(f"screenshots/{p.name}" for p in shot_dir.iterdir() if p.is_file())


def _build_coverage_matrix(checks: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_rtc: Dict[str, List[str]] = {}
    for c in checks:
        for rid in (c.get("rtc_ids") or []):
            by_rtc.setdefault(rid, []).append(c["status"])
    summary: Dict[str, str] = {}
    for rid, sts in sorted(by_rtc.items()):
        if "FAIL" in sts:
            summary[rid] = "FAIL"
        elif "BLOCKED" in sts:
            summary[rid] = "BLOCKED"
        elif "PENDING HUMAN DEVICE TEST" in sts:
            summary[rid] = "PENDING HUMAN DEVICE TEST"
        elif "SKIPPED" in sts:
            summary[rid] = "SKIPPED"
        else:
            summary[rid] = "PASS"
    return {"rtc_count": len(summary), "rtc_statuses": summary}


def _build_markdown(record: Dict[str, Any]) -> str:
    mode_label = "QUICK SMOKE (NOT Full Regression)" if record["execution_mode"] == "quick_smoke" else "FULL REGRESSION"
    b = record["build_verification"]
    sha_disp = (
        f"`{b['verified_commit_sha']}` (**VERIFIED** via {b['source']})"
        if b.get("verified")
        else f"`{b.get('dashboard_reported_sha') or 'unspecified'}` (**UNVERIFIED** — {b.get('note', '')})"
    )
    cnt = record["counts"]
    lines = [
        f"# {record['suite_name']} — Execution Report",
        "",
        f"> **Execution Mode:** **{mode_label}**  ",
        f"> **Overall Status:** **{record['status']}**  ",
        f"> **Release Readiness Gate:** **{record['release_readiness']}**",
        "",
        "## 1. Execution Metadata & Build Traceability",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| **Execution ID** | `{record['execution_id']}` |",
        f"| **Suite ID** | `{record['suite_id']}` |",
        f"| **Environment** | `{record['env']}` — `{record['frontend_url']}` / `{record['api_url']}` |",
        f"| **Room** | `{record['room_id']}` |",
        f"| **Timestamp** | `{record['timestamp']}` |",
        f"| **Executed By** | {record['executed_by']} |",
        f"| **Deployed Commit SHA** | {sha_disp} |",
        f"| **Network Shaping Mode** | `{record['shaping_mode']}` |",
        f"| **SFU Metrics Status** | `{record['sfu_metrics'].get('status', 'not_queried')}` |",
        f"| **Average / Max Recovery (s)** | `{record['avg_recovery_s']}` / `{record['max_recovery_s']}` |",
        "",
        "## 2. Canonical Summary Counts",
        "",
        f"- **TOTAL:** {cnt['total']}",
        f"- **PASS:** {cnt['pass']}",
        f"- **FAIL:** {cnt['fail']}",
        f"- **BLOCKED:** {cnt['blocked']}",
        f"- **SKIPPED:** {cnt['skipped']}",
        f"- **PENDING HUMAN DEVICE TEST:** {cnt['pending_human']}",
        "",
    ]

    if record["blocking_reasons"]:
        lines.extend(["### Gate Blocking Reasons", ""])
        for reason in record["blocking_reasons"]:
            lines.append(f"- {reason}")
        lines.append("")

    lines.extend([
        "## 3. Detailed Test Checks",
        "",
        "| ID | RTC Ref | Check | Status | Class | Recovery (s) | Details |",
        "|---|---|---|---|---|---|---|",
    ])
    for c in record["checks"]:
        rtc_str = ", ".join(c.get("rtc_ids") or []) or "—"
        rec_s = f"{c['recovery_s']:.2f}" if isinstance(c.get("recovery_s"), (int, float)) else "—"
        detail_safe = str(c.get("detail") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{c['id']}` | {rtc_str} | {c['name']} | **{c['status']}** | `{c['failure_class']}` | {rec_s} | {detail_safe} |"
        )

    outages = (record.get("raw_result") or {}).get("outage_results") or []
    if outages:
        lines.extend([
            "",
            "## 4. Network Outage Recovery Breakdown",
            "",
            "| Outage (s) | Mode | Status | Signaling | Producer | Audio Δ | Video Δ | Fault | Recovery (s) | Dupes |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ])
        for o in outages:
            rec_s = f"{o['recovery_s']:.2f}" if isinstance(o.get("recovery_s"), (int, float)) else "—"
            lines.append(
                f"| {o.get('duration_s')} | `{o.get('drop_mode', '')}` | **{o.get('status')}** | {o.get('signaling_ok')} | "
                f"{o.get('producer_ok')} | +{o.get('rx_packets_delta', 0)} | +{o.get('rx_video_delta', 0)} | "
                f"{o.get('playback_fault', '')} | {rec_s} | {o.get('duplicates', 0)} |"
            )

    if record["screenshots"]:
        lines.extend(["", "## 5. Captured Screenshots", ""])
        for s in record["screenshots"]:
            lines.append(f"- `{s}`")

    lines.extend([
        "",
        "---",
        "",
        f"*Summary:* {record.get('summary', '')}",
        "",
        "> *KV12-11 PII & credential redaction applied. Automated Web Audio FFT checks verify controlled test signal at the browser observation point, not physical speaker acoustics.*",
    ])
    return "\n".join(lines) + "\n"


def _reconcile_md_and_counts(md_text: str, counts: Dict[str, int]) -> bool:
    expected = {
        "TOTAL": counts["total"],
        "PASS": counts["pass"],
        "FAIL": counts["fail"],
        "BLOCKED": counts["blocked"],
        "SKIPPED": counts["skipped"],
        "PENDING HUMAN DEVICE TEST": counts["pending_human"],
    }
    for label, val in expected.items():
        m = re.search(rf"^- \*\*{re.escape(label)}:\*\*\s+(\d+)\s*$", md_text, re.M)
        if not m or int(m.group(1)) != val:
            return False
    return True


def write_report(
    run_dir: Path,
    config: TargetConfig,
    suite_id: str,
    suite_name: str,
    result: Dict[str, Any],
    *,
    execution_id: str | None = None,
    quick_mode: bool = False,
    build_verification: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Generates reconciled report.md, results.json, execution_manifest.json, and coverage_matrix.json."""
    secrets = _secret_list(config)
    redacted_result = redact_obj(result, extra_secrets=secrets)
    exec_id = execution_id or uuid.uuid4().hex[:12]
    b_info = build_verification or {
        "verified": False,
        "verified_commit_sha": None,
        "app_build_id": None,
        "dashboard_reported_sha": config.commit_sha or "",
        "source": "unverified_dashboard_input",
        "note": "Build verifier was not executed for this run.",
    }
    screenshots = _collect_screenshots(run_dir)
    checks = _extract_canonical_checks(redacted_result)
    rec_vals = [float(c["recovery_s"]) for c in checks if isinstance(c.get("recovery_s"), (int, float))]
    avg_rec = round(sum(rec_vals) / len(rec_vals), 2) if rec_vals else None
    max_rec = round(max(rec_vals), 2) if rec_vals else None

    gate = evaluate_release_gate(
        checks,
        quick_mode=quick_mode,
        build_info=b_info,
        sfu_metrics=redacted_result.get("sfu_metrics"),
        screenshots=screenshots,
        reconciliation_ok=True,
    )
    coverage = _build_coverage_matrix(checks)

    record = {
        "execution_id": exec_id,
        "suite_id": suite_id,
        "suite_name": suite_name,
        "execution_mode": gate["execution_mode"],
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "env": config.env,
        "frontend_url": config.frontend_url,
        "api_url": config.api_url,
        "room_id": redacted_result.get("room_id", config.room),
        "executed_by": config.executed_by,
        "shaping_mode": redacted_result.get("shaping_mode", "unknown"),
        "build_verification": redact_obj(b_info, extra_secrets=secrets),
        "sfu_metrics": redacted_result.get("sfu_metrics") or {"status": "not_queried"},
        "counts": gate["counts"],
        "status": gate["suite_status"],
        "release_readiness": gate["release_readiness"],
        "blocking_reasons": gate["blocking_reasons"],
        "avg_recovery_s": avg_rec,
        "max_recovery_s": max_rec,
        "checks": checks,
        "screenshots": screenshots,
        "summary": redacted_result.get("summary", ""),
        "raw_result": redacted_result,
    }

    md_raw = _build_markdown(record)
    md_clean = redact_text(md_raw, extra_secrets=secrets)
    reconciliation_ok = _reconcile_md_and_counts(md_clean, record["counts"])
    if not reconciliation_ok:
        record["release_readiness"] = "NOT READY"
        record["blocking_reasons"].append("Report Markdown/JSON count reconciliation failed.")

    json_path = run_dir / "results.json"
    md_path = run_dir / "report.md"
    manifest_path = run_dir / "execution_manifest.json"
    coverage_path = run_dir / "coverage_matrix.json"

    results_payload = {
        **redacted_result,
        "execution_id": exec_id,
        "execution_mode": record["execution_mode"],
        "status": record["status"],
        "release_readiness": record["release_readiness"],
        "blocking_reasons": record["blocking_reasons"],
        "counts": record["counts"],
        "avg_recovery_s": avg_rec,
        "max_recovery_s": max_rec,
        "build_verification": record["build_verification"],
        "checks": checks,
        "screenshots": screenshots,
        "reconciliation_ok": reconciliation_ok,
    }
    json_path.write_text(json.dumps(redact_obj(results_payload, extra_secrets=secrets), indent=2), encoding="utf-8")
    md_path.write_text(md_clean, encoding="utf-8")
    coverage_path.write_text(json.dumps(coverage, indent=2), encoding="utf-8")

    manifest = {
        "execution_id": exec_id,
        "suite_id": suite_id,
        "suite_name": suite_name,
        "execution_mode": record["execution_mode"],
        "timestamp": record["timestamp"],
        "env": config.env,
        "room_id": record["room_id"],
        "build_verification": record["build_verification"],
        "status": record["status"],
        "release_readiness": record["release_readiness"],
        "counts": record["counts"],
        "avg_recovery_s": avg_rec,
        "max_recovery_s": max_rec,
        "reconciliation_ok": reconciliation_ok,
        "files": [
            "report.md",
            "results.json",
            "execution_manifest.json",
            "coverage_matrix.json",
            *screenshots,
        ],
    }
    manifest_path.write_text(json.dumps(redact_obj(manifest, extra_secrets=secrets), indent=2), encoding="utf-8")

    return {
        "execution_id": exec_id,
        "json_path": str(json_path),
        "markdown_path": str(md_path),
        "manifest_path": str(manifest_path),
        "coverage_path": str(coverage_path),
        "run_dir": str(run_dir),
        "status": record["status"],
        "release_readiness": record["release_readiness"],
        "counts": record["counts"],
        "avg_recovery_s": avg_rec,
        "max_recovery_s": max_rec,
        "reconciliation_ok": reconciliation_ok,
        "build_verification": record["build_verification"],
    }
