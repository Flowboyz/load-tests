"""Persistent JSON ledger for historical build-to-build comparison and physical-device human evidence."""

from __future__ import annotations

import datetime
import json
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import BASE_DIR
from core.redactor import redact_obj

REPORTS_ROOT = BASE_DIR / "reports"
HISTORY_PATH = REPORTS_ROOT / "run_history.json"
HUMAN_EVIDENCE_PATH = REPORTS_ROOT / "human_device_evidence.json"

PHYSICAL_DEVICE_PACKS: List[Dict[str, Any]] = [
    {
        "pack_id": "android_chrome",
        "platform": "Android Chrome (Mobile Web)",
        "rtc_ids": ["RTC-006", "RTC-011", "RTC-012", "RTC-020", "RTC-021", "RTC-022", "RTC-068", "RTC-069", "RTC-070", "RTC-071", "RTC-072", "RTC-078", "RTC-099"],
        "checks": [
            "Front/rear camera switching (non-mirrored rear feed)",
            "Bluetooth headset connect/disconnect & speaker/earpiece routing",
            "Wi-Fi <-> mobile data handover (both directions, 5 cycles)",
            "Required Nigerian carrier networks (MTN, Airtel, Glo, 9mobile)",
            "Portrait/landscape rotation & large font wrapping",
        ],
    },
    {
        "pack_id": "ios_safari",
        "platform": "iOS Safari (Mobile Web)",
        "rtc_ids": ["RTC-006", "RTC-011", "RTC-012", "RTC-020", "RTC-021", "RTC-022", "RTC-068", "RTC-069", "RTC-070", "RTC-071", "RTC-072", "RTC-078", "RTC-099"],
        "checks": [
            "H.264 / no tempStream preflight regression & moving remote video",
            "Front/rear camera switching & orientation",
            "Bluetooth / speaker routing without refresh",
            "Wi-Fi <-> mobile data handover on Nigerian carriers",
            "Compact layout, Dynamic Type scaling & Dismiss accessibility",
        ],
    },
    {
        "pack_id": "native_android",
        "platform": "Native Android (`konn3ct-mobile`)",
        "rtc_ids": ["RTC-006", "RTC-011", "RTC-012", "RTC-020", "RTC-021", "RTC-022", "RTC-069", "RTC-070", "RTC-071", "RTC-072", "RTC-073", "RTC-075", "RTC-076", "RTC-077", "RTC-078", "RTC-099"],
        "checks": [
            "Foreground service background/resume audio & video recovery",
            "Screen lock/unlock recovery",
            "Incoming phone call interruption & post-call recovery",
            "Battery-saving mode recovery",
            "Bluetooth & speaker/earpiece routing + Wi-Fi/mobile handover + carriers",
        ],
    },
    {
        "pack_id": "native_ios",
        "platform": "Native iOS (`konn3ct-mobile`)",
        "rtc_ids": ["RTC-006", "RTC-011", "RTC-012", "RTC-020", "RTC-021", "RTC-022", "RTC-069", "RTC-070", "RTC-071", "RTC-072", "RTC-073", "RTC-075", "RTC-076", "RTC-077", "RTC-078", "RTC-099"],
        "checks": [
            "AVAudioSession background/resume & #2737 audio auto-reconnect",
            "Screen lock/unlock & incoming cellular call interruption",
            "Back camera non-mirrored video (#2717) & repeated switching",
            "Low Power Mode recovery",
            "Wi-Fi/mobile handover & Nigerian carrier testing",
        ],
    },
    {
        "pack_id": "ipados",
        "platform": "iPadOS (Safari & Native App)",
        "rtc_ids": ["RTC-003", "RTC-006", "RTC-020", "RTC-022", "RTC-068", "RTC-069", "RTC-070", "RTC-073", "RTC-075"],
        "checks": [
            "5+ participant video tile aspect ratios (#2738)",
            "Split View / landscape & portrait rotation (#2694)",
            "Background/resume & screen lock/unlock",
            "Join screen scrollability with large system font (#2719)",
        ],
    },
    {
        "pack_id": "desktop_browsers",
        "platform": "Desktop Browsers (Chrome, Edge, Firefox, macOS Safari)",
        "rtc_ids": ["RTC-006", "RTC-011", "RTC-015", "RTC-065", "RTC-074"],
        "checks": [
            "Real speaker acoustic output & microphone hardware check",
            "USB/Bluetooth headset hot-plug & output switch",
            "Tab backgrounding & autoplay prompt recovery (Safari/Firefox)",
            "Screen reader / keyboard Dismiss accessibility audit",
        ],
    },
]


