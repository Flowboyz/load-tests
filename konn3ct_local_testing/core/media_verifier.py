"""Anti-false-positive media verification: distinct synthetic Y4M/WAV fixtures, rVFC, pixel checks, Web Audio FFT."""

from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

CACHE_DIR = Path(__file__).resolve().parent.parent / "reports" / ".cache"

# Distinct high-contrast RGB + speech-band frequency signatures per participant index.
# Chosen to stay widely separated in both RGB space (Euclidean dist > 160) and frequency (160 Hz steps).
PARTICIPANT_PROFILES: List[Dict[str, Any]] = [
    {"id": "p0_blue", "label": "Deep Blue", "rgb": (20, 40, 210), "freq_hz": 320.0},
    {"id": "p1_green", "label": "Emerald Green", "rgb": (20, 190, 50), "freq_hz": 480.0},
    {"id": "p2_red", "label": "Crimson Red", "rgb": (210, 30, 40), "freq_hz": 640.0},
    {"id": "p3_gold", "label": "Bright Gold", "rgb": (220, 185, 20), "freq_hz": 800.0},
    {"id": "p4_magenta", "label": "Magenta", "rgb": (200, 30, 190), "freq_hz": 960.0},
    {"id": "p5_cyan", "label": "Cyan", "rgb": (20, 195, 210), "freq_hz": 1120.0},
]


def get_media_profile(index: int) -> Dict[str, Any]:
    return dict(PARTICIPANT_PROFILES[index % len(PARTICIPANT_PROFILES)])


# Configurable synthetic camera profiles (QA-15). Default remains 320x240 for b2df495 comparison.
CAMERA_PROFILES: Dict[str, Dict[str, Any]] = {
    "320x240": {"width": 320, "height": 240, "fps": 15, "label": "Low-end device (default)"},
    "640x360": {"width": 640, "height": 360, "fps": 15, "label": "Low-resolution widescreen"},
    "640x480": {"width": 640, "height": 480, "fps": 15, "label": "Standard webcam"},
    "1280x720": {"width": 1280, "height": 720, "fps": 15, "label": "HD camera"},
    "1920x1080": {"width": 1920, "height": 1080, "fps": 15, "label": "Full HD"},
    "360x640": {"width": 360, "height": 640, "fps": 15, "label": "Mobile portrait"},
    "720x1280": {"width": 720, "height": 1280, "fps": 15, "label": "Mobile HD portrait"},
}


