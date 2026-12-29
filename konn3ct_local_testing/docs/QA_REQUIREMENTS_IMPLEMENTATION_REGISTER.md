# QA Requirements Implementation Register (`QA-01` – `QA-30`)

**Branch:** `feat/qa-p2-21-p2-22-upgrade` | **Date:** 2026-12-29

| ID | Requirement | Status | Primary Implementation | Notes / External Dependency |
|---|---|---|---|---|
| **QA-01** | Mandatory healthy baseline verification | Implemented & Tested | `scenarios/base.py::establish_healthy_baseline` | Blocks dependent checks on failure with screenshots. |
| **QA-02** | Complete sender (22+) & receiver (25+) diagnostics | Implemented & Tested | `core/media_verifier.py::build_attribution_diagnostics`, `core/browser_harness.py` | Unexposed app fields explicitly marked `UNAVAILABLE`. |
| **QA-03** | Evidence-based 11-class failure taxonomy | Implemented & Tested | `core/release_gate.py`, `scenarios/base.py::make_check` | Separate verdict, class, component, confidence, owner. |
| **QA-04** | Correct BOT-03/04/06 false-positive logic | Implemented & Tested | `scenarios/anp_network_profiles.py::evaluate_anp_profile_verdict` | Verified by `PC-03` & `PC-06`. |
| **QA-05** | Complete RTC-001–100 compliance audit | Implemented | `docs/RTC_001_100_TRACEABILITY_MATRIX.md`, `docs/QA_ACCEPTANCE_LOGIC_AUDIT.md` | All 100 IDs retained with 15 columns. |
| **QA-06** | 8 execution modes & isolation | Implemented | `web/templates/index.html`, `dashboard.py`, `scenarios/base.py` | Independent, Continuous, Stateful, Soak, Hybrid, Observer, Diagnostic, Comparative. |
| **QA-07** | User-selected meeting rooms & human support | Implemented | `core/browser_harness.py::parse_room_slug`, `check_room_availability`, `get_room_participants_snapshot` | No forced auto-creation/deletion; Copy Link & Join Meeting buttons. |
| **QA-08** | Network simulation integrity & correlation | Implemented | `core/netem_shaper.py` | 20-ping probe, `tc` snapshot, media-path comparison, SIGTERM/SIGINT/atexit cleanup. |
| **QA-09** | Host/browser/disk/net/cgroup health monitoring | Implemented | `core/resource_monitor.py::capture_host_resources` | Configurable thresholds flag `infra_healthy=False`. |
| **QA-10** | Automated positive & negative self-validation | Implemented & Verified | `tests/negative_controls/test_negative_controls.py`, `scenarios/harness_self_test.py` | `NC-01..14` + `PC-01..06` + production guard. |
| **QA-11** | Engineering vs QA comparison framework | Implemented | `core/run_comparator.py::compare_engineering_vs_qa`, `/api/compare/eng-vs-qa` | Awaits authorized Engineering test scripts/logs. |
| **QA-12** | Complete build identification (5 statuses) | Implemented | `core/build_verifier.py`, `core/resource_monitor.py::capture_qa_tooling_snapshot` | `VERIFIED`, `PARTIALLY VERIFIED`, `UNVERIFIED`, `MISMATCH`, `BUILD CHANGED`. |
| **QA-13** | Multi-run compare & JSON/XLSX/PDF export | Implemented & Tested | `core/run_comparator.py`, `/api/history/compare-multi`, `/api/history/compare-export` | Pure-stdlib XLSX OOXML & PDF generators. |
| **QA-14** | 9-stage automated root-cause localisation | Implemented & Tested | `core/root_cause.py::localize_root_cause` | All 9 CTO rules; marks hypotheses `conclusive: False`. |
| **QA-15** | 7 configurable camera resolutions | Implemented | `core/media_verifier.py::CAMERA_PROFILES`, `core/browser_harness.py` | Default remains `320x240` for `b2df495` parity. |
| **QA-16** | Cascading failure prevention | Implemented & Tested | `scenarios/base.py::block_dependent_checks`, `core/release_gate.py::count_checks` | Tracks `unique_suspected_defects` & `dependent_failures`. |
| **QA-17** | Product UAT & escaped-defect mapping | Implemented | `core/regression_register.py`, `scenarios/hf0025_escaped_defects.py` | Covers HOTFIX-001, HOTFIX-002 (`E02..E12`), HOTFIX-003. |
| **QA-18** | Automation reliability scorecard | Implemented | `reports/reliability_scorecard.json`, `/api/scorecard`, dashboard card | Separates tool reliability from app quality. |
| **QA-19** | Test-suite version management | Implemented | `core/resource_monitor.py::capture_qa_tooling_snapshot`, `execution_manifest.json` | Records QA SHA, spec/ANP/fixture versions per run. |
| **QA-20** | Downloadable Engineering repro `.zip` | Implemented & Tested | `core/repro_package.py`, `/api/reports/<folder>/repro-package` | Includes all 17 CTO-specified paths, redacted. |
| **QA-21** | Centralised modular telemetry service | Implemented | `core/telemetry_service.py` | Non-blocking; explicit `UNAVAILABLE` states. |
| **QA-22** | External SFU metrics API integration | Implemented (Ready) | `core/sfu_metrics.py`, `core/telemetry_service.py` | Awaits staging `QA_EDGE_EXTERNAL_API_KEY`. |
| **QA-23** | Mediasoup SFU monitoring & source tags | Implemented (Ready) | `core/telemetry_service.py::annotate_sfu_metrics_sources` | Tags `sfu_api` vs `browser_stats_only` vs `UNAVAILABLE`. |
| **QA-24** | Read-only Kubernetes / DO telemetry adapter | Implemented (Ready) | `core/telemetry_service.py::fetch_kubernetes_metrics` | Awaits DevOps `QA_K8S_METRICS_URL` & token. |
| **QA-25** | Signaling & Redis consistency verification | Implemented (Partial) | `core/browser_harness.py::collect_signaling_consistency_state`, `HF003-R26..28` | Reports `UNAVAILABLE` until app exposes pod/revision/epoch. |
| **QA-26** | Live telemetry & human observation dashboard | Implemented | `dashboard.py`, `web/templates/index.html` | Pause, Evidence, Repeat, Human Observations, Flag PASS/FAIL, NEOS, Repro. |
| **QA-27** | 3-level diagnostic reporting | Implemented | `core/repro_package.py::write_level2_level3_artifacts` | Level 1 `report.md`, Level 2 JSON/repro, Level 3 `devops_escalation_package.md`. |
| **QA-28** | NEOS & GitHub integration adapter | Implemented (Dry-Run) | `core/integrations.py`, `/api/integrations/neos` | Idempotent; `grants_formal_qa_approval: false`. |
| **QA-29** | Security, 8-role RBAC & audit log | Implemented | `core/security.py`, `dashboard.py` | HTTPS proxy flag awaiting DevOps TLS termination. |
| **QA-30** | Permanent regression register | Implemented | `core/regression_register.py`, `/api/regressions` | Auto-increments recurrence & flags `REGRESSED`. |
