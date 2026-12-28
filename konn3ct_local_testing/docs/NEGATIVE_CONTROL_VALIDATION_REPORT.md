# Negative-Control Validation Report (`NEGATIVE_CONTROL_VALIDATION_REPORT.md`)

- **Timestamp:** `2026-12-28T15:12:31`
- **Overall Status:** **PASS**
- **Production Safety Guard Verified:** `True`
- **Negative Controls Detected:** **8 / 8**
- **Positive Controls Passed:** **2 / 2**

## Control Matrix

| ID | Type | Injected Fault / Condition | Expected | Actual | Result |
|---|---|---|---|---|---|
| NC-01 | `negative_control` | Connected signaling, missing remote video | `FAIL (REMOTE_VIDEO_MISSING)` | `FAIL (REMOTE_VIDEO_MISSING)` | PASS |
| NC-02 | `negative_control` | Video packets & decoded frames increasing, rendered canvas frozen | `FAIL (FROZEN_VIDEO_DETECTED)` | `FAIL (FROZEN_VIDEO_DETECTED)` | PASS |
| NC-03 | `negative_control` | Moving mic indicator & RTP increasing, remote audio silent (0 RMS) | `FAIL (Silent Remote Audio)` | `FAIL (Silent Remote Audio (Packets Without Signal))` | PASS |
| NC-04 | `negative_control` | Sender transport connected, missing/closed audio producer | `FAIL (Sender Failure (RTC-FM-004))` | `FAIL (Sender Failure (RTC-FM-004))` | PASS |
| NC-05 | `negative_control` | UI claims 'Connection restored' while remote video is missing | `FAIL (MISLEADING_RECOVERY_INDICATOR)` | `FAIL (MISLEADING_RECOVERY_INDICATOR)` | PASS |
| NC-06 | `negative_control` | Sender Alpha tile renders wrong participant video source (Green vs Blue) | `FAIL (WRONG_PARTICIPANT_SOURCE)` | `FAIL (WRONG_PARTICIPANT_SOURCE)` | PASS |
| NC-07 | `negative_control` | Duplicate participant ID and duplicate self tile in DOM | `FAIL (DUPLICATE_PARTICIPANT_DETECTED)` | `FAIL (DUPLICATE_PARTICIPANT_DETECTED)` | PASS |
| NC-08 | `negative_control` | Missing commit SHA, skipped SFU metrics, missing screenshot | `FAIL / NOT READY (MISSING_MANDATORY_EVIDENCE)` | `FAIL / NOT READY (MISSING_MANDATORY_EVIDENCE)` | PASS |
| PC-01 | `positive_control` | None (healthy animated Blue video + 320 Hz audio) | `PASS (video PASS + audio PASS)` | `video=PASS(None), audio=PASS(Healthy (Verified Signal))` | PASS |
| PC-02 | `positive_control` | None (intentionally disabled camera & policy-authorized Audio-Only suppression) | `INTENTIONALLY_OFF + POLICY_SUPPRESSED (not false FAIL)` | `off=INTENTIONALLY_OFF, suppressed=POLICY_SUPPRESSED` | PASS |

---

> Executed locally in real headless Playwright Chromium against isolated synthetic MediaStream fixtures (zero production contact).
