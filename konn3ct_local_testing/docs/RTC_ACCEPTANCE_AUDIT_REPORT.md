# RTC-001..100 Automated Acceptance Conditions Audit (`QA-05`)

**Date:** 29 December 2026  
**Scope:** `konn3ct_local_testing` automated QA Bot Tester (all 15 suites mapped to `RTC-001..100`)  
**Trigger:** HF003.1 CTO Technical Assessment & Consolidated Root-Cause Review

## 1. Summary of Defects Found & Remediated

| Audit ID | Affected Suite / Module | Defect / Risk Identified | Risk Type | Fix Implemented |
|---|---|---|---|---|
| **AUD-01** | `anp_network_profiles.py` (`BOT-03`, `RTC-043`) | Passed whenever `audio_ok and scaled_ok` without checking `video_ok` — allowed `BOT-03` to report **PASS** with `Video=FAIL(80x60, mad=None)`. | False Positive | Extracted pure `evaluate_anp_profile_verdict()`: `BOT-03` now requires `audio_ok and video_ok and scaled_ok`. Covered by `PC-03`. |
| **AUD-02** | `anp_network_profiles.py` (`BOT-06`, `RTC-046`) | Used `audio_ok or bool(notice.get("hasBanner"))` — could report **PASS** even when audio was completely dead if banner appeared. | False Positive | Fixed to `audio_ok and (video_ok or policy_suppressed or banner_shown)`. Covered by `PC-03`. |
| **AUD-03** | `anp_network_profiles.py` (`BOT-04`, `RTC-044`) | Checked `audio_ok` only without verifying video remained visible or banner explained fallback. | Incomplete Check | Fixed to `audio_ok and (video_ok or banner_shown)`. |
| **AUD-04** | All browser suites (`video_and_screenshare`, `anp_network_profiles`, `advanced_netem_recovery`, `network_resilience`, `hf002_video_recovery`, `hf0025_escaped_defects`, `multi_participant_recovery`, `customer_journeys`, `cx_notifications_a11y`, `soak_test`) | Blindly waited `sleep(2.5–3.0)` after `set_camera(True)` with no verified healthy baseline gate. A single initial camera race cascaded into 10 downstream failures (Run 1 `4/14` vs Run 2 `12/14`). | Cascading State | Added mandatory `establish_healthy_baseline()` gate (`QA-01`) checking clean link + moving remote video + audio signal before impairments; failing baseline preserves itself as an independent defect with sender+receiver screenshots and marks dependent checks `BLOCKED` (`BLOCKED_DEPENDENCY`). |
| **AUD-05** | `scenarios/base.py`, `core/release_gate.py` | Defaulted nearly every non-PASS check to `APP_DEFECT` — even missing camera clicks, dirty NetEm links, or `mad=None` pixel probe gaps. | Misattribution | Implemented CTO `QA-03` taxonomy (`NONE`, `APP_DEFECT`, `TEST_HARNESS_ERROR`, `INFRASTRUCTURE_ERROR`, `NETWORK_SIMULATION_ERROR`, `FLAKY`, `INCONCLUSIVE`, `BLOCKED_REQUIREMENT`, `BLOCKED_DEPENDENCY`, `PENDING_HUMAN`) with pure evidence classifier `classify_media_failure()`. |
| **AUD-06** | `core/browser_harness.py`, `core/media_verifier.py` | `REMOTE_VIDEO_MISSING, mad=None, rgb=None` lacked sender camera state, producer state, simulcast layers, decoded/dropped frame deltas, consumer state, avatar detection, and WebRTC media RTT. | Diagnostic Blindspot | Implemented full `QA-02` sender / media-server / receiver / network diagnostic object (`build_attribution_diagnostics()`) attached to every check in `results.json` and compact one-line summary in `report.md`. |
| **AUD-07** | `core/netem_shaper.py` (`BOT-01..06`, `ADV-*`) | Used `ping -c 4` (quantizing 8% packet loss to `0%` or `25%`), did not capture `tc qdisc show`, and did not verify clean link before/after independent tests. | Measurement Precision | Upgraded `measure_link_probe(count=12, interval_s=0.2)` with RTT/mdev/loss + `tc_snapshot`, and added `verify_clean_link()` called before & after independent tests (`QA-07`, `QA-08`). |
| **AUD-08** | `multi_participant_recovery.py` (`MP-06`, `RTC-080/081`) | Only checked `start_screen_share()` button click returned `True`, never verifying remote screen-share rendering or post-stop camera restoration. | False Positive | Now verifies remote screen-share video rendering, stop, post-stop camera moving video recovery, and roster uniqueness. |
| **AUD-09** | `customer_journeys.py` (`J2`, `RTC-080/098`) | Started outage immediately after `start_screen_share()` without verifying remote screen-share rendering first. | Incomplete Check | Now asserts remote screen-share rendering before injecting the outage. |
| **AUD-10** | `hf0025_escaped_defects.py` | Multi-repetition runs (`repetitions > 1`) did not automatically flag `PASS` ↔ `FAIL` flips as `FLAKY`. | Repeatability Gap | Added `aggregate_repetition_flakiness()` emitting canonical `FLAKY-SUMMARY` (`status=FLAKY`, `failure_class=FLAKY`). |
| **AUD-11** | `dashboard.py`, `core/resource_monitor.py`, `core/report_builder.py` | No host CPU/RAM/Chromium/netns/Xvfb snapshot per run; no QA repo SHA/browser version traceability; concurrent browser/NetEm runs could collide; top-level manifest lacked `build_sha`/`build_verified`/`canonical_status`. | Infrastructure & Traceability | Added `core/resource_monitor.py` (`QA-09`, `QA-12`), HTTP 409 guard preventing concurrent browser/NetEm runs, and normalized manifest fields in `execution_manifest.json` + `report.md`. |
| **AUD-12** | `tests/negative_controls/test_negative_controls.py`, `scenarios/harness_self_test.py` | Negative controls lacked explicit black-video, unavailable-camera (`TEST_HARNESS_ERROR`), unverified-NetEm (`NETWORK_SIMULATION_ERROR`), `mad=None` (`INCONCLUSIVE`), and `BOT-03` regression checks; not runnable from the dashboard. | Self-Test Gap | Added `NC-09..NC-12`, `PC-03`, and registered one-click `harness_self_test` suite with Linux NetEm apply→probe→restore self-check (`QA-10`). |

