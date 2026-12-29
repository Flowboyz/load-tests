"""Local & QA Server Web Dashboard (Flask) for konn3ct_local_testing."""

from __future__ import annotations

import asyncio
import datetime
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, send_from_directory, session, url_for

from core.browser_harness import can_run_headed, check_room_availability, is_xvfb_available, parse_room_slug
from core.build_verifier import verify_deployed_build
from core.config import BASE_DIR, ENV_PATH, PRESETS, load_config, save_local_config
from core.health import preflight_check
from core.history_store import history_store, human_evidence_store
from core.integrations import build_neos_payload, neos_integration
from core.live_preview import live_preview, reset_active_run_id, set_active_run_id
from core.media_verifier import CAMERA_PROFILES
from core.netem_shaper import get_default_anp_copy, is_linux_netem_available
from core.redactor import redact_text
from core.regression_register import regression_register
from core.release_gate import status_to_dashboard_state
from core.report_builder import REPORTS_ROOT, create_run_dir, write_report
from core.repro_package import build_repro_package_bytes
from core.resource_monitor import capture_host_resources
from core.run_comparator import (
    compare_engineering_vs_qa,
    compare_multiple_runs,
    export_comparison_pdf_bytes,
    export_comparison_xlsx_bytes,
)
from core.security import append_audit_event, authenticate_user, has_permission
from core.telemetry_service import check_telemetry_health
from scenarios import get_scenario, list_scenarios

SCORECARD_PATH = REPORTS_ROOT / "reliability_scorecard.json"


