# QA Installation and Deployment (`QA_INSTALLATION_AND_DEPLOYMENT.md`)

## Local Development
```powershell
cd konn3ct_local_testing
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe dashboard.py
```

## Optional Environment Variables (`.env`, gitignored)
- `DASHBOARD_AUTH_ENABLED=true`, `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD`, `DASHBOARD_USERS_JSON`, `DASHBOARD_SECRET_KEY`
- `DASHBOARD_HTTPS_BEHIND_PROXY=true`, `DASHBOARD_SESSION_HOURS=8`
- `QA_EDGE_EXTERNAL_API_KEY` (server-only SFU metrics key)
- `QA_K8S_METRICS_URL`, `QA_K8S_METRICS_TOKEN` (read-only DevOps monitoring proxy)
- `QA_NEOS_MODE=dry_run|live`, `QA_NEOS_WEBHOOK_URL`, `QA_NEOS_API_TOKEN`

## Isolated Branch Deployment Rule
This upgrade resides on branch `feat/qa-p2-21-p2-22-upgrade`. Do **not** replace `main` on `157.245.37.48:2004` until CTO comparative clearance is granted.
