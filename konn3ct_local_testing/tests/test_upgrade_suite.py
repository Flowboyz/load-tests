"""Unit & integration tests covering P2-21 & P2-22 upgrade modules (QA-01..QA-30)."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from core.build_verifier import classify_build_status
from core.integrations import build_neos_payload
from core.media_verifier import (
    CAMERA_PROFILES,
    build_attribution_diagnostics,
    ensure_distinct_y4m,
    resolve_camera_profile,
)
from core.netem_shaper import NetemShaper
from core.regression_register import RegressionRegister
from core.release_gate import count_checks, evaluate_release_gate, normalize_failure_class, normalize_status
from core.repro_package import build_repro_package_bytes, write_level2_level3_artifacts
from core.resource_monitor import capture_host_resources, capture_qa_tooling_snapshot
from core.root_cause import localize_root_cause
from core.run_comparator import export_comparison_pdf_bytes, export_comparison_xlsx_bytes
from core.security import ROLE_PERMISSIONS, append_audit_event, authenticate_user, has_permission
from core.telemetry_service import check_telemetry_health, fetch_kubernetes_metrics
from core.config import load_config
from dashboard import create_app
from scenarios import get_scenario, list_scenarios
from scenarios.base import block_dependent_checks, make_check


class TestUpgradeSuite(unittest.TestCase):
    def test_release_gate_taxonomy_and_cascading_counts(self):
        self.assertEqual(normalize_status("N/A"), "NOT_APPLICABLE")
        self.assertEqual(normalize_failure_class("PENDING_HUMAN", "PENDING HUMAN DEVICE TEST"), "PENDING_HUMAN_TEST")
        base_fail = make_check("BASE", "Baseline", "FAIL", "broken", failure_class="APP_DEFECT")
        deps = block_dependent_checks([("D1", "Dep 1", ["RTC-027"]), ("D2", "Dep 2", ["RTC-028"])], base_fail)
        ok_chk = make_check("OK1", "Pass Check", "PASS")
        na_chk = make_check("NA1", "Not Applicable", "NOT_APPLICABLE")
        counts = count_checks([base_fail, *deps, ok_chk, na_chk])
        self.assertEqual(counts["planned"], 5)
        self.assertEqual(counts["executed"], 2)
        self.assertEqual(counts["unique_suspected_defects"], 1)
        self.assertEqual(counts["dependent_failures"], 2)
        self.assertEqual(counts["not_applicable"], 1)
        gate = evaluate_release_gate(
            [ok_chk],
            quick_mode=False,
            build_info={"build_status": "MISMATCH", "verified": False},
        )
        self.assertEqual(gate["release_readiness"], "NOT READY")

    def test_root_cause_localizer_rules(self):
        # Rule 1: camera unavailable
        r1 = localize_root_cause(sender_diag={"camera_requested": False, "camera_click_succeeded": False})
        self.assertEqual(r1["first_failed_stage"], "camera_capture")
        self.assertFalse(r1["conclusive"])
        # Rule 2: encoding 0 frames
        r2 = localize_root_cause(sender_diag={"camera_enabled": True, "camera_track_ready_state": "live", "video_frames_encoded": 0})
        self.assertEqual(r2["first_failed_stage"], "encoding")
        # Rule 3: frames encoded, 0 tx
        r3 = localize_root_cause(sender_diag={"camera_click_succeeded": True, "video_producer_created": False, "video_frames_encoded": 10, "video_packets_sent": 0})
        self.assertEqual(r3["first_failed_stage"], "producer_publication")
        # Rule 4: tx > 0, sfu rx = 0
        r4 = localize_root_cause(sender_diag={"video_packets_sent": 50}, sfu_diag={"producer_packets_received": 0, "sfu_api_status": "ok"})
        self.assertEqual(r4["first_failed_stage"], "sfu_reception")
        # Rule 5: sfu rx > 0, fwd = 0
        r5 = localize_root_cause(sender_diag={"video_packets_sent": 50}, sfu_diag={"producer_packets_received": 50, "consumer_packets_sent": 0, "sfu_api_status": "ok"})
        self.assertEqual(r5["first_failed_stage"], "sfu_forwarding")
        # Rule 6: rx > 0, decoded = 0
        r6 = localize_root_cause(receiver_diag={"video_packets_received": 40, "video_frames_decoded": 0})
        self.assertEqual(r6["first_failed_stage"], "video_decoding")
        # Rule 7: decoded > 0, remote element missing / avatar
        r7 = localize_root_cause(receiver_diag={"video_packets_received": 40, "video_frames_decoded": 12, "video_element_attached": False, "avatar_displayed": True})
        self.assertEqual(r7["first_failed_stage"], "video_rendering")
        # Rule 8: visible video static
        r8 = localize_root_cause(receiver_diag={"video_element_attached": True, "video_element_visible": True, "pixel_motion_detected": False, "frozen_frame_detected": True, "frame_mad": 0.0})
        self.assertEqual(r8["first_failed_stage"], "visible_moving_video")
        # Rule 9: live video, camera-off indicator
        r9 = localize_root_cause(receiver_diag={"video_element_attached": True, "pixel_motion_detected": True, "camera_indicator_state": "off"}, ui_state={"camera_indicator_state": "off"})
        self.assertEqual(r9["suspected_component"], "Participant-state inconsistency")

    def test_camera_profiles_and_diagnostics_fields(self):
        self.assertEqual(len(CAMERA_PROFILES), 7)
        p_def = resolve_camera_profile(None)
        self.assertEqual((p_def["width"], p_def["height"]), (320, 240))
        p_hd = resolve_camera_profile("640x360")
        y4m = ensure_distinct_y4m(0, width=p_hd["width"], height=p_hd["height"], fps=15, duration_s=1.0)
        self.assertTrue(Path(y4m).exists())
        diag = build_attribution_diagnostics({}, {}, {"status": "FAIL", "failure_reason": "REMOTE_VIDEO_MISSING"}, {"status": "PASS"}, {})
        for k in ("participant_id", "session_id", "camera_requested", "camera_permission", "camera_enabled", "video_frames_encoded", "video_packets_sent", "video_bytes_sent", "outbound_bitrate", "audio_producer_id", "audio_signal_level"):
            self.assertIn(k, diag["sender"])
        for k in ("participant_id", "remote_participant_id", "consumer_id", "video_packets_received", "video_bytes_received", "video_frames_received", "video_frames_decoded", "video_frames_dropped", "video_frames_presented", "video_fps", "avatar_displayed", "black_frame_detected", "frozen_frame_detected", "audio_signal_verified", "audio_playback_verified"):
            self.assertIn(k, diag["receiver"])
        self.assertEqual(diag["sender"]["participant_id"], "UNAVAILABLE")

    def test_optional_commit_sha_can_be_cleared(self):
        import os
        from unittest.mock import patch
        import core.config as cfg_mod

        with tempfile.TemporaryDirectory() as td:
            fake_local = Path(td) / "config.local.json"
            fake_local.write_text(json.dumps({"commit_sha": "", "deploy_ref": ""}), encoding="utf-8")
            with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", fake_local), patch.dict(os.environ, {"COMMIT_SHA": "15cfbe5", "DEPLOY_REF": "old"}):
                c = load_config()
                self.assertEqual(c.commit_sha, "")
                self.assertEqual(c.deploy_ref, "")
                self.assertEqual(classify_build_status("b2df4954c375c0dd663e41c765049fe115359fb0", None, expected_sha=c.commit_sha), "VERIFIED")

    def test_build_statuses_and_netem_correlation(self):
        self.assertEqual(classify_build_status("abc1234", None, expected_sha="abc1234"), "VERIFIED")
        self.assertEqual(classify_build_status(None, "v1.2.3"), "PARTIALLY VERIFIED")
        self.assertEqual(classify_build_status(None, None), "UNVERIFIED")
        self.assertEqual(classify_build_status("abc1234", None, expected_sha="def5678"), "MISMATCH")
        self.assertEqual(classify_build_status("def5678", None, previous_verified_sha="abc1234"), "BUILD CHANGED")
        corr = NetemShaper.compare_with_media_path({"avg_rtt_ms": 160.0, "loss_pct": 5.0}, {"media_rtt_ms": 175.0, "inbound_video_jitter_ms": 12.0})
        self.assertTrue(corr["correlated"])

    def test_resource_monitor_and_tooling_snapshot(self):
        res = capture_host_resources()
        self.assertIn("disk_free_gb", res)
        self.assertIn("infra_healthy", res)
        tool = capture_qa_tooling_snapshot(browser_version="130.0")
        for k in ("qa_automation_commit_sha", "test_specification_version", "operating_system", "kernel_version", "network_profile_version", "camera_fixture_version"):
            self.assertIn(k, tool)

    def test_exports_repro_package_neos_and_register(self):
        comp = {
            "generated_at": "2026-12-29T12:00:00",
            "runs": [{"run_id": "r1", "build_sha": "aaa", "execution_mode": "full_regression"}, {"run_id": "r2", "build_sha": "bbb", "execution_mode": "full_regression"}],
            "summary_counts": {"Consistent": 1, "Regression": 1},
            "matrix": [
                {"test_id": "BOT-01", "statuses": ["PASS", "PASS"], "recovery_delta_s": 0.0, "assessment": "Consistent"},
                {"test_id": "BOT-05", "statuses": ["PASS", "FAIL"], "recovery_delta_s": 5.2, "assessment": "Regression"},
            ],
        }
        xlsx = export_comparison_xlsx_bytes(comp)
        with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
            self.assertIn("xl/worksheets/sheet1.xml", zf.namelist())
        pdf = export_comparison_pdf_bytes(comp)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))

        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td)
            rec = {
                "execution_id": "ex123",
                "suite_id": "hf003_verification",
                "env": "staging",
                "room_id": "testingg",
                "timestamp": "2026-12-29T12:00:00",
                "build_verification": {"build_status": "UNVERIFIED", "verified_commit_sha": None},
                "counts": {"failure_class_breakdown": {"APP_DEFECT": 1}, "unique_suspected_defects": 1, "dependent_failures": 0},
                "checks": [make_check("VID-01", "Cam", "FAIL", "token=secret123", failure_class="APP_DEFECT")],
            }
            write_level2_level3_artifacts(rdir, rec, secrets=["secret123"])
            (rdir / "report.md").write_text("# Report\n", encoding="utf-8")
            (rdir / "results.json").write_text(json.dumps(rec), encoding="utf-8")
            (rdir / "execution_manifest.json").write_text(json.dumps(rec), encoding="utf-8")
            (rdir / "coverage_matrix.json").write_text("{}", encoding="utf-8")
            zbytes = build_repro_package_bytes(rdir)
            with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
                names = zf.namelist()
                self.assertTrue(any(n.endswith("/reproduction_steps.md") for n in names))
                self.assertTrue(any(n.endswith("/devops_escalation_package.md") for n in names))
                self.assertTrue(any(n.endswith("/sender_metrics.json") for n in names))
                self.assertTrue(any(n.endswith("/receiver_metrics.json") for n in names))

            reg = RegressionRegister(path=rdir / "reg.json")
            hits = reg.record_run_outcomes("ex123", "b2df495", [make_check("BOT-05-5S", "5s", "FAIL")])
            self.assertTrue(any(h["defect_id"] == "DEF-HF002-E06" for h in hits))

            append_audit_event("unit_test", user="tester", role="CTO", path=rdir / "audit.jsonl")
            self.assertTrue((rdir / "audit.jsonl").exists())

        payload = build_neos_payload({"execution_id": "ex1", "checks": [make_check("E06", "5s", "FAIL")]}, neos_task_id="HOTFIX-003")
        self.assertFalse(payload["governance"]["grants_formal_qa_approval"])
        self.assertFalse(payload["governance"]["grants_product_acceptance"])

    def test_security_rbac_and_scenarios_and_telemetry(self):
        self.assertEqual(len(ROLE_PERMISSIONS), 8)
        self.assertFalse(has_permission("Observer", "run"))
        self.assertTrue(has_permission("CTO", "submit_neos"))
        self.assertEqual(authenticate_user("admin", "adminpass"), "CTO")
        self.assertIsNone(authenticate_user("admin", "wrong"))

        self.assertIsNotNone(get_scenario("hf003_verification"))
        self.assertGreaterEqual(len(list_scenarios()), 16)

        k8s = asyncio.run(fetch_kubernetes_metrics())
        self.assertEqual(k8s["status"], "UNAVAILABLE")

        cfg = load_config({"env": "local"})
        th = asyncio.run(check_telemetry_health(cfg))
        self.assertIn("browser_webrtc", th["providers"])
        self.assertIn("sfu_external_api", th["providers"])

    def test_flask_dashboard_routes(self):
        app = create_app()
        client = app.test_client()
        self.assertEqual(client.get("/api/scenarios").status_code, 200)
        self.assertEqual(client.get("/api/scorecard").status_code, 200)
        self.assertEqual(client.get("/api/regressions").status_code, 200)
        self.assertEqual(client.get("/api/telemetry/health").status_code, 200)
        r_html = client.get("/")
        self.assertEqual(r_html.status_code, 200)
        body = r_html.get_data(as_text=True)
        for token in ("copyPreviewBtn", "copyTextToClipboard", "copyMeetingLink", "cameraResolution", "scorecardSummary", "regBody"):
            self.assertIn(token, body)


if __name__ == "__main__":
    unittest.main()
