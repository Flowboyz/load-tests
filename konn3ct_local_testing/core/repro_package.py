"""3-Level Diagnostic Reports & Downloadable Engineering Reproduction Package (QA-20, QA-27)."""

from __future__ import annotations

import datetime
import io
import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List

from core.redactor import redact_obj, redact_text


def write_level2_level3_artifacts(run_dir: Path, record: Dict[str, Any], secrets: List[str] | None = None) -> Dict[str, str]:
    """Writes Level 2 (failure_classification, diagnostic_timeline, reproduction_steps) and Level 3 (DevOps escalation)."""
    checks = record.get("checks") or []
    failures = [c for c in checks if str(c.get("status") or "").upper() in ("FAIL", "INCONCLUSIVE", "FLAKY")]
    fc_payload = {
        "execution_id": record.get("execution_id"),
        "suite_id": record.get("suite_id"),
        "build_verification": record.get("build_verification"),
        "failure_class_breakdown": (record.get("counts") or {}).get("failure_class_breakdown", {}),
        "unique_suspected_defects": (record.get("counts") or {}).get("unique_suspected_defects", 0),
        "dependent_failures": (record.get("counts") or {}).get("dependent_failures", 0),
        "findings": [
            {
                "id": c.get("id"),
                "rtc_ids": c.get("rtc_ids"),
                "verdict": c.get("verdict") or c.get("status"),
                "failure_class": c.get("failure_class"),
                "suspected_component": c.get("suspected_component"),
                "confidence": c.get("confidence"),
                "evidence_completeness": c.get("evidence_completeness"),
                "recommended_owner": c.get("recommended_owner"),
                "originating_defect_id": c.get("originating_defect_id"),
                "is_dependent_failure": c.get("is_dependent_failure", False),
                "root_cause": c.get("root_cause"),
                "detail": c.get("detail"),
            }
            for c in failures
        ],
    }
    fc_path = run_dir / "failure_classification.json"
    fc_path.write_text(json.dumps(redact_obj(fc_payload, extra_secrets=secrets), indent=2), encoding="utf-8")

    timeline = [
        {
            "seq": idx,
            "id": c.get("id"),
            "status": c.get("status"),
            "failure_class": c.get("failure_class"),
            "recovery_s": c.get("recovery_s"),
            "first_failed_stage": (c.get("root_cause") or {}).get("first_failed_stage"),
        }
        for idx, c in enumerate(checks, 1)
    ]
    tl_path = run_dir / "diagnostic_timeline.json"
    tl_path.write_text(json.dumps(redact_obj(timeline, extra_secrets=secrets), indent=2), encoding="utf-8")

    repro_lines = [
        f"# Reproduction Steps — `{record.get('suite_id')}` (`{record.get('execution_id')}`)",
        "",
        f"- **Environment:** `{record.get('env')}` (`{record.get('frontend_url')}` / `{record.get('api_url')}`)",
        f"- **Room:** `{record.get('room_id')}`",
        f"- **Build:** `{(record.get('build_verification') or {}).get('build_status')}` (`{(record.get('build_verification') or {}).get('verified_commit_sha') or (record.get('build_verification') or {}).get('dashboard_reported_sha')}`)",
        f"- **Mode:** `{record.get('execution_mode')}`",
        "",
        "## CLI Reproduction Command",
        "",
        "```bash",
        f"python cli.py run {record.get('suite_id')} --env {record.get('env')} --room {record.get('room_id')}",
        "```",
        "",
        "## Failed / Inconclusive Findings",
        "",
    ]
    if not failures:
        repro_lines.append("No failed or inconclusive checks in this run.")
    else:
        for c in failures:
            rc = c.get("root_cause") or {}
            repro_lines.extend([
                f"### `{c.get('id')}` — {c.get('name')} (`{c.get('status')}` / `{c.get('failure_class')}`)",
                f"- **Expected:** {c.get('expected') or 'Customer-visible media & indicators meet RTC specification.'}",
                f"- **Observed:** {c.get('detail')}",
                f"- **First Failed Stage:** `{rc.get('first_failed_stage') or 'UNAVAILABLE'}`",
                f"- **Recommended Owner:** `{c.get('recommended_owner') or 'Engineering Triage'}`",
                "",
            ])
    repro_path = run_dir / "reproduction_steps.md"
    repro_path.write_text(redact_text("\n".join(repro_lines) + "\n", extra_secrets=secrets), encoding="utf-8")

    # Level 3: DevOps forensic escalation package
    esc_lines = [
        f"# Level 3 — DevOps Forensic Escalation Package (`{record.get('execution_id')}`)",
        "",
        f"- **Incident Window:** `{record.get('timestamp')}` (±60s recommended capture window)",
        f"- **Environment / Room:** `{record.get('env')}` / `{record.get('room_id')}`",
        f"- **Build Status:** `{(record.get('build_verification') or {}).get('build_status')}`",
        f"- **SFU Metrics Status:** `{(record.get('sfu_metrics') or {}).get('status', 'UNAVAILABLE')}`",
        f"- **Kubernetes Telemetry:** `UNAVAILABLE (awaiting DevOps read-only QA_K8S_METRICS_URL)`",
        "",
        "## Requested DevOps Checks",
        "1. Pull pod logs & restart counts for signaling, mediasoup SFU, and Redis across the incident window.",
        "2. Check UDP send/receive buffer error counters (`netstat -su` / node exporter) correlated to this run's timestamps.",
        "3. Confirm frontend, backend, signaling, and SFU immutable container image digests match candidate SHA.",
        "4. Supply read-only `QA_EDGE_EXTERNAL_API_KEY` if SFU metrics were `skipped_no_api_key`.",
        "",
        "## Unresolved Findings",
    ]
    for c in failures[:10]:
        esc_lines.append(f"- `{c.get('id')}` [{c.get('failure_class')}] — {c.get('suspected_component')}: {c.get('detail')}")
    esc_path = run_dir / "devops_escalation_package.md"
    esc_path.write_text(redact_text("\n".join(esc_lines) + "\n", extra_secrets=secrets), encoding="utf-8")

    return {
        "failure_classification": fc_path.name,
        "diagnostic_timeline": tl_path.name,
        "reproduction_steps": repro_path.name,
        "devops_escalation": esc_path.name,
    }


