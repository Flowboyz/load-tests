# Engineering vs QA Comparison Guide (`QA_ENGINEERING_COMPARISON.md`)

Use `POST /api/compare/eng-vs-qa` or `core/run_comparator.py::compare_engineering_vs_qa(qa_run_id, eng_payload)` to compare an authorized Engineering run against a QA Bot Tester run without manufacturing missing Engineering evidence.

When `eng_payload` is empty, the comparator explicitly returns `status: "AWAITING_ENGINEERING_EVIDENCE"`. When supplied, it compares:
- `application_version`, `qa_automation_version`, `browser_version`, `camera_source`, `network_mode`, `execution_mode`.
- Per-test verdicts (`PASS` vs `FAIL`) flagging acceptance-logic mismatches (e.g., transport RTP checks vs customer-visible pixel checks).

## Reference Comparison Matrix (`b2df4954c375c0dd663e41c765049fe115359fb0`)
| Cell | Application | QA Automation | Status |
|---|---|---|---|
| A | `b2df495` (Original) | `qa-baseline-bef8467` | Existing reports archived on `157.245.37.48` |
| B | `b2df495` (Original) | `feat/qa-p2-21-p2-22-upgrade` | Ready after CTO review |
| C | Corrected build | `qa-baseline-bef8467` | Awaits Engineering build |
| D | Corrected build | `feat/qa-p2-21-p2-22-upgrade` | Awaits Engineering build |