class RunManager:
    """In-memory active runner backed by persistent run_history.json ledger."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._loops: Dict[str, asyncio.AbstractEventLoop] = {}

    def start_run(self, suite_id: str, config_overrides: Dict[str, Any], options: Dict[str, Any]) -> Dict[str, Any]:
        scenario = get_scenario(suite_id)
        if not scenario:
            raise ValueError(f"Unknown scenario '{suite_id}'")

        # Prevent concurrent browser/NetEm runs from interfering with each other (QA-07)
        if scenario.category == "browser":
            with self._lock:
                for active in self._runs.values():
                    if active.get("status") == "running" and active.get("category") == "browser":
                        raise RuntimeError(
                            f"Another browser/NetEm run ('{active['suite_id']}', id={active['run_id']}) "
                            "is currently running. Wait for it to finish or stop it first."
                        )

        cfg = load_config(config_overrides)
        run_id = uuid.uuid4().hex[:8]
        exec_id = uuid.uuid4().hex[:12]
        run_dir = create_run_dir(scenario.id)
        secret_list = [cfg.external_api_key] if cfg.external_api_key else []
        quick_mode = bool((options or {}).get("quick_mode", scenario.default_options.get("quick_mode", False)))
        exec_mode = "quick_smoke" if quick_mode else "full_regression"

        live_preview.register_run(run_id, enabled=bool(cfg.headed))

        run_record: Dict[str, Any] = {
            "run_id": run_id,
            "execution_id": exec_id,
            "suite_id": scenario.id,
            "suite_name": scenario.name,
            "category": scenario.category,
            "env": cfg.env,
            "frontend_url": cfg.frontend_url,
            "api_url": cfg.api_url,
            "room": (options or {}).get("room") or cfg.room,
            "headed": bool(cfg.headed),
            "execution_mode": exec_mode,
            "status": "running",
            "canonical_status": "RUNNING",
            "release_readiness": "PENDING",
            "blocking_reasons": [],
            "counts": None,
            "avg_recovery_s": None,
            "max_recovery_s": None,
            "build_verification": None,
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "report_folder": run_dir.name,
            "logs": [
                redact_text(
                    f"[Dashboard] Queued '{scenario.name}' [{exec_mode.upper()}] on env={cfg.env} (room={(options or {}).get('room') or cfg.room})...",
                    secret_list,
                )
            ],
            "result": None,
        }
        with self._lock:
            self._runs[run_id] = run_record

        def log_cb(line: str) -> None:
            clean = redact_text(line, secret_list)
            with self._lock:
                logs = self._runs[run_id]["logs"]
                logs.append(clean)
                if len(logs) > 800:
                    del logs[: len(logs) - 800]

        def worker() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            with self._lock:
                self._loops[run_id] = loop
            t0 = time.monotonic()

            async def _exec() -> None:
                tok = set_active_run_id(run_id)
                try:
                    merged_opts = {**scenario.default_options, **(options or {})}
                    if not merged_opts.get("room"):
                        merged_opts["room"] = cfg.room

                    build_info = await verify_deployed_build(cfg)
                    if build_info.get("verified"):
                        log_cb(f"[BuildCheck] Verified SHA: {build_info['verified_commit_sha']} ({build_info['source']})")
                    else:
                        log_cb(f"[BuildCheck] UNVERIFIED build SHA — {build_info['note']}")

                    host_start = capture_host_resources()
                    res = await scenario.run(cfg, merged_opts, log_cb, run_dir)
                    host_end = capture_host_resources()
                    meta = write_report(
                        run_dir,
                        cfg,
                        scenario.id,
                        scenario.name,
                        res,
                        execution_id=exec_id,
                        quick_mode=quick_mode,
                        build_verification=build_info,
                        host_resources_start=host_start,
                        host_resources_end=host_end,
                    )
                    dur_s = round(time.monotonic() - t0, 1)
                    dash_state = status_to_dashboard_state(meta["status"])
                    with self._lock:
                        self._runs[run_id]["result"] = res
                        self._runs[run_id]["canonical_status"] = meta["status"]
                        self._runs[run_id]["status"] = dash_state
                        self._runs[run_id]["release_readiness"] = meta["release_readiness"]
                        self._runs[run_id]["counts"] = meta["counts"]
                        self._runs[run_id]["avg_recovery_s"] = meta["avg_recovery_s"]
                        self._runs[run_id]["max_recovery_s"] = meta["max_recovery_s"]
                        self._runs[run_id]["build_verification"] = meta["build_verification"]
                        self._runs[run_id]["reconciliation_ok"] = meta["reconciliation_ok"]

                    log_cb(
                        f"[Gate] Status={meta['status']} | Readiness={meta['release_readiness']} | "
                        f"Counts={meta['counts']} | Reconciled={meta['reconciliation_ok']}"
                    )
                    history_store.record_run({
                        "run_id": run_id,
                        "execution_id": exec_id,
                        "suite_id": scenario.id,
                        "suite_name": scenario.name,
                        "env": cfg.env,
                        "room": merged_opts["room"],
                        "execution_mode": exec_mode,
                        "status": meta["status"],
                        "release_readiness": meta["release_readiness"],
                        "build_sha": build_info.get("verified_commit_sha") or build_info.get("dashboard_reported_sha") or "unspecified",
                        "build_verified": bool(build_info.get("verified")),
                        "started_at": run_record["started_at"],
                        "finished_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        "duration_s": dur_s,
                        "counts": meta["counts"],
                        "avg_recovery_s": meta["avg_recovery_s"],
                        "report_folder": run_dir.name,
                    })
                except asyncio.CancelledError:
                    with self._lock:
                        self._runs[run_id]["status"] = "stopped"
                        self._runs[run_id]["canonical_status"] = "STOPPED"
                    log_cb("[Dashboard] Run cancelled by user.")
                except Exception as exc:
                    err = redact_text(str(exc), secret_list)
                    log_cb(f"[Dashboard] Run crashed: {err}")
                    with self._lock:
                        self._runs[run_id]["status"] = "failed"
                        self._runs[run_id]["canonical_status"] = "FAIL"
                        self._runs[run_id]["release_readiness"] = "NOT READY"
                        self._runs[run_id]["result"] = {"status": "FAIL", "summary": err}
                finally:
                    reset_active_run_id(tok)
                    with self._lock:
                        self._runs[run_id]["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
                        self._tasks.pop(run_id, None)
                        self._loops.pop(run_id, None)

            task = loop.create_task(_exec())
            with self._lock:
                self._tasks[run_id] = task
            try:
                loop.run_until_complete(task)
            except Exception:
                pass
            finally:
                loop.close()

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        return run_record

    def stop_run(self, run_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(run_id)
            loop = self._loops.get(run_id)
        if task and loop and not task.done():
            loop.call_soon_threadsafe(task.cancel)
            return True
        return False

    def list_runs(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {k: v for k, v in r.items() if k != "logs"}
                for r in reversed(list(self._runs.values()))
            ]

    def get_run(self, run_id: str) -> Dict[str, Any] | None:
        with self._lock:
            r = self._runs.get(run_id)
            return dict(r) if r else None


def _is_auth_enabled() -> bool:
    return (os.getenv("DASHBOARD_AUTH_ENABLED") or "false").strip().lower() in ("1", "true", "yes", "on")


def create_app() -> Flask:
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=False)

    app = Flask(__name__, template_folder=str(BASE_DIR / "web" / "templates"))
    app.secret_key = os.getenv("DASHBOARD_SECRET_KEY") or secrets.token_hex(32)
    app.permanent_session_lifetime = datetime.timedelta(hours=int(os.getenv("DASHBOARD_SESSION_HOURS") or 8))
    if (os.getenv("DASHBOARD_HTTPS_BEHIND_PROXY") or "").strip().lower() in ("1", "true", "yes"):
        app.config["SESSION_COOKIE_SECURE"] = True
        app.config["SESSION_COOKIE_HTTPONLY"] = True
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    runner = RunManager()
    observations_store: Dict[str, List[Dict[str, Any]]] = {}
    pause_flags: Dict[str, bool] = {}

    def _current_user_role() -> tuple[str, str]:
        if not _is_auth_enabled():
            return ("local-user", "CTO")
        return (str(session.get("qa_user") or "anonymous"), str(session.get("qa_role") or "Observer"))

    def _require_perm(perm: str):
        u, role = _current_user_role()
        if not has_permission(role, perm):
            append_audit_event("permission_denied", user=u, role=role, detail={"perm": perm, "path": request.path})
            return (jsonify({"ok": False, "error": f"Role '{role}' lacks permission '{perm}'."}), 403)
        return None

    @app.before_request
    def enforce_auth():
        if not _is_auth_enabled():
            return None
        if request.endpoint in ("login", "logout", "static", "favicon"):
            return None
        if session.get("qa_authed") is True:
            return None
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Authentication required"}), 401
        return redirect(url_for("login"))

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not _is_auth_enabled():
            return redirect(url_for("index"))
        error = None
        if request.method == "POST":
            u = (request.form.get("username") or "").strip()
            p = request.form.get("password") or ""
            role = authenticate_user(u, p)
            if role:
                session.permanent = True
                session["qa_authed"] = True
                session["qa_user"] = u
                session["qa_role"] = role
                append_audit_event("login_success", user=u, role=role)
                return redirect(url_for("index"))
            append_audit_event("login_failed", user=u, role="unknown")
            error = "Invalid username or password."
        return render_template("login.html", error=error)

    @app.get("/logout")
    def logout():
        u, role = _current_user_role()
        append_audit_event("logout", user=u, role=role)
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def index():
        u, role = _current_user_role()
        headless_server = (
            os.name == "posix"
            and not os.environ.get("DISPLAY")
            and not os.environ.get("WAYLAND_DISPLAY")
        )
        return render_template(
            "index.html",
            presets=PRESETS,
            auth_enabled=_is_auth_enabled(),
            user_name=u,
            user_role=role,
            camera_profiles=list(CAMERA_PROFILES.keys()),
            netem_available=is_linux_netem_available(),
            default_anp=get_default_anp_copy(),
            is_headless_server=headless_server,
            can_headed=can_run_headed(),
            xvfb_available=is_xvfb_available(),
        )

    @app.get("/api/config")
    def get_config_api():
        cfg = load_config()
        return jsonify({"config": cfg.to_public_dict(), "presets": PRESETS, "netem_available": is_linux_netem_available()})

    @app.post("/api/config")
    def save_config_api():
        payload = request.get_json(silent=True) or {}
        try:
            cfg = save_local_config(payload)
            return jsonify({"ok": True, "config": cfg.to_public_dict()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.post("/api/anp/reset")
    def reset_anp_api():
        cfg = save_local_config({"reset_anp_profiles": True})
        return jsonify({"ok": True, "config": cfg.to_public_dict()})

    @app.post("/api/health")
    def health_api():
        payload = request.get_json(silent=True) or {}
        try:
            cfg = load_config(payload if payload else None)
            res = asyncio.run(preflight_check(cfg))
            return jsonify(res)
        except ValueError as exc:
            return jsonify({"ok": False, "errors": [str(exc)]}), 400

    @app.get("/api/build-info")
    def build_info_api():
        cfg = load_config()
        return jsonify(asyncio.run(verify_deployed_build(cfg)))

    @app.get("/api/scenarios")
    def scenarios_api():
        return jsonify({"scenarios": list_scenarios()})

    @app.get("/api/runs")
    def list_runs_api():
        return jsonify({"runs": runner.list_runs()})

    @app.post("/api/runs")
    def start_run_api():
        payload = request.get_json(silent=True) or {}
        suite_id = payload.get("suite_id")
        if not suite_id:
            return jsonify({"ok": False, "error": "suite_id is required"}), 400
        try:
            rec = runner.start_run(suite_id, payload.get("config") or {}, payload.get("options") or {})
            return jsonify({"ok": True, "run": rec}), 201
        except RuntimeError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 409
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/runs/<run_id>")
    def get_run_api(run_id: str):
        rec = runner.get_run(run_id)
        if not rec:
            return jsonify({"ok": False, "error": "Run not found"}), 404
        return jsonify({"ok": True, "run": rec})

    @app.get("/api/runs/<run_id>/frames")
    def get_run_frames_api(run_id: str):
        return jsonify({"ok": True, **live_preview.list_frames(run_id)})

    @app.get("/api/runs/<run_id>/frames/<frame_id>.jpg")
    def get_run_frame_image_api(run_id: str, frame_id: str):
        jpg = live_preview.get_frame_bytes(run_id, frame_id)
        if not jpg:
            return jsonify({"ok": False, "error": "Frame not found"}), 404
        return Response(jpg, mimetype="image/jpeg", headers={"Cache-Control": "no-store, max-age=0"})

    @app.post("/api/runs/<run_id>/stop")
    def stop_run_api(run_id: str):
        return jsonify({"ok": runner.stop_run(run_id)})

    @app.get("/api/history")
    def history_api():
        return jsonify({"ok": True, "history": history_store.list_history(limit=50)})

    @app.get("/api/history/compare")
    def history_compare_api():
        a = request.args.get("a", "").strip()
        b = request.args.get("b", "").strip()
        return jsonify(history_store.compare_runs(a, b))

    @app.get("/api/human-evidence")
    def human_evidence_list_api():
        return jsonify({"ok": True, **human_evidence_store.list_packs()})

    @app.post("/api/human-evidence")
    def human_evidence_submit_api():
        payload = request.get_json(silent=True) or {}
        try:
            rec = human_evidence_store.submit_evidence(payload)
            return jsonify({"ok": True, "submission": rec}), 201
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/reports")
    def list_reports_api():
        reports = []
        if REPORTS_ROOT.exists():
            for d in sorted(REPORTS_ROOT.iterdir(), reverse=True):
                if not d.is_dir() or d.name.startswith("."):
                    continue
                files = sorted(f.name for f in d.iterdir() if f.is_file())
                status = "UNKNOWN"
                mode = "unknown"
                res_file = d / "results.json"
                if res_file.exists():
                    try:
                        data = json.loads(res_file.read_text(encoding="utf-8"))
                        status = data.get("status", "UNKNOWN")
                        mode = data.get("execution_mode", "unknown")
                    except Exception:
                        pass
                reports.append({"folder": d.name, "status": status, "mode": mode, "files": files})
        return jsonify({"reports": reports})

    @app.get("/reports/<path:subpath>")
    def serve_report_file(subpath: str):
        return send_from_directory(str(REPORTS_ROOT), subpath)

    @app.post("/api/room/check")
    def room_check_api():
        payload = request.get_json(silent=True) or {}
        raw_room = payload.get("room") or ""
        try:
            cfg = load_config(payload.get("config") or None)
            slug = parse_room_slug(raw_room or cfg.room)
            return jsonify(asyncio.run(check_room_availability(cfg, slug)))
        except ValueError as exc:
            return jsonify({"ok": False, "reason": str(exc)}), 400

    @app.post("/api/runs/<run_id>/pause-toggle")
    def pause_toggle_api(run_id: str):
        deny = _require_perm("stop")
        if deny:
            return deny
        cur = bool(pause_flags.get(run_id, False))
        pause_flags[run_id] = not cur
        u, role = _current_user_role()
        append_audit_event("pause_toggle", user=u, role=role, detail={"run_id": run_id, "paused_between_tests": pause_flags[run_id]})
        return jsonify({"ok": True, "run_id": run_id, "paused_between_tests": pause_flags[run_id]})

    @app.post("/api/runs/<run_id>/capture-evidence")
    def capture_evidence_api(run_id: str):
        rec = runner.get_run(run_id)
        if not rec:
            return jsonify({"ok": False, "error": "Run not found"}), 404
        snap = {
            "captured_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "host_resources": capture_host_resources(),
            "canonical_status": rec.get("canonical_status"),
            "counts": rec.get("counts"),
        }
        rdir = REPORTS_ROOT / str(rec.get("report_folder") or "")
        if rdir.is_dir():
            ev_path = rdir / f"manual_evidence_{datetime.datetime.now().strftime('%H%M%S')}.json"
            ev_path.write_text(json.dumps(snap, indent=2), encoding="utf-8")
            snap["saved_file"] = ev_path.name
        return jsonify({"ok": True, "evidence": snap})

    @app.route("/api/runs/<run_id>/observations", methods=["GET", "POST"])
    def run_observations_api(run_id: str):
        if request.method == "GET":
            return jsonify({"ok": True, "observations": observations_store.get(run_id, [])})
        deny = _require_perm("submit_human")
        if deny:
            return deny
        payload = request.get_json(silent=True) or {}
        u, role = _current_user_role()
        obs = {
            "id": uuid.uuid4().hex[:8],
            "run_id": run_id,
            "kind": str(payload.get("kind") or "observation"),  # observation | flag_incorrect_pass | flag_incorrect_fail
            "observer": str(payload.get("observer") or u),
            "role": role,
            "check_id": str(payload.get("check_id") or ""),
            "note": redact_text(str(payload.get("note") or "")),
            "recorded_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "overwrites_machine_evidence": False,
        }
        observations_store.setdefault(run_id, []).insert(0, obs)
        rec = runner.get_run(run_id)
        if rec and rec.get("report_folder"):
            rdir = REPORTS_ROOT / str(rec["report_folder"])
            if rdir.is_dir():
                (rdir / "human_observations.json").write_text(json.dumps(observations_store[run_id], indent=2), encoding="utf-8")
        append_audit_event("human_observation", user=u, role=role, detail={"run_id": run_id, "kind": obs["kind"]})
        return jsonify({"ok": True, "observation": obs}), 201

    @app.get("/api/reports/<folder>/repro-package")
    def report_repro_package_api(folder: str):
        deny = _require_perm("export")
        if deny:
            return deny
        safe_dir = (REPORTS_ROOT / Path(folder).name).resolve()
        if not safe_dir.is_dir():
            return jsonify({"ok": False, "error": "Report folder not found"}), 404
        zbytes = build_repro_package_bytes(safe_dir)
        return Response(
            zbytes,
            mimetype="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{safe_dir.name}-repro-package.zip"'},
        )

    @app.get("/api/reports/<folder>/devops-escalation")
    def report_devops_escalation_api(folder: str):
        safe_dir = (REPORTS_ROOT / Path(folder).name).resolve()
        esc_path = safe_dir / "devops_escalation_package.md"
        if not esc_path.exists():
            return jsonify({"ok": False, "error": "DevOps escalation package not generated for this report"}), 404
        return Response(esc_path.read_text(encoding="utf-8"), mimetype="text/markdown")

    @app.post("/api/integrations/neos")
    def neos_submit_api():
        deny = _require_perm("submit_neos")
        if deny:
            return deny
        payload = request.get_json(silent=True) or {}
        folder = str(payload.get("report_folder") or "").strip()
        run_meta: Dict[str, Any] = {}
        if folder:
            rp = REPORTS_ROOT / Path(folder).name / "results.json"
            if rp.exists():
                run_meta = json.loads(rp.read_text(encoding="utf-8"))
        if not run_meta:
            run_id = str(payload.get("run_id") or "").strip()
            rec = runner.get_run(run_id) if run_id else None
            if not rec:
                return jsonify({"ok": False, "error": "Valid report_folder or run_id required"}), 400
            run_meta = rec
        neos_payload = build_neos_payload(
            run_meta,
            neos_task_id=str(payload.get("neos_task_id") or ""),
            github_repo=str(payload.get("github_repo") or "Flowboyz/load-tests"),
            pr_ref=str(payload.get("pr_ref") or ""),
        )
        res = asyncio.run(neos_integration.submit(neos_payload))
        u, role = _current_user_role()
        append_audit_event("neos_submit", user=u, role=role, detail={"mode": res.get("mode"), "task": neos_payload.get("neos_task_reference")})
        return jsonify(res)

    @app.get("/api/telemetry/health")
    def telemetry_health_api():
        cfg = load_config()
        return jsonify(asyncio.run(check_telemetry_health(cfg)))

    @app.get("/api/scorecard")
    def scorecard_api():
        if SCORECARD_PATH.exists():
            try:
                return jsonify({"ok": True, "scorecard": json.loads(SCORECARD_PATH.read_text(encoding="utf-8"))})
            except Exception:
                pass
        return jsonify({
            "ok": True,
            "scorecard": {
                "overall_status": "UNVERIFIED",
                "note": "Run QA Harness Self-Test (harness_self_test) to generate verified reliability scorecard.",
            },
        })

    @app.route("/api/regressions", methods=["GET", "POST"])
    def regressions_api():
        if request.method == "GET":
            return jsonify({"ok": True, "defects": regression_register.list_defects()})
        deny = _require_perm("submit_human")
        if deny:
            return deny
        payload = request.get_json(silent=True) or {}
        try:
            rec = regression_register.propose_defect(payload)
            return jsonify({"ok": True, "defect": rec}), 201
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.post("/api/history/compare-multi")
    def history_compare_multi_api():
        payload = request.get_json(silent=True) or {}
        run_ids = payload.get("run_ids") or []
        return jsonify(compare_multiple_runs(run_ids))

    @app.get("/api/history/compare-export")
    def history_compare_export_api():
        deny = _require_perm("export")
        if deny:
            return deny
        raw_runs = request.args.get("runs", "")
        fmt = (request.args.get("format") or "json").strip().lower()
        comp = compare_multiple_runs([x.strip() for x in raw_runs.split(",") if x.strip()])
        if not comp.get("ok"):
            return jsonify(comp), 400
        if fmt == "xlsx":
            return Response(
                export_comparison_xlsx_bytes(comp),
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="qa_run_comparison.xlsx"'},
            )
        if fmt == "pdf":
            return Response(
                export_comparison_pdf_bytes(comp),
                mimetype="application/pdf",
                headers={"Content-Disposition": 'attachment; filename="qa_run_comparison.pdf"'},
            )
        return jsonify(comp)

    @app.post("/api/compare/eng-vs-qa")
    def eng_vs_qa_compare_api():
        payload = request.get_json(silent=True) or {}
        qa_run_id = str(payload.get("qa_run_id") or "").strip()
        return jsonify(compare_engineering_vs_qa(qa_run_id, payload.get("engineering")))

    return app


if __name__ == "__main__":
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=False)
    app = create_app()
    host = os.getenv("DASHBOARD_HOST") or "0.0.0.0"
    port = int(os.getenv("DASHBOARD_PORT") or 2004)
    print(f"Konn3ct RTC QA Bot Tester Portal running at http://{host}:{port}", flush=True)
    app.run(host=host, port=port, debug=False, threaded=True)