def build_repro_package_bytes(run_dir: Path) -> bytes:
    """Packages a run directory into the complete CTO QA-20 Engineering reproduction .zip archive."""
    if not run_dir.exists():
        raise FileNotFoundError(f"Report folder not found: {run_dir.name}")

    def _read_json(name: str, default: Any = None) -> Any:
        p = run_dir / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return default
        return default

    results = _read_json("results.json", {}) or {}
    manifest = _read_json("execution_manifest.json", {}) or {}
    coverage = _read_json("coverage_matrix.json", {}) or {}
    fc = _read_json("failure_classification.json", {"findings": []})
    timeline = _read_json("diagnostic_timeline.json", [])

    sender_metrics = [
        {"check_id": c.get("id"), "sender": (c.get("diagnostics") or {}).get("sender")}
        for c in (results.get("checks") or [])
        if c.get("diagnostics")
    ]
    receiver_metrics = [
        {"check_id": c.get("id"), "receiver": (c.get("diagnostics") or {}).get("receiver")}
        for c in (results.get("checks") or [])
        if c.get("diagnostics")
    ]
    prefix = f"HF003-{manifest.get('execution_id') or run_dir.name}"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        md = (run_dir / "report.md").read_text(encoding="utf-8") if (run_dir / "report.md").exists() else "# Report missing\n"
        repro = (run_dir / "reproduction_steps.md").read_text(encoding="utf-8") if (run_dir / "reproduction_steps.md").exists() else "# Reproduction steps not yet generated\n"
        esc = (run_dir / "devops_escalation_package.md").read_text(encoding="utf-8") if (run_dir / "devops_escalation_package.md").exists() else "# DevOps escalation not yet generated\n"

        zf.writestr(f"{prefix}/test_summary.md", redact_text(md))
        zf.writestr(f"{prefix}/execution_manifest.json", json.dumps(redact_obj(manifest), indent=2))
        zf.writestr(f"{prefix}/results.json", json.dumps(redact_obj(results), indent=2))
        zf.writestr(f"{prefix}/coverage_matrix.json", json.dumps(redact_obj(coverage), indent=2))
        zf.writestr(f"{prefix}/failure_classification.json", json.dumps(redact_obj(fc), indent=2))
        zf.writestr(f"{prefix}/reproduction_steps.md", redact_text(repro))
        zf.writestr(f"{prefix}/devops_escalation_package.md", redact_text(esc))
        zf.writestr(f"{prefix}/network_profile.json", json.dumps(redact_obj(manifest.get("anp_profiles_snapshot") or {}), indent=2))
        zf.writestr(f"{prefix}/build_information.json", json.dumps(redact_obj(manifest.get("build_verification") or {}), indent=2))
        zf.writestr(f"{prefix}/sender_metrics.json", json.dumps(redact_obj(sender_metrics), indent=2))
        zf.writestr(f"{prefix}/receiver_metrics.json", json.dumps(redact_obj(receiver_metrics), indent=2))
        zf.writestr(f"{prefix}/sfu_metrics.json", json.dumps(redact_obj(results.get("sfu_metrics") or {"status": "UNAVAILABLE"}), indent=2))
        zf.writestr(
            f"{prefix}/infrastructure_metrics.json",
            json.dumps(redact_obj({"start": manifest.get("host_resources_start"), "end": manifest.get("host_resources_end")}), indent=2),
        )
        zf.writestr(f"{prefix}/diagnostic_timeline.json", json.dumps(redact_obj(timeline), indent=2))
        zf.writestr(f"{prefix}/comparison_report.md", f"# Comparison Report\n\nGenerated: {datetime.datetime.now().isoformat(timespec='seconds')}\nUse the Compare Test Runs tool in the dashboard to compare against baseline runs.\n")

        shot_dir = run_dir / "screenshots"
        if shot_dir.is_dir():
            for p in sorted(shot_dir.iterdir()):
                if p.is_file():
                    zf.writestr(f"{prefix}/screenshots/{p.name}", p.read_bytes())

        logs_dir = run_dir / "logs"
        if logs_dir.is_dir():
            for p in sorted(logs_dir.iterdir()):
                if p.is_file():
                    zf.writestr(f"{prefix}/logs/{p.name}", redact_text(p.read_text(encoding="utf-8", errors="replace")))
        else:
            zf.writestr(f"{prefix}/logs/README.txt", "Redacted execution logs attached inside results.json/execution_manifest.json.\n")

    return buf.getvalue()
