"""Command-line entry point for konn3ct_local_testing (full parity with QA Dashboard)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from core.build_verifier import verify_deployed_build
from core.config import load_config
from core.health import preflight_check
from core.redactor import redact_text
from core.report_builder import create_run_dir, write_report
from core.resource_monitor import capture_host_resources
from scenarios import get_scenario, list_scenarios


def _build_overrides(args: argparse.Namespace) -> dict:
    overrides = {}
    for key in ("env", "frontend_url", "api_url", "signal_domain", "room", "executed_by"):
        val = getattr(args, key, None)
        if val is not None:
            overrides[key] = val
    if getattr(args, "headed", False):
        overrides["headed"] = True
    return overrides


def cmd_list() -> int:
    print("\nAvailable Konn3ct RTC QA Bot Tester Suites:\n")
    for s in list_scenarios():
        print(f"  - {s['id']:<28} [{s['category']}] {s['name']}")
        print(f"    {s['description']}")
    print()
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    cfg = load_config(_build_overrides(args))
    res = asyncio.run(preflight_check(cfg))
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


def cmd_run(args: argparse.Namespace) -> int:
    scenario = get_scenario(args.suite_id)
    if not scenario:
        print(f"Unknown scenario '{args.suite_id}'. Run 'python cli.py list' to see available suites.", file=sys.stderr)
        return 2

    cfg = load_config(_build_overrides(args))
    options = dict(scenario.default_options)
    if args.room:
        options["room"] = args.room
    if args.quick:
        options["quick_mode"] = True
    elif args.full:
        options["quick_mode"] = False
    if args.tests:
        options["selected_tests"] = [t.strip() for t in args.tests.split(",") if t.strip()]
    if args.participants is not None:
        options["participant_count"] = args.participants
    if args.outages:
        options["outage_durations"] = args.outages
    if args.direction:
        options["impairment_direction"] = args.direction
    if args.repetitions is not None:
        options["repetitions"] = args.repetitions
    if args.bots is not None:
        options["bots"] = args.bots
    if args.duration is not None:
        options["duration_s"] = args.duration
    if args.ns_mode:
        options["noise_suppression_modes"] = [m.strip().lower() for m in args.ns_mode.split(",") if m.strip()]
    if args.bots_filter:
        options["bots_filter"] = args.bots_filter
    if args.soak_minutes is not None:
        options["soak_minutes"] = args.soak_minutes

    run_dir: Path = create_run_dir(scenario.id)
    secrets = [cfg.external_api_key] if cfg.external_api_key else []
    quick_mode = bool(options.get("quick_mode", False))

    def log_cb(msg: str) -> None:
        print(redact_text(msg, secrets), flush=True)

    log_cb(f"Starting '{scenario.name}' [{'QUICK SMOKE' if quick_mode else 'FULL REGRESSION'}] against env={cfg.env}")
    build_info = asyncio.run(verify_deployed_build(cfg))
    host_start = capture_host_resources()
    result = asyncio.run(scenario.run(cfg, options, log_cb, run_dir))
    host_end = capture_host_resources()
    meta = write_report(
        run_dir,
        cfg,
        scenario.id,
        scenario.name,
        result,
        quick_mode=quick_mode,
        build_verification=build_info,
        host_resources_start=host_start,
        host_resources_end=host_end,
    )
    log_cb(f"Status:            {meta['status']}")
    log_cb(f"Release Readiness: {meta['release_readiness']}")
    log_cb(f"Counts:            {meta['counts']} (reconciled={meta['reconciliation_ok']})")
    log_cb(f"Markdown Report:   {meta['markdown_path']}")
    log_cb(f"JSON Results:      {meta['json_path']}")
    log_cb(f"Manifest:          {meta['manifest_path']}")
    log_cb(f"Coverage Matrix:   {meta['coverage_path']}")
    return 0 if str(meta["status"]).startswith(("PASS", "QUICK_SMOKE_PASS")) else 1


def cmd_dashboard(args: argparse.Namespace) -> int:
    from dashboard import create_app

    app = create_app()
    print(f"Konn3ct RTC QA Bot Tester Dashboard running at http://{args.host}:{args.port}", flush=True)
    app.run(host=args.host, port=args.port, debug=False, threaded=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Konn3ct RTC QA Bot Tester CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="List available scenarios")

    for name in ("health", "run"):
        p = sub.add_parser(name, help="Preflight health check" if name == "health" else "Run a test scenario")
        if name == "run":
            p.add_argument("suite_id", help="Scenario ID (run 'list' to see IDs)")
            p.add_argument("--quick", action="store_true", help="Quick Smoke mode (NOT Full Regression)")
            p.add_argument("--full", action="store_true", help="Full Regression mode")
            p.add_argument("--tests", default=None, help="Comma-separated test IDs (e.g. E02,E06,E07 or J1,J2)")
            p.add_argument("--participants", type=int, default=None, help="Participant count for multi_participant_recovery")
            p.add_argument("--outages", default=None, help="Comma-separated outage durations in seconds")
            p.add_argument("--direction", choices=["both", "uplink", "downlink", "asymmetric"], default=None)
            p.add_argument("--repetitions", type=int, default=None, help="Repetition count (1-5)")
            p.add_argument("--bots", type=int, default=None, help="Bot count for local_bot_load")
            p.add_argument("--duration", type=int, default=None, help="Run duration in seconds for local_bot_load")
            p.add_argument("--ns-mode", default=None, help="Comma-separated NS passes: on,off")
            p.add_argument("--bots-filter", default=None, help="Filter BOT IDs for anp_network_profiles")
            p.add_argument("--soak-minutes", type=float, default=None, help="Soak duration in minutes")
        p.add_argument("--env", choices=["local", "staging", "custom"], default=None)
        p.add_argument("--frontend-url", default=None)
        p.add_argument("--api-url", default=None)
        p.add_argument("--signal-domain", default=None)
        p.add_argument("--room", default=None)
        p.add_argument("--executed-by", default=None)
        p.add_argument("--headed", action="store_true", help="Show Chromium browser window")

    dp = sub.add_parser("dashboard", help="Launch Web UI dashboard")
    dp.add_argument("--host", default="127.0.0.1")
    dp.add_argument("--port", type=int, default=8090)

    args = parser.parse_args()
    if args.command == "list":
        return cmd_list()
    if args.command == "health":
        return cmd_health(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "dashboard":
        return cmd_dashboard(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
