"""Controlled negative-control fault injection & isolated synthetic WebRTC test fixture."""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

PRODUCTION_HOSTS = {
    "meet.konn3ct.com",
    "konn3ct.com",
    "www.konn3ct.com",
    "meetingapi.konn3ct.com",
    "api.konn3ct.com",
}


def assert_non_production_target(url: str) -> None:
    """Hard guard preventing fault injection against commercial production hosts."""
    host = (urlparse(url or "").hostname or "").lower()
    if host in PRODUCTION_HOSTS or host.endswith(".konn3ct.com"):
        raise RuntimeError(
            f"BLOCKED: Fault injection is strictly forbidden on production host '{host}'. "
            "Use isolated local fixtures or authorized staging only."
        )


def build_fixture_html(mode: str) -> str:
    """Builds a self-contained HTML MediaStream fixture for real-browser negative/positive controls.

    Supported modes:
      - healthy: animated Deep Blue canvas stream + 320 Hz audible tone oscillator
      - missing_video: Connected header/WS, zero remote <video> elements
      - frozen_video: remote <video> receives canvas stream with static frozen frame (0 motion)
      - black_video: remote <video> renders pure black frames
      - wrong_source: remote tile labeled "Sender Alpha" renders Emerald Green instead of Deep Blue
      - silent_audio: <audio> playing live stream with all-zero PCM amplitude
      - duplicate_participant: duplicate participant IDs and duplicate self tiles in DOM
      - misleading_recovery: header claims "Connected" / "Connection restored" while remote video missing
    """
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Konn3ct QA Fixture — {mode}</title></head>
<body style="background:#111;color:#fff;font-family:sans-serif;">
  <header id="hdr">
    <span>fixture-room</span>
    <span>Connected</span>
    <span id="status-banner">{'Connection restored' if mode == 'misleading_recovery' else 'Connected'}</span>
  </header>
  <div id="participants"></div>
  <div id="media"></div>
  <script>
    const MODE = {mode!r};
    window.__KONN3CT_WEBRTC__ = {{
      ws: {{ readyState: 1 }},
      degradationStage: 'normal',
      localAudioProducer: {{ closed: false }}
    }};
    window.__KONN3CT_MEETING__ = {{
      participants: MODE === 'duplicate_participant'
        ? [
            {{ id: 'p_1', participantId: 'p_1', name: 'Sender Alpha' }},
            {{ id: 'p_1', participantId: 'p_1', name: 'Sender Alpha' }},
            {{ id: 'p_2', participantId: 'p_2', name: 'Receiver Beta', isLocal: true }}
          ]
        : [
            {{ id: 'p_1', participantId: 'p_1', name: 'Sender Alpha' }},
            {{ id: 'p_2', participantId: 'p_2', name: 'Receiver Beta', isLocal: true }}
          ]
    }};

    const mediaDiv = document.getElementById('media');
    const partsDiv = document.getElementById('participants');

    // Local self-preview tile
    const selfTile = document.createElement('div');
    selfTile.setAttribute('data-is-local', 'true');
    selfTile.innerHTML = '<span>Receiver Beta</span><span>(You)</span>';
    partsDiv.appendChild(selfTile);

    if (MODE === 'duplicate_participant') {{
      const dupSelf = document.createElement('div');
      dupSelf.setAttribute('data-is-local', 'true');
      dupSelf.innerHTML = '<span>Receiver Beta</span><span>(You)</span>';
      partsDiv.appendChild(dupSelf);
    }}

    // Video fixture setup
    if (MODE !== 'missing_video' && MODE !== 'misleading_recovery') {{
      const tile = document.createElement('div');
      tile.setAttribute('data-participant-name', 'Sender Alpha');
      const label = document.createElement('span');
      label.textContent = 'Sender Alpha';
      tile.appendChild(label);

      const canvas = document.createElement('canvas');
      canvas.width = 320;
      canvas.height = 240;
      const ctx = canvas.getContext('2d');

      let bg = 'rgb(20, 40, 210)'; // Profile 0 Deep Blue
      if (MODE === 'wrong_source') bg = 'rgb(20, 190, 50)'; // Profile 1 Emerald Green
      if (MODE === 'black_video') bg = 'rgb(0, 0, 0)';

      let frame = 0;
      const draw = () => {{
        ctx.fillStyle = bg;
        ctx.fillRect(0, 0, 320, 240);
        if (MODE !== 'black_video') {{
          const barX = MODE === 'frozen_video' ? 120 : ((frame * 12) % 260);
          ctx.fillStyle = 'rgb(245, 245, 245)';
          ctx.fillRect(barX, 0, 48, 240);
        }}
        frame += 1;
      }};
      draw();
      const stream = canvas.captureStream(MODE === 'frozen_video' ? 0 : 15);
      if (MODE !== 'frozen_video') {{
        setInterval(draw, 66);
      }}

      const video = document.createElement('video');
      video.setAttribute('data-participant-name', 'Sender Alpha');
      video.autoplay = true;
      video.muted = true;
      video.playsInline = true;
      video.width = 320;
      video.height = 240;
      video.srcObject = stream;
      video.play().catch(() => {{}});
      tile.appendChild(video);
      mediaDiv.appendChild(tile);
    }}

    // Audio fixture setup
    window.__SETUP_AUDIO__ = async () => {{
      const AC = window.AudioContext || window.webkitAudioContext;
      const ac = new AC();
      if (ac.state === 'suspended') await ac.resume().catch(() => {{}});
      const dest = ac.createMediaStreamDestination();
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = 'sine';
      osc.frequency.value = 320;
      gain.gain.value = (MODE === 'silent_audio') ? 0.0 : 0.35;
      osc.connect(gain);
      gain.connect(dest);
      osc.start();

      const audio = document.createElement('audio');
      audio.setAttribute('data-participant-audio', 'true');
      audio.autoplay = true;
      audio.muted = false;
      audio.srcObject = dest.stream;
      mediaDiv.appendChild(audio);
      await audio.play().catch(() => {{}});
      return {{ acState: ac.state, paused: audio.paused, attached: document.querySelectorAll('audio[data-participant-audio="true"]').length }};
    }};
  </script>
</body>
</html>"""


NEGATIVE_CONTROL_IDS: List[str] = [
    "NC-01",
    "NC-02",
    "NC-03",
    "NC-04",
    "NC-05",
    "NC-06",
    "NC-07",
    "NC-08",
]
