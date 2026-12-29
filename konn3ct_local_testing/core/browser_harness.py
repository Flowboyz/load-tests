"""Playwright Chromium diagnostic harness for real WebRTC & AudioRenderer telemetry."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from core.audio_asset import ensure_synthetic_wav
from core.config import TargetConfig
from core.live_preview import get_active_run_id, live_preview
from core.media_verifier import (
    ensure_distinct_wav,
    ensure_distinct_y4m,
    get_media_profile,
    resolve_camera_profile,
    verify_remote_audio_signal,
    verify_remote_video_rendering,
)
from core.netem_shaper import NetemShaper, is_linux_netem_available
from core.redactor import redact_text


def parse_room_slug(raw_input: str) -> str:
    """Extracts a clean room slug from a raw slug, /join/<slug>, /meeting/<slug>, or full URL (QA-07)."""
    val = (raw_input or "").strip()
    if not val:
        return ""
    m = re.search(r"/(?:join|meeting)/([^/?#]+)", val, re.I)
    if m:
        return m.group(1).strip()
    val = val.split("?", 1)[0].split("#", 1)[0].strip("/")
    return val.split("/")[-1] if "/" in val else val


async def check_room_availability(config: TargetConfig, room_input: str, timeout_s: float = 10.0) -> Dict[str, Any]:
    """Checks whether a target room slug/URL is reachable without creating or deleting rooms (QA-07)."""
    import aiohttp

    slug = parse_room_slug(room_input)
    if not slug:
        return {"ok": False, "room_slug": "", "reason": "Empty room slug or URL."}
    join_url = f"{config.frontend_url}/join/{slug}"
    meeting_url = f"{config.frontend_url}/meeting/{slug}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as sess:
            async with sess.get(join_url, allow_redirects=True) as resp:
                html = await resp.text()
                invalid = "invalid room url" in html.lower()
                return {
                    "ok": resp.status == 200 and not invalid,
                    "room_slug": slug,
                    "join_url": join_url,
                    "meeting_url": meeting_url,
                    "http_status": resp.status,
                    "invalid_room_detected": invalid,
                    "reason": "Invalid Room URL reported by frontend" if invalid else f"HTTP {resp.status}",
                }
    except Exception as exc:
        return {
            "ok": False,
            "room_slug": slug,
            "join_url": join_url,
            "meeting_url": meeting_url,
            "http_status": None,
            "invalid_room_detected": False,
            "reason": redact_text(str(exc)),
        }


def is_xvfb_available() -> bool:
    """Returns True on POSIX when Xvfb is installed for virtual headed displays."""
    return os.name == "posix" and bool(shutil.which("Xvfb"))


def can_run_headed() -> bool:
    """Returns True when Chromium can run in headed mode (desktop OS, live display, or Xvfb)."""
    if os.name != "posix":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or is_xvfb_available())

MONITOR_INIT_SCRIPT = r"""
(() => {
  if (window.__DEV_QA__) return;

  const state = {
    audioPlayCalls: 0,
    audioPlayEvents: [],
    peerConnections: [],
    audioContexts: [],
    audioErrors: [],
    wsRecoveryEvents: []
  };

  // 1. Instrument HTMLMediaElement.prototype.play for AudioRenderer tracking
  const origPlay = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) {
    try {
      const isParticipantAudio = this && this.matches && this.matches('audio[data-participant-audio="true"]');
      if (isParticipantAudio) {
        state.audioPlayCalls += 1;
        state.audioPlayEvents.push({
          ts: Date.now(),
          id: this.id || null,
          pausedBefore: this.paused,
          muted: this.muted,
          readyState: this.readyState
        });
      }
    } catch (_) {}
    const p = origPlay.apply(this, args);
    if (p && typeof p.catch === 'function') {
      p.catch((err) => {
        try {
          if (this && this.matches && this.matches('audio[data-participant-audio="true"]')) {
            state.audioErrors.push({
              ts: Date.now(),
              name: err?.name || 'PlayError',
              message: err?.message || String(err)
            });
          }
        } catch (_) {}
      });
    }
    return p;
  };

  // 2. Track all RTCPeerConnection instances created by the app
  const OrigPC = window.RTCPeerConnection;
  if (OrigPC) {
    const WrappedPC = function (...args) {
      const pc = new OrigPC(...args);
      state.peerConnections.push(pc);
      return pc;
    };
    WrappedPC.prototype = OrigPC.prototype;
    Object.setPrototypeOf(WrappedPC, OrigPC);
    window.RTCPeerConnection = WrappedPC;
  }

  // 3. Track AudioContext instances (exclude QA's own temporary probe AudioContext)
  const OrigAC = window.AudioContext || window.webkitAudioContext;
  if (OrigAC) {
    window.__DEV_QA_ORIG_AC__ = OrigAC;
    const WrappedAC = function (...args) {
      const ac = new OrigAC(...args);
      if (!window.__DEV_QA_PROBE_FLAG__) {
        state.audioContexts.push(ac);
      }
      return ac;
    };
    WrappedAC.prototype = OrigAC.prototype;
    Object.setPrototypeOf(WrappedAC, OrigAC);
    if (window.AudioContext) window.AudioContext = WrappedAC;
    if (window.webkitAudioContext) window.webkitAudioContext = WrappedAC;
  }

  state.resetPlayCounter = () => {
    state.audioPlayCalls = 0;
    state.audioPlayEvents = [];
  };

  state.resetRecoveryEvents = () => {
    state.wsRecoveryEvents = [];
  };

  // 4. Spy on WebSocket.send for bounded PLI / keyframe / recovery telemetry
  const OrigWS = window.WebSocket;
  if (OrigWS && OrigWS.prototype && OrigWS.prototype.send) {
    const origSend = OrigWS.prototype.send;
    OrigWS.prototype.send = function (data, ...rest) {
      try {
        if (typeof data === 'string' && data.startsWith('{')) {
          const parsed = JSON.parse(data);
          const mtype = String(parsed.type || '');
          if (/(pli|keyframe|recover|restartice|resume|requestkeyframe)/i.test(mtype)) {
            state.wsRecoveryEvents.push({ ts: Date.now(), type: mtype });
          }
        }
      } catch (_) {}
      return origSend.call(this, data, ...rest);
    };
  }

  window.__DEV_QA__ = state;
})();
"""


def classify_audio_fault(
    sender_outbound_delta: int,
    receiver_inbound_delta: int,
    receiver_telemetry: Dict[str, Any],
    sender_telemetry: Optional[Dict[str, Any]] = None,
) -> str:
    """Implements the HF001.1 Root-Cause Separation classification rules."""
    sender_track_state = (sender_telemetry or {}).get("local_audio_track_state")
    if sender_outbound_delta <= 0 or sender_track_state in ("ended", "muted"):
        return "Sender Failure (RTC-FM-004)"

    if receiver_inbound_delta <= 0:
        return "SFU Forwarding Issue"

    audio_els = receiver_telemetry.get("audio_elements") or []
    ac_states = receiver_telemetry.get("audio_context_states") or []

    # Ignore unused/idle <audio> slots (hasSrcObject=false, muted=true) and focus on active remote streams
    active_audio_els = [el for el in audio_els if el.get("hasSrcObject", True) and not el.get("muted", False)]
    if not active_audio_els:
        active_audio_els = [el for el in audio_els if el.get("hasSrcObject", True)]

    has_paused_audio = any(bool(el.get("paused")) for el in active_audio_els) if active_audio_els else True

    live_ac_states = [s for s in ac_states if s != "closed"]
    has_suspended_ac = bool(live_ac_states) and all(s == "suspended" for s in live_ac_states)

    play_errs = receiver_telemetry.get("play_errors") or []
    audio_console_errs = [
        e for e in (receiver_telemetry.get("console_errors") or [])
        if "wake lock" not in str(e).lower() and ("audio" in str(e).lower() or "play" in str(e).lower())
    ]
    has_play_exception = any(
        ("NotAllowedError" in str(e) or "AbortError" in str(e)) for e in (list(play_errs) + audio_console_errs)
    )

    if has_paused_audio or has_suspended_ac or has_play_exception:
        return "Receiver Playback Suspension (RTC-FM-005)"

    return "Healthy (No Fault)"


class BrowserParticipant:
    """Represents a single Playwright Chromium participant in a Konn3ct room."""

    def __init__(self, name: str, context: BrowserContext, page: Page, config: TargetConfig, shaper: Optional[NetemShaper] = None):
        self.name = name
        self.context = context
        self.page = page
        self.config = config
        self.shaper = shaper
        self.console_errors: List[str] = []
        self.page_errors: List[str] = []
        self._cdp = None
        self.media_profile: Optional[Dict[str, Any]] = None
        self.camera_requested: bool = False
        self.camera_click_succeeded: Optional[bool] = None
        self.camera_already_on: bool = False

        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)

    def _on_console(self, msg) -> None:
        if msg.type in ("error", "warning"):
            txt = msg.text or ""
            if "wake lock" in txt.lower():
                return
            if (
                msg.type == "error"
                or "NotAllowedError" in txt
                or "AbortError" in txt
                or "AudioContext" in txt
            ):
                self.console_errors.append(redact_text(f"[{msg.type}] {txt}"))

    def _on_pageerror(self, err) -> None:
        self.page_errors.append(redact_text(str(err)))

    async def join_room(self, room_slug: str, email: Optional[str] = None) -> None:
        join_url = f"{self.config.frontend_url}/join/{room_slug}"
        await self.page.goto(join_url, wait_until="domcontentloaded", timeout=self.config.timeout_ms)

        name_input = self.page.locator('#join-name, input[placeholder*="name" i]').first
        invalid_room = self.page.get_by_text("Invalid Room URL").first
        await name_input.or_(invalid_room).first.wait_for(state="visible", timeout=self.config.timeout_ms)
        if await invalid_room.count() > 0 and await invalid_room.is_visible():
            raise RuntimeError(
                f"Room '{room_slug}' does not exist on {self.config.frontend_url}. "
                "Enter an existing room slug or use a 'playwright-*' test slug (e.g. 'playwright-dev-test')."
            )

        await name_input.wait_for(state="visible", timeout=self.config.timeout_ms)
        await name_input.fill(self.name)

        email_input = self.page.locator('#join-email')
        if await email_input.count() > 0 and await email_input.first.is_visible():
            safe_slug = self.name.lower().replace(" ", "-")
            await email_input.first.fill(email or f"{safe_slug}@qa.konn3ct.test")

        join_btn = self.page.locator('#join-meeting-btn, button:has-text("Join Meeting")').first
        await join_btn.wait_for(state="visible", timeout=self.config.timeout_ms)
        await join_btn.click()

        controls = self.page.locator(
            'button[title="Mute"], button[title="Unmute"], [data-testid="ctrl-mute"], [data-testid="ctrl-unmute"]'
        ).first
        conn_failed = self.page.get_by_text("Connection Failed").first
        await controls.or_(conn_failed).first.wait_for(state="visible", timeout=self.config.timeout_ms)
        if await conn_failed.count() > 0 and await conn_failed.is_visible():
            raise RuntimeError(
                f"Connection Failed for room '{room_slug}' on {self.config.frontend_url}. "
                f"On staging, verify that room '{room_slug}' exists and signaling is healthy."
            )
        await controls.wait_for(state="visible", timeout=self.config.timeout_ms)

    async def is_muted(self) -> Optional[bool]:
        if await self.page.locator('button[title="Unmute"], [data-testid="ctrl-unmute"]').count() > 0:
            return True
        if await self.page.locator('button[title="Mute"], [data-testid="ctrl-mute"]').count() > 0:
            return False
        return None

    async def set_muted(self, muted: bool) -> bool:
        current = await self.is_muted()
        if current is None or current == muted:
            return False
        selector = (
            'button[title="Mute"], [data-testid="ctrl-mute"]'
            if muted
            else 'button[title="Unmute"], [data-testid="ctrl-unmute"]'
        )
        btn = self.page.locator(selector).first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def toggle_mute(self) -> bool:
        btn = self.page.locator(
            'button[title="Mute"], button[title="Unmute"], [data-testid="ctrl-mute"], [data-testid="ctrl-unmute"]'
        ).first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def set_noise_suppression(self, enabled: bool) -> Dict[str, Any]:
        # 1. Try direct runtime client hook exposed by konn3ct_edge
        direct = await self.page.evaluate(
            """async (enable) => {
                const c = window.__KONN3CT_WEBRTC__;
                if (c && typeof c.setAINoiseSuppression === 'function') {
                    try {
                        await c.setAINoiseSuppression(enable);
                        return { method: 'webrtc_api', applied: true };
                    } catch (e) {
                        return { method: 'webrtc_api', applied: false, error: String(e) };
                    }
                }
                return null;
            }""",
            enabled,
        )
        if direct and direct.get("applied"):
            return direct

        # 2. UI Settings panel fallback
        try:
            more_btn = self.page.locator('button[title="More"], button[aria-label*="More" i], [data-testid="ctrl-more"]').first
            if await more_btn.count() > 0 and await more_btn.is_visible():
                await more_btn.click()
            settings_btn = self.page.locator('button:has-text("Settings"), [data-testid*="settings"]').first
            if await settings_btn.count() > 0 and await settings_btn.is_visible():
                await settings_btn.click()
                label = self.page.locator('text=AI Noise Suppression').first
                if await label.count() > 0:
                    checkbox = self.page.locator('input[type="checkbox"]').nth(0)
                    if await checkbox.count() > 0:
                        checked = await checkbox.is_checked()
                        if checked != enabled:
                            await checkbox.click()
                        return {"method": "settings_ui", "applied": True}
        except Exception as exc:
            return {"method": "settings_ui", "applied": False, "error": str(exc)}

        return {"method": "unavailable", "applied": False, "error": "Noise suppression hook/control not found"}

    async def start_screen_share(self) -> bool:
        btn = self.page.locator('[data-testid="ctrl-share-screen"], button[title="Share screen"]').first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def stop_screen_share(self) -> bool:
        btn = self.page.locator('[data-testid="ctrl-stop-sharing"], button[title="Stop sharing"]').first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def trigger_ui_churn(self, messages: List[str]) -> Dict[str, Any]:
        actions_done: List[str] = []
        # Open chat & send messages
        chat_btn = self.page.locator('[data-testid="panel-chat"], button[title="Chat"]').first
        if await chat_btn.count() > 0 and await chat_btn.is_visible():
            await chat_btn.click()
            actions_done.append("open_chat")
            await self.page.wait_for_timeout(300)
            chat_input = self.page.locator('input[placeholder*="message" i], textarea[placeholder*="message" i]').first
            if await chat_input.count() > 0 and await chat_input.is_visible():
                for msg in messages:
                    await chat_input.fill(msg)
                    await chat_input.press("Enter")
                    await self.page.wait_for_timeout(250)
                actions_done.append(f"sent_{len(messages)}_chats")

        # Open People panel
        people_btn = self.page.locator('[data-testid="panel-people"], button[title="People"]').first
        if await people_btn.count() > 0 and await people_btn.is_visible():
            await people_btn.click()
            actions_done.append("open_people")
            await self.page.wait_for_timeout(300)

        # Raise and lower hand
        hand_btn = self.page.locator(
            '[data-testid="ctrl-raise-hand"], [data-testid="ctrl-lower-hand"], button[title="Raise hand"], button[title="Lower hand"]'
        ).first
        if await hand_btn.count() > 0 and await hand_btn.is_visible():
            await hand_btn.click()
            await self.page.wait_for_timeout(300)
            await hand_btn.click()
            actions_done.append("toggle_hand_twice")

        return {"actions": actions_done}

    async def background_tab(self, duration_s: float) -> None:
        other = await self.context.new_page()
        try:
            await other.set_content("<html><body><h3>Background Tab Simulation</h3></body></html>")
            await other.bring_to_front()
            await self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'));")
            await asyncio.sleep(duration_s)
        finally:
            await other.close()
            await self.page.bring_to_front()
            await self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'));")

    async def _ensure_cdp(self):
        if self._cdp is None:
            self._cdp = await self.context.new_cdp_session(self.page)
            if self.shaper is not None and not self.shaper.use_netem:
                self.shaper.attach_cdp_fallback(self._cdp)
        return self._cdp

    async def apply_network_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        if self.shaper is not None:
            if not self.shaper.use_netem:
                await self._ensure_cdp()
            return await self.shaper.apply_profile(profile)
        cdp = await self._ensure_cdp()
        sh = NetemShaper(enabled=False)
        sh.attach_cdp_fallback(cdp)
        return await sh.apply_profile(profile)

    async def clear_network_profile(self) -> None:
        if self.shaper is not None:
            if not self.shaper.use_netem:
                await self._ensure_cdp()
            await self.shaper.clear_shaping()
            return
        if self._cdp is not None:
            await self._cdp.send(
                "Network.emulateNetworkConditions",
                {"offline": False, "latency": 10, "downloadThroughput": -1, "uploadThroughput": -1},
            )

    async def simulate_network_drop(self, offline_s: float) -> str:
        if self.shaper is not None:
            if not self.shaper.use_netem:
                await self._ensure_cdp()
            return await self.shaper.blackout(offline_s)
        cdp = await self._ensure_cdp()
        await cdp.send("Network.enable")
        await cdp.send(
            "Network.emulateNetworkConditions",
            {"offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0},
        )
        await asyncio.sleep(offline_s)
        await cdp.send(
            "Network.emulateNetworkConditions",
            {"offline": False, "latency": 20, "downloadThroughput": -1, "uploadThroughput": -1},
        )
        return "cdp_fallback"

    async def reset_audio_play_counter(self) -> None:
        await self.page.evaluate("window.__DEV_QA__?.resetPlayCounter?.()")

    async def reset_recovery_events(self) -> None:
        await self.page.evaluate("window.__DEV_QA__?.resetRecoveryEvents?.()")

    async def set_camera(self, enabled: bool) -> bool:
        off_btn = self.page.locator(
            '[data-testid="ctrl-camera-off"], button[title="Camera off"], button[title*="Turn off camera" i], [data-testid="ctrl-turn-off-camera"]'
        ).first
        on_btn = self.page.locator(
            '[data-testid="ctrl-camera-on"], button[title="Camera on"], button[title*="Turn on camera" i], [data-testid="ctrl-turn-on-camera"]'
        ).first
        if enabled:
            self.camera_requested = True
            if await off_btn.count() > 0 and await off_btn.is_visible():
                self.camera_already_on = True
                self.camera_click_succeeded = True
                return True
            if await on_btn.count() > 0 and await on_btn.is_visible():
                await on_btn.click()
                self.camera_click_succeeded = True
                return True
            self.camera_click_succeeded = False
            return False
        else:
            if await on_btn.count() > 0 and await on_btn.is_visible():
                return True
            if await off_btn.count() > 0 and await off_btn.is_visible():
                await off_btn.click()
                return True
            return False

    async def detect_audio_only_notice(self) -> Dict[str, Any]:
        return await self.page.evaluate(
            r"""() => {
                const body = (document.body?.innerText || '');
                const bannerEl = document.querySelector('[data-testid="weak-connection-banner"]');
                const degradationStage = window.__KONN3CT_WEBRTC__?.degradationStage || null;
                const hasBannerText =
                    Boolean(bannerEl && bannerEl.offsetParent !== null) ||
                    /audio[- ]only|low[- ]data mode|video (disabled|suppressed|paused) (due to poor|for voice clarity)/i.test(body);
                const btns = Array.from(document.querySelectorAll('button')).filter(b => b.offsetParent !== null);
                const restoreBtn = btns.find(b => /restore video/i.test(b.innerText || '')) || null;
                const isDismiss = (b) => {
                    const t = (b.innerText || '').trim();
                    const a = (b.getAttribute('aria-label') || '');
                    return /dismiss/i.test(t) || /dismiss/i.test(a) || t === '✕' || t === '×';
                };
                const meetingCtx = window.__KONN3CT_MEETING__;
                const audioOnlyFlag = Boolean(
                    window.__KONN3CT_WEBRTC__?.isAudioOnlyMode ||
                    meetingCtx?.isAudioOnlyMode ||
                    degradationStage === 'audio_only'
                );
                let dismissBtn = null;
                if (restoreBtn) {
                    let node = restoreBtn.parentElement;
                    for (let i = 0; i < 4 && node && !dismissBtn; i++, node = node.parentElement) {
                        dismissBtn = Array.from(node.querySelectorAll('button')).find(
                            b => b.offsetParent !== null && b !== restoreBtn && isDismiss(b)
                        ) || null;
                    }
                }
                if (!dismissBtn && (hasBannerText || audioOnlyFlag)) {
                    dismissBtn = btns.find(b => b !== restoreBtn && isDismiss(b)) || null;
                }
                return {
                    hasBanner: hasBannerText || audioOnlyFlag,
                    hasBannerText,
                    hasRestoreButton: Boolean(restoreBtn),
                    hasDismissButton: Boolean(dismissBtn),
                    audioOnlyFlag,
                    degradationStage
                };
            }"""
        )

    async def dismiss_audio_only_notice(self) -> bool:
        direct_btn = self.page.locator('[data-testid="weak-connection-banner"] button[aria-label*="Dismiss" i]').first
        if await direct_btn.count() > 0 and await direct_btn.is_visible():
            await direct_btn.click()
            return True
        found_in_banner = await self.page.evaluate(
            """() => {
                document.querySelectorAll('[data-qa-ao-dismiss]').forEach(el => el.removeAttribute('data-qa-ao-dismiss'));
                const btns = Array.from(document.querySelectorAll('button')).filter(b => b.offsetParent !== null);
                const isDismiss = (b) => {
                    const t = (b.innerText || '').trim();
                    const a = (b.getAttribute('aria-label') || '');
                    return /dismiss/i.test(t) || /dismiss/i.test(a) || t === '✕' || t === '×';
                };
                const restoreBtn = btns.find(b => /restore video/i.test(b.innerText || ''));
                if (restoreBtn) {
                    let node = restoreBtn.parentElement;
                    for (let i = 0; i < 4 && node; i++, node = node.parentElement) {
                        const match = Array.from(node.querySelectorAll('button')).find(
                            b => b.offsetParent !== null && b !== restoreBtn && isDismiss(b)
                        );
                        if (match) {
                            match.setAttribute('data-qa-ao-dismiss', '1');
                            return true;
                        }
                    }
                }
                return false;
            }"""
        )
        if found_in_banner:
            btn = self.page.locator('[data-qa-ao-dismiss="1"]').first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                return True
        btn = self.page.locator(
            'button:has-text("Dismiss"), button[aria-label*="Dismiss audio" i], button[aria-label*="Dismiss" i], button:has-text("✕"), button:has-text("×")'
        ).first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def click_restore_video(self) -> bool:
        btn = self.page.locator('button:has-text("Restore Video"), button:has-text("Restore video")').first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def click_retry_connection(self) -> bool:
        btn = self.page.locator('button:has-text("Retry Connection")').first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click()
            return True
        return False

    async def get_participant_roster_check(self) -> Dict[str, Any]:
        return await self.page.evaluate(
            r"""(selfName) => {
                const body = (document.body?.innerText || '');
                const headerText = (document.querySelector('header')?.innerText || '');
                const ctx = window.__KONN3CT_MEETING__;
                const parts = Array.isArray(ctx?.participants) ? ctx.participants : [];
                const names = parts.map(p => (p.name || '').trim()).filter(Boolean);
                const ids = parts.map(p => p.participantId || p.id).filter(Boolean);

                const webrtc = window.__KONN3CT_WEBRTC__;
                const degradationStage = webrtc?.degradationStage || null;
                const wsOpen = Boolean(webrtc?.ws && webrtc.ws.readyState === 1);
                const domMatch = body.match(/Meeting\s*[·•]\s*(\d+)\s*participant/i);
                const domCount = domMatch ? Number(domMatch[1]) : 0;
                const count = parts.length || domCount;

                const hasConnFailed = /Connection Failed/i.test(body);
                const hasLocalReconnecting = (degradationStage === 'disconnected') || /\bReconnecting\b/i.test(headerText);
                const hasHeaderConnected = /\bConnected\b/i.test(headerText) && !/\bDisconnected\b/i.test(headerText) && !hasConnFailed && !hasLocalReconnecting;
                const connected = (wsOpen || hasHeaderConnected) && !hasConnFailed && !hasLocalReconnecting && (count > 0);

                const selfLower = (selfName || '').trim().toLowerCase();
                const leafMatches = Array.from(document.querySelectorAll('span, div, p')).filter((el) => {
                    if (el.offsetParent === null) return false;
                    const txt = (el.innerText || '').trim();
                    if (!txt || txt.length > 80) return false;
                    const matchesSelf = (selfLower && txt.toLowerCase() === selfLower) || /\(you\)/i.test(txt);
                    if (!matchesSelf) return false;
                    return !Array.from(el.children).some((c) => {
                        const ct = (c.innerText || '').trim();
                        return (selfLower && ct.toLowerCase() === selfLower) || /\(you\)/i.test(ct);
                    });
                });
                let selfNameTileCount = 0;
                if (selfLower) {
                    const exactSelf = leafMatches.filter(el => (el.innerText || '').trim().toLowerCase() === selfLower);
                    const youBadges = leafMatches.filter(el => /\(you\)/i.test((el.innerText || '').trim()));
                    selfNameTileCount = Math.max(exactSelf.length, youBadges.length);
                } else {
                    selfNameTileCount = leafMatches.length;
                }
                const duplicateSelfCount = Math.max(0, selfNameTileCount - 1);

                return {
                    count,
                    connected,
                    wsOpen,
                    degradationStage,
                    uniqueIds: new Set(ids).size,
                    duplicateIds: ids.length - new Set(ids).size,
                    duplicateSelfCount,
                    duplicateNames: names.length - new Set(names).size,
                    hasLocalAudioProducer: Boolean(webrtc?.localAudioProducer && !webrtc?.localAudioProducer?.closed)
                };
            }""",
            self.name,
        )

    async def collect_telemetry(self) -> Dict[str, Any]:
        raw = await self.page.evaluate(
            r"""async () => {
                const qa = window.__DEV_QA__ || {};
                let outboundAudioPackets = 0;
                let outboundAudioBytes = 0;
                let inboundAudioPackets = 0;
                let inboundAudioBytes = 0;
                let inboundAudioLost = 0;
                let outboundVideoPackets = 0;
                let outboundVideoBytes = 0;
                let inboundVideoPackets = 0;
                let inboundVideoBytes = 0;
                let inboundVideoPacketsLost = 0;
                let inboundVideoJitterMs = null;
                let framesReceived = 0;
                let framesDecoded = 0;
                let framesDropped = 0;
                let framesEncoded = 0;
                let framesPerSecond = null;
                let frameWidth = 0;
                let frameHeight = 0;
                let inboundPliCount = 0;
                let outboundPliCount = 0;
                let inboundNackCount = 0;
                let mediaRttMs = null;
                let availableOutgoingBitrate = null;
                const activeSimulcastLayers = [];

                const pcs = [];
                if (Array.isArray(qa.peerConnections)) pcs.push(...qa.peerConnections);
                const client = window.__KONN3CT_WEBRTC__;
                if (client?.sendTransport?._handler?._pc) pcs.push(client.sendTransport._handler._pc);
                if (client?.recvTransport?._handler?._pc) pcs.push(client.recvTransport._handler._pc);

                const seenPCs = Array.from(new Set(pcs.filter(Boolean)));
                for (const pc of seenPCs) {
                    if (pc.connectionState === 'closed' || pc.signalingState === 'closed') continue;
                    try {
                        const stats = await pc.getStats();
                        stats.forEach((r) => {
                            if (r.type === 'outbound-rtp' && (r.kind === 'audio' || r.mediaType === 'audio')) {
                                outboundAudioPackets += Number(r.packetsSent || 0);
                                outboundAudioBytes += Number(r.bytesSent || 0);
                            } else if (r.type === 'inbound-rtp' && (r.kind === 'audio' || r.mediaType === 'audio')) {
                                inboundAudioPackets += Number(r.packetsReceived || 0);
                                inboundAudioBytes += Number(r.bytesReceived || 0);
                                inboundAudioLost += Number(r.packetsLost || 0);
                            } else if (r.type === 'outbound-rtp' && (r.kind === 'video' || r.mediaType === 'video')) {
                                outboundVideoPackets += Number(r.packetsSent || 0);
                                outboundVideoBytes += Number(r.bytesSent || 0);
                                framesEncoded += Number(r.framesEncoded || 0);
                                outboundPliCount += Number(r.pliCount || 0);
                                activeSimulcastLayers.push({
                                    rid: r.rid || null,
                                    ssrc: r.ssrc || null,
                                    width: Number(r.frameWidth || 0),
                                    height: Number(r.frameHeight || 0),
                                    framesEncoded: Number(r.framesEncoded || 0),
                                    active: r.active !== false
                                });
                            } else if (r.type === 'inbound-rtp' && (r.kind === 'video' || r.mediaType === 'video')) {
                                inboundVideoPackets += Number(r.packetsReceived || 0);
                                inboundVideoBytes += Number(r.bytesReceived || 0);
                                inboundVideoPacketsLost += Number(r.packetsLost || 0);
                                if (typeof r.framesPerSecond === 'number') {
                                    framesPerSecond = Number(r.framesPerSecond.toFixed(1));
                                }
                                if (typeof r.jitter === 'number') {
                                    const jMs = Number((r.jitter * 1000).toFixed(2));
                                    inboundVideoJitterMs = inboundVideoJitterMs === null ? jMs : Math.max(inboundVideoJitterMs, jMs);
                                }
                                framesReceived += Number(r.framesReceived || 0);
                                framesDecoded += Number(r.framesDecoded || 0);
                                framesDropped += Number(r.framesDropped || 0);
                                inboundPliCount += Number(r.pliCount || 0);
                                inboundNackCount += Number(r.nackCount || 0);
                                if (r.frameWidth) frameWidth = Math.max(frameWidth, Number(r.frameWidth));
                                if (r.frameHeight) frameHeight = Math.max(frameHeight, Number(r.frameHeight));
                            } else if (r.type === 'candidate-pair' && (r.nominated || r.state === 'succeeded')) {
                                if (typeof r.currentRoundTripTime === 'number') {
                                    const rtt = Number((r.currentRoundTripTime * 1000).toFixed(1));
                                    mediaRttMs = mediaRttMs === null ? rtt : Math.min(mediaRttMs, rtt);
                                }
                                if (typeof r.availableOutgoingBitrate === 'number') {
                                    availableOutgoingBitrate = Math.round(r.availableOutgoingBitrate);
                                }
                            }
                        });
                    } catch (_) {}
                }

                const audioElements = Array.from(
                    document.querySelectorAll('audio[data-participant-audio="true"]')
                ).map((el) => ({
                    paused: Boolean(el.paused),
                    muted: Boolean(el.muted),
                    readyState: Number(el.readyState || 0),
                    currentTime: Number(el.currentTime || 0),
                    hasSrcObject: Boolean(el.srcObject)
                }));

                const videoElements = Array.from(
                    document.querySelectorAll('video')
                ).map((el) => {
                    let isLocal = el.getAttribute('data-is-local') === 'true' || Boolean(el.closest('[data-is-local="true"]'));
                    if (!isLocal) {
                        let node = el.parentElement;
                        for (let i = 0; i < 6 && node; i++, node = node.parentElement) {
                            const txt = (node.innerText || '').trim();
                            if (txt && txt.length < 200) {
                                if (/\(you\)/i.test(txt)) { isLocal = true; }
                                break;
                            }
                        }
                    }
                    return {
                        videoWidth: Number(el.videoWidth || 0),
                        videoHeight: Number(el.videoHeight || 0),
                        currentTime: Number(el.currentTime || 0),
                        paused: Boolean(el.paused),
                        readyState: Number(el.readyState || 0),
                        hasSrcObject: Boolean(el.srcObject),
                        isLocal
                    };
                });

                const acStates = Array.isArray(qa.audioContexts)
                    ? qa.audioContexts.map((ac) => ac.state)
                    : [];

                const rawAudioTrack = client?.rawAudioTrack || client?.localAudioTrack;
                const localAudioTrackState = rawAudioTrack
                    ? (rawAudioTrack.readyState === 'ended' ? 'ended' : (rawAudioTrack.muted ? 'muted' : 'live'))
                    : null;

                const vProd = client?.localVideoProducer || null;
                const aProd = client?.localAudioProducer || null;
                const rawVideoTrack = vProd?.track || client?.localVideoTrack || null;
                let cameraSourceResolution = null;
                let cameraSourceFps = null;
                if (rawVideoTrack && typeof rawVideoTrack.getSettings === 'function') {
                    try {
                        const s = rawVideoTrack.getSettings();
                        if (s && (s.width || s.height)) cameraSourceResolution = `${s.width || 0}x${s.height || 0}`;
                        if (s && typeof s.frameRate === 'number') cameraSourceFps = Number(s.frameRate.toFixed(1));
                    } catch (_) {}
                }
                let cameraPermission = null;
                try {
                    if (navigator.permissions && typeof navigator.permissions.query === 'function') {
                        const perm = await navigator.permissions.query({ name: 'camera' });
                        cameraPermission = perm.state;
                    }
                } catch (_) {}

                const remoteVideoConsumers = [];
                const rawConsumers = client?.consumers;
                if (rawConsumers) {
                    const iter = rawConsumers instanceof Map
                        ? Array.from(rawConsumers.values())
                        : (typeof rawConsumers === 'object' ? Object.values(rawConsumers) : []);
                    for (const c of iter) {
                        if (!c || (c.kind && c.kind !== 'video')) continue;
                        const t = c.track || null;
                        remoteVideoConsumers.push({
                            consumerId: c.id || null,
                            producerId: c.producerId || null,
                            kind: c.kind || 'video',
                            paused: Boolean(c.paused),
                            trackEnabled: t ? Boolean(t.enabled) : null,
                            trackMuted: t ? Boolean(t.muted) : null,
                            trackReadyState: t ? t.readyState : null,
                            preferredSpatialLayer: c.preferredSpatialLayer ?? c.currentLayers?.spatialLayer ?? null,
                            currentSpatialLayer: c.currentSpatialLayer ?? c.currentLayers?.spatialLayer ?? null
                        });
                    }
                }

                const meetingCtx = window.__KONN3CT_MEETING__;
                const localPart = Array.isArray(meetingCtx?.participants)
                    ? meetingCtx.participants.find((p) => p && (p.isLocal || p.isYou))
                    : null;
                const speakingLocal = Boolean(
                    meetingCtx?.participants?.some((p) => (p.isLocal || p.isYou) && p.isSpeaking)
                );

                return {
                    pcCount: seenPCs.length,
                    participantId: localPart?.participantId || localPart?.id || client?.participantId || null,
                    sessionId: client?.sessionId || client?.meetingId || null,
                    outboundAudioPackets,
                    outboundAudioBytes,
                    inboundAudioPackets,
                    inboundAudioBytes,
                    inboundAudioLost,
                    outboundVideoPackets,
                    outboundVideoBytes,
                    inboundVideoPackets,
                    inboundVideoBytes,
                    inboundVideoPacketsLost,
                    inboundVideoJitterMs,
                    framesReceived,
                    framesDecoded,
                    framesDropped,
                    framesEncoded,
                    framesPerSecond,
                    frameWidth,
                    frameHeight,
                    inboundPliCount,
                    outboundPliCount,
                    inboundNackCount,
                    mediaRttMs,
                    availableOutgoingBitrate,
                    activeSimulcastLayers,
                    hasLocalVideoProducer: Boolean(vProd && !vProd.closed),
                    localVideoProducerId: vProd?.id || null,
                    localVideoProducerPaused: vProd ? Boolean(vProd.paused) : null,
                    localAudioProducerId: aProd?.id || null,
                    cameraTrackEnabled: rawVideoTrack ? Boolean(rawVideoTrack.enabled) : null,
                    cameraTrackMuted: rawVideoTrack ? Boolean(rawVideoTrack.muted) : null,
                    cameraTrackReadyState: rawVideoTrack ? rawVideoTrack.readyState : null,
                    cameraSourceResolution,
                    cameraSourceFps,
                    cameraPermission,
                    remoteVideoConsumers,
                    audioElements,
                    videoElements,
                    audioContextStates: acStates,
                    audioPlayCalls: Number(qa.audioPlayCalls || 0),
                    playErrors: Array.isArray(qa.audioErrors) ? qa.audioErrors : [],
                    wsRecoveryEvents: Array.isArray(qa.wsRecoveryEvents) ? qa.wsRecoveryEvents : [],
                    localAudioTrackState,
                    speakingLocal,
                    desiredMicMuted: client?.getDesiredMicMuted?.() ?? null
                };
            }"""
        )

        return {
            "pc_count": raw["pcCount"],
            "participant_id": raw["participantId"],
            "session_id": raw["sessionId"],
            "outbound_audio_packets": raw["outboundAudioPackets"],
            "outbound_audio_bytes": raw["outboundAudioBytes"],
            "inbound_audio_packets": raw["inboundAudioPackets"],
            "inbound_audio_bytes": raw["inboundAudioBytes"],
            "inbound_audio_lost": raw["inboundAudioLost"],
            "outbound_video_packets": raw["outboundVideoPackets"],
            "outbound_video_bytes": raw["outboundVideoBytes"],
            "inbound_video_packets": raw["inboundVideoPackets"],
            "inbound_video_bytes": raw["inboundVideoBytes"],
            "inbound_video_packets_lost": raw["inboundVideoPacketsLost"],
            "inbound_video_jitter_ms": raw["inboundVideoJitterMs"],
            "frames_received": raw["framesReceived"],
            "frames_decoded": raw["framesDecoded"],
            "frames_dropped": raw["framesDropped"],
            "frames_encoded": raw["framesEncoded"],
            "frames_per_second": raw["framesPerSecond"],
            "frame_width": raw["frameWidth"],
            "frame_height": raw["frameHeight"],
            "inbound_pli_count": raw["inboundPliCount"],
            "outbound_pli_count": raw["outboundPliCount"],
            "inbound_nack_count": raw["inboundNackCount"],
            "media_rtt_ms": raw["mediaRttMs"],
            "available_outgoing_bitrate": raw["availableOutgoingBitrate"],
            "active_simulcast_layers": raw["activeSimulcastLayers"],
            "has_local_video_producer": raw["hasLocalVideoProducer"],
            "local_video_producer_id": raw["localVideoProducerId"],
            "local_video_producer_paused": raw["localVideoProducerPaused"],
            "local_audio_producer_id": raw["localAudioProducerId"],
            "camera_track_enabled": raw["cameraTrackEnabled"],
            "camera_track_muted": raw["cameraTrackMuted"],
            "camera_track_ready_state": raw["cameraTrackReadyState"],
            "camera_source_resolution": raw["cameraSourceResolution"],
            "camera_source_fps": raw["cameraSourceFps"],
            "camera_permission": raw["cameraPermission"],
            "remote_video_consumers": raw["remoteVideoConsumers"],
            "audio_elements": raw["audioElements"],
            "video_elements": raw["videoElements"],
            "audio_context_states": raw["audioContextStates"],
            "audio_play_calls": raw["audioPlayCalls"],
            "play_errors": raw["playErrors"],
            "ws_recovery_events": raw["wsRecoveryEvents"],
            "local_audio_track_state": raw["localAudioTrackState"],
            "speaking_local": raw["speakingLocal"],
            "desired_mic_muted": raw["desiredMicMuted"],
            "console_errors": list(self.console_errors),
            "page_errors": list(self.page_errors),
        }

    async def get_room_participants_snapshot(self, automated_names: Optional[List[str]] = None) -> Dict[str, Any]:
        """Distinguishes automated QA bot participants from human participants in the active room (QA-07)."""
        auto_set = [n.strip().lower() for n in (automated_names or []) if n]
        snap = await self.page.evaluate(
            r"""(autoNames) => {
                const ctx = window.__KONN3CT_MEETING__;
                const parts = Array.isArray(ctx?.participants) ? ctx.participants : [];
                const isAuto = (name) => {
                    const low = (name || '').trim().toLowerCase();
                    if (!low) return false;
                    if (autoNames.includes(low)) return true;
                    return /^\[qa\]|\b(qa|anp|advnet|netres|hf00|mp|jrn|cx|soak|video)\s+(sender|receiver|viewer|peer|bot)\b/i.test(name || '');
                };
                const rows = parts.map(p => ({
                    id: p.participantId || p.id || null,
                    name: p.name || '',
                    is_local: Boolean(p.isLocal || p.isYou),
                    role: isAuto(p.name) ? 'automated' : 'human',
                }));
                return {
                    total: rows.length,
                    automated_count: rows.filter(r => r.role === 'automated').length,
                    human_count: rows.filter(r => r.role === 'human').length,
                    participants: rows,
                };
            }""",
            auto_set,
        )
        return snap

    async def collect_signaling_consistency_state(self) -> Dict[str, Any]:
        """Captures all 14 QA-25 signaling & Redis consistency fields (explicit UNAVAILABLE if unexposed)."""
        raw = await self.page.evaluate(
            r"""() => {
                const w = window.__KONN3CT_WEBRTC__ || {};
                const ctx = window.__KONN3CT_MEETING__ || {};
                const qa = window.__DEV_QA__ || {};
                const local = Array.isArray(ctx.participants)
                    ? ctx.participants.find(p => p && (p.isLocal || p.isYou))
                    : null;
                const val = (v) => (v === undefined || v === null || v === '') ? 'UNAVAILABLE' : v;
                return {
                    signaling_pod_id: val(w.signalingPodId || w.podId),
                    participant_id: val(local?.participantId || local?.id || w.participantId),
                    session_generation: val(w.sessionGeneration ?? local?.sessionGeneration),
                    camera_intent: val(w.cameraIntent ?? w.desiredCameraOn),
                    camera_state: val(local?.isVideoOn ?? (w.localVideoProducer ? !w.localVideoProducer.closed : null)),
                    microphone_state: val(local?.isAudioOn ?? (w.localAudioProducer ? !w.localAudioProducer.closed : null)),
                    audio_only_mode: val(w.isAudioOnlyMode ?? ctx.isAudioOnlyMode),
                    video_suspension_reason: val(w.videoSuspensionReason ?? w.degradationStage),
                    participant_state_revision: val(local?.stateRevision ?? w.participantStateRevision),
                    participant_snapshot_timestamp: val(ctx.snapshotTimestamp ?? w.participantSnapshotTimestamp),
                    redis_persistence_timestamp: val(w.redisPersistenceTimestamp),
                    websocket_reconnect_count: Array.isArray(qa.wsRecoveryEvents) ? qa.wsRecoveryEvents.length : 'UNAVAILABLE',
                    adaptation_epoch: val(w.adaptationEpoch),
                    stale_event_rejection: val(w.staleEventRejectionCount),
                };
            }"""
        )
        return raw

    async def verify_remote_video(
        self,
        *,
        expected_sender_name: Optional[str] = None,
        expected_rgb: Optional[tuple] = None,
        sample_s: float = 2.0,
        frames_decoded_delta: Optional[int] = None,
        rx_video_packets_delta: Optional[int] = None,
        intentionally_off: bool = False,
        policy_suppressed: bool = False,
        static_scene_allowed: bool = False,
    ) -> Dict[str, Any]:
        return await verify_remote_video_rendering(
            self.page,
            self_name=self.name,
            expected_sender_name=expected_sender_name,
            expected_rgb=expected_rgb,
            sample_s=sample_s,
            frames_decoded_delta=frames_decoded_delta,
            rx_video_packets_delta=rx_video_packets_delta,
            intentionally_off=intentionally_off,
            policy_suppressed=policy_suppressed,
            static_scene_allowed=static_scene_allowed,
        )

    async def verify_remote_audio(
        self,
        *,
        tx_audio_delta: int,
        rx_audio_delta: int,
        sender_telemetry: Optional[Dict[str, Any]] = None,
        receiver_telemetry: Optional[Dict[str, Any]] = None,
        expected_freq_hz: Optional[float] = None,
        sample_s: float = 1.5,
        intentionally_muted: bool = False,
    ) -> Dict[str, Any]:
        return await verify_remote_audio_signal(
            self.page,
            tx_audio_delta=tx_audio_delta,
            rx_audio_delta=rx_audio_delta,
            sender_telemetry=sender_telemetry,
            receiver_telemetry=receiver_telemetry,
            expected_freq_hz=expected_freq_hz,
            sample_s=sample_s,
            intentionally_muted=intentionally_muted,
        )

    async def install_banner_observer(self) -> None:
        """Installs a MutationObserver tracking Audio-Only / Live Captions banner transitions."""
        await self.page.evaluate(
            r"""() => {
                const qa = window.__DEV_QA__ || (window.__DEV_QA__ = {});
                qa.bannerTransitions = [];
                if (qa.__bannerObserver) {
                    try { qa.__bannerObserver.disconnect(); } catch (_) {}
                }
                const snap = () => {
                    const el = document.querySelector('[data-testid="weak-connection-banner"]');
                    const vis = Boolean(el && el.offsetParent !== null);
                    const stage = window.__KONN3CT_WEBRTC__?.degradationStage || null;
                    const txt = vis ? (el.innerText || '').trim().slice(0, 120) : '';
                    const last = qa.bannerTransitions[qa.bannerTransitions.length - 1];
                    if (!last || last.visible !== vis || last.stage !== stage) {
                        qa.bannerTransitions.push({ ts: Date.now(), visible: vis, stage, text: txt });
                    }
                };
                snap();
                const obs = new MutationObserver(() => snap());
                obs.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
                qa.__bannerObserver = obs;
            }"""
        )

    async def read_banner_transitions(self) -> List[Dict[str, Any]]:
        return await self.page.evaluate("() => (window.__DEV_QA__?.bannerTransitions || [])")

    async def inspect_dismiss_accessibility(self, activate_via_keyboard: bool = False) -> Dict[str, Any]:
        """Inspects Dismiss button ARIA label, focusability, touch size, and optional keyboard activation."""
        info = await self.page.evaluate(
            r"""() => {
                const el = document.querySelector('[data-testid="weak-connection-banner"] button[aria-label*="Dismiss" i]')
                    || Array.from(document.querySelectorAll('button')).find(b => b.offsetParent !== null && (/dismiss/i.test(b.innerText || '') || /dismiss/i.test(b.getAttribute('aria-label') || '')));
                if (!el) return { found: false };
                const rect = el.getBoundingClientRect();
                const tag = el.tagName.toLowerCase();
                const role = el.getAttribute('role') || (tag === 'button' ? 'button' : '');
                const tabIdx = el.tabIndex;
                return {
                    found: true,
                    ariaLabel: el.getAttribute('aria-label') || '',
                    title: el.getAttribute('title') || '',
                    text: (el.innerText || '').trim(),
                    role,
                    width: Math.round(rect.width),
                    height: Math.round(rect.height),
                    keyboardFocusable: tabIdx >= 0 && !el.disabled,
                    disabled: Boolean(el.disabled),
                    meetsMinTouchTarget: rect.width >= 24 && rect.height >= 24
                };
            }"""
        )
        if info.get("found") and activate_via_keyboard:
            btn = self.page.locator('[data-testid="weak-connection-banner"] button[aria-label*="Dismiss" i], button[aria-label*="Dismiss" i]').first
            try:
                await btn.focus()
                await self.page.keyboard.press("Enter")
                await asyncio.sleep(0.5)
                still_vis = await self.page.locator('[data-testid="weak-connection-banner"]').count() > 0
                info["keyboardActivatedDismiss"] = not still_vis
            except Exception as exc:
                info["keyboardActivatedDismiss"] = False
                info["keyboardError"] = str(exc)
        return info

    async def inspect_meeting_indicators(self) -> Dict[str, Any]:
        """Captures truthful snapshot of all connection, degradation, and media UI indicators."""
        return await self.page.evaluate(
            r"""() => {
                const body = (document.body?.innerText || '');
                const headerText = (document.querySelector('header')?.innerText || '');
                const w = window.__KONN3CT_WEBRTC__;
                const aoEl = document.querySelector('[data-testid="weak-connection-banner"]');
                const aoVis = Boolean(aoEl && aoEl.offsetParent !== null);
                const trVis = /Live Captions Mode/i.test(body);
                const retryBtn = Array.from(document.querySelectorAll('button')).find(b => b.offsetParent !== null && /retry connection/i.test(b.innerText || ''));
                const domMatch = body.match(/Meeting\s*[·•]\s*(\d+)\s*participant/i);
                const micUnmute = Boolean(document.querySelector('button[title="Unmute"], [data-testid="ctrl-unmute"]'));
                const camOnBtn = Boolean(document.querySelector('button[title="Camera on"], [data-testid="ctrl-camera-on"], button[title*="Turn on camera" i]'));
                return {
                    wsOpen: Boolean(w?.ws && w.ws.readyState === 1),
                    degradationStage: w?.degradationStage || null,
                    isAudioOnlyMode: Boolean(w?.isAudioOnlyMode),
                    headerConnected: /\bConnected\b/i.test(headerText) || (/\bConnected\b/i.test(body) && !/\bDisconnected\b/i.test(body)),
                    reconnectingVisible: /\bReconnecting\b/i.test(headerText) || w?.degradationStage === 'disconnected',
                    connectionFailedVisible: /Connection Failed/i.test(body),
                    retryButtonVisible: Boolean(retryBtn),
                    audioOnlyBannerVisible: aoVis,
                    audioOnlyText: aoVis ? (aoEl.innerText || '').trim().slice(0, 180) : '',
                    transcriptModeVisible: trVis,
                    micMuted: micUnmute,
                    cameraOff: camOnBtn,
                    participantCount: domMatch ? Number(domMatch[1]) : 0,
                    overflowX: document.documentElement.scrollWidth > (document.documentElement.clientWidth + 2),
                    fontScalePct: document.documentElement.style.fontSize || '100%'
                };
            }"""
        )

    async def set_mobile_layout_and_font(self, width: int = 360, height: int = 640, font_scale_pct: int = 100) -> Dict[str, Any]:
        """Tests compact viewport orientation & increased font size wrapping without horizontal overflow."""
        await self.page.set_viewport_size({"width": width, "height": height})
        await self.page.evaluate(f"document.documentElement.style.fontSize = '{int(font_scale_pct)}%'")
        await asyncio.sleep(0.4)
        res = await self.page.evaluate(
            r"""() => {
                const aoEl = document.querySelector('[data-testid="weak-connection-banner"]');
                const rect = aoEl ? aoEl.getBoundingClientRect() : null;
                return {
                    viewportW: window.innerWidth,
                    viewportH: window.innerHeight,
                    scrollW: document.documentElement.scrollWidth,
                    clientW: document.documentElement.clientWidth,
                    overflowX: document.documentElement.scrollWidth > (document.documentElement.clientWidth + 2),
                    bannerVisible: Boolean(aoEl && aoEl.offsetParent !== null),
                    bannerClipped: Boolean(rect && (rect.left < -2 || rect.right > window.innerWidth + 2))
                };
            }"""
        )
        res["fontScalePct"] = font_scale_pct
        return res

    async def collect_resource_metrics(self) -> Dict[str, Any]:
        """Collects JS heap, DOM node count, and active peer connection count for soak leak checks."""
        return await self.page.evaluate(
            r"""() => {
                const qa = window.__DEV_QA__ || {};
                const mem = performance && performance.memory ? performance.memory : null;
                const pcs = Array.isArray(qa.peerConnections) ? qa.peerConnections : [];
                const activePcs = pcs.filter(pc => pc && pc.connectionState !== 'closed').length;
                return {
                    jsHeapUsedMB: mem ? Number((mem.usedJSHeapSize / (1024 * 1024)).toFixed(2)) : null,
                    jsHeapTotalMB: mem ? Number((mem.totalJSHeapSize / (1024 * 1024)).toFixed(2)) : null,
                    domNodes: document.querySelectorAll('*').length,
                    activePeerConnections: activePcs
                };
            }"""
        )

    async def send_chat_and_check(self, peer: "BrowserParticipant", marker: str) -> bool:
        """Sends a unique chat marker from self and verifies it renders in peer's chat panel."""
        await self.trigger_ui_churn([marker])
        chat_btn = peer.page.locator('[data-testid="panel-chat"], button[title="Chat"]').first
        if await chat_btn.count() > 0 and await chat_btn.is_visible():
            await chat_btn.click()
            await asyncio.sleep(0.5)
        await asyncio.sleep(0.8)
        return await peer.page.locator(f"text={marker}").count() > 0

    async def toggle_hand_and_check(self, peer: "BrowserParticipant") -> bool:
        """Raises hand on self, asserts receiver sees Konn3ct hand-raise badge increase, then lowers hand."""
        js_count = """() => document.querySelectorAll('[data-testid^="tile-hand-raised-"], [title*="Raised hand" i], [title*="Hand raised" i]').length"""
        before = await peer.page.evaluate(js_count)
        hand_btn = self.page.locator(
            '[data-testid="ctrl-raise-hand"], button[title="Raise hand"]'
        ).first
        if await hand_btn.count() == 0 or not await hand_btn.is_visible():
            return False
        await hand_btn.click()
        after = before
        for _ in range(5):
            await asyncio.sleep(0.5)
            after = await peer.page.evaluate(js_count)
            if after > before:
                break
        lower_btn = self.page.locator(
            '[data-testid="ctrl-lower-hand"], button[title="Lower hand"], [data-testid="ctrl-raise-hand"], button[title="Raise hand"]'
        ).first
        if await lower_btn.count() > 0 and await lower_btn.is_visible():
            await lower_btn.click()
        return after > before

    async def send_reaction_and_verify(self, peer: "BrowserParticipant") -> bool:
        """Counts emoji reactions on peer BEFORE and AFTER click (eliminates static tile-name false positive)."""
        emoji = "👏"
        before = await peer.page.evaluate(
            f"() => (document.body.innerText.match(/{emoji}|🔥|👍/g) || []).length"
        )
        react_btn = self.page.locator('button[title="React"], button:has-text("React")').first
        if await react_btn.count() == 0 or not await react_btn.is_visible():
            return False
        await react_btn.click()
        await asyncio.sleep(0.3)
        emoji_btn = self.page.locator(f'button:has-text("{emoji}"), button:has-text("🔥"), button:has-text("👍")').first
        if await emoji_btn.count() == 0 or not await emoji_btn.is_visible():
            return False
        await emoji_btn.click()
        await asyncio.sleep(0.9)
        after = await peer.page.evaluate(
            f"() => (document.body.innerText.match(/{emoji}|🔥|👍/g) || []).length"
        )
        return after > before

    async def screenshot(self, path: Path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(path), full_page=False)
        return str(path)


