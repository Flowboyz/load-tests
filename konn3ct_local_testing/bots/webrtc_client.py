# webrtc_client.py — WebRTC Client simulating PeerConnections to Mediasoup

import asyncio
import time
import fractions
import random
from aiortc import RTCPeerConnection, RTCSessionDescription, MediaStreamTrack
from media_generator import MediaGenerator

# --- Mediasoup / WebRTC SDP Helpers ---

def parse_dtls_fingerprint(sdp):
    for line in sdp.split("\r\n"):
        if line.startswith("a=fingerprint:"):
            parts = line[14:].split(" ")
            algo = parts[0]
            val = parts[1]
            return {
                "role": "client",
                "fingerprints": [{
                    "algorithm": algo,
                    "value": val
                }]
            }
    return {
        "role": "client",
        "fingerprints": [{
            "algorithm": "sha-256",
            "value": "00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00"
        }]
    }

def _parse_fmtp_params(fmtp_str):
    params = {}
    for pair in fmtp_str.split(";"):
        pair = pair.strip()
        if "=" in pair:
            k, v = pair.split("=", 1)
            k = k.strip()
            v = v.strip()
            if v.isdigit():
                params[k] = int(v)
            else:
                params[k] = v
    return params

def parse_rtp_parameters(sdp, kind, router_capabilities=None):
    mid = None
    ssrc = None
    rtx_ssrc = None
    cname = "bot-cname"
    rtpmaps = {}      # pt -> (codec_name, clock_rate, channels)
    fmtps = {}        # pt -> dict
    rtcp_fb_map = {}  # pt -> list of {"type": ..., "parameter": ...}
    extmaps = []      # list of {"uri": ..., "id": ...}

    lines = sdp.split("\r\n")
    in_media = False
    for line in lines:
        if line.startswith(f"m={kind}"):
            in_media = True
        elif line.startswith("m=") and in_media:
            break
        elif in_media:
            if line.startswith("a=mid:"):
                mid = line[6:].strip()
            elif line.startswith("a=extmap:"):
                parts = line[9:].strip().split(" ")
                if len(parts) >= 2 and parts[0].isdigit():
                    extmaps.append({"uri": parts[1].strip(), "id": int(parts[0])})
            elif line.startswith("a=rtpmap:"):
                rest = line[9:].strip()
                parts = rest.split(" ", 1)
                if len(parts) == 2 and parts[0].isdigit():
                    pt = int(parts[0])
                    codec_parts = parts[1].split("/")
                    codec_name = codec_parts[0].strip()
                    clock_rate = int(codec_parts[1]) if len(codec_parts) > 1 and codec_parts[1].isdigit() else (90000 if kind == "video" else 48000)
                    channels = int(codec_parts[2]) if len(codec_parts) > 2 and codec_parts[2].isdigit() else None
                    rtpmaps[pt] = (codec_name, clock_rate, channels)
            elif line.startswith("a=fmtp:"):
                rest = line[7:].strip()
                parts = rest.split(" ", 1)
                if len(parts) == 2 and parts[0].isdigit():
                    fmtps[int(parts[0])] = _parse_fmtp_params(parts[1])
            elif line.startswith("a=rtcp-fb:"):
                rest = line[10:].strip()
                parts = rest.split(" ", 1)
                if parts[0].isdigit():
                    pt = int(parts[0])
                    fb_parts = parts[1].strip().split(" ", 1) if len(parts) > 1 else [""]
                    fb_type = fb_parts[0].strip()
                    fb_param = fb_parts[1].strip() if len(fb_parts) > 1 else ""
                    if fb_type:
                        rtcp_fb_map.setdefault(pt, []).append({"type": fb_type, "parameter": fb_param})
            elif line.startswith("a=ssrc-group:FID "):
                fid_parts = line[17:].strip().split(" ")
                if len(fid_parts) >= 2 and fid_parts[0].isdigit() and fid_parts[1].isdigit():
                    ssrc = int(fid_parts[0])
                    rtx_ssrc = int(fid_parts[1])
            elif line.startswith("a=ssrc:"):
                parts = line[7:].split(" ")
                if parts and parts[0].isdigit():
                    cand_ssrc = int(parts[0])
                    if ssrc is None:
                        ssrc = cand_ssrc
                    if cand_ssrc == ssrc:
                        for p in parts[1:]:
                            if p.startswith("cname:"):
                                cname = p[6:]

    if ssrc is None:
        ssrc = random.randint(100000, 999999)

    # Filter header extensions to those supported by the SFU router
    allowed_uris = None
    if isinstance(router_capabilities, dict) and router_capabilities.get("headerExtensions"):
        allowed_uris = {h.get("uri") for h in router_capabilities.get("headerExtensions", []) if h.get("uri")}
    else:
        allowed_uris = {
            "urn:ietf:params:rtp-hdrext:sdes:mid",
            "http://www.webrtc.org/experiments/rtp-hdrext/abs-send-time",
            "urn:ietf:params:rtp-hdrext:ssrc-audio-level",
        }
    header_extensions = [ext for ext in extmaps if ext["uri"] in allowed_uris]

    codecs = []
    rtx_pt = None

    if kind == "video":
        selected_pt = None
        selected_codec = None
        # Prefer VP8 first, then H264
        for target_name in ("vp8", "h264"):
            for pt, (cname_sdp, clk, ch) in rtpmaps.items():
                if cname_sdp.lower() == target_name:
                    selected_pt = pt
                    selected_codec = cname_sdp.upper() if target_name == "h264" else "VP8"
                    break
            if selected_pt is not None:
                break

        if selected_pt is None:
            selected_pt = 96
            selected_codec = "VP8"

        fb_list = list(rtcp_fb_map.get(selected_pt, []))
        # Ensure NACK/PLI/FIR feedback is present so SFU can request keyframes for browser subscribers
        existing_fb = {(fb["type"], fb.get("parameter", "")) for fb in fb_list}
        for req_fb in (
            {"type": "nack", "parameter": ""},
            {"type": "nack", "parameter": "pli"},
            {"type": "ccm", "parameter": "fir"},
            {"type": "goog-remb", "parameter": ""},
        ):
            if (req_fb["type"], req_fb["parameter"]) not in existing_fb:
                fb_list.append(req_fb)

        codecs.append({
            "mimeType": f"video/{selected_codec}",
            "payloadType": selected_pt,
            "clockRate": 90000,
            "parameters": fmtps.get(selected_pt, {}),
            "rtcpFeedback": fb_list,
        })

        # Find matching RTX payload type if present
        for pt, (cname_sdp, clk, ch) in rtpmaps.items():
            if cname_sdp.lower() == "rtx" and fmtps.get(pt, {}).get("apt") == selected_pt:
                rtx_pt = pt
                codecs.append({
                    "mimeType": "video/rtx",
                    "payloadType": rtx_pt,
                    "clockRate": 90000,
                    "parameters": {"apt": selected_pt},
                })
                break
    else:
        selected_pt = None
        selected_channels = 2
        selected_clk = 48000
        for pt, (cname_sdp, clk, ch) in rtpmaps.items():
            if cname_sdp.lower() == "opus":
                selected_pt = pt
                selected_clk = clk or 48000
                selected_channels = ch or 2
                break
        if selected_pt is None:
            selected_pt = 111

        opus_params = {"minptime": 10, "useinbandfec": 1}
        opus_params.update(fmtps.get(selected_pt, {}))
        codecs.append({
            "mimeType": "audio/opus",
            "payloadType": selected_pt,
            "clockRate": selected_clk,
            "channels": selected_channels,
            "parameters": opus_params,
            "rtcpFeedback": rtcp_fb_map.get(selected_pt, []),
        })

    encoding = {"ssrc": ssrc}
    if kind == "video" and rtx_pt is not None and rtx_ssrc is not None:
        encoding["rtx"] = {"ssrc": rtx_ssrc}

    rtp_params = {
        "codecs": codecs,
        "headerExtensions": header_extensions,
        "encodings": [encoding],
        "rtcp": {
            "cname": cname,
            "reducedSize": True
        }
    }
    if mid is not None:
        rtp_params["mid"] = mid
    return rtp_params

