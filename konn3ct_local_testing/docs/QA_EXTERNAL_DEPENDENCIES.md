# QA External Dependencies Register (`QA_EXTERNAL_DEPENDENCIES.md`)

| Dependency | Responsible Team | Status | Impact on QA Automation | Resolution Action |
|---|---|---|---|---|
| Staging external metrics credential (`QA_EDGE_EXTERNAL_API_KEY`) | DevOps | **OPEN** | SFU metrics report `UNAVAILABLE` (`skipped_no_api_key`) | Provision read-only staging key in server `.env`. |
| SFU metrics endpoint documentation | Backend Engineering | **OPEN** | Spatial layer/keyframe field mapping uses best-effort keys | Share canonical JSON schema. |
| Sanitised SFU API response sample | Backend Engineering | **OPEN** | Unverified schema contract tests | Provide sanitized sample JSON. |
| Kubernetes monitoring endpoint (`QA_K8S_METRICS_URL`) | DevOps | **OPEN** | K8s/UDP buffer telemetry reports `UNAVAILABLE` | Expose read-only metrics proxy. |
| Signaling pod ID / revision / epoch telemetry | Application Engineering | **OPEN** | `HF003-R26..R28` stay `BLOCKED_DEPENDENCY` | Expose read-only fields on `window.__KONN3CT_WEBRTC__` / API. |
| Normal & corrected application builds | Engineering / DevOps | **OPEN** | Blocks Matrix C & D comparison | Deploy isolated candidate build SHA. |
| Original Engineering test scripts & logs | Engineering | **OPEN** | `compare_engineering_vs_qa` returns `AWAITING_ENGINEERING_EVIDENCE` | Supply authorized Engineering scripts/JSON. |
| Approved RTC requirements (Audio-Only / Transcript copy) | CTO / Product / QA | **OPEN** | `RTC-055, 057, 059, 060`, `HF003-R21` remain `BLOCKED_REQUIREMENT` | Ratify exact UI/behavior contract. |
| Product UAT evidence | Product Management | **OPEN** | UAT defect traceability partial | Attach UAT defect tickets into `/api/regressions`. |
| NEOS integration endpoint & token | NEOS Engineering | **OPEN** | Runs in `dry_run` mode with local audit log | Authorize test NEOS webhook before `QA_NEOS_MODE=live`. |
| HTTPS TLS termination for port 2004 | DevOps | **OPEN** | Portal runs on HTTP (clipboard fallback active) | Put nginx/Caddy TLS proxy + set `DASHBOARD_HTTPS_BEHIND_PROXY=true`. |
