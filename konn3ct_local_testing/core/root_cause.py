"""Evidence-based 9-stage media delivery root-cause localisation (QA-14).

Evaluates the delivery pipeline strictly from observed telemetry and explicitly marks
conclusions as hypotheses (never claiming conclusive proof without complete evidence).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

PIPELINE_STAGES: List[str] = [
    "camera_capture",
    "encoding",
    "producer_publication",
    "sfu_reception",
    "sfu_forwarding",
    "receiver_reception",
    "video_decoding",
    "video_rendering",
    "visible_moving_video",
]


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _num_or_none(val: Any) -> Optional[float]:
    if _is_num(val):
        return float(val)
    return None


def localize_root_cause(
    sender_diag: Optional[Dict[str, Any]] = None,
    receiver_diag: Optional[Dict[str, Any]] = None,
    sfu_diag: Optional[Dict[str, Any]] = None,
    network_diag: Optional[Dict[str, Any]] = None,
    ui_state: Optional[Dict[str, Any]] = None,
    video_verdict: Optional[Dict[str, Any]] = None,
    audio_verdict: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Identifies the first failed or unverified stage in the 9-stage media pipeline."""
    s = sender_diag or {}
    r = receiver_diag or {}
    sfu = sfu_diag or {}
    net = network_diag or {}
    ui = ui_state or {}
    vv = video_verdict or {}
    av = audio_verdict or {}

    confirmed: List[str] = []
    missing: List[str] = []

    cam_req = s.get("camera_requested")
    cam_clk = s.get("camera_click_succeeded")
    cam_perm = s.get("camera_permission")
    cam_en = s.get("camera_enabled", s.get("camera_track_enabled"))
    cam_state = s.get("camera_track_ready_state")
    frames_enc = _num_or_none(s.get("video_frames_encoded"))
    tx_pkts = _num_or_none(s.get("video_packets_sent"))
    prod_created = s.get("video_producer_created")

    sfu_rx = _num_or_none(
        sfu["producer_packets_received"] if sfu.get("producer_packets_received") is not None else sfu.get("packets_received")
    )
    sfu_fwd = _num_or_none(
        sfu["consumer_packets_sent"] if sfu.get("consumer_packets_sent") is not None else sfu.get("packets_forwarded")
    )
    sfu_status = str(sfu.get("sfu_api_status") or "UNAVAILABLE")

    rx_pkts = _num_or_none(r.get("video_packets_received"))
    rx_dec = _num_or_none(r.get("video_frames_decoded"))
    rx_attached = r.get("video_element_attached")
    rx_visible = r.get("video_element_visible")
    rx_avatar = r.get("avatar_displayed")
    cam_ind = str(ui.get("camera_indicator_state") or r.get("camera_indicator_state") or "unknown").lower()
    pixel_motion = r.get("pixel_motion_detected")
    black_det = r.get("black_frame_detected")
    frozen_det = r.get("frozen_frame_detected")
    frame_mad = _num_or_none(r.get("frame_mad"))

    if sfu_status in ("UNAVAILABLE", "skipped_no_api_key", "not_queried", "auth_error", "error"):
        missing.append(f"SFU server-side metrics unavailable ({sfu_status})")
    if frames_enc is None:
        missing.append("sender video_frames_encoded unavailable")
    if rx_dec is None:
        missing.append("receiver video_frames_decoded unavailable")
    if net.get("icmp_probe") is None:
        missing.append("attributable NetEm ICMP probe unavailable")

    # Rule 1: Camera unavailable / permission denied / click failed
    if cam_req is False or cam_clk is False or cam_perm == "denied" or cam_state == "ended":
        confirmed.append(
            f"camera_requested={cam_req}, click_ok={cam_clk}, permission={cam_perm}, ready_state={cam_state}"
        )
        return {
            "first_failed_stage": "camera_capture",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Camera unavailable, permission denied, or toggle failed before media publication.",
            "suspected_component": "Device, permissions or test harness",
            "alternative_explanations": [
                "UI camera toggle button selector changed or was obscured by an overlay.",
                "Browser fake media device failed to initialize inside isolated namespace.",
            ],
            "confidence": "HIGH" if (cam_perm == "denied" or cam_clk is False) else "MEDIUM",
            "missing_evidence": missing,
            "recommended_owner": "QA Automation / DevOps",
            "conclusive": False,
        }

    # Rule 2: Camera active but no encoded frames
    if cam_en is True and cam_state == "live" and frames_enc is not None and frames_enc <= 0:
        confirmed.append(f"camera track live/enabled but video_frames_encoded={frames_enc}")
        return {
            "first_failed_stage": "encoding",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Video capture active but browser encoder produced zero frames.",
            "suspected_component": "Capture or encoder",
            "alternative_explanations": [
                "Synthetic Y4M fixture EOF or invalid frame header.",
                "Encoder suspended due to CPU starvation or zero send bitrate allocation.",
            ],
            "confidence": "MEDIUM",
            "missing_evidence": missing,
            "recommended_owner": "Application Engineering (WebRTC)",
            "conclusive": False,
        }

    # Rule 3: Frames encoded but no transmitted packets (or producer not created)
    if (frames_enc is not None and frames_enc > 0 and tx_pkts is not None and tx_pkts <= 0) or (
        cam_clk is True and prod_created is False
    ):
        confirmed.append(f"frames_encoded={frames_enc}, tx_packets={tx_pkts}, producer_created={prod_created}")
        return {
            "first_failed_stage": "producer_publication",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Local video frames/camera ready but producer did not transmit RTP packets.",
            "suspected_component": "Sender publication",
            "alternative_explanations": [
                "mediasoup sendTransport not connected when camera toggled ON.",
                "Video producer paused immediately by adaptation controller.",
            ],
            "confidence": "HIGH" if prod_created is False else "MEDIUM",
            "missing_evidence": missing,
            "recommended_owner": "Application Engineering (WebRTC / Client)",
            "conclusive": False,
        }

    # Rule 4: Sender transmitting but SFU not receiving (or receiver gets 0 when SFU unavailable)
    if tx_pkts is not None and tx_pkts > 0:
        if sfu_rx is not None and sfu_rx <= 0:
            confirmed.append(f"sender tx_packets={tx_pkts} but SFU producer_packets_received={sfu_rx}")
            return {
                "first_failed_stage": "sfu_reception",
                "pipeline_stages": PIPELINE_STAGES,
                "confirmed_observations": confirmed,
                "suspected_cause": "Sender transmitted video RTP packets, but SFU reported zero received.",
                "suspected_component": "Network or transport",
                "alternative_explanations": [
                    "ICE/DTLS send transport dropped under NetEm/firewall rule.",
                    "UDP buffer drop or TURN relay failure.",
                ],
                "confidence": "HIGH",
                "missing_evidence": missing,
                "recommended_owner": "DevOps / Infrastructure",
                "conclusive": False,
            }
        if sfu_rx is None and rx_pkts is not None and rx_pkts <= 0:
            confirmed.append(f"sender tx_packets={tx_pkts}, receiver rx_packets={rx_pkts}, SFU metrics={sfu_status}")
            return {
                "first_failed_stage": "sfu_reception",
                "pipeline_stages": PIPELINE_STAGES,
                "confirmed_observations": confirmed,
                "suspected_cause": "Sender transmitted video RTP packets but receiver received zero (SFU reception vs forwarding unverified).",
                "suspected_component": "Network, transport, or media server",
                "alternative_explanations": [
                    "Receiver never subscribed / created a consumer for the video producer.",
                    "NetEm or staging firewall blocked UDP path between sender/SFU/receiver.",
                ],
                "confidence": "MEDIUM",
                "missing_evidence": missing,
                "recommended_owner": "Backend Engineering (SFU) / DevOps",
                "conclusive": False,
            }

    # Rule 5: SFU receiving but not forwarding
    if sfu_rx is not None and sfu_rx > 0 and sfu_fwd is not None and sfu_fwd <= 0:
        confirmed.append(f"SFU received {sfu_rx} packets but forwarded {sfu_fwd} to consumer")
        return {
            "first_failed_stage": "sfu_forwarding",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "SFU received producer packets but did not forward them to receiver consumer.",
            "suspected_component": "Media server or subscription",
            "alternative_explanations": [
                "Consumer paused by server-side bandwidth policy or client Audio-Only mode.",
                "Missing preferred/current spatial layer selection.",
            ],
            "confidence": "HIGH",
            "missing_evidence": missing,
            "recommended_owner": "Backend Engineering (Mediasoup SFU)",
            "conclusive": False,
        }

    # Rule 6: Receiver receiving packets but not decoding frames
    if rx_pkts is not None and rx_pkts > 0 and rx_dec is not None and rx_dec <= 0:
        confirmed.append(f"receiver rx_packets={rx_pkts} but video_frames_decoded={rx_dec}")
        return {
            "first_failed_stage": "video_decoding",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Video RTP packets arrived at receiver, but decoder produced zero frames.",
            "suspected_component": "Decoder or keyframe recovery",
            "alternative_explanations": [
                "PLI/keyframe request was rate-limited or not answered after interruption.",
                "Codec mismatch or corrupt incomplete frame fragments from packet loss.",
            ],
            "confidence": "HIGH",
            "missing_evidence": missing,
            "recommended_owner": "Application Engineering (WebRTC / SFU)",
            "conclusive": False,
        }

    # Rule 7: Frames decoded (or packets arriving) but remote video element missing / avatar displayed
    if ((rx_dec is not None and rx_dec > 0) or (rx_pkts is not None and rx_pkts > 0)) and (
        rx_attached is False or rx_avatar is True or vv.get("failure_reason") == "REMOTE_VIDEO_MISSING"
    ):
        confirmed.append(
            f"rx_packets={rx_pkts}, frames_decoded={rx_dec}, video_attached={rx_attached}, avatar_displayed={rx_avatar}"
        )
        return {
            "first_failed_stage": "video_rendering",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Video media arrived/decoded on receiver, but UI did not attach/mount a visible remote <video> tile.",
            "suspected_component": "Frontend attachment or synchronisation",
            "alternative_explanations": [
                "Stale participant camera-state snapshot prevented <video> tile mounting.",
                "Cross-pod signaling race left client UI showing grey avatar while WebRTC consumer remained live.",
                "Dynamic video element remount failed to bind srcObject track.",
            ],
            "confidence": "HIGH" if (rx_dec and rx_dec > 0) else "MEDIUM",
            "missing_evidence": missing,
            "recommended_owner": "Frontend / Application Engineering",
            "conclusive": False,
        }

    # Rule 8: Visible video remains black or static/frozen
    if rx_attached is True and rx_visible is True and (black_det is True or frozen_det is True or pixel_motion is False):
        if frame_mad is None:
            confirmed.append("video element attached & visible, but frame_mad pixel metric is unavailable")
            return {
                "first_failed_stage": "visible_moving_video",
                "pipeline_stages": PIPELINE_STAGES,
                "confirmed_observations": confirmed,
                "suspected_cause": "Pixel motion measurement unavailable — cannot confirm whether video was frozen.",
                "suspected_component": "Test harness pixel probe",
                "alternative_explanations": [
                    "Canvas drawImage blocked or returned empty frame during capture.",
                ],
                "confidence": "LOW",
                "missing_evidence": missing + ["frame_mad pixel delta"],
                "recommended_owner": "QA Automation",
                "conclusive": False,
            }
        confirmed.append(f"video visible, black={black_det}, frozen={frozen_det}, frame_mad={frame_mad}")
        return {
            "first_failed_stage": "visible_moving_video",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Remote <video> element is visible but frames are black or static (no motion).",
            "suspected_component": "Rendering or media recovery",
            "alternative_explanations": [
                "Decoder stalled awaiting keyframe/PLI after transient drop.",
                "MediaStreamTrack muted or ended without UI fallback.",
            ],
            "confidence": "HIGH",
            "missing_evidence": missing,
            "recommended_owner": "Application Engineering (WebRTC / Frontend)",
            "conclusive": False,
        }

    # Rule 9: Live video rendered while UI shows camera-off indicator
    if rx_attached is True and pixel_motion is True and cam_ind == "off":
        confirmed.append("live moving remote video detected while UI camera indicator shows 'off'")
        return {
            "first_failed_stage": "visible_moving_video",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": "Participant camera indicator state is inconsistent with live rendered video.",
            "suspected_component": "Participant-state inconsistency",
            "alternative_explanations": [
                "Delayed signaling update or stale participant snapshot in UI store.",
            ],
            "confidence": "HIGH",
            "missing_evidence": missing,
            "recommended_owner": "Frontend / Signaling Engineering",
            "conclusive": False,
        }

    # Fallback: audio failure or healthy/unknown
    a_cls = str(av.get("classification") or "")
    if av.get("status") == "FAIL":
        confirmed.append(f"audio check failed: {a_cls}")
        owner = "Application Engineering (Audio)"
        comp = "Audio pipeline"
        if "RTC-FM-004" in a_cls:
            comp = "Sender audio producer (RTC-FM-004)"
        elif "RTC-FM-005" in a_cls:
            comp = "Receiver audio playback (RTC-FM-005)"
        elif "SFU" in a_cls:
            comp = "SFU audio forwarding"
            owner = "Backend Engineering (SFU)"
        return {
            "first_failed_stage": "audio_delivery",
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": confirmed,
            "suspected_cause": f"Audio verification failed: {a_cls}",
            "suspected_component": comp,
            "alternative_explanations": [
                "Browser AudioContext suspended or element play() aborted.",
                "Audio producer paused/ended during reconnect.",
            ],
            "confidence": "MEDIUM",
            "missing_evidence": missing,
            "recommended_owner": owner,
            "conclusive": False,
        }

    if vv.get("status") in ("PASS", "INTENTIONALLY_OFF", "POLICY_SUPPRESSED", "SKIPPED") and av.get("status") in (
        "PASS", "INTENTIONALLY_MUTED", "SKIPPED",
    ):
        return {
            "first_failed_stage": None,
            "pipeline_stages": PIPELINE_STAGES,
            "confirmed_observations": ["All checked media delivery stages satisfied expectations."],
            "suspected_cause": None,
            "suspected_component": "NONE",
            "alternative_explanations": [],
            "confidence": "HIGH",
            "missing_evidence": missing,
            "recommended_owner": None,
            "conclusive": False,
        }

    return {
        "first_failed_stage": "unknown",
        "pipeline_stages": PIPELINE_STAGES,
        "confirmed_observations": confirmed or [f"video_status={vv.get('status')}, audio_status={av.get('status')}"],
        "suspected_cause": "Insufficient diagnostic evidence to pinpoint exact delivery stage.",
        "suspected_component": "INCONCLUSIVE",
        "alternative_explanations": ["Telemetry unavailable or scenario failed outside video/audio pipeline."],
        "confidence": "LOW",
        "missing_evidence": missing,
        "recommended_owner": "QA Automation / Engineering Triage",
        "conclusive": False,
    }