def resolve_camera_profile(spec: Optional[str] = None, fps_override: Optional[int] = None) -> Dict[str, Any]:
    """Resolves a camera profile key (e.g. '640x360') with safe fallback to '320x240'."""
    key = str(spec or "320x240").strip().lower()
    if key in CAMERA_PROFILES:
        prof = dict(CAMERA_PROFILES[key])
        prof["profile_key"] = key
    else:
        parts = key.split("x")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            w = max(64, (int(parts[0]) // 2) * 2)
            h = max(64, (int(parts[1]) // 2) * 2)
            prof = {"width": w, "height": h, "fps": 15, "label": f"Custom {w}x{h}", "profile_key": f"{w}x{h}"}
        else:
            prof = dict(CAMERA_PROFILES["320x240"])
            prof["profile_key"] = "320x240"
    if fps_override and int(fps_override) > 0:
        prof["fps"] = int(fps_override)
    return prof


def ensure_distinct_y4m(
    profile_index: int,
    width: int = 320,
    height: int = 240,
    fps: int = 15,
    duration_s: float = 3.0,
) -> str:
    """Generates a deterministic looping YUV4MPEG2 (I420) synthetic moving video unique to profile_index."""
    width = max(64, (int(width) // 2) * 2)
    height = max(64, (int(height) // 2) * 2)
    fps = max(5, int(fps))
    prof = get_media_profile(profile_index)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = CACHE_DIR / f"video_{prof['id']}_{width}x{height}_{fps}fps.y4m"
    if target.exists() and target.stat().st_size > 10_000:
        return str(target)

    r_bg, g_bg, b_bg = prof["rgb"]
    total_frames = max(15, int(round(fps * duration_s)))
    bar_w = max(24, width // 6)

    with open(target, "wb") as f:
        header = f"YUV4MPEG2 W{width} H{height} F{fps}:1 Ip A1:1 C420jpeg\n"
        f.write(header.encode("ascii"))

        for idx in range(total_frames):
            frame = np.empty((height, width, 3), dtype=np.uint8)
            frame[:, :, 0] = r_bg
            frame[:, :, 1] = g_bg
            frame[:, :, 2] = b_bg

            # Sweeping high-contrast white bar + black edge strip for guaranteed motion & luma delta
            span = max(1, width - bar_w)
            x0 = int((idx / total_frames) * span)
            frame[:, x0 : x0 + bar_w, :] = 245
            edge_x = (x0 + bar_w) % width
            edge_end = min(width, edge_x + 8)
            frame[:, edge_x:edge_end, :] = 15

            # Moving vertical block along bottom row to prevent identical symmetric patterns
            y0 = int(height * 0.72)
            y1 = int(height * 0.88)
            bx0 = int(((total_frames - idx) / total_frames) * span)
            frame[y0:y1, bx0 : bx0 + bar_w // 2, :] = 250

            # Convert RGB -> YUV I420 (BT.601 limited/full-range JPEG)
            rf = frame[:, :, 0].astype(np.float32)
            gf = frame[:, :, 1].astype(np.float32)
            bf = frame[:, :, 2].astype(np.float32)
            y = np.clip(0.299 * rf + 0.587 * gf + 0.114 * bf, 0, 255).astype(np.uint8)
            u_full = np.clip(-0.168736 * rf - 0.331264 * gf + 0.5 * bf + 128.0, 0, 255).astype(np.uint8)
            v_full = np.clip(0.5 * rf - 0.418688 * gf - 0.081312 * bf + 128.0, 0, 255).astype(np.uint8)

            # 4:2:0 subsampling (2x2 average)
            u = u_full.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3)).astype(np.uint8)
            v = v_full.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3)).astype(np.uint8)

            f.write(b"FRAME\n")
            f.write(y.tobytes())
            f.write(u.tobytes())
            f.write(v.tobytes())

    return str(target)


def ensure_distinct_wav(
    profile_index: int,
    duration_s: float = 8.0,
    sample_rate: int = 48000,
) -> str:
    """Generates a deterministic 48kHz mono PCM WAV with a unique speech-band tone per profile_index."""
    prof = get_media_profile(profile_index)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    freq = float(prof["freq_hz"])
    target = CACHE_DIR / f"audio_{prof['id']}_{int(freq)}hz.wav"
    if target.exists() and target.stat().st_size > 1000:
        return str(target)

    total_samples = int(duration_s * sample_rate)
    t = np.arange(total_samples, dtype=np.float32) / float(sample_rate)

    # Mostly-on cadence (0.75s active, 0.25s dip to 0.35) so any 1.5s FFT probe captures strong fundamental energy
    envelope = np.where((t % 1.0) < 0.75, 1.0, 0.35).astype(np.float32)
    wave_f = (
        0.55 * np.sin(2.0 * np.pi * freq * t)
        + 0.20 * np.sin(2.0 * np.pi * (2.0 * freq) * t)
    ) * envelope
    pcm = np.clip(wave_f * 20000.0, -32767, 32767).astype(np.int16)

    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())

    return str(target)


def color_distance(rgb_a: Tuple[float, float, float], rgb_b: Tuple[float, float, float]) -> float:
    return math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(rgb_a, rgb_b)))


def evaluate_video_evidence(
    obs: Dict[str, Any],
    *,
    expected_rgb: Optional[Tuple[int, int, int]] = None,
    intentionally_off: bool = False,
    policy_suppressed: bool = False,
    static_scene_allowed: bool = False,
    require_decoded_delta: bool = True,
    rgb_tolerance: float = 135.0,
) -> Dict[str, Any]:
    """Pure verifier turning remote video measurements into a strict anti-false-positive verdict."""
    if intentionally_off:
        return {"status": "INTENTIONALLY_OFF", "failure_reason": None, "measurements": obs}
    if policy_suppressed:
        return {"status": "POLICY_SUPPRESSED", "failure_reason": None, "measurements": obs}

    if not obs.get("videoFound"):
        return {"status": "FAIL", "failure_reason": "REMOTE_VIDEO_MISSING", "measurements": obs}

    width = int(obs.get("videoWidth") or 0)
    height = int(obs.get("videoHeight") or 0)
    ready_state = int(obs.get("readyState") or 0)
    if width <= 0 or height <= 0 or ready_state < 2:
        return {"status": "FAIL", "failure_reason": "ZERO_DIMENSIONS_OR_NOT_READY", "measurements": obs}

    frames_decoded_delta = obs.get("framesDecodedDelta")
    if require_decoded_delta and frames_decoded_delta is not None and int(frames_decoded_delta) <= 0:
        return {"status": "FAIL", "failure_reason": "ZERO_DECODED_FRAMES", "measurements": obs}

    if obs.get("isBlackScreen"):
        return {"status": "FAIL", "failure_reason": "BLACK_SCREEN_DETECTED", "measurements": obs}

    rvfc_count = int(obs.get("rvfcCount") or 0)
    frame_mad = float(obs.get("frameMad") or 0.0)
    if not static_scene_allowed and (frame_mad < 1.0 or (rvfc_count == 0 and frame_mad < 1.5)):
        return {"status": "FAIL", "failure_reason": "FROZEN_VIDEO_DETECTED", "measurements": obs}

    if expected_rgb is not None:
        avg_rgb = obs.get("avgRgb")
        if not avg_rgb or len(avg_rgb) != 3:
            return {"status": "FAIL", "failure_reason": "WRONG_PARTICIPANT_SOURCE", "measurements": obs}
        dist = color_distance((avg_rgb[0], avg_rgb[1], avg_rgb[2]), expected_rgb)
        obs = {**obs, "rgbDistance": round(dist, 2), "expectedRgb": list(expected_rgb)}
        # Check dominant-channel dominance in addition to Euclidean distance so bright white bars never cause false fail
        if dist > rgb_tolerance:
            # Verify whether the expected dominant channel still strongly dominates the measured RGB
            exp_idx = max(range(3), key=lambda i: expected_rgb[i])
            meas_idx = max(range(3), key=lambda i: avg_rgb[i])
            is_dual_expected = sum(1 for c in expected_rgb if c >= 150) >= 2
            if is_dual_expected or meas_idx != exp_idx:
                return {"status": "FAIL", "failure_reason": "WRONG_PARTICIPANT_SOURCE", "measurements": obs}
        else:
            exp_idx = max(range(3), key=lambda i: expected_rgb[i])
            if sum(1 for c in expected_rgb if c >= 150) == 1:
                other_max = max(avg_rgb[i] for i in range(3) if i != exp_idx)
                if avg_rgb[exp_idx] <= other_max + 5:
                    return {"status": "FAIL", "failure_reason": "WRONG_PARTICIPANT_SOURCE", "measurements": obs}
        obs["sourceMatch"] = True

    return {"status": "PASS", "failure_reason": None, "measurements": obs}


def evaluate_audio_evidence(
    obs: Dict[str, Any],
    *,
    tx_audio_delta: int,
    rx_audio_delta: int,
    sender_telemetry: Optional[Dict[str, Any]] = None,
    receiver_telemetry: Optional[Dict[str, Any]] = None,
    expected_freq_hz: Optional[float] = None,
    freq_tolerance_hz: float = 55.0,
    intentionally_muted: bool = False,
) -> Dict[str, Any]:
    """Strict audio verifier combining RTP, track/producer state, playback state, and Web Audio RMS/FFT."""
    s_tel = sender_telemetry or {}
    r_tel = receiver_telemetry or {}

    if intentionally_muted:
        return {"status": "INTENTIONALLY_MUTED", "classification": "Intentionally Muted", "measurements": obs}

    sender_track_state = s_tel.get("local_audio_track_state")
    has_producer = s_tel.get("has_local_audio_producer")
    if has_producer is False or tx_audio_delta <= 0 or sender_track_state in ("ended", "muted"):
        return {
            "status": "FAIL",
            "classification": "Sender Failure (RTC-FM-004)",
            "measurements": obs,
        }

    if rx_audio_delta <= 0:
        return {
            "status": "FAIL",
            "classification": "SFU Forwarding Issue",
            "measurements": obs,
        }

    audio_els = r_tel.get("audio_elements") or []
    ac_states = r_tel.get("audio_context_states") or []
    active_audio_els = [el for el in audio_els if el.get("hasSrcObject", True) and not el.get("muted", False)]
    if not active_audio_els:
        active_audio_els = [el for el in audio_els if el.get("hasSrcObject", True)]

    has_paused_audio = any(bool(el.get("paused")) for el in active_audio_els) if active_audio_els else True
    live_ac_states = [s for s in ac_states if s != "closed"]
    has_suspended_ac = bool(live_ac_states) and all(s == "suspended" for s in live_ac_states)

    play_errs = r_tel.get("play_errors") or []
    audio_console_errs = [
        e for e in (r_tel.get("console_errors") or [])
        if "wake lock" not in str(e).lower() and ("audio" in str(e).lower() or "play" in str(e).lower())
    ]
    has_play_exception = any(
        ("NotAllowedError" in str(e) or "AbortError" in str(e)) for e in (list(play_errs) + audio_console_errs)
    )
    if has_paused_audio or has_suspended_ac or has_play_exception:
        return {
            "status": "FAIL",
            "classification": "Receiver Playback Suspension (RTC-FM-005)",
            "measurements": obs,
        }

    # Packets increasing alone MUST NOT be treated as proof of audible audio.
    if not obs.get("probeSupported", True):
        return {
            "status": "FAIL",
            "classification": "Audio Probe Unavailable (Evidence Missing)",
            "measurements": obs,
        }

    max_rms = float(obs.get("maxRms") or 0.0)
    if max_rms < 0.002:
        return {
            "status": "FAIL",
            "classification": "Silent Remote Audio (Packets Without Signal)",
            "measurements": obs,
        }

    if expected_freq_hz is not None:
        dom_hz = float(obs.get("dominantHz") or 0.0)
        # Allow fundamental or 2nd harmonic within tolerance (Opus/WebRTC EQ can boost 2nd harmonic)
        matches_fund = abs(dom_hz - expected_freq_hz) <= freq_tolerance_hz
        matches_h2 = abs(dom_hz - (2.0 * expected_freq_hz)) <= (freq_tolerance_hz * 1.5)
        if not (matches_fund or matches_h2):
            return {
                "status": "FAIL",
                "classification": f"Wrong Audio Source Frequency (got {dom_hz:.1f}Hz, expected {expected_freq_hz:.1f}Hz)",
                "measurements": obs,
            }

    return {
        "status": "PASS",
        "classification": "Healthy (Verified Signal)",
        "measurements": {
            **obs,
            "scopeNote": "Verifies controlled audio signal at Web Audio observation point; physical speaker output requires human check.",
        },
    }


def evaluate_notification_consistency(
    ui_state: Dict[str, Any],
    video_verdict: Dict[str, Any],
    audio_verdict: Dict[str, Any],
) -> Dict[str, Any]:
    """Detects stale or misleading recovery indicators (e.g., Connected banner while media is missing/black)."""
    claims_connected = bool(ui_state.get("claimsConnected") or ui_state.get("claimsRecovered"))
    video_ok = video_verdict.get("status") in ("PASS", "INTENTIONALLY_OFF", "POLICY_SUPPRESSED")
    audio_ok = audio_verdict.get("status") in ("PASS", "INTENTIONALLY_MUTED")
    if claims_connected and not (video_ok and audio_ok):
        return {
            "status": "FAIL",
            "failure_reason": "MISLEADING_RECOVERY_INDICATOR",
            "detail": (
                f"UI claims connected/recovered while video={video_verdict.get('status')} "
                f"({video_verdict.get('failure_reason')}) and audio={audio_verdict.get('status')} "
                f"({audio_verdict.get('classification')})."
            ),
        }
    return {"status": "PASS", "failure_reason": None, "detail": "UI indicator matches actual media state."}


def evaluate_roster_integrity(roster: Dict[str, Any]) -> Dict[str, Any]:
    """Detects duplicate participant IDs, duplicate names, or duplicate self tiles."""
    dup_ids = int(roster.get("duplicateIds") or 0)
    dup_self = int(roster.get("duplicateSelfCount") or 0)
    dup_names = int(roster.get("duplicateNames") or 0)
    if dup_ids > 0 or dup_self > 0 or dup_names > 0:
        return {
            "status": "FAIL",
            "failure_reason": "DUPLICATE_PARTICIPANT_DETECTED",
            "detail": f"duplicateIds={dup_ids}, duplicateSelfCount={dup_self}, duplicateNames={dup_names}",
        }
    return {"status": "PASS", "failure_reason": None, "detail": "No duplicate participants detected."}


def evaluate_mandatory_evidence(evidence: Dict[str, Any], required_keys: List[str]) -> Dict[str, Any]:
    """Blocks unconditional PASS when any mandatory diagnostic artifact is missing/unverified/skipped."""
    missing: List[str] = []
    for k in required_keys:
        val = evidence.get(k)
        if val is None or val is False or val == "" or str(val).startswith("skipped"):
            missing.append(k)
    if missing:
        return {
            "status": "FAIL",
            "failure_reason": "MISSING_MANDATORY_EVIDENCE",
            "release_readiness": "NOT READY",
            "missing": missing,
        }
    return {
        "status": "PASS",
        "failure_reason": None,
        "release_readiness": "ELIGIBLE",
        "missing": [],
    }


async def verify_remote_video_rendering(
    page,
    *,
    self_name: str = "",
    expected_sender_name: Optional[str] = None,
    expected_rgb: Optional[Tuple[int, int, int]] = None,
    sample_s: float = 2.0,
    frames_decoded_delta: Optional[int] = None,
    rx_video_packets_delta: Optional[int] = None,
    intentionally_off: bool = False,
    policy_suppressed: bool = False,
    static_scene_allowed: bool = False,
    rgb_tolerance: float = 135.0,
) -> Dict[str, Any]:
    """Measures actual remote <video> rendering via rVFC + canvas pixel luma/MAD/RGB signature."""
    if intentionally_off or policy_suppressed:
        return evaluate_video_evidence(
            {"videoFound": False, "skippedByPolicy": True},
            intentionally_off=intentionally_off,
            policy_suppressed=policy_suppressed,
        )

    obs = await page.evaluate(
        r"""async ({ selfName, expectedSender, sampleMs }) => {
            const selfLower = (selfName || '').trim().toLowerCase();
            const targetLower = (expectedSender || '').trim().toLowerCase();

            const findTileText = (videoEl) => {
                let node = videoEl.parentElement;
                for (let i = 0; i < 6 && node; i++, node = node.parentElement) {
                    const txt = (node.innerText || '').trim();
                    if (txt && txt.length < 200) return txt;
                }
                return '';
            };

            const isLocalVideo = (videoEl) => {
                if (videoEl.getAttribute('data-is-local') === 'true') return true;
                if (videoEl.closest('[data-is-local="true"]')) return true;
                const txt = findTileText(videoEl);
                if (/\(you\)/i.test(txt)) return true;
                if (selfLower && txt.toLowerCase().includes(selfLower)) return true;
                return false;
            };

            const allVideos = Array.from(document.querySelectorAll('video'));
            const remoteVideos = allVideos.filter(v => !isLocalVideo(v));
            let target = null;
            if (targetLower) {
                target = remoteVideos.find(v => {
                    const attrName = (v.getAttribute('data-participant-name') || '').trim().toLowerCase();
                    if (attrName && attrName.includes(targetLower)) return true;
                    const tileAttr = (v.closest('[data-participant-name]')?.getAttribute('data-participant-name') || '').toLowerCase();
                    if (tileAttr && tileAttr.includes(targetLower)) return true;
                    return findTileText(v).toLowerCase().includes(targetLower);
                }) || null;
            } else {
                target = remoteVideos[0] || null;
            }

            if (!target) {
                const remoteTiles = Array.from(document.querySelectorAll('[data-participant-name], [data-participant-id]')).filter(el => {
                    if (el.getAttribute('data-is-local') === 'true' || el.closest('[data-is-local="true"]')) return false;
                    const nm = (el.getAttribute('data-participant-name') || el.innerText || '').trim().toLowerCase();
                    if (selfLower && nm.includes(selfLower)) return false;
                    if (/\(you\)/i.test(nm)) return false;
                    if (targetLower) return nm.includes(targetLower);
                    return true;
                });
                const tileEl = remoteTiles[0] || null;
                let avatarDisplayed = false;
                let cameraIndicatorState = 'unknown';
                let remoteParticipantId = null;
                if (tileEl) {
                    remoteParticipantId = tileEl.getAttribute('data-participant-id') || null;
                    const txt = (tileEl.innerText || '').trim();
                    const hasInitialsCircle = Boolean(tileEl.querySelector('[class*="rounded-full"]')) || /\b[A-Z]{1,3}\b/.test(txt);
                    avatarDisplayed = hasInitialsCircle && !tileEl.querySelector('video');
                    const hasCamOffIcon = Boolean(
                        tileEl.querySelector('[data-testid*="cam-off" i], [data-testid*="camera-off" i], svg.lucide-video-off, svg[class*="video-off" i]')
                    );
                    if (hasCamOffIcon) cameraIndicatorState = 'off';
                }
                return {
                    videoFound: false,
                    videoElementAttached: false,
                    videoElementVisible: false,
                    avatarDisplayed,
                    cameraIndicatorState,
                    remoteParticipantId,
                    totalVideos: allVideos.length,
                    remoteVideoCount: remoteVideos.length
                };
            }

            const w = 64, h = 48;
            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext('2d', { willReadFrequently: true });

            const capture = () => {
                try {
                    ctx.clearRect(0, 0, w, h);
                    ctx.drawImage(target, 0, 0, w, h);
                    return ctx.getImageData(0, 0, w, h).data;
                } catch (_) {
                    return null;
                }
            };

            let rvfcCount = 0;
            let active = true;
            if (typeof target.requestVideoFrameCallback === 'function') {
                const onFrame = () => {
                    if (!active) return;
                    rvfcCount += 1;
                    try { target.requestVideoFrameCallback(onFrame); } catch (_) {}
                };
                try { target.requestVideoFrameCallback(onFrame); } catch (_) {}
            }

            const t0 = Number(target.currentTime || 0);
            const p0 = capture();
            await new Promise(r => setTimeout(r, sampleMs));
            active = false;
            const t1 = Number(target.currentTime || 0);
            const p1 = capture();

            let meanLumaT0 = 0, meanLumaT1 = 0, nonBlackRatioT1 = 0, frameMad = 0;
            let avgRgb = [0, 0, 0];
            if (p0 && p1 && p1.length === w * h * 4) {
                let sumY0 = 0, sumY1 = 0, nonBlack = 0, sumDiff = 0;
                let sr = 0, sg = 0, sb = 0;
                const n = w * h;
                for (let i = 0; i < p1.length; i += 4) {
                    const r0 = p0[i], g0 = p0[i + 1], b0 = p0[i + 2];
                    const r1 = p1[i], g1 = p1[i + 1], b1 = p1[i + 2];
                    const y0 = 0.299 * r0 + 0.587 * g0 + 0.114 * b0;
                    const y1 = 0.299 * r1 + 0.587 * g1 + 0.114 * b1;
                    sumY0 += y0;
                    sumY1 += y1;
                    if (y1 > 18) nonBlack += 1;
                    sumDiff += (Math.abs(r1 - r0) + Math.abs(g1 - g0) + Math.abs(b1 - b0)) / 3.0;
                    sr += r1; sg += g1; sb += b1;
                }
                meanLumaT0 = sumY0 / n;
                meanLumaT1 = sumY1 / n;
                nonBlackRatioT1 = nonBlack / n;
                frameMad = sumDiff / n;
                avgRgb = [Math.round(sr / n), Math.round(sg / n), Math.round(sb / n)];
            }

            const isBlackScreen = !p1 || meanLumaT1 < 12 || nonBlackRatioT1 < 0.05;
            const rect = target.getBoundingClientRect();
            const isVisible = Boolean(target.offsetParent !== null && rect.width > 0 && rect.height > 0);
            const streamTracks = (target.srcObject && typeof target.srcObject.getVideoTracks === 'function')
                ? target.srcObject.getVideoTracks()
                : [];
            const vTrack = streamTracks[0] || null;
            const parentTile = target.closest('[data-participant-id], [data-participant-name]') || target.parentElement;
            const remoteParticipantId = parentTile ? (parentTile.getAttribute('data-participant-id') || null) : null;
            const hasCamOffIcon = parentTile ? Boolean(
                parentTile.querySelector('[data-testid*="cam-off" i], [data-testid*="camera-off" i], svg.lucide-video-off, svg[class*="video-off" i]')
            ) : false;
            return {
                videoFound: true,
                videoElementAttached: true,
                videoElementVisible: isVisible,
                videoTrackEnabled: vTrack ? Boolean(vTrack.enabled) : null,
                videoTrackMuted: vTrack ? Boolean(vTrack.muted) : null,
                videoTrackReadyState: vTrack ? vTrack.readyState : null,
                avatarDisplayed: false,
                cameraIndicatorState: hasCamOffIcon ? 'off' : 'on',
                remoteParticipantId,
                totalVideos: allVideos.length,
                remoteVideoCount: remoteVideos.length,
                videoWidth: Number(target.videoWidth || 0),
                videoHeight: Number(target.videoHeight || 0),
                readyState: Number(target.readyState || 0),
                paused: Boolean(target.paused),
                rvfcCount,
                videoFramesPresented: rvfcCount,
                currentTimeDelta: Number((t1 - t0).toFixed(3)),
                meanLumaT0: Number(meanLumaT0.toFixed(2)),
                meanLuma: Number(meanLumaT1.toFixed(2)),
                nonBlackRatio: Number(nonBlackRatioT1.toFixed(3)),
                frameMad: Number(frameMad.toFixed(3)),
                pixelMotionDetected: Boolean(frameMad >= 1.0),
                avgRgb,
                isBlackScreen,
                tileLabel: findTileText(target).slice(0, 80)
            };
        }""",
        {
            "selfName": self_name,
            "expectedSender": expected_sender_name or "",
            "sampleMs": int(max(300, sample_s * 1000)),
        },
    )

    if frames_decoded_delta is not None:
        obs["framesDecodedDelta"] = int(frames_decoded_delta)
    if rx_video_packets_delta is not None:
        obs["rxVideoPacketsDelta"] = int(rx_video_packets_delta)

    return evaluate_video_evidence(
        obs,
        expected_rgb=expected_rgb,
        static_scene_allowed=static_scene_allowed,
        require_decoded_delta=(frames_decoded_delta is not None),
        rgb_tolerance=rgb_tolerance,
    )


async def verify_remote_audio_signal(
    page,
    *,
    tx_audio_delta: int,
    rx_audio_delta: int,
    sender_telemetry: Optional[Dict[str, Any]] = None,
    receiver_telemetry: Optional[Dict[str, Any]] = None,
    expected_freq_hz: Optional[float] = None,
    sample_s: float = 1.5,
    intentionally_muted: bool = False,
) -> Dict[str, Any]:
    """Samples live remote <audio> stream energy (RMS) and dominant FFT frequency via Web Audio."""
    if intentionally_muted:
        return evaluate_audio_evidence(
            {"probeSkipped": True},
            tx_audio_delta=tx_audio_delta,
            rx_audio_delta=rx_audio_delta,
            intentionally_muted=True,
        )

    obs = await page.evaluate(
        r"""async (sampleMs) => {
            const AC = window.__DEV_QA_ORIG_AC__ || window.AudioContext || window.webkitAudioContext;
            if (!AC) return { probeSupported: false, reason: 'No AudioContext' };

            const els = Array.from(document.querySelectorAll('audio[data-participant-audio="true"]'))
                .filter(el => el.srcObject && !el.muted);
            const targetEls = els.length
                ? els
                : Array.from(document.querySelectorAll('audio[data-participant-audio="true"]')).filter(el => el.srcObject);

            if (!targetEls.length) {
                return { probeSupported: true, activeStreamCount: 0, maxRms: 0, avgRms: 0, dominantHz: 0 };
            }

            let ac;
            try {
                window.__DEV_QA_PROBE_FLAG__ = true;
                ac = new AC();
                window.__DEV_QA_PROBE_FLAG__ = false;
                if (ac.state === 'suspended') {
                    await ac.resume().catch(() => {});
                }
            } catch (e) {
                window.__DEV_QA_PROBE_FLAG__ = false;
                return { probeSupported: false, reason: String(e) };
            }

            const sources = [];
            const analyser = ac.createAnalyser();
            analyser.fftSize = 2048;
            const timeBuf = new Float32Array(analyser.fftSize);
            const freqBuf = new Float32Array(analyser.frequencyBinCount);

            let connected = 0;
            for (const el of targetEls) {
                try {
                    const tracks = (el.srcObject.getAudioTracks ? el.srcObject.getAudioTracks() : []).filter(t => t.readyState === 'live');
                    if (!tracks.length) continue;
                    const s = ac.createMediaStreamSource(new MediaStream([tracks[0]]));
                    s.connect(analyser);
                    sources.push(s);
                    connected += 1;
                } catch (_) {}
            }

            if (!connected) {
                await ac.close().catch(() => {});
                return { probeSupported: true, activeStreamCount: 0, maxRms: 0, avgRms: 0, dominantHz: 0 };
            }

            let maxRms = 0;
            let sumRms = 0;
            let samples = 0;
            let bestFreq = 0;
            let bestDb = -999;

            const end = performance.now() + sampleMs;
            while (performance.now() < end) {
                analyser.getFloatTimeDomainData(timeBuf);
                let sq = 0;
                for (let i = 0; i < timeBuf.length; i++) {
                    sq += timeBuf[i] * timeBuf[i];
                }
                const rms = Math.sqrt(sq / timeBuf.length);
                if (rms > maxRms) maxRms = rms;
                sumRms += rms;
                samples += 1;

                analyser.getFloatFrequencyData(freqBuf);
                for (let b = 2; b < freqBuf.length; b++) {
                    const db = freqBuf[b];
                    if (db > bestDb && db > -90) {
                        bestDb = db;
                        bestFreq = (b * ac.sampleRate) / analyser.fftSize;
                    }
                }
                await new Promise(r => setTimeout(r, 80));
            }

            for (const s of sources) {
                try { s.disconnect(); } catch (_) {}
            }
            await ac.close().catch(() => {});

            return {
                probeSupported: true,
                activeStreamCount: connected,
                maxRms: Number(maxRms.toFixed(5)),
                avgRms: Number((samples ? sumRms / samples : 0).toFixed(5)),
                dominantHz: Number(bestFreq.toFixed(1)),
                peakDb: Number(bestDb.toFixed(1)),
                sampleRate: ac.sampleRate,
                samples
            };
        }""",
        int(max(300, sample_s * 1000)),
    )

    return evaluate_audio_evidence(
        obs,
        tx_audio_delta=tx_audio_delta,
        rx_audio_delta=rx_audio_delta,
        sender_telemetry=sender_telemetry,
        receiver_telemetry=receiver_telemetry,
        expected_freq_hz=expected_freq_hz,
    )


def _unavail(val: Any, reason: str, unavailable_reasons: Dict[str, str], field: str) -> Any:
    if val is None:
        unavailable_reasons[field] = reason
        return "UNAVAILABLE"
    return val


def build_attribution_diagnostics(
    sender_telemetry: Optional[Dict[str, Any]],
    receiver_telemetry: Optional[Dict[str, Any]],
    video_verdict: Optional[Dict[str, Any]],
    audio_verdict: Optional[Dict[str, Any]],
    media_metrics: Optional[Dict[str, Any]] = None,
    *,
    sender_camera_meta: Optional[Dict[str, Any]] = None,
    sfu_metrics: Optional[Dict[str, Any]] = None,
    net_probe: Optional[Dict[str, Any]] = None,
    host_resources: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Builds the CTO QA-02 complete sender (22 fields), media_server, receiver (25 fields), and network diagnostics."""
    s_tel = sender_telemetry or {}
    r_tel = receiver_telemetry or {}
    m = media_metrics or {}
    v_meas = (video_verdict or {}).get("measurements") or {}
    a_meas = (audio_verdict or {}).get("measurements") or {}
    cam = sender_camera_meta or {}
    rx_consumers = r_tel.get("remote_video_consumers") or []
    first_c = rx_consumers[0] if rx_consumers else {}
    unavail: Dict[str, str] = {}

    src_res = s_tel.get("camera_source_resolution") or ""
    src_w, src_h = None, None
    if isinstance(src_res, str) and "x" in src_res:
        ps = src_res.split("x", 1)
        if ps[0].isdigit() and ps[1].isdigit():
            src_w, src_h = int(ps[0]), int(ps[1])

    cam_fps = s_tel.get("camera_source_fps")
    if cam_fps is None and cam.get("camera_fps"):
        cam_fps = cam.get("camera_fps")

    sender_diag = {
        "participant_id": _unavail(s_tel.get("participant_id") or cam.get("participant_id"), "not_exposed_by_app", unavail, "sender.participant_id"),
        "session_id": _unavail(s_tel.get("session_id") or cam.get("session_id"), "not_exposed_by_app", unavail, "sender.session_id"),
        "camera_requested": cam.get("camera_requested"),
        "camera_click_succeeded": cam.get("camera_click_succeeded"),
        "camera_permission": _unavail(s_tel.get("camera_permission"), "permissions_api_unavailable", unavail, "sender.camera_permission"),
        "camera_enabled": _unavail(s_tel.get("camera_track_enabled"), "no_video_track", unavail, "sender.camera_enabled"),
        "camera_track_enabled": _unavail(s_tel.get("camera_track_enabled"), "no_video_track", unavail, "sender.camera_track_enabled"),
        "camera_track_ready_state": _unavail(s_tel.get("camera_track_ready_state"), "no_video_track", unavail, "sender.camera_track_ready_state"),
        "camera_track_muted": _unavail(s_tel.get("camera_track_muted"), "no_video_track", unavail, "sender.camera_track_muted"),
        "camera_source_width": _unavail(src_w, "track_settings_unavailable", unavail, "sender.camera_source_width"),
        "camera_source_height": _unavail(src_h, "track_settings_unavailable", unavail, "sender.camera_source_height"),
        "camera_source_fps": _unavail(cam_fps, "track_settings_unavailable", unavail, "sender.camera_source_fps"),
        "camera_source_resolution": src_res or "UNAVAILABLE",
        "video_producer_id": _unavail(s_tel.get("local_video_producer_id"), "no_local_video_producer", unavail, "sender.video_producer_id"),
        "video_producer_created": s_tel.get("has_local_video_producer"),
        "video_producer_paused": _unavail(s_tel.get("local_video_producer_paused"), "no_local_video_producer", unavail, "sender.video_producer_paused"),
        "video_frames_encoded": int(m.get("frames_encoded_delta") if m.get("frames_encoded_delta") is not None else s_tel.get("frames_encoded") or 0),
        "video_packets_sent": int(m.get("tx_video_delta") if m.get("tx_video_delta") is not None else s_tel.get("outbound_video_packets") or 0),
        "video_bytes_sent": _unavail(m.get("tx_video_bytes_delta") if m.get("tx_video_bytes_delta") is not None else s_tel.get("outbound_video_bytes"), "stats_unavailable", unavail, "sender.video_bytes_sent"),
        "active_simulcast_layers": s_tel.get("active_simulcast_layers") or [],
        "outbound_bitrate": _unavail(s_tel.get("available_outgoing_bitrate"), "stats_unavailable", unavail, "sender.outbound_bitrate"),
        "audio_producer_id": _unavail(s_tel.get("local_audio_producer_id"), "not_exposed_by_app", unavail, "sender.audio_producer_id"),
        "audio_packets_sent": int(m.get("tx_audio_delta") if m.get("tx_audio_delta") is not None else s_tel.get("outbound_audio_packets") or 0),
        "audio_signal_level": _unavail(s_tel.get("audio_signal_level", a_meas.get("maxRms")), "not_sampled", unavail, "sender.audio_signal_level"),
        "microphone_enabled": _unavail(s_tel.get("local_audio_track_state") == "live" if s_tel.get("local_audio_track_state") else None, "not_exposed_by_app", unavail, "sender.microphone_enabled"),
        "microphone_muted": _unavail(s_tel.get("desired_mic_muted"), "not_exposed_by_app", unavail, "sender.microphone_muted"),
    }
    media_server_diag = {
        "producer_id": s_tel.get("local_video_producer_id") or "UNAVAILABLE",
        "consumer_id": first_c.get("consumerId") or "UNAVAILABLE",
        "producer_paused": s_tel.get("local_video_producer_paused"),
        "consumer_paused": first_c.get("paused"),
        "preferred_spatial_layer": first_c.get("preferredSpatialLayer") if first_c else r_tel.get("preferred_spatial_layer"),
        "current_spatial_layer": first_c.get("currentSpatialLayer") if first_c else r_tel.get("current_spatial_layer"),
        "available_outgoing_bitrate": s_tel.get("available_outgoing_bitrate"),
        "keyframe_requests": int(m.get("inbound_pli_delta") or 0),
        "keyframes_forwarded": int(m.get("outbound_pli_delta") or 0),
        "sfu_api_status": (sfu_metrics or {}).get("status", "UNAVAILABLE"),
        "sfu_source_tag": "sfu_api" if (sfu_metrics or {}).get("status") == "ok" else "browser_stats_only",
    }
    rx_w = int(v_meas.get("videoWidth") or m.get("rx_width") or 0)
    rx_h = int(v_meas.get("videoHeight") or m.get("rx_height") or 0)
    rx_res = f"{rx_w}x{rx_h}" if (rx_w or rx_h) else "UNAVAILABLE"
    v_reason = (video_verdict or {}).get("failure_reason")
    a_ok = (audio_verdict or {}).get("status") in ("PASS", "INTENTIONALLY_MUTED")
    rx_fps = _unavail(v_meas.get("videoFps") or r_tel.get("frames_per_second"), "fps_not_reported", unavail, "receiver.video_fps")

    receiver_diag = {
        "participant_id": _unavail(r_tel.get("participant_id"), "not_exposed_by_app", unavail, "receiver.participant_id"),
        "remote_participant_id": _unavail(v_meas.get("remoteParticipantId"), "not_exposed_by_app", unavail, "receiver.remote_participant_id"),
        "consumer_id": _unavail(first_c.get("consumerId"), "no_remote_video_consumer", unavail, "receiver.consumer_id"),
        "consumer_paused": _unavail(first_c.get("paused"), "no_remote_video_consumer", unavail, "receiver.consumer_paused"),
        "remote_video_consumers_count": len(rx_consumers),
        "video_packets_received": int(m.get("rx_video_delta") if m.get("rx_video_delta") is not None else r_tel.get("inbound_video_packets") or 0),
        "video_bytes_received": _unavail(m.get("rx_video_bytes_delta") if m.get("rx_video_bytes_delta") is not None else r_tel.get("inbound_video_bytes"), "stats_unavailable", unavail, "receiver.video_bytes_received"),
        "video_frames_received": int(m.get("frames_received_delta") if m.get("frames_received_delta") is not None else r_tel.get("frames_received") or 0),
        "video_frames_decoded": int(m.get("frames_decoded_delta") if m.get("frames_decoded_delta") is not None else r_tel.get("frames_decoded") or 0),
        "video_frames_dropped": int(m.get("frames_dropped_delta") if m.get("frames_dropped_delta") is not None else r_tel.get("frames_dropped") or 0),
        "video_frames_presented": v_meas.get("videoFramesPresented", v_meas.get("rvfcCount")),
        "video_width": rx_w,
        "video_height": rx_h,
        "video_fps": rx_fps,
        "video_resolution": rx_res,
        "video_element_attached": bool(v_meas.get("videoElementAttached", v_meas.get("videoFound"))),
        "video_element_visible": bool(v_meas.get("videoElementVisible", False)),
        "video_track_enabled": v_meas.get("videoTrackEnabled"),
        "video_track_muted": v_meas.get("videoTrackMuted"),
        "avatar_displayed": bool(v_meas.get("avatarDisplayed", not bool(v_meas.get("videoFound")))),
        "camera_indicator_state": v_meas.get("cameraIndicatorState", "unknown"),
        "pixel_motion_detected": v_meas.get("pixelMotionDetected"),
        "black_frame_detected": bool(v_meas.get("isBlackScreen")) if v_meas.get("videoFound") else None,
        "frozen_frame_detected": (v_reason == "FROZEN_VIDEO_DETECTED") if v_meas.get("videoFound") else None,
        "frame_mad": v_meas.get("frameMad"),
        "avg_rgb": v_meas.get("avgRgb"),
        "audio_packets_received": int(m.get("rx_audio_delta") if m.get("rx_audio_delta") is not None else r_tel.get("inbound_audio_packets") or 0),
        "audio_signal_verified": bool(a_ok) if audio_verdict else None,
        "audio_playback_verified": bool(a_ok) if audio_verdict else None,
        "audio_rms": a_meas.get("maxRms"),
        "audio_dominant_hz": a_meas.get("dominantHz"),
    }
    network_diag = {
        "media_rtt_ms": m.get("media_rtt_ms") if m.get("media_rtt_ms") is not None else r_tel.get("media_rtt_ms"),
        "inbound_video_jitter_ms": m.get("inbound_video_jitter_ms") if m.get("inbound_video_jitter_ms") is not None else r_tel.get("inbound_video_jitter_ms"),
        "inbound_video_lost_delta": int(m.get("inbound_video_lost_delta") or 0),
        "icmp_probe": net_probe,
    }
    total_fields = len(sender_diag) + len(receiver_diag)
    present_fields = total_fields - len([k for k in unavail if k.startswith(("sender.", "receiver."))])
    completeness_pct = round((present_fields / total_fields) * 100.0, 1) if total_fields else 0.0
    return {
        "sender": sender_diag,
        "media_server": media_server_diag,
        "receiver": receiver_diag,
        "network": network_diag,
        "unavailable_reasons": unavail,
        "evidence_completeness_pct": completeness_pct,
        "host_infra_healthy": host_resources.get("infra_healthy") if isinstance(host_resources, dict) else None,
    }


def classify_media_failure(
    diagnostics: Dict[str, Any],
    video_verdict: Optional[Dict[str, Any]],
    audio_verdict: Optional[Dict[str, Any]],
    *,
    net_probe: Optional[Dict[str, Any]] = None,
    require_net_probe: bool = False,
    host_resources: Optional[Dict[str, Any]] = None,
    check_video: bool = True,
    check_audio: bool = True,
) -> Tuple[str, str]:
    """Evidence-based QA-03 classifier separating APP_DEFECT from harness, infra, netem, and INCONCLUSIVE."""
    v = video_verdict or {}
    a = audio_verdict or {}
    v_ok = (not check_video) or v.get("status") in ("PASS", "INTENTIONALLY_OFF", "POLICY_SUPPRESSED", "SKIPPED")
    a_ok = (not check_audio) or a.get("status") in ("PASS", "INTENTIONALLY_MUTED", "SKIPPED")
    if v_ok and a_ok:
        return ("PASS", "NONE")

    if isinstance(host_resources, dict) and host_resources.get("infra_healthy") is False:
        return ("FAIL", "INFRASTRUCTURE_ERROR")

    if require_net_probe and isinstance(net_probe, dict):
        if net_probe.get("verified_effective") is False or net_probe.get("clean") is False:
            return ("FAIL", "NETWORK_SIMULATION_ERROR")

    s = diagnostics.get("sender") or {}
    r = diagnostics.get("receiver") or {}

    if not v_ok:
        v_reason = v.get("failure_reason")
        # Harness/camera never initialized on sender side
        if s.get("camera_requested") is False or s.get("camera_click_succeeded") is False:
            return ("FAIL", "TEST_HARNESS_ERROR")
        if s.get("camera_permission") == "denied":
            return ("FAIL", "TEST_HARNESS_ERROR")
        if (
            s.get("camera_track_ready_state") in ("ended", None)
            and not s.get("video_producer_created")
            and int(s.get("video_packets_sent") or 0) == 0
            and s.get("camera_click_succeeded") is None
        ):
            return ("FAIL", "TEST_HARNESS_ERROR")

        # Video element exists & visible, yet pixel probe produced no MAD measurement
        if (
            v_reason in ("FROZEN_VIDEO_DETECTED", "BLACK_SCREEN_DETECTED")
            and r.get("video_element_attached") is True
            and r.get("video_element_visible") is True
            and r.get("frame_mad") is None
        ):
            return ("INCONCLUSIVE", "INCONCLUSIVE")

        # Packets sent & received yet missing/avatar/black/frozen/wrong source -> genuine APP_DEFECT
        if int(s.get("video_packets_sent") or 0) > 0 and int(r.get("video_packets_received") or 0) > 0:
            if (
                not r.get("video_element_attached")
                or r.get("avatar_displayed")
                or int(r.get("video_frames_decoded") or 0) == 0
                or v_reason in ("REMOTE_VIDEO_MISSING", "BLACK_SCREEN_DETECTED", "FROZEN_VIDEO_DETECTED", "WRONG_PARTICIPANT_SOURCE", "ZERO_DECODED_FRAMES", "ZERO_DIMENSIONS_OR_NOT_READY")
            ):
                return ("FAIL", "APP_DEFECT")

        # Sender actively sending video packets but receiver gets zero -> SFU/transport APP_DEFECT
        if int(s.get("video_packets_sent") or 0) > 0 and int(r.get("video_packets_received") or 0) == 0:
            return ("FAIL", "APP_DEFECT")

        # Camera button succeeded and permission granted, yet Konn3ct never created a producer
        if s.get("camera_click_succeeded") is True and s.get("video_producer_created") is False:
            return ("FAIL", "APP_DEFECT")

        # Missing sender+receiver packet telemetry prevents honest attribution
        if int(s.get("video_packets_sent") or 0) == 0 and int(r.get("video_packets_received") or 0) == 0:
            return ("INCONCLUSIVE", "INCONCLUSIVE")

        return ("FAIL", "APP_DEFECT")

    # Audio-only failure attribution
    a_cls = str(a.get("classification") or "")
    if "Probe Unavailable" in a_cls:
        return ("INCONCLUSIVE", "INCONCLUSIVE")
    return ("FAIL", "APP_DEFECT")


def format_diag_summary(diag: Optional[Dict[str, Any]]) -> str:
    """Compact one-line diagnostic summary embedded in check details for instant root-cause reading."""
    if not diag:
        return ""
    s = diag.get("sender") or {}
    r = diag.get("receiver") or {}
    n = diag.get("network") or {}
    layers = s.get("active_simulcast_layers") or []
    layer_str = ",".join(f"{ly.get('rid') or '?'}:{ly.get('width', 0)}x{ly.get('height', 0)}" for ly in layers[:3]) or "none"
    rtt = n.get("media_rtt_ms")
    rtt_s = f"{rtt:.0f}ms" if isinstance(rtt, (int, float)) else "n/a"
    return (
        f"camReq={s.get('camera_requested')}/clk={s.get('camera_click_succeeded')}/prod={s.get('video_producer_created')} "
        f"txVid+={s.get('video_packets_sent')} rxVid+={r.get('video_packets_received')} "
        f"dec+={r.get('video_frames_decoded')} drop+={r.get('video_frames_dropped')} "
        f"rvfc={r.get('video_frames_presented')} mad={r.get('frame_mad')} res={r.get('video_resolution')} "
        f"layers=[{layer_str}] attached={r.get('video_element_attached')} avatar={r.get('avatar_displayed')} "
        f"camInd={r.get('camera_indicator_state')} mediaRtt={rtt_s}"
    )
