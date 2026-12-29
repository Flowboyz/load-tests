# QA Security and Access Management (`QA_SECURITY_AND_ACCESS.md`)

Implemented in `core/security.py` (`QA-29`) and wired into `dashboard.py`.

## Role-Based Access Matrix
| Role | Permissions |
|---|---|
| `CEO` | `view`, `export` |
| `CTO` | `view`, `run`, `stop`, `configure`, `submit_human`, `export`, `submit_neos`, `observe` |
| `PMO` | `view`, `export`, `observe`, `submit_human` |
| `Engineering` | `view`, `run`, `stop`, `export`, `observe` |
| `Independent QA` | `view`, `run`, `stop`, `configure`, `submit_human`, `export`, `submit_neos`, `observe` |
| `Product` | `view`, `run`, `submit_human`, `export`, `observe` |
| `DevOps` | `view`, `run`, `configure`, `export`, `observe` |
| `Observer` | `view`, `observe` |

## Controls & Operational Guidance
- Set `DASHBOARD_AUTH_ENABLED=true`, `DASHBOARD_SECRET_KEY=<random>`, and optional `DASHBOARD_USERS_JSON` (mapping username -> `{"password": "...", "role": "..."}`).
- Default `DASHBOARD_USERNAME` (`admin`) maps to `CTO`.
- Sessions expire after `DASHBOARD_SESSION_HOURS` (default `8`).
- Put TLS proxy (nginx/Caddy) in front of port `2004` and set `DASHBOARD_HTTPS_BEHIND_PROXY=true` to enable `Secure`, `HttpOnly`, and `SameSite=Lax` cookies.
- All logins, permission denials, human observations, pause toggles, and NEOS submissions append to `reports/audit_log.jsonl`.
- Secrets/tokens are redacted via `core/redactor.py` and never returned to frontend JS or `.zip` packages.
