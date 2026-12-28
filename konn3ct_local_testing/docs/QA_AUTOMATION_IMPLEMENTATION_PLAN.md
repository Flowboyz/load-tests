# Konn3ct Comprehensive RTC QA Automation Upgrade — Implementation Plan

> **Companion Audit:** [QA_AUTOMATION_GAP_ANALYSIS.md](./QA_AUTOMATION_GAP_ANALYSIS.md)  
> **Status:** Draft Proposal — Awaiting Approval Before Major Code Changes  
> **Target Repository:** `konn3ct_local_testing` (leaving `Konn3ct_different` and `konn3ct_edge` untouched; changes delivered via feature branch & PR workflow).

---

## 1. Proposed Architecture

Reuse the existing Playwright + Linux `ip netns`/`tc netem` + `Xvfb` + Flask architecture and layer strict, evidence-based verification modules underneath the scenarios:

```text
konn3ct_local_testing/
├── core/
│   ├── media_verifier.py          # NEW: Unique Y4M video/tone WAV per bot, rVFC, black/frozen pixel detector, Web Audio FFT tone check, tile-to-participant mapper
│   ├── fault_injection.py         # NEW: Controlled negative-control fault injectors (staging/isolated test fixture ONLY)
│   ├── netem_shaper.py            # UPGRADE: Asymmetric uplink/downlink, ramps, oscillations, bursts, attributable probes, atexit/SIGTERM cleanup, safe subnet lock
│   ├── browser_harness.py         # UPGRADE: Per-bot synthetic media args, unique run-tagged identities, remote-scoped telemetry, a11y/ARIA helpers, mobile viewport/font-scale presets
│   ├── build_verifier.py          # NEW: Queries deployed build SHA/version manifest (never trusts raw dashboard input alone)
│   ├── release_gate.py            # NEW: Repeatability policy, App vs Infra failure classifier, NOT READY gate evaluator
│   ├── report_builder.py          # UPGRADE: Single canonical record -> report.md, results.json, execution_manifest.json, coverage_matrix.json + MD/JSON reconciliation
│   ├── history_store.py           # NEW: Persistent SQLite/JSON run ledger for historical build-to-build comparison
│   ├── sfu_metrics.py             # UPGRADE: Explicit status (ok/auth_error/missing_mandatory/unavailable) feeding release gate
│   ├── live_preview.py            # EXISTING (keep)
│   ├── redactor.py                # EXISTING (keep & extend patterns if needed)
│   └── config.py                  # UPGRADE: Execution mode (quick_smoke vs full_regression), repeatability config, build manifest URL
├── scenarios/
│   ├── hf0025_escaped_defects.py  # NEW [P0]: E02, E06, E07, E08, E09, E11, E12 dedicated regression suite
│   ├── cx_notifications_a11y.py   # NEW [P1]: Banner accuracy, wording, Retry, Dismiss a11y, oscillation, mobile/font/orientation
│   ├── advanced_netem_recovery.py # NEW [P1]: Asymmetric impairment, 3/5/10/15/20/30/60s outages, bursts, ramps, fluctuations
│   ├── multi_participant_recovery.py # NEW [P1]: 2, 3, 5, 10 browser peers with distinct media & heterogeneous ANP profiles
│   ├── customer_journeys.py       # NEW [P1]: End-to-end Journeys 1–5 with continuous mid-journey state captures
│   ├── hf001_two_party_audio.py   # UPGRADE [P0]: Real netem, unique-tone FFT verification, bidirectional checks
│   ├── hf002_video_recovery.py    # UPGRADE [P0]: Remove packet-only/`or` FPs, add pixel/rVFC checks & #14 post-recovery check
│   ├── anp_network_profiles.py    # UPGRADE [P0]: Verify actual scaling/suppression & attributable netem probes
│   ├── soak_test.py               # UPGRADE [P2]: 30m/60m profiles, resource tracking (JS heap, CPU, DOM nodes, FDs)
│   ├── video_and_screenshare.py   # UPGRADE [P1]: Remote screen-share pixel & frame checks, strict WARN/FAIL handling
│   ├── signaling_interactions.py  # UPGRADE [P1]: True reaction/hand-raise peer verification (remove tile-name FP)
│   ├── network_resilience.py      # UPGRADE [P1]: Enable use_netem=True, add video & roster checks
│   └── local_bot_load.py          # EXISTING (keep)
├── tests/
│   └── negative_controls/         # NEW [P0]: 8 automated fault-injection proofs verifying FAIL detection
├── docs/
│   ├── QA_AUTOMATION_GAP_ANALYSIS.md        # DONE (Phase 1)
│   ├── QA_AUTOMATION_IMPLEMENTATION_PLAN.md # DONE (Phase 1)
│   ├── RTC_REQUIREMENTS_TRACEABILITY_MATRIX.md # Phase 2 (blocked on RTC-001..100 input)
│   └── physical_device_packs/     # NEW [P1]: Structured human packs (Android Chrome, iOS Safari, Native Android, Native iOS, iPadOS, Desktop)
├── dashboard.py                   # UPGRADE [P1]: 10 suites, Quick Smoke vs Full Regression separation, repeatability controls, build comparison, human evidence upload
└── web/templates/index.html       # UPGRADE [P1]: Updated UI preserving live preview & existing controls
```

