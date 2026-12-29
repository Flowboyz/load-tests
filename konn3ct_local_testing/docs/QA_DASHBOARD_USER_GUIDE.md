# QA Dashboard User Guide (`QA_DASHBOARD_USER_GUIDE.md`)

1. **Select Target Environment & Room:** Choose `local`, `staging`, or `custom`. Enter an existing room slug or full URL (e.g., `testingg` or `https://meet.konn3ct.net/meeting/testingg`). Click **Check Room**, **Join Meeting**, or **Copy Link** (works over HTTP).
2. **Choose Execution Mode & Camera Fixture:** Pick from 9 execution modes (`Quick Smoke ≠ Full Regression`) and 7 camera profiles (`320x240` default for `b2df495` parity).
3. **Run Self-Test First:** Click **Run** on `QA Harness Self-Test` (`harness_self_test`) to certify controls and populate the Reliability Scorecard.
4. **Live Observation & Human Controls:** Use **Pause Between**, **Capture Evidence**, **Repeat**, **Copy Logs**, **Record Observation**, **Flag Incorrect PASS**, or **Flag Incorrect FAIL** (observations never overwrite machine evidence).
5. **Reports & Exports:** Click report links to preview/copy/download; use **Repro(.zip)** for the full CTO `QA-20` Engineering package, **DevOps** for the Level 3 escalation report, **NEOS** for dry-run/authorized NEOS submission, and **Excel / PDF / JSON** for multi-run comparisons.
