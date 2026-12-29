# QA Telemetry & Integration API Contract (`QA_TELEMETRY_API_CONTRACT.md`)

## External Endpoints Consumed
- `GET {api_url}/health`, `GET {api_url}/version` — build identity (`commit_sha`, `build_id`, `frontend_build_id`, `backend_build_id`, `signaling_build_id`, `media_server_build_id`, `image_digest`).
- `GET {api_url}/api/external/v1/meetings/{roomId}/metrics` (Header: `x-api-key: $QA_EDGE_EXTERNAL_API_KEY`) — SFU producer/consumer/layer/bitrate stats.
- `GET {QA_K8S_METRICS_URL}` (Header: `Authorization: Bearer $QA_K8S_METRICS_TOKEN`) — read-only pod readiness, restarts, CPU/mem, UDP buffer errors.
- `POST {QA_NEOS_WEBHOOK_URL}` (active only when `QA_NEOS_MODE=live`, Header: `Idempotency-Key`) — evidence attachment; never grants approval.

## Portal REST API Endpoints (`dashboard.py`)
- `GET /api/telemetry/health`, `GET /api/build-info`, `GET /api/scorecard`
- `POST /api/room/check`, `GET/POST /api/runs/<id>/observations`
- `POST /api/runs/<id>/pause-toggle`, `POST /api/runs/<id>/capture-evidence`
- `GET /api/reports/<folder>/repro-package`, `GET /api/reports/<folder>/devops-escalation`
- `POST /api/history/compare-multi`, `GET /api/history/compare-export?runs=a,b&format=json|xlsx|pdf`
- `POST /api/compare/eng-vs-qa`, `GET/POST /api/regressions`, `POST /api/integrations/neos`
