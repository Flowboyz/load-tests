# Konn3ct QA Automation Gap Analysis (`QA_AUTOMATION_GAP_ANALYSIS.md`)

> **Phase:** Phase 1 — Repository & Framework Audit  
> **Scope Audited:** `konn3ct_local_testing` (commit `d486670`, deployed on `http://157.245.37.48:2004`) plus read-only inspection of `konn3ct_edge` docs/frontend/health route for governing mode definitions and build metadata.  
> **Governance Status:** **READ-ONLY AUDIT COMPLETE — NO CODE OR PRODUCTION MODIFICATIONS MADE.**

---

## 1. Executive Summary

The existing `konn3ct_local_testing` toolkit provides a working foundation (Playwright Chromium harness, Linux `ip netns` + `tc netem` WebRTC shaping with `Xvfb` headed live preview, `KV12-11` redaction, Flask QA portal with auth, and basic Markdown/JSON reports). However, it suffers from **systematic false-positive PASS risks**, **packet-only media checks**, **unidirectional 2-party visibility**, **missing CX/notification/accessibility assertions**, **unverified build identity**, and **weak release-gate enforcement**.

These exact blind spots explain how HOTFIX-002 automated checks reported `PASS` while UAT subsequently uncovered defects across black-screen recovery (`E02`), network interruption recovery (`E06`), recovery wording/indicators (`E07`), banner stability (`E08`), dismiss/accessibility (`E09`), repeated interruptions (`E11`), and post-recovery core meeting regression (`E12`).

---

## 2. Inventory of Audited Components

| Component | Path | Current Role | Audit Verdict |
|---|---|---|---|
| **HF001.1 Two-Party Audio** | `scenarios/hf001_two_party_audio.py` | NS ON/OFF audio checks, UI churn `AudioRenderer` check, tab BG, screen share, CDP drops | **High FP Risk** — uses CDP drops (not `linux_netem`), no audible signal verification, top-level status mapped to `passed` despite pending human tests |
| **BOT-01..08 / ANP Suite** | `scenarios/anp_network_profiles.py` | ANP-01..06 sweeps, BOT-05 (5/10/15/20s outages), BOT-07 Audio-Only notice, BOT-08 Dismiss/Reset/Restore | **Medium-High FP Risk** — BOT-03/04/06 do not verify video scaling/suppression; BOT-07 `WARN` ignored; no `E07`/`E09` wording/a11y checks; no oscillation test |
| **HF002.4 + BOT-09..11** | `scenarios/hf002_video_recovery.py` | 14 video recovery rows, mute/unmute, 3rd peer join/leave, PLI cap | **Critical FP Risk** — 30s blackout uses `or`; tab resume & BOT-10 check packets only; #14 checks PLI count without verifying media recovery; static bot names |
| **BOT-12 Soak** | `scenarios/soak_test.py` | 2-party sustained media check (default 15m, quick 2m) | **High FP Risk** — packet-only video check; no `use_netem`; `duplicateIds` always `0` on staging; no CPU/mem/FD monitoring; static bot names |
| **Video & Screen Share** | `scenarios/video_and_screenshare.py` | Camera RTP delta + screen share button click | **Critical FP Risk** — `WARN` treated as `PASS`; never verifies remote screen share video track, decoded frames, or pixels; `stop` failure ignored |
| **Signaling Interactions** | `scenarios/signaling_interactions.py` | Chat round-trip + reaction click | **High FP Risk** — reaction check matches `"Interaction"` (always present in tile name); `WARN` treated as `PASS`; hand-raise not asserted on receiver |
| **Network Resilience** | `scenarios/network_resilience.py` | 5s/15s offline drop audio check | **High FP Risk** — omits `use_netem=True` (CDP-only, does not drop WebRTC UDP); no video/UI/roster assertions |
| **Local Bot Load** | `scenarios/local_bot_load.py` | Wraps `bots/py_guest.py` (`aiortc`) | **Medium Risk** — checks join count and event statuses only; no receiver-side rendered media verification |
| **Browser Harness** | `core/browser_harness.py` | Playwright lifecycle, `Xvfb`, preview capture, telemetry, fault classifier, DOM helpers | **Major Gaps** — identical fake camera/mic across all bots; no `requestVideoFrameCallback`, no canvas pixel checks, no Web Audio FFT energy check |
| **Shared Telemetry Helpers** | `scenarios/base.py` | `measure_audio_window`, `measure_media_window` | **Critical Bug** — `_max_video_current_time()` inspects *all* `<video>` tags including local self-preview |
| **Linux NetEm Shaper** | `core/netem_shaper.py` | `ip netns` + `tc netem` + `iptables` blackout + CDP fallback | **Medium Gaps** — symmetric loss/delay/jitter only (only rate is split); no ramps/oscillation; no attributable verification probe; no `atexit`/`SIGTERM` cleanup |
| **SFU Metrics Client** | `core/sfu_metrics.py` | Queries `/api/external/v1/meetings/<room>/metrics` & `/history` | **Gap** — silently returns `skipped_no_api_key` when unset; missing SFU evidence does not block unconditional `PASS` |
| **Report Builder** | `core/report_builder.py` | Generates `report.md` and `results.json` with `KV12-11` redaction | **Major Gaps** — no `execution_manifest.json` or `coverage_matrix.json`; no MD/JSON reconciliation; unverified `commit_sha` copied from input; missing screenshots/timestamps per assertion |
| **Config & Presets** | `core/config.py` | `.env` → `config.local.json` → runtime overrides | **Gap** — `commit_sha` is manual text; `timeout_ms` default 45s; staging guard works (`https://`, non-loopback) |
| **QA Dashboard & CLI** | `dashboard.py`, `web/templates/index.html`, `cli.py` | Flask portal (auth, live preview, run queue, report table) + CLI | **Major Gaps** — `quick_mode` checked by default yet indistinguishable from Full Regression `PASS`; `"PASS (... PENDING...)"` marked green `passed`; in-memory run history lost on restart; no build comparison |

