# QA Rollback Runbook (`QA_ROLLBACK_RUNBOOK.md`)

Baseline tags preserved in Git:
- `qa-baseline-bef8467` — pre-QA-01..12 portal (with Copy/Download buttons)
- `qa-baseline-d2d600b` — QA-01..12 foundation currently deployed on `157.245.37.48:2004`

## Rollback Steps (Server `157.245.37.48`)
```bash
cd /root/load-tests
git checkout qa-baseline-d2d600b   # or main
systemctl restart konn3ct-qa-portal
systemctl is-active konn3ct-qa-portal
# Verify zero leaked Linux netns / Xvfb processes
ip netns list
pgrep -fc Xvfb || true
```

## Verify Rollback Health
1. Confirm `GET /` redirects to `/login` (when auth enabled) and returns `200` after login.
2. Confirm historical reports under `konn3ct_local_testing/reports/` remain intact (never deleted by Git checkout).
3. Confirm `konn3ct-qa-portal` stays `active` in `systemctl status konn3ct-qa-portal`.