class BrowserHarness:
    """Manages Playwright Chromium lifecycle with fake WebRTC media capture and optional Linux netem shaping."""

    def __init__(self, config: TargetConfig, use_netem: bool = False):
        self.config = config
        self.use_netem = use_netem
        self._pw = None
        self.browser: Optional[Browser] = None
        self.contexts: List[BrowserContext] = []
        self._launch_args: List[str] = []
        self._shaped_browsers: List[Browser] = []
        self._extra_browsers: List[Browser] = []
        self._shapers: List[NetemShaper] = []
        self._chosen_channel: Optional[str] = None
        self.browser_version: str = "unknown"
        self._xvfb_proc: Optional[subprocess.Popen] = None
        self._xvfb_display: Optional[str] = None
        self._preview_tasks: List[asyncio.Task] = []
        self._preview_run_id: Optional[str] = get_active_run_id()
        self._is_headless_linux = (
            os.name == "posix"
            and not os.environ.get("DISPLAY")
            and not os.environ.get("WAYLAND_DISPLAY")
        )
        self._needs_xvfb = bool(self.config.headed and self._is_headless_linux and is_xvfb_available())
        self._effective_headed = bool(self.config.headed and (not self._is_headless_linux or self._needs_xvfb))

    async def _start_xvfb(self) -> Optional[str]:
        """Starts an isolated Xvfb virtual display and waits for its UNIX socket."""
        for num in range(99, 200):
            sock = Path(f"/tmp/.X11-unix/X{num}")
            lock = Path(f"/tmp/.X{num}-lock")
            if sock.exists() or lock.exists():
                continue
            proc = subprocess.Popen(
                ["Xvfb", f":{num}", "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-ac"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(30):
                if proc.poll() is not None:
                    break
                if sock.exists():
                    self._xvfb_proc = proc
                    return f":{num}"
                await asyncio.sleep(0.1)
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        return None

    async def __aenter__(self) -> "BrowserHarness":
        wav_path = ensure_synthetic_wav()
        if self._needs_xvfb:
            self._xvfb_display = await self._start_xvfb()
            if not self._xvfb_display:
                self._effective_headed = False

        self._pw = await async_playwright().start()
        self._launch_args = [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={wav_path}",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-features=WebRtcHideLocalIpsWithMdns",
            "--auto-select-desktop-capture-source=Entire screen",
            "--window-size=1280,800",
        ]
        if os.name == "posix":
            self._launch_args.extend(["--no-sandbox", "--disable-dev-shm-usage"])

        errors: List[str] = []
        for channel in (None, "chrome", "msedge"):
            try:
                launch_kwargs: Dict[str, Any] = {"headless": not self._effective_headed, "args": self._launch_args}
                if self._xvfb_display:
                    launch_kwargs["env"] = {**os.environ, "DISPLAY": self._xvfb_display}
                if channel:
                    launch_kwargs["channel"] = channel
                self.browser = await self._pw.chromium.launch(**launch_kwargs)
                self._chosen_channel = channel
                try:
                    self.browser_version = self.browser.version
                except Exception:
                    self.browser_version = "unknown"
                return self
            except Exception as exc:
                errors.append(f"{channel or 'chromium'}: {exc}")
        if self._xvfb_proc is not None:
            try:
                self._xvfb_proc.terminate()
                self._xvfb_proc.wait(timeout=3.0)
            except Exception:
                try:
                    self._xvfb_proc.kill()
                except Exception:
                    pass
            self._xvfb_proc = None
        raise RuntimeError("Failed to launch browser via Playwright -> " + " | ".join(errors))

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        for t in self._preview_tasks:
            t.cancel()
        if self._preview_tasks:
            await asyncio.gather(*self._preview_tasks, return_exceptions=True)
            self._preview_tasks.clear()
        try:
            for ctx in self.contexts:
                try:
                    await asyncio.wait_for(ctx.close(), timeout=5.0)
                except Exception:
                    pass
            for br in self._shaped_browsers:
                try:
                    await asyncio.wait_for(br.close(), timeout=5.0)
                except Exception:
                    pass
            for br in self._extra_browsers:
                try:
                    await asyncio.wait_for(br.close(), timeout=5.0)
                except Exception:
                    pass
            for sh in self._shapers:
                try:
                    sh.cleanup()
                except Exception:
                    pass
            if self.browser:
                try:
                    await asyncio.wait_for(self.browser.close(), timeout=5.0)
                except Exception:
                    pass
            if self._pw:
                try:
                    await asyncio.wait_for(self._pw.stop(), timeout=5.0)
                except Exception:
                    pass
        finally:
            if self._xvfb_proc is not None:
                try:
                    self._xvfb_proc.terminate()
                    self._xvfb_proc.wait(timeout=3.0)
                except Exception:
                    try:
                        self._xvfb_proc.kill()
                    except Exception:
                        pass
                self._xvfb_proc = None

    async def create_participant(
        self,
        name: str,
        shaped: bool = False,
        media_profile_index: Optional[int] = None,
        camera_resolution: Optional[str] = None,
        camera_fps: Optional[int] = None,
    ) -> BrowserParticipant:
        assert self.browser is not None
        shaper: Optional[NetemShaper] = None
        target_browser = self.browser
        participant_args = list(self._launch_args)
        media_profile: Optional[Dict[str, Any]] = None

        if media_profile_index is not None:
            cam_prof = resolve_camera_profile(camera_resolution, camera_fps)
            media_profile = get_media_profile(media_profile_index)
            y4m_path = ensure_distinct_y4m(
                media_profile_index,
                width=cam_prof["width"],
                height=cam_prof["height"],
                fps=cam_prof["fps"],
            )
            wav_path = ensure_distinct_wav(media_profile_index)
            media_profile["y4m_path"] = y4m_path
            media_profile["wav_path"] = wav_path
            media_profile["camera_resolution"] = f"{cam_prof['width']}x{cam_prof['height']}"
            media_profile["camera_fps"] = cam_prof["fps"]
            participant_args = [
                a for a in participant_args if not a.startswith("--use-file-for-fake-")
            ]
            participant_args.append(f"--use-file-for-fake-video-capture={y4m_path}")
            participant_args.append(f"--use-file-for-fake-audio-capture={wav_path}")

        if shaped:
            shaper = NetemShaper(enabled=bool(self.use_netem and self.config.enable_linux_netem))
            self._shapers.append(shaper)
            if shaper.use_netem:
                target_browser = await shaper.launch_browser_in_netns(
                    self._pw,
                    participant_args,
                    headed=self._effective_headed,
                    display=self._xvfb_display,
                )
                self._shaped_browsers.append(target_browser)
            elif media_profile_index is not None:
                launch_kwargs: Dict[str, Any] = {
                    "headless": not self._effective_headed,
                    "args": participant_args,
                }
                if self._xvfb_display:
                    launch_kwargs["env"] = {**os.environ, "DISPLAY": self._xvfb_display}
                if self._chosen_channel:
                    launch_kwargs["channel"] = self._chosen_channel
                target_browser = await self._pw.chromium.launch(**launch_kwargs)
                self._extra_browsers.append(target_browser)
        elif media_profile_index is not None:
            launch_kwargs = {
                "headless": not self._effective_headed,
                "args": participant_args,
            }
            if self._xvfb_display:
                launch_kwargs["env"] = {**os.environ, "DISPLAY": self._xvfb_display}
            if self._chosen_channel:
                launch_kwargs["channel"] = self._chosen_channel
            target_browser = await self._pw.chromium.launch(**launch_kwargs)
            self._extra_browsers.append(target_browser)

        ctx = await target_browser.new_context(
            permissions=["microphone", "camera"],
            viewport={"width": 1280, "height": 800},
        )
        await ctx.add_init_script(MONITOR_INIT_SCRIPT)
        self.contexts.append(ctx)
        page = await ctx.new_page()

        if self.config.headed and self._preview_run_id:
            run_id = self._preview_run_id
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_").lower() or "bot"
            frame_id = f"p{len(self._preview_tasks) + 1}_{slug}"

            async def _capture_loop(p: Page, rid: str, fid: str, label: str) -> None:
                while not p.is_closed():
                    try:
                        jpg = await p.screenshot(type="jpeg", quality=60, full_page=False, timeout=4000)
                        live_preview.update_frame(rid, fid, label, jpg)
                    except asyncio.CancelledError:
                        break
                    except Exception:
                        pass
                    try:
                        await asyncio.sleep(1.2)
                    except asyncio.CancelledError:
                        break

            self._preview_tasks.append(asyncio.create_task(_capture_loop(page, run_id, frame_id, name)))

        bp = BrowserParticipant(name=name, context=ctx, page=page, config=self.config, shaper=shaper)
        bp.media_profile = media_profile
        return bp
