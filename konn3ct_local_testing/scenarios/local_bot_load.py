"""Multi-bot local WebRTC + media stream load runner wrapping bots/py_guest.py."""

from __future__ import annotations

import asyncio
import collections
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.config import BASE_DIR, TargetConfig
from core.health import preflight_check
from core.redactor import redact_text
from scenarios.base import BaseScenario, LogCallback


class LocalBotLoadScenario(BaseScenario):
    id = "local_bot_load"
    name = "Local Multi-Bot WebRTC & Media Load"
    category = "bots"
    description = (
        "Spawns headless Python/aiortc bots with synthetic animated camera cards, continuous screen share, "
        "reactions with sender names, chat, and hand raises against the developer's configured room."
    )
    default_options = {
        "bots": 5,
        "duration_s": 30,
        "webrtc_enabled": True,
        "auto_camera": True,
        "auto_screen_share": True,
    }

    async def run(
        self,
        config: TargetConfig,
        options: Dict[str, Any],
        log_cb: LogCallback,
        report_dir: Path,
    ) -> Dict[str, Any]:
        health = await preflight_check(config)
        if not health["ok"]:
            return {
                "status": "FAIL — PREFLIGHT BLOCKED",
                "room_id": config.room,
                "checks": [{"name": "Preflight HTTP 200", "status": "FAIL", "detail": "; ".join(health["errors"])}],
                "summary": "Target unreachable.",
            }

        bots_count = max(1, int(options.get("bots", 5)))
        duration_s = max(10, int(options.get("duration_s", 30)))
        webrtc_enabled = bool(options.get("webrtc_enabled", True))
        auto_camera = bool(options.get("auto_camera", True))
        auto_screen_share = bool(options.get("auto_screen_share", True))
        room_id = options.get("room") or config.room or f"playwright-bots-{uuid.uuid4().hex[:6]}"

        bots_dir = BASE_DIR / "bots"
        jsonl_path = report_dir / "bot_events.jsonl"

        cmd: List[str] = [
            sys.executable,
            "-u",
            str(bots_dir / "py_guest.py"),
            "--room",
            room_id,
            "--frontend",
            config.frontend_url,
            "--signal",
            config.signal_domain,
            "--bots",
            str(bots_count),
            "--batch",
            str(min(bots_count, 10)),
            "--stagger",
            "1",
            "--camera-publishers",
            f"1-{min(bots_count, 5)}",
            "--mic-publishers",
            f"1-{min(bots_count, 5)}",
            "--screen-share-publishers",
            "2" if bots_count >= 2 else "1",
            "--test-scenarios",
            "camera_toggle,mic_toggle,hand_raise,reaction,chat",
            "--action-interval",
            "8",
            "--chat-interval",
            "20",
            "--leave",
            str(duration_s),
            "--no-cross-confirm",
            "--report-log",
            str(jsonl_path),
        ]
        if webrtc_enabled:
            cmd.append("--webrtc-enabled")
        if auto_camera:
            cmd.append("--auto-camera")
        if auto_screen_share:
            cmd.append("--auto-screen-share")

        log_cb(f"[BotLoad] Launching {bots_count} bot(s) for {duration_s}s against room '{room_id}'...")
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(bots_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        secret_list = [config.external_api_key] if config.external_api_key else None
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                decoded = redact_text(line.decode("utf-8", errors="replace").rstrip(), secret_list)
                if decoded and "DeprecationWarning" not in decoded:
                    log_cb(decoded)
            await asyncio.wait_for(proc.wait(), timeout=float(duration_s + 30))
        except asyncio.CancelledError:
            proc.terminate()
            await proc.wait()
            raise
        except asyncio.TimeoutError:
            proc.terminate()
            await proc.wait()

        # Summarize JSONL telemetry
        event_counts: collections.Counter = collections.Counter()
        joined = 0
        failures = 0
        if jsonl_path.exists():
            for raw in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not raw.strip():
                    continue
                try:
                    ev = json.loads(raw)
                except Exception:
                    continue
                etype = ev.get("event")
                if etype == "bot_joined":
                    joined += 1
                st = ev.get("status") or ev.get("final_status")
                act = ev.get("action_type") or ev.get("action")
                if st in ("failed", "timed_out"):
                    failures += 1
                if act and st:
                    event_counts[f"{act}:{st}"] += 1

        checks = [
            {
                "name": "Bots Joined Room",
                "status": "PASS" if joined == bots_count else ("WARN" if joined > 0 else "FAIL"),
                "detail": f"{joined}/{bots_count} bots joined cleanly",
            },
            {
                "name": "Signaling & Media Action Telemetry",
                "status": "PASS" if failures == 0 and joined > 0 else "WARN",
                "detail": f"failures/timeouts={failures}; breakdown={dict(event_counts)}",
            },
        ]
        status = "PASS" if joined == bots_count and failures == 0 else ("FAIL" if joined == 0 else "WARN")
        return {
            "status": status,
            "room_id": room_id,
            "checks": checks,
            "event_counts": dict(event_counts),
            "summary": f"Ran {bots_count} bots in `{room_id}` for {duration_s}s ({joined} joined, {failures} failures/timeouts).",
        }
