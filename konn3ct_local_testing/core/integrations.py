"""NEOS & GitHub integration adapter with dry-run default and governance guards (QA-28)."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List

import aiohttp

from core.config import BASE_DIR
from core.redactor import redact_obj, redact_text

SUBMISSIONS_PATH = BASE_DIR / "reports" / "neos_submissions.json"


def build_neos_payload(
    run_meta: Dict[str, Any],
    *,
    neos_task_id: str = "",
    github_repo: str = "Flowboyz/load-tests",
    pr_ref: str = "",
    retest_requirements: str = "3 independent passes on affected P0/P1 scenarios + human QA verification.",
) -> Dict[str, Any]:
    """Builds a sanitized NEOS/GitHub evidence payload enforcing governance independence rules."""
    exec_id = str(run_meta.get("execution_id") or run_meta.get("run_id") or "unknown")
    build_sha = str((run_meta.get("build_verification") or {}).get("verified_commit_sha") or run_meta.get("build_sha") or "UNVERIFIED")
    idem_key = hashlib.sha256(f"{exec_id}:{neos_task_id}:{build_sha}".encode("utf-8")).hexdigest()[:16]
    checks = run_meta.get("checks") or []
    failed = [c.get("id") for c in checks if str(c.get("status") or "").upper() == "FAIL"]
    blocked = [c.get("id") for c in checks if str(c.get("status") or "").upper() == "BLOCKED"]
    pending_human = [c.get("id") for c in checks if "PENDING HUMAN" in str(c.get("status") or "").upper()]

    return redact_obj({
        "idempotency_key": idem_key,
        "neos_task_reference": neos_task_id or "UNASSIGNED",
        "github_repository": github_repo,
        "pull_request_reference": pr_ref or "UNAVAILABLE",
        "verified_application_build": build_sha,
        "build_status": (run_meta.get("build_verification") or {}).get("build_status", "UNVERIFIED"),
        "qa_automation_version": (run_meta.get("qa_tooling") or {}).get("qa_git_sha", "unknown"),
        "execution_id": exec_id,
        "execution_date": run_meta.get("timestamp") or datetime.datetime.now().isoformat(timespec="seconds"),
        "suite_id": run_meta.get("suite_id"),
        "execution_mode": run_meta.get("execution_mode"),
        "overall_status": run_meta.get("status"),
        "release_readiness": run_meta.get("release_readiness"),
        "counts": run_meta.get("counts"),
        "failed_scenarios": failed,
        "blocked_scenarios": blocked,
        "outstanding_human_checks": pending_human,
        "retest_requirements": retest_requirements,
        "governance": {
            "attributed_to": "qa_automation_service",
            "grants_formal_qa_approval": False,
            "grants_product_acceptance": False,
            "independent_human_qa_required": True,
        },
    })


class NeosIntegrationLog:
    def __init__(self, path: Path = SUBMISSIONS_PATH) -> None:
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

    def list_submissions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._read_unlocked()

    async def submit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        mode = (os.getenv("QA_NEOS_MODE") or "dry_run").strip().lower()
        webhook = (os.getenv("QA_NEOS_WEBHOOK_URL") or "").strip()
        token = (os.getenv("QA_NEOS_API_TOKEN") or "").strip()

        with self._lock:
            items = self._read_unlocked()
            existing = next((x for x in items if x.get("idempotency_key") == payload.get("idempotency_key")), None)
            if existing:
                return {"ok": True, "duplicate_prevented": True, "mode": existing.get("mode"), "submission": existing}

        delivery_status = "dry_run_recorded"
        http_status = None
        if mode == "live" and webhook:
            headers = {"Content-Type": "application/json", "Idempotency-Key": str(payload.get("idempotency_key"))}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0)) as sess:
                    async with sess.post(webhook, json=payload, headers=headers) as resp:
                        http_status = resp.status
                        delivery_status = "submitted" if resp.status < 300 else f"http_{resp.status}"
            except Exception as exc:
                delivery_status = f"error: {redact_text(str(exc), extra_secrets=[token] if token else [])}"

        record = {
            "idempotency_key": payload.get("idempotency_key"),
            "mode": mode if (mode == "live" and webhook) else "dry_run",
            "delivery_status": delivery_status,
            "http_status": http_status,
            "submitted_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "payload": payload,
        }
        with self._lock:
            items = self._read_unlocked()
            items.insert(0, record)
            del items[200:]
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(redact_obj(items), indent=2), encoding="utf-8")
        return {"ok": True, "duplicate_prevented": False, "mode": record["mode"], "submission": record}


neos_integration = NeosIntegrationLog()
