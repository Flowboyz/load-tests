"""In-memory live browser viewport preview store for headed QA portal runs."""

from __future__ import annotations

import contextvars
import datetime
import threading
from typing import Any, Dict, List, Optional

_MAX_RUNS = 20
_current_run_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("qa_current_run_id", default=None)


def set_active_run_id(run_id: Optional[str]) -> contextvars.Token:
    return _current_run_id.set(run_id)


def reset_active_run_id(token: contextvars.Token) -> None:
    _current_run_id.reset(token)


def get_active_run_id() -> Optional[str]:
    return _current_run_id.get()


class LivePreviewStore:
    """Thread-safe store keeping the latest JPEG frame per bot browser window."""

    def __init__(self, max_runs: int = _MAX_RUNS) -> None:
        self._lock = threading.Lock()
        self._max_runs = max_runs
        self._runs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []

    def register_run(self, run_id: str, enabled: bool) -> None:
        if not run_id:
            return
        with self._lock:
            if run_id not in self._runs:
                self._order.append(run_id)
            self._runs[run_id] = {
                "enabled": bool(enabled),
                "frames": {},
                "frame_order": [],
            }
            while len(self._order) > self._max_runs:
                old_id = self._order.pop(0)
                self._runs.pop(old_id, None)

    def update_frame(self, run_id: str, frame_id: str, name: str, jpeg_bytes: bytes) -> None:
        if not run_id or not frame_id or not jpeg_bytes:
            return
        now_iso = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            entry = self._runs.get(run_id)
            if entry is None:
                self._order.append(run_id)
                entry = {"enabled": True, "frames": {}, "frame_order": []}
                self._runs[run_id] = entry
                while len(self._order) > self._max_runs:
                    old_id = self._order.pop(0)
                    self._runs.pop(old_id, None)
            frames = entry["frames"]
            prev = frames.get(frame_id)
            seq = (prev["seq"] + 1) if prev else 1
            if frame_id not in frames:
                entry["frame_order"].append(frame_id)
            frames[frame_id] = {
                "id": frame_id,
                "name": name,
                "jpeg": jpeg_bytes,
                "updated_at": now_iso,
                "seq": seq,
            }

    def list_frames(self, run_id: str) -> Dict[str, Any]:
        with self._lock:
            entry = self._runs.get(run_id)
            if not entry:
                return {"enabled": False, "frames": []}
            frames_out = []
            for fid in entry["frame_order"]:
                f = entry["frames"].get(fid)
                if not f:
                    continue
                frames_out.append({
                    "id": f["id"],
                    "name": f["name"],
                    "updated_at": f["updated_at"],
                    "seq": f["seq"],
                    "url": f"/api/runs/{run_id}/frames/{fid}.jpg",
                })
            return {"enabled": bool(entry["enabled"]), "frames": frames_out}

    def get_frame_bytes(self, run_id: str, frame_id: str) -> Optional[bytes]:
        with self._lock:
            entry = self._runs.get(run_id)
            if not entry:
                return None
            f = entry["frames"].get(frame_id)
            return f["jpeg"] if f else None


live_preview = LivePreviewStore()
