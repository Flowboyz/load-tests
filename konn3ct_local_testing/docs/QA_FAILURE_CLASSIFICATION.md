# QA Failure Classification & Root-Cause Taxonomy (`QA_FAILURE_CLASSIFICATION.md`)

Implemented in `core/release_gate.py` (`QA-03`) and `core/root_cause.py` (`QA-14`).

| Classification | Meaning | Blocks Release Readiness? |
|---|---|---|
| `PASS` | All mandatory expectations satisfied | No |
| `APP_DEFECT` | Application malfunction supported by evidence | **Yes** |
| `TEST_HARNESS_ERROR` | Automation malfunction (e.g., camera toggle failed) | **Yes** |
| `INFRASTRUCTURE_ERROR` | Testing/app host exhaustion or browser crash | **Yes** |
| `NETWORK_SIMULATION_ERROR` | NetEm rule not applied/restored or dirty baseline | **Yes** |
| `FLAKY` | Inconsistent outcomes across repetitions | **Yes** |
| `INCONCLUSIVE` | Insufficient evidence (e.g., visible `<video>`, `mad=None`) | **Yes** |
| `BLOCKED_REQUIREMENT` | Expected behavior requires Product clarification | **Yes** |
| `BLOCKED_DEPENDENCY` | Mandatory prerequisite unavailable / failed baseline | **Yes** |
| `PENDING_HUMAN_TEST` | Physical device or human verification required | **Yes** |
| `NOT_APPLICABLE` | Documented exclusion from approved scope | No |

Each check records `verdict`, `failure_class`, `suspected_component`, `confidence`, `evidence_completeness`, `recommended_owner`, `originating_defect_id`, `is_dependent_failure`, and `root_cause` (`conclusive: false`).