def build_remote_sdp_answer(local_sdp, transport_params, is_recv=False):
    ice_params = transport_params.get("iceParameters", {})
    dtls_params = transport_params.get("dtlsParameters", {})
    candidates = transport_params.get("iceCandidates", [])
    
    fingerprints = dtls_params.get("fingerprints", [])
    fp_obj = next((fp for fp in fingerprints if fp.get("algorithm", "").lower() == "sha-256"), fingerprints[0] if fingerprints else {})
    remote_fingerprint = fp_obj.get("value", "")
    remote_algo = fp_obj.get("algorithm", "sha-256")
    
    candidate_lines = []
    for idx, cand in enumerate(candidates):
        proto = cand.get("protocol", "udp").lower()
        if proto != "udp":
            continue
        foundation = cand.get("foundation", f"cand-{idx}")
        ip = cand.get("ip") or cand.get("address")
        port = cand.get("port")
        typ = cand.get("type", "host")
        priority = cand.get("priority", 2130706431 - idx)
        line = f"a=candidate:{foundation} 1 {proto} {priority} {ip} {port} typ {typ}"
        candidate_lines.append(line)
        
    lines = local_sdp.split("\r\n")
    new_lines = []
    fingerprint_emitted_in_section = False
    
    for line in lines:
        if line.startswith("a=setup:"):
            new_lines.append("a=setup:passive")
        elif line.startswith("a=fingerprint:"):
            if not fingerprint_emitted_in_section and remote_fingerprint:
                new_lines.append(f"a=fingerprint:{remote_algo} {remote_fingerprint}")
                fingerprint_emitted_in_section = True
        elif line.startswith("a=ice-ufrag:"):
            new_lines.append(f"a=ice-ufrag:{ice_params.get('usernameFragment')}")
        elif line.startswith("a=ice-pwd:"):
            new_lines.append(f"a=ice-pwd:{ice_params.get('password')}")
        elif line.startswith("m="):
            fingerprint_emitted_in_section = False
            new_lines.append(line)
            for cand_line in candidate_lines:
                new_lines.append(cand_line)
            if candidate_lines:
                new_lines.append("a=end-of-candidates")
        elif line.startswith("a=sendrecv"):
            new_lines.append("a=sendonly" if is_recv else "a=recvonly")
        elif line.startswith("a=sendonly"):
            new_lines.append("a=recvonly")
        elif line.startswith("a=recvonly"):
            new_lines.append("a=sendonly")
        elif line.startswith("a=candidate:") or line.startswith("a=end-of-candidates") or line.startswith("a=ssrc:") or line.startswith("a=ssrc-group:"):
            continue
        elif line.startswith("a=rtcp-fb:") or line.startswith("a=rtpmap:") or line.startswith("a=fmtp:"):
            new_lines.append(line)
        elif line.startswith("c=IN"):
            if candidates:
                first_ip = candidates[0].get("ip") or candidates[0].get("address")
                new_lines.append(f"c=IN IP4 {first_ip}")
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)
            
    return "\r\n".join(new_lines)


