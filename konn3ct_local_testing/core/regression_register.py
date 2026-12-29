"""Permanent escaped-defect regression register (QA-17, QA-30)."""

from __future__ import annotations

import datetime
import json
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import BASE_DIR
from core.redactor import redact_obj

REGISTER_PATH = BASE_DIR / "reports" / "escaped_defect_register.json"

SEED_DEFECTS: List[Dict[str, Any]] = [
    {
        "defect_id": "DEF-HF001-01",
        "neos_task_id": "HOTFIX-001",
        "original_failure_description": "Remote audio stopped playing after reconnect/mute despite inbound RTP packets increasing.",
        "customer_impact": "Participants could not hear each other without refreshing the meeting.",
        "test_configuration": "Two-party browser call, staging/local, 5-15s outage + mute/unmute.",
        "reproduction_steps": "Join 2 peers -> speak -> drop sender network 10s -> restore -> verify Web Audio RMS/FFT.",
        "expected_behavior": "Audible remote audio signal resumes automatically without page refresh.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf001_two_party_audio / BOT-09 / BOT-11",
        "match_check_ids": ["BOT-09", "HF001-S3", "HF001-S4"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "ACTIVE_MONITORING",
    },
    {
        "defect_id": "DEF-HF002-E02",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E02 — Black-screen and frozen remote video failed to recover after interruption.",
        "customer_impact": "Remote participant tile stayed black or frozen during live meetings.",
        "test_configuration": "Two-party camera ON, Linux NetEm stall/blackout.",
        "reproduction_steps": "Join 2 peers -> verify moving video -> drop network -> restore -> check rVFC & frameMad.",
        "expected_behavior": "Moving non-black remote video resumes without refresh.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E02 / HF003-R01",
        "match_check_ids": ["E02", "VID-01", "HF003-R01"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E06",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E06 — Short network interruptions (5s/10s/15s) failed to restore remote video while >=20s succeeded.",
        "customer_impact": "Brief mobile/Wi-Fi blips left customers seeing grey avatar until manual refresh.",
        "test_configuration": "Linux NetEm iptables blackout 5/10/15/20s on sender.",
        "reproduction_steps": "Healthy baseline -> 5s/10s/15s sender blackout -> restore -> verify remote <video> tile & pixels.",
        "expected_behavior": "Remote video and audio recover within SLA for 3s, 5s, 10s, 15s, 20s, 30s outages.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E06 / BOT-05 / HF003-R08..R10",
        "match_check_ids": ["E06", "BOT-05-5S", "BOT-05-10S", "BOT-05-15S", "NET-5S", "NET-10S", "NET-15S", "HF003-R08", "HF003-R09", "HF003-R10"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E07",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E07 — Recovery wording and indicators claimed Connected while remote video was missing.",
        "customer_impact": "Misleading UI state confused users during failed recovery.",
        "test_configuration": "Two-party outage + banner/indicator inspection.",
        "reproduction_steps": "Induce outage -> observe header/banner wording vs actual media rendering.",
        "expected_behavior": "Recovery indicator only claims restored when required media is live.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E07 / CX-01",
        "match_check_ids": ["E07", "CX-01"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E08",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E08 — Audio-Only / weak-connection banner oscillated under fluctuating network.",
        "customer_impact": "Flickering banner disrupted meetings.",
        "test_configuration": "Linux NetEm rapid fluctuation ANP-01 <-> ANP-04.",
        "reproduction_steps": "Alternate Strong/Poor every 2.5s -> count banner visibility toggles.",
        "expected_behavior": "Hysteresis prevents excessive banner toggles (<=4).",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E08 / ADV-FLUCT",
        "match_check_ids": ["E08", "ADV-FLUCT"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E09",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E09 — Dismiss control accessibility / reset / Restore Video incomplete.",
        "customer_impact": "Keyboard/screen-reader users struggled to dismiss or restore video.",
        "test_configuration": "Degraded ANP-04/06 -> inspect ARIA/focus/size -> dismiss -> recover -> restore.",
        "reproduction_steps": "Trigger Audio-Only banner -> inspect dismiss button -> dismiss -> restore healthy link -> degrade again.",
        "expected_behavior": "Accessible Dismiss button hides banner, resets on normal link, reappears on new degradation, Restore Video works.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E09 / BOT-08 / CX-04",
        "match_check_ids": ["E09", "BOT-08", "CX-04", "CX-05", "HF003-R22", "HF003-R23"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E11",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E11 — Repeated interruptions caused progressive media recovery failure.",
        "customer_impact": "Unstable networks broke meetings permanently after several drops.",
        "test_configuration": "5 consecutive short/prolonged interruptions.",
        "reproduction_steps": "Healthy baseline -> repeat outage/recovery 5 times -> check media + PLI bound.",
        "expected_behavior": "All cycles recover with bounded PLI/recovery attempts.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E11 / ADV-REP-LONG / HF003-R24",
        "match_check_ids": ["E11", "ADV-REP-LONG", "HF003-R24"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF002-E12",
        "neos_task_id": "HOTFIX-002",
        "original_failure_description": "E12 — Core meeting controls (chat, hand raise, reactions, roster) impaired post-recovery.",
        "customer_impact": "Meeting interactions broke after network recovery.",
        "test_configuration": "Post-recovery chat/hand-raise/reaction verification.",
        "reproduction_steps": "Recover from outage -> send chat -> raise hand -> send reaction -> verify peer UI.",
        "expected_behavior": "All core meeting interactions remain functional post-recovery.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "hf0025_escaped_defects / E12 / HF003-R30",
        "match_check_ids": ["E12", "HF003-R30"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
    {
        "defect_id": "DEF-HF003-01",
        "neos_task_id": "HOTFIX-003",
        "original_failure_description": "Remote <video> tile shows grey avatar with camera-off icon while inbound video RTP packets arrive.",
        "customer_impact": "Receiving participant cannot see sender's camera despite live packets on wire.",
        "test_configuration": "Staging build b2df495, 2-party 320x240 synthetic camera.",
        "reproduction_steps": "Join 2 peers -> enable cameras -> verify sender txVid+>0, receiver rxVid+>0 -> observe avatar vs <video>.",
        "expected_behavior": "Attached visible moving remote <video> tile matches active incoming producer/consumer.",
        "corrected_app_version": "UNVERIFIED",
        "permanent_test_case": "video_and_screenshare / VID-01 / HF003-R01 / HF003-R02",
        "match_check_ids": ["VID-01", "BOT-01", "BOT-02", "BOT-03", "HF003-R01", "HF003-R02"],
        "verification_history": [],
        "failure_recurrence_count": 0,
        "status": "OPEN",
    },
]


class RegressionRegister:
    """Thread-safe persistent escaped-defect regression register (QA-30)."""

    def __init__(self, path: Path = REGISTER_PATH) -> None:
        self._lock = threading.Lock()
        self._path = path

    def _read_unlocked(self) -> List[Dict[str, Any]]:
        if not self._path.exists():
            self._write_unlocked(SEED_DEFECTS)
            return list(SEED_DEFECTS)
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
        self._write_unlocked(SEED_DEFECTS)
        return list(SEED_DEFECTS)

    def _write_unlocked(self, items: List[Dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(redact_obj(items), indent=2), encoding="utf-8")

    def list_defects(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._read_unlocked()

    def propose_defect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        desc = str(payload.get("original_failure_description") or "").strip()
        if not desc:
            raise ValueError("original_failure_description is required.")
        rec = {
            "defect_id": str(payload.get("defect_id") or f"DEF-UAT-{uuid.uuid4().hex[:6].upper()}"),
            "neos_task_id": str(payload.get("neos_task_id") or "UNASSIGNED"),
            "original_failure_description": desc,
            "customer_impact": str(payload.get("customer_impact") or "Pending Product triage"),
            "test_configuration": str(payload.get("test_configuration") or ""),
            "reproduction_steps": str(payload.get("reproduction_steps") or ""),
            "expected_behavior": str(payload.get("expected_behavior") or ""),
            "corrected_app_version": str(payload.get("corrected_app_version") or "UNVERIFIED"),
            "permanent_test_case": str(payload.get("permanent_test_case") or "PROPOSED"),
            "match_check_ids": list(payload.get("match_check_ids") or []),
            "verification_history": [],
            "failure_recurrence_count": 0,
            "status": "PROPOSED",
            "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        with self._lock:
            items = self._read_unlocked()
            items.insert(0, rec)
            self._write_unlocked(items)
        return rec

    def record_run_outcomes(self, execution_id: str, build_sha: str, checks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Matches failed checks against registered defects to flag recurring regressions automatically."""
        failed_ids = {
            str(c.get("id") or "")
            for c in checks
            if str(c.get("status") or "").upper() in ("FAIL", "FLAKY")
        }
        # Strip repetition prefixes (e.g. R1-E06 -> E06)
        normalized_failed = set(failed_ids)
        for fid in failed_ids:
            if fid.startswith("R") and "-" in fid and fid.split("-", 1)[0][1:].isdigit():
                normalized_failed.add(fid.split("-", 1)[1])

        matched: List[Dict[str, Any]] = []
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            items = self._read_unlocked()
            changed = False
            for d in items:
                m_ids = set(d.get("match_check_ids") or [])
                hits = sorted(m_ids & normalized_failed)
                if hits:
                    d["failure_recurrence_count"] = int(d.get("failure_recurrence_count") or 0) + 1
                    hist = d.setdefault("verification_history", [])
                    hist.insert(0, {"execution_id": execution_id, "build_sha": build_sha, "ts": now, "status": "FAIL", "hits": hits})
                    del hist[20:]
                    if d.get("status") == "VERIFIED_FIXED":
                        d["status"] = "REGRESSED"
                    matched.append({"defect_id": d["defect_id"], "neos_task_id": d["neos_task_id"], "hits": hits, "recurrence": d["failure_recurrence_count"]})
                    changed = True
            if changed:
                self._write_unlocked(items)
        return matched


regression_register = RegressionRegister()