---

## 3. Detailed Audit Findings Across All 10 Required Categories

### 3.1 Tests That Report PASS Despite Incomplete Media Recovery
1. **`scenarios/hf002_video_recovery.py` — 30-second blackout:** Line 101 passes on `(m5["rx_video_delta"] > 0 or m5["frames_decoded_delta"] > 0)`. Video packets arriving with a frozen/black decoder (`frames_decoded_delta == 0`) still pass.
2. **`scenarios/hf002_video_recovery.py` — Tab/app resume & BOT-10:** Line 119 checks `rx_video_delta > 0 and rx_audio_delta > 0` without checking decoded frames, rendered frames, or audio playback health. Line 160 (`BOT-10`) checks only `frames_decoded_delta > 0 and rx_audio_delta > 0` without checking `classify_audio_fault` or rendered frames.
3. **`scenarios/hf002_video_recovery.py` — Repeated recovery (#14):** Lines 167–178 run four 2s drops and check only `pli_req_count <= 8 and inbound_pli < 30`. **It never verifies that video or audio actually recovered after the repeated drops.**
4. **`scenarios/anp_network_profiles.py` — `BOT-03`, `BOT-04`, `BOT-06`:** Lines 108–112 pass solely on `audio_ok` (plus `rx_audio_delta > 0` for BOT-03). `BOT-03` does not verify video actually scaled down; `BOT-04` does not verify audio priority/video reduction; `BOT-06` does not verify video suppression actually occurred.
5. **`scenarios/video_and_screenshare.py`:** Line 88 marks Screen Share `PASS` purely on `started` (button clicked) without checking `stopped`, remote screen-share track arrival, decoded frames, or rendered pixels. Line 74 marks missing camera RTP as `WARN`, which line 94 ignores when returning overall `PASS`.
6. **`scenarios/signaling_interactions.py`:** Line 77 verifies reaction visibility via `p2.page.locator("text=Interaction").count() > 0` — which always matches the sender's own participant tile name (`"Interaction Alice"`) even if no reaction ever arrived. Line 80 returns `WARN`, which line 89 ignores (`PASS`).

### 3.2 Tests That Only Verify Signaling or RTP Packet Counts
- **Audio:** `classify_audio_fault()` in `core/browser_harness.py:122-161` checks RTP packet deltas, `<audio>` `paused`/`muted`/`srcObject`, `AudioContext.state`, and play errors. It **never** measures actual decoded audio signal energy (e.g., Web Audio `AnalyserNode` RMS/FFT frequency matching against an identifiable synthetic tone). Silence or wrong-source audio with increasing RTP packets passes.
- **Video:** `collect_telemetry()` reads `framesDecoded`, `frameWidth`, `frameHeight`, and `<video>.currentTime`. It **never** uses `requestVideoFrameCallback` to prove rendered compositor frames, **never** samples canvas pixels for black-screen or frozen-frame detection, and **never** uses distinguishable per-participant synthetic video sources to detect wrong-participant, wrong-camera, or stale-stream rendering.
- **False Self-Preview Video Time (`scenarios/base.py:34-37`):** `_max_video_current_time()` takes `max(currentTime)` across **all** `<video>` elements with `srcObject` or `videoWidth > 0`, including the receiver's own **local camera preview**. A receiver whose remote video is completely frozen/black still reports positive `video_time_delta` when its own camera is on!

### 3.3 Missing Sender & Receiver Mutual Perspectives
- `HF001.1`, `ANP`, `HF002.4`, `BOT-12`, and `NetworkResilience` evaluate `sender -> receiver` only (one direction, one receiver). They do not verify bidirectional media (`receiver -> sender` audio/video), nor do they associate each remote `<video>` / `<audio>` DOM element with the exact expected remote participant identity and track ID.
- In multi-participant meetings, there is zero logic ensuring one healthy receiver does not mask another failing receiver.

### 3.4 Missing Notification, CX & Accessibility Assertions
- **No `E07` (Recovery wording & indicators):** Zero checks for accurate connection recovery text, recovery completion indicators, camera/mic UI icon honesty (vs actual RTP/track state), or Audio-Only / Transcript-Only accuracy (`isAudioOnlyMode` vs actual paused incoming/outgoing tracks).
- **No `E08` (Banner stability / oscillation):** `BOT-07` checks only a single `Strong -> ANP-06` snapshot. Zero tests cover rapid network fluctuations, hysteresis/flap suppression, or repeated banner transitions.
- **No `E09` (Dismiss & accessibility):** Zero assertions for keyboard reachability (`Tab`/`Enter`/`Space`/`Escape`), focus visibility, ARIA roles/labels (`role="alert"`, `aria-label`), contrast, minimum touch target size, compact mobile viewport (`360×640` / `390×844`), 200% font/zoom text wrapping, or portrait/landscape rotation.
- **No Retry Connection functional test:** `click_retry_connection()` exists in `core/browser_harness.py:490`, but no scenario deliberately triggers the Retry Connection UI and verifies end-to-end recovery after clicking it.
- **Transcript-Only (`Live Captions Mode`) completely untested:** Zero scenarios enter/exit Transcript-Only mode or validate whether audio is paused/restored accurately.

### 3.5 Missing Multi-Participant & Physical-Device Coverage
- Maximum browser participant count in any scenario is **2** (plus 1 transient peer without media checks in `BOT-10`). Zero automated coverage exists for **3, 5, or 10 browser participants** with distinct audio/video identities, simultaneous heterogeneous ANP profiles, sender-vs-receiver disconnect isolation, camera switch during recovery, or screen share during recovery.
- `HF001.1` rows 6 & 9 and `HF002.4` row 7 emit text placeholders (`PENDING HUMAN DEVICE TEST`), but there are **no structured physical-device test packs** for Android Chrome, iOS Safari, Native Android, Native iOS, iPadOS, or desktop browser matrices, and no portal workflow to attach/review human evidence.

### 3.6 Status Conflation, Skipped Checks & Release-Gate Gaps
1. **`dashboard.py:91-93`:** Any `result["status"]` starting with `"PASS"` — including `"PASS (Automated checks; Scenarios 6 & 9 PENDING HUMAN DEVICE TEST)"` — is stored and badged as **`passed`** (green).
2. **`WARN` silently equals `PASS`:** `anp_network_profiles.py:258`, `video_and_screenshare.py:94`, and `signaling_interactions.py:89` only fail on `status == "FAIL"`, so `WARN` passes overall.
3. **Quick Smoke defaults ON and looks identical to Full Regression:** `web/templates/index.html:259` checks `quickMode` by default. `quick_mode=True` skips 20s outage in `BOT-05`, shrinks 15s/30s blackouts in `HF002.4` to 8s/12s, shrinks tab BG to 3s, and shrinks `BOT-12` soak to 2m — yet produces the exact same `"PASS"` status badge!
4. **No App Failure vs. Test Infra Failure distinction:** Browser crashes, NetEm setup issues, or missing API keys collapse into generic `FAIL` or `skipped_no_api_key`.
5. **No `BLOCKED`, `SKIPPED`, or `NOT READY` release-gate calculation.**

### 3.7 Report Inconsistencies, Evidence & Build Traceability Gaps
- **Missing artifacts:** `core/report_builder.py` generates only `report.md` and `results.json`. It does **not** emit `execution_manifest.json` or `coverage_matrix.json`.
- **Unverified build identity:** `config.commit_sha` is a free-text dashboard field (`web/templates/index.html:234`). Live inspection of `konn3ct_edge/src/routes/health.ts` confirms `/health` returns only `{status, message, cached?, timestamp}` — no deployed commit SHA or build identifier! (Note: from this workstation, `https://meetingapi.konn3ct.net/health` also returned HTTP `403`, likely WAF/IP or User-Agent filtering; `157.245.37.48` reaches it cleanly.)
- **No Markdown/JSON reconciliation check:** `report.md` is formatted separately by 5 ad-hoc builder functions (`build_hf001_markdown`, `build_anp_markdown`, `build_hf002_markdown`, `build_soak_markdown`, `build_generic_markdown`) without asserting totals match `results.json`.
- **Missing mandatory evidence does not fail/block:** `core/sfu_metrics.py:15` returns `skipped_no_api_key`, and suites still report `PASS`. Most scenarios take only 1–2 screenshots (none on failure, none timestamped per recovery phase).
- **Volatile run history:** `dashboard.py:31` keeps `_runs` purely in memory — restarting the service loses run history and prevents build-to-build comparison.

### 3.8 Flaky Tests, Race Conditions & NetEm Limitations
- **CDP fallback masks real WebRTC UDP outages:** `HF001.1` (`hf001_two_party_audio.py:81`), `BOT-12` (`soak_test.py:55`), and `NetworkResilience` (`network_resilience.py:52`) instantiate `BrowserHarness(config)` **without `use_netem=True`**, so drops hit CDP HTTP/WS throttling rather than WebRTC UDP media traffic.
- **Static participant names:** `HF002.4`, `BOT-12`, `VideoAndScreenShare`, `SignalingInteractions`, and `NetworkResilience` still use static bot names (unlike `ANP`, which was fixed with a per-run tag in `5524afb`), risking stale cross-run ghost participant collisions on staging rooms like `testingg`.
- **NetEm limitations (`core/netem_shaper.py`):**
  - `loss_pct`, `rtt_ms`, and `jitter_ms` are always applied symmetrically (`rtt/2` each way, identical `loss_pct` uplink & downlink). No support for asymmetric impairment, gradual ramp down/up, rapid oscillation, repeated bursts, or independent 3/5/10/15/20/30/60s outage profiles.
  - No attributable measurement proving the impairment actually took effect (e.g., RTT/loss probe before & during shaping).
  - No `atexit`/`SIGTERM` cleanup registry — an abrupt `kill -9` or crash can leave orphaned `qa_ns_*` namespaces or `iptables` rules (though normal Python exit cleans up via `__aexit__`).
  - `NetemShaper._next_octet` is an in-process counter starting at `10`, so two concurrent runs inside separate processes could collide on `10.201.10.0/24`.
- **Hardcoded sleeps instead of condition polling:** `BOT-01..06`, `HF002.4`, and `HF001.1` rely on fixed `asyncio.sleep()` windows, causing timing sensitivity across server load.

### 3.9 Escaped HF002.5 UAT Defects Mapped to Automation Gaps

| Escaped Defect | Description | Why Current Automation Missed It |
|---|---|---|
| **E02** | Black-screen recovery | `HF002.4` lacks canvas pixel black-frame detection, `requestVideoFrameCallback`, and uses `rx_video_delta > 0 or frames_decoded_delta > 0` on 30s drop; `_max_video_current_time()` includes local self-preview. |
| **E06** | Network interruption recovery | `HF001.1` & `NetworkResilience` don't use `linux_netem`; `BOT-05` omits 20s in Quick Mode (default ON) and skips 3s/30s/60s; no receiver-disconnect or asymmetric outage coverage. |
| **E07** | Recovery wording & indicators | Zero assertions for Audio-Only / Transcript-Only accuracy, connection recovery wording, completion indicators, or mic/camera icon accuracy. |
| **E08** | Banner stability | No oscillation / rapid-fluctuation test; `BOT-07` checks only a single transition and `WARN` doesn't fail the suite. |
| **E09** | Dismiss & accessibility | No keyboard/focus/ARIA/contrast/touch-target/mobile-wrapping/orientation tests for Dismiss or banners. |
| **E11** | Repeated interruptions & recovery | `HF002.4` #14 checks only PLI event counts after 4×2s drops and **never checks post-outage video/audio recovery**. |
| **E12** | Core meeting regression | No post-recovery combined check verifying chat, reactions (true peer receipt), hand raise, mute/unmute, camera toggle, screen share, and roster integrity together. |

### 3.10 Missing Inputs & Product Ambiguities (Escalation Required)

> [!IMPORTANT]
> Per governance rules, ambiguous requirements are **reported here rather than invented**:

1. **Missing `RTC-001` through `RTC-100` Specification Document:** A full search of `konn3ct_local_testing`, `konn3ct_edge/docs`, and `Downloads` found no `RTC-001..RTC-100` specification file. **Action needed:** Provide the authoritative `RTC-001..RTC-100` document so Phase 2 (`RTC_REQUIREMENTS_TRACEABILITY_MATRIX.md`) maps every original scenario ID without omissions or fabricated IDs.
2. **Audio-Only Mode Scope Ambiguity (`konn3ct_edge/frontend/lib/webrtc.ts:1981-1993, 4136-4147`):**
   - Manual `enableAudioOnlyMode()` **both** calls `this.disableCamera()` (outgoing) **and** pauses non-screen incoming video consumers.
   - Automatic `evaluateDegradationLadder()` sets `degradationStage = 'audio_only'` without calling `enableAudioOnlyMode()` (`isAudioOnlyMode` stays `false` in live staging probe `task-1860`).
   - **Clarification needed from Product:** When Audio-Only triggers automatically, must it apply to incoming video only, outgoing camera too, or both?
3. **Transcript-Only (`Live Captions Mode`) Scope & Wording Ambiguity (`webrtc.ts:2046-2060`, `StageView.tsx:358-378`):**
   - `enterTranscriptOnlyMode()` pauses incoming audio consumers and calls `enableAudioOnlyMode()`, **but does not mute/pause the outgoing local audio producer**, while banner text states: *"Your internet is currently too weak for audio, so we've switched to live captions."*
   - **Clarification needed from Product:** Should outgoing mic remain live or auto-mute in Transcript-Only mode, and what is the approved customer-facing copy?
4. **Approved Recovery Wording & Completion Indicators (`E07`):** No approved copy table was found in `konn3ct_edge/docs`. Confirm exact approved text/ARIA labels for *Reconnecting*, *Connected/Recovered*, *Retry Connection*, *Audio-Only*, and *Live Captions*.
5. **Verified Deployed Build SHA Source:** `konn3ct_edge/src/routes/health.ts` does not return commit SHA / build ID. Confirm whether Engineering will expose read-only `commit_sha` / `build_id` on `/health` (or `/version`), or provide an authoritative CI deployment manifest endpoint (`NMX-004` style) for the QA harness to verify against.

---

## 4. Reference Docs Reviewed

- `konn3ct_edge/docs/std-rtc-v1.2-certification-matrices.md` (10 STD-RTC v1.2 control groups, `ANP-01..06`, T14 template)
- `konn3ct_edge/docs/qa/manual-device-checklist.md` & `regression-checklist.md`
- `konn3ct_edge/frontend/lib/webrtc.ts`, `network-adaptation-controller.ts`, `StageView.tsx`, `AudioHealthBanner.tsx`
- `konn3ct_edge/src/routes/health.ts`
