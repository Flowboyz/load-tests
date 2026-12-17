# Konn3ct Local Developer Testing Toolkit

A standalone, extensible local testing suite for Konn3ct developers — built to run **without touching `Konn3ct_different`**.

Combines two engines under one setup:
1. **Real-Browser WebRTC & AudioRenderer Diagnostics (Playwright Chromium)** — tests live `<audio data-participant-audio="true">` playback, `AudioRenderer.play()` isolation, `AudioContext.state`, Noise Suppression ON vs OFF, tab backgrounding, screen share layout remount, CDP offline drops, and `RTCPeerConnection.getStats()` root-cause separation (`RTC-FM-004` vs `RTC-FM-005` vs `SFU`).
2. **Headless Multi-Bot WebRTC Load Engine (`bots/py_guest.py`)** — spins up 1–100+ local bots with animated camera cards, continuous screen share, reactions with sender names, chat, and hand raises.

---

## 1. Quick Setup (1–2 Minutes)

### Windows (PowerShell)
```powershell
cd konn3ct_local_testing
.\setup.ps1
```

### macOS / Linux
```bash
cd konn3ct_local_testing
chmod +x setup.sh && ./setup.sh
```

---

## 2. Editable Target Environments

Defaults to your **local dev server** (`http://localhost:3000` frontend / `http://localhost:3001` signaling API). Developers can change targets in **any** of three ways:

1. **Web Dashboard UI:** Pick `Local Dev`, `Staging (178281stag)`, or `Custom Target URLs` and click **Save Settings** (persists to gitignored `config.local.json`).
2. **`.env` file:** Edit `KONN3CT_ENV`, `KONN3CT_FRONTEND_URL`, `KONN3CT_API_URL`, `QA_EDGE_EXTERNAL_API_KEY`.
3. **CLI flags:** `--env staging` or `--env custom --frontend-url http://localhost:3000 --api-url http://localhost:3001`.

> **Strict Staging Guard:** When `--env staging` is selected, `localhost` and `127.0.0.1` URLs are rejected — tests never silently fall back to localhost. Both frontend and `/health` must return **HTTP 200**.

---

## 3. Running Tests

### Option A: Local Web Dashboard (Recommended)
```powershell
.\.venv\Scripts\python.exe cli.py dashboard
# Open http://127.0.0.1:8090
```

### Option B: CLI
```powershell
# List all scenarios
.\.venv\Scripts\python.exe cli.py list

# Verify target returns HTTP 200 before testing
.\.venv\Scripts\python.exe cli.py health --env local

# Run HF001.1 two-party audio suite (quick smoke mode) against local dev
.\.venv\Scripts\python.exe cli.py run hf001_two_party_audio --env local --quick --headed

# Run HF001.1 full matrix against staging (178281stag)
.\.venv\Scripts\python.exe cli.py run hf001_two_party_audio --env staging

# Run Video & Screen Share, Signaling, Network Resilience, or Multi-Bot Load
.\.venv\Scripts\python.exe cli.py run video_and_screenshare --env local --quick
.\.venv\Scripts\python.exe cli.py run signaling_interactions --env local
.\.venv\Scripts\python.exe cli.py run network_resilience --env local --quick
.\.venv\Scripts\python.exe cli.py run local_bot_load --env local --bots 5 --duration 30
```

---

## 4. Adding Your Own Scenario

1. Copy [`scenarios/template_scenario.py`](scenarios/template_scenario.py) to `scenarios/my_feature_check.py`.
2. Give your subclass a unique `id`, `name`, `category`, and implement `run(...)`.
3. Register it in `SCENARIO_LIST` inside [`scenarios/__init__.py`](scenarios/__init__.py).
4. It immediately shows up in `cli.py list` and the Web Dashboard.

---

## 5. Privacy & Governance (`KV12-11` & `DEC-005`)

- All generated logs, JSON outputs, and Markdown reports in `reports/` automatically scrub emails, JWTs, `x-api-key`, cookies, TURN credentials, and non-local IPs.
- Physical hardware scenarios (HF001.1 Scenario 6: Bluetooth switch; Scenario 9: Physical Android/iOS autoplay) are never fabricated and are marked `PENDING HUMAN DEVICE TEST`.
- Reports record Developer Verification evidence (`DEC-005`) and do not substitute for Independent QA (`GOV-006`) or Product Acceptance (`GOV-004`).
