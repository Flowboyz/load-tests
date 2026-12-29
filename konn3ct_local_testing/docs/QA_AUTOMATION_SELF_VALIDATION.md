# QA Automation Self-Validation Guide (`QA_AUTOMATION_SELF_VALIDATION.md`)

Run the automated self-validation suite whenever verification logic changes:

```bash
python -m tests.negative_controls.test_negative_controls
python -m unittest tests/test_upgrade_suite.py -v
```

Or click **Run** on **`QA Harness Self-Test (Positive & Negative Controls)`** (`harness_self_test`) in the dashboard.

## Controls Verified (`NC-01..NC-14` + `PC-01..PC-06`)
- `NC-01..08`: Missing video, frozen video, silent audio w/ packets, closed audio producer, misleading recovery wording, wrong participant video source, duplicate participants, missing mandatory evidence.
- `NC-09..14`: Black video, unavailable camera (`TEST_HARNESS_ERROR`), unverified NetEm (`NETWORK_SIMULATION_ERROR`), `mad=None` (`INCONCLUSIVE`), live video w/ camera-off indicator (`Participant-state inconsistency`), simulated browser crash (`INFRASTRUCTURE_ERROR`).
- `PC-01..06`: Healthy animated Blue + 320 Hz audio, intentional off / policy-suppressed, BOT-03/06 & `BLOCKED_DEPENDENCY` regression guard, intentional camera-off, intentional mic mute, valid Audio-Only fallback.
- Production safety guard (`assert_non_production_target`) blocks `*.konn3ct.com` commercial production hosts.
- Scorecard persisted to `reports/reliability_scorecard.json`.