---

## 2. Core Design Rules (Preventing False Positives)

1. **Distinguishable Synthetic Media Per Participant:**
   - Each participant gets a unique `.y4m` moving video stream (distinct solid background color, scrolling bar, high-contrast participant badge/frame counter) via `--use-file-for-fake-video-capture=...` AND a unique-frequency PCM `.wav` tone (e.g., 440 Hz, 660 Hz, 880 Hz, 1100 Hz…) via `--use-file-for-fake-audio-capture=...`.
   - Allows deterministic detection of **black screens**, **frozen frames**, **wrong-participant rendering**, **wrong-camera feeds**, **stale streams**, and **silent-but-connected audio**.
2. **Intentionally Static / Suppressed Exceptions:**
   - Video freeze/black checks are skipped (logged explicitly as `POLICY_SUPPRESSED` or `CAMERA_OFF`) only when the sender's camera is intentionally disabled or policy-authorized Audio-Only suppression is verified active.
3. **Strict Receiver-Scoped Measurement:**
   - Replace `_max_video_current_time()` with remote-tile-scoped inspection (`[data-participant-id]` / remote `<video>` elements excluding local self-preview).
   - Every eligible `sender → receiver` path is checked individually; **one healthy receiver never masks another failing receiver**.
4. **Canonical Status Model & Release Gate:**
   - Allowed statuses: `PASS`, `FAIL`, `BLOCKED`, `SKIPPED`, `PENDING HUMAN DEVICE TEST` (no ambiguous `WARN` rolling up into `PASS`).
   - Failure classification: `APP_DEFECT` vs `INFRA_FAILURE` vs `EVIDENCE_MISSING`.
   - Top-level `release_readiness` is **`NOT READY`** whenever any mandatory test is `FAIL` or `SKIPPED`, required human verification is pending, build identity is unverified, required evidence is missing, or `report.md` / `results.json` totals disagree.
   - `Quick Smoke` PASS is strictly labeled `QUICK_SMOKE_PASS` and **never** displayed as `FULL_REGRESSION_PASS`.
5. **Single Execution Record → Reconciled Artifacts:**
   - All outputs (`report.md`, `results.json`, `execution_manifest.json`, `coverage_matrix.json`) are generated from one canonical `ExecutionRecord` object, with an automated reconciliation check confirming counts, statuses, and build IDs match byte-for-byte.

---

## 3. Phased Delivery Plan & Acceptance Criteria

| Milestone | Scope / Phases | Key Deliverables | Exit Gate (Must Demonstrate Before Next Phase) |
|---|---|---|---|
| **M0 — Phase 1 (Current)** | Audit & Plan | `QA_AUTOMATION_GAP_ANALYSIS.md`, `QA_AUTOMATION_IMPLEMENTATION_PLAN.md` | User reviews findings, approves architecture & supplies `RTC-001..100` + Product clarifications |
| **M1 — Phase 2** | Traceability Matrix | `RTC_REQUIREMENTS_TRACEABILITY_MATRIX.md` (all 100 scenarios) | Zero omitted `RTC-001..RTC-100` IDs; every item mapped to test, platform, priority, evidence & criteria |
| **M2 — Phase 3 (P0)** | Anti-False-Positive Core + Negative Controls | `core/media_verifier.py`, `core/fault_injection.py`, `tests/negative_controls/` | All 8 negative controls reliably return **`FAIL`** when controlled faults are injected (before trusting any `PASS`) |
| **M3 — P0 Escaped Defects** | HF002.5 Immediate Regression | `scenarios/hf0025_escaped_defects.py` (`E02`, `E06`, `E07`, `E08`, `E09`, `E11`, `E12`) + upgraded `hf001`, `hf002`, `anp` | Verified live against staging with 3× independent runs (and 5× consecutive recovery cycles on intermittent defects) |
| **M4 — Phases 4 & 5 (P1)** | CX/A11y + Advanced NetEm | `scenarios/cx_notifications_a11y.py`, upgraded `core/netem_shaper.py`, `scenarios/advanced_netem_recovery.py` | Attributable impairment proof (measured RTT/loss/bw matches profile); zero orphan namespaces after forced abort; full banner/ARIA/mobile checks |
| **M5 — Phases 6 & 7 (P1)** | Multi-Party & Journeys 1–5 | `scenarios/multi_participant_recovery.py` (2/3/5/10 peers), `scenarios/customer_journeys.py` | All eligible `N×(N-1)` media paths verified per checkpoint; Journeys 1–5 capture intermediate states + final state |
| **M6 — Phases 8, 9, 10, 11 (P1/P2)** | Human Packs, Dashboard, Evidence, Release Gates & Soak | `docs/physical_device_packs/`, `core/build_verifier.py`, `core/release_gate.py`, `core/history_store.py`, upgraded `dashboard.py`/`index.html`/`report_builder.py`, 30m/60m soak | Reconciled 4-file output verified; Quick Smoke ≠ Full Regression; historical build diff works; human evidence import works; release gate returns `NOT READY` on any missing gate |

