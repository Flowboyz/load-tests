"""Local & QA Server Web Dashboard (Flask) for konn3ct_local_testing."""

from __future__ import annotations

import asyncio
import datetime
import hmac
import json
import os
import secrets
import threading
import uuid
from typing import Any, Dict, List

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, send_from_directory, session, url_for

from core.browser_harness import can_run_headed, is_xvfb_available
from core.config import BASE_DIR, ENV_PATH, PRESETS, load_config, save_local_config
from core.health import preflight_check
from core.live_preview import live_preview, reset_active_run_id, set_active_run_id
from core.netem_shaper import get_default_anp_copy, is_linux_netem_available
from core.redactor import redact_text
from core.report_builder import REPORTS_ROOT, create_run_dir, write_report
from scenarios import get_scenario, list_scenarios


class RunManager:
    """In-memory runner tracking live test runs and ring-buffered redacted logs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._loops: Dict[str, asyncio.AbstractEventLoop] = {}

    def start_run(self, suite_id: str, config_overrides: Dict[str, Any], options: Dict[str, Any]) -> Dict[str, Any]:
        scenario = get_scenario(suite_id)
        if not scenario:
            raise ValueError(f"Unknown scenario '{suite_id}'")

        cfg = load_config(config_overrides)
        run_id = uuid.uuid4().hex[:8]
        run_dir = create_run_dir(scenario.id)
        secret_list = [cfg.external_api_key] if cfg.external_api_key else []

        live_preview.register_run(run_id, enabled=bool(cfg.headed))

        run_record = {
            "run_id": run_id,
            "suite_id": scenario.id,
            "suite_name": scenario.name,
            "env": cfg.env,
            "frontend_url": cfg.frontend_url,
            "api_url": cfg.api_url,
            "room": options.get("room") or cfg.room,
            "headed": bool(cfg.headed),
            "status": "running",
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "report_folder": run_dir.name,
            "logs": [
                redact_text(
                    f"[Dashboard] Queued '{scenario.name}' on env={cfg.env} (room={options.get('room') or cfg.room})...",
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
                if len(logs) > 500:
                    del logs[: len(logs) - 500]

        def worker() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            with self._lock:
                self._loops[run_id] = loop

            async def _exec() -> None:
                tok = set_active_run_id(run_id)
                try:
                    merged_opts = {**scenario.default_options, **(options or {})}
                    if not merged_opts.get("room"):
                        merged_opts["room"] = cfg.room
                    res = await scenario.run(cfg, merged_opts, log_cb, run_dir)
                    write_report(run_dir, cfg, scenario.id, scenario.name, res)
                    with self._lock:
                        self._runs[run_id]["result"] = res
                        self._runs[run_id]["status"] = (
                            "passed" if str(res.get("status", "")).startswith("PASS") else "failed"
                        )
                except asyncio.CancelledError:
                    with self._lock:
                        self._runs[run_id]["status"] = "stopped"
                    log_cb("[Dashboard] Run cancelled by user.")
                except Exception as exc:
                    err = redact_text(str(exc), secret_list)
                    log_cb(f"[Dashboard] Run crashed: {err}")
                    with self._lock:
                        self._runs[run_id]["status"] = "failed"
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

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "web" / "templates"),
    )
    app.secret_key = os.getenv("DASHBOARD_SECRET_KEY") or secrets.token_hex(32)
    runner = RunManager()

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
            expected_user = os.getenv("DASHBOARD_USERNAME") or "admin"
            expected_pass = os.getenv("DASHBOARD_PASSWORD") or "adminpass"
            u = (request.form.get("username") or "").strip()
            p = request.form.get("password") or ""
            if hmac.compare_digest(u, expected_user) and hmac.compare_digest(p, expected_pass):
                session["qa_authed"] = True
                session["qa_user"] = u
                return redirect(url_for("index"))
            error = "Invalid username or password."
        return render_template("login.html", error=error)

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def index():
        headless_server = (
            os.name == "posix"
            and not os.environ.get("DISPLAY")
            and not os.environ.get("WAYLAND_DISPLAY")
        )
        return render_template(
            "index.html",
            presets=PRESETS,
            auth_enabled=_is_auth_enabled(),
            netem_available=is_linux_netem_available(),
            default_anp=get_default_anp_copy(),
            is_headless_server=headless_server,
            can_headed=can_run_headed(),
            xvfb_available=is_xvfb_available(),
        )

    @app.get("/api/config")
    def get_config_api():
        cfg = load_config()
        return jsonify({
            "config": cfg.to_public_dict(),
            "presets": PRESETS,
            "netem_available": is_linux_netem_available(),
        })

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
        config_overrides = payload.get("config") or {}
        options = payload.get("options") or {}
        try:
            rec = runner.start_run(suite_id, config_overrides, options)
            return jsonify({"ok": True, "run": rec}), 201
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
        stopped = runner.stop_run(run_id)
        return jsonify({"ok": stopped})

    @app.get("/api/reports")
    def list_reports_api():
        REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
        items = []
        for folder in sorted(REPORTS_ROOT.iterdir(), reverse=True):
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            md_file = folder / "report.md"
            json_file = folder / "results.json"
            status = "UNKNOWN"
            if json_file.exists():
                try:
                    data = json.loads(json_file.read_text(encoding="utf-8"))
                    status = data.get("status", "UNKNOWN")
                except Exception:
                    pass
            items.append({
                "folder": folder.name,
                "status": status,
                "has_markdown": md_file.exists(),
                "has_json": json_file.exists(),
            })
        return jsonify({"reports": items[:50]})

    @app.get("/api/reports/<folder>/<path:filename>")
    def get_report_file_api(folder: str, filename: str):
        target_dir = (REPORTS_ROOT / folder).resolve()
        if not str(target_dir).startswith(str(REPORTS_ROOT.resolve())) or not target_dir.is_dir():
            return jsonify({"error": "Invalid report folder"}), 404
        if filename.endswith(".md") and request.args.get("raw") == "1":
            p = target_dir / filename
            if not p.exists():
                return jsonify({"error": "File not found"}), 404
            return jsonify({"filename": filename, "content": p.read_text(encoding="utf-8")})
        return send_from_directory(str(target_dir), filename, as_attachment=request.args.get("download") == "1")

    return app


if __name__ == "__main__":
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=False)
    host = os.getenv("DASHBOARD_HOST", "127.0.0.1")
    port = int(os.getenv("DASHBOARD_PORT", "8090"))
    app = create_app()
    print(f"Konn3ct Testing Dashboard listening on http://{host}:{port}", flush=True)
    app.run(host=host, port=port, debug=False, threaded=True)
