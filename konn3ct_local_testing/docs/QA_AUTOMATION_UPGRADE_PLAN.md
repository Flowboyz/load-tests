# QA Automation Upgrade Plan (`QA_AUTOMATION_UPGRADE_PLAN.md`)

**Project:** NEOS ELEVATE — P2-21 & P2-22  
**Branch:** `feat/qa-p2-21-p2-22-upgrade` (baseline preserved at tags `qa-baseline-bef8467` and `qa-baseline-d2d600b`)  
**Target Repository:** `konn3ct_local_testing` only (zero edits to `Konn3ct_different`, `konn3ct_edge`, or production)

## Phased Architecture & Delivery Map

| Phase | Scope | Modules | Status |
|---|---|---|---|
| Phase 0 | Baseline preservation, tags, isolated branch setup | `qa-baseline-bef8467`, `qa-baseline-d2d600b`, `feat/qa-p2-21-p2-22-upgrade` | Completed |
| Phase 1 | Healthy baseline gate (`QA-01`), 22/25-field diagnostics (`QA-02`), 11-class taxonomy (`QA-03`), BOT-03/04/06 acceptance fix (`QA-04`), root-cause localizer (`QA-14`), 7 camera profiles (`QA-15`), cascading block (`QA-16`) | `core/root_cause.py`, `core/release_gate.py`, `core/media_verifier.py`, `scenarios/base.py`, `scenarios/anp_network_profiles.py` | Completed |
| Phase 2 | NetEm timestamps/20-ping/correlation (`QA-08`), host/disk/net/cgroup telemetry (`QA-09`), 5-state build verifier (`QA-12`), centralized telemetry service (`QA-21..25`) | `core/netem_shaper.py`, `core/resource_monitor.py`, `core/build_verifier.py`, `core/telemetry_service.py` | Completed |
| Phase 3 | `HF003-R01..R30` suite, expanded self-validation (`NC-01..14`, `PC-01..06`), reliability scorecard (`QA-18`), escaped-defect register (`QA-17`, `QA-30`) | `scenarios/hf003_verification.py`, `tests/negative_controls/test_negative_controls.py`, `core/regression_register.py` | Completed |
| Phase 4 | Multi-run comparator + XLSX/PDF export (`QA-11`, `QA-13`), 3-level reports & repro zip (`QA-20`, `QA-27`), NEOS/GitHub adapter (`QA-28`), 8-role RBAC & audit log (`QA-29`) | `core/run_comparator.py`, `core/repro_package.py`, `core/integrations.py`, `core/security.py`, `core/report_builder.py` | Completed |
| Phase 5 | Upgraded live observation dashboard (`QA-06`, `QA-07`, `QA-26`) | `dashboard.py`, `web/templates/index.html` | Completed |
| Phase 6 | 17 mandatory docs + unit/integration + Playwright controls verification | `docs/*.md`, `tests/test_upgrade_suite.py` | Completed / Verifying |
| Phase 7 | Controlled comparative testing (`b2df495` vs corrected build) & independent QA clearance | External execution window | Pending CTO/Eng readiness |