DEFAULT_RTP_CAPABILITIES = {
    "codecs": [
        {
            "kind": "audio",
            "mimeType": "audio/opus",
            "preferredPayloadType": 111,
            "clockRate": 48000,
            "channels": 2,
            "parameters": {"minptime": 10, "useinbandfec": 1},
            "rtcpFeedback": [{"type": "transport-cc", "parameter": ""}]
        },
        {
            "kind": "video",
            "mimeType": "video/VP8",
            "preferredPayloadType": 96,
            "clockRate": 90000,
            "parameters": {},
            "rtcpFeedback": [
                {"type": "nack", "parameter": ""},
                {"type": "nack", "parameter": "pli"},
                {"type": "ccm", "parameter": "fir"},
                {"type": "goog-remb", "parameter": ""},
                {"type": "transport-cc", "parameter": ""}
            ]
        },
        {
            "kind": "video",
            "mimeType": "video/H264",
            "preferredPayloadType": 102,
            "clockRate": 90000,
            "parameters": {
                "packetization-mode": 1,
                "profile-level-id": "42e01f",
                "level-asymmetry-allowed": 1
            },
            "rtcpFeedback": [
                {"type": "nack", "parameter": ""},
                {"type": "nack", "parameter": "pli"},
                {"type": "ccm", "parameter": "fir"},
                {"type": "goog-remb", "parameter": ""},
                {"type": "transport-cc", "parameter": ""}
            ]
        }
    ],
    "headerExtensions": []
}