class HistoryStore:
    """Thread-safe persistent JSON ledger of past QA runs for historical comparison."""

    def __init__(self, path: Path = HISTORY_PATH, max_entries: int = 200) -> None:
        self._lock = threading.Lock()
        self._path = path
        self._max_entries = max_entries

    def _read_unlocked(self) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write_unlocked(self, items: List[Dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(redact_obj(items), indent=2), encoding="utf-8")

    def record_run(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            items = self._read_unlocked()
            items.insert(0, entry)
            del items[self._max_entries :]
            self._write_unlocked(items)

    def list_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return self._read_unlocked()[: max(1, limit)]

    def compare_runs(self, run_id_a: str, run_id_b: str) -> Dict[str, Any]:
        with self._lock:
            items = self._read_unlocked()
        a = next((x for x in items if x.get("run_id") == run_id_a or x.get("execution_id") == run_id_a), None)
        b = next((x for x in items if x.get("run_id") == run_id_b or x.get("execution_id") == run_id_b), None)
        if not a or not b:
            return {"ok": False, "error": "One or both run IDs not found in persistent history."}
        ca = a.get("counts") or {}
        cb = b.get("counts") or {}
        return {
            "ok": True,
            "baseline": a,
            "candidate": b,
            "delta": {
                "pass": int(cb.get("pass", 0)) - int(ca.get("pass", 0)),
                "fail": int(cb.get("fail", 0)) - int(ca.get("fail", 0)),
                "blocked": int(cb.get("blocked", 0)) - int(ca.get("blocked", 0)),
                "pending_human": int(cb.get("pending_human", 0)) - int(ca.get("pending_human", 0)),
                "avg_recovery_s": round(float(b.get("avg_recovery_s") or 0) - float(a.get("avg_recovery_s") or 0), 2),
            },
        }


class HumanEvidenceStore:
    """Stores attributable human evidence submissions for physical-device test packs."""

    def __init__(self, path: Path = HUMAN_EVIDENCE_PATH) -> None:
        self._lock = threading.Lock()
        self._path = path

    def _read_unlocked(self) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write_unlocked(self, items: List[Dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(redact_obj(items), indent=2), encoding="utf-8")

    def list_packs(self) -> Dict[str, Any]:
        with self._lock:
            subs = self._read_unlocked()
        out = []
        for p in PHYSICAL_DEVICE_PACKS:
            pack_subs = [s for s in subs if s.get("pack_id") == p["pack_id"]]
            status = "PENDING HUMAN DEVICE TEST"
            if pack_subs:
                latest = pack_subs[0].get("verdict", "").upper()
                if latest in ("PASS", "FAIL"):
                    status = f"HUMAN {latest}"
            out.append({**p, "status": status, "submissions": pack_subs[:10]})
        return {"packs": out, "total_submissions": len(subs)}

    def submit_evidence(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "").strip()
        if pack_id not in {p["pack_id"] for p in PHYSICAL_DEVICE_PACKS}:
            raise ValueError(f"Unknown pack_id '{pack_id}'.")
        tester = str(payload.get("tester") or "").strip()
        device = str(payload.get("device") or "").strip()
        verdict = str(payload.get("verdict") or "PENDING").strip().upper()
        if verdict not in ("PASS", "FAIL", "BLOCKED", "PENDING"):
            raise ValueError("verdict must be PASS, FAIL, BLOCKED, or PENDING.")
        if not tester or not device:
            raise ValueError("tester and device are required for attributable human evidence.")

        rec = {
            "id": uuid.uuid4().hex[:8],
            "pack_id": pack_id,
            "tester": tester,
            "device": device,
            "os_browser": str(payload.get("os_browser") or "").strip(),
            "carrier_network": str(payload.get("carrier_network") or "").strip(),
            "build_sha": str(payload.get("build_sha") or "").strip(),
            "verdict": verdict,
            "evidence_url": str(payload.get("evidence_url") or "").strip(),
            "notes": str(payload.get("notes") or "").strip(),
            "submitted_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        with self._lock:
            items = self._read_unlocked()
            items.insert(0, rec)
            self._write_unlocked(items)
        return rec


history_store = HistoryStore()
human_evidence_store = HumanEvidenceStore()
