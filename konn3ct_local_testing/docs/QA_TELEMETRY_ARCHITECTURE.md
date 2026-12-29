# QA Telemetry Architecture (`QA_TELEMETRY_ARCHITECTURE.md`)

`core/telemetry_service.py` orchestrates 6 independent, non-blocking providers so optional unconfigured integrations never crash automated execution:

1. **Browser & WebRTC (`browser_stats`):** `RTCPeerConnection.getStats()`, `requestVideoFrameCallback`, canvas luma/MAD/RGB signature, Web Audio `AnalyserNode` RMS/FFT, DOM tile & avatar state.
2. **Mediasoup SFU API (`sfu_api` / `UNAVAILABLE`):** Queries `GET /api/external/v1/meetings/{roomId}/metrics` and `/metrics/history` via `QA_EDGE_EXTERNAL_API_KEY`.
3. **Kubernetes / DigitalOcean (`kubernetes_adapter` / `UNAVAILABLE`):** Read-only GET via `QA_K8S_METRICS_URL` & `QA_K8S_METRICS_TOKEN`. Zero cluster mutations, zero secret reads.
4. **Signaling & Redis Consistency (`browser_stats` / partial):** Reads 14 `QA-25` fields; marks unexposed fields `UNAVAILABLE`.
5. **Host Infrastructure (`local_host`):** CPU%, RAM, disk free GB, `/proc/net/dev` rx/tx errors/drops, cgroup v2 memory/throttling, Chromium process count/RSS, `netns` and `Xvfb` counts.
6. **Build Identity (`build_verifier`):** Probes API `/health`, `/version`, and frontend headers/meta tags to return `VERIFIED`, `PARTIALLY VERIFIED`, `UNVERIFIED`, `MISMATCH`, or `BUILD CHANGED`.