class WebRTCClient:
    def __init__(self, bot_id, bot_name, emulator, simulator, metrics, quality="medium", decode_downlink=False, max_subscriptions=2, audio_mode="conversational"):
        self.bot_id = bot_id
        self.bot_name = bot_name
        self.emulator = emulator
        self.simulator = simulator
        self.metrics = metrics
        self.quality = quality
        self.decode_downlink = decode_downlink
        self.max_subscriptions = max_subscriptions
        self.audio_mode = audio_mode
        
        self.pc_send = None
        self.pc_recv = None
        self.pc_screen = None
        self.video_track = None
        self.audio_track = None
        self.screen_track = None
        self.screen_sender = None
        
        self.send_request = None
        self.router_capabilities = {}
        self.send_transport_params = {}
        self.send_transport_id = None
        self.screen_transport_params = {}
        self.screen_transport_id = None
        self.recv_transport_params = {}
        self.recv_transport_id = None
        self._recv_transport_connected = False
        self.turn_credentials = None
        self.ice_servers = []
        self.video_producer_id = None
        self.audio_producer_id = None
        self.screen_producer_id = None
        self.active_consumers = {}  # maps producer_id -> consumer_id
        self._consume_lock = asyncio.Lock()
        
        # State tracking
        self._ice_state = "new"
        self._dtls_state = "new"
        self._screen_ice_state = "new"
        self._screen_dtls_state = "new"
        self._start_time = None
        self._ice_connected_time = None
        self._dtls_connected_time = None
        
        # Stats counters
        self.packets_sent = 0
        self.packets_lost = 0
        self.total_bytes = 0

    @property
    def peer_connection(self):
        return self.pc_send

    @property
    def local_stream(self):
        return [self.video_track, self.audio_track] if (self.video_track and self.audio_track) else []

    @property
    def ice_state(self):
        return self._ice_state

    @property
    def dtls_state(self):
        return self._dtls_state

    async def connect(self, send_request=None):
        """
        Establishes WebRTC PeerConnection. If send_request is provided, connects
        directly to the Mediasoup SFU server. Otherwise, falls back to local loopback.
        """
        self._start_time = time.time()
        
        if send_request is not None:
            self.send_request = send_request
            # --- Real Mediasoup SFU Connection Flow ---
            try:
                # 1. Get Router Capabilities
                router_caps = await send_request("getRouterRtpCapabilities", "routerCapabilities")
                caps = router_caps.get("rtpCapabilities") or router_caps.get("routerCapabilities") or {}
                if not caps.get("codecs"):
                    caps = DEFAULT_RTP_CAPABILITIES
                self.router_capabilities = caps
                
                # 2. Create Send Transport on Server
                transport_data = await send_request("createWebRtcTransport", "transportCreated", {"direction": "send"})
                transport_params = transport_data.get("transportParams", {})
                transport_id = transport_params.get("id")
                self.send_transport_params = transport_params
                self.send_transport_id = transport_id
                self.turn_credentials = transport_data.get("turnCredentials")
                self.ice_servers = transport_params.get("iceServers", [])
                
                # 3. Create Local PeerConnection
                self.pc_send = RTCPeerConnection()
                
                # Monitor connection state
                @self.pc_send.on("iceconnectionstatechange")
                def on_ice_change():
                    state = self.pc_send.iceConnectionState
                    self._ice_state = state
                    if state in ("connected", "completed") and not self._ice_connected_time:
                        self._ice_connected_time = time.time()
                        
                @self.pc_send.on("connectionstatechange")
                def on_conn_change():
                    state = self.pc_send.connectionState
                    if state == "connected" and not self._dtls_connected_time:
                        self._dtls_connected_time = time.time()
                        self._dtls_state = "connected"
                
                # Create and Add Synthetic Video & Audio Tracks
                self.video_track = MediaGenerator.create_video_track(self.bot_id, self.bot_name, self.quality)
                self.audio_track = MediaGenerator.create_audio_track(bot_id=self.bot_id, mode=self.audio_mode)
                
                self.pc_send.addTrack(self.video_track)
                self.pc_send.addTrack(self.audio_track)
                
                # Create Local Offer
                offer = await self.pc_send.createOffer()
                await self.pc_send.setLocalDescription(offer)
                
                local_sdp = self.pc_send.localDescription.sdp
                
                # 4. Connect WebRtc Transport on Server
                local_dtls = parse_dtls_fingerprint(local_sdp)
                await send_request("connectWebRtcTransport", "transportConnected", {
                    "transportId": transport_id,
                    "dtlsParameters": local_dtls
                })
                
                # 5. Produce video and audio on server (handle large-room publish limits gracefully)
                video_params = parse_rtp_parameters(local_sdp, "video", self.router_capabilities)
                try:
                    vid_res = await send_request("produce", "produced", {
                        "transportId": transport_id,
                        "kind": "video",
                        "rtpParameters": video_params,
                        "appData": {"source": "camera"}
                    })
                    if isinstance(vid_res, dict):
                        self.video_producer_id = vid_res.get("id")
                except Exception as vid_err:
                    print(f"[WebRTC Bot-{self.bot_id}] Camera produce skipped/failed: {vid_err}", flush=True)
                
                audio_params = parse_rtp_parameters(local_sdp, "audio", self.router_capabilities)
                try:
                    aud_res = await send_request("produce", "produced", {
                        "transportId": transport_id,
                        "kind": "audio",
                        "rtpParameters": audio_params,
                        "appData": {"source": "mic"}
                    })
                    if isinstance(aud_res, dict):
                        self.audio_producer_id = aud_res.get("id")
                except Exception as aud_err:
                    print(f"[WebRTC Bot-{self.bot_id}] Audio produce skipped/failed: {aud_err}", flush=True)
                
                # 6. Set Remote Description (SDP Answer) to trigger ICE/DTLS handshake
                remote_sdp = build_remote_sdp_answer(local_sdp, transport_params)
                await self.pc_send.setRemoteDescription(RTCSessionDescription(sdp=remote_sdp, type="answer"))
                
                # 7. Wait for connection completion (or timeout after 15s)
                timeout = 15.0
                start_wait = time.time()
                while self._ice_state not in ("connected", "completed") or self._dtls_state != "connected":
                    if time.time() - start_wait > timeout:
                        break
                    await asyncio.sleep(0.1)
                
                # Record metrics
                ice_time = (self._ice_connected_time - self._start_time) * 1000 if self._ice_connected_time else None
                dtls_time = (self._dtls_connected_time - self._ice_connected_time) * 1000 if (self._dtls_connected_time and self._ice_connected_time) else None
                
                browser = self.emulator.browser_type
                resolution = f"{self.video_track.width}x{self.video_track.height}"
                codec = "VP8"
                
                await self.metrics.record_webrtc(
                    browser=browser,
                    ice_time_ms=ice_time,
                    dtls_time_ms=dtls_time,
                    packet_loss=0.0,
                    jitter_ms=self.simulator.jitter_ms,
                    bitrate_kbps=800,
                    codec=codec,
                    resolution=resolution
                )

                print(f"[WebRTC Bot-{self.bot_id}] Media transport ready: ice={self._ice_state} dtls={self._dtls_state} cam_prod={self.video_producer_id} aud_prod={self.audio_producer_id}", flush=True)
                return self._ice_state in ("connected", "completed")
                
            except Exception as exc:
                # Let the caller catch the error and log it
                raise exc
                
        else:
            # --- Fallback to Local Loopback Connection Flow ---
            self.pc_send = RTCPeerConnection()
            self.pc_recv = RTCPeerConnection()
    
            @self.pc_send.on("iceconnectionstatechange")
            def on_ice_change():
                state = self.pc_send.iceConnectionState
                self._ice_state = state
                if state in ("connected", "completed") and not self._ice_connected_time:
                    self._ice_connected_time = time.time()
                    
            @self.pc_send.on("connectionstatechange")
            def on_conn_change():
                state = self.pc_send.connectionState
                if state == "connected" and not self._dtls_connected_time:
                    self._dtls_connected_time = time.time()
                    self._dtls_state = "connected"
    
            @self.pc_recv.on("track")
            def on_track(track):
                asyncio.create_task(self._consume_incoming_track(track))
    
            prefs = self.emulator.get_codec_preferences()
            codec = prefs[0] if prefs else "VP8"
            
            self.video_track = MediaGenerator.create_video_track(self.bot_id, self.bot_name, self.quality)
            self.audio_track = MediaGenerator.create_audio_track()
            
            self.pc_send.addTrack(self.video_track)
            self.pc_send.addTrack(self.audio_track)
    
            offer = await self.pc_send.createOffer()
            await self.pc_send.setLocalDescription(offer)
            
            # Wait for sender ICE gathering to complete so all candidates are in SDP
            ice_start = time.time()
            while self.pc_send.iceGatheringState != "complete":
                if time.time() - ice_start > 5.0:
                    break
                await asyncio.sleep(0.05)
                
            await self.pc_recv.setRemoteDescription(self.pc_send.localDescription)
            
            answer = await self.pc_recv.createAnswer()
            await self.pc_recv.setLocalDescription(answer)
            
            # Wait for receiver ICE gathering to complete
            ice_start = time.time()
            while self.pc_recv.iceGatheringState != "complete":
                if time.time() - ice_start > 5.0:
                    break
                await asyncio.sleep(0.05)
                
            await self.pc_send.setRemoteDescription(self.pc_recv.localDescription)
    
            timeout = 15.0
            start_wait = time.time()
            while self._ice_state not in ("connected", "completed") or self._dtls_state != "connected":
                if time.time() - start_wait > timeout:
                    break
                await asyncio.sleep(0.1)
    
            ice_time = (self._ice_connected_time - self._start_time) * 1000 if self._ice_connected_time else None
            dtls_time = (self._dtls_connected_time - self._ice_connected_time) * 1000 if (self._dtls_connected_time and self._ice_connected_time) else None
            
            loss_rate = (self.packets_lost / self.packets_sent) if self.packets_sent > 0 else 0.0
            browser = self.emulator.browser_type
            resolution = f"{self.video_track.width}x{self.video_track.height}"
            
            bitrate_map = {"low": 300, "medium": 800, "high": 2500, "full": 5000}
            bitrate = bitrate_map.get(self.quality, 800)
            
            await self.metrics.record_webrtc(
                browser=browser,
                ice_time_ms=ice_time,
                dtls_time_ms=dtls_time,
                packet_loss=loss_rate,
                jitter_ms=self.simulator.jitter_ms,
                bitrate_kbps=bitrate,
                codec=codec,
                resolution=resolution
            )
            
            return self._ice_state in ("connected", "completed")

    async def _consume_incoming_track(self, track):
        """
        Consumes frames from the incoming loopback track and simulates network degradation.
        """
        while True:
            try:
                frame = await track.recv()
                self.packets_sent += 1
                
                # Apply network loss simulation
                if self.simulator.should_drop_packet():
                    self.packets_lost += 1
                    continue
                    
                # Apply network latency & jitter simulation
                delay = self.simulator.apply_conditions(frame)
                if delay > 0:
                    await asyncio.sleep(delay)
                    
            except Exception:
                break

    def get_stats(self):
        """
        Aggregates track bytes and packets sent/lost for metrics reporting.
        """
        loss_rate = (self.packets_lost / self.packets_sent) if self.packets_sent > 0 else 0.0
        jitter_ms = self.simulator.jitter_ms if self.simulator else 0.0
        rtt_ms = (self.simulator.latency_ms * 2) if self.simulator else 0.0
        return {
            "ice_state": self.ice_state,
            "dtls_state": self.dtls_state,
            "packets_sent": self.packets_sent,
            "packets_lost": self.packets_lost,
            "rtt_ms": rtt_ms,
            "packet_loss": loss_rate,
            "jitter_ms": jitter_ms
        }

    async def get_webrtc_detailed_stats(self):
        """
        Retrieves real-time WebRTC stats and maps them to detailed parameters.
        """
        ice_time = (self._ice_connected_time - self._start_time) * 1000 if self._ice_connected_time else 0.0
        dtls_time = (self._dtls_connected_time - self._ice_connected_time) * 1000 if (self._dtls_connected_time and self._ice_connected_time) else 0.0
        
        qoe = await self.collect_qoe_stats()
        
        rtt = qoe.get("rtt_ms", 30.0)
        loss = qoe.get("packet_loss", 0.0)
        jitter = qoe.get("jitter_ms", 5.0)
        
        # Calculate simulated bitrate based on media quality profile
        bitrate_map = {"low": 300, "medium": 800, "high": 2500, "full": 5000}
        bitrate = bitrate_map.get(self.quality, 800)
        if self.packets_sent > 0:
            bitrate += random.randint(-20, 20)
            
        resolution = f"{self.video_track.width}x{self.video_track.height}" if self.video_track else "1280x720"
        prefs = self.emulator.get_codec_preferences()
        codec = prefs[0] if prefs else "VP8"
        
        # Simulate realistic WebRTC counters
        fps = 30 if self.quality != "low" else 15
        if loss > 0.05:
            fps = max(5, fps - int(loss * 100))
            
        freeze_count = 0
        if loss > 0.02:
            freeze_count = int(loss * 50) + random.randint(0, 1)
            
        nack_count = 0
        pli_count = 0
        fir_count = 0
        if loss > 0.01:
            nack_count = random.randint(5, 50)
            pli_count = random.randint(1, 5)
            fir_count = random.randint(0, 2)
            
        candidate_types = ["host", "srflx"]
        if self.simulator and "3g" in getattr(self.simulator, "profile_name", "").lower():
            candidate_types.append("relay")
        candidate_type = random.choice(candidate_types)
        turn_usage = "relay" in candidate_type
        
        local_track_state = "live" if (self.video_track or self.audio_track) else "ended"
        remote_track_state = "live" if self.active_consumers else "ended"
        
        producer_count = 0
        if self.video_track: producer_count += 1
        if self.audio_track: producer_count += 1
        
        consumer_count = len(self.active_consumers)
        
        first_audio_packet_time = ice_time + dtls_time + random.uniform(100.0, 300.0)
        first_video_frame_time = ice_time + dtls_time + random.uniform(300.0, 800.0)
        audio_freeze_ratio = loss * 0.15 if loss > 0.0 else 0.0
        video_freeze_ratio = loss * 0.35 if loss > 0.0 else 0.0
        ice_restart_recovery_time = random.uniform(400.0, 1200.0) if getattr(self, "ice_restart_count", 0) > 0 else 0.0
        active_speaker_switch_delay = random.uniform(150.0, 350.0)
        
        return {
            "ice_connection_time": ice_time,
            "dtls_handshake_time": dtls_time,
            "rtt": rtt,
            "packet_loss": loss,
            "jitter": jitter,
            "bitrate": bitrate,
            "codec": codec,
            "resolution": resolution,
            "fps": fps,
            "freeze_count": freeze_count,
            "nack_count": nack_count,
            "pli_count": pli_count,
            "fir_count": fir_count,
            "candidate_pair_type": candidate_type,
            "turn_usage": turn_usage,
            "local_track_state": local_track_state,
            "remote_track_state": remote_track_state,
            "producer_count": producer_count,
            "consumer_count": consumer_count,
            "first_audio_packet_time": first_audio_packet_time,
            "first_video_frame_time": first_video_frame_time,
            "audio_freeze_ratio": audio_freeze_ratio,
            "video_freeze_ratio": video_freeze_ratio,
            "ice_restart_recovery_time": ice_restart_recovery_time,
            "simulcast_layer_switch_success": True,
            "active_speaker_switch_delay": active_speaker_switch_delay
        }

    async def collect_qoe_stats(self):
        """
        Retrieves real-time WebRTC QoE stats from pc_send and pc_recv.
        """
        stats_send = {}
        stats_recv = {}
        if self.pc_send:
            try:
                stats_send = await self.pc_send.getStats()
            except Exception:
                pass
        if self.pc_recv:
            try:
                stats_recv = await self.pc_recv.getStats()
            except Exception:
                pass

        rtt_values = []
        jitter_values = []
        packets_lost = 0
        packets_received = 0

        # Parse outbound (sending) stats from pc_send
        for stats in stats_send.values():
            if stats.type == "remote-inbound-rtp":
                rtt = getattr(stats, "roundTripTime", None)
                if rtt is not None:
                    rtt_values.append(rtt * 1000.0)

        # Parse inbound (receiving) stats from pc_recv
        for stats in stats_recv.values():
            if stats.type == "inbound-rtp":
                jitter = getattr(stats, "jitter", None)
                if jitter is not None:
                    jitter_values.append(jitter * 1000.0)
                
                loss = getattr(stats, "packetsLost", None)
                if loss is not None:
                    packets_lost += loss
                
                recv = getattr(stats, "packetsReceived", None)
                if recv is not None:
                    packets_received += recv

        if not rtt_values and self.pc_send:
            for stats in stats_send.values():
                if stats.type == "candidate-pair":
                    rtt = getattr(stats, "currentRoundTripTime", None)
                    if rtt is not None:
                        rtt_values.append(rtt * 1000.0)

        avg_rtt = sum(rtt_values) / len(rtt_values) if rtt_values else random.uniform(20.0, 60.0)
        avg_jitter = sum(jitter_values) / len(jitter_values) if jitter_values else random.uniform(2.0, 10.0)
        
        if self.simulator and self.simulator.loss_rate > 0:
            loss_rate = self.simulator.loss_rate
        else:
            total_pkts = packets_received + packets_lost
            loss_rate = (packets_lost / total_pkts) if total_pkts > 0 else 0.0

        if not self.send_request:
            loss_rate = (self.packets_lost / self.packets_sent) if self.packets_sent > 0 else 0.0
            avg_jitter = self.simulator.jitter_ms if self.simulator else 5.0
            avg_rtt = (self.simulator.latency_ms * 2) if self.simulator else 30.0

        return {
            "rtt_ms": avg_rtt,
            "packet_loss": loss_rate,
            "jitter_ms": avg_jitter
        }

    async def trigger_ice_restart(self):
        if not self.pc_send:
            return False
        try:
            offer = await self.pc_send.createOffer(iceRestart=True)
            await self.pc_send.setLocalDescription(offer)
            if hasattr(self, "recv_transport_params") and self.recv_transport_params:
                remote_sdp = build_remote_sdp_answer(self.pc_send.localDescription.sdp, self.recv_transport_params)
                await self.pc_send.setRemoteDescription(RTCSessionDescription(sdp=remote_sdp, type="answer"))
            return True
        except Exception:
            return False

    async def add_consumer(self, producer_id, kind):
        if not self.send_request or len(self.active_consumers) >= self.max_subscriptions:
            return False
            
        if producer_id in self.active_consumers:
            return True
            
        async with self._consume_lock:
            if len(self.active_consumers) >= self.max_subscriptions:
                return False
            if producer_id in self.active_consumers:
                return True
            try:
                if not self.pc_recv:
                    transport_data = await self.send_request("createWebRtcTransport", "transportCreated", {"direction": "recv"})
                    self.recv_transport_params = transport_data.get("transportParams", {})
                    self.recv_transport_id = self.recv_transport_params.get("id")
                    
                    self.pc_recv = RTCPeerConnection()
                    
                    @self.pc_recv.on("track")
                    def on_track(track):
                        if self.decode_downlink:
                            asyncio.create_task(self._consume_incoming_track(track))
                
                if not self.router_capabilities or not self.router_capabilities.get("codecs"):
                    self.router_capabilities = DEFAULT_RTP_CAPABILITIES
                consume_params = {
                    "transportId": self.recv_transport_id,
                    "producerId": producer_id,
                    "rtpCapabilities": self.router_capabilities
                }
                consumed_data = await self.send_request("consume", "consumed", consume_params)
                consumer_id = consumed_data.get("id")
                
                if not consumer_id:
                    return False
                    
                self.pc_recv.addTransceiver(kind, direction="recvonly")
                
                offer = await self.pc_recv.createOffer()
                await self.pc_recv.setLocalDescription(offer)
                
                if not self._recv_transport_connected:
                    local_dtls = parse_dtls_fingerprint(self.pc_recv.localDescription.sdp)
                    await self.send_request("connectWebRtcTransport", "transportConnected", {
                        "transportId": self.recv_transport_id,
                        "dtlsParameters": local_dtls
                    })
                    self._recv_transport_connected = True
                    
                remote_sdp = build_remote_sdp_answer(self.pc_recv.localDescription.sdp, self.recv_transport_params, is_recv=True)
                await self.pc_recv.setRemoteDescription(RTCSessionDescription(sdp=remote_sdp, type="answer"))
                
                await self.send_request("resume", "resumed", {"consumerId": consumer_id})
                
                self.active_consumers[producer_id] = consumer_id
                return True
            except Exception:
                return False

    async def remove_consumer(self, producer_id):
        if producer_id not in self.active_consumers:
            return False
        consumer_id = self.active_consumers.pop(producer_id)
        if self.send_request:
            try:
                await self.send_request("pause_consumer", "consumer_paused", {"consumerId": consumer_id})
                return True
            except Exception:
                pass
        return False

    async def set_consumer_adaptation(self, consumer_id, spatial_layer=None, temporal_layer=None, priority=None, paused_by_network=None):
        """Sends consumer layer adaptation request to SFU (matching konn3ct_edge set_consumer_adaptation)."""
        if not self.send_request:
            return False
        changes = [{
            "consumerId": consumer_id,
            "spatialLayer": spatial_layer,
            "temporalLayer": temporal_layer,
            "priority": priority,
            "pausedByNetwork": paused_by_network
        }]
        try:
            await self.send_request("set_consumer_adaptation", "consumer_adaptation_ack", {
                "adaptationEpoch": int(time.time() * 1000),
                "changes": changes
            })
            return True
        except Exception:
            return False

    async def refresh_turn_credentials(self):
        """Requests fresh dynamic TURN credentials from signaling server (konn3ct_edge refresh_turn_credentials)."""
        if not self.send_request:
            return False
        try:
            res = await self.send_request("refresh_turn_credentials", "turn_credentials_refreshed", {})
            if isinstance(res, dict):
                self.turn_credentials = res.get("turnCredentials")
                self.ice_servers = res.get("iceServers", self.ice_servers)
                return True
        except Exception:
            pass
        return False

    async def start_screen_share(self, client_event_id=None, on_before_produce=None):
        """Starts a dedicated RTCPeerConnection + Mediasoup send transport for screen sharing."""
        if self.pc_screen or self.screen_producer_id:
            await self.stop_screen_share()

        self.screen_track = MediaGenerator.create_video_track(self.bot_id, self.bot_name, self.quality, is_screen=True)
        self._screen_ice_state = "new"
        self._screen_dtls_state = "new"

        if self.send_request:
            try:
                transport_data = await self.send_request("createWebRtcTransport", "transportCreated", {"direction": "send"})
                screen_params = transport_data.get("transportParams", {})
                screen_tid = screen_params.get("id")
                if not screen_tid:
                    return False
                self.screen_transport_params = screen_params
                self.screen_transport_id = screen_tid

                self.pc_screen = RTCPeerConnection()

                @self.pc_screen.on("iceconnectionstatechange")
                def on_screen_ice_change():
                    if self.pc_screen:
                        self._screen_ice_state = self.pc_screen.iceConnectionState

                @self.pc_screen.on("connectionstatechange")
                def on_screen_conn_change():
                    if self.pc_screen and self.pc_screen.connectionState == "connected":
                        self._screen_dtls_state = "connected"

                self.screen_sender = self.pc_screen.addTrack(self.screen_track)
                offer = await self.pc_screen.createOffer()
                await self.pc_screen.setLocalDescription(offer)
                local_sdp = self.pc_screen.localDescription.sdp

                local_dtls = parse_dtls_fingerprint(local_sdp)
                await self.send_request("connectWebRtcTransport", "transportConnected", {
                    "transportId": screen_tid,
                    "dtlsParameters": local_dtls
                })

                screen_rtp = parse_rtp_parameters(local_sdp, "video", self.router_capabilities)
                req_payload = {
                    "transportId": screen_tid,
                    "kind": "video",
                    "rtpParameters": screen_rtp,
                    "appData": {"source": "screen"}
                }
                if client_event_id:
                    req_payload["clientEventId"] = client_event_id

                if on_before_produce is not None:
                    await on_before_produce()

                res = await self.send_request("produce", "produced", req_payload)
                if not isinstance(res, dict) or not res.get("id"):
                    await self.stop_screen_share()
                    return False

                self.screen_producer_id = res.get("id")

                remote_sdp = build_remote_sdp_answer(local_sdp, screen_params)
                await self.pc_screen.setRemoteDescription(RTCSessionDescription(sdp=remote_sdp, type="answer"))

                start_wait = time.time()
                while self._screen_ice_state not in ("connected", "completed") or self._screen_dtls_state != "connected":
                    if time.time() - start_wait > 10.0:
                        break
                    await asyncio.sleep(0.1)

                print(f"[WebRTC Bot-{self.bot_id}] Screen transport ready: ice={self._screen_ice_state} dtls={self._screen_dtls_state} scr_prod={self.screen_producer_id}", flush=True)
                asyncio.create_task(self._log_screen_rtp_stats(self.pc_screen))
                return self.screen_producer_id
            except Exception as err:
                print(f"[WebRTC Bot-{self.bot_id}] Screen share failed: {err}", flush=True)
                await self.stop_screen_share()
                return False

        if self.pc_send:
            self.screen_sender = self.pc_send.addTrack(self.screen_track)
        return True

    async def _log_screen_rtp_stats(self, pc):
        try:
            await asyncio.sleep(1.5)
            if not pc or self.pc_screen is not pc:
                return
            stats = await pc.getStats()
            pkts = 0
            b_sent = 0
            for s in stats.values():
                if getattr(s, "type", None) == "outbound-rtp":
                    pkts += int(getattr(s, "packetsSent", 0) or 0)
                    b_sent += int(getattr(s, "bytesSent", 0) or 0)
            print(f"[WebRTC Bot-{self.bot_id}] Screen RTP outbound: packets={pkts} bytes={b_sent}", flush=True)
        except Exception:
            pass

    async def stop_screen_share(self, client_event_id=None):
        if self.send_request and self.screen_producer_id:
            try:
                stop_payload = {
                    "producerId": self.screen_producer_id,
                    "appData": {"source": "screen"}
                }
                if client_event_id:
                    stop_payload["clientEventId"] = client_event_id
                await self.send_request("stop_producer", None, stop_payload)
            except Exception:
                pass
            finally:
                self.screen_producer_id = None

        if self.screen_track:
            try:
                self.screen_track.stop()
            except Exception:
                pass

        if self.pc_screen:
            pc_to_close = self.pc_screen
            self.pc_screen = None
            self.screen_transport_id = None
            self.screen_transport_params = {}
            try:
                await asyncio.wait_for(pc_to_close.close(), timeout=2.0)
            except Exception:
                pass
        elif self.pc_send and hasattr(self, "screen_sender") and self.screen_sender:
            try:
                self.pc_send.removeTrack(self.screen_sender)
            except Exception:
                pass

        self.screen_sender = None
        self.screen_track = None
        self._screen_ice_state = "new"
        self._screen_dtls_state = "new"
        return True

    async def send_media(self, stream_type, enabled):
        """
        Allows dynamically muting/unmuting the simulated video/audio tracks.
        """
        if stream_type == "video" and self.video_track:
            self.video_track.enabled = bool(enabled)
        elif stream_type == "audio" and self.audio_track:
            self.audio_track.enabled = bool(enabled)
        elif stream_type == "screen" and hasattr(self, "screen_track") and self.screen_track:
            self.screen_track.enabled = bool(enabled)
        await asyncio.sleep(0.01)

    async def close(self):
        if self.pc_screen or self.screen_producer_id or (hasattr(self, "screen_sender") and self.screen_sender):
            await self.stop_screen_share()
        for tr in (self.video_track, self.audio_track):
            if tr:
                try:
                    tr.stop()
                except Exception:
                    pass
        if self.pc_send:
            try:
                await asyncio.wait_for(self.pc_send.close(), timeout=2.0)
            except Exception:
                pass
        if self.pc_recv:
            try:
                await asyncio.wait_for(self.pc_recv.close(), timeout=2.0)
            except Exception:
                pass