---

## 4. Affected & New Files Summary

- **New Core Modules:** `core/media_verifier.py`, `core/fault_injection.py`, `core/build_verifier.py`, `core/release_gate.py`, `core/history_store.py`
- **Modified Core Modules:** `core/browser_harness.py`, `core/netem_shaper.py`, `core/sfu_metrics.py`, `core/report_builder.py`, `core/config.py`
- **New Scenarios:** `scenarios/hf0025_escaped_defects.py`, `scenarios/cx_notifications_a11y.py`, `scenarios/advanced_netem_recovery.py`, `scenarios/multi_participant_recovery.py`, `scenarios/customer_journeys.py`
- **Modified Scenarios:** `scenarios/base.py`, `scenarios/hf001_two_party_audio.py`, `scenarios/hf002_video_recovery.py`, `scenarios/anp_network_profiles.py`, `scenarios/soak_test.py`, `scenarios/video_and_screenshare.py`, `scenarios/signaling_interactions.py`, `scenarios/network_resilience.py`, `scenarios/__init__.py`
- **New Tests & Docs:** `tests/negative_controls/*`, `docs/RTC_REQUIREMENTS_TRACEABILITY_MATRIX.md`, `docs/physical_device_packs/*`
- **Modified UI/CLI:** `dashboard.py`, `web/templates/index.html`, `cli.py`
- **Untouched:** `Konn3ct_different/`, `konn3ct_edge/` (strict read-only; no production edits).

---

## 5. Governance, Safety & Known Limitations

- **Branch & PR Workflow:** All implementation work will happen on a dedicated feature branch inside `load-tests` (e.g. `feat/rtc-qa-automation-upgrade`) — never pushing directly to `main` without review/approval.
- **No Production Touch:** All NetEm shaping stays inside isolated `qa_ns_*` Linux network namespaces; fault injection runs strictly against controlled staging rooms or local fixtures.
- **Do Not Weaken Thresholds or App Code:** Genuine defects discovered during testing will be logged as traceable defect reports, never silenced by modifying `konn3ct_edge` or loosening assertions.
- **Known Infrastructure Limitations:**
  - **10-browser scale on `157.245.37.48` (15 GiB RAM, 13 GiB free):** 2–5 headed/headless Chromium instances run comfortably; **10 simultaneous full Chromium tabs** with video decode/encode + Y4M capture will need resource benchmarking (may require headless-only or splitting across workers / `aiortc` companion viewers).
  - **Physical-device & Nigerian carrier coverage:** Cannot be certified by Playwright desktop emulation; will remain `PENDING HUMAN DEVICE TEST` until attributable human evidence is uploaded.
  - **Local workstation `403` on staging `/health`:** Preflight and live staging verification runs execute cleanly from `157.245.37.48`, where staging is reachable.
  - **Unverified deployed commit SHA:** Until `konn3ct_edge` exposes a read-only build identifier (or CI manifest URL is configured), `release_gate.py` will mark build identity `UNVERIFIED` and hold release readiness at `NOT READY`.
  - **SFU metrics authorization:** Requires `QA_EDGE_EXTERNAL_API_KEY` on the QA server; without it, SFU evidence is explicitly recorded as `MISSING_EVIDENCE` rather than silently skipped inside a `PASS`.

---

## 6. Decisions Needed to Proceed to Phase 2 & M2 (P0)

1. Provide the authoritative **`RTC-001` through `RTC-100`** test specification document so `RTC_REQUIREMENTS_TRACEABILITY_MATRIX.md` can be generated accurately.
2. Confirm Product definitions for:
   - Auto **Audio-Only** scope (incoming video only vs. outgoing camera + incoming video).
   - **Transcript-Only / Live Captions** outgoing mic behavior and approved wording.
   - Approved wording/ARIA requirements for **recovery / completion / Retry / Dismiss** (`E07`, `E09`).
3. Confirm whether Engineering can expose a read-only **deployed commit SHA / build ID** endpoint on staging (or supply a deploy manifest URL), and confirm approval to create the implementation branch (`feat/rtc-qa-automation-upgrade`) and start **M2 (Anti-False-Positive Core + Negative Controls) → M3 (`E02`/`E06`/`E07`/`E08`/`E09`/`E11`/`E12`)**.
