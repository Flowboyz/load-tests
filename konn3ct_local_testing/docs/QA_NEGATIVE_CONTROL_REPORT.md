# Negative-Control Validation Report (`NEGATIVE_CONTROL_VALIDATION_REPORT.md`)

- **Timestamp:** `2026-12-29T11:44:16`
- **Overall Status:** **PASS**
- **Production Safety Guard Verified:** `True`
- **Negative Controls Detected:** **14 / 14**
- **Positive Controls Passed:** **6 / 6**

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
| NC-09 | `negative_control` | Deliberately black video frames rendered while packets arrive | `FAIL / APP_DEFECT (BLACK_SCREEN_DETECTED)` | `FAIL / APP_DEFECT (BLACK_SCREEN_DETECTED)` | PASS |
| NC-10 | `negative_control` | Unavailable test camera / click failed on sender | `FAIL / TEST_HARNESS_ERROR` | `FAIL / TEST_HARNESS_ERROR` | PASS |
| NC-11 | `negative_control` | Requested NetEm profile did not take effect (unverified probe) | `FAIL / NETWORK_SIMULATION_ERROR` | `FAIL / NETWORK_SIMULATION_ERROR` | PASS |
| NC-12 | `negative_control` | Visible <video> element attached but pixel motion measurement unavailable (mad=None) | `INCONCLUSIVE / INCONCLUSIVE` | `INCONCLUSIVE / INCONCLUSIVE` | PASS |
| PC-03 | `positive_control` | Regression guard: BOT-03 rejects Video=FAIL, BOT-06 rejects dead audio, failed baseline emits BLOCKED_DEPENDENCY | `b3_bad=False, b3_good=True, b6_dead_audio=False, blocked=BLOCKED_DEPENDENCY` | `b3_bad=False, b3_good=True, b6_dead_audio=False, blk=BLOCKED/BLOCKED_DEPENDENCY` | PASS |
| NC-13 | `negative_control` | Live moving video rendered while UI camera indicator shows OFF | `Participant-state inconsistency` | `Participant-state inconsistency` | PASS |
| NC-14 | `negative_control` | Simulated Chromium process crash | `FAIL / INFRASTRUCTURE_ERROR` | `FAIL / INFRASTRUCTURE_ERROR` | PASS |
| PC-04 | `positive_control` | None (intentional camera-off correctly represented) | `INTENTIONALLY_OFF` | `INTENTIONALLY_OFF` | PASS |
| PC-05 | `positive_control` | None (intentional microphone mute preserving privacy) | `INTENTIONALLY_MUTED` | `INTENTIONALLY_MUTED` | PASS |
| PC-06 | `positive_control` | None (valid Audio-Only fallback: audio verified + video policy-suppressed + banner shown) | `True` | `True` | PASS |

---

> Executed locally in real headless Playwright Chromium against isolated synthetic MediaStream fixtures (zero production contact).