## 2. Suite-by-Suite Execution Scope & Coverage

| Suite ID | Primary RTC IDs | Execution Scope | Baseline Gate | Anti-FP Video/Audio | Failure Attribution |
|---|---|---|---|---|---|
| `harness_self_test` | Tooling (`QA-10`) | `independent` | Fixture | `NC-01..12` + `PC-01..03` | `TEST_HARNESS_ERROR` / `NETWORK_SIMULATION_ERROR` |
| `video_and_screenshare` | `RTC-001, 016, 079` | `independent` | `VID-01` | Yes (rVFC/MAD/RGB/FFT) | Full 30-field |
| `anp_network_profiles` | `RTC-041..046, 059, 062, 064, 066, 067` | `independent` (`BOT-08` `stateful`) | `ANP-BASELINE` | Yes + Fixed `BOT-03/04/06` | Full 30-field + 12-ping + `tc` |
| `advanced_netem_recovery` | `RTC-026..034, 047..054, 063, 093, 094` | `independent` (`ADV-REP-LONG` `stateful`) | `ADV-BASELINE` | Yes | Full 30-field + 12-ping + `tc` |
| `network_resilience` | `RTC-026..032` | `independent` | `NET-BASELINE` | Yes | Full 30-field + clean-link verify |
| `hf002_video_recovery` | `RTC-001, 002, 004, 007, 008, 016..021, 026..033, 048, 074, 079, 092` | `independent` (`HF002-14` `stateful`) | `HF002-01` | Yes (`HF002-07` human) | Full 30-field |
| `hf0025_escaped_defects` | `RTC-008, 016..019, 027, 029, 033, 034, 038..040, 053, 061..068, 082..085, 092` | `independent` (`E11` `stateful`) | `E25-BASELINE` | Yes + Flaky aggregation | Full 30-field |
| `hf001_two_party_audio` | `RTC-001, 006..012, 026..031, 072..074, 079, 082..084` | `independent` | Per-pass `S1` | Yes (`S6/S9` human) | Full 30-field |
| `multi_participant_recovery` | `RTC-001, 003, 004, 024, 025, 035..037, 080, 081` | `independent` | `MP-01` | Yes + Fixed `MP-06` | Full 30-field |
| `customer_journeys` | `RTC-066, 074, 080, 097..100` | `stateful` | `JRN-BASELINE` | Yes + Fixed `J2` | Full 30-field |
| `cx_notifications_a11y` | `RTC-053, 055..068` | `independent` (`CX-08` `stateful`) | `CX-BASELINE` | Yes (`CX-06/07` `BLOCKED_REQUIREMENT`) | Full 30-field |
| `soak_test` | `RTC-089..091, 096` | `stateful` | `BOT-12-BASELINE` | Yes + Heap/DOM/Host | Full 30-field + Host snapshot |
| `signaling_interactions` | `RTC-004, 005, 083..085` | `independent` | Room join | Emoji delta + hand badge + roster | Roster integrity |
| `physical_device_tracker` | `RTC-006, 011..015, 020..022, 068..078, 099` | `manual` | N/A | Human evidence required | `PENDING_HUMAN` |
| `local_bot_load` | Load only (non-functional) | `independent` | Preflight | Signaling/WebRTC load | Load stats |

## 3. Remaining Known Product / External Limitations

- **`CX-06` / `CX-07` (`RTC-055, 057, 059, 060`):** Auto audio-only scope (incoming vs outgoing camera) and transcript-only wording remain `BLOCKED_REQUIREMENT` pending Product ratification.
- **Physical device & carrier tests (`RTC-006, 011, 012, 020..022, 069..078`):** Remain `PENDING HUMAN DEVICE TEST` until attributable device evidence is submitted.
- **Media-server internal state:** Client-side mediasoup producer/consumer metadata and `getStats()` are now captured automatically; deeper SFU kernel/socket counters require authorized SFU API credentials (`QA_EDGE_EXTERNAL_API_KEY`).
