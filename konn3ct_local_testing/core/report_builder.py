"""Report builder generating KV12-11-redacted Markdown & JSON reports."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List

from core.config import BASE_DIR, TargetConfig
from core.redactor import redact_obj, redact_text

REPORTS_ROOT = BASE_DIR / "reports"


def create_run_dir(suite_id: str) -> Path:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = REPORTS_ROOT / f"{stamp}-{suite_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "screenshots").mkdir(exist_ok=True)
    return run_dir


def _secret_list(config: TargetConfig) -> List[str]:
    secrets = []
    if config.external_api_key:
        secrets.append(config.external_api_key)
    return secrets


def build_hf001_markdown(config: TargetConfig, result: Dict[str, Any]) -> str:
    """Renders the HF001.1 Live Two-Party Audio Reproduction & Telemetry Report."""
    now_str = datetime.datetime.now().strftime("%d %b %Y, %H:%M")
    room_id = result.get("room_id", config.room)
    status = result.get("status", "UNKNOWN")
    matrix = result.get("matrix", [])
    rca_rows = result.get("rca_rows", [])
    baseline = result.get("baseline_summary", {})
    sfu = result.get("sfu_metrics", {})

    lines = [
        "# HF001.1 [HOTFIX-001] — Live Two-Party Audio Reproduction & Telemetry Report",
        "",
        "## 1. Test Session & Build Details",
        "",
        "| Field | Value |",
        "|---|---|",
        "| **NEOS Task** | HF001.1 [HOTFIX-001] — Task #2765 (Project 78) |",
        "| **Requirement / UAT Traceability** | KV12-01, KV12-07 \\| UAT-03, UAT-07, UAT-11 |",
        f"| **Environment** | `{config.env}` — `{config.frontend_url}` / `{config.api_url}` |",
        "| **Related PRs** | `konn3ct_edge` PR #131 (`AudioRenderer` isolation), PR #135 (CI SCA unblock) |",
        f"| **Deployed Commit SHA** | `{config.commit_sha or 'Local / Unspecified'}` |",
        f"| **Staging Deploy Run / Image Digest** | `{config.deploy_ref or 'N/A'}` |",
        f"| **Date & Time** | {now_str} |",
        f"| **Executed By (Engineering)** | {config.executed_by} |",
        f"| **Test Room ID / Correlation ID** | `{room_id}` |",
        f"| **Sender Device & Browser** | {result.get('sender_browser', 'Chromium (Playwright Fake Mic)')} |",
        f"| **Receiver Device & Browser** | {result.get('receiver_browser', 'Chromium (Playwright Receiver)')} |",
        f"| **Overall Status** | **{status}** |",
        "",
        "---",
        "",
        "## 2. Live Two-Party Scenario Matrix (Noise Suppression ON vs OFF)",
        "",
        "| # | Scenario | Noise Suppression **ON** (Pass / Fail + Notes) | Noise Suppression **OFF** (Pass / Fail + Notes) | Timestamp & Evidence File |",
        "|---|---|---|---|---|",
    ]

    for row in matrix:
        lines.append(
            f"| {row['num']} | {row['scenario']} | {row['ns_on']} | {row['ns_off']} | {row['evidence']} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Root-Cause Separation Log (Sender Failure vs. Receiver Playback Suspension vs. SFU)",
            "",
            "| Event / Scenario | Sender Mic Meter Moving? | Sender `outbound-rtp` `packetsSent` | SFU Producer / Consumer State | Receiver `inbound-rtp` `packetsReceived` | Receiver `<audio>` & `AudioContext` State | Fault Classification |",
            "|---|---|---|---|---|---|---|",
        ]
    )

    for r in rca_rows:
        lines.append(
            f"| {r['scenario']} | {r['mic_moving']} | {r['outbound_delta']} | {r['sfu_state']} | {r['inbound_delta']} | {r['playback_state']} | {r['classification']} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Automated Baseline Summary (`konn3ct_local_testing`)",
            "",
            f"- **Target URLs:** `{config.frontend_url}` / `{config.api_url}`",
            f"- **Check 1 — `connect-audio`:** {baseline.get('connect_audio', 'N/A')}",
            f"- **Check 2 — `audio-isolation`:** {baseline.get('audio_isolation', 'N/A')}",
            f"- **Baseline `AudioRenderer.play()` count:** {baseline.get('baseline_play_count', 'N/A')}",
            f"- **Spurious `AudioRenderer.play()` calls during UI churn:** {baseline.get('churn_play_delta', 'N/A')} (Expected: 0)",
            f"- **Audio error toasts / Page errors:** {baseline.get('console_errors', 0)} / {baseline.get('page_errors', 0)}",
            f"- **SFU Metrics Capture Status:** `{sfu.get('status', 'not_run')}` — {sfu.get('note', '')}",
            "",
            "---",
            "",
            "## 5. Evidence & `KV12-11` PII Redaction Checklist",
            "",
            "- [x] Automated `results.json` and `report.md` generated in report folder",
            "- [x] Automated `AudioRenderer` & `RTCPeerConnection.getStats()` telemetry captured",
            f"- [{'x' if sfu.get('status') == 'ok' else ' '}] SFU room metrics JSON attached (`/meetings/{room_id}/metrics` & `/metrics/history`)",
            "- [x] **`KV12-11` Redaction Verified:** Applied automated scrubbing for emails, JWTs, `x-api-key`, cookies, TURN credentials, and non-local IPs.",
            "",
            "---",
            "",
            "## 6. Summary Findings & Handover Notes (`DEC-005`)",
            "",
            f"- **Key Findings:** {result.get('summary', 'See scenario matrix and root-cause log above.')}",
            f"- **Open Blockers / Follow-ups:** {result.get('follow_ups', 'Scenarios 6 (Bluetooth Device Switch) and 9 (Physical Mobile Autoplay) require physical device testing.')}",
            "",
            "> **Governance Notice (`DEC-005`):** This document records **Developer Staging / Local Verification evidence** only. It does **not** constitute Independent QA certification (`GOV-006`), 2nd protected-RTC code review, Product Acceptance (`GOV-004`), or Production Release GO.",
        ]
    )
    return "\n".join(lines) + "\n"


def build_generic_markdown(config: TargetConfig, suite_name: str, result: Dict[str, Any]) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# {suite_name} — Execution Report",
        "",
        f"- **Environment:** `{config.env}` (`{config.frontend_url}` / `{config.api_url}`)",
        f"- **Room:** `{result.get('room_id', config.room)}`",
        f"- **Timestamp:** {now_str}",
        f"- **Executed By:** {config.executed_by}",
        f"- **Overall Status:** **{result.get('status', 'UNKNOWN')}**",
        f"- **Summary:** {result.get('summary', '')}",
        "",
        "## Checks",
        "",
        "| Check | Status | Details |",
        "|---|---|---|",
    ]
    for chk in result.get("checks", []):
        lines.append(f"| {chk.get('name', '')} | {chk.get('status', '')} | {chk.get('detail', '')} |")

    lines.extend(["", "---", "", "*All logs and payloads were scrubbed with KV12-11 redaction.*"])
    return "\n".join(lines) + "\n"


def build_anp_markdown(config: TargetConfig, result: Dict[str, Any]) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# BOT-01..08 — ANP Network Profiles, BOT-05 Outage & Audio-Only Report",
        "",
        f"- **Environment:** `{config.env}` (`{config.frontend_url}` / `{config.api_url}`)",
        f"- **Commit SHA:** `{config.commit_sha or 'Unspecified'}`",
        f"- **Room:** `{result.get('room_id', config.room)}`",
        f"- **Network Shaping Mode:** `{result.get('shaping_mode', 'cdp_fallback')}`",
        f"- **Timestamp:** {now_str}",
        f"- **Overall Status:** **{result.get('status', 'UNKNOWN')}**",
        "",
        "## BOT Summary",
        "",
        "| Bot ID | Profile / Feature | Priority | Mode | Status | Details |",
        "|---|---|---|---|---|---|",
    ]
    for r in result.get("bot_results", []):
        lines.append(f"| {r.get('bot_id')} | {r.get('profile')} | {r.get('priority')} | {r.get('mode')} | {r.get('status')} | {r.get('detail')} |")

    outages = result.get("outage_results") or []
    if outages:
        lines.extend([
            "",
            "## BOT-05 Independent Outage Recovery Breakdown",
            "",
            "| Outage | Status | Signaling OK | Producer Restored | Inbound Audio + | Playback / Fault | Retry Clicked | Duplicates |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for o in outages:
            lines.append(
                f"| {o['duration_s']}s | {o['status']} | {o['signaling_ok']} | {o['producer_ok']} | +{o['rx_packets_delta']} | {o['playback_fault']} | {o['retry_clicked']} | {o['duplicates']} |"
            )

    lines.extend(["", "---", "", "*KV12-11 PII & credential redaction applied.*"])
    return "\n".join(lines) + "\n"


def build_hf002_markdown(config: TargetConfig, result: Dict[str, Any]) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# HF002.4 + BOT-09..11 — Video Recovery & Bounded PLI Report",
        "",
        f"- **Environment:** `{config.env}` (`{config.frontend_url}` / `{config.api_url}`)",
        f"- **Commit SHA:** `{config.commit_sha or 'Unspecified'}`",
        f"- **Room:** `{result.get('room_id', config.room)}`",
        f"- **Network Shaping Mode:** `{result.get('shaping_mode', 'cdp_fallback')}`",
        f"- **Timestamp:** {now_str}",
        f"- **Overall Status:** **{result.get('status', 'UNKNOWN')}**",
        "",
        "## HF002.4 Test Matrix",
        "",
        "| Test | Status | Verification Evidence |",
        "|---|---|---|",
    ]
    for r in result.get("rows", []):
        lines.append(f"| {r.get('test')} | {r.get('status')} | {r.get('detail')} |")

    lines.extend(["", "---", "", "> **Governance Notice (`DEC-005`):** Automated telemetry complements human QA verification and does not replace Independent QA (`GOV-006`)."])
    return "\n".join(lines) + "\n"


def build_soak_markdown(config: TargetConfig, result: Dict[str, Any]) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# BOT-12 — Long-Running Media Stability Soak Report",
        "",
        f"- **Environment:** `{config.env}` (`{config.frontend_url}`)",
        f"- **Room:** `{result.get('room_id', config.room)}`",
        f"- **Duration:** {result.get('soak_minutes', 0)} min",
        f"- **Timestamp:** {now_str}",
        f"- **Overall Status:** **{result.get('status', 'UNKNOWN')}**",
        "",
        "| # | Time | Audio + | Video + | Frames + | Fault | Duplicates | Errors |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in result.get("samples", []):
        lines.append(
            f"| {s['tick']} | {s['ts']} | +{s['rx_audio_delta']} | +{s['rx_video_delta']} | +{s['frames_decoded_delta']} | {s['fault']} | {s['duplicates']} | {s['console_errors']} |"
        )
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, config: TargetConfig, suite_id: str, suite_name: str, result: Dict[str, Any]) -> Dict[str, str]:
    secrets = _secret_list(config)
    redacted_result = redact_obj(result, extra_secrets=secrets)

    json_path = run_dir / "results.json"
    json_path.write_text(json.dumps(redacted_result, indent=2), encoding="utf-8")

    if suite_id == "hf001_two_party_audio" and "matrix" in redacted_result:
        md_raw = build_hf001_markdown(config, redacted_result)
    elif suite_id == "anp_network_profiles" and "bot_results" in redacted_result:
        md_raw = build_anp_markdown(config, redacted_result)
    elif suite_id == "hf002_video_recovery" and "rows" in redacted_result:
        md_raw = build_hf002_markdown(config, redacted_result)
    elif suite_id == "soak_test" and "samples" in redacted_result:
        md_raw = build_soak_markdown(config, redacted_result)
    else:
        md_raw = build_generic_markdown(config, suite_name, redacted_result)

    md_clean = redact_text(md_raw, extra_secrets=secrets)
    md_path = run_dir / "report.md"
    md_path.write_text(md_clean, encoding="utf-8")

    return {"json_path": str(json_path), "markdown_path": str(md_path), "run_dir": str(run_dir)}
