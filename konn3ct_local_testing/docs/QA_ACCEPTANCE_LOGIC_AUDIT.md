# QA Acceptance Logic Audit (`QA_ACCEPTANCE_LOGIC_AUDIT.md`)

Audit of all 16 registered test suites in `konn3ct_local_testing` (including `hf003_verification` and `harness_self_test`).

## Corrected Acceptance Defects
- **BOT-03 (`RTC-043`):** Changed from `audio_ok and scaled_ok` to `audio_ok and video_ok and scaled_ok`.
- **BOT-04 (`RTC-044`):** Changed from `audio_ok` to `audio_ok and (video_ok or banner_shown)`.
- **BOT-06 (`RTC-046`):** Changed from `audio_ok or banner_shown` to `audio_ok and (video_ok or policy_suppressed or banner_shown)`.
- **MP-06 (`RTC-080/081`) & J2 (`RTC-080/098`):** Now verify remote screen-share rendering before stopping or injecting outage.
- **Baseline Cascade (`QA-01` / `QA-16`):** Failed baselines no longer spawn 10 downstream `APP_DEFECT` failures; dependent checks emit `BLOCKED` (`BLOCKED_DEPENDENCY`) linked to `originating_defect_id`.
- **Failure Attribution (`QA-03`):** Bare `REMOTE_VIDEO_MISSING` no longer defaults blindly to `APP_DEFECT`. Camera click failures -> `TEST_HARNESS_ERROR`; dirty/unverified NetEm -> `NETWORK_SIMULATION_ERROR`; `mad=None` with visible `<video>` -> `INCONCLUSIVE`.

## Open Product Requirement Ambiguities (`BLOCKED_REQUIREMENT`)
- `CX-06` / `CX-07` (`RTC-055, 057, 059, 060`): Auto Audio-Only outgoing camera behavior & Transcript-Only wording.
- `HF003-R21` (`RTC-056`): Manual Audio-Only UI specification pending Product confirmation.

See also `docs/RTC_ACCEPTANCE_AUDIT_REPORT.md` from baseline `d2d600b`.
