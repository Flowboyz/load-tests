# QA Escaped-Defect Regression Register (`QA_ESCAPED_DEFECT_REGISTER.md`)

Managed dynamically by `core/regression_register.py` (`reports/escaped_defect_register.json`, exposed at `GET/POST /api/regressions` and displayed in the dashboard).

Pre-seeded defects:
- **HOTFIX-001:** `DEF-HF001-01` (remote audio silent after reconnect/mute despite RTP) -> `hf001_two_party_audio / BOT-09 / BOT-11`
- **HOTFIX-002:** `DEF-HF002-E02` (black/frozen video), `DEF-HF002-E06` (5/10/15s outage failure vs >=20s recovery), `DEF-HF002-E07` (misleading Connected indicator), `DEF-HF002-E08` (banner oscillation), `DEF-HF002-E09` (Dismiss a11y/reset/Restore Video), `DEF-HF002-E11` (repeated interruptions), `DEF-HF002-E12` (post-recovery controls)
- **HOTFIX-003:** `DEF-HF003-01` (grey avatar w/ camera-off icon while inbound video RTP packets arrive)

Every run automatically matches failed/flaky check IDs against `match_check_ids`, increments `failure_recurrence_count`, appends verification history, and flags `VERIFIED_FIXED` items as `REGRESSED`.
